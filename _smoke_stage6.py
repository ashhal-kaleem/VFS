import os, sys, tempfile, shutil
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, "/home/ashhal_kaleem/VFS")

from PySide6.QtWidgets import QApplication, QMessageBox
from PySide6.QtCore import QItemSelectionModel
from app_context import AppContext
from ui.main_window import MainWindow

# Headless: no one is present to click dialog buttons, so auto-accept
# every confirmation exactly like tests/test_gui_integrity_dashboard_settings.py's
# auto_confirm fixture does.
def _auto_confirm_exec(self):
    if hasattr(self, "_confirm_button"):
        self._confirm_button.click()
QMessageBox.exec = _auto_confirm_exec

tmp = tempfile.mkdtemp()
try:
    app = QApplication.instance() or QApplication([])
    ctx = AppContext.open(tmp + "/storage")
    win = MainWindow(ctx)

    root = ctx.db.get_root_id()
    f1 = ctx.files.create_file(root, "a.txt")
    ctx.files.write_file(f1["id"], b"hello world\n")
    ctx.versions.save_version(f1["id"], "first save")
    ctx.files.write_file(f1["id"], b"hello world\nline two\n")
    ctx.versions.save_version(f1["id"], "added line two")

    win.events.files_changed.emit()
    app.processEvents()

    vh = win.version_history_page
    idx = vh.file_picker.findData(f1["id"])
    assert idx != -1, "file not in picker"
    vh.file_picker.setCurrentIndex(idx)
    app.processEvents()
    assert vh.table.rowCount() == 2, vh.table.rowCount()

    vh.table.selectRow(0)
    vh.table.selectionModel().select(
        vh.table.model().index(1, 0),
        QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows,
    )
    app.processEvents()
    print("compare button enabled:", vh.compare_button.isEnabled())
    vh._compare_selected()
    app.processEvents()
    assert win.stack.currentWidget() is win.compare_page
    print("diff text:\n", win.compare_page.diff_view.toPlainText())

    win._go_back_from_compare()
    app.processEvents()
    assert win.stack.currentWidget() is win.version_history_page

    vh._restore(1)
    app.processEvents()
    assert ctx.files.read_file(f1["id"]) == b"hello world\n"
    print("restore ok, versions now:", len(ctx.versions.list_versions(f1["id"])))

    ctx.versions.delete_file_with_safety_snapshot(f1["id"])
    win.events.notify_trash_moved()
    app.processEvents()
    tp = win.trash_page
    print("trash rows:", tp.table.rowCount())
    assert tp.table.rowCount() == 1

    tp._restore(f1["id"])
    app.processEvents()
    print("trash rows after restore:", tp.table.rowCount())
    assert tp.table.rowCount() == 0
    assert ctx.db.get_node(f1["id"])["is_trashed"] == 0

    ctx.versions.delete_file_with_safety_snapshot(f1["id"])
    win.events.notify_trash_moved()
    app.processEvents()

    import ui.dialogs as dialogs_mod
    orig_confirm = dialogs_mod.confirm
    dialogs_mod.confirm = lambda *a, **k: True
    try:
        tp._delete_forever(f1["id"])
    finally:
        dialogs_mod.confirm = orig_confirm
    app.processEvents()
    print("trash rows after permanent delete:", tp.table.rowCount())
    assert tp.table.rowCount() == 0
    assert ctx.db.get_node(f1["id"]) is None

    win.close()
    ctx.close()
    print("SMOKE TEST PASSED")
finally:
    shutil.rmtree(tmp, ignore_errors=True)
