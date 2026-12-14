"""Tests for the Stage 6.0 GUI foundation: RefreshBus, TaskRunner, the
shared dialogs, and MainWindow's wiring to AppContext. Runs headless
(see conftest.py)."""

import threading
import time

import pytest
from PySide6.QtWidgets import QDialog, QMessageBox

import ui.main_window as main_window_module
from app_context import AppContext, StorageInitError
from core.file_manager import (
    FileManagerError, InvalidOperationError, RestoreConflictError,
)
from core.integrity import IntegrityError, NothingToRecoverError
from core.version_control import (
    NothingToCompareError, SnapshotCorruptedError, VersionControlError,
)
from database.db_manager import DuplicateNameError, NodeNotFoundError
from os_layer.file_lock import FileLockTimeoutError
from os_layer.file_operations import StoragePathError
from ui.dialogs import (
    TextInputDialog, ask_text, build_confirm_box, confirm, describe_error,
    show_error, show_info,
)
from ui.main_window import MainWindow
from ui.refresh import RefreshBus
from ui.styles import THEMES
from ui.workers import TaskRunner


def pump(qapp, condition, timeout=5.0):
    """Run the Qt event loop until condition() is true (queued signals
    from worker threads are delivered while it spins)."""
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("timed out waiting for condition")
        qapp.processEvents()
        time.sleep(0.005)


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


# -- RefreshBus ----------------------------------------------------------

def collect(bus):
    seen = []
    bus.files_changed.connect(lambda: seen.append("files"))
    bus.trash_changed.connect(lambda: seen.append("trash"))
    bus.versions_changed.connect(lambda n: seen.append(("versions", n)))
    bus.integrity_changed.connect(lambda: seen.append("integrity"))
    return seen


def test_trash_move_notifies_both_files_and_trash(qapp):
    bus = RefreshBus()
    seen = collect(bus)
    bus.notify_trash_moved()
    assert sorted(seen) == ["files", "trash"]


def test_content_restore_notifies_that_nodes_versions_and_files(qapp):
    bus = RefreshBus()
    seen = collect(bus)
    bus.notify_content_restored(42)
    assert ("versions", 42) in seen and "files" in seen
    assert "trash" not in seen


def test_integrity_recovery_notifies_files_and_integrity(qapp):
    bus = RefreshBus()
    seen = collect(bus)
    bus.notify_integrity_recovery()
    assert sorted(seen) == ["files", "integrity"]


def test_signals_can_be_emitted_individually(qapp):
    bus = RefreshBus()
    seen = collect(bus)
    bus.files_changed.emit()
    bus.versions_changed.emit(7)
    assert seen == ["files", ("versions", 7)]


# -- TaskRunner ---------------------------------------------------------------

def test_task_runs_off_the_ui_thread_and_calls_back_on_it(qapp):
    runner = TaskRunner()
    main_id = threading.get_ident()
    seen = {}

    def work():
        seen["worker"] = threading.get_ident()
        return 21 * 2

    def done(result):
        seen["callback"] = threading.get_ident()
        seen["result"] = result

    runner.submit(work, on_success=done)
    pump(qapp, lambda: "result" in seen)

    assert seen["result"] == 42
    assert seen["worker"] != main_id
    assert seen["callback"] == main_id
    assert runner.active_count == 0
    runner.shutdown()


def test_task_error_goes_to_on_error_on_the_ui_thread(qapp):
    runner = TaskRunner()
    seen = {}

    def boom():
        raise ValueError("bad input")

    def failed(exc):
        seen["exc"] = exc
        seen["thread"] = threading.get_ident()

    runner.submit(boom, on_success=lambda r: seen.setdefault("wrong", True), on_error=failed)
    pump(qapp, lambda: "exc" in seen)

    assert isinstance(seen["exc"], ValueError) and str(seen["exc"]) == "bad input"
    assert seen["thread"] == threading.get_ident()
    assert "wrong" not in seen
    runner.shutdown()


def test_task_error_without_handler_is_never_silently_lost(qapp):
    runner = TaskRunner()
    unhandled = []
    runner.unhandled_error.connect(unhandled.append)

    def boom():
        raise RuntimeError("nobody was listening")

    runner.submit(boom)
    pump(qapp, lambda: unhandled)

    assert isinstance(unhandled[0], RuntimeError)
    runner.shutdown()


def test_many_tasks_all_deliver_their_own_result(qapp):
    runner = TaskRunner()
    results = {}
    for n in range(30):
        runner.submit(lambda n=n: n * n, on_success=lambda r, n=n: results.__setitem__(n, r))
    pump(qapp, lambda: len(results) == 30)
    assert results == {n: n * n for n in range(30)}
    runner.shutdown()


def test_submit_from_a_non_ui_thread_is_rejected(qapp):
    runner = TaskRunner()
    errors = []

    def attempt():
        try:
            runner.submit(lambda: None)
        except RuntimeError as exc:
            errors.append(exc)

    t = threading.Thread(target=attempt)
    t.start()
    t.join()
    assert len(errors) == 1
    runner.shutdown()


