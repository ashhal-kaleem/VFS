"""Integrity auditing and OS-level introspection for VFS.

Three things can legitimately drift apart over the app's lifetime:

  - a file node's database row vs. the bytes actually on disk at
    storage/files|trash/<id> (missing, or silently modified outside
    VFS - e.g. edited directly in a text editor, or restored from an
    external backup)
  - a version row vs. its immutable snapshot bytes at
    storage/snapshots/<node_id>/<version_number> (missing, or
    corrupted/tampered with since it was written)
  - bytes sitting on disk with no database row pointing at them at
    all (orphaned - left behind by something outside VFS, or by a
    crash deep enough to escape the rollback-on-failure paths already
    built into FileManager and VersionControl)

This module only ever *reports* these; it never silently repairs or
deletes anything on its own. Recovery actions here are explicit, one
at a time, and conservative: restoring a missing file falls back to
version history (and says plainly when there's nothing to fall back
to), accepting an external edit as the new "current" state is a
deliberate resync call rather than an automatic revert, and an
orphaned file is quarantined - moved aside, never deleted outright -
the same way FileManager.permanently_delete requires an explicit
confirm=True for anything irreversible.
"""

from __future__ import annotations

from pathlib import Path
from typing import Union

from database.db_manager import DatabaseManager, NodeNotFoundError
from os_layer import file_operations as fops


class IntegrityError(Exception):
    """Base class for integrity-module errors."""


class NothingToRecoverError(IntegrityError):
    """Raised when asked to recover a file that has no saved version
    to fall back to - there is genuinely nothing that can be done
    automatically, and that has to be reported honestly rather than
    papered over with an empty file."""


