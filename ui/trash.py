"""Trash screen - backed by FileManager's trash: list_trash, restore_file /
restore_directory, and permanently_delete.

Restore puts a file or directory (and, for a directory, everything
that was trashed along with it) back where it was, refusing only if
that would collide with something already using the same name there.
Delete Forever is the one truly destructive action in the whole app:
confirmed explicitly, and passed confirm=True only after that
confirmation, per FileManager.permanently_delete's own contract.
"""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QHBoxLayout, QHeaderView, QPushButton, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

from app_context import AppContext
from core.file_manager import RestoreConflictError
from ui.components import (
    EmptyState, PageHeader, clear_cell_widgets, fix_column_width,
    format_timestamp, row_icon,
)
from ui.dialogs import confirm, show_error
from ui.refresh import RefreshBus
from ui.workers import TaskRunner


class TrashPage(QWidget):
    def __init__(self, ctx: AppContext, events: RefreshBus, tasks: TaskRunner, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.events = events
        self.tasks = tasks
        self._row_nodes = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(35, 25, 35, 25)
        layout.setSpacing(16)

        layout.addWidget(
            PageHeader("Trash", "Deleted files are kept here before permanent removal")
        )

        self.table = QTableWidget(0, 4)
        self.table.setObjectName("dataTable")
        self.table.setHorizontalHeaderLabels(["Name", "Type", "Trashed at", ""])
        self.table.verticalHeader().setVisible(False)
        # Rows host real QPushButtons; the default row height clips them.
        self.table.verticalHeader().setDefaultSectionSize(52)
        self.table.setIconSize(QSize(16, 16))
        self.table.setAlternatingRowColors(True)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        fix_column_width(self.table, 3, 280)
        layout.addWidget(self.table, stretch=1)

        self.empty_state = EmptyState(
            "\u25b1",
            "Trash is empty",
            "Files you delete will be kept here until you restore or "
            "permanently remove them.",
        )
        layout.addWidget(self.empty_state, stretch=1)

        self.events.trash_changed.connect(self.refresh)
        self.events.files_changed.connect(self.refresh)
        self.refresh()

    def refresh(self):
        items = self.ctx.files.list_trash()
        self._row_nodes = items
        clear_cell_widgets(self.table, 3)
        self.table.setRowCount(len(items))
        for row, node in enumerate(items):
            name_item = QTableWidgetItem(node["name"])
            name_item.setIcon(row_icon(node["type"]))
            self.table.setItem(row, 0, name_item)
            self.table.setItem(row, 1, QTableWidgetItem(node["type"]))
            self.table.setItem(row, 2, QTableWidgetItem(format_timestamp(node["trashed_at"])))
            self.table.setCellWidget(row, 3, self._action_buttons(node["id"]))

        has_items = bool(items)
        self.table.setVisible(has_items)
        self.empty_state.setVisible(not has_items)

    def _action_buttons(self, node_id: int) -> QWidget:
        container = QWidget()
        container.setObjectName("cellActions")
        row = QHBoxLayout(container)
        row.setContentsMargins(6, 0, 6, 0)
        row.setSpacing(6)

        restore_button = QPushButton("Restore")
        restore_button.setObjectName("toolbarButton")
        restore_button.setCursor(Qt.CursorShape.PointingHandCursor)
        restore_button.clicked.connect(lambda _, nid=node_id: self._restore(nid))
        row.addWidget(restore_button)

        delete_button = QPushButton("Delete Forever")
        delete_button.setObjectName("dangerButton")
        delete_button.setCursor(Qt.CursorShape.PointingHandCursor)
        delete_button.clicked.connect(lambda _, nid=node_id: self._delete_forever(nid))
        row.addWidget(delete_button)

        return container

    def _restore(self, node_id: int):
        node = self.ctx.db.get_node(node_id)
        if node is None:
            self.refresh()
            return
        try:
            if node["type"] == "file":
                self.ctx.files.restore_file(node_id)
            else:
                self.ctx.files.restore_directory(node_id)
        except RestoreConflictError as exc:
            show_error(self, exc, title="Can't restore")
            return
        except Exception as exc:
            show_error(self, exc)
            return
        self.events.notify_trash_moved()

    def _delete_forever(self, node_id: int):
        node = self.ctx.db.get_node(node_id)
        if node is None:
            self.refresh()
            return
        if not confirm(
            self,
            "Delete forever?",
            f"'{node['name']}' will be permanently deleted. This cannot "
            "be undone - not even from a saved version.",
            "Delete Forever",
            destructive=True,
        ):
            return
        try:
            self.ctx.files.permanently_delete(node_id, confirm=True)
        except Exception as exc:
            show_error(self, exc)
            return
        self.events.notify_trash_moved()
