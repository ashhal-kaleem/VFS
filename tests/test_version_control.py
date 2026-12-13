"""Tests for core.version_control.VersionControl - manual versions,
safety snapshots, SHA-256-verified reads, comparison, restoration, and
failure recovery when a snapshot write or database insert fails.
"""

import sqlite3

import pytest

from core.file_manager import FileManager
from core.version_control import (
    NothingToCompareError,
    SnapshotCorruptedError,
    VersionControl,
    VersionControlError,
)
from database.db_manager import DatabaseManager
from os_layer import file_operations as fops


@pytest.fixture
def setup(tmp_path):
    db = DatabaseManager(tmp_path / "vfs.db")
    fm = FileManager(db, tmp_path / "storage")
    vc = VersionControl(db, fm, tmp_path / "storage" / "snapshots")
    yield db, fm, vc
    db.close()


@pytest.fixture
def db(setup):
    return setup[0]


@pytest.fixture
def fm(setup):
    return setup[1]


@pytest.fixture
def vc(setup):
    return setup[2]


@pytest.fixture
def root_id(db):
    return db.get_root_id()


# -- normal (manual) versions --------------------------------------------

def test_save_version_requires_a_commit_message(fm, vc, root_id):
    node = fm.create_file(root_id, "notes.txt")
    with pytest.raises(VersionControlError):
        vc.save_version(node["id"], "")
    with pytest.raises(VersionControlError):
        vc.save_version(node["id"], "   ")


def test_save_version_records_manual_type_and_message(fm, vc, root_id):
    node = fm.create_file(root_id, "notes.txt")
    fm.write_file(node["id"], b"draft one")

    version = vc.save_version(node["id"], "first draft")

    assert version["version_type"] == "manual"
    assert version["commit_message"] == "first draft"
    assert version["version_number"] == 1


def test_save_version_numbers_are_sequential(fm, vc, root_id):
    node = fm.create_file(root_id, "notes.txt")
    fm.write_file(node["id"], b"v1")
    v1 = vc.save_version(node["id"], "first")
    fm.write_file(node["id"], b"v2")
    v2 = vc.save_version(node["id"], "second")

    assert v1["version_number"] == 1
    assert v2["version_number"] == 2
    versions = vc.list_versions(node["id"])
    assert [v["version_number"] for v in versions] == [2, 1]  # newest first


def test_save_version_content_is_retrievable(fm, vc, root_id):
    node = fm.create_file(root_id, "notes.txt")
    fm.write_file(node["id"], b"exact bytes to preserve")
    version = vc.save_version(node["id"], "checkpoint")

    assert vc.get_version_content(node["id"], version["version_number"]) == \
        b"exact bytes to preserve"


# -- safety snapshots -------------------------------------------------

def test_restore_always_creates_a_safety_snapshot(fm, vc, root_id):
    node = fm.create_file(root_id, "notes.txt")
    fm.write_file(node["id"], b"version one")
    v1 = vc.save_version(node["id"], "v1")
    fm.write_file(node["id"], b"unsaved current edits")  # never versioned

    vc.restore_version(node["id"], v1["version_number"])

    versions = vc.list_versions(node["id"])
    safety_versions = [v for v in versions if v["version_type"] == "safety"]
    assert len(safety_versions) == 1
    assert "before restoring" in safety_versions[0]["commit_message"].lower()
    # the safety snapshot captured what was about to be overwritten
    assert vc.get_version_content(node["id"], safety_versions[0]["version_number"]) \
        == b"unsaved current edits"


def test_delete_creates_safety_snapshot_only_when_content_differs(fm, vc, root_id):
    node = fm.create_file(root_id, "notes.txt")
    fm.write_file(node["id"], b"saved content")
    vc.save_version(node["id"], "checkpoint")
    # current content is identical to the latest version - no edits since

    vc.delete_file_with_safety_snapshot(node["id"])

    versions = vc.list_versions(node["id"])
    safety_versions = [v for v in versions if v["version_type"] == "safety"]
    assert len(safety_versions) == 0  # the existing version already protects it


def test_delete_creates_safety_snapshot_when_content_changed_since_last_version(fm, vc, root_id):
    node = fm.create_file(root_id, "notes.txt")
    fm.write_file(node["id"], b"saved content")
    vc.save_version(node["id"], "checkpoint")
    fm.write_file(node["id"], b"edited after the checkpoint, never saved")

    vc.delete_file_with_safety_snapshot(node["id"])

    safety_versions = [v for v in vc.list_versions(node["id"]) if v["version_type"] == "safety"]
    assert len(safety_versions) == 1
    assert vc.get_version_content(node["id"], safety_versions[0]["version_number"]) \
        == b"edited after the checkpoint, never saved"