class IntegrityChecker:
    def __init__(self, db: DatabaseManager, storage_root: Path):
        self.db = db
        self.storage_root = Path(storage_root)
        self.files_dir = self.storage_root / "files"
        self.trash_dir = self.storage_root / "trash"
        self.snapshots_dir = self.storage_root / "snapshots"
        self.quarantine_dir = self.storage_root / "quarantine"

    # -- files -------------------------------------------------------

    def check_files(self) -> list:
        """One entry per file node (trashed or not), each with a
        'status' of 'ok', 'missing' (bytes gone from where the
        database says they should be), or 'modified' (bytes present
        but their SHA-256 no longer matches current_sha256 - changed
        by something other than FileManager.write_file)."""
        results = []
        for node in self.db.list_all(include_trashed=True):
            if node["type"] != "file":
                continue
            base_dir = self.trash_dir if node["is_trashed"] else self.files_dir
            entry = {
                "node_id": node["id"],
                "name": node["name"],
                "is_trashed": bool(node["is_trashed"]),
            }
            if not fops.exists(base_dir, node["id"]):
                entry["status"] = "missing"
            else:
                actual_sha = fops.sha256_of(fops.read_bytes(base_dir, node["id"]))
                if actual_sha != node["current_sha256"]:
                    entry["status"] = "modified"
                    entry["expected_sha256"] = node["current_sha256"]
                    entry["actual_sha256"] = actual_sha
                else:
                    entry["status"] = "ok"
            results.append(entry)
        return results

    # -- snapshots -----------------------------------------------------

    def check_snapshots(self) -> list:
        """One entry per version row, each with a 'status' of 'ok',
        'missing', or 'corrupted' (bytes present but their SHA-256 no
        longer matches what was recorded when the snapshot was
        created). core.version_control.get_version_content does this
        same check for a single read, raising immediately; this does
        it for every version at once, as a bulk scan that never
        raises - a single corrupted snapshot shouldn't stop the audit
        from reporting everything else."""
        results = []
        for version in self.db.list_all_versions():
            node_id = version["node_id"]
            vnum = version["version_number"]
            entry = {
                "node_id": node_id,
                "version_number": vnum,
                "version_type": version["version_type"],
            }
            if not fops.exists(self.snapshots_dir / str(node_id), vnum):
                entry["status"] = "missing"
            else:
                data = fops.read_snapshot(self.snapshots_dir, node_id, vnum)
                actual_sha = fops.sha256_of(data)
                if actual_sha != version["sha256"]:
                    entry["status"] = "corrupted"
                    entry["expected_sha256"] = version["sha256"]
                    entry["actual_sha256"] = actual_sha
                else:
                    entry["status"] = "ok"
            results.append(entry)
        return results

    # -- orphans -------------------------------------------------------

    def find_orphaned_files(self) -> list:
        """Bytes physically on disk with no database row that explains
        them - in storage/files, storage/trash, or storage/snapshots.
        Also flags a file whose storage location disagrees with its
        node's is_trashed flag ('misplaced') - that invariant should
        always hold given FileManager's rollback-on-failure, so seeing
        it break means something external touched storage/ directly."""
        results = []
        all_nodes = {n["id"]: n for n in self.db.list_all(include_trashed=True)}

        for base_dir, area in ((self.files_dir, "files"), (self.trash_dir, "trash")):
            for node_id in fops.list_stored_ids(base_dir):
                node = all_nodes.get(node_id)
                if node is None or node["type"] != "file":
                    results.append({
                        "kind": "orphaned_file", "area": area, "node_id": node_id,
                        "path": str(base_dir / str(node_id)),
                    })
                else:
                    expected_area = "trash" if node["is_trashed"] else "files"
                    if expected_area != area:
                        results.append({
                            "kind": "misplaced_file", "area": area,
                            "expected_area": expected_area, "node_id": node_id,
                            "path": str(base_dir / str(node_id)),
                        })

        for node_id in fops.list_snapshot_node_dirs(self.snapshots_dir):
            node_dir = self.snapshots_dir / str(node_id)
            existing_versions = {v["version_number"] for v in self.db.list_versions(node_id)}
            for vnum in fops.list_stored_ids(node_dir):
                if vnum not in existing_versions:
                    results.append({
                        "kind": "orphaned_snapshot", "node_id": node_id,
                        "version_number": vnum, "path": str(node_dir / str(vnum)),
                    })
        return results

    # -- Linux permissions / metadata ------------------------------------

    def get_file_metadata(self, node_id: int) -> dict:
        """Permission bits and ownership for a file's actual on-disk
        bytes - read-only introspection; VFS never changes permissions
        itself. Useful for an integrity screen to flag, e.g., a stored
        file that somehow became world-writable."""
        node = self.db.get_node(node_id)
        if node is None:
            raise NodeNotFoundError(f"node {node_id} does not exist")
        if node["type"] != "file":
            raise IntegrityError(f"node {node_id} is not a file")
        base_dir = self.trash_dir if node["is_trashed"] else self.files_dir
        return fops.get_metadata(base_dir, node_id)

    # -- recovery --------------------------------------------------------

    def recover_missing_file(self, node_id: int) -> dict:
        """A file node's bytes are gone from disk but its database row
        still exists. Falls back to the latest saved version, if one
        exists, and writes its bytes back to the expected physical
        location. There is no magic here beyond what's already in the
        database - if nothing was ever saved as a version, there is
        nothing to recover from, and that is reported honestly rather
        than silently creating an empty file."""
        node = self.db.get_node(node_id)
        if node is None:
            raise NodeNotFoundError(f"node {node_id} does not exist")
        if node["type"] != "file":
            raise IntegrityError(f"node {node_id} is not a file")

        base_dir = self.trash_dir if node["is_trashed"] else self.files_dir
        if fops.exists(base_dir, node_id):
            raise IntegrityError(f"node {node_id} is not missing - nothing to recover")

        latest = self.db.get_latest_version(node_id)
        if latest is None:
            raise NothingToRecoverError(
                f"node {node_id} has no saved version to recover from - "
                "its content is unrecoverably lost"
            )

        data = fops.read_snapshot(self.snapshots_dir, node_id, latest["version_number"])
        actual_sha = fops.sha256_of(data)
        if actual_sha != latest["sha256"]:
            raise IntegrityError(
                f"the latest saved version of node {node_id} is itself "
                "corrupted - cannot recover from it"
            )

        sha = fops.write_bytes_atomic(base_dir, node_id, data)
        try:
            return self.db.update_content_metadata(node_id, sha, len(data))
        except Exception:
            # Roll back the physical write: without this, a failed
            # database update would leave the file present on disk
            # while the database still records it as missing - a new
            # kind of inconsistency, not the one we started with.
            # Deleting it restores the exact "missing" state this
            # method started from, so the audit still reports it
            # accurately and a retry is safe.
            fops.delete_file(base_dir, node_id)
            raise

    def resync_modified_file(self, node_id: int) -> dict:
        """A file's on-disk bytes no longer match current_sha256 - they
        were changed by something other than FileManager.write_file.
        This accepts that external change as the new current state (no
        version is created for it, same as any other normal edit - see
        core.version_control's policy) rather than silently reverting
        it, which could destroy a deliberate external edit the user
        actually wanted kept.

        No rollback is needed here even if the database update below
        fails: this method never writes to the filesystem at all (the
        bytes being accepted are already there, written by whatever
        external process changed them), so a failed database call
        simply leaves the file in its existing 'modified' state -
        nothing physical to undo, and a retry is always safe.
        """
        node = self.db.get_node(node_id)
        if node is None:
            raise NodeNotFoundError(f"node {node_id} does not exist")
        if node["type"] != "file":
            raise IntegrityError(f"node {node_id} is not a file")

        base_dir = self.trash_dir if node["is_trashed"] else self.files_dir
        if not fops.exists(base_dir, node_id):
            raise IntegrityError(
                f"node {node_id}'s file is missing, not modified - use "
                "recover_missing_file instead"
            )

        data = fops.read_bytes(base_dir, node_id)
        actual_sha = fops.sha256_of(data)
        if actual_sha == node["current_sha256"]:
            raise IntegrityError(f"node {node_id} was not modified externally")

        return self.db.update_content_metadata(node_id, actual_sha, len(data))

    def quarantine_orphan(self, path: Union[str, Path], *, confirm: bool = False) -> str:
        """Move an orphaned on-disk file (one find_orphaned_files()
        reported, with no database row explaining it) into
        storage/quarantine/ instead of deleting it outright - nothing
        with no database record is ever silently destroyed. confirm
        must be passed explicitly, the same pattern FileManager.
        permanently_delete already uses for anything irreversible-
        adjacent.

        The move itself is delegated to os_layer.file_operations.
        move_to_quarantine, which locks on the source file's own path
        before moving it - an orphan has no node id to lock by the
        usual way, since it isn't tracked by the database at all - and
        uses os.replace() so the move is atomic, consistent with every
        other physical move in this codebase. There is no database
        write to roll back here: an orphan has no row to begin with,
        so there is nothing for a database failure to leave
        inconsistent.
        """
        if not confirm:
            raise IntegrityError("quarantine_orphan requires confirm=True")

        source = Path(path)
        try:
            source.resolve().relative_to(self.storage_root.resolve())
        except ValueError:
            raise IntegrityError(
                f"{path} is not inside this VFS instance's storage root"
            )

        try:
            dest = fops.move_to_quarantine(source, self.quarantine_dir)
        except FileNotFoundError as exc:
            raise IntegrityError(str(exc)) from exc
        return str(dest)

    # -- combined report -----------------------------------------------

    def full_audit(self) -> dict:
        """Everything above, combined into one report - what the
        future integrity screen will call. Never modifies anything by
        itself; every recovery action is always a separate, explicit
        call."""
        files = self.check_files()
        snapshots = self.check_snapshots()
        orphans = self.find_orphaned_files()
        return {
            "files": files,
            "snapshots": snapshots,
            "orphans": orphans,
            "summary": {
                "files_ok": sum(1 for f in files if f["status"] == "ok"),
                "files_missing": sum(1 for f in files if f["status"] == "missing"),
                "files_modified": sum(1 for f in files if f["status"] == "modified"),
                "snapshots_ok": sum(1 for s in snapshots if s["status"] == "ok"),
                "snapshots_missing": sum(1 for s in snapshots if s["status"] == "missing"),
                "snapshots_corrupted": sum(1 for s in snapshots if s["status"] == "corrupted"),
                "orphaned_files": sum(
                    1 for o in orphans if o["kind"] in ("orphaned_file", "orphaned_snapshot")
                ),
                "misplaced_files": sum(1 for o in orphans if o["kind"] == "misplaced_file"),
            },
        }
