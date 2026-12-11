"""Integrity screen.

Runs core.integrity.IntegrityChecker.full_audit() off the UI thread
(an audit hashes every stored file and every snapshot, so it must never
freeze the window) and shows the three result tables it returns: files,
snapshots, orphans - plus the summary counts as stat cards.

Nothing here is auto-fixed. Every row action (Recover, Accept external
change, Quarantine) is an explicit, individual call into
IntegrityChecker, confirmed first where the backend itself requires
confirm=True, and the whole audit is re-run afterwards so the screen
always reflects a fresh read of the real backend rather than a stale
one patched in place.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QHeaderView, QLabel, QPushButton, QScrollArea,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from app_context import AppContext
from core.integrity import NothingToRecoverError
from ui.components import EmptyState, PageHeader, StatCard, clear_cell_widgets, fix_column_width
from ui.dialogs import confirm, show_error, show_info
from ui.refresh import RefreshBus
from ui.workers import TaskRunner

_STATUS_COLORS = {
    "ok": "#1FAE76",
    "missing": "#E0435B",
    "modified": "#D98F2B",
    "corrupted": "#E0435B",
}


def _status_item(status: str) -> QTableWidgetItem:
    """A table cell for a status string, colored so 'ok' reads as fine
    and 'missing'/'modified'/'corrupted' read as something needing
    attention - without relying on the word alone."""
    item = QTableWidgetItem(status)
    color = _STATUS_COLORS.get(status)
    if color is not None:
        item.setForeground(QColor(color))
        font = item.font()
        font.setBold(True)
        item.setFont(font)
    return item


class IntegrityPage(QWidget):
    def __init__(self, ctx: AppContext, events: RefreshBus, tasks: TaskRunner, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.events = events
        self.tasks = tasks
        self._report = None

        # Three result tables plus the summary don't fit one screen, so
        # the whole page scrolls instead of squeezing every table.
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        content = QWidget()
        scroll.setWidget(content)
        outer.addWidget(scroll)

        layout = QVBoxLayout(content)
        layout.setContentsMargins(35, 25, 35, 25)
        layout.setSpacing(18)

        header_row = QHBoxLayout()
        header_row.addWidget(
            PageHeader(
                "Integrity",
                "Check what's actually on disk against what the database expects",
            ),
            stretch=1,
        )
        self.run_button = QPushButton("Run audit")
        self.run_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.run_button.clicked.connect(self.run_audit)
        header_row.addWidget(self.run_button, alignment=Qt.AlignmentFlag.AlignTop)
        layout.addLayout(header_row)

        self.status_label = QLabel("No audit has been run yet.")
        self.status_label.setObjectName("muted")
        layout.addWidget(self.status_label)

        self.summary_row = QHBoxLayout()
        self.summary_row.setSpacing(15)
        self.files_card = StatCard("\u25a4 FILES", "-", "ok / missing / modified")
        self.snapshots_card = StatCard("\u27f3 SNAPSHOTS", "-", "ok / missing / corrupted")
        self.orphans_card = StatCard("\u25ce ORPHANED ITEMS", "-", "no matching database row")
        for card in (self.files_card, self.snapshots_card, self.orphans_card):
            self.summary_row.addWidget(card)
        layout.addLayout(self.summary_row)

        self.empty_state = EmptyState(
            "\u2713",
            "Nothing checked yet",
            "Run an audit to compare the database against what's "
            "actually stored on disk.",
        )
        layout.addWidget(self.empty_state, stretch=1)

        self.files_table = self._build_table(
            ["File", "Status", "Location", ""]
        )
        self.snapshots_table = self._build_table(
            ["Node", "Version", "Type", "Status"]
        )
        self.orphans_table = self._build_table(
            ["Kind", "Location", "Path", ""]
        )
        # Action buttons live in column 3 of these two tables.
        fix_column_width(self.files_table, 3, 260)
        fix_column_width(self.orphans_table, 3, 260)
        self._sections = []  # (section label, table) pairs, toggled together
        for label, table in (
            ("Files", self.files_table),
            ("Snapshots", self.snapshots_table),
            ("Orphaned items", self.orphans_table),
        ):
            section_label = QLabel(label.upper())
            section_label.setObjectName("cardHeading")
            layout.addWidget(section_label)
            layout.addWidget(table)
            self._sections.append((section_label, table))

        layout.addStretch()
        self._tables_visible(False)

    # -- layout plumbing ---------------------------------------------------

    def _build_table(self, headers: list) -> QTableWidget:
        table = QTableWidget(0, len(headers))
        table.setObjectName("dataTable")
        table.setHorizontalHeaderLabels(headers)
        table.verticalHeader().setVisible(False)
        # Rows host real QPushButtons; the default row height clips them.
        table.verticalHeader().setDefaultSectionSize(52)
        table.setAlternatingRowColors(True)
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self._fit_height(table)
        return table

    @staticmethod
    def _fit_height(table: QTableWidget, max_rows: int = 8) -> None:
        """Size a table to its rows (up to max_rows, then it scrolls
        internally) so the page scroll area, not the table, does the
        scrolling for normal-sized results."""
        rows = min(table.rowCount(), max_rows)
        height = (
            table.horizontalHeader().sizeHint().height()
            + rows * table.verticalHeader().defaultSectionSize()
            + 2 * table.frameWidth() + 4
        )
        table.setFixedHeight(max(height, 80))

    def _tables_visible(self, visible: bool):
        for section_label, table in self._sections:
            section_label.setVisible(visible)
            table.setVisible(visible)
        self.empty_state.setVisible(not visible)

    # -- running the audit ---------------------------------------------

    def run_audit(self):
        self.run_button.setEnabled(False)
        self.run_button.setText("Running\u2026")
        self.status_label.setText("Scanning every stored file and snapshot\u2026")
        self.tasks.submit(
            self.ctx.integrity.full_audit,
            on_success=self._show_report,
            on_error=self._audit_failed,
        )

    def _audit_failed(self, exc: Exception):
        self.run_button.setEnabled(True)
        self.run_button.setText("Run audit")
        self.status_label.setText("The last audit attempt failed.")
        show_error(self, exc)

    def _show_report(self, report: dict):
        self.run_button.setEnabled(True)
        self.run_button.setText("Run audit")
        self._report = report
        summary = report["summary"]

        self.status_label.setText("Showing the results of the most recent audit.")
        self._set_card(
            self.files_card,
            summary["files_ok"],
            f"{summary['files_missing']} missing \u00b7 {summary['files_modified']} modified",
        )
        self._set_card(
            self.snapshots_card,
            summary["snapshots_ok"],
            f"{summary['snapshots_missing']} missing \u00b7 "
            f"{summary['snapshots_corrupted']} corrupted",
        )
        self._set_card(
            self.orphans_card,
            summary["orphaned_files"],
            f"{summary['misplaced_files']} misplaced",
        )

        self._tables_visible(True)
        self._fill_files_table(report["files"])
        self._fill_snapshots_table(report["snapshots"])
        self._fill_orphans_table(report["orphans"])

    @staticmethod
    def _set_card(card: StatCard, value, description: str):
        # StatCard's children are built in a fixed order in components.py:
        # heading, value, description.
        labels = card.findChildren(QLabel)
        labels[1].setText(str(value))
        labels[2].setText(description)

    # -- table population -------------------------------------------------

    def _fill_files_table(self, files: list):
        table = self.files_table
        clear_cell_widgets(table, 3)
        table.setRowCount(len(files))
        self._fit_height(table)
        for row, entry in enumerate(files):
            table.setItem(row, 0, QTableWidgetItem(entry["name"]))
            table.setItem(row, 1, _status_item(entry["status"]))
            table.setItem(
                row, 2,
                QTableWidgetItem("Trash" if entry["is_trashed"] else "My Files"),
            )
            action = None
            if entry["status"] == "missing":
                action = ("Recover", lambda _, nid=entry["node_id"]: self._recover(nid))
            elif entry["status"] == "modified":
                action = (
                    "Accept external change",
                    lambda _, nid=entry["node_id"]: self._resync(nid),
                )
            table.setCellWidget(row, 3, self._action_button(action))

    def _fill_snapshots_table(self, snapshots: list):
        table = self.snapshots_table
        table.setRowCount(len(snapshots))
        self._fit_height(table)
        for row, entry in enumerate(snapshots):
            table.setItem(row, 0, QTableWidgetItem(str(entry["node_id"])))
            table.setItem(row, 1, QTableWidgetItem(str(entry["version_number"])))
            table.setItem(row, 2, QTableWidgetItem(entry["version_type"]))
            table.setItem(row, 3, _status_item(entry["status"]))

    def _fill_orphans_table(self, orphans: list):
        table = self.orphans_table
        clear_cell_widgets(table, 3)
        table.setRowCount(len(orphans))
        self._fit_height(table)
        for row, entry in enumerate(orphans):
            kind = entry["kind"]
            table.setItem(row, 0, QTableWidgetItem(kind.replace("_", " ")))
            table.setItem(row, 1, QTableWidgetItem(entry.get("area", "\u2014")))
            table.setItem(row, 2, QTableWidgetItem(entry["path"]))
            action = None
            if kind in ("orphaned_file", "orphaned_snapshot"):
                action = (
                    "Quarantine",
                    lambda _, path=entry["path"]: self._quarantine(path),
                )
            table.setCellWidget(row, 3, self._action_button(action, destructive=True))

    def _action_button(self, action, destructive: bool = False):
        container = QWidget()
        container.setObjectName("cellActions")
        row = QHBoxLayout(container)
        row.setContentsMargins(6, 0, 6, 0)
        if action is not None:
            label, handler = action
            button = QPushButton(label)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            if destructive:
                button.setObjectName("dangerButton")
            button.clicked.connect(handler)
            row.addWidget(button)
        return container

    # -- row actions -------------------------------------------------------

    def _recover(self, node_id: int):
        try:
            self.ctx.integrity.recover_missing_file(node_id)
        except NothingToRecoverError as exc:
            show_error(self, exc, title="Nothing to recover from")
            return
        except Exception as exc:
            show_error(self, exc)
            return
        show_info(self, "The file was recovered from its latest saved version.")
        self.events.notify_integrity_recovery()
        self.run_audit()

    def _resync(self, node_id: int):
        try:
            self.ctx.integrity.resync_modified_file(node_id)
        except Exception as exc:
            show_error(self, exc)
            return
        show_info(self, "The external change was accepted as the current content.")
        self.events.notify_integrity_recovery()
        self.run_audit()

    def _quarantine(self, path: str):
        if not confirm(
            self,
            "Quarantine this file?",
            "This moves the file out of storage into quarantine. It is "
            "not deleted, but VFS will no longer treat it as part of "
            "any tracked file.",
            "Quarantine",
            detail=path,
            destructive=True,
        ):
            return
        try:
            dest = self.ctx.integrity.quarantine_orphan(path, confirm=True)
        except Exception as exc:
            show_error(self, exc)
            return
        show_info(self, "The file was moved to quarantine.", detail=dest)
        self.events.notify_integrity_recovery()
        self.run_audit()
