"""Tests for app_context.AppContext - how the backend is assembled and,
above all, that opening storage never destroys what is already there."""

import hashlib
import sqlite3
from pathlib import Path

import pytest

import app_context
from app_context import (
    DB_FILENAME, AppContext, StorageInitError, default_storage_root,
)


def snapshot_of_disk(root: Path) -> dict:
    """{relative path: sha256} for every file under root, including the
    database and lock files - a byte-level fingerprint of the storage."""
    result = {}
    for path in sorted(root.rglob("*")):
        if path.is_file():
            result[str(path.relative_to(root))] = hashlib.sha256(
                path.read_bytes()
            ).hexdigest()
    return result


def populate(ctx: AppContext) -> dict:
    """Create a realistic mix of data: a folder, edited files with
    versions, and a trashed file. Returns the ids for later checks."""
    root_id = ctx.db.get_root_id()
    folder = ctx.files.create_directory(root_id, "docs")
    notes = ctx.files.create_file(folder["id"], "notes.txt")
    ctx.files.write_file(notes["id"], b"first draft")
    ctx.versions.save_version(notes["id"], "first checkpoint")
    ctx.files.write_file(notes["id"], b"second draft")
    ctx.versions.save_version(notes["id"], "second checkpoint")

    old = ctx.files.create_file(root_id, "old.txt")
    ctx.files.write_file(old["id"], b"to be deleted")
    ctx.versions.delete_file_with_safety_snapshot(old["id"])
    return {"folder": folder["id"], "notes": notes["id"], "old": old["id"]}


# -- default location ----------------------------------------------------

def test_default_storage_root_is_the_projects_storage_folder():
    expected = Path(app_context.__file__).resolve().parent / "storage"
    assert default_storage_root() == expected
    assert default_storage_root().name == "storage"


def test_open_without_arguments_uses_the_default_location(tmp_path, monkeypatch):
    # Patched so this test never touches the real ~/VFS/storage.
    monkeypatch.setattr(app_context, "default_storage_root", lambda: tmp_path / "storage")
    with AppContext.open() as ctx:
        assert ctx.storage_root == (tmp_path / "storage").resolve()
        assert ctx.db_path == ctx.storage_root / DB_FILENAME


# -- assembly ----------------------------------------------------------------

def test_open_creates_missing_folders_and_database(tmp_path):
    root = tmp_path / "does" / "not" / "exist" / "storage"
    with AppContext.open(root) as ctx:
        assert ctx.is_new_database is True
        assert ctx.db_path.exists()
        assert (ctx.storage_root / "files").is_dir()
        assert (ctx.storage_root / "trash").is_dir()
        assert (ctx.storage_root / "snapshots").is_dir()
        assert ctx.db.get_node(ctx.db.get_root_id()) is not None


def test_every_backend_object_shares_one_database_and_storage_root(tmp_path):
    with AppContext.open(tmp_path / "storage") as ctx:
        assert ctx.files.db is ctx.db
        assert ctx.versions.db is ctx.db
        assert ctx.integrity.db is ctx.db
        assert ctx.versions.file_manager is ctx.files
        assert ctx.files.storage_root == ctx.storage_root
        assert ctx.integrity.storage_root == ctx.storage_root
        assert ctx.versions.snapshots_dir == ctx.storage_root / "snapshots"
        assert ctx.integrity.snapshots_dir == ctx.versions.snapshots_dir


def test_the_assembled_backend_actually_works_end_to_end(tmp_path):
    with AppContext.open(tmp_path / "storage") as ctx:
        ids = populate(ctx)
        assert ctx.files.read_file(ids["notes"]) == b"second draft"
        assert len(ctx.versions.list_versions(ids["notes"])) == 2
        assert [n["id"] for n in ctx.files.list_trash()] == [ids["old"]]
        report = ctx.integrity.full_audit()
        assert report["summary"]["files_missing"] == 0
        assert report["summary"]["files_modified"] == 0
        assert report["summary"]["snapshots_corrupted"] == 0


# -- non-destructive startup ----------------------------------------------

def test_reopening_preserves_every_record_file_and_snapshot(tmp_path):
    root = tmp_path / "storage"
    ctx = AppContext.open(root)
    ids = populate(ctx)
    nodes_before = ctx.db.list_all(include_trashed=True)
    versions_before = ctx.db.list_all_versions()
    ctx.close()

    with AppContext.open(root) as again:
        assert again.is_new_database is False
        assert again.db.list_all(include_trashed=True) == nodes_before
        assert again.db.list_all_versions() == versions_before
        assert again.files.read_file(ids["notes"]) == b"second draft"
        versions = again.versions.list_versions(ids["notes"])
        assert again.versions.get_version_content(
            ids["notes"], versions[-1]["version_number"]
        ) == b"first draft"
        assert [n["id"] for n in again.files.list_trash()] == [ids["old"]]
        assert again.integrity.full_audit()["summary"]["files_missing"] == 0


