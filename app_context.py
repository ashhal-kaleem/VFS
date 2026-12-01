"""Shared application context - the one place the backend is assembled.

Every screen needs the same four objects (database, file manager,
version control, integrity checker), and they must all be built on the
same database connection and the same storage root. Rather than each
screen constructing its own, the app builds exactly one AppContext at
startup and hands it to the window, which hands it to the screens.

This module deliberately has no Qt import. It is plain backend wiring,
so it can be tested without a display and reused by anything else
(a CLI, a script) that needs the same stack.

Startup is NON-DESTRUCTIVE. Opening a context:
  * creates missing folders and a missing database, and nothing else;
  * never deletes, truncates, recreates or rewrites an existing
    database, file, snapshot or trash entry;
  * refuses (StorageInitError) rather than touching a database that is
    not a VFS database, or that was written by a newer schema than
    this code understands.
The schema statements inside DatabaseManager are all
CREATE ... IF NOT EXISTS, so reopening an existing database leaves its
records exactly as they were.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Optional, Union

from core.file_manager import FileManager
from core.integrity import IntegrityChecker
from core.version_control import VersionControl
from database.db_manager import SCHEMA_VERSION, DatabaseManager

DB_FILENAME = "vfs.db"

# First 16 bytes of every SQLite database file.
_SQLITE_MAGIC = b"SQLite format 3\x00"


class StorageInitError(Exception):
    """The storage location could not be opened safely. The message is
    written to be shown to the user as-is."""


def default_storage_root() -> Path:
    """The project's own storage/ folder (~/VFS/storage), located
    relative to this file rather than the current working directory,
    so launching from anywhere still finds the same data."""
    return Path(__file__).resolve().parent / "storage"


def _inspect_existing_database(db_path: Path) -> bool:
    """Read-only check of a database file that already exists.

    Returns True if it is an existing VFS database that is safe to
    open, False if there is nothing there yet (missing or zero-byte
    file - SQLite treats both as a new database). Raises
    StorageInitError for anything we must not open. Never writes.
    """
    if not db_path.exists() or db_path.stat().st_size == 0:
        return False

    try:
        with open(db_path, "rb") as fh:
            header = fh.read(len(_SQLITE_MAGIC))
    except OSError as exc:
        raise StorageInitError(
            f"The database file {db_path} could not be read: {exc}"
        ) from exc
    if header != _SQLITE_MAGIC:
        raise StorageInitError(
            f"{db_path} exists but is not a SQLite database, so VFS will "
            "not open or overwrite it."
        )

    try:
        conn = sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True)
        try:
            row = conn.execute(
                "SELECT version FROM schema_info WHERE id = 1"
            ).fetchone()
        finally:
            conn.close()
    except sqlite3.OperationalError as exc:
        if "no such table" in str(exc):
            raise StorageInitError(
                f"{db_path} is a SQLite database but not a VFS database, "
                "so VFS will not add tables to it."
            ) from exc
        raise StorageInitError(
            f"The database {db_path} could not be read: {exc}"
        ) from exc
    except sqlite3.DatabaseError as exc:
        raise StorageInitError(
            f"The database {db_path} appears to be damaged: {exc}"
        ) from exc

    if row is not None and row[0] > SCHEMA_VERSION:
        raise StorageInitError(
            f"This database uses schema version {row[0]}, but this copy of "
            f"VFS only understands up to version {SCHEMA_VERSION}. Update "
            "VFS instead of opening it with an older version."
        )
    return True


class AppContext:
    """Holds the assembled backend for one running app.

    Attributes:
        storage_root:    folder holding files/, trash/, snapshots/,
                         quarantine/ and the database.
        db_path:         the SQLite database file.
        db:              DatabaseManager - the single shared connection.
        files:           FileManager - create/open/edit/rename/move/
                         delete/restore, trash, permanent delete.
        versions:        VersionControl - history, save, compare,
                         restore, delete-with-safety-snapshot.
        integrity:       IntegrityChecker - audit and safe recovery.
        is_new_database: True if this launch created the database,
                         False if an existing one was opened.

    Build one with AppContext.open(); do not construct directly except
    in tests that need to inject their own parts.
    """

    def __init__(
        self,
        storage_root: Path,
        db_path: Path,
        db: DatabaseManager,
        files: FileManager,
        versions: VersionControl,
        integrity: IntegrityChecker,
        *,
        is_new_database: bool,
    ):
        self.storage_root = storage_root
        self.db_path = db_path
        self.db = db
        self.files = files
        self.versions = versions
        self.integrity = integrity
        self.is_new_database = is_new_database
        self._closed = False

    @classmethod
    def open(cls, storage_root: Optional[Union[str, Path]] = None) -> "AppContext":
        """Open (never reset) the storage at storage_root, defaulting
        to ~/VFS/storage. Missing folders and a missing database are
        created; everything that already exists is left untouched."""
        root = (
            Path(storage_root).expanduser()
            if storage_root is not None
            else default_storage_root()
        )
        try:
            root.mkdir(parents=True, exist_ok=True)
            root = root.resolve()
        except OSError as exc:
            raise StorageInitError(
                f"The storage folder {root} could not be created or "
                f"opened: {exc}"
            ) from exc

        db_path = root / DB_FILENAME
        existed = _inspect_existing_database(db_path)

        try:
            db = DatabaseManager(db_path)
        except (sqlite3.Error, OSError) as exc:
            raise StorageInitError(
                f"The database {db_path} could not be opened: {exc}"
            ) from exc

        try:
            files = FileManager(db, root)
            versions = VersionControl(db, files, root / "snapshots")
            integrity = IntegrityChecker(db, root)
        except Exception:
            db.close()
            raise

        return cls(
            root, db_path, db, files, versions, integrity,
            is_new_database=not existed,
        )

    @property
    def closed(self) -> bool:
        return self._closed

    def close(self) -> None:
        """Release the database connection. Safe to call more than once."""
        if self._closed:
            return
        self._closed = True
        self.db.close()

    def __enter__(self) -> "AppContext":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()
