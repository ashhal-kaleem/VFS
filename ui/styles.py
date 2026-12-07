"""Application stylesheets - Arc-inspired dark-first palette.

Two complete, independent QSS stylesheets are kept here rather than one
"themed" stylesheet with variables, because Qt's QSS does not support
custom properties. Both stylesheets use the same object names so every
widget in ui/ looks right under either theme without any widget-side
changes.

Color language: deep charcoal surfaces, layered one above another
(base < sidebar < card < hover), with a muted lavender/blue accent pair
used consistently for anything interactive or "selected" - the active
nav pill, focused inputs, primary buttons, checked states. Status
colors (danger/ok/warning) are deliberately NOT lavender, so a
destructive action or a corrupted-file warning is never mistaken for
an ordinary accent.
"""

DARK_STYLESHEET = """
QMainWindow, QWidget {
    background-color: #0B0C10;
    color: #E8E6F2;
    font-family: Segoe UI;
    font-size: 13px;
}

/* The base rule above paints every QWidget, labels included, which
   shows up as a darker bar behind any label sitting on a card. */
QLabel {
    background: transparent;
}

/* Container holding per-row action buttons inside a table cell. */
QWidget#cellActions {
    background: transparent;
}
"""
DARK_STYLESHEET += """
QPushButton#breadcrumb {
    background: transparent;
    color: #B6A6F7;
    border: none;
    border-radius: 7px;
    padding: 5px 10px;
}

QPushButton#breadcrumb:hover {
    background-color: #1C1D2A;
    color: #D3C7FB;
}

QFrame#sidebar {
    background-color: #0A0A0E;
    border-right: 1px solid #1E1F2B;
}

QFrame#sidebarDivider {
    background-color: #1E1F2B;
    border: none;
}

QLabel#logo {
    color: #C9BBFB;
    font-size: 22px;
    font-weight: 600;
    letter-spacing: 1px;
}

QLabel#sectionLabel {
    color: #5C5C74;
    font-size: 10px;
    font-weight: 600;
}
"""
DARK_STYLESHEET += """
QLabel#pageTitle {
    font-size: 24px;
    font-weight: 600;
    color: #F3F1FA;
}

QLabel#subtitle {
    color: #9593AD;
    font-size: 14px;
}

QLabel#sectionTitle {
    font-size: 16px;
    font-weight: 600;
    color: #EDEBF5;
}

QLabel#muted {
    color: #8B899F;
    font-size: 11px;
}

QLabel#recentItem {
    color: #C7C4DC;
    font-size: 12px;
    padding: 7px 10px;
    border-left: 2px solid #3A3550;
    background-color: #131319;
    border-radius: 6px;
}
"""
DARK_STYLESHEET += """
QPushButton#navButton {
    text-align: left;
    padding: 10px 12px;
    border: none;
    border-radius: 10px;
    color: #9896AC;
    background: transparent;
    font-size: 13px;
}

QPushButton#navButton:hover {
    background-color: #17171F;
    color: #E8E6F2;
}

QPushButton#navButton:checked {
    background-color: #1E1A34;
    color: #D7C9FC;
    font-weight: 600;
    border: 1px solid #38305C;
}

QPushButton#navButton:pressed {
    background-color: #241D3D;
}
"""
DARK_STYLESHEET += """
QFrame#statCard {
    background: qlineargradient(
        x1:0, y1:0, x2:0, y2:1,
        stop:0 #15151E, stop:1 #121219
    );
    border: 1px solid #232330;
    border-radius: 14px;
}

QFrame#statCardFeatured {
    background: qlineargradient(
        x1:0, y1:0, x2:1, y2:1,
        stop:0 #221C3B, stop:1 #171A30
    );
    border: 1px solid #332A56;
    border-radius: 16px;
}

QLabel#cardHeading {
    color: #8D8BA3;
    font-size: 11px;
    font-weight: 600;
    letter-spacing: 0.5px;
}

QLabel#cardValue {
    color: #F6F4FC;
    font-size: 28px;
    font-weight: 700;
}

QLabel#cardValueFeatured {
    color: #D9CCFF;
    font-size: 34px;
    font-weight: 700;
}
"""
DARK_STYLESHEET += """
QFrame#emptyState {
    background-color: #121218;
    border: 1px dashed #2A2A3A;
    border-radius: 16px;
}

QLabel#emptyIcon {
    font-size: 32px;
    color: #4B4A63;
}

QLabel#emptyTitle {
    font-size: 15px;
    font-weight: 600;
    color: #D8D6E8;
}

QLabel#emptyMessage {
    color: #86869C;
    font-size: 12px;
}
"""
DARK_STYLESHEET += """
QLineEdit {
    background-color: #15151D;
    border: 1px solid #2A2A3A;
    border-radius: 8px;
    padding: 9px 11px;
    color: #EDEBF5;
    selection-background-color: #4F3F8C;
}

QLineEdit:focus {
    border: 1px solid #8B74E8;
}

QComboBox {
    background-color: #15151D;
    border: 1px solid #2A2A3A;
    border-radius: 8px;
    padding: 8px 11px;
    color: #EDEBF5;
}

QComboBox:hover {
    border: 1px solid #3A3652;
}

QComboBox::drop-down {
    border: none;
    width: 24px;
}

QComboBox QAbstractItemView {
    background-color: #17171F;
    border: 1px solid #2A2A3A;
    selection-background-color: #332A56;
    color: #EDEBF5;
    outline: none;
}
"""
DARK_STYLESHEET += """
QPushButton {
    background-color: #6B59D6;
    color: #FBFAFF;
    border: none;
    border-radius: 8px;
    padding: 9px 16px;
    font-weight: 500;
}

QPushButton:hover {
    background-color: #7A68E8;
}

QPushButton:pressed {
    background-color: #5A49C2;
}

QPushButton:disabled {
    background-color: #202028;
    color: #55546A;
}

QPushButton:focus {
    outline: none;
    border: 1px solid #B6A6F7;
}

QPushButton#toolbarButton {
    background-color: transparent;
    color: #C9BFEF;
    border: 1px solid #2E2A44;
}

QPushButton#toolbarButton:hover {
    background-color: #17171F;
    border: 1px solid #3A3652;
}

QPushButton#toolbarButton:pressed {
    background-color: #1C1C27;
}

QPushButton#toolbarButton:disabled {
    background-color: transparent;
    color: #44425A;
    border: 1px solid #1E1E2A;
}
"""
DARK_STYLESHEET += """
QPushButton#dangerButton {
    background-color: #D64060;
    color: white;
    border: none;
}

QPushButton#dangerButton:hover {
    background-color: #C22E4D;
}

QPushButton#dangerButton:pressed {
    background-color: #A9243F;
}

QPushButton#themeOption {
    background-color: #15151D;
    border: 1px solid #2A2A3A;
    color: #9896AC;
    padding: 9px 20px;
    border-radius: 9px;
}

QPushButton#themeOption:hover {
    background-color: #1C1C27;
}

QPushButton#themeOption:checked {
    background-color: #6B59D6;
    color: white;
    border: 1px solid #8B74E8;
    font-weight: 600;
}

QLabel#dialogError {
    color: #F2708A;
    font-size: 12px;
}
"""
DARK_STYLESHEET += """
QStatusBar {
    color: #86869C;
    background-color: #0A0A0E;
}

QTableWidget#dataTable {
    background-color: #121218;
    border: 1px solid #232330;
    border-radius: 12px;
    gridline-color: #1E1E2A;
    alternate-background-color: #15151E;
    selection-background-color: #2A2444;
    selection-color: #EDEBF5;
}

QTableWidget#dataTable::item {
    padding: 7px;
    border: none;
}

QHeaderView::section {
    background-color: #121218;
    color: #86869C;
    border: none;
    border-bottom: 1px solid #232330;
    padding: 9px 8px;
    font-weight: 600;
    font-size: 11px;
}
"""
DARK_STYLESHEET += """
QPlainTextEdit {
    background-color: #121218;
    border: 1px solid #232330;
    border-radius: 10px;
    padding: 10px;
    color: #E8E6F2;
    selection-background-color: #4F3F8C;
}

QScrollBar:vertical {
    background: transparent;
    width: 11px;
    margin: 2px;
}

QScrollBar::handle:vertical {
    background: #2A2A3A;
    border-radius: 5px;
    min-height: 24px;
}

QScrollBar::handle:vertical:hover {
    background: #38384C;
}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0px;
}

QScrollBar:horizontal {
    background: transparent;
    height: 11px;
    margin: 2px;
}

QScrollBar::handle:horizontal {
    background: #2A2A3A;
    border-radius: 5px;
    min-width: 24px;
}

QScrollBar::handle:horizontal:hover {
    background: #38384C;
}

QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {
    width: 0px;
}

QListWidget {
    background-color: #121218;
    border: 1px solid #232330;
    border-radius: 10px;
    color: #E8E6F2;
    padding: 4px;
}

QListWidget::item {
    padding: 7px 8px;
    border-radius: 6px;
}

QListWidget::item:selected {
    background-color: #2A2444;
    color: #EDEBF5;
}
"""


