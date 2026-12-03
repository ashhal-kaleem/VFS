"""Low-level physical file I/O for VFS's storage areas.

Every function here takes a node id (an int assigned by
database.db_manager) and a base directory - never a free-form path or
filename string. The on-disk filename is always exactly str(node_id),
so a user-supplied name can never reach the filesystem layer and
there is no path-traversal surface to exploit in the first place.
_resolve_within() still double-checks the resolved path explicitly, as
defense in depth.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import stat
from pathlib import Path

from os_layer.file_lock import file_lock


class StoragePathError(Exception):
    """Raised if a resolved path would fall outside its intended
    storage directory. Should be unreachable given int-only node ids -
    checked explicitly anyway, as defense in depth."""


def _resolve_within(base_dir: Path, node_id: int) -> Path:
    base_dir = base_dir.resolve()
    target = (base_dir / str(node_id)).resolve()
    if target.parent != base_dir:
        raise StoragePathError(f"resolved path {target} escapes {base_dir}")
    return target


def _lock_path(base_dir: Path, node_id: int) -> Path:
    return base_dir / ".locks" / f"{node_id}.lock"


def sha256_of(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def exists(base_dir: Path, node_id: int) -> bool:
    return _resolve_within(base_dir, node_id).exists()


def read_bytes(base_dir: Path, node_id: int) -> bytes:
    path = _resolve_within(base_dir, node_id)
    with file_lock(_lock_path(base_dir, node_id)):
        return path.read_bytes()


def write_bytes_atomic(base_dir: Path, node_id: int, data: bytes) -> str:
    """Write data for node_id atomically: to a temp file in the same
    directory, fsync'd, then moved into place with os.replace(). A
    crash mid-write leaves either the untouched old file or the
    complete new one - never a half-written file. Returns the new
    content's SHA-256 hex digest.
    """
    base_dir.mkdir(parents=True, exist_ok=True)
    target = _resolve_within(base_dir, node_id)
    tmp_path = target.with_name(f".{node_id}.tmp")

    with file_lock(_lock_path(base_dir, node_id)):
        with open(tmp_path, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, target)

    return sha256_of(data)


def delete_file(base_dir: Path, node_id: int) -> None:
    path = _resolve_within(base_dir, node_id)
    with file_lock(_lock_path(base_dir, node_id)):
        path.unlink(missing_ok=True)


def move_between(src_base: Path, dest_base: Path, node_id: int) -> None:
    """Atomically move a node's physical file from one storage area to
    another - e.g. storage/files -> storage/trash and back - keyed by
    the same id in both places. os.replace() is atomic as long as both
    paths are on the same filesystem, which they are here since both
    live under the same storage/ root."""
    dest_base.mkdir(parents=True, exist_ok=True)
    src_path = _resolve_within(src_base, node_id)
    dest_path = _resolve_within(dest_base, node_id)
    with file_lock(_lock_path(src_base, node_id)):
        os.replace(src_path, dest_path)


# -- version snapshots --------------------------------------------------
# Snapshots live at storage/snapshots/<node_id>/<version_number>, one
# level deeper than storage/files/<node_id>, but keyed the same
# int-only way - these just scope the existing primitives to a
# per-node subdirectory rather than introducing a new path scheme.

def write_snapshot_atomic(
    snapshots_dir: Path, node_id: int, version_number: int, data: bytes
) -> str:
    node_dir = snapshots_dir / str(node_id)
    return write_bytes_atomic(node_dir, version_number, data)


def read_snapshot(snapshots_dir: Path, node_id: int, version_number: int) -> bytes:
    node_dir = snapshots_dir / str(node_id)
    return read_bytes(node_dir, version_number)


def delete_snapshot(snapshots_dir: Path, node_id: int, version_number: int) -> None:
    node_dir = snapshots_dir / str(node_id)
    delete_file(node_dir, version_number)


def delete_node_snapshots(snapshots_dir: Path, node_id: int) -> None:
    """Remove every snapshot ever taken of node_id - its whole
    storage/snapshots/<node_id>/ subtree, if it exists at all. Used
    when a file is permanently deleted: without this, the version
    rows disappear (ON DELETE CASCADE on nodes.id) but the snapshot
    bytes would stay on disk forever with no row left to explain them,
    and the next integrity audit would report each one as an
    orphaned_snapshot. Locked at the node level (distinct from the
    per-version-number lock write_snapshot_atomic uses under
    node_dir/.locks) so this can't race a snapshot write for the same
    node. A no-op if the node never had any snapshots."""
    node_dir = snapshots_dir / str(node_id)
    with file_lock(_lock_path(snapshots_dir, node_id)):
        if node_dir.exists():
            shutil.rmtree(node_dir)


# -- Stage 5: integrity / OS-level introspection -------------------------
# Read-only helpers for core.integrity. These never modify anything -
# they only look at what's actually on disk, which is the whole point
# of an integrity audit (checking reality against the database, not
# trusting either side blindly).

def get_metadata(base_dir: Path, node_id: int) -> dict:
    """Linux permission bits and ownership for a stored node's actual
    physical file - VFS never changes permissions itself, this is
    purely for reporting what's really there."""
    path = _resolve_within(base_dir, node_id)
    st = path.stat()
    return {
        "mode": oct(stat.S_IMODE(st.st_mode)),
        "uid": st.st_uid,
        "gid": st.st_gid,
        "size_bytes": st.st_size,
        "mtime": st.st_mtime,
    }


