"""Tests for database.db_manager.DatabaseManager against a throwaway
SQLite file (pytest's tmp_path), never the real app database.
"""

import time

import pytest

from database.db_manager import (
    DatabaseManager,
    DuplicateNameError,
    NodeNotFoundError,
)


@pytest.fixture
def db(tmp_path):
    manager = DatabaseManager(tmp_path / "vfs_test.db")
    yield manager
    manager.close()


def test_root_node_is_created_on_init(db):
    root_id = db.get_root_id()
    root = db.get_node(root_id)
    assert root["parent_id"] is None
    assert root["type"] == "directory"
    assert root["name"] == ""
    assert root["storage_path"] is None


def test_create_file_gets_id_derived_storage_path(db):
    root_id = db.get_root_id()
    node = db.create_node(root_id, "notes.txt", "file")
    assert node["type"] == "file"
    assert node["storage_path"] == str(node["id"])


def test_create_directory_has_no_storage_path(db):
    root_id = db.get_root_id()
    node = db.create_node(root_id, "Projects", "directory")
    assert node["storage_path"] is None


def test_duplicate_name_in_same_parent_is_rejected(db):
    root_id = db.get_root_id()
    db.create_node(root_id, "notes.txt", "file")
    with pytest.raises(DuplicateNameError):
        db.create_node(root_id, "notes.txt", "directory")


def test_same_name_allowed_in_different_parents(db):
    root_id = db.get_root_id()
    folder_a = db.create_node(root_id, "A", "directory")
    folder_b = db.create_node(root_id, "B", "directory")
    db.create_node(folder_a["id"], "notes.txt", "file")
    # Should not raise - different parent.
    node = db.create_node(folder_b["id"], "notes.txt", "file")
    assert node["name"] == "notes.txt"


def test_create_under_nonexistent_parent_raises_node_not_found(db):
    with pytest.raises(NodeNotFoundError):
        db.create_node(9999, "orphan.txt", "file")


def test_list_children_and_list_all(db):
    root_id = db.get_root_id()
    folder = db.create_node(root_id, "Projects", "directory")
    file_a = db.create_node(root_id, "a.txt", "file")
    file_b = db.create_node(folder["id"], "b.txt", "file")

    top_level = db.list_children(root_id)
    names = {n["name"] for n in top_level}
    assert names == {"Projects", "a.txt"}

    everything = db.list_all()
    names_all = {n["name"] for n in everything}
    assert names_all == {"Projects", "a.txt", "b.txt"}
    assert {file_a["id"], file_b["id"]}.issubset({n["id"] for n in everything})


def test_rename_node_updates_name(db):
    root_id = db.get_root_id()
    node = db.create_node(root_id, "old.txt", "file")
    renamed = db.rename_node(node["id"], "new.txt")
    assert renamed["name"] == "new.txt"
    assert db.get_child(root_id, "old.txt") is None
    assert db.get_child(root_id, "new.txt") is not None


def test_rename_to_existing_name_is_rejected(db):
    root_id = db.get_root_id()
    db.create_node(root_id, "taken.txt", "file")
    node = db.create_node(root_id, "movable.txt", "file")
    with pytest.raises(DuplicateNameError):
        db.rename_node(node["id"], "taken.txt")


def test_cannot_rename_root(db):
    with pytest.raises(ValueError):
        db.rename_node(db.get_root_id(), "new-root-name")


def test_trash_and_restore_node(db):
    root_id = db.get_root_id()
    node = db.create_node(root_id, "deleteme.txt", "file")

    trashed = db.trash_node(node["id"])
    assert trashed["is_trashed"] == 1
    assert trashed["trashed_at"] is not None
    assert db.get_child(root_id, "deleteme.txt") is None  # hidden by default
    assert node["id"] in {n["id"] for n in db.list_children(root_id, include_trashed=True)}

    restored = db.restore_node(node["id"])
    assert restored["is_trashed"] == 0
    assert restored["trashed_at"] is None
    assert db.get_child(root_id, "deleteme.txt") is not None


def test_cannot_trash_root(db):
    with pytest.raises(ValueError):
        db.trash_node(db.get_root_id())


def test_delete_node_removes_leaf_file(db):
    root_id = db.get_root_id()
    node = db.create_node(root_id, "gone.txt", "file")
    db.delete_node(node["id"])
    assert db.get_node(node["id"]) is None


def test_delete_node_rejects_nonempty_directory(db):
    root_id = db.get_root_id()
    folder = db.create_node(root_id, "Projects", "directory")
    db.create_node(folder["id"], "inside.txt", "file")
    with pytest.raises(ValueError):
        db.delete_node(folder["id"])


