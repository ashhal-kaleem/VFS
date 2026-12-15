"""One-off script: seeds realistic data and screenshots every screen in
both themes, so the Arc-inspired redesign can be reviewed visually
rather than taken on faith. Not part of the app or the test suite -
safe to delete after reviewing the output.
"""
import shutil
import sys
import tempfile
import pathlib

from PySide6.QtWidgets import QApplication

app = QApplication.instance() or QApplication(sys.argv)

from app_context import AppContext
from ui.main_window import MainWindow

tmp = pathlib.Path(tempfile.mkdtemp())
out_dir = pathlib.Path("/tmp/vfs_screens")
if out_dir.exists():
    shutil.rmtree(out_dir)
out_dir.mkdir(parents=True)

ctx = AppContext.open(tmp / "storage")
root = ctx.db.get_root_id()

projects = ctx.files.create_directory(root, "Projects")
readme = ctx.files.create_file(root, "README.md")
ctx.files.write_file(readme["id"], b"# VFS\n\nA versioned file system.\n")
ctx.versions.save_version(readme["id"], "Initial draft")
ctx.files.open_file(readme["id"])

notes = ctx.files.create_file(projects["id"], "notes.txt")
ctx.files.write_file(notes["id"], b"line one\nline two\nline three\n")
ctx.versions.save_version(notes["id"], "First pass")
ctx.files.write_file(notes["id"], b"line one\nline TWO CHANGED\nline three\nline four\n")
ctx.versions.restore_version(notes["id"], 1)  # creates a safety snapshot too
ctx.files.open_file(notes["id"])

old_file = ctx.files.create_file(root, "draft.txt")
ctx.files.write_file(old_file["id"], b"scratch content")
ctx.versions.save_version(old_file["id"], "backup")
ctx.files.delete_file(old_file["id"])

# A real inconsistency for Integrity to actually find and color: the
# database still thinks this file has bytes on disk, but they're gone.
missing_file = ctx.files.create_file(root, "ghost.txt")
ctx.files.write_file(missing_file["id"], b"will vanish")
(tmp / "storage" / "files" / str(missing_file["id"])).unlink()

print("seed OK", tmp)

window = MainWindow(ctx)
window.show()
app.processEvents()


def pump(condition, timeout=5.0):
    import time
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("timed out waiting for condition")
        app.processEvents()
        time.sleep(0.005)


window.integrity_page.run_audit()
pump(lambda: window.integrity_page._report is not None)

window.set_active_page(3)  # Version History
app.processEvents()
vh = window.version_history_page
vh._on_file_picked(vh.file_picker.findData(notes["id"]))
app.processEvents()

PAGE_NAMES = [
    "dashboard", "my_files", "recent_files",
    "version_history", "trash", "integrity",
]

sample_diff = [
    "--- version 1\n", "+++ version 2\n", "@@ -1,3 +1,4 @@\n",
    " line one\n", "-line two\n", "+line TWO CHANGED\n",
    " line three\n", "+line four\n",
]

for theme in ("dark", "light"):
    window.apply_theme(theme)
    app.processEvents()

    for index, name in enumerate(PAGE_NAMES):
        window.set_active_page(index)
        app.processEvents()
        window.grab().save(str(out_dir / f"{name}_{theme}.png"))

    window.set_active_page("settings")
    app.processEvents()
    window.grab().save(str(out_dir / f"settings_{theme}.png"))

    window._show_compare("Version 1", "Version 2", sample_diff)
    app.processEvents()
    window.grab().save(str(out_dir / f"compare_{theme}.png"))

ctx.close()
print("screenshots written to", out_dir)