def test_after_shutdown_late_results_are_dropped_and_submit_is_refused(qapp):
    runner = TaskRunner()
    delivered, unhandled = [], []
    runner.unhandled_error.connect(unhandled.append)

    runner.submit(lambda: time.sleep(0.15) or "late", on_success=delivered.append)
    runner.shutdown()  # waits for the running task to finish

    for _ in range(20):  # give any queued delivery a chance to (wrongly) fire
        qapp.processEvents()
        time.sleep(0.005)

    assert delivered == [] and unhandled == []
    with pytest.raises(RuntimeError):
        runner.submit(lambda: None)


def test_a_real_integrity_audit_runs_through_the_runner(qapp, ctx):
    ids = ctx.files.create_file(ctx.db.get_root_id(), "a.txt")
    ctx.files.write_file(ids["id"], b"hello")
    runner = TaskRunner()
    report = {}
    runner.submit(ctx.integrity.full_audit, on_success=lambda r: report.update(r))
    pump(qapp, lambda: report)
    assert report["summary"]["files_ok"] == 1
    runner.shutdown()


# -- describe_error --------------------------------------------------------

@pytest.mark.parametrize("exc, headline", [
    (DuplicateNameError("x"), "That name is already in use"),
    (NodeNotFoundError("node 5 does not exist"), "That item no longer exists"),
    (RestoreConflictError("x"), "Can't restore: the name is taken"),
    (InvalidOperationError("x"), "That action isn't allowed"),
    (FileManagerError("x"), "The file operation failed"),
    (SnapshotCorruptedError("x"), "A saved version is damaged"),
    (NothingToCompareError("x"), "Nothing to compare"),
    (VersionControlError("x"), "The version operation failed"),
    (NothingToRecoverError("x"), "Nothing to recover from"),
    (IntegrityError("x"), "The integrity action failed"),
    (FileLockTimeoutError("x"), "The file is busy"),
    (StoragePathError("x"), "Invalid storage path"),
    (StorageInitError("x"), "Storage couldn't be opened"),
    (PermissionError("x"), "Permission denied"),
    (FileNotFoundError("x"), "A file was not found on disk"),
    (OSError("x"), "The operating system reported an error"),
])
def test_describe_error_picks_the_most_specific_headline(exc, headline):
    assert describe_error(exc)[0] == headline


def test_describe_error_keeps_the_backends_own_message_as_detail():
    assert describe_error(NodeNotFoundError("node 5 does not exist"))[1] == "node 5 does not exist"


def test_describe_error_never_hides_an_unknown_exception():
    headline, detail = describe_error(ValueError("boom"))
    assert headline == "Something unexpected went wrong"
    assert detail == "ValueError: boom"


def test_describe_error_with_an_empty_message_still_says_something():
    assert describe_error(IntegrityError(""))[1] == "IntegrityError"


# -- TextInputDialog -----------------------------------------------------

def test_text_dialog_ok_is_disabled_until_there_is_real_text(qapp):
    dialog = TextInputDialog("Rename", "New name:")
    assert dialog.ok_enabled() is False
    dialog.set_text("   ")
    assert dialog.ok_enabled() is False
    dialog.set_text("report.txt")
    assert dialog.ok_enabled() is True


def test_text_dialog_strips_surrounding_whitespace(qapp):
    dialog = TextInputDialog("Rename", "New name:")
    dialog.set_text("  report.txt \n")
    assert dialog.value() == "report.txt"


def test_text_dialog_prefills_and_allows_unchanged_text(qapp):
    dialog = TextInputDialog("Rename", "New name:", "old.txt")
    assert dialog.value() == "old.txt" and dialog.ok_enabled() is True


def test_text_dialog_validator_shows_a_message_and_blocks_ok(qapp):
    def no_slashes(text):
        return "Names can't contain '/'." if "/" in text else None

    dialog = TextInputDialog("New file", "Name:", validator=no_slashes)
    dialog.set_text("a/b")
    assert dialog.ok_enabled() is False
    assert dialog.error_text() == "Names can't contain '/'."
    assert not dialog._error.isHidden()

    dialog.set_text("ab")
    assert dialog.ok_enabled() is True
    assert dialog.error_text() == "" and dialog._error.isHidden()


def test_text_dialog_allow_empty_enables_ok_on_blank(qapp):
    dialog = TextInputDialog("Note", "Optional note:", allow_empty=True)
    assert dialog.ok_enabled() is True


def test_text_dialog_custom_ok_label(qapp):
    dialog = TextInputDialog("Save version", "Message:", ok_text="Save version")
    assert dialog._ok.text() == "Save version"


def test_text_dialog_accept_is_ignored_while_ok_is_disabled(qapp):
    dialog = TextInputDialog("Rename", "New name:")
    dialog.accept()  # e.g. Enter pressed on an empty field
    assert dialog.result() != QDialog.DialogCode.Accepted
    dialog.set_text("ok")
    dialog.accept()
    assert dialog.result() == QDialog.DialogCode.Accepted


