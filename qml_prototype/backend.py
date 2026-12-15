"""QML <-> real VFS backend bridge, for the Qt Quick prototype only.

Nothing here reimplements backend logic - every model and property
below is a thin read-through of the actual AppContext (database,
FileManager, VersionControl) that the PySide6 Widgets app already
uses. The prototype exists to evaluate presentation, not to fork the
backend.
"""

from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import (
    Property, QAbstractListModel, QByteArray, QModelIndex, QObject, Qt, Signal, Slot,
)

from app_context import AppContext


def _format_timestamp(value) -> str:
    if not value:
        return ""
    try:
        return datetime.fromisoformat(str(value)).strftime("%Y-%m-%d %H:%M")
    except (TypeError, ValueError):
        return str(value)


def _format_size(size_bytes: int) -> str:
    size = float(size_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"


class FileListModel(QAbstractListModel):
    """Wraps a list of real node dicts from FileManager (browse() or
    list_recent_files()) as a QML-consumable model. ``use_opened_at``
    switches the 'modifiedAt' role's source field, since the same
    delegate is reused for both My Files (shows modified_at) and
    Recent Files (shows last_opened_at) in this prototype.
    """

    NameRole = Qt.ItemDataRole.UserRole + 1
    TypeRole = Qt.ItemDataRole.UserRole + 2
    ModifiedRole = Qt.ItemDataRole.UserRole + 3
    SizeRole = Qt.ItemDataRole.UserRole + 4
    IdRole = Qt.ItemDataRole.UserRole + 5

    def __init__(self, use_opened_at: bool = False, parent=None):
        super().__init__(parent)
        self._rows: list[dict] = []
        self._use_opened_at = use_opened_at

    def set_rows(self, rows: list[dict]) -> None:
        self.beginResetModel()
        self._rows = rows
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._rows)

    def data(self, index, role):
        if not index.isValid() or not (0 <= index.row() < len(self._rows)):
            return None
        node = self._rows[index.row()]
        if role == self.NameRole:
            return node["name"]
        if role == self.TypeRole:
            return node["type"]
        if role == self.ModifiedRole:
            field = "last_opened_at" if self._use_opened_at else "modified_at"
            return _format_timestamp(node.get(field))
        if role == self.SizeRole:
            return _format_size(node.get("size_bytes", 0))
        if role == self.IdRole:
            return node["id"]
        return None

    def roleNames(self):
        return {
            self.NameRole: QByteArray(b"name"),
            self.TypeRole: QByteArray(b"nodeType"),
            self.ModifiedRole: QByteArray(b"modifiedAt"),
            self.SizeRole: QByteArray(b"sizeLabel"),
            self.IdRole: QByteArray(b"nodeId"),
        }


class Backend(QObject):
    """Single context property exposed to QML. Everything it reports
    (file counts, storage used, breadcrumb, the two list models) comes
    from live calls into the real AppContext - nothing is hardcoded.
    """

    statsChanged = Signal()
    breadcrumbChanged = Signal()

    def __init__(self, ctx: AppContext, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.my_files_model = FileListModel(use_opened_at=False)
        self.recent_model = FileListModel(use_opened_at=True)
        self._current_parent_id = ctx.db.get_root_id()
        self._breadcrumb = "My Files"
        self.refresh_all()

    def refresh_all(self) -> None:
        self.my_files_model.set_rows(self.ctx.files.browse(self._current_parent_id))
        self.recent_model.set_rows(self.ctx.files.list_recent_files(limit=10))
        self.statsChanged.emit()

    @Slot(int)
    def openFolder(self, node_id: int) -> None:
        node = self.ctx.db.get_node(node_id)
        if node is None or node["type"] != "directory":
            return
        self._current_parent_id = node_id
        self._breadcrumb = node["name"] if node["parent_id"] is not None else "My Files"
        self.breadcrumbChanged.emit()
        self.refresh_all()

    @Slot()
    def goToRoot(self) -> None:
        self.openFolder(self.ctx.db.get_root_id())

    def _total_files(self) -> int:
        return len(self.ctx.files.list_all_files())

    def _total_versions(self) -> int:
        return len(self.ctx.db.list_all_versions())

    def _storage_used(self) -> str:
        total = sum(f["size_bytes"] for f in self.ctx.files.list_all_files())
        return _format_size(total)

    def _breadcrumb_get(self) -> str:
        return self._breadcrumb

    totalFiles = Property(int, _total_files, notify=statsChanged)
    totalVersions = Property(int, _total_versions, notify=statsChanged)
    storageUsed = Property(str, _storage_used, notify=statsChanged)
    breadcrumb = Property(str, _breadcrumb_get, notify=breadcrumbChanged)
