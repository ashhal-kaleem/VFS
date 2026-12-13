"""Tests for core.integrity.IntegrityChecker - SHA-256 auditing of
stored files and snapshots, orphan/misplaced-file detection, Linux
permission introspection, and the conservative recovery actions
(restore-from-version, resync, quarantine)."""

import stat
import threading
from pathlib import Path

import pytest

from core.file_manager import FileManager
from core.integrity import IntegrityChecker, IntegrityError, NothingToRecoverError
from core.version_control import VersionControl
from database.db_manager import DatabaseManager, NodeNotFoundError


@pytest.fixture
def setup(tmp_path):
    db = DatabaseManager(tmp_path / "vfs.db")
    fm = FileManager(db, tmp_path / "storage")
    vc = VersionControl(db, fm, tmp_path / "storage" / "snapshots")
    ic = IntegrityChecker(db, tmp_path / "storage")
    yield db, fm, vc, ic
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
def ic(setup):
    return setup[3]


@pytest.fixture
def root_id(db):
    return db.get_root_id()


def status_for(entries, node_id):
    return next(e for e in entries if e["node_id"] == node_id)["status"]


# -- check_files -------------------------------------------------------

def test_check_files_reports_ok_for_untouched_file(fm, ic, root_id):
    node = fm.create_file(root_id, "notes.txt")
    fm.write_file(node["id"], b"content")

    results = ic.check_files()

    assert status_for(results, node["id"]) == "ok"


def test_check_files_detects_missing_file(fm, ic, root_id, tmp_path):
    node = fm.create_file(root_id, "notes.txt")
    fm.write_file(node["id"], b"content")
    (tmp_path / "storage" / "files" / str(node["id"])).unlink()

    results = ic.check_files()

    assert status_for(results, node["id"]) == "missing"


def test_check_files_detects_externally_modified_file(fm, ic, root_id, tmp_path):
    node = fm.create_file(root_id, "notes.txt")
    fm.write_file(node["id"], b"original content")
    # bypass FileManager entirely, like an external editor would
    (tmp_path / "storage" / "files" / str(node["id"])).write_bytes(b"tampered bytes")

    results = ic.check_files()
    entry = next(e for e in results if e["node_id"] == node["id"])

    assert entry["status"] == "modified"
    assert entry["actual_sha256"] != entry["expected_sha256"]


def test_check_files_follows_trashed_files_into_the_trash_dir(fm, ic, root_id):
    node = fm.create_file(root_id, "notes.txt")
    fm.write_file(node["id"], b"content")
    fm.delete_file(node["id"])

    results = ic.check_files()

    assert status_for(results, node["id"]) == "ok"


# -- check_snapshots -----------------------------------------------------

def test_check_snapshots_reports_ok_for_untouched_snapshot(fm, vc, ic, root_id):
    node = fm.create_file(root_id, "notes.txt")
    fm.write_file(node["id"], b"content")
    vc.save_version(node["id"], "checkpoint")

    results = ic.check_snapshots()

    assert all(e["status"] == "ok" for e in results if e["node_id"] == node["id"])


def test_check_snapshots_detects_missing_snapshot(fm, vc, ic, root_id, tmp_path):
    node = fm.create_file(root_id, "notes.txt")
    fm.write_file(node["id"], b"content")
    v1 = vc.save_version(node["id"], "checkpoint")
    (tmp_path / "storage" / "snapshots" / str(node["id"]) / str(v1["version_number"])).unlink()

    results = ic.check_snapshots()
    entry = next(e for e in results if e["node_id"] == node["id"])

    assert entry["status"] == "missing"


def test_check_snapshots_detects_corrupted_snapshot(fm, vc, ic, root_id, tmp_path):
    node = fm.create_file(root_id, "notes.txt")
    fm.write_file(node["id"], b"content")
    v1 = vc.save_version(node["id"], "checkpoint")
    snap_path = tmp_path / "storage" / "snapshots" / str(node["id"]) / str(v1["version_number"])
    snap_path.write_bytes(b"corrupted bytes")

    results = ic.check_snapshots()
    entry = next(e for e in results if e["node_id"] == node["id"])

    assert entry["status"] == "corrupted"
    assert entry["version_type"] == "manual"


