"""Orchestrates file & directory operations: validates each request,
moves bytes through os_layer, and keeps database.db_manager's metadata
in sync. UI code and tests go through FileManager - never through
db_manager or os_layer directly - so this is the one place that has to
get database/filesystem consistency right.

Version snapshots are out of scope here; they belong to Stage 4's
core/version_control.py.
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from database.db_manager import DatabaseManager, NodeNotFoundError
from os_layer import file_operations as fops


class FileManagerError(Exception):
    """Base class for file-manager-level errors."""


class InvalidOperationError(FileManagerError):
    """Raised for structurally invalid operations, e.g. moving a
    directory into its own descendant, or acting on the wrong node
    type (treating a directory as a file or vice versa)."""


class RestoreConflictError(FileManagerError):
    """Raised when restoring from trash would collide with an active
    file or directory that already holds the same name."""


class FileManager:
    def __init__(self, db: DatabaseManager, storage_root: Path):
        self.db = db
        self.storage_root = Path(storage_root)
        self.files_dir = self.storage_root / "files"
        self.trash_dir = self.storage_root / "trash"
        self.snapshots_dir = self.storage_root / "snapshots"
        self.files_dir.mkdir(parents=True, exist_ok=True)
        self.trash_dir.mkdir(parents=True, exist_ok=True)

    # -- browsing ------------------------------------------------------

    def browse(self, parent_id: Optional[int] = None) -> list:
        """Children of parent_id (defaults to the root) - 'My Files'."""
        if parent_id is None:
            parent_id = self.db.get_root_id()
        return self.db.list_children(parent_id)

    def list_all_files(self) -> list:
        return [n for n in self.db.list_all() if n["type"] == "file"]

    def list_recent_files(self, limit: int = 50) -> list:
        """Files explicitly opened via open_file(), most recent first.
        Never includes a file that was only created or edited."""
        return self.db.list_recent_files(limit)

    # -- files -----------------------------------------------------------

    def create_file(self, parent_id: int, name: str) -> dict:
        """Create an empty file. Deliberately does NOT call
        record_file_opened() - creating a file must never affect
        Recent Files, only explicitly opening one does."""
        node = self.db.create_node(parent_id, name, "file")
        sha = fops.write_bytes_atomic(self.files_dir, node["id"], b"")
        return self.db.update_content_metadata(node["id"], sha, 0)

    def open_file(self, node_id: int) -> bytes:
        """The user explicitly opened this file in the editor. This is
        the ONLY file-manager operation that updates last_opened_at."""
        node = self._require_file(node_id)
        data = fops.read_bytes(self._base_dir_for(node), node_id)
        self.db.record_file_opened(node_id)
        return data

    def read_file(self, node_id: int) -> bytes:
        """Read a file's bytes without affecting last_opened_at. For
        internal use (future diffing, integrity checks) - not for 'the
        user opened this' in the Recent Files sense."""
        node = self._require_file(node_id)
        return fops.read_bytes(self._base_dir_for(node), node_id)

    def write_file(self, node_id: int, data: bytes) -> dict:
        """Save new content for an existing file. Updates modified_at
        only - never last_opened_at, whether this is the first save or
        the hundredth, and whether or not the file was ever opened."""
        node = self._require_file(node_id)
        sha = fops.write_bytes_atomic(self._base_dir_for(node), node_id, data)
        return self.db.update_content_metadata(node_id, sha, len(data))

    def rename_file(self, node_id: int, new_name: str) -> dict:
        """Pure metadata operation: a file's physical filename is
        always its node id, never its display name, so renaming never
        touches storage/files at all."""
        self._require_file(node_id)
        return self.db.rename_node(node_id, new_name)

    def delete_file(self, node_id: int) -> dict:
        """Move a file to the trash: physically relocates its bytes
        from storage/files to storage/trash, then flips is_trashed in
        the database. If the database step fails after the physical
        move succeeds, the move is rolled back so the two never settle
        into disagreement about where the file lives."""
        self._require_file(node_id)
        fops.move_between(self.files_dir, self.trash_dir, node_id)
        try:
            return self.db.trash_node(node_id)
        except Exception:
            fops.move_between(self.trash_dir, self.files_dir, node_id)
            raise

    def restore_file(self, node_id: int) -> dict:
        node = self._require_file(node_id)
        if not node["is_trashed"]:
            raise FileManagerError(f"file {node_id} is not in the trash")

        existing = self.db.get_child(node["parent_id"], node["name"])
        if existing is not None and existing["id"] != node_id:
            raise RestoreConflictError(
                f"cannot restore '{node['name']}': a file with that name "
                "already exists here"
            )

        fops.move_between(self.trash_dir, self.files_dir, node_id)
        try:
            return self.db.restore_node(node_id)
        except Exception:
            fops.move_between(self.files_dir, self.trash_dir, node_id)
            raise

    def _require_file(self, node_id: int) -> dict:
        node = self.db.get_node(node_id)
        if node is None:
            raise NodeNotFoundError(f"node {node_id} does not exist")
        if node["type"] != "file":
            raise InvalidOperationError(f"node {node_id} is not a file")
        return node

    def _base_dir_for(self, node: dict) -> Path:
        return self.trash_dir if node["is_trashed"] else self.files_dir

    # -- directories -------------------------------------------------------
    # Directories have no physical backing (database.db_manager's own
    # docstring: "the directory tree exists only as rows in nodes"), so
    # create/rename/move are pure metadata operations with nothing to
    # keep in sync on disk.

    def create_directory(self, parent_id: int, name: str) -> dict:
        return self.db.create_node(parent_id, name, "directory")

    def rename_directory(self, node_id: int, new_name: str) -> dict:
        self._require_directory(node_id)
        return self.db.rename_node(node_id, new_name)

    def move_node(self, node_id: int, new_parent_id: int) -> dict:
        """Move a file or directory under a different parent. Cycle
        and name-collision checks live in db_manager.move_node, since
        they only need the tree structure, not any physical bytes."""
        return self.db.move_node(node_id, new_parent_id)

    def _require_directory(self, node_id: int) -> dict:
        node = self.db.get_node(node_id)
        if node is None:
            raise NodeNotFoundError(f"node {node_id} does not exist")
        if node["type"] != "directory":
            raise InvalidOperationError(f"node {node_id} is not a directory")
        return node

    # -- trash: directories (cascading) -------------------------------

    def _collect_subtree(self, node_id: int) -> list:
        """node_id plus every descendant id, depth-first. Used so
        trashing/restoring/permanently deleting a folder always acts
        on everything inside it - a half-trashed folder (parent gone,
        children still 'active') would make My Files and the trash
        disagree about what the user actually deleted."""
        result = [node_id]
        for child in self.db.list_children(node_id, include_trashed=True):
            result.extend(self._collect_subtree(child["id"]))
        return result

    def delete_directory(self, node_id: int) -> dict:
        """Trash a directory and everything inside it, together."""
        node = self._require_directory(node_id)
        if node["parent_id"] is None:
            raise InvalidOperationError("cannot trash the root directory")

        subtree_ids = self._collect_subtree(node_id)
        moved_files = []
        try:
            for nid in subtree_ids:
                n = self.db.get_node(nid)
                if n["type"] == "file" and not n["is_trashed"]:
                    fops.move_between(self.files_dir, self.trash_dir, nid)
                    moved_files.append(nid)

            result = None
            for nid in subtree_ids:
                node_result = self.db.trash_node(nid)
                if nid == node_id:
                    result = node_result
            return result
        except Exception:
            for nid in moved_files:
                fops.move_between(self.trash_dir, self.files_dir, nid)
            raise

    def restore_directory(self, node_id: int) -> dict:
        """Restore a directory and everything that was trashed along
        with it. Checked fully before anything is changed, so a
        restore either entirely succeeds or leaves nothing changed."""
        node = self._require_directory(node_id)
        if not node["is_trashed"]:
            raise FileManagerError(f"directory {node_id} is not in the trash")

        subtree_ids = self._collect_subtree(node_id)
        subtree_id_set = set(subtree_ids)

        for nid in subtree_ids:
            n = self.db.get_node(nid)
            sibling = self.db.get_child(n["parent_id"], n["name"])
            if sibling is not None and sibling["id"] not in subtree_id_set:
                raise RestoreConflictError(
                    f"cannot restore: '{n['name']}' would collide with an "
                    "existing item"
                )

        moved_files = []
        try:
            for nid in subtree_ids:
                n = self.db.get_node(nid)
                if n["type"] == "file" and n["is_trashed"]:
                    fops.move_between(self.trash_dir, self.files_dir, nid)
                    moved_files.append(nid)

            result = None
            for nid in subtree_ids:
                node_result = self.db.restore_node(nid)
                if nid == node_id:
                    result = node_result
            return result
        except Exception:
            for nid in moved_files:
                fops.move_between(self.files_dir, self.trash_dir, nid)
            raise


    def permanently_delete(self, node_id: int, *, confirm: bool = False) -> None:
        """Irreversibly remove a trashed item - and, if it's a
        directory, everything inside it. Only items already in the
        trash can be permanently deleted; this is the trash can being
        emptied, not a shortcut around it. Deletes deepest-first so
        db_manager.delete_node's non-empty-directory safety check never
        fires for a cascade we intend.

        confirm=True must be passed explicitly: this method creates no
        safety snapshot (one would wrongly suggest permanent deletion
        is recoverable - it is not), so the caller - ultimately a
        confirmation dialog in the UI - must acknowledge that up
        front. This can never be called by accident.
        """
        if not confirm:
            raise InvalidOperationError(
                "permanently_delete requires confirm=True - this action "
                "cannot be undone"
            )
        node = self.db.get_node(node_id)
        if node is None:
            raise NodeNotFoundError(f"node {node_id} does not exist")
        if not node["is_trashed"]:
            raise FileManagerError(
                f"node {node_id} is not in the trash - restore and "
                "delete it normally, or trash it first"
            )

        subtree_ids = self._collect_subtree(node_id)
        for nid in reversed(subtree_ids):  # children before their parent
            n = self.db.get_node(nid)
            if n["type"] == "file":
                base_dir = self.trash_dir if n["is_trashed"] else self.files_dir
                fops.delete_file(base_dir, nid)
                fops.delete_node_snapshots(self.snapshots_dir, nid)
            self.db.delete_node(nid)

    def list_trash(self) -> list:
        """What the user actually deleted - excludes an item whose
        parent is also trashed, since that's just part of a deleted
        folder's contents rather than something to list on its own."""
        all_nodes = self.db.list_all(include_trashed=True)
        trashed_ids = {n["id"] for n in all_nodes if n["is_trashed"]}
        return [
            n for n in all_nodes
            if n["is_trashed"] and n["parent_id"] not in trashed_ids
        ]