def test_delete_creates_safety_snapshot_when_no_version_exists_yet(fm, vc, root_id):
    node = fm.create_file(root_id, "notes.txt")
    fm.write_file(node["id"], b"never explicitly versioned")

    vc.delete_file_with_safety_snapshot(node["id"])

    safety_versions = [v for v in vc.list_versions(node["id"]) if v["version_type"] == "safety"]
    assert len(safety_versions) == 1


def test_rename_and_move_do_not_create_versions(fm, vc, root_id):
    folder = fm.create_directory(root_id, "Projects")
    node = fm.create_file(root_id, "notes.txt")
    fm.write_file(node["id"], b"content")

    fm.rename_file(node["id"], "renamed.txt")
    fm.move_node(node["id"], folder["id"])

    assert vc.list_versions(node["id"]) == []


def test_normal_save_does_not_create_a_version(fm, vc, root_id):
    node = fm.create_file(root_id, "notes.txt")
    fm.write_file(node["id"], b"just an edit")
    fm.write_file(node["id"], b"another edit")

    assert vc.list_versions(node["id"]) == []


def test_permanent_deletion_never_creates_a_safety_snapshot(fm, vc, root_id):
    node = fm.create_file(root_id, "notes.txt")
    fm.write_file(node["id"], b"content")
    fm.delete_file(node["id"])  # plain trash, not version-aware

    fm.permanently_delete(node["id"], confirm=True)

    assert db_has_no_versions_for(vc, node["id"])


def db_has_no_versions_for(vc, node_id):
    # node itself is gone after permanent deletion, so go straight to
    # the database rather than through vc.list_versions (which would
    # raise NodeNotFoundError for a node that no longer exists).
    return vc.db.list_versions(node_id) == []


# -- restoration ---------------------------------------------------------

def test_restore_replaces_current_content(fm, vc, root_id):
    node = fm.create_file(root_id, "notes.txt")
    fm.write_file(node["id"], b"version one content")
    v1 = vc.save_version(node["id"], "v1")
    fm.write_file(node["id"], b"version two content")
    vc.save_version(node["id"], "v2")

    vc.restore_version(node["id"], v1["version_number"])

    assert fm.read_file(node["id"]) == b"version one content"


def test_restore_updates_modified_at_not_last_opened_at(fm, vc, root_id):
    node = fm.create_file(root_id, "notes.txt")
    fm.write_file(node["id"], b"v1")
    v1 = vc.save_version(node["id"], "v1")
    fm.write_file(node["id"], b"v2")

    before = fm.db.get_node(node["id"])
    assert before["last_opened_at"] is None

    vc.restore_version(node["id"], v1["version_number"])

    after = fm.db.get_node(node["id"])
    assert after["last_opened_at"] is None  # restoring is not "opening"
    assert after["modified_at"] != before["modified_at"]


def test_restore_rejects_unknown_version_number(fm, vc, root_id):
    node = fm.create_file(root_id, "notes.txt")
    fm.write_file(node["id"], b"content")
    with pytest.raises(VersionControlError):
        vc.restore_version(node["id"], 99)


# -- comparison ---------------------------------------------------------

def test_compare_versions_shows_line_differences(fm, vc, root_id):
    node = fm.create_file(root_id, "notes.txt")
    fm.write_file(node["id"], b"line one\nline two\n")
    v1 = vc.save_version(node["id"], "v1")
    fm.write_file(node["id"], b"line one\nline TWO CHANGED\n")
    v2 = vc.save_version(node["id"], "v2")

    diff = vc.compare_versions(node["id"], v1["version_number"], v2["version_number"])
    diff_text = "".join(diff)

    assert "-line two" in diff_text
    assert "+line TWO CHANGED" in diff_text
    assert "line one" not in "".join(
        line for line in diff if line.startswith(("+", "-"))
    )  # unchanged line isn't shown as a +/- diff line


def test_compare_current_to_version(fm, vc, root_id):
    node = fm.create_file(root_id, "notes.txt")
    fm.write_file(node["id"], b"saved\n")
    v1 = vc.save_version(node["id"], "v1")
    fm.write_file(node["id"], b"edited but not saved as a version\n")

    diff = vc.compare_current_to_version(node["id"], v1["version_number"])
    diff_text = "".join(diff)

    assert "-saved" in diff_text
    assert "+edited but not saved as a version" in diff_text


def test_compare_rejects_non_text_content(fm, vc, root_id):
    node = fm.create_file(root_id, "image.bin")
    fm.write_file(node["id"], b"\xff\xfe\x00\xff not valid utf-8")
    v1 = vc.save_version(node["id"], "binary v1")
    fm.write_file(node["id"], b"\xff\xfe\x01\xff still not utf-8")
    v2 = vc.save_version(node["id"], "binary v2")

    with pytest.raises(NothingToCompareError):
        vc.compare_versions(node["id"], v1["version_number"], v2["version_number"])