# -- find_orphaned_files -------------------------------------------------

def test_find_orphaned_files_detects_stray_file_with_no_node(fm, ic, root_id, tmp_path):
    (tmp_path / "storage" / "files").mkdir(parents=True, exist_ok=True)
    (tmp_path / "storage" / "files" / "99999").write_bytes(b"nobody owns this")

    orphans = ic.find_orphaned_files()

    assert any(
        o["kind"] == "orphaned_file" and o["node_id"] == 99999 for o in orphans
    )


def test_find_orphaned_files_detects_stray_trash_file(fm, ic, root_id, tmp_path):
    (tmp_path / "storage" / "trash").mkdir(parents=True, exist_ok=True)
    (tmp_path / "storage" / "trash" / "88888").write_bytes(b"stray")

    orphans = ic.find_orphaned_files()

    assert any(
        o["kind"] == "orphaned_file" and o["area"] == "trash" and o["node_id"] == 88888
        for o in orphans
    )


def test_find_orphaned_files_detects_stray_snapshot(fm, vc, ic, root_id, tmp_path):
    node = fm.create_file(root_id, "notes.txt")
    fm.write_file(node["id"], b"content")
    vc.save_version(node["id"], "v1")
    # a snapshot file with a version_number nothing in the database has
    stray = tmp_path / "storage" / "snapshots" / str(node["id"]) / "999"
    stray.write_bytes(b"stray snapshot bytes")

    orphans = ic.find_orphaned_files()

    assert any(
        o["kind"] == "orphaned_snapshot" and o["node_id"] == node["id"]
        and o["version_number"] == 999
        for o in orphans
    )


def test_find_orphaned_files_detects_misplaced_file(fm, ic, root_id, tmp_path):
    """A file whose bytes sit in storage/files while the database says
    it's trashed - or vice versa - should never happen given
    FileManager's own rollback-on-failure, but an external move
    directly on disk can still produce it."""
    node = fm.create_file(root_id, "notes.txt")
    fm.write_file(node["id"], b"content")
    fm.delete_file(node["id"])  # now trashed: bytes live under storage/trash

    # simulate something external copying it back into storage/files
    # without going through VFS at all
    data = (tmp_path / "storage" / "trash" / str(node["id"])).read_bytes()
    (tmp_path / "storage" / "files" / str(node["id"])).write_bytes(data)

    orphans = ic.find_orphaned_files()

    assert any(
        o["kind"] == "misplaced_file" and o["node_id"] == node["id"]
        and o["area"] == "files" and o["expected_area"] == "trash"
        for o in orphans
    )


def test_find_orphaned_files_reports_nothing_for_a_clean_store(fm, vc, root_id, ic):
    node = fm.create_file(root_id, "notes.txt")
    fm.write_file(node["id"], b"content")
    vc.save_version(node["id"], "v1")

    assert ic.find_orphaned_files() == []


# -- full_audit ------------------------------------------------------

def test_full_audit_summary_counts_match_detail_lists(fm, vc, ic, root_id, tmp_path):
    ok_node = fm.create_file(root_id, "ok.txt")
    fm.write_file(ok_node["id"], b"fine")

    missing_node = fm.create_file(root_id, "missing.txt")
    fm.write_file(missing_node["id"], b"gone")
    (tmp_path / "storage" / "files" / str(missing_node["id"])).unlink()

    (tmp_path / "storage" / "files").mkdir(parents=True, exist_ok=True)
    (tmp_path / "storage" / "files" / "77777").write_bytes(b"orphan")

    report = ic.full_audit()

    assert report["summary"]["files_ok"] == 1
    assert report["summary"]["files_missing"] == 1
    assert report["summary"]["orphaned_files"] == 1
    assert len(report["files"]) == 2
    assert any(o["node_id"] == 77777 for o in report["orphans"])


# -- Linux permissions / metadata -----------------------------------

def test_get_file_metadata_reports_real_permission_bits(fm, ic, root_id, tmp_path):
    node = fm.create_file(root_id, "notes.txt")
    fm.write_file(node["id"], b"content")
    path = tmp_path / "storage" / "files" / str(node["id"])
    path.chmod(0o640)

    meta = ic.get_file_metadata(node["id"])

    assert meta["mode"] == oct(stat.S_IMODE(0o640))
    assert meta["size_bytes"] == len(b"content")


