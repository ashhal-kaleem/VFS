"""Tests for os_layer: atomic writes, safe paths, and locking - all
against pytest's tmp_path, never the real storage/ directory.
"""

import fcntl
import stat
import threading

import pytest

from os_layer import file_operations as fops
from os_layer.file_lock import FileLockTimeoutError, file_lock


@pytest.fixture
def base_dir(tmp_path):
    d = tmp_path / "files"
    d.mkdir()
    return d


def test_write_then_read_roundtrip(base_dir):
    fops.write_bytes_atomic(base_dir, 1, b"hello world")
    assert fops.read_bytes(base_dir, 1) == b"hello world"


def test_write_returns_correct_sha256(base_dir):
    digest = fops.write_bytes_atomic(base_dir, 1, b"hello world")
    assert digest == fops.sha256_of(b"hello world")


def test_write_fully_replaces_previous_content(base_dir):
    fops.write_bytes_atomic(base_dir, 1, b"first version, quite long")
    fops.write_bytes_atomic(base_dir, 1, b"second")
    assert fops.read_bytes(base_dir, 1) == b"second"  # not "secondersion..."


def test_write_leaves_no_temp_file_behind(base_dir):
    fops.write_bytes_atomic(base_dir, 1, b"data")
    leftovers = [p.name for p in base_dir.iterdir() if p.name.startswith(".")]
    assert ".1.tmp" not in leftovers


def test_delete_file_removes_it(base_dir):
    fops.write_bytes_atomic(base_dir, 1, b"data")
    assert fops.exists(base_dir, 1)
    fops.delete_file(base_dir, 1)
    assert not fops.exists(base_dir, 1)


def test_delete_missing_file_does_not_raise(base_dir):
    fops.delete_file(base_dir, 999)  # never existed


def test_move_between_transfers_content(tmp_path):
    files_dir = tmp_path / "files"
    trash_dir = tmp_path / "trash"
    files_dir.mkdir()
    fops.write_bytes_atomic(files_dir, 1, b"payload")

    fops.move_between(files_dir, trash_dir, 1)

    assert not fops.exists(files_dir, 1)
    assert fops.exists(trash_dir, 1)
    assert fops.read_bytes(trash_dir, 1) == b"payload"


class _EvilId(int):
    """An int subclass that lies about its own string form, used only
    to prove _resolve_within()'s traversal guard actually fires - real
    node ids always come from db_manager and can never do this."""

    def __str__(self):
        return "../evil"


def test_resolve_within_rejects_a_path_that_would_escape_base_dir(base_dir):
    with pytest.raises(fops.StoragePathError):
        fops._resolve_within(base_dir, _EvilId(1))


def test_lock_blocks_a_second_concurrent_acquisition(tmp_path):
    lock_path = tmp_path / "1.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)

    holder_fd = open(lock_path, "a+")
    fcntl.flock(holder_fd, fcntl.LOCK_EX)
    try:
        with pytest.raises(FileLockTimeoutError):
            with file_lock(lock_path, timeout=0.1):
                pass  # should never get here - lock is already held
    finally:
        fcntl.flock(holder_fd, fcntl.LOCK_UN)
        holder_fd.close()


def test_lock_is_released_after_the_with_block(tmp_path):
    lock_path = tmp_path / "1.lock"
    with file_lock(lock_path):
        pass

    # Now that it's released, acquiring it again (even non-blocking)
    # must succeed immediately.
    with file_lock(lock_path, timeout=0.1):
        pass


# -- version snapshots (storage/snapshots/<node_id>/<version_number>) --

def test_snapshot_write_read_roundtrip(tmp_path):
    snapshots_dir = tmp_path / "snapshots"
    fops.write_snapshot_atomic(snapshots_dir, node_id=7, version_number=1, data=b"v1 content")
    assert fops.read_snapshot(snapshots_dir, 7, 1) == b"v1 content"


def test_snapshot_versions_of_same_node_do_not_collide(tmp_path):
    snapshots_dir = tmp_path / "snapshots"
    fops.write_snapshot_atomic(snapshots_dir, 7, 1, b"first")
    fops.write_snapshot_atomic(snapshots_dir, 7, 2, b"second")
    assert fops.read_snapshot(snapshots_dir, 7, 1) == b"first"
    assert fops.read_snapshot(snapshots_dir, 7, 2) == b"second"