def list_stored_ids(base_dir: Path) -> list:
    """Every node (or version) id actually present on disk directly
    under base_dir - i.e. every top-level entry whose name is a plain
    non-negative integer. Ignores the .locks directory and any
    leftover .<id>.tmp file from an interrupted atomic write (a hard
    crash mid-write could in theory leave one behind - write_replace's
    own os.replace step means a *completed* write never does). Used by
    core.integrity to find bytes on disk with no matching database
    row."""
    if not base_dir.exists():
        return []
    return sorted(
        int(entry.name)
        for entry in base_dir.iterdir()
        if entry.is_file() and entry.name.isdigit()
    )


def list_snapshot_node_dirs(snapshots_dir: Path) -> list:
    """Every node id that has a snapshot subdirectory on disk at all -
    used to find whole snapshot histories left behind for a node that
    no longer has a corresponding database row."""
    if not snapshots_dir.exists():
        return []
    return sorted(
        int(entry.name)
        for entry in snapshots_dir.iterdir()
        if entry.is_dir() and entry.name.isdigit()
    )


def _quarantine_lock_path(quarantine_dir: Path, source: Path) -> Path:
    # An orphaned file has no node id to lock by - it isn't tracked by
    # the database at all - so the lock is derived from the source
    # path's own identity instead, the same way _lock_path() derives
    # one from a node id for every other locked operation in this file.
    key = hashlib.sha256(str(source).encode()).hexdigest()
    return quarantine_dir / ".locks" / f"{key}.lock"


def move_to_quarantine(source: Path, quarantine_dir: Path) -> Path:
    """Atomically move an arbitrary on-disk file into quarantine_dir,
    picking a non-colliding destination name, under an exclusive lock
    keyed to the source file's own resolved path. Guards against two
    concurrent quarantine attempts on the same orphan racing each
    other - one succeeds, the other finds the source already gone
    (checked again here, under the lock, not just by whatever caller
    looked at it earlier) and raises FileNotFoundError rather than
    silently clobbering the first move's destination-name choice.
    os.replace() keeps the final move itself atomic, same as every
    other move in this module."""
    source = source.resolve()
    quarantine_dir.mkdir(parents=True, exist_ok=True)
    lock_path = _quarantine_lock_path(quarantine_dir, source)

    with file_lock(lock_path):
        if not source.is_file():
            raise FileNotFoundError(f"{source} does not exist or is not a file")
        dest = quarantine_dir / source.name
        counter = 1
        while dest.exists():
            dest = quarantine_dir / f"{source.name}.{counter}"
            counter += 1
        os.replace(source, dest)
        return dest