LIGHT_STYLESHEET = """
QMainWindow, QWidget {
    background-color: #F7F6FB;
    color: #211E33;
    font-family: Segoe UI;
    font-size: 13px;
}

/* The base rule above paints every QWidget, labels included, which
   shows up as a darker bar behind any label sitting on a card. */
QLabel {
    background: transparent;
}

/* Container holding per-row action buttons inside a table cell. */
QWidget#cellActions {
    background: transparent;
}
"""
LIGHT_STYLESHEET += """
QPushButton#breadcrumb {
    background: transparent;
    color: #6A48D6;
    border: none;
    border-radius: 7px;
    padding: 5px 10px;
}

QPushButton#breadcrumb:hover {
    background-color: #EDE9FA;
    color: #5636B8;
}

QFrame#sidebar {
    background-color: #FFFFFF;
    border-right: 1px solid #E8E5F2;
}

QFrame#sidebarDivider {
    background-color: #E8E5F2;
    border: none;
}

QLabel#logo {
    color: #6A48D6;
    font-size: 22px;
    font-weight: 600;
    letter-spacing: 1px;
}

QLabel#sectionLabel {
    color: #A6A3BE;
    font-size: 10px;
    font-weight: 600;
}
"""
LIGHT_STYLESHEET += """
QLabel#pageTitle {
    font-size: 24px;
    font-weight: 600;
    color: #1B1830;
}

QLabel#subtitle {
    color: #6B6880;
    font-size: 14px;
}

QLabel#sectionTitle {
    font-size: 16px;
    font-weight: 600;
    color: #1B1830;
}

QLabel#muted {
    color: #726F89;
    font-size: 11px;
}

QLabel#recentItem {
    color: #413D5C;
    font-size: 12px;
    padding: 7px 10px;
    border-left: 2px solid #C9BFEF;
    background-color: #FBFAFE;
    border-radius: 6px;
}
"""
LIGHT_STYLESHEET += """
QPushButton#navButton {
    text-align: left;
    padding: 10px 12px;
    border: none;
    border-radius: 10px;
    color: #5D5A75;
    background: transparent;
    font-size: 13px;
}

QPushButton#navButton:hover {
    background-color: #F1EEFC;
    color: #1B1830;
}

QPushButton#navButton:checked {
    background-color: #EAE3FC;
    color: #5636B8;
    font-weight: 600;
    border: 1px solid #D3C4F5;
}

QPushButton#navButton:pressed {
    background-color: #E1D7FA;
}
"""
LIGHT_STYLESHEET += """
QFrame#statCard {
    background: qlineargradient(
        x1:0, y1:0, x2:0, y2:1,
        stop:0 #FFFFFF, stop:1 #FBFAFE
    );
    border: 1px solid #EAE7F5;
    border-radius: 14px;
}

QFrame#statCardFeatured {
    background: qlineargradient(
        x1:0, y1:0, x2:1, y2:1,
        stop:0 #EFE8FD, stop:1 #F7F2FE
    );
    border: 1px solid #D9CCF5;
    border-radius: 16px;
}

QLabel#cardHeading {
    color: #726F89;
    font-size: 11px;
    font-weight: 600;
    letter-spacing: 0.5px;
}

QLabel#cardValue {
    color: #1B1830;
    font-size: 28px;
    font-weight: 700;
}

QLabel#cardValueFeatured {
    color: #5636B8;
    font-size: 34px;
    font-weight: 700;
}
"""
LIGHT_STYLESHEET += """
QFrame#emptyState {
    background-color: #FCFBFE;
    border: 1px dashed #D8D3EC;
    border-radius: 16px;
}

QLabel#emptyIcon {
    font-size: 32px;
    color: #BDB8D6;
}

QLabel#emptyTitle {
    font-size: 15px;
    font-weight: 600;
    color: #2C2844;
}

QLabel#emptyMessage {
    color: #726F89;
    font-size: 12px;
}
"""
LIGHT_STYLESHEET += """
QLineEdit {
    background-color: #FFFFFF;
    border: 1px solid #DCD8EC;
    border-radius: 8px;
    padding: 9px 11px;
    color: #1B1830;
    selection-background-color: #D6C9F7;
}

QLineEdit:focus {
    border: 1px solid #8B65E8;
}

QComboBox {
    background-color: #FFFFFF;
    border: 1px solid #DCD8EC;
    border-radius: 8px;
    padding: 8px 11px;
    color: #1B1830;
}

QComboBox:hover {
    border: 1px solid #C4B8E8;
}

QComboBox::drop-down {
    border: none;
    width: 24px;
}

QComboBox QAbstractItemView {
    background-color: #FFFFFF;
    border: 1px solid #DCD8EC;
    selection-background-color: #EAE3FC;
    color: #1B1830;
    outline: none;
}
"""
LIGHT_STYLESHEET += """
QPushButton {
    background-color: #6A48D6;
    color: #FFFFFF;
    border: none;
    border-radius: 8px;
    padding: 9px 16px;
    font-weight: 500;
}

QPushButton:hover {
    background-color: #5D3BC9;
}

QPushButton:pressed {
    background-color: #4C2FAD;
}

QPushButton:disabled {
    background-color: #EDEBF5;
    color: #B1AEC4;
}

QPushButton:focus {
    outline: none;
    border: 1px solid #8B65E8;
}

QPushButton#toolbarButton {
    background-color: transparent;
    color: #5636B8;
    border: 1px solid #DCD5F0;
}

QPushButton#toolbarButton:hover {
    background-color: #F1EEFC;
    border: 1px solid #C9BFEF;
}

QPushButton#toolbarButton:pressed {
    background-color: #E7E1FA;
}

QPushButton#toolbarButton:disabled {
    background-color: transparent;
    color: #B1AEC4;
    border: 1px solid #EAE7F5;
}
"""
LIGHT_STYLESHEET += """
QPushButton#dangerButton {
    background-color: #E0435B;
    color: white;
    border: none;
}

QPushButton#dangerButton:hover {
    background-color: #C9314A;
}

QPushButton#dangerButton:pressed {
    background-color: #AD2740;
}

QPushButton#themeOption {
    background-color: #FFFFFF;
    border: 1px solid #DCD8EC;
    color: #5D5A75;
    padding: 9px 20px;
    border-radius: 9px;
}

QPushButton#themeOption:hover {
    background-color: #F1EEFC;
}

QPushButton#themeOption:checked {
    background-color: #6A48D6;
    color: white;
    border: 1px solid #8B65E8;
    font-weight: 600;
}

QLabel#dialogError {
    color: #D6334F;
    font-size: 12px;
}
"""
LIGHT_STYLESHEET += """
QStatusBar {
    color: #726F89;
    background-color: #FFFFFF;
}

QTableWidget#dataTable {
    background-color: #FFFFFF;
    border: 1px solid #EAE7F5;
    border-radius: 12px;
    gridline-color: #F0EDF9;
    alternate-background-color: #FBFAFE;
    selection-background-color: #EAE3FC;
    selection-color: #1B1830;
}

QTableWidget#dataTable::item {
    padding: 7px;
    border: none;
}

QHeaderView::section {
    background-color: #FFFFFF;
    color: #726F89;
    border: none;
    border-bottom: 1px solid #EAE7F5;
    padding: 9px 8px;
    font-weight: 600;
    font-size: 11px;
}
"""
LIGHT_STYLESHEET += """
QPlainTextEdit {
    background-color: #FFFFFF;
    border: 1px solid #EAE7F5;
    border-radius: 10px;
    padding: 10px;
    color: #211E33;
    selection-background-color: #D6C9F7;
}

QScrollBar:vertical {
    background: transparent;
    width: 11px;
    margin: 2px;
}

QScrollBar::handle:vertical {
    background: #DCD8EC;
    border-radius: 5px;
    min-height: 24px;
}

QScrollBar::handle:vertical:hover {
    background: #C4BCE0;
}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0px;
}

QScrollBar:horizontal {
    background: transparent;
    height: 11px;
    margin: 2px;
}

QScrollBar::handle:horizontal {
    background: #DCD8EC;
    border-radius: 5px;
    min-width: 24px;
}

QScrollBar::handle:horizontal:hover {
    background: #C4BCE0;
}

QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {
    width: 0px;
}

QListWidget {
    background-color: #FFFFFF;
    border: 1px solid #EAE7F5;
    border-radius: 10px;
    color: #211E33;
    padding: 4px;
}

QListWidget::item {
    padding: 7px 8px;
    border-radius: 6px;
}

QListWidget::item:selected {
    background-color: #EAE3FC;
    color: #1B1830;
}
"""

THEMES = {"dark": DARK_STYLESHEET, "light": LIGHT_STYLESHEET}
