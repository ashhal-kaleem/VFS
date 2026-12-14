"""Regression tests for visual defects found by looking at the real app
under WSLg (see tools/wslg_walkthrough.py). Each test pins the cause of
one defect rather than the pixels, so it runs offscreen too.
"""

import pytest
from PySide6.QtWidgets import QPushButton, QScrollArea

from app_context import AppContext
from ui.components import PageHeader
from ui.main_window import MainWindow
from ui.styles import DARK_STYLESHEET, LIGHT_STYLESHEET


@pytest.fixture
def ctx(tmp_path):
    context = AppContext.open(tmp_path / "storage")
    yield context
    context.close()


@pytest.fixture
def window(qapp, ctx):
    win = MainWindow(ctx)
    yield win
    win.close()


@pytest.mark.parametrize("sheet", [DARK_STYLESHEET, LIGHT_STYLESHEET], ids=["dark", "light"])
def test_stylesheet_keeps_labels_and_cell_containers_transparent(sheet):
    # The base `QWidget` rule paints every widget; without these, labels
    # on a card show a darker bar and row buttons sit in a dark box.
    assert "QLabel {\n    background: transparent;" in sheet
    assert "QWidget#cellActions {\n    background: transparent;" in sheet
    assert "QPushButton#breadcrumb {" in sheet


def _assert_buttons_full_height(qapp, window, page):
    window.show()
    window.stack.setCurrentWidget(page)
    for _ in range(3):
        qapp.processEvents()
    buttons = [b for b in page.findChildren(QPushButton)
               if b.isVisible() and b.parent() is not None
               and b.parent().objectName() == "cellActions"]
    assert buttons, "no row action buttons were rendered"
    for b in buttons:
        # Cell widgets lose the table's ::item padding (6px top and
        # bottom) from their height; a squeezed button clips its text.
        assert b.height() >= b.sizeHint().height(), b.text()


def test_trash_row_buttons_get_their_full_height(qapp, ctx, window):
    node = ctx.files.create_file(ctx.db.get_root_id(), "a.txt")
    ctx.versions.delete_file_with_safety_snapshot(node["id"])
    window.events.notify_trash_moved()
    _assert_buttons_full_height(qapp, window, window.trash_page)


def test_version_history_row_buttons_get_their_full_height(qapp, ctx, window):
    node = ctx.files.create_file(ctx.db.get_root_id(), "a.txt")
    ctx.files.write_file(node["id"], b"x")
    ctx.versions.save_version(node["id"], "v1")
    window.events.files_changed.emit()
    page = window.version_history_page
    page.file_picker.setCurrentIndex(page.file_picker.findData(node["id"]))
    _assert_buttons_full_height(qapp, window, page)


def test_integrity_row_buttons_get_their_full_height(qapp, ctx, window):
    from tests.test_gui_foundation import pump
    node = ctx.files.create_file(ctx.db.get_root_id(), "a.txt")
    ctx.files.write_file(node["id"], b"x")
    (ctx.storage_root / "files" / str(node["id"])).unlink()
    (ctx.storage_root / "files" / "999999").write_bytes(b"orphan")
    page = window.integrity_page
    page.run_audit()
    pump(qapp, lambda: page._report is not None)
    _assert_buttons_full_height(qapp, window, page)


def test_row_action_containers_are_styled_as_cell_actions(qapp, ctx, window):
    node = ctx.files.create_file(ctx.db.get_root_id(), "a.txt")
    ctx.versions.delete_file_with_safety_snapshot(node["id"])
    window.events.notify_trash_moved()
    container = window.trash_page.table.cellWidget(0, 3)
    assert container.objectName() == "cellActions"
    assert container.layout().contentsMargins().top() == 0


def test_repeated_trash_refresh_leaves_no_stale_cell_widgets(qapp, ctx, window):
    node = ctx.files.create_file(ctx.db.get_root_id(), "a.txt")
    ctx.versions.delete_file_with_safety_snapshot(node["id"])
    for _ in range(4):
        window.events.files_changed.emit()
        window.events.notify_trash_moved()
    table = window.trash_page.table
    window.stack.setCurrentWidget(window.trash_page)
    window.show()
    qapp.processEvents()
    restores = [b for b in table.findChildren(QPushButton)
                if b.text() == "Restore" and b.isVisible()]
    assert len(restores) == table.rowCount() == 1


def test_breadcrumb_buttons_are_styled_and_not_duplicated(qapp, ctx, window):
    page = window.my_files_page
    folder = ctx.files.create_directory(ctx.db.get_root_id(), "Sub")
    for _ in range(3):
        page.navigate(folder["id"])
        page.navigate(ctx.db.get_root_id())
    crumbs = [b for b in page.findChildren(QPushButton) if b.objectName() == "breadcrumb"]
    assert len(crumbs) == 1


def test_compare_header_is_replaced_not_stacked(qapp, window):
    page = window.compare_page
    for _ in range(3):
        page.show_diff("Version 1", "Version 2", ["+x\n"])
    window.stack.setCurrentWidget(page)
    window.show()
    qapp.processEvents()
    visible = [h for h in page.findChildren(PageHeader) if h.isVisible()]
    assert len(visible) == 1


def test_integrity_page_scrolls_and_tables_fit_their_rows(qapp, ctx, window):
    page = window.integrity_page
    assert page.findChild(QScrollArea) is not None

    for i in range(3):
        node = ctx.files.create_file(ctx.db.get_root_id(), f"f{i}.txt")
        ctx.files.write_file(node["id"], b"x")
        (ctx.storage_root / "files" / str(node["id"])).unlink()
    page.run_audit()
    from tests.test_gui_foundation import pump
    pump(qapp, lambda: page._report is not None)

    table = page.files_table
    row = table.verticalHeader().defaultSectionSize()
    assert table.rowCount() == 3
    # tall enough for every row, so it doesn't need its own scrollbar
    assert table.height() >= 3 * row


def test_dashboard_packs_content_to_the_top_when_there_is_data(qapp, ctx, window):
    # With data, the empty state is hidden; a trailing spacer must absorb
    # spare height so the header/cards/list aren't spread apart.
    ctx.files.create_file(ctx.db.get_root_id(), "a.txt")
    window.events.files_changed.emit()
    page = window.dashboard_page
    last = page.layout().itemAt(page.layout().count() - 1)
    assert last.spacerItem() is not None
