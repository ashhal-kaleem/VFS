"""Headless GUI tests for the Stage 6.2/6.3 screens: Trash, Version
History and Compare. Same conventions as
test_gui_integrity_dashboard_settings.py: offscreen Qt, real AppContext
on a temp storage root, and the real QPushButtons Qt renders in each
table cell are clicked rather than calling handlers directly.
"""

import pytest
from PySide6.QtCore import QItemSelectionModel
from PySide6.QtWidgets import QMessageBox, QPushButton

from app_context import AppContext
from ui.main_window import MainWindow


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


@pytest.fixture
def auto_confirm(monkeypatch):
    def fake_exec(self):
        if hasattr(self, "_confirm_button"):
            self._confirm_button.click()
    monkeypatch.setattr(QMessageBox, "exec", fake_exec)


@pytest.fixture
def decline(monkeypatch):
    def fake_exec(self):
        if hasattr(self, "_confirm_button"):
            self.escapeButton().click()
    monkeypatch.setattr(QMessageBox, "exec", fake_exec)


def _button_named(table, row, col, text):
    container = table.cellWidget(row, col)
    assert container is not None, f"no widget at ({row},{col})"
    for button in container.findChildren(QPushButton):
        if button.text() == text:
            return button
    raise AssertionError(f"no '{text}' button in cell ({row},{col})")


def _file_with_two_versions(ctx):
    node = ctx.files.create_file(ctx.db.get_root_id(), "a.txt")
    ctx.files.write_file(node["id"], b"hello world\n")
    ctx.versions.save_version(node["id"], "first")
    ctx.files.write_file(node["id"], b"hello world\nline two\n")
    ctx.versions.save_version(node["id"], "second")
    return node


def _pick(window, qapp, node_id):
    window.events.files_changed.emit()
    qapp.processEvents()
    page = window.version_history_page
    page.file_picker.setCurrentIndex(page.file_picker.findData(node_id))
    qapp.processEvents()
    return page


def _select_rows(page, rows):
    page.table.clearSelection()
    sm = page.table.selectionModel()
    for r in rows:
        sm.select(
            page.table.model().index(r, 0),
            QItemSelectionModel.SelectionFlag.Select
            | QItemSelectionModel.SelectionFlag.Rows,
        )


# -- Trash -----------------------------------------------------------------

def test_trash_starts_empty(qapp, window):
    page = window.trash_page
    assert page.table.rowCount() == 0
    assert not page.empty_state.isHidden()
    assert page.table.isHidden()


def test_trashed_file_appears_and_restore_button_brings_it_back(
    qapp, ctx, window, auto_confirm
):
    node = ctx.files.create_file(ctx.db.get_root_id(), "a.txt")
    ctx.versions.delete_file_with_safety_snapshot(node["id"])
    window.events.notify_trash_moved()

    page = window.trash_page
    assert page.table.rowCount() == 1
    assert page.table.item(0, 0).text() == "a.txt"
    assert page.table.isHidden() is False

    _button_named(page.table, 0, 3, "Restore").click()
    qapp.processEvents()

    assert page.table.rowCount() == 0
    assert not page.empty_state.isHidden()
    assert ctx.db.get_node(node["id"])["is_trashed"] == 0


def test_delete_forever_confirmed_removes_node_permanently(
    qapp, ctx, window, auto_confirm
):
    node = ctx.files.create_file(ctx.db.get_root_id(), "a.txt")
    ctx.versions.delete_file_with_safety_snapshot(node["id"])
    window.events.notify_trash_moved()

    page = window.trash_page
    _button_named(page.table, 0, 3, "Delete Forever").click()
    qapp.processEvents()

    assert page.table.rowCount() == 0
    assert ctx.db.get_node(node["id"]) is None


def test_delete_forever_declined_keeps_item_in_trash(qapp, ctx, window, decline):
    node = ctx.files.create_file(ctx.db.get_root_id(), "a.txt")
    ctx.versions.delete_file_with_safety_snapshot(node["id"])
    window.events.notify_trash_moved()

    page = window.trash_page
    _button_named(page.table, 0, 3, "Delete Forever").click()
    qapp.processEvents()

    assert page.table.rowCount() == 1
    assert ctx.db.get_node(node["id"]) is not None
    assert ctx.db.get_node(node["id"])["is_trashed"] == 1


# -- Version History -------------------------------------------------------

def test_version_history_starts_with_no_file_selected(qapp, window):
    page = window.version_history_page
    assert page.current_node_id is None
    assert not page.empty_state.isHidden()
    assert page.save_version_button.isEnabled() is False
    assert page.compare_button.isEnabled() is False


def test_picking_a_file_lists_its_versions(qapp, ctx, window):
    node = _file_with_two_versions(ctx)
    page = _pick(window, qapp, node["id"])

    assert page.table.rowCount() == 2
    assert page.table.isHidden() is False
    assert page.save_version_button.isEnabled() is True
    messages = {page.table.item(r, 2).text() for r in range(2)}
    assert messages == {"first", "second"}


