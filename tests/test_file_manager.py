"""Tests for core.file_manager.FileManager - the orchestration layer
that ties database.db_manager and os_layer together. Everything runs
against pytest's tmp_path (a throwaway SQLite file plus a throwaway
storage/ tree), never the real app data.
"""

import pytest

from core.file_manager import (
    FileManager,
    FileManagerError,
    InvalidOperationError,  # noqa: F401 - used by permanently_delete tests
    RestoreConflictError,
)
from database.db_manager import DatabaseManager, NodeNotFoundError


@pytest.fixture
def fm(tmp_path):
    db = DatabaseManager(tmp_path / "vfs.db")
    manager = FileManager(db, tmp_path / "storage")
    yield manager
    db.close()


@pytest.fixture
def root_id(fm):
    return fm.db.get_root_id()


# -- create / read / write --------------------------------------------

def test_create_file_is_empty_and_has_a_hash(fm, root_id):
    node = fm.create_file(root_id, "notes.txt")
    assert node["size_bytes"] == 0
    assert node["current_sha256"] is not None
    assert fm.read_file(node["id"]) == b""


def test_write_then_read_file_roundtrip(fm, root_id):
    node = fm.create_file(root_id, "notes.txt")
    fm.write_file(node["id"], b"hello VFS")
    assert fm.read_file(node["id"]) == b"hello VFS"


def test_write_updates_size_and_hash(fm, root_id):
    node = fm.create_file(root_id, "notes.txt")
    updated = fm.write_file(node["id"], b"some content")
    assert updated["size_bytes"] == len(b"some content")
    assert updated["current_sha256"] != node["current_sha256"]


def test_rename_file_does_not_move_physical_bytes(fm, root_id):
    node = fm.create_file(root_id, "old.txt")
    fm.write_file(node["id"], b"payload")
    fm.rename_file(node["id"], "new.txt")
    assert fm.read_file(node["id"]) == b"payload"
    assert fm.db.get_node(node["id"])["name"] == "new.txt"


# -- Recent Files semantics -----------------------------------------
# 1. Opening a file explicitly updates last_opened_at.
# 2. Creating a file does NOT.
# 3. Saving/editing updates only modified_at.
# 4. (Restoring a version is Stage 4 - tested there, not here.)
# 5. Recent Files = only explicitly-opened files, sorted by
#    last_opened_at DESC.

def test_creating_a_file_does_not_affect_recent_files(fm, root_id):
    node = fm.create_file(root_id, "fresh.txt")
    assert node["last_opened_at"] is None
    assert node["id"] not in {n["id"] for n in fm.list_recent_files()}


def test_open_file_updates_last_opened_at_and_recent_files(fm, root_id):
    node = fm.create_file(root_id, "notes.txt")
    fm.open_file(node["id"])
    reloaded = fm.db.get_node(node["id"])
    assert reloaded["last_opened_at"] is not None
    assert node["id"] in {n["id"] for n in fm.list_recent_files()}


def test_write_file_does_not_affect_last_opened_at_or_recent_files(fm, root_id):
    node = fm.create_file(root_id, "notes.txt")
    fm.write_file(node["id"], b"edited content")
    reloaded = fm.db.get_node(node["id"])
    assert reloaded["last_opened_at"] is None
    assert node["id"] not in {n["id"] for n in fm.list_recent_files()}


def test_read_file_does_not_affect_last_opened_at(fm, root_id):
    node = fm.create_file(root_id, "notes.txt")
    fm.read_file(node["id"])  # internal read, not an explicit "open"
    assert fm.db.get_node(node["id"])["last_opened_at"] is None


def test_recent_files_sorted_by_last_opened_desc_and_excludes_unopened(fm, root_id, monkeypatch):
    import database.db_manager as db_manager_module

    file_a = fm.create_file(root_id, "a.txt")
    file_b = fm.create_file(root_id, "b.txt")
    fm.create_file(root_id, "never_opened.txt")

    monkeypatch.setattr(db_manager_module, "utc_now", lambda: "2026-01-01T10:00:00+00:00")
    fm.open_file(file_a["id"])
    monkeypatch.setattr(db_manager_module, "utc_now", lambda: "2026-01-01T10:05:00+00:00")
    fm.open_file(file_b["id"])

    recent_ids = [n["id"] for n in fm.list_recent_files()]
    assert recent_ids == [file_b["id"], file_a["id"]]


# -- directories ---------------------------------------------------------

def test_create_rename_browse_directory(fm, root_id):
    folder = fm.create_directory(root_id, "Projects")
    fm.create_file(folder["id"], "report.txt")
    fm.rename_directory(folder["id"], "Work")

    renamed = fm.db.get_node(folder["id"])
    assert renamed["name"] == "Work"
    children = fm.browse(folder["id"])
    assert [c["name"] for c in children] == ["report.txt"]


def test_move_file_into_directory(fm, root_id):
    folder = fm.create_directory(root_id, "Projects")
    file_node = fm.create_file(root_id, "notes.txt")

    fm.move_node(file_node["id"], folder["id"])

    assert fm.browse(root_id) == [n for n in fm.browse(root_id) if n["id"] != file_node["id"]]
    assert any(n["id"] == file_node["id"] for n in fm.browse(folder["id"]))
    assert fm.read_file(file_node["id"]) == b""  # physical bytes untouched by the move


def test_move_directory_into_its_own_descendant_is_rejected(fm, root_id):
    parent = fm.create_directory(root_id, "Parent")
    child = fm.create_directory(parent["id"], "Child")
    with pytest.raises(ValueError):
        fm.move_node(parent["id"], child["id"])


# -- file trash / restore ---------------------------------------------

