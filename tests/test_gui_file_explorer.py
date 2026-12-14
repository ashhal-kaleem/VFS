"""Headless GUI tests for Stage 6.1: My Files and Recent Files.

Modal dialogs (ask_text, editor, move picker, confirm) would block
forever offscreen, so each is replaced with a deterministic stand-in
that simulates the user's choice. Everything else is the real widget
driving the real AppContext on a temp storage root.
"""

import pytest
from PySide6.QtWidgets import QDialog, QMessageBox

import ui.file_explorer as fe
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


def _answer_text(monkeypatch, value):
    monkeypatch.setattr(fe, "ask_text", lambda *a, **k: value)


def _select_row_by_name(page, name):
    for row, node in enumerate(page._row_nodes):
        if node["name"] == name:
            page.table.selectRow(row)
            return row
    raise AssertionError(f"{name} not listed")


def _names(page):
    return [n["name"] for n in page._row_nodes]


# -- My Files --------------------------------------------------------------

def test_my_files_starts_empty_with_action_buttons_disabled(qapp, window):
    page = window.my_files_page
    assert not page.empty_state.isHidden()
    assert page.table.isHidden()
    for b in (page.open_button, page.rename_button, page.move_button, page.delete_button):
        assert b.isEnabled() is False


def test_new_file_button_creates_a_listed_file(qapp, ctx, window, monkeypatch):
    _answer_text(monkeypatch, "notes.txt")
    page = window.my_files_page
    page.new_file_button.click()
    qapp.processEvents()

    assert _names(page) == ["notes.txt"]
    assert page.table.isHidden() is False
    assert page.empty_state.isHidden() is True


def test_new_file_cancelled_creates_nothing(qapp, ctx, window, monkeypatch):
    _answer_text(monkeypatch, None)
    page = window.my_files_page
    page.new_file_button.click()
    qapp.processEvents()
    assert _names(page) == []


def test_new_folder_then_double_click_navigates_in_and_breadcrumb_returns(
    qapp, ctx, window, monkeypatch
):
    page = window.my_files_page
    _answer_text(monkeypatch, "Projects")
    page.new_folder_button.click()
    qapp.processEvents()
    assert _names(page) == ["Projects"]

    folder_id = page._row_nodes[0]["id"]
    page._on_row_double_clicked(0, 0)
    qapp.processEvents()
    assert page.current_parent_id == folder_id
    assert not page.empty_state.isHidden()

    page.navigate(ctx.db.get_root_id())
    qapp.processEvents()
    assert _names(page) == ["Projects"]


def test_selecting_a_file_enables_buttons_and_shows_metadata(qapp, ctx, window):
    node = ctx.files.create_file(ctx.db.get_root_id(), "a.txt")
    ctx.files.write_file(node["id"], b"12345")
    window.events.files_changed.emit()
    qapp.processEvents()

    page = window.my_files_page
    _select_row_by_name(page, "a.txt")
    qapp.processEvents()

    assert page.rename_button.isEnabled() and page.delete_button.isEnabled()
    assert "a.txt" in page.metadata_labels["name"].text()
    assert "5 bytes" in page.metadata_labels["size"].text()


def test_rename_button_renames_the_file(qapp, ctx, window, monkeypatch):
    node = ctx.files.create_file(ctx.db.get_root_id(), "old.txt")
    window.events.files_changed.emit()
    page = window.my_files_page
    _select_row_by_name(page, "old.txt")

    _answer_text(monkeypatch, "new.txt")
    page.rename_button.click()
    qapp.processEvents()

    assert _names(page) == ["new.txt"]
    assert ctx.db.get_node(node["id"])["name"] == "new.txt"


def test_move_button_moves_file_into_chosen_folder(qapp, ctx, window, monkeypatch):
    root = ctx.db.get_root_id()
    folder = ctx.files.create_directory(root, "Dest")
    node = ctx.files.create_file(root, "a.txt")
    window.events.files_changed.emit()
    page = window.my_files_page
    _select_row_by_name(page, "a.txt")

    def fake_exec(self):
        for i in range(self.list_widget.count()):
            item = self.list_widget.item(i)
            if item.data(fe.Qt.ItemDataRole.UserRole) == folder["id"]:
                self.list_widget.setCurrentItem(item)
        self._accept()
        return QDialog.DialogCode.Accepted
    monkeypatch.setattr(fe._MoveDialog, "exec", fake_exec)

    page.move_button.click()
    qapp.processEvents()

    assert ctx.db.get_node(node["id"])["parent_id"] == folder["id"]
    assert "a.txt" not in _names(page)