def test_compare_button_needs_exactly_two_selected_rows(qapp, ctx, window):
    node = _file_with_two_versions(ctx)
    page = _pick(window, qapp, node["id"])

    _select_rows(page, [0])
    qapp.processEvents()
    assert page.compare_button.isEnabled() is False

    _select_rows(page, [0, 1])
    qapp.processEvents()
    assert page.compare_button.isEnabled() is True


def test_compare_selected_opens_compare_screen_with_real_diff(qapp, ctx, window):
    node = _file_with_two_versions(ctx)
    page = _pick(window, qapp, node["id"])
    _select_rows(page, [0, 1])
    qapp.processEvents()

    page.compare_button.click()
    qapp.processEvents()

    assert window.stack.currentWidget() is window.compare_page
    text = window.compare_page.diff_view.toPlainText()
    assert "+line two" in text
    assert "hello world" in text


def test_compare_to_current_button_diffs_against_live_content(qapp, ctx, window):
    node = _file_with_two_versions(ctx)
    ctx.files.write_file(node["id"], b"hello world\nline two\nline three\n")
    page = _pick(window, qapp, node["id"])

    # rows are listed newest-first or oldest-first; find version 1's row
    row = next(
        r for r in range(page.table.rowCount())
        if page.table.item(r, 0).text() == "1"
    )
    _button_named(page.table, row, 5, "Compare to current").click()
    qapp.processEvents()

    assert window.stack.currentWidget() is window.compare_page
    assert "+line three" in window.compare_page.diff_view.toPlainText()


def test_restore_confirmed_rewrites_file_and_adds_safety_version(
    qapp, ctx, window, auto_confirm
):
    node = _file_with_two_versions(ctx)
    page = _pick(window, qapp, node["id"])
    before = len(ctx.versions.list_versions(node["id"]))

    row = next(
        r for r in range(page.table.rowCount())
        if page.table.item(r, 0).text() == "1"
    )
    _button_named(page.table, row, 5, "Restore").click()
    qapp.processEvents()

    assert ctx.files.read_file(node["id"]) == b"hello world\n"
    assert len(ctx.versions.list_versions(node["id"])) == before + 1


def test_restore_declined_leaves_file_untouched(qapp, ctx, window, decline):
    node = _file_with_two_versions(ctx)
    page = _pick(window, qapp, node["id"])
    before = len(ctx.versions.list_versions(node["id"]))

    row = next(
        r for r in range(page.table.rowCount())
        if page.table.item(r, 0).text() == "1"
    )
    _button_named(page.table, row, 5, "Restore").click()
    qapp.processEvents()

    assert ctx.files.read_file(node["id"]) == b"hello world\nline two\n"
    assert len(ctx.versions.list_versions(node["id"])) == before


def test_save_version_button_creates_a_version(
    qapp, ctx, window, auto_confirm, monkeypatch
):
    node = ctx.files.create_file(ctx.db.get_root_id(), "a.txt")
    ctx.files.write_file(node["id"], b"data")
    page = _pick(window, qapp, node["id"])
    assert page.table.rowCount() == 0

    import ui.version_history as vh_mod
    monkeypatch.setattr(vh_mod, "ask_text", lambda *a, **k: "manual save")

    page.save_version_button.click()
    qapp.processEvents()

    assert page.table.rowCount() == 1
    assert page.table.item(0, 2).text() == "manual save"


def test_save_version_cancelled_creates_nothing(qapp, ctx, window, monkeypatch):
    node = ctx.files.create_file(ctx.db.get_root_id(), "a.txt")
    ctx.files.write_file(node["id"], b"data")
    page = _pick(window, qapp, node["id"])

    import ui.version_history as vh_mod
    monkeypatch.setattr(vh_mod, "ask_text", lambda *a, **k: None)

    page.save_version_button.click()
    qapp.processEvents()

    assert page.table.rowCount() == 0


# -- Compare ---------------------------------------------------------------

def test_compare_page_starts_empty(qapp, window):
    page = window.compare_page
    assert not page.empty_state.isHidden()
    assert page.diff_view.isHidden()


def test_compare_show_diff_renders_lines_and_hides_empty_state(qapp, window):
    page = window.compare_page
    page.show_diff("Version 1", "Version 2", ["--- a\n", "+++ b\n", "+new\n"])

    assert page.diff_view.isHidden() is False
    assert page.empty_state.isHidden() is True
    assert "+new" in page.diff_view.toPlainText()


def test_compare_identical_versions_shows_plain_message(qapp, window):
    page = window.compare_page
    page.show_diff("Version 1", "Version 2", [])
    assert page.diff_view.toPlainText() == "These two versions are identical."


def test_compare_back_button_returns_to_version_history(qapp, ctx, window):
    node = _file_with_two_versions(ctx)
    page = _pick(window, qapp, node["id"])
    _select_rows(page, [0, 1])
    qapp.processEvents()
    page.compare_button.click()
    qapp.processEvents()
    assert window.stack.currentWidget() is window.compare_page

    window.compare_page.back_button.click()
    qapp.processEvents()
    assert window.stack.currentWidget() is window.version_history_page