# -- corrupted snapshots --------------------------------------------------

def test_corrupted_snapshot_is_detected_on_read(fm, vc, root_id, tmp_path):
    node = fm.create_file(root_id, "notes.txt")
    fm.write_file(node["id"], b"original content")
    v1 = vc.save_version(node["id"], "v1")

    # Tamper with the snapshot bytes directly on disk, bypassing
    # version_control entirely - simulating disk corruption or an
    # external edit to a file that's supposed to be immutable.
    snapshot_file = tmp_path / "storage" / "snapshots" / str(node["id"]) / str(v1["version_number"])
    snapshot_file.write_bytes(b"corrupted bytes, not what was saved")

    with pytest.raises(SnapshotCorruptedError):
        vc.get_version_content(node["id"], v1["version_number"])


def test_restore_refuses_to_use_a_corrupted_target_version(fm, vc, root_id, tmp_path):
    node = fm.create_file(root_id, "notes.txt")
    fm.write_file(node["id"], b"original content")
    v1 = vc.save_version(node["id"], "v1")
    fm.write_file(node["id"], b"current content, not yet versioned")

    snapshot_file = tmp_path / "storage" / "snapshots" / str(node["id"]) / str(v1["version_number"])
    snapshot_file.write_bytes(b"corrupted")

    with pytest.raises(SnapshotCorruptedError):
        vc.restore_version(node["id"], v1["version_number"])

    # nothing changed: current content intact, no safety snapshot taken
    # for a restore that was never going to succeed
    assert fm.read_file(node["id"]) == b"current content, not yet versioned"
    safety_versions = [v for v in vc.list_versions(node["id"]) if v["version_type"] == "safety"]
    assert safety_versions == []


# -- failure recovery ------------------------------------------------
#
# _create_version_from_bytes writes the snapshot's bytes first, then
# inserts the database row. These tests force a failure at each step
# and confirm the other side never ends up with an orphan: a snapshot
# file with no matching row, or a row pointing at bytes that were
# never written.

def test_snapshot_write_failure_leaves_no_database_row(fm, vc, root_id, monkeypatch):
    node = fm.create_file(root_id, "notes.txt")
    fm.write_file(node["id"], b"content to snapshot")

    def boom(*args, **kwargs):
        raise OSError("disk full (simulated)")

    monkeypatch.setattr(fops, "write_snapshot_atomic", boom)

    with pytest.raises(OSError):
        vc.save_version(node["id"], "will fail")

    # the write never happened, so create_version was never even
    # called - no row should exist for it
    assert vc.db.list_versions(node["id"]) == []


def test_database_insert_failure_rolls_back_the_written_snapshot(fm, vc, root_id, monkeypatch):
    node = fm.create_file(root_id, "notes.txt")
    fm.write_file(node["id"], b"content to snapshot")

    def boom(*args, **kwargs):
        raise sqlite3.DatabaseError("simulated insert failure")

    monkeypatch.setattr(vc.db, "create_version", boom)

    with pytest.raises(sqlite3.DatabaseError):
        vc.save_version(node["id"], "will fail")

    # no orphaned database row
    assert vc.db.list_versions(node["id"]) == []
    # the snapshot bytes that were written before the failed insert
    # must have been cleaned up too - not left dangling on disk
    with pytest.raises(FileNotFoundError):
        fops.read_snapshot(vc.snapshots_dir, node["id"], 1)
    # and the next real attempt gets a clean version_number 1 again,
    # confirming nothing was left reserved behind the scenes
    assert vc.db.peek_next_version_number(node["id"]) == 1


def test_restore_aborts_cleanly_if_the_safety_snapshot_write_fails(fm, vc, root_id, monkeypatch):
    node = fm.create_file(root_id, "notes.txt")
    fm.write_file(node["id"], b"version one")
    v1 = vc.save_version(node["id"], "v1")
    fm.write_file(node["id"], b"unsaved current edits")

    def boom(*args, **kwargs):
        raise OSError("disk full (simulated)")

    monkeypatch.setattr(fops, "write_snapshot_atomic", boom)

    with pytest.raises(OSError):
        vc.restore_version(node["id"], v1["version_number"])

    # the safety snapshot failed before the restore's write_file ever
    # ran, so the file's actual content must be untouched
    assert fm.read_file(node["id"]) == b"unsaved current edits"
    # and no safety version was recorded for a snapshot that was never
    # actually written
    assert vc.list_versions(node["id"]) == [v1]