def test_get_file_metadata_rejects_unknown_node(ic):
    with pytest.raises(NodeNotFoundError):
        ic.get_file_metadata(424242)


# -- recovery: missing files -----------------------------------------

def test_recover_missing_file_restores_from_latest_version(fm, vc, ic, root_id, tmp_path):
    node = fm.create_file(root_id, "notes.txt")
    fm.write_file(node["id"], b"version one")
    vc.save_version(node["id"], "v1")
    fm.write_file(node["id"], b"version two")
    vc.save_version(node["id"], "v2")
    (tmp_path / "storage" / "files" / str(node["id"])).unlink()

    ic.recover_missing_file(node["id"])

    assert fm.read_file(node["id"]) == b"version two"
    assert status_for(ic.check_files(), node["id"]) == "ok"


def test_recover_missing_file_raises_when_no_version_exists(fm, ic, root_id, tmp_path):
    node = fm.create_file(root_id, "notes.txt")
    fm.write_file(node["id"], b"never versioned")
    (tmp_path / "storage" / "files" / str(node["id"])).unlink()

    with pytest.raises(NothingToRecoverError):
        ic.recover_missing_file(node["id"])


def test_recover_missing_file_rejects_a_file_that_is_not_missing(fm, ic, root_id):
    node = fm.create_file(root_id, "notes.txt")
    fm.write_file(node["id"], b"present")

    with pytest.raises(IntegrityError):
        ic.recover_missing_file(node["id"])


# -- recovery: modified files -----------------------------------------

def test_resync_modified_file_accepts_external_change_as_current(fm, ic, root_id, tmp_path):
    node = fm.create_file(root_id, "notes.txt")
    fm.write_file(node["id"], b"original")
    (tmp_path / "storage" / "files" / str(node["id"])).write_bytes(b"externally edited")

    ic.resync_modified_file(node["id"])

    assert status_for(ic.check_files(), node["id"]) == "ok"
    assert fm.read_file(node["id"]) == b"externally edited"


def test_resync_modified_file_rejects_a_file_that_was_not_modified(fm, ic, root_id):
    node = fm.create_file(root_id, "notes.txt")
    fm.write_file(node["id"], b"untouched")

    with pytest.raises(IntegrityError):
        ic.resync_modified_file(node["id"])


# -- recovery: orphan quarantine --------------------------------------

def test_quarantine_orphan_requires_confirm(fm, ic, root_id, tmp_path):
    (tmp_path / "storage" / "files").mkdir(parents=True, exist_ok=True)
    stray = tmp_path / "storage" / "files" / "55555"
    stray.write_bytes(b"orphan")

    with pytest.raises(IntegrityError):
        ic.quarantine_orphan(str(stray))

    assert stray.exists()  # nothing happened without confirm


def test_quarantine_orphan_moves_file_aside_without_deleting_it(fm, ic, root_id, tmp_path):
    (tmp_path / "storage" / "files").mkdir(parents=True, exist_ok=True)
    stray = tmp_path / "storage" / "files" / "55555"
    stray.write_bytes(b"orphan data")

    dest = ic.quarantine_orphan(str(stray), confirm=True)

    assert not stray.exists()
    assert Path(dest).read_bytes() == b"orphan data"
    assert ic.find_orphaned_files() == []


def test_quarantine_orphan_rejects_a_path_outside_storage_root(ic, tmp_path):
    outside = tmp_path / "not_in_storage.txt"
    outside.write_bytes(b"irrelevant")

    with pytest.raises(IntegrityError):
        ic.quarantine_orphan(str(outside), confirm=True)


# -- Stage 5 follow-up: locking and DB-failure consistency ------------

