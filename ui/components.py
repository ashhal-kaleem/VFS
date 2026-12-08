"""Small reusable widgets shared by every screen, so headers, stat cards,
and empty states look and behave identically across the app instead of
each screen reinventing them slightly differently.
"""

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QFrame, QLabel, QVBoxLayout, QWidget


def format_timestamp(value) -> str:
    """A human-readable 'YYYY-MM-DD HH:MM' for an ISO-8601 timestamp
    string from the database (which stores full microsecond precision
    - useful for exact ordering, useless and cluttered to display).
    Falls back to the raw value for anything that doesn't parse, so a
    malformed or already-short value is still shown rather than
    hidden."""
    if not value:
        return ""
    try:
        from datetime import datetime

        return datetime.fromisoformat(str(value)).strftime("%Y-%m-%d %H:%M")
    except (TypeError, ValueError):
        return str(value)


_ROW_ICON_CACHE: dict = {}


def row_icon(node_type: str) -> QIcon:
    """A small flat file/folder icon drawn at runtime - no icon asset
    files to ship, and it always matches the accent used everywhere
    else. Cached per node type since it's drawn identically every
    time. Shared by My Files, Recent Files and Trash so the same two
    node types always look the same regardless of which screen a row
    is on."""
    if node_type in _ROW_ICON_CACHE:
        return _ROW_ICON_CACHE[node_type]

    size = 16
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    accent = QColor("#9B82E0")

    if node_type == "directory":
        painter.setBrush(accent)
        painter.drawRoundedRect(1, 4, 14, 10, 2, 2)
        painter.drawRoundedRect(1, 2, 7, 4, 2, 2)
    else:
        # An outline rather than a filled block, with a couple of
        # "text line" strokes - reads as a document at a glance
        # without needing to know the surrounding theme's background
        # color (a filled icon with a cut corner would).
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(accent)
        painter.drawRoundedRect(3, 1, 10, 14, 2, 2)
        line_pen = QPen(QColor("#0B0C10"))
        line_pen.setWidth(1)
        painter.setPen(line_pen)
        painter.drawLine(5, 6, 11, 6)
        painter.drawLine(5, 9, 11, 9)
        painter.drawLine(5, 12, 9, 12)

    painter.end()
    icon = QIcon(pixmap)
    _ROW_ICON_CACHE[node_type] = icon
    return icon


class PageHeader(QWidget):
    """Big page title with an optional one-line subtitle."""

    def __init__(self, title: str, subtitle: str = "", parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        title_label = QLabel(title)
        title_label.setObjectName("pageTitle")
        layout.addWidget(title_label)

        if subtitle:
            subtitle_label = QLabel(subtitle)
            subtitle_label.setObjectName("subtitle")
            layout.addWidget(subtitle_label)


class StatCard(QFrame):
    """A single dashboard statistic. ``value`` should be a real figure
    once the database exists (Stage 3+) - until then callers pass an
    honest placeholder such as "-" rather than a fabricated number.

    Always exactly three QLabel children, in this order (heading,
    value, description) - callers elsewhere (and tests) read the value
    back as ``card.findChildren(QLabel)[1]``, so nothing here may add a
    QLabel before or between these three. An icon is a glyph folded
    into ``heading`` itself (e.g. "\u25c6 TOTAL FILES"), not a widget.

    ``featured=True`` gives a larger, accent-tinted card (one per
    screen, for the single number that matters most) via the
    statCardFeatured/cardValueFeatured objectNames in ui/styles.py.
    """

    def __init__(
        self, heading: str, value: str, description: str,
        *, featured: bool = False, parent=None,
    ):
        super().__init__(parent)
        self.setObjectName("statCardFeatured" if featured else "statCard")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(
            *(22, 20, 22, 20) if featured else (20, 18, 20, 18)
        )
        layout.setSpacing(6)

        heading_label = QLabel(heading)
        heading_label.setObjectName("cardHeading")

        value_label = QLabel(value)
        value_label.setObjectName("cardValueFeatured" if featured else "cardValue")

        description_label = QLabel(description)
        description_label.setObjectName("muted")
        description_label.setWordWrap(True)

        layout.addWidget(heading_label)
        layout.addWidget(value_label)
        layout.addWidget(description_label)


class EmptyState(QFrame):
    """Centered icon + title + message block used on every screen that
    has no real data to show yet, instead of hardcoded sample rows.
    """

    def __init__(self, icon: str, title: str, message: str, parent=None):
        super().__init__(parent)
        self.setObjectName("emptyState")

        layout = QVBoxLayout(self)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.setSpacing(10)

        icon_label = QLabel(icon)
        icon_label.setObjectName("emptyIcon")
        icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)

        title_label = QLabel(title)
        title_label.setObjectName("emptyTitle")
        title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)

        message_label = QLabel(message)
        message_label.setObjectName("emptyMessage")
        message_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        message_label.setWordWrap(True)
        message_label.setMaximumWidth(380)

        layout.addWidget(icon_label)
        layout.addWidget(title_label)
        layout.addWidget(message_label)