def test_snapshot_same_version_number_different_nodes_do_not_collide(tmp_path):
    snapshots_dir = tmp_path / "snapshots"
    fops.write_snapshot_atomic(snapshots_dir, 7, 1, b"node seven's v1")
    fops.write_snapshot_atomic(snapshots_dir, 9, 1, b"node nine's v1")
    assert fops.read_snapshot(snapshots_dir, 7, 1) == b"node seven's v1"
    assert fops.read_snapshot(snapshots_dir, 9, 1) == b"node nine's v1"


def test_delete_snapshot_removes_just_that_one(tmp_path):
    snapshots_dir = tmp_path / "snapshots"
    fops.write_snapshot_atomic(snapshots_dir, 7, 1, b"first")
    fops.write_snapshot_atomic(snapshots_dir, 7, 2, b"second")

    fops.delete_snapshot(snapshots_dir, 7, 1)

    with pytest.raises(FileNotFoundError):
        fops.read_snapshot(snapshots_dir, 7, 1)
    assert fops.read_snapshot(snapshots_dir, 7, 2) == b"second"


# -- Stage 5: concurrent writes, metadata, disk-listing helpers -------

def test_concurrent_writes_to_the_same_node_never_interleave(base_dir):
    """Many threads hammering write_bytes_atomic on the SAME node id at
    once - the lock must fully serialize them, so the file on disk is
    always exactly one thread's complete payload, never a mix of two.
    """
    payloads = [f"payload-{i}-{'x' * 50}".encode() for i in range(20)]
    errors = []

    def write_one(data):
        try:
            fops.write_bytes_atomic(base_dir, 1, data)
        except Exception as exc:  # pragma: no cover - failure path only
            errors.append(exc)

    threads = [threading.Thread(target=write_one, args=(p,)) for p in payloads]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert errors == []
    final = fops.read_bytes(base_dir, 1)
    assert final in payloads  # never a torn/interleaved mix of two


def test_concurrent_reads_during_writes_never_see_a_torn_file(base_dir):
    """A reader racing a writer on the same node must always see either
    the old complete content or the new complete content - read_bytes
    takes the same lock as write_bytes_atomic, so a half-written file
    is never observable."""
    fops.write_bytes_atomic(base_dir, 1, b"A" * 500)
    observed = []
    stop = threading.Event()

    def writer():
        for _ in range(30):
            fops.write_bytes_atomic(base_dir, 1, b"B" * 500)
            fops.write_bytes_atomic(base_dir, 1, b"A" * 500)
        stop.set()

    def reader():
        while not stop.is_set():
            data = fops.read_bytes(base_dir, 1)
            observed.append(data)

    t_writer = threading.Thread(target=writer)
    t_reader = threading.Thread(target=reader)
    t_writer.start()
    t_reader.start()
    t_writer.join()
    t_reader.join()

    # every single observation must be one full, uniform payload -
    # never a cut-and-mixed combination of "A"s and "B"s
    assert all(data in (b"A" * 500, b"B" * 500) for data in observed)


def test_get_metadata_reports_permission_bits_and_size(base_dir):
    fops.write_bytes_atomic(base_dir, 1, b"hello")
    (base_dir / "1").chmod(0o640)

    meta = fops.get_metadata(base_dir, 1)

    assert meta["mode"] == oct(stat.S_IMODE(0o640))
    assert meta["size_bytes"] == len(b"hello")
    assert "uid" in meta and "gid" in meta and "mtime" in meta


def test_list_stored_ids_lists_only_plain_integer_filenames(base_dir):
    fops.write_bytes_atomic(base_dir, 1, b"a")
    fops.write_bytes_atomic(base_dir, 2, b"b")
    (base_dir / ".5.tmp").write_bytes(b"leftover temp file, not a real id")
    (base_dir / ".locks").mkdir(exist_ok=True)

    assert fops.list_stored_ids(base_dir) == [1, 2]


def test_list_stored_ids_on_a_directory_that_does_not_exist_yet(tmp_path):
    assert fops.list_stored_ids(tmp_path / "does_not_exist") == []


def test_list_snapshot_node_dirs_lists_only_node_subdirectories(tmp_path):
    snapshots_dir = tmp_path / "snapshots"
    fops.write_snapshot_atomic(snapshots_dir, 7, 1, b"data")
    fops.write_snapshot_atomic(snapshots_dir, 9, 1, b"data")
    (snapshots_dir / "not_a_node_id").mkdir()

    assert fops.list_snapshot_node_dirs(snapshots_dir) == [7, 9]
