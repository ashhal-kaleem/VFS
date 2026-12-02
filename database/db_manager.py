"""SQLite-backed metadata store for VFS.

The database is the single source of truth for the *logical* file tree
(names, parent/child relationships, trash state) and for version
history. It deliberately does NOT store Linux permissions or other
live OS metadata - those are always read fresh from the real file via
os_layer (Stage 4+), so there is only one place that can go stale.

Physical storage is kept separate from the logical tree on purpose: a
file's bytes live at storage/files/<node_id>, keyed by the node's
database id rather than by its name or path. Renaming or moving a
file is therefore a pure database operation - no file on disk ever
needs to move - and because the physical path is derived only from an
integer id the database itself assigned, user-supplied names can
never reach the filesystem layer. Directories have no physical
backing at all: the directory tree exists only as rows in `nodes`.
"""

import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, Union

SCHEMA_VERSION = 1

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS schema_info (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    version INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS nodes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    parent_id INTEGER REFERENCES nodes(id) ON DELETE RESTRICT,
    name TEXT NOT NULL,
    type TEXT NOT NULL CHECK (type IN ('file', 'directory')),
    storage_path TEXT,
    current_sha256 TEXT,
    size_bytes INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    modified_at TEXT NOT NULL,
    last_opened_at TEXT,
    is_trashed INTEGER NOT NULL DEFAULT 0,
    trashed_at TEXT,
    CHECK (
        (parent_id IS NULL AND name = '')
        OR (parent_id IS NOT NULL AND name <> '')
    ),
    CHECK (type != 'directory' OR storage_path IS NULL)
);

-- Partial (not table-level) unique index: two *active* siblings can't
-- share a name, but a trashed item no longer reserves its name, so a
-- new file/directory can immediately reuse the name of something that
-- was just sent to the trash.
CREATE UNIQUE INDEX IF NOT EXISTS idx_unique_active_siblings
    ON nodes(parent_id, name) WHERE is_trashed = 0;

CREATE INDEX IF NOT EXISTS idx_nodes_parent ON nodes(parent_id);
CREATE INDEX IF NOT EXISTS idx_nodes_last_opened ON nodes(last_opened_at);

CREATE TABLE IF NOT EXISTS versions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    node_id INTEGER NOT NULL REFERENCES nodes(id) ON DELETE CASCADE,
    version_number INTEGER NOT NULL,
    snapshot_path TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    commit_message TEXT NOT NULL DEFAULT '',
    version_type TEXT NOT NULL DEFAULT 'manual'
        CHECK (version_type IN ('manual', 'safety')),
    created_at TEXT NOT NULL,
    UNIQUE (node_id, version_number)
);

