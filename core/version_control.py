"""Version control: immutable snapshots of a file's content over time.

Two kinds of version exist, distinguished by `version_type` in the
database (see database.db_manager's versions table):

- "manual": the user explicitly chose Save Version, with a commit
  message. Created only by save_version().
- "safety": created automatically to protect the current content right
  before a potentially destructive operation. Per policy, that is only
  before restoring an older version (always), and before deleting a
  file whose current content isn't already captured by its latest
  saved version (restore_version / delete_file_with_safety_snapshot).
  Normal saves/edits, renames, and moves never create any version -
  and permanently deleting a file never creates a safety snapshot
  either, since that would wrongly suggest permanent deletion is
  recoverable.

A snapshot's bytes live at storage/snapshots/<node_id>/<version_number>
(os_layer.file_operations), written atomically and never modified
after creation. Reading one back always re-verifies its SHA-256
against what was recorded at creation time, so silent corruption is
caught rather than silently restored or compared against.
"""

from __future__ import annotations

import difflib
from pathlib import Path

from core.file_manager import FileManager
from database.db_manager import DatabaseManager, NodeNotFoundError
from os_layer import file_operations as fops


class VersionControlError(Exception):
    """Base class for version-control-level errors."""


class SnapshotCorruptedError(VersionControlError):
    """Raised when a snapshot's bytes on disk no longer match the
    SHA-256 recorded for it at creation time - the snapshot has been
    corrupted or tampered with since it was made."""


class NothingToCompareError(VersionControlError):
    """Raised when asked to compare content that isn't decodable as
    plain text."""