def clear_cell_widgets(table, column: int) -> None:
    """Remove the per-row widgets in ``column`` before a table is
    repopulated. Qt only deleteLater()s a replaced cell widget, so until
    the event loop destroys it the old one stays painted at a stale
    position - hide it first."""
    for row in range(table.rowCount()):
        widget = table.cellWidget(row, column)
        if widget is not None:
            widget.hide()
            table.removeCellWidget(row, column)


def fix_column_width(table, column: int, width: int) -> None:
    """Give an action-button column a fixed width that fits its
    buttons (ResizeToContents ignores cell-widget size hints)."""
    from PySide6.QtWidgets import QHeaderView
    header = table.horizontalHeader()
    header.setSectionResizeMode(column, QHeaderView.ResizeMode.Fixed)
    header.resizeSection(column, width)



class TimelineDotDelegate:
    """Paints a connector line + colored dot in a table's first column,
    turning an ordinary QTableWidget into something that reads as a
    timeline - without changing the table itself, its columns, or
    anything a test looks up by row/column index. Used by Version
    History to tell manual versions and safety snapshots apart at a
    glance.

    Usage: instantiate with a {row_index: color_hex} map (rebuilt each
    refresh) and set as the column's item delegate:
        delegate = TimelineDotDelegate(colors)
        table.setItemDelegateForColumn(0, delegate)
    The delegate holds no reference to the table; call
    setItemDelegateForColumn again after each refresh if the color map
    changes, so stale colors are never painted over new rows.
    """

    def __new__(cls, row_colors: dict):
        from PySide6.QtCore import QRect
        from PySide6.QtGui import QColor, QPen
        from PySide6.QtWidgets import QStyledItemDelegate

        class _Delegate(QStyledItemDelegate):
            def paint(self, painter, option, index):
                painter.save()
                color = QColor(row_colors.get(index.row(), "#8B899F"))
                rect: QRect = option.rect
                center_x = rect.left() + 14
                mid_y = rect.center().y()

                pen = QPen(color.lighter(140))
                pen.setWidth(2)
                painter.setPen(pen)
                if index.row() > 0:
                    painter.drawLine(center_x, rect.top(), center_x, mid_y - 6)
                painter.drawLine(center_x, mid_y + 6, center_x, rect.bottom())

                painter.setBrush(color)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.drawEllipse(center_x - 5, mid_y - 5, 10, 10)
                painter.restore()

                # The version number / text itself still needs to be
                # drawn - shifted right so it doesn't sit under the dot.
                option.rect = rect.adjusted(26, 0, 0, 0)
                super().paint(painter, option, index)

            def sizeHint(self, option, index):
                size = super().sizeHint(option, index)
                size.setWidth(size.width() + 26)
                return size

        return _Delegate()