def test_delete_file_moves_bytes_and_marks_trashed(fm, root_id):
    node = fm.create_file(root_id, "notes.txt")
    fm.write_file(node["id"], b"keep me")

    fm.delete_file(node["id"])

    assert fm.db.get_node(node["id"])["is_trashed"] == 1
    assert node["id"] not in {n["id"] for n in fm.browse(root_id)}
    # bytes survive the trip to the trash
    assert fm.read_file(node["id"]) == b"keep me"


def test_restore_file_brings_it_back(fm, root_id):
    node = fm.create_file(root_id, "notes.txt")
    fm.write_file(node["id"], b"keep me")
    fm.delete_file(node["id"])

    fm.restore_file(node["id"])

    assert fm.db.get_node(node["id"])["is_trashed"] == 0
    assert node["id"] in {n["id"] for n in fm.browse(root_id)}
    assert fm.read_file(node["id"]) == b"keep me"


def test_restore_file_conflict_when_name_reused(fm, root_id):
    original = fm.create_file(root_id, "report.txt")
    fm.delete_file(original["id"])
    fm.create_file(root_id, "report.txt")  # reuses the freed name

    with pytest.raises(RestoreConflictError):
        fm.restore_file(original["id"])
    # the original is still safely in the trash, not left half-restored
    assert fm.db.get_node(original["id"])["is_trashed"] == 1


def test_cannot_restore_a_file_that_is_not_trashed(fm, root_id):
    node = fm.create_file(root_id, "notes.txt")
    with pytest.raises(FileManagerError):
        fm.restore_file(node["id"])


# -- directory trash / restore (cascading) ------------------------------

def test_delete_directory_cascades_to_children(fm, root_id):
    folder = fm.create_directory(root_id, "Projects")
    sub = fm.create_directory(folder["id"], "Sub")
    file_in_folder = fm.create_file(folder["id"], "a.txt")
    file_in_sub = fm.create_file(sub["id"], "b.txt")
    fm.write_file(file_in_sub["id"], b"nested content")

    fm.delete_directory(folder["id"])

    assert fm.db.get_node(folder["id"])["is_trashed"] == 1
    assert fm.db.get_node(sub["id"])["is_trashed"] == 1
    assert fm.db.get_node(file_in_folder["id"])["is_trashed"] == 1
    assert fm.db.get_node(file_in_sub["id"])["is_trashed"] == 1
    # My Files no longer shows any of it
    assert folder["id"] not in {n["id"] for n in fm.browse(root_id)}
    # but the nested file's bytes are safely preserved in the trash
    assert fm.read_file(file_in_sub["id"]) == b"nested content"


def test_restore_directory_cascades_to_children(fm, root_id):
    folder = fm.create_directory(root_id, "Projects")
    file_in_folder = fm.create_file(folder["id"], "a.txt")
    fm.write_file(file_in_folder["id"], b"data")
    fm.delete_directory(folder["id"])

    fm.restore_directory(folder["id"])

    assert fm.db.get_node(folder["id"])["is_trashed"] == 0
    assert fm.db.get_node(file_in_folder["id"])["is_trashed"] == 0
    assert folder["id"] in {n["id"] for n in fm.browse(root_id)}
    assert fm.read_file(file_in_folder["id"]) == b"data"


def test_restore_directory_rejects_on_collision_and_changes_nothing(fm, root_id):
    folder = fm.create_directory(root_id, "Projects")
    fm.delete_directory(folder["id"])
    fm.create_directory(root_id, "Projects")  # reuses the freed name

    with pytest.raises(RestoreConflictError):
        fm.restore_directory(folder["id"])
    assert fm.db.get_node(folder["id"])["is_trashed"] == 1  # unchanged


def test_list_trash_shows_only_top_level_deleted_items(fm, root_id):
    folder = fm.create_directory(root_id, "Projects")
    fm.create_file(folder["id"], "a.txt")
    standalone = fm.create_file(root_id, "loose.txt")

    fm.delete_directory(folder["id"])
    fm.delete_file(standalone["id"])

    trash_names = {n["name"] for n in fm.list_trash()}
    assert trash_names == {"Projects", "loose.txt"}  # not "a.txt" too


# -- permanent deletion ------------------------------------------------

def test_permanently_delete_file_removes_db_row_and_bytes(fm, root_id):
    node = fm.create_file(root_id, "notes.txt")
    fm.delete_file(node["id"])

    fm.permanently_delete(node["id"], confirm=True)

    assert fm.db.get_node(node["id"]) is None
    assert not (fm.trash_dir / str(node["id"])).exists()


def test_permanently_delete_requires_item_to_be_trashed_first(fm, root_id):
    node = fm.create_file(root_id, "notes.txt")
    with pytest.raises(FileManagerError):
        fm.permanently_delete(node["id"], confirm=True)


def test_permanently_delete_requires_explicit_confirmation(fm, root_id):
    node = fm.create_file(root_id, "notes.txt")
    fm.delete_file(node["id"])

    with pytest.raises(InvalidOperationError):
        fm.permanently_delete(node["id"])  # confirm defaults to False

    # nothing was actually deleted
    assert fm.db.get_node(node["id"]) is not None


def test_permanently_delete_directory_cascades(fm, root_id):
    folder = fm.create_directory(root_id, "Projects")
    file_node = fm.create_file(folder["id"], "a.txt")
    fm.delete_directory(folder["id"])

    fm.permanently_delete(folder["id"], confirm=True)

    assert fm.db.get_node(folder["id"]) is None
    assert fm.db.get_node(file_node["id"]) is None
    assert not (fm.trash_dir / str(file_node["id"])).exists()