CREATE INDEX IF NOT EXISTS idx_versions_node ON versions(node_id);
"""


def utc_now() -> str:
    """ISO-8601 UTC timestamp. Used for every created_at / modified_at /
    last_opened_at / trashed_at value so ordering and comparisons are
    unambiguous regardless of the user's local timezone.

    Microsecond precision (not just seconds): several operations in the
    same node's lifecycle can legitimately happen within the same
    second (e.g. a write immediately followed by a restore in tests,
    or fast successive saves in real use), and modified_at is relied
    on to change whenever content changes - second-level truncation
    made that comparison silently fail when two writes landed in the
    same second.
    """
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


class NodeNotFoundError(Exception):
    """Raised when an operation references a node id that doesn't exist
    (including a parent_id that doesn't exist)."""


class DuplicateNameError(Exception):
    """Raised when a create/rename would produce two items with the
    same name in the same parent directory."""


class DatabaseManager:
    """Owns the single SQLite connection for the whole app and exposes
    every metadata operation core/ will need. One instance per running
    app; safe to call from multiple threads in the same process (a
    single lock serializes writes - see module docstring in versions
    section below for why that's sufficient here).
    """

    def __init__(self, db_path: Union[str, Path]):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.executescript(_SCHEMA_SQL)
            cur = self._conn.execute("SELECT version FROM schema_info WHERE id = 1")
            if cur.fetchone() is None:
                self._conn.execute(
                    "INSERT INTO schema_info (id, version) VALUES (1, ?)",
                    (SCHEMA_VERSION,),
                )
            cur = self._conn.execute("SELECT id FROM nodes WHERE parent_id IS NULL")
            if cur.fetchone() is None:
                now = utc_now()
                self._conn.execute(
                    """INSERT INTO nodes
                       (parent_id, name, type, storage_path, size_bytes,
                        created_at, modified_at)
                       VALUES (NULL, '', 'directory', NULL, 0, ?, ?)""",
                    (now, now),
                )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    @staticmethod
    def _row_to_dict(row: Optional[sqlite3.Row]) -> Optional[dict]:
        return dict(row) if row is not None else None

    def _require_node(self, node_id: int) -> dict:
        node = self.get_node(node_id)
        if node is None:
            raise NodeNotFoundError(f"node {node_id} does not exist")
        return node

    # -- reads -----------------------------------------------------------

    def get_root_id(self) -> int:
        cur = self._conn.execute("SELECT id FROM nodes WHERE parent_id IS NULL")
        return cur.fetchone()["id"]

    def get_node(self, node_id: int) -> Optional[dict]:
        cur = self._conn.execute("SELECT * FROM nodes WHERE id = ?", (node_id,))
        return self._row_to_dict(cur.fetchone())

    def get_child(
        self, parent_id: int, name: str, include_trashed: bool = False
    ) -> Optional[dict]:
        query = "SELECT * FROM nodes WHERE parent_id = ? AND name = ?"
        params: list = [parent_id, name]
        if not include_trashed:
            query += " AND is_trashed = 0"
        cur = self._conn.execute(query, params)
        return self._row_to_dict(cur.fetchone())

    def list_children(self, parent_id: int, include_trashed: bool = False) -> list:
        query = "SELECT * FROM nodes WHERE parent_id = ?"
        params: list = [parent_id]
        if not include_trashed:
            query += " AND is_trashed = 0"
        query += " ORDER BY type DESC, name COLLATE NOCASE"
        cur = self._conn.execute(query, params)
        return [dict(row) for row in cur.fetchall()]

    def list_all(self, include_trashed: bool = False) -> list:
        """Every file and directory, for 'My Files'. Excludes the
        invisible root row itself."""
        query = "SELECT * FROM nodes WHERE parent_id IS NOT NULL"
        if not include_trashed:
            query += " AND is_trashed = 0"
        query += " ORDER BY name COLLATE NOCASE"
        cur = self._conn.execute(query)
        return [dict(row) for row in cur.fetchall()]

    def list_recent_files(self, limit: int = 50) -> list:
        """Files ordered by when they were last *opened* - never by
        when they were last *modified*. Backs the 'Recent Files' page.
        """
        cur = self._conn.execute(
            """SELECT * FROM nodes
               WHERE type = 'file' AND is_trashed = 0
                 AND last_opened_at IS NOT NULL
               ORDER BY last_opened_at DESC
               LIMIT ?""",
            (limit,),
        )
        return [dict(row) for row in cur.fetchall()]

    # -- writes: tree structure -------------------------------------------

    def create_node(self, parent_id: int, name: str, node_type: str) -> dict:
        """Create a file or directory under parent_id. For files, the
        on-disk storage_path is assigned automatically from the new
        row's own id once it exists - callers never choose a physical
        path, which is what keeps path traversal impossible at this
        layer (see module docstring)."""
        if node_type not in ("file", "directory"):
            raise ValueError(f"invalid node type: {node_type!r}")
        if not name:
            raise ValueError("name must not be empty")

        now = utc_now()
        with self._lock:
            try:
                cur = self._conn.execute(
                    """INSERT INTO nodes
                       (parent_id, name, type, storage_path, size_bytes,
                        created_at, modified_at)
                       VALUES (?, ?, ?, NULL, 0, ?, ?)""",
                    (parent_id, name, node_type, now, now),
                )
            except sqlite3.IntegrityError as exc:
                self._conn.rollback()
                raise self._translate_integrity_error(exc, parent_id, name)

            node_id = cur.lastrowid
            if node_type == "file":
                self._conn.execute(
                    "UPDATE nodes SET storage_path = ? WHERE id = ?",
                    (str(node_id), node_id),
                )
            self._conn.commit()
            return self.get_node(node_id)

    @staticmethod
    def _translate_integrity_error(
        exc: sqlite3.IntegrityError, parent_id: int, name: str
    ) -> Exception:
        message = str(exc)
        if "UNIQUE" in message:
            return DuplicateNameError(
                f"'{name}' already exists in this directory"
            )
        if "FOREIGN KEY" in message:
            return NodeNotFoundError(f"parent node {parent_id} does not exist")
        return exc

    def rename_node(self, node_id: int, new_name: str) -> dict:
        if not new_name:
            raise ValueError("name must not be empty")
        node = self._require_node(node_id)
        if node["parent_id"] is None:
            raise ValueError("cannot rename the root directory")

        with self._lock:
            try:
                self._conn.execute(
                    "UPDATE nodes SET name = ?, modified_at = ? WHERE id = ?",
                    (new_name, utc_now(), node_id),
                )
            except sqlite3.IntegrityError as exc:
                self._conn.rollback()
                raise self._translate_integrity_error(
                    exc, node["parent_id"], new_name
                )
            self._conn.commit()
            return self.get_node(node_id)

    # -- writes: trash (single-node scope; cascading to children for a
    # trashed directory is the caller's job, in core/, once it exists) ---

    def trash_node(self, node_id: int) -> dict:
        node = self._require_node(node_id)
        if node["parent_id"] is None:
            raise ValueError("cannot trash the root directory")
        with self._lock:
            self._conn.execute(
                "UPDATE nodes SET is_trashed = 1, trashed_at = ? WHERE id = ?",
                (utc_now(), node_id),
            )
            self._conn.commit()
        return self.get_node(node_id)

    def restore_node(self, node_id: int) -> dict:
        node = self._require_node(node_id)
        with self._lock:
            try:
                self._conn.execute(
                    "UPDATE nodes SET is_trashed = 0, trashed_at = NULL WHERE id = ?",
                    (node_id,),
                )
            except sqlite3.IntegrityError as exc:
                self._conn.rollback()
                raise self._translate_integrity_error(
                    exc, node["parent_id"], node["name"]
                )
            self._conn.commit()
        return self.get_node(node_id)

    def move_node(self, node_id: int, new_parent_id: int) -> dict:
        """Move a file or directory under a different parent directory.
        Refuses to move the root, move a node into itself, or move a
        directory into one of its own descendants - any of those would
        disconnect part of the tree or create a cycle."""
        node = self._require_node(node_id)
        if node["parent_id"] is None:
            raise ValueError("cannot move the root directory")

        new_parent = self._require_node(new_parent_id)
        if new_parent["type"] != "directory":
            raise ValueError("destination must be a directory")

        if node_id == new_parent_id or self._is_node_or_descendant(
            node_id, new_parent_id
        ):
            raise ValueError(
                "cannot move a directory into itself or one of its own "
                "subdirectories"
            )

        with self._lock:
            try:
                self._conn.execute(
                    "UPDATE nodes SET parent_id = ?, modified_at = ? WHERE id = ?",
                    (new_parent_id, utc_now(), node_id),
                )
            except sqlite3.IntegrityError as exc:
                self._conn.rollback()
                raise self._translate_integrity_error(
                    exc, new_parent_id, node["name"]
                )
            self._conn.commit()
        return self.get_node(node_id)

    def _is_node_or_descendant(self, ancestor_id: int, candidate_id: int) -> bool:
        """True if candidate_id is ancestor_id itself, or lies anywhere
        in ancestor_id's subtree - found by walking candidate_id's
        parent chain up towards the root."""
        current = self.get_node(candidate_id)
        while current is not None:
            if current["id"] == ancestor_id:
                return True
            parent_id = current["parent_id"]
            current = self.get_node(parent_id) if parent_id is not None else None
        return False

    def delete_node(self, node_id: int) -> None:
        """Permanently remove a node's database row (e.g. emptying the
        trash). Refuses to delete a directory that still has children,
        rather than silently orphaning them."""
        self._require_node(node_id)
        with self._lock:
            try:
                self._conn.execute("DELETE FROM nodes WHERE id = ?", (node_id,))
            except sqlite3.IntegrityError as exc:
                self._conn.rollback()
                raise ValueError(
                    "cannot permanently delete a directory that still has "
                    "children; delete its children first"
                ) from exc
            self._conn.commit()

    # -- writes: content metadata vs. "opened" -----------------------------
    # These two are kept strictly separate: update_content_metadata()
    # never touches last_opened_at, and record_file_opened() never
    # touches current_sha256 / size_bytes / modified_at. Conflating them
    # would make "Recent Files" show recently-edited files instead of
    # recently-viewed ones.

    def update_content_metadata(
        self, node_id: int, sha256: str, size_bytes: int
    ) -> dict:
        """Call after a file's bytes have actually been (re)written to
        disk. Updates the integrity hash, size, and modified_at."""
        node = self._require_node(node_id)
        if node["type"] != "file":
            raise ValueError("only file nodes have content metadata")
        with self._lock:
            self._conn.execute(
                """UPDATE nodes
                   SET current_sha256 = ?, size_bytes = ?, modified_at = ?
                   WHERE id = ?""",
                (sha256, size_bytes, utc_now(), node_id),
            )
            self._conn.commit()
        return self.get_node(node_id)

    def record_file_opened(self, node_id: int) -> dict:
        """Call whenever a file is opened for viewing/editing. This is
        the only thing that moves a file up in 'Recent Files'."""
        node = self._require_node(node_id)
        if node["type"] != "file":
            raise ValueError("only file nodes can be opened")
        with self._lock:
            self._conn.execute(
                "UPDATE nodes SET last_opened_at = ? WHERE id = ?",
                (utc_now(), node_id),
            )
            self._conn.commit()
        return self.get_node(node_id)

    # -- writes/reads: versions --------------------------------------------
    # version_number is assigned here under self._lock, which is safe
    # because this process holds the only connection to this database
    # file (single-process desktop app). A second process writing to
    # the same .db file concurrently is out of scope for this design.

    def peek_next_version_number(self, node_id: int) -> int:
        """The version_number create_version() would assign right now,
        without reserving or inserting anything. core/version_control
        needs this to name a snapshot file on disk before the database
        row for it exists (the row can only be inserted once the bytes
        are already written - see create_version's docstring)."""
        self._require_node(node_id)
        with self._lock:
            cur = self._conn.execute(
                """SELECT COALESCE(MAX(version_number), 0) + 1 AS next
                   FROM versions WHERE node_id = ?""",
                (node_id,),
            )
            return cur.fetchone()["next"]

    def create_version(
        self,
        node_id: int,
        snapshot_path: str,
        sha256: str,
        size_bytes: int,
        commit_message: str = "",
        version_type: str = "manual",
    ) -> dict:
        """Record a snapshot that has already been written to
        storage/snapshots/<snapshot_path> - the row is only inserted
        after the bytes exist, never before.

        version_type distinguishes a deliberate "Save Version" (manual)
        from an automatic safety snapshot taken before a destructive
        operation (safety) - see core/version_control.py for the
        policy on when each is created.
        """
        if version_type not in ("manual", "safety"):
            raise ValueError(f"invalid version_type: {version_type!r}")
        node = self._require_node(node_id)
        if node["type"] != "file":
            raise ValueError("only file nodes can have versions")
        with self._lock:
            version_number = self.peek_next_version_number(node_id)
            self._conn.execute(
                """INSERT INTO versions
                   (node_id, version_number, snapshot_path, sha256,
                    size_bytes, commit_message, version_type, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (node_id, version_number, snapshot_path, sha256,
                 size_bytes, commit_message, version_type, utc_now()),
            )
            self._conn.commit()
        return self.get_version_by_number(node_id, version_number)

    def delete_version(self, version_id: int) -> None:
        """Remove a single version row directly, by its own id (not its
        node_id/version_number). Used only to roll back a version whose
        snapshot file turned out not to match what was recorded for it
        - an unreachable path in normal operation (see
        core/version_control.py), kept as defense in depth rather than
        silently trusting that it can never happen."""
        with self._lock:
            self._conn.execute("DELETE FROM versions WHERE id = ?", (version_id,))
            self._conn.commit()

    def list_versions(self, node_id: int) -> list:
        cur = self._conn.execute(
            "SELECT * FROM versions WHERE node_id = ? ORDER BY version_number DESC",
            (node_id,),
        )
        return [dict(row) for row in cur.fetchall()]

    def get_version_by_number(
        self, node_id: int, version_number: int
    ) -> Optional[dict]:
        cur = self._conn.execute(
            "SELECT * FROM versions WHERE node_id = ? AND version_number = ?",
            (node_id, version_number),
        )
        return self._row_to_dict(cur.fetchone())

    def get_latest_version(self, node_id: int) -> Optional[dict]:
        cur = self._conn.execute(
            """SELECT * FROM versions WHERE node_id = ?
               ORDER BY version_number DESC LIMIT 1""",
            (node_id,),
        )
        return self._row_to_dict(cur.fetchone())

    def list_all_versions(self) -> list:
        """Every version row across every node, for Stage 5's integrity
        audit - which needs to scan all snapshot history at once
        rather than node-by-node. Does not require the owning node to
        still exist, so it also surfaces versions left behind for a
        node that's since been permanently deleted (which should be
        impossible given ON DELETE CASCADE, but the audit checks
        rather than assumes)."""
        cur = self._conn.execute(
            "SELECT * FROM versions ORDER BY node_id, version_number"
        )
        return [dict(row) for row in cur.fetchall()]