def test_concurrent_quarantine_of_the_same_orphan_only_one_wins(fm, ic, root_id, tmp_path):
    """Two callers racing to quarantine the exact same orphan path -
    the lock in os_layer.move_to_quarantine must fully serialize them,
    so exactly one move succeeds and the other finds nothing left to
    move (never two files silently created in quarantine, and never
    a crash from both touching the source at once)."""
    (tmp_path / "storage" / "files").mkdir(parents=True, exist_ok=True)
    stray = tmp_path / "storage" / "files" / "66666"
    stray.write_bytes(b"orphan data")

    results = []
    errors = []

    def attempt():
        try:
            results.append(ic.quarantine_orphan(str(stray), confirm=True))
        except IntegrityError as exc:
            errors.append(exc)

    threads = [threading.Thread(target=attempt) for _ in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert len(results) == 1  # exactly one thread actually moved it
    assert len(errors) == 4  # the rest found it already gone
    quarantined = [
        p for p in (tmp_path / "storage" / "quarantine").iterdir()
        if p.is_file()
    ]
    assert len(quarantined) == 1  # never duplicated


def test_recover_missing_file_rolls_back_the_write_if_the_database_update_fails(
    fm, vc, ic, root_id, tmp_path, monkeypatch
):
    node = fm.create_file(root_id, "notes.txt")
    fm.write_file(node["id"], b"version one")
    vc.save_version(node["id"], "v1")
    (tmp_path / "storage" / "files" / str(node["id"])).unlink()

    def boom(*args, **kwargs):
        raise RuntimeError("simulated database failure")

    monkeypatch.setattr(ic.db, "update_content_metadata", boom)

    with pytest.raises(RuntimeError):
        ic.recover_missing_file(node["id"])

    # the physical write was rolled back - file is still "missing",
    # not present-with-stale-metadata, so the audit stays truthful
    # and a retry (once the database is healthy again) is safe
    assert status_for(ic.check_files(), node["id"]) == "missing"


def test_resync_modified_file_leaves_nothing_changed_if_the_database_update_fails(
    fm, ic, root_id, tmp_path, monkeypatch
):
    node = fm.create_file(root_id, "notes.txt")
    fm.write_file(node["id"], b"original")
    (tmp_path / "storage" / "files" / str(node["id"])).write_bytes(b"externally edited")

    def boom(*args, **kwargs):
        raise RuntimeError("simulated database failure")

    monkeypatch.setattr(ic.db, "update_content_metadata", boom)

    with pytest.raises(RuntimeError):
        ic.resync_modified_file(node["id"])

    # nothing physical was ever touched by this method, so the file
    # is exactly where it started: still flagged 'modified', not lost
    # or duplicated
    assert status_for(ic.check_files(), node["id"]) == "modified"
    assert (tmp_path / "storage" / "files" / str(node["id"])).read_bytes() == b"externally edited"


def test_permanently_deleting_a_versioned_file_leaves_no_orphaned_snapshots(
    fm, vc, ic, root_id, tmp_path
):
    # Regression test: permanently_delete used to remove the file's
    # bytes and its database row (which cascades the version rows)
    # but never touched storage/snapshots/<node_id>/, so every
    # snapshot of a permanently-deleted versioned file turned into a
    # reported orphan the moment the version row disappeared.
    node = fm.create_file(root_id, "notes.txt")
    fm.write_file(node["id"], b"version one")
    vc.save_version(node["id"], "v1")
    fm.write_file(node["id"], b"version two")
    vc.save_version(node["id"], "v2")

    snapshot_dir = tmp_path / "storage" / "snapshots" / str(node["id"])
    assert snapshot_dir.exists()
    assert len(list(snapshot_dir.glob("[0-9]*"))) == 2

    fm.delete_file(node["id"])
    fm.permanently_delete(node["id"], confirm=True)

    assert not snapshot_dir.exists()
    orphans = ic.find_orphaned_files()
    assert orphans == []


def test_permanently_deleting_a_directory_cleans_up_its_files_snapshots(
    fm, vc, ic, root_id, tmp_path
):
    folder = fm.create_directory(root_id, "project")
    node = fm.create_file(folder["id"], "a.txt")
    fm.write_file(node["id"], b"hello")
    vc.save_version(node["id"], "v1")

    fm.delete_directory(folder["id"])
    fm.permanently_delete(folder["id"], confirm=True)

    snapshot_dir = tmp_path / "storage" / "snapshots" / str(node["id"])
    assert not snapshot_dir.exists()
    assert ic.find_orphaned_files() == []