class VersionControl:
    def __init__(self, db: DatabaseManager, file_manager: FileManager, snapshots_dir: Path):
        self.db = db
        self.file_manager = file_manager
        self.snapshots_dir = Path(snapshots_dir)
        self.snapshots_dir.mkdir(parents=True, exist_ok=True)

    # -- reading / history --------------------------------------------

    def list_versions(self, node_id: int) -> list:
        """Newest first - see database.db_manager.list_versions."""
        self._require_file(node_id)
        return self.db.list_versions(node_id)

    def get_version_content(self, node_id: int, version_number: int) -> bytes:
        """Read a snapshot's bytes, verifying its SHA-256 still matches
        what was recorded when it was created. Snapshots are immutable,
        so any mismatch means corruption or tampering after the fact -
        never a legitimate newer version."""
        version = self._require_version(node_id, version_number)
        data = fops.read_snapshot(self.snapshots_dir, node_id, version_number)
        actual_sha = fops.sha256_of(data)
        if actual_sha != version["sha256"]:
            raise SnapshotCorruptedError(
                f"snapshot {version_number} of node {node_id} is corrupted: "
                f"expected sha256 {version['sha256']}, got {actual_sha}"
            )
        return data

    # -- comparison ------------------------------------------------------

    @staticmethod
    def _decode_for_diff(data: bytes, label: str) -> list:
        try:
            return data.decode("utf-8").splitlines(keepends=True)
        except UnicodeDecodeError as exc:
            raise NothingToCompareError(
                f"{label} is not valid UTF-8 text and can't be compared"
            ) from exc

    def compare_versions(self, node_id: int, version_a: int, version_b: int) -> list:
        """Unified diff (via difflib) between two saved versions of a
        text file."""
        data_a = self.get_version_content(node_id, version_a)
        data_b = self.get_version_content(node_id, version_b)
        text_a = self._decode_for_diff(data_a, f"version {version_a}")
        text_b = self._decode_for_diff(data_b, f"version {version_b}")
        return list(difflib.unified_diff(
            text_a, text_b,
            fromfile=f"version {version_a}", tofile=f"version {version_b}",
        ))

    def compare_current_to_version(self, node_id: int, version_number: int) -> list:
        """Unified diff between the file's CURRENT on-disk content and
        a saved version - distinct from comparing two saved versions,
        and useful for 'what's changed since this version' without
        needing a version of the current state to exist yet."""
        current_data = self.file_manager.read_file(node_id)
        saved_data = self.get_version_content(node_id, version_number)
        text_current = self._decode_for_diff(current_data, "the current file")
        text_saved = self._decode_for_diff(saved_data, f"version {version_number}")
        return list(difflib.unified_diff(
            text_saved, text_current,
            fromfile=f"version {version_number}", tofile="current",
        ))

    # -- creating versions -------------------------------------------

    def _create_version_from_bytes(
        self, node_id: int, data: bytes, commit_message: str, version_type: str
    ) -> dict:
        """Write a snapshot's bytes, then record it in the database.
        The bytes are written first (versions.create_version's own
        contract: the row is only inserted once the file exists), and
        if the database insert then fails, the just-written snapshot
        file is deleted so no orphaned bytes are left with no matching
        record."""
        predicted_number = self.db.peek_next_version_number(node_id)
        sha = fops.write_snapshot_atomic(self.snapshots_dir, node_id, predicted_number, data)
        snapshot_path = f"{node_id}/{predicted_number}"

        try:
            version = self.db.create_version(
                node_id=node_id,
                snapshot_path=snapshot_path,
                sha256=sha,
                size_bytes=len(data),
                commit_message=commit_message,
                version_type=version_type,
            )
        except Exception:
            fops.delete_snapshot(self.snapshots_dir, node_id, predicted_number)
            raise

        if version["version_number"] != predicted_number:
            # Unreachable in this single-process app (nothing else can
            # insert a version between the peek above and this insert),
            # but checked explicitly rather than trusted - a silent
            # mismatch here would mean the database points at the wrong
            # snapshot file.
            fops.delete_snapshot(self.snapshots_dir, node_id, predicted_number)
            self.db.delete_version(version["id"])
            raise VersionControlError(
                "internal inconsistency: the version number assigned by "
                "the database did not match the snapshot file written for it"
            )

        return version

    def save_version(self, node_id: int, commit_message: str) -> dict:
        """Manual 'Save Version' - requires a real commit message, since
        this is the user deliberately recording a checkpoint."""
        if not commit_message or not commit_message.strip():
            raise VersionControlError(
                "a commit message is required to save a version"
            )
        self._require_file(node_id)
        data = self.file_manager.read_file(node_id)
        return self._create_version_from_bytes(
            node_id, data, commit_message.strip(), "manual"
        )

    def restore_version(self, node_id: int, version_number: int) -> dict:
        """Roll a file's current content back to an earlier saved
        version. Policy: ALWAYS takes a safety snapshot of the current
        content first, regardless of whether it matches any existing
        version - restoring is itself a destructive action on whatever
        the file currently holds, so it must always be undoable too.

        The target version's integrity is verified before anything
        else happens, so a corrupted target aborts the restore with no
        side effects at all - no safety snapshot is taken for a restore
        that was never going to succeed.
        """
        self._require_file(node_id)
        target_data = self.get_version_content(node_id, version_number)  # verified

        current_data = self.file_manager.read_file(node_id)
        self._create_version_from_bytes(
            node_id, current_data,
            commit_message=f"Safety snapshot before restoring to version {version_number}",
            version_type="safety",
        )

        updated_node = self.file_manager.write_file(node_id, target_data)
        if updated_node["current_sha256"] != fops.sha256_of(target_data):
            raise VersionControlError(
                "restore did not complete correctly: the file's content "
                "does not match the target version"
            )
        return updated_node

    def delete_file_with_safety_snapshot(self, node_id: int) -> dict:
        """Delete a file (to the trash), first taking a safety snapshot
        of its current content - but ONLY if that content differs from
        the latest saved version. If the current content already
        matches the latest version exactly, that version already
        protects it, so no redundant snapshot is made. If the file has
        no version yet, it always gets one, so nothing is ever silently
        lost on delete.

        Note: this is distinct from permanently deleting a file
        (FileManager.permanently_delete), which never gets a safety
        snapshot - see that method's docstring for why.
        """
        self._require_file(node_id)
        current_data = self.file_manager.read_file(node_id)
        current_sha = fops.sha256_of(current_data)

        latest = self.db.get_latest_version(node_id)
        if latest is None or latest["sha256"] != current_sha:
            self._create_version_from_bytes(
                node_id, current_data,
                commit_message="Safety snapshot before deletion",
                version_type="safety",
            )

        return self.file_manager.delete_file(node_id)

    def _require_file(self, node_id: int) -> dict:
        node = self.db.get_node(node_id)
        if node is None:
            raise NodeNotFoundError(f"node {node_id} does not exist")
        if node["type"] != "file":
            raise VersionControlError(f"node {node_id} is not a file")
        return node

    def _require_version(self, node_id: int, version_number: int) -> dict:
        self._require_file(node_id)
        version = self.db.get_version_by_number(node_id, version_number)
        if version is None:
            raise VersionControlError(
                f"node {node_id} has no version {version_number}"
            )
        return version