def test_opening_and_closing_without_changes_leaves_every_byte_identical(tmp_path):
    root = tmp_path / "storage"
    first = AppContext.open(root)
    populate(first)
    first.close()
    before = snapshot_of_disk(root)

    AppContext.open(root).close()
    AppContext.open(root).close()

    assert snapshot_of_disk(root) == before


def test_zero_byte_database_file_is_treated_as_new(tmp_path):
    root = tmp_path / "storage"
    root.mkdir()
    (root / DB_FILENAME).write_bytes(b"")
    with AppContext.open(root) as ctx:
        assert ctx.is_new_database is True
        assert ctx.db.get_node(ctx.db.get_root_id()) is not None


# -- refusing to touch what it shouldn't ----------------------------------

def test_a_non_sqlite_file_at_the_database_path_is_refused_and_kept(tmp_path):
    root = tmp_path / "storage"
    root.mkdir()
    precious = b"this is somebody's notes, not a database"
    (root / DB_FILENAME).write_bytes(precious)

    with pytest.raises(StorageInitError, match="not a SQLite database"):
        AppContext.open(root)
    assert (root / DB_FILENAME).read_bytes() == precious


def test_a_foreign_sqlite_database_is_refused_and_gets_no_vfs_tables(tmp_path):
    root = tmp_path / "storage"
    root.mkdir()
    foreign = sqlite3.connect(root / DB_FILENAME)
    foreign.execute("CREATE TABLE recipes (name TEXT)")
    foreign.execute("INSERT INTO recipes VALUES ('soup')")
    foreign.commit()
    foreign.close()

    with pytest.raises(StorageInitError, match="not a VFS database"):
        AppContext.open(root)

    check = sqlite3.connect(root / DB_FILENAME)
    tables = [r[0] for r in check.execute("SELECT name FROM sqlite_master WHERE type='table'")]
    check.close()
    assert tables == ["recipes"]


def test_a_database_from_a_newer_schema_is_refused_and_not_modified(tmp_path):
    root = tmp_path / "storage"
    AppContext.open(root).close()
    raw = sqlite3.connect(root / DB_FILENAME)
    raw.execute("UPDATE schema_info SET version = 99 WHERE id = 1")
    raw.commit()
    raw.close()
    before = snapshot_of_disk(root)

    with pytest.raises(StorageInitError, match="99"):
        AppContext.open(root)
    assert snapshot_of_disk(root) == before


def test_a_storage_folder_that_cannot_be_created_raises_a_clear_error(tmp_path):
    blocker = tmp_path / "a_regular_file"
    blocker.write_text("not a folder")
    with pytest.raises(StorageInitError, match="could not be created"):
        AppContext.open(blocker / "storage")


# -- lifecycle ------------------------------------------------------------------

def test_close_is_idempotent_and_the_context_manager_closes(tmp_path):
    ctx = AppContext.open(tmp_path / "storage")
    assert ctx.closed is False
    ctx.close()
    ctx.close()  # must not raise
    assert ctx.closed is True

    with AppContext.open(tmp_path / "storage") as scoped:
        pass
    assert scoped.closed is True


# -- agreed deletion policy, through the shared context ---------------------

def test_delete_skips_the_safety_snapshot_when_content_matches_latest_version(tmp_path):
    with AppContext.open(tmp_path / "storage") as ctx:
        f = ctx.files.create_file(ctx.db.get_root_id(), "same.txt")
        ctx.files.write_file(f["id"], b"unchanged")
        ctx.versions.save_version(f["id"], "saved as-is")
        assert len(ctx.versions.list_versions(f["id"])) == 1

        ctx.versions.delete_file_with_safety_snapshot(f["id"])

        assert len(ctx.versions.list_versions(f["id"])) == 1  # no extra snapshot
        assert ctx.db.get_node(f["id"])["is_trashed"] == 1


def test_delete_takes_a_safety_snapshot_when_content_differs_from_latest_version(tmp_path):
    with AppContext.open(tmp_path / "storage") as ctx:
        f = ctx.files.create_file(ctx.db.get_root_id(), "changed.txt")
        ctx.files.write_file(f["id"], b"v1")
        ctx.versions.save_version(f["id"], "v1")
        ctx.files.write_file(f["id"], b"edited after the save")

        ctx.versions.delete_file_with_safety_snapshot(f["id"])

        versions = ctx.versions.list_versions(f["id"])
        assert len(versions) == 2
        assert versions[0]["version_type"] == "safety"  # newest first
        assert ctx.versions.get_version_content(
            f["id"], versions[0]["version_number"]
        ) == b"edited after the save"
        assert ctx.db.get_node(f["id"])["is_trashed"] == 1


def test_permanent_delete_still_requires_explicit_confirmation(tmp_path):
    with AppContext.open(tmp_path / "storage") as ctx:
        f = ctx.files.create_file(ctx.db.get_root_id(), "gone.txt")
        ctx.versions.delete_file_with_safety_snapshot(f["id"])

        with pytest.raises(Exception):
            ctx.files.permanently_delete(f["id"])  # no confirm=True
        assert ctx.db.get_node(f["id"]) is not None

        ctx.files.permanently_delete(f["id"], confirm=True)
        assert ctx.db.get_node(f["id"]) is None
