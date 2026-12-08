"""Application shell.

Owns the sidebar navigation, the QStackedWidget holding every screen,
and the current theme. Each screen is a self-contained widget from its
own module - this file only assembles them and wires navigation.
"""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QMainWindow, QPushButton,
    QStackedWidget, QVBoxLayout, QWidget,
)

from app_context import AppContext
from ui.compare import ComparePage
from ui.dashboard import Dashboard
from ui.dialogs import show_error
from ui.file_explorer import FileExplorerPage, RecentFilesPage
from ui.integrity import IntegrityPage
from ui.refresh import RefreshBus
from ui.settings import SettingsPage
from ui.styles import THEMES
from ui.trash import TrashPage
from ui.version_history import VersionHistoryPage
from ui.workers import TaskRunner


class MainWindow(QMainWindow):
    # (icon, label) for each sidebar nav button, in display order. Their
    # index here is also their index into self.pages / the stack.
    NAV_ITEMS = [
        ("\u2302", "Dashboard"),
        ("\u25a4", "My Files"),
        ("\u25f7", "Recent Files"),
        ("\u27f3", "Version History"),
        ("\u25b1", "Trash"),
        ("\u2713", "Integrity"),
    ]

    def __init__(self, ctx: AppContext):
        super().__init__()
        # The shared backend, built once by main.py. Screens receive it
        # (plus the bus and task runner below) rather than building
        # their own. The window does NOT own ctx - whoever created it
        # closes it, after the window is gone.
        self.ctx = ctx
        self.events = RefreshBus()
        self.tasks = TaskRunner(parent=self)
        # A background task that fails without its own handler is
        # reported to the user instead of vanishing.
        self.tasks.unhandled_error.connect(lambda exc: show_error(self, exc))

        self.current_theme = "dark"

        self.setWindowTitle("VFS | Versioned File System")
        self.resize(1200, 760)
        self.setMinimumSize(950, 600)

        self._build_pages()
        self._build_ui()
        self.apply_theme(self.current_theme)
        self.set_active_page(0)

    def _build_pages(self):
        self.dashboard_page = Dashboard(self.ctx, self.events)
        self.my_files_page = FileExplorerPage(self.ctx, self.events, self.tasks)
        self.recent_files_page = RecentFilesPage(self.ctx, self.events, self.tasks)
        self.version_history_page = VersionHistoryPage(
            self.ctx, self.events, self.tasks, on_compare=self._show_compare,
        )
        self.trash_page = TrashPage(self.ctx, self.events, self.tasks)
        self.integrity_page = IntegrityPage(self.ctx, self.events, self.tasks)
        self.settings_page = SettingsPage(
            self.current_theme,
            self.apply_theme,
            self.ctx,
            on_run_audit=self._go_run_audit,
        )
        # Compare is opened from Version History rather than from the
        # sidebar: it has no ctx of its own, and is filled in on demand
        # by _show_compare rather than at construction time.
        self.compare_page = ComparePage(on_back=self._go_back_from_compare)

        # Order must match NAV_ITEMS.
        self.pages = [
            self.dashboard_page,
            self.my_files_page,
            self.recent_files_page,
            self.version_history_page,
            self.trash_page,
            self.integrity_page,
        ]

    def _build_ui(self):
        central = QWidget()
        root = QHBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        root.addWidget(self._build_sidebar())

        self.stack = QStackedWidget()
        for page in self.pages:
            self.stack.addWidget(page)
        self.stack.addWidget(self.settings_page)
        self.stack.addWidget(self.compare_page)
        root.addWidget(self.stack)

        self.setCentralWidget(central)
        self.statusBar()

    def _build_sidebar(self) -> QFrame:
        sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(236)

        layout = QVBoxLayout(sidebar)
        layout.setContentsMargins(16, 26, 16, 20)
        layout.setSpacing(4)

        logo = QLabel("\u25c8  VFS")
        logo.setObjectName("logo")
        layout.addWidget(logo)
        layout.addSpacing(34)

        nav_title = QLabel("WORKSPACE")
        nav_title.setObjectName("sectionLabel")
        layout.addWidget(nav_title)
        layout.addSpacing(6)

        self.nav_buttons = []
        for index, (icon, label) in enumerate(self.NAV_ITEMS):
            button = QPushButton(f"{icon}   {label}")
            button.setObjectName("navButton")
            button.setCheckable(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(
                lambda checked=False, i=index: self.set_active_page(i)
            )
            self.nav_buttons.append(button)
            layout.addWidget(button)

        layout.addStretch()

        divider = QFrame()
        divider.setObjectName("sidebarDivider")
        divider.setFixedHeight(1)
        layout.addWidget(divider)
        layout.addSpacing(8)

        self.settings_button = QPushButton("\u2699   Settings")
        self.settings_button.setObjectName("navButton")
        self.settings_button.setCheckable(True)
        self.settings_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.settings_button.clicked.connect(
            lambda: self.set_active_page("settings")
        )
        layout.addWidget(self.settings_button)
        layout.addSpacing(6)

        version_label = QLabel("VFS  \u2022  Version 1.0")
        version_label.setObjectName("muted")
        layout.addWidget(version_label)

        return sidebar

    def set_active_page(self, target):
        """Switch the stack to ``target``.

        ``target`` is an index into self.pages for a sidebar item, or
        the string "settings". Compare is reached only from Version
        History in a later stage, not from here.
        """
        if target == "settings":
            self.stack.setCurrentWidget(self.settings_page)
            for button in self.nav_buttons:
                button.setChecked(False)
            self.settings_button.setChecked(True)
            return

        self.stack.setCurrentWidget(self.pages[target])
        self.settings_button.setChecked(False)
        for i, button in enumerate(self.nav_buttons):
            button.setChecked(i == target)

    def _go_run_audit(self):
        """Settings' 'Run integrity audit' shortcut: switch to the
        Integrity screen and kick off a fresh audit there, rather than
        running one invisibly while Settings stays on screen."""
        integrity_index = self.pages.index(self.integrity_page)
        self.set_active_page(integrity_index)
        self.integrity_page.run_audit()

    def _show_compare(self, label_a: str, label_b: str, diff_lines: list):
        """Version History's 'Compare' actions: fill Compare with the
        requested diff and switch to it. Compare isn't a sidebar
        destination, so no nav button is highlighted while it's shown
        - the same treatment Settings gets."""
        self.compare_page.show_diff(label_a, label_b, diff_lines)
        self.stack.setCurrentWidget(self.compare_page)
        for button in self.nav_buttons:
            button.setChecked(False)
        self.settings_button.setChecked(False)

    def _go_back_from_compare(self):
        """Compare's 'Back' button: return to Version History, with
        its sidebar entry highlighted again."""
        self.set_active_page(self.pages.index(self.version_history_page))

    def apply_theme(self, theme: str):
        """Apply a theme application-wide and keep the Settings toggle
        in sync, whether it was changed from Settings or elsewhere."""
        self.current_theme = theme
        self.setStyleSheet(THEMES[theme])
        self.settings_page.set_active_theme(theme)

    def closeEvent(self, event):
        # Let any running background work finish before the creator of
        # ctx closes the database underneath it.
        self.tasks.shutdown()
        super().closeEvent(event)