def test_trashed_name_can_be_immediately_reused(db):
    root_id = db.get_root_id()
    original = db.create_node(root_id, "report.txt", "file")
    db.trash_node(original["id"])

    # Same name, same parent, while the old one is still in the trash.
    new_node = db.create_node(root_id, "report.txt", "file")
    assert new_node["id"] != original["id"]
    assert db.get_child(root_id, "report.txt")["id"] == new_node["id"]


def test_opening_a_file_sets_last_opened_without_touching_modified(db):
    root_id = db.get_root_id()
    node = db.create_node(root_id, "a.txt", "file")
    assert node["last_opened_at"] is None
    modified_before = node["modified_at"]

    opened = db.record_file_opened(node["id"])
    assert opened["last_opened_at"] is not None
    assert opened["modified_at"] == modified_before  # opening != modifying


def test_editing_a_file_updates_modified_without_touching_last_opened(db):
    root_id = db.get_root_id()
    node = db.create_node(root_id, "a.txt", "file")
    db.record_file_opened(node["id"])
    opened_at_before = db.get_node(node["id"])["last_opened_at"]

    edited = db.update_content_metadata(node["id"], sha256="abc123", size_bytes=42)
    assert edited["current_sha256"] == "abc123"
    assert edited["size_bytes"] == 42
    assert edited["last_opened_at"] == opened_at_before  # editing != opening


def test_recent_files_ordered_by_last_opened_not_by_creation_or_edit(db, monkeypatch):
    import database.db_manager as db_manager_module

    root_id = db.get_root_id()
    file_a = db.create_node(root_id, "a.txt", "file")
    file_b = db.create_node(root_id, "b.txt", "file")
    file_c = db.create_node(root_id, "c.txt", "file")  # never opened

    # Edit c after a and b are opened - it must NOT jump ahead in
    # Recent Files, since that list tracks opens, not edits.
    monkeypatch.setattr(db_manager_module, "utc_now", lambda: "2026-01-01T10:00:00+00:00")
    db.record_file_opened(file_a["id"])
    monkeypatch.setattr(db_manager_module, "utc_now", lambda: "2026-01-01T10:05:00+00:00")
    db.record_file_opened(file_b["id"])
    monkeypatch.setattr(db_manager_module, "utc_now", lambda: "2026-01-01T10:10:00+00:00")
    db.update_content_metadata(file_c["id"], sha256="zzz", size_bytes=1)

    recent = db.list_recent_files()
    recent_ids = [n["id"] for n in recent]
    assert recent_ids == [file_b["id"], file_a["id"]]
    assert file_c["id"] not in recent_ids


def test_last_opened_at_persists_across_app_restart(tmp_path):
    db_path = tmp_path / "vfs_restart.db"

    first_run = DatabaseManager(db_path)
    root_id = first_run.get_root_id()
    node = first_run.create_node(root_id, "persist.txt", "file")
    first_run.record_file_opened(node["id"])
    opened_at = first_run.get_node(node["id"])["last_opened_at"]
    first_run.close()

    # Simulate the app being closed and reopened: a fresh DatabaseManager
    # pointed at the same file, not the same Python object.
    second_run = DatabaseManager(db_path)
    try:
        assert second_run.get_root_id() == root_id  # root not re-created
        reopened_node = second_run.get_node(node["id"])
        assert reopened_node["name"] == "persist.txt"
        assert reopened_node["last_opened_at"] == opened_at
        assert node["id"] in {n["id"] for n in second_run.list_recent_files()}
    finally:
        second_run.close()


def test_create_version_assigns_sequential_numbers(db):
    root_id = db.get_root_id()
    node = db.create_node(root_id, "notes.txt", "file")

    v1 = db.create_version(node["id"], snapshot_path="1/1", sha256="hash1",
                            size_bytes=10, commit_message="first draft")
    v2 = db.create_version(node["id"], snapshot_path="1/2", sha256="hash2",
                            size_bytes=15, commit_message="second draft")

    assert v1["version_number"] == 1
    assert v2["version_number"] == 2
    assert db.get_latest_version(node["id"])["version_number"] == 2

    versions = db.list_versions(node["id"])
    assert [v["version_number"] for v in versions] == [2, 1]  # newest first


def test_only_file_nodes_can_have_versions(db):
    root_id = db.get_root_id()
    folder = db.create_node(root_id, "Projects", "directory")
    with pytest.raises(ValueError):
        db.create_version(folder["id"], snapshot_path="x", sha256="h", size_bytes=1)


def test_deleting_a_file_cascades_to_its_versions(db):
    root_id = db.get_root_id()
    node = db.create_node(root_id, "notes.txt", "file")
    db.create_version(node["id"], snapshot_path="1/1", sha256="h", size_bytes=1)
    db.create_version(node["id"], snapshot_path="1/2", sha256="h2", size_bytes=2)
    assert len(db.list_versions(node["id"])) == 2

    db.delete_node(node["id"])

    assert db.get_node(node["id"]) is None
    assert db.list_versions(node["id"]) == []


