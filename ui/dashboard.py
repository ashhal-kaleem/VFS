"""Dashboard screen - the app's landing page.

Shows real counts from the backend: total files, saved versions, and
storage used, plus the most recently opened files. Refreshes itself
whenever RefreshBus reports a change relevant to any of those numbers,
rather than only when the user navigates here.

Layout is deliberately asymmetric rather than three equal stat cards:
Total Files is the one number a file manager's dashboard should lead
with, so it gets a large featured card; Saved Versions and Storage
Used sit beside it as a smaller stacked pair.
"""

from __future__ import annotations

from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

from app_context import AppContext
from ui.components import EmptyState, PageHeader, StatCard, format_timestamp
from ui.refresh import RefreshBus


def _format_size(size_bytes: int) -> str:
    size = float(size_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} TB"


class Dashboard(QWidget):
    def __init__(self, ctx: AppContext, events: RefreshBus, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.events = events

        layout = QVBoxLayout(self)
        layout.setContentsMargins(35, 25, 35, 25)
        layout.setSpacing(24)

        layout.addWidget(PageHeader("Dashboard", "Your file system at a glance"))

        stats = QHBoxLayout()
        stats.setSpacing(16)

        self.files_card = StatCard(
            "\u25a4 TOTAL FILES", "-", "Tracked by VFS, excluding trash",
            featured=True,
        )
        stats.addWidget(self.files_card, 3)

        secondary = QVBoxLayout()
        secondary.setSpacing(16)
        self.versions_card = StatCard(
            "\u27f3 SAVED VERSIONS", "-", "Manual and safety snapshots"
        )
        self.storage_card = StatCard(
            "\u25e7 STORAGE USED", "-", "Current content of all files"
        )
        secondary.addWidget(self.versions_card)
        secondary.addWidget(self.storage_card)
        stats.addLayout(secondary, 2)

        layout.addLayout(stats)

        self.recent_section = QLabel("\u25f7  RECENT ACTIVITY")
        self.recent_section.setObjectName("cardHeading")
        layout.addWidget(self.recent_section)

        self.recent_list = QVBoxLayout()
        self.recent_list.setSpacing(6)
        layout.addLayout(self.recent_list)

        self.empty_state = EmptyState(
            "\u25a4",
            "No files yet",
            "Files you create in VFS will show up here, along with "
            "their version history and storage details.",
        )
        layout.addWidget(self.empty_state, stretch=1)
        # When the empty state is hidden (there is data) nothing else
        # stretches, so spare height would be spread between the header,
        # cards and list. A trailing spacer keeps them packed at the top.
        layout.addStretch()

        self.events.files_changed.connect(self.refresh)
        self.events.versions_changed.connect(lambda _node_id: self.refresh())
        self.events.trash_changed.connect(self.refresh)
        self.refresh()

    def refresh(self):
        files = self.ctx.files.list_all_files()
        total_versions = len(self.ctx.db.list_all_versions())
        total_size = sum(f["size_bytes"] for f in files)

        self._set_card(self.files_card, str(len(files)))
        self._set_card(self.versions_card, str(total_versions))
        self._set_card(self.storage_card, _format_size(total_size))

        recent = self.ctx.files.list_recent_files(limit=8)
        self._fill_recent(recent)

        has_data = bool(files)
        self.empty_state.setVisible(not has_data)
        self.recent_section.setVisible(has_data)
        for i in range(self.recent_list.count()):
            widget = self.recent_list.itemAt(i).widget()
            if widget is not None:
                widget.setVisible(has_data)

    @staticmethod
    def _set_card(card: StatCard, value: str):
        labels = card.findChildren(QLabel)
        labels[1].setText(value)

    def _fill_recent(self, recent: list):
        while self.recent_list.count():
            item = self.recent_list.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()

        if not recent:
            return
        for node in recent:
            opened = format_timestamp(node["last_opened_at"])
            row = QLabel(f"{node['name']}  \u2014  opened {opened}")
            row.setObjectName("recentItem")
            self.recent_list.addWidget(row)
