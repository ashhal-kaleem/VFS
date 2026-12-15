"""Real-platform (WSLg/Wayland) walkthrough of every screen in both themes.
Real MainWindow, real fonts/compositor, temp storage seeded with data."""
import os, sys, time, tempfile, shutil
sys.path.insert(0, "/home/ashhal_kaleem/VFS")
from PySide6.QtWidgets import QApplication, QPushButton, QLabel
from PySide6.QtCore import QItemSelectionModel
from app_context import AppContext
from ui.main_window import MainWindow
from ui.components import PageHeader

OUT = "/tmp/vfs_wslg"
shutil.rmtree(OUT, ignore_errors=True)
os.makedirs(OUT)
tmp = tempfile.mkdtemp()
problems = []

def check(cond, msg):
    print(("PASS " if cond else "FAIL ") + msg)
    if not cond:
        problems.append(msg)

def settle(app, secs=0.25):
    end = time.monotonic() + secs
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)

def pump(app, cond, timeout=8.0):
    end = time.monotonic() + timeout
    while not cond():
        if time.monotonic() > end:
            raise AssertionError("timeout")
        app.processEvents()
        time.sleep(0.01)

try:
    app = QApplication(sys.argv)
    print("platform:", app.platformName())
    check(app.platformName().startswith("wayland"), "running on real Wayland platform (WSLg)")
    ctx = AppContext.open(tmp + "/storage")
    win = MainWindow(ctx)
    win.resize(1280, 800)
    win.show()
    settle(app, 0.8)

    root = ctx.db.get_root_id()
    ctx.files.create_directory(root, "Projects")
    ok = ctx.files.create_file(root, "report.txt")
    ctx.files.write_file(ok["id"], b"alpha\nbeta\n")
    ctx.versions.save_version(ok["id"], "first draft")
    ctx.files.write_file(ok["id"], b"alpha\nbeta\ngamma\n")
    ctx.versions.save_version(ok["id"], "added gamma")
    ctx.files.open_file(ok["id"])

    miss = ctx.files.create_file(root, "missing.txt")
    ctx.files.write_file(miss["id"], b"will vanish")
    ctx.versions.save_version(miss["id"], "v1")
    (ctx.storage_root / "files" / str(miss["id"])).unlink()

    mod = ctx.files.create_file(root, "edited.txt")
    ctx.files.write_file(mod["id"], b"original")
    (ctx.storage_root / "files" / str(mod["id"])).write_bytes(b"edited outside VFS")

    (ctx.storage_root / "files" / "999999").write_bytes(b"nobody owns me")

    old = ctx.files.create_file(root, "old.txt")
    ctx.versions.delete_file_with_safety_snapshot(old["id"])
    # refresh storm: several refreshes, the pattern that used to leave ghosts
    for _ in range(3):
        win.events.files_changed.emit()
        win.events.notify_trash_moved()
    settle(app)

    vh = win.version_history_page
    vh.file_picker.setCurrentIndex(vh.file_picker.findData(ok["id"]))
    settle(app)
    sm = vh.table.selectionModel()
    for r in (0, 1):
        sm.select(vh.table.model().index(r, 0),
                  QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows)
    settle(app)
    vh._compare_selected()
    settle(app)
    win._go_back_from_compare()
    settle(app)

    ig = win.integrity_page
    ig.run_button.click()
    pump(app, lambda: ig._report is not None)
    settle(app)
    print("audit summary:", ig._report["summary"])

    win.my_files_page.navigate(root)  # rebuilds breadcrumb a second time

    pages = [
        ("dashboard", win.dashboard_page), ("myfiles", win.my_files_page),
        ("recent", win.recent_files_page), ("versions", win.version_history_page),
        ("compare", win.compare_page), ("trash", win.trash_page),
        ("integrity", win.integrity_page), ("settings", win.settings_page),
    ]
    for theme in ("dark", "light"):
        win.apply_theme(theme)
        for name, page in pages:
            if name == "compare":
                page.show_diff("Version 1", "Version 2",
                               ["--- v1\n", "+++ v2\n", "@@ -1,2 +1,3 @@\n", " alpha\n", " beta\n", "+gamma\n"])
                page.show_diff("Version 1", "Version 2",   # second call -> header swapped twice
                               ["--- v1\n", "+++ v2\n", "@@ -1,2 +1,3 @@\n", " alpha\n", " beta\n", "+gamma\n"])
            win.stack.setCurrentWidget(page)
            settle(app, 0.3)
            win.grab().save(f"{OUT}/{theme}_{name}.png")

        # ---- fix checks for this theme (each page shown before it is checked) ----
        def show(page):
            win.stack.setCurrentWidget(page)
            settle(app, 0.3)

        def not_clipped(label, page, tbl):
            show(page)
            found = [b for b in tbl.findChildren(QPushButton) if b.isVisible()]
            check(len(found) > 0, f'[{theme}] {label}: found {len(found)} visible buttons to inspect')
            for b in found:
                need = b.fontMetrics().horizontalAdvance(b.text())
                check(b.width() >= need + 10, f'[{theme}] {label} button {b.text()!r} not clipped ({b.width()}px for text {need}px)')
                check(b.height() >= b.sizeHint().height(), f'[{theme}] {label} button {b.text()!r} full height ({b.height()}px, needs {b.sizeHint().height()}px)')

        tr = win.trash_page
        show(tr)
        check(tr.table.verticalHeader().defaultSectionSize() >= 40, f'[{theme}] trash row height >= 40')
        check(tr.table.columnWidth(3) >= 270, f'[{theme}] trash action column wide enough ({tr.table.columnWidth(3)}px)')
        btns = [b for b in tr.table.findChildren(QPushButton) if b.isVisible() and b.text() == 'Restore']
        check(len(btns) == tr.table.rowCount() == 1, f'[{theme}] trash: {len(btns)} visible Restore buttons for {tr.table.rowCount()} rows (no ghosts)')
        not_clipped('trash', tr, tr.table)
        not_clipped('versions', win.version_history_page, win.version_history_page.table)
        not_clipped('integrity files', ig, ig.files_table)
        not_clipped('integrity orphans', ig, ig.orphans_table)
        show(win.my_files_page)
        crumbs = [b for b in win.my_files_page.findChildren(QPushButton) if b.objectName() == 'breadcrumb' and b.isVisible()]
        check(len(crumbs) == 1, f'[{theme}] exactly 1 visible breadcrumb at root ({len(crumbs)})')
        show(win.compare_page)
        headers = [h for h in win.compare_page.findChildren(PageHeader) if h.isVisible()]
        check(len(headers) == 1, f'[{theme}] compare page has exactly 1 visible header ({len(headers)})')

        # dark-bar check: label background must equal the card behind it
        win.stack.setCurrentWidget(win.my_files_page)
        win.my_files_page.table.selectRow(0)
        settle(app, 0.3)
        label = win.my_files_page.metadata_labels["name"]
        img = win.grab().toImage()
        tl = label.mapTo(win, label.rect().topLeft())
        inside = img.pixelColor(tl.x() + label.width() - 3, tl.y() + 2).name()
        card = win.my_files_page.metadata_panel
        ctl = card.mapTo(win, card.rect().topLeft())
        outside = img.pixelColor(ctl.x() + card.width() - 6, ctl.y() + 80).name()
        check(inside == outside, f"[{theme}] label bg {inside} matches card bg {outside} (no dark bar)")

    print("shots:", sorted(os.listdir(OUT)))
    win.close(); ctx.close()
finally:
    shutil.rmtree(tmp, ignore_errors=True)
print("PROBLEMS:", problems if problems else "none")
sys.exit(1 if problems else 0)
