"""Settings screen.

Appearance (theme) plus read-only storage/schema information and a
shortcut into the Integrity screen's audit. No control is added here
without real behavior behind it.
"""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QButtonGroup, QFrame, QHBoxLayout, QLabel, QPushButton,
    QVBoxLayout, QWidget,
)

from app_context import AppContext
from database.db_manager import SCHEMA_VERSION
from ui.components import PageHeader


class SettingsPage(QWidget):
    def __init__(
        self,
        current_theme: str,
        on_theme_changed,
        ctx: AppContext,
        on_run_audit=None,
        parent=None,
    ):
        super().__init__(parent)
        self._on_theme_changed = on_theme_changed
        self.ctx = ctx

        layout = QVBoxLayout(self)
        layout.setContentsMargins(35, 25, 35, 25)
        layout.setSpacing(22)

        layout.addWidget(
            PageHeader("Settings", "Customize how VFS looks and behaves")
        )
        layout.addWidget(self._build_appearance_card(current_theme))
        layout.addWidget(self._build_storage_card(on_run_audit))
        layout.addStretch()

    def _build_appearance_card(self, current_theme: str) -> QFrame:
        card = QFrame()
        card.setObjectName("statCard")

        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(20, 18, 20, 18)
        card_layout.setSpacing(12)

        heading = QLabel("\u25d0 APPEARANCE")
        heading.setObjectName("cardHeading")
        card_layout.addWidget(heading)

        description = QLabel("Choose how VFS looks on your screen.")
        description.setObjectName("muted")
        card_layout.addWidget(description)

        toggle_row = QHBoxLayout()
        toggle_row.setSpacing(4)

        self.dark_button = QPushButton("Dark")
        self.light_button = QPushButton("Light")


        for button in (self.dark_button, self.light_button):
            button.setObjectName("themeOption")
            button.setCheckable(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            toggle_row.addWidget(button)

        self.theme_group = QButtonGroup(self)
        self.theme_group.setExclusive(True)
        self.theme_group.addButton(self.dark_button)
        self.theme_group.addButton(self.light_button)

        self.dark_button.setChecked(current_theme == "dark")
        self.light_button.setChecked(current_theme == "light")

        self.dark_button.clicked.connect(lambda: self._on_theme_changed("dark"))
        self.light_button.clicked.connect(lambda: self._on_theme_changed("light"))

        toggle_row.addStretch()
        card_layout.addLayout(toggle_row)
        return card

    def set_active_theme(self, theme: str):
        """Keep the toggle in sync if the theme changes elsewhere."""
        self.dark_button.setChecked(theme == "dark")
        self.light_button.setChecked(theme == "light")

    def _build_storage_card(self, on_run_audit) -> QFrame:
        card = QFrame()
        card.setObjectName("statCard")

        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(20, 18, 20, 18)
        card_layout.setSpacing(12)

        heading = QLabel("\u25e7 STORAGE")
        heading.setObjectName("cardHeading")
        card_layout.addWidget(heading)

        location = QLabel(f"Location: {self.ctx.storage_root}")
        location.setObjectName("muted")
        location.setWordWrap(True)
        card_layout.addWidget(location)

        schema = QLabel(f"Database schema version: {SCHEMA_VERSION}")
        schema.setObjectName("muted")
        card_layout.addWidget(schema)

        if on_run_audit is not None:
            row = QHBoxLayout()
            audit_button = QPushButton("Run integrity audit")
            audit_button.setCursor(Qt.CursorShape.PointingHandCursor)
            audit_button.clicked.connect(on_run_audit)
            row.addWidget(audit_button)
            row.addStretch()
            card_layout.addLayout(row)

        return card