def test_ask_text_returns_stripped_text_on_accept_and_none_on_cancel(qapp, monkeypatch):
    def accepting(self):
        self.set_text("  typed  ")
        self.accept()
        return self.result()

    monkeypatch.setattr(QDialog, "exec", accepting)
    assert ask_text(None, "Rename", "New name:") == "typed"

    def cancelling(self):
        self.set_text("typed but cancelled")
        self.reject()
        return self.result()

    monkeypatch.setattr(QDialog, "exec", cancelling)
    assert ask_text(None, "Rename", "New name:") is None


# -- confirmation --------------------------------------------------------

def test_confirm_box_defaults_to_cancel_so_enter_and_esc_cannot_confirm(qapp):
    box = build_confirm_box(None, "Delete", "Delete it?", "Delete")
    assert box.defaultButton().text() == "Cancel"
    assert box.escapeButton().text() == "Cancel"
    assert box._confirm_button.text() == "Delete"


def test_destructive_confirm_box_uses_warning_icon_and_red_button(qapp):
    box = build_confirm_box(None, "Delete", "Gone forever.", "Delete forever", destructive=True)
    assert box.icon() == QMessageBox.Icon.Warning
    assert box._confirm_button.objectName() == "dangerButton"

    plain = build_confirm_box(None, "Restore", "Restore it?", "Restore")
    assert plain.icon() == QMessageBox.Icon.Question
    assert plain._confirm_button.objectName() != "dangerButton"


def test_confirm_is_true_only_when_the_confirm_button_is_clicked(qapp, monkeypatch):
    monkeypatch.setattr(QMessageBox, "exec", lambda self: self._confirm_button.click())
    assert confirm(None, "Delete", "Sure?", "Delete") is True

    monkeypatch.setattr(QMessageBox, "exec", lambda self: self.escapeButton().click())
    assert confirm(None, "Delete", "Sure?", "Delete") is False

    monkeypatch.setattr(QMessageBox, "exec", lambda self: None)  # dismissed without clicking
    assert confirm(None, "Delete", "Sure?", "Delete") is False


# -- error / info boxes -----------------------------------------------------

def test_show_error_displays_headline_and_backend_detail_for_an_exception(qapp, monkeypatch):
    shown = {}

    def fake_exec(self):
        shown.update(text=self.text(), detail=self.informativeText(), icon=self.icon())

    monkeypatch.setattr(QMessageBox, "exec", fake_exec)
    show_error(None, DuplicateNameError("'a.txt' already exists here"))
    assert shown["text"] == "That name is already in use"
    assert shown["detail"] == "'a.txt' already exists here"
    assert shown["icon"] == QMessageBox.Icon.Critical


def test_show_error_accepts_a_plain_message(qapp, monkeypatch):
    shown = {}
    monkeypatch.setattr(
        QMessageBox, "exec",
        lambda self: shown.update(text=self.text(), detail=self.informativeText()),
    )
    show_error(None, "Pick a file first.")
    assert shown == {"text": "Pick a file first.", "detail": ""}


def test_show_info_displays_message(qapp, monkeypatch):
    shown = {}
    monkeypatch.setattr(
        QMessageBox, "exec",
        lambda self: shown.update(text=self.text(), icon=self.icon()),
    )
    show_info(None, "Audit finished.")
    assert shown == {"text": "Audit finished.", "icon": QMessageBox.Icon.Information}


# -- MainWindow wiring ------------------------------------------------------

def test_window_receives_the_shared_context_bus_and_runner(qapp, ctx, window):
    assert window.ctx is ctx
    assert isinstance(window.events, RefreshBus)
    assert isinstance(window.tasks, TaskRunner)


def test_window_still_navigates_and_switches_themes(qapp, window):
    window.set_active_page(1)
    assert window.stack.currentWidget() is window.my_files_page
    window.set_active_page("settings")
    assert window.stack.currentWidget() is window.settings_page

    window.apply_theme("light")
    assert window.styleSheet() == THEMES["light"]
    window.apply_theme("dark")
    assert window.styleSheet() == THEMES["dark"]


def test_both_themes_style_the_new_dialog_widgets():
    for name, sheet in THEMES.items():
        assert "QLabel#dialogError" in sheet, name
        assert "QPushButton#dangerButton" in sheet, name


def test_window_reports_a_background_failure_instead_of_swallowing_it(qapp, window, monkeypatch):
    reported = []
    monkeypatch.setattr(main_window_module, "show_error", lambda parent, exc: reported.append(exc))

    def boom():
        raise FileManagerError("background task failed")

    window.tasks.submit(boom)
    pump(qapp, lambda: reported)
    assert isinstance(reported[0], FileManagerError)


def test_closing_the_window_stops_its_task_runner_but_not_the_database(qapp, ctx):
    win = MainWindow(ctx)
    win.close()
    with pytest.raises(RuntimeError):
        win.tasks.submit(lambda: None)
    assert ctx.closed is False  # the creator of ctx closes it, not the window
    assert ctx.db.get_node(ctx.db.get_root_id()) is not None
