"""Cross-screen refresh signals.

Several screens show overlapping data: deleting a file changes My Files,
Trash, Recent Files and the Dashboard counts all at once. Instead of
screens knowing about each other, whatever performs a change announces
it on this bus and every screen that cares re-reads from the backend.

The bus carries no data - only "something of this kind changed". Screens
always re-query the real backend, so what they display can never drift
from what is actually stored.

One RefreshBus is created by MainWindow and passed to every screen.
"""

from PySide6.QtCore import QObject, Signal


class RefreshBus(QObject):
    # Files or folders were created, renamed, moved, edited, trashed,
    # restored or permanently removed.
    files_changed = Signal()

    # The trash contents changed (an item went in, came out, or was
    # permanently removed).
    trash_changed = Signal()

    # The version history of this node id changed (version saved,
    # version restored, safety snapshot taken).
    versions_changed = Signal(int)

    # An integrity recovery action ran, so any previous audit result
    # on screen is now out of date.
    integrity_changed = Signal()

    def notify_trash_moved(self) -> None:
        """An item moved into or out of the trash (or was permanently
        removed). That always changes both listings."""
        self.files_changed.emit()
        self.trash_changed.emit()

    def notify_content_restored(self, node_id: int) -> None:
        """A file's content was replaced by an older version. Its
        history gained a safety version and its current content,
        size and timestamps changed."""
        self.versions_changed.emit(node_id)
        self.files_changed.emit()

    def notify_integrity_recovery(self) -> None:
        """An integrity recovery or quarantine action ran. It can
        change file state, version rows and what an audit reports."""
        self.files_changed.emit()
        self.integrity_changed.emit()
