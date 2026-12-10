"""Compare screen - shows a unified diff between two versions of a
text file (or a version and the current content), computed by
core.version_control.VersionControl.

Opened from Version History rather than being a sidebar destination,
so it has no constructor dependency on ctx: MainWindow builds it once
with an ``on_back`` callback and calls ``show_diff`` each time Version
History asks to compare something.
"""

from __future__ import annotations

from typing import Callable, Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QSyntaxHighlighter, QTextCharFormat
from PySide6.QtWidgets import (
    QHBoxLayout, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget,
)

from ui.components import EmptyState, PageHeader


class _DiffHighlighter(QSyntaxHighlighter):
    """Colors unified-diff lines so additions and deletions are easy to
    tell apart at a glance, instead of a wall of identical monospace
    text. Only sets a background tint (plus foreground for header
    lines) - it never touches the base text color, which already comes
    from the active theme's QPlainTextEdit QSS rule, so this looks
    right under both dark and light themes without knowing which one
    is active.
    """

    def __init__(self, document):
        super().__init__(document)
        self._addition = QTextCharFormat()
        self._addition.setBackground(QColor(52, 199, 123, 40))
        self._deletion = QTextCharFormat()
        self._deletion.setBackground(QColor(240, 90, 110, 40))
        self._hunk = QTextCharFormat()
        self._hunk.setForeground(QColor("#9B82E0"))
        self._hunk.setFontWeight(QFont.Weight.Bold)
        self._file_header = QTextCharFormat()
        self._file_header.setFontItalic(True)

    def highlightBlock(self, text: str) -> None:
        if text.startswith("@@"):
            self.setFormat(0, len(text), self._hunk)
        elif text.startswith("+++") or text.startswith("---"):
            self.setFormat(0, len(text), self._file_header)
        elif text.startswith("+"):
            self.setFormat(0, len(text), self._addition)
        elif text.startswith("-"):
            self.setFormat(0, len(text), self._deletion)


class ComparePage(QWidget):
    def __init__(self, on_back: Optional[Callable[[], None]] = None, parent=None):
        super().__init__(parent)
        self.on_back = on_back

        layout = QVBoxLayout(self)
        layout.setContentsMargins(35, 25, 35, 25)
        layout.setSpacing(16)

        header_row = QHBoxLayout()
        self.header = PageHeader(
            "Compare Versions",
            "Line-by-line differences between two snapshots",
        )
        header_row.addWidget(self.header, stretch=1)
        self.back_button = QPushButton("\u2190 Back to Version History")
        self.back_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.back_button.clicked.connect(self._go_back)
        header_row.addWidget(self.back_button, alignment=Qt.AlignmentFlag.AlignTop)
        layout.addLayout(header_row)

        self.diff_view = QPlainTextEdit()
        self.diff_view.setObjectName("diffView")
        self.diff_view.setReadOnly(True)
        self.diff_view.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        monospace = QFont("Monospace")
        monospace.setStyleHint(QFont.StyleHint.TypeWriter)
        self.diff_view.setFont(monospace)
        self._highlighter = _DiffHighlighter(self.diff_view.document())
        layout.addWidget(self.diff_view, stretch=1)

        self.empty_state = EmptyState(
            "\u21c4",
            "Select two versions to compare",
            "Open Version History and choose two snapshots of the "
            "same file to see their differences here.",
        )
        layout.addWidget(self.empty_state, stretch=1)

        self._show_empty()

    def _show_empty(self):
        self.diff_view.setVisible(False)
        self.empty_state.setVisible(True)

    def show_diff(self, label_a: str, label_b: str, diff_lines: list) -> None:
        """Populate the screen with a unified diff between label_a and
        label_b. An empty diff means the two are identical - shown as
        a plain message rather than a blank, ambiguous text box."""
        self._set_subtitle(f"{label_a}  \u2192  {label_b}")

        text = "".join(diff_lines) if diff_lines else "These two versions are identical."
        self.diff_view.setPlainText(text)
        self.diff_view.setVisible(True)
        self.empty_state.setVisible(False)

    def _set_subtitle(self, subtitle: str) -> None:
        new_header = PageHeader("Compare Versions", subtitle)
        layout = self.layout().itemAt(0).layout()
        layout.replaceWidget(self.header, new_header)
        # Detach and hide the old header immediately: deleteLater alone
        # leaves it painted at a stale position until the event loop
        # gets around to destroying it.
        self.header.hide()
        self.header.setParent(None)
        self.header.deleteLater()
        self.header = new_header

    def _go_back(self):
        if self.on_back is not None:
            self.on_back()
