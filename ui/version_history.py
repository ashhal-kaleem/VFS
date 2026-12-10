"""Version History screen - lists saved snapshots for a chosen file and
lets the user restore one or open the Compare screen between two.

Backed entirely by core.version_control.VersionControl: list_versions,
save_version, restore_version, compare_versions and
compare_current_to_version. Comparing is handed off to MainWindow via
``on_compare`` (title_a, title_b, diff_lines) rather than this screen
owning ComparePage directly, matching how Settings hands off to
Integrity via ``on_run_audit``.
"""

from __future__ import annotations

from typing import Callable, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox, QHBoxLayout, QHeaderView, QLabel, QPushButton, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from app_context import AppContext
from core.version_control import NothingToCompareError, SnapshotCorruptedError
from ui.components import (
    EmptyState, PageHeader, TimelineDotDelegate, clear_cell_widgets,
    fix_column_width, format_timestamp,
)
from ui.dialogs import ask_text, confirm, show_error, show_info
from ui.refresh import RefreshBus
from ui.workers import TaskRunner

_MANUAL_COLOR = "#9B82E0"
_SAFETY_COLOR = "#E0A458"


class VersionHistoryPage(QWidget):
    def __init__(
        self,
        ctx: AppContext,
        events: RefreshBus,
        tasks: TaskRunner,
        on_compare: Optional[Callable[[str, str, list], None]] = None,
        parent=None,
    ):
        super().__init__(parent)
        self.ctx = ctx
        self.events = events
        self.tasks = tasks
        self.on_compare = on_compare
        self.current_node_id = None
        self._row_versions = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(35, 25, 35, 25)
        layout.setSpacing(16)

        header_row = QHBoxLayout()
        header_row.addWidget(
            PageHeader("Version History", "Review and restore saved snapshots"),
            stretch=1,
        )
        self.save_version_button = QPushButton("Save version\u2026")
        self.save_version_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.save_version_button.clicked.connect(self._save_version)
        header_row.addWidget(self.save_version_button, alignment=Qt.AlignmentFlag.AlignTop)
        layout.addLayout(header_row)

        picker_row = QHBoxLayout()
        picker_row.setSpacing(8)
        picker_row.addWidget(QLabel("File:"))
        self.file_picker = QComboBox()
        self.file_picker.setMinimumWidth(280)
        self.file_picker.currentIndexChanged.connect(self._on_file_picked)
        picker_row.addWidget(self.file_picker, stretch=1)
        self.compare_button = QPushButton("Compare selected")
        self.compare_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.compare_button.setEnabled(False)
        self.compare_button.clicked.connect(self._compare_selected)
        picker_row.addWidget(self.compare_button)
        layout.addLayout(picker_row)

        legend_row = QHBoxLayout()
        legend_row.setSpacing(16)
        legend_row.addWidget(self._legend_chip(_MANUAL_COLOR, "Manual save"))
        legend_row.addWidget(self._legend_chip(_SAFETY_COLOR, "Safety snapshot"))
        legend_row.addStretch()
        layout.addLayout(legend_row)

        self.table = QTableWidget(0, 6)
        self.table.setObjectName("dataTable")
        self.table.setHorizontalHeaderLabels(
            ["Version", "Type", "Message", "Created", "Size", ""]
        )
        self.table.verticalHeader().setVisible(False)
        # Rows host real QPushButtons; the default row height clips them.
        self.table.verticalHeader().setDefaultSectionSize(52)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.ExtendedSelection)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        # The action column holds two buttons; give it room for both.
        fix_column_width(self.table, 5, 300)
        self.table.itemSelectionChanged.connect(self._update_compare_button)
        layout.addWidget(self.table, stretch=1)

        self.empty_state = EmptyState(
            "\u27f3",
            "No versions saved",
            "Save a version of a file to see its history and compare "
            "changes over time here.",
        )
        layout.addWidget(self.empty_state, stretch=1)

        self.events.files_changed.connect(self._reload_file_list)
        self.events.versions_changed.connect(self._on_versions_changed)
        self._reload_file_list()

    @staticmethod
    def _legend_chip(color: str, text: str) -> QLabel:
        label = QLabel(f"\u25cf  {text}")
        label.setObjectName("muted")
        label.setStyleSheet(f"color: {color};")
        return label

    # -- file picker --------------------------------------------------------

    def _reload_file_list(self):
        previous_id = self.current_node_id
        files = sorted(self.ctx.files.list_all_files(), key=lambda n: n["name"].lower())

        self.file_picker.blockSignals(True)
        self.file_picker.clear()
        self.file_picker.addItem("Select a file\u2026", None)
        selected_index = 0
        for node in files:
            self.file_picker.addItem(node["name"], node["id"])
            if node["id"] == previous_id:
                selected_index = self.file_picker.count() - 1
        self.file_picker.setCurrentIndex(selected_index)
        self.file_picker.blockSignals(False)

        if selected_index == 0:
            self.current_node_id = None
        self._refresh_versions()

    def _on_file_picked(self, index: int):
        self.current_node_id = self.file_picker.itemData(index)
        self._refresh_versions()

    def _on_versions_changed(self, node_id: int):
        if node_id == self.current_node_id:
            self._refresh_versions()

    # -- version list ---------------------------------------------------

    def _refresh_versions(self):
        self.save_version_button.setEnabled(self.current_node_id is not None)
        if self.current_node_id is None:
            self._row_versions = []
            self.table.setRowCount(0)
            self.table.setVisible(False)
            self.empty_state.setVisible(True)
            self.compare_button.setEnabled(False)
            return

        versions = self.ctx.versions.list_versions(self.current_node_id)
        self._row_versions = versions
        clear_cell_widgets(self.table, 5)
        self.table.setRowCount(len(versions))
        row_colors = {}
        for row, version in enumerate(versions):
            self.table.setItem(row, 0, QTableWidgetItem(str(version["version_number"])))
            self.table.setItem(row, 1, QTableWidgetItem(version["version_type"]))
            self.table.setItem(row, 2, QTableWidgetItem(version["commit_message"] or ""))
            self.table.setItem(row, 3, QTableWidgetItem(format_timestamp(version["created_at"])))
            self.table.setItem(row, 4, QTableWidgetItem(f"{version['size_bytes']} B"))
            self.table.setCellWidget(row, 5, self._row_actions(version["version_number"]))
            row_colors[row] = (
                _SAFETY_COLOR if version["version_type"] == "safety" else _MANUAL_COLOR
            )
        # A fresh delegate each refresh, since the color map is keyed by
        # row index and rows are rebuilt from scratch above - reusing a
        # stale delegate would paint last refresh's colors over new rows.
        self._timeline_delegate = TimelineDotDelegate(row_colors)
        self.table.setItemDelegateForColumn(0, self._timeline_delegate)

        has_versions = bool(versions)
        self.table.setVisible(has_versions)
        self.empty_state.setVisible(not has_versions)
        self._update_compare_button()

    def _row_actions(self, version_number: int) -> QWidget:
        container = QWidget()
        container.setObjectName("cellActions")
        row = QHBoxLayout(container)
        row.setContentsMargins(6, 0, 6, 0)
        row.setSpacing(6)

        restore_button = QPushButton("Restore")
        restore_button.setCursor(Qt.CursorShape.PointingHandCursor)
        restore_button.clicked.connect(lambda _, v=version_number: self._restore(v))
        row.addWidget(restore_button)

        compare_button = QPushButton("Compare to current")
        compare_button.setCursor(Qt.CursorShape.PointingHandCursor)
        compare_button.clicked.connect(lambda _, v=version_number: self._compare_to_current(v))
        row.addWidget(compare_button)

        return container

    def _update_compare_button(self):
        rows = {index.row() for index in self.table.selectionModel().selectedRows()} \
            if self.table.selectionModel() is not None else set()
        self.compare_button.setEnabled(len(rows) == 2)

    # -- actions -------------------------------------------------------

    def _save_version(self):
        if self.current_node_id is None:
            return
        message = ask_text(
            self, "Save version", "Describe this version:",
            ok_text="Save version",
        )
        if message is None:
            return
        try:
            self.ctx.versions.save_version(self.current_node_id, message)
        except Exception as exc:
            show_error(self, exc)
            return
        self.events.versions_changed.emit(self.current_node_id)
        show_info(self, "Version saved.")

    def _restore(self, version_number: int):
        node = self.ctx.db.get_node(self.current_node_id)
        name = node["name"] if node else "this file"
        if not confirm(
            self,
            "Restore this version?",
            f"'{name}' will be replaced with version {version_number}. "
            "The current content is saved as a new safety version first, "
            "so nothing is lost.",
            "Restore",
        ):
            return
        try:
            self.ctx.versions.restore_version(self.current_node_id, version_number)
        except SnapshotCorruptedError as exc:
            show_error(self, exc, title="Can't restore")
            return
        except Exception as exc:
            show_error(self, exc)
            return
        show_info(self, f"Restored to version {version_number}.")
        self.events.notify_content_restored(self.current_node_id)

    def _compare_to_current(self, version_number: int):
        try:
            diff = self.ctx.versions.compare_current_to_version(
                self.current_node_id, version_number
            )
        except (NothingToCompareError, SnapshotCorruptedError) as exc:
            show_error(self, exc)
            return
        except Exception as exc:
            show_error(self, exc)
            return
        if self.on_compare is not None:
            self.on_compare(f"Version {version_number}", "Current", diff)

    def _compare_selected(self):
        rows = [index.row() for index in self.table.selectionModel().selectedRows()]
        if len(rows) != 2:
            return
        # Oldest first regardless of row/selection order, so the diff
        # always reads as "what changed going forward in time".
        version_a, version_b = sorted(
            self._row_versions[row]["version_number"] for row in rows
        )
        try:
            diff = self.ctx.versions.compare_versions(
                self.current_node_id, version_a, version_b
            )
        except (NothingToCompareError, SnapshotCorruptedError) as exc:
            show_error(self, exc)
            return
        except Exception as exc:
            show_error(self, exc)
            return
        if self.on_compare is not None:
            self.on_compare(f"Version {version_a}", f"Version {version_b}", diff)