def test_move_node_changes_parent(db):
    root_id = db.get_root_id()
    folder_a = db.create_node(root_id, "A", "directory")
    folder_b = db.create_node(root_id, "B", "directory")
    node = db.create_node(folder_a["id"], "file.txt", "file")

    moved = db.move_node(node["id"], folder_b["id"])
    assert moved["parent_id"] == folder_b["id"]
    assert db.get_child(folder_a["id"], "file.txt") is None
    assert db.get_child(folder_b["id"], "file.txt") is not None


def test_move_node_rejects_name_collision_at_destination(db):
    root_id = db.get_root_id()
    folder_a = db.create_node(root_id, "A", "directory")
    folder_b = db.create_node(root_id, "B", "directory")
    db.create_node(folder_a["id"], "file.txt", "file")
    db.create_node(folder_b["id"], "file.txt", "file")
    node_to_move = db.get_child(folder_a["id"], "file.txt")

    with pytest.raises(DuplicateNameError):
        db.move_node(node_to_move["id"], folder_b["id"])


def test_move_node_rejects_moving_directory_into_itself(db):
    root_id = db.get_root_id()
    folder = db.create_node(root_id, "A", "directory")
    with pytest.raises(ValueError):
        db.move_node(folder["id"], folder["id"])


def test_move_node_rejects_moving_directory_into_own_descendant(db):
    root_id = db.get_root_id()
    parent = db.create_node(root_id, "Parent", "directory")
    child = db.create_node(parent["id"], "Child", "directory")
    grandchild = db.create_node(child["id"], "Grandchild", "directory")

    with pytest.raises(ValueError):
        db.move_node(parent["id"], grandchild["id"])


def test_move_node_rejects_nondirectory_destination(db):
    root_id = db.get_root_id()
    node = db.create_node(root_id, "a.txt", "file")
    destination_file = db.create_node(root_id, "b.txt", "file")
    with pytest.raises(ValueError):
        db.move_node(node["id"], destination_file["id"])


def test_cannot_move_root(db):
    root_id = db.get_root_id()
    folder = db.create_node(root_id, "A", "directory")
    with pytest.raises(ValueError):
        db.move_node(root_id, folder["id"])


def test_restore_rejects_name_now_taken_by_something_else(db):
    root_id = db.get_root_id()
    original = db.create_node(root_id, "report.txt", "file")
    db.trash_node(original["id"])
    db.create_node(root_id, "report.txt", "file")  # reuses the freed name

    with pytest.raises(DuplicateNameError):
        db.restore_node(original["id"])


def test_create_version_defaults_to_manual_type(db):
    root_id = db.get_root_id()
    node = db.create_node(root_id, "notes.txt", "file")
    version = db.create_version(node["id"], snapshot_path="1/1", sha256="h", size_bytes=1)
    assert version["version_type"] == "manual"


def test_create_version_accepts_safety_type(db):
    root_id = db.get_root_id()
    node = db.create_node(root_id, "notes.txt", "file")
    version = db.create_version(
        node["id"], snapshot_path="1/1", sha256="h", size_bytes=1,
        version_type="safety",
    )
    assert version["version_type"] == "safety"


def test_create_version_rejects_invalid_type(db):
    root_id = db.get_root_id()
    node = db.create_node(root_id, "notes.txt", "file")
    with pytest.raises(ValueError):
        db.create_version(
            node["id"], snapshot_path="1/1", sha256="h", size_bytes=1,
            version_type="bogus",
        )


def test_peek_next_version_number_does_not_reserve_it(db):
    root_id = db.get_root_id()
    node = db.create_node(root_id, "notes.txt", "file")
    assert db.peek_next_version_number(node["id"]) == 1
    assert db.peek_next_version_number(node["id"]) == 1  # calling twice doesn't advance it

    db.create_version(node["id"], snapshot_path="1/1", sha256="h", size_bytes=1)
    assert db.peek_next_version_number(node["id"]) == 2


def test_delete_version_removes_only_that_row(db):
    root_id = db.get_root_id()
    node = db.create_node(root_id, "notes.txt", "file")
    v1 = db.create_version(node["id"], snapshot_path="1/1", sha256="h1", size_bytes=1)
    v2 = db.create_version(node["id"], snapshot_path="1/2", sha256="h2", size_bytes=1)

    db.delete_version(v1["id"])

    remaining = db.list_versions(node["id"])
    assert [v["id"] for v in remaining] == [v2["id"]]