def test_delete_confirmed_moves_file_to_trash(qapp, ctx, window, auto_confirm):
    node = ctx.files.create_file(ctx.db.get_root_id(), "a.txt")
    window.events.files_changed.emit()
    page = window.my_files_page
    _select_row_by_name(page, "a.txt")

    page.delete_button.click()
    qapp.processEvents()

    assert _names(page) == []
    assert ctx.db.get_node(node["id"])["is_trashed"] == 1
    assert window.trash_page.table.rowCount() == 1


def test_delete_declined_keeps_file(qapp, ctx, window, decline):
    node = ctx.files.create_file(ctx.db.get_root_id(), "a.txt")
    window.events.files_changed.emit()
    page = window.my_files_page
    _select_row_by_name(page, "a.txt")

    page.delete_button.click()
    qapp.processEvents()

    assert _names(page) == ["a.txt"]
    assert ctx.db.get_node(node["id"])["is_trashed"] == 0


def test_open_file_editor_save_writes_content(qapp, ctx, window, monkeypatch):
    node = ctx.files.create_file(ctx.db.get_root_id(), "a.txt")
    ctx.files.write_file(node["id"], b"before")
    window.events.files_changed.emit()
    page = window.my_files_page
    _select_row_by_name(page, "a.txt")

    captured = {}

    def fake_exec(self):
        captured["text"] = self.editor.toPlainText()
        self.editor.setPlainText("after edit")
        self.save_button.click()
        return QDialog.DialogCode.Accepted
    monkeypatch.setattr(fe.FileEditorDialog, "exec", fake_exec)

    page.open_button.click()
    qapp.processEvents()

    assert captured["text"] == "before"
    assert ctx.files.read_file(node["id"]) == b"after edit"


def test_editor_save_version_records_snapshot(qapp, ctx, window, monkeypatch):
    node = ctx.files.create_file(ctx.db.get_root_id(), "a.txt")
    ctx.files.write_file(node["id"], b"v1")
    window.events.files_changed.emit()
    page = window.my_files_page
    _select_row_by_name(page, "a.txt")

    monkeypatch.setattr(fe, "ask_text", lambda *a, **k: "from editor")
    monkeypatch.setattr(fe, "show_info", lambda *a, **k: None)

    def fake_exec(self):
        self.editor.setPlainText("v2 text")
        self.save_version_button.click()
        return QDialog.DialogCode.Accepted
    monkeypatch.setattr(fe.FileEditorDialog, "exec", fake_exec)

    page.open_button.click()
    qapp.processEvents()

    versions = ctx.versions.list_versions(node["id"])
    assert len(versions) == 1
    assert versions[0]["commit_message"] == "from editor"
    assert ctx.files.read_file(node["id"]) == b"v2 text"


def test_opening_binary_file_shows_error_not_editor(qapp, ctx, window, monkeypatch):
    node = ctx.files.create_file(ctx.db.get_root_id(), "blob.bin")
    ctx.files.write_file(node["id"], b"\xff\xfe\x00\x80")
    window.events.files_changed.emit()
    page = window.my_files_page
    _select_row_by_name(page, "blob.bin")

    errors = []
    monkeypatch.setattr(fe, "show_error", lambda *a, **k: errors.append(a))

    def boom(self):
        raise AssertionError("editor must not open for binary data")
    monkeypatch.setattr(fe.FileEditorDialog, "exec", boom)

    page.open_button.click()
    qapp.processEvents()
    assert len(errors) == 1


# -- Recent Files ----------------------------------------------------------

def test_recent_files_empty_until_a_file_is_opened(qapp, ctx, window):
    ctx.files.create_file(ctx.db.get_root_id(), "a.txt")
    window.events.files_changed.emit()
    page = window.recent_files_page
    assert page.table.rowCount() == 0
    assert not page.empty_state.isHidden()


def test_recent_files_lists_opened_file_newest_first(qapp, ctx, window):
    root = ctx.db.get_root_id()
    a = ctx.files.create_file(root, "a.txt")
    b = ctx.files.create_file(root, "b.txt")
    ctx.files.open_file(a["id"])
    ctx.files.open_file(b["id"])
    window.events.files_changed.emit()

    page = window.recent_files_page
    assert page.table.rowCount() == 2
    assert page.table.item(0, 0).text() == "b.txt"
    assert page.table.isHidden() is False


def test_recent_files_double_click_opens_editor(qapp, ctx, window, monkeypatch):
    node = ctx.files.create_file(ctx.db.get_root_id(), "a.txt")
    ctx.files.write_file(node["id"], b"hi")
    ctx.files.open_file(node["id"])
    window.events.files_changed.emit()

    seen = {}

    def fake_exec(self):
        seen["text"] = self.editor.toPlainText()
        return QDialog.DialogCode.Accepted
    monkeypatch.setattr(fe.FileEditorDialog, "exec", fake_exec)

    window.recent_files_page._open_row(0, 0)
    assert seen["text"] == "hi"
