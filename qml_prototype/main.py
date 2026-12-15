"""Standalone Qt Quick (QML) prototype for evaluating a VFS frontend
rewrite. This is entirely separate from the real app:

- main.py, ui/, core/, database/, os_layer/ and storage/ are untouched.
- Demo data lives in qml_prototype/demo_data/, reseeded fresh every
  run - never the real app's storage/.
- The data going into QML is real: it's produced by actual calls into
  AppContext/FileManager/VersionControl, the same classes the
  production PySide6 Widgets app uses (see backend.py).

Run from the project root:
    PYTHONPATH=. .venv/bin/python qml_prototype/main.py
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

from PySide6.QtCore import QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine

from app_context import AppContext
from qml_prototype.backend import Backend

DEMO_DIR = Path(__file__).resolve().parent / "demo_data"
QML_DIR = Path(__file__).resolve().parent / "qml"


def seed_demo_data() -> AppContext:
    """Fresh, realistic sample content through the real backend, so
    the prototype shows actual file/version/recent-files behavior
    rather than hand-typed strings in QML."""
    if DEMO_DIR.exists():
        shutil.rmtree(DEMO_DIR)
    ctx = AppContext.open(DEMO_DIR)
    root = ctx.db.get_root_id()

    projects = ctx.files.create_directory(root, "Projects")
    designs = ctx.files.create_directory(root, "Designs")
    ctx.files.create_directory(root, "Archive")

    readme = ctx.files.create_file(root, "README.md")
    ctx.files.write_file(readme["id"], b"# VFS\n\nA versioned file system.\n")
    ctx.versions.save_version(readme["id"], "Initial draft")
    ctx.files.open_file(readme["id"])

    roadmap = ctx.files.create_file(projects["id"], "roadmap.txt")
    ctx.files.write_file(roadmap["id"], b"Q1 goals\nQ2 goals\nQ3 goals\n")
    ctx.versions.save_version(roadmap["id"], "First pass")
    ctx.files.open_file(roadmap["id"])

    ctx.files.create_file(projects["id"], "budget.xlsx")

    ctx.files.create_file(designs["id"], "logo.svg")
    brief = ctx.files.create_file(designs["id"], "brief.md")
    ctx.files.write_file(brief["id"], b"Design brief v1\n")
    ctx.files.open_file(brief["id"])

    return ctx


def main() -> int:
    app = QGuiApplication(sys.argv)
    app.setApplicationName("VFS (Qt Quick prototype)")

    ctx = seed_demo_data()
    backend = Backend(ctx)

    engine = QQmlApplicationEngine()
    engine.rootContext().setContextProperty("backend", backend)
    engine.rootContext().setContextProperty("myFilesModel", backend.my_files_model)
    engine.rootContext().setContextProperty("recentFilesModel", backend.recent_model)
    engine.load(QUrl.fromLocalFile(str(QML_DIR / "Main.qml")))

    if not engine.rootObjects():
        print("Failed to load QML - see errors above.", file=sys.stderr)
        ctx.close()
        return 1

    exit_code = app.exec()
    ctx.close()
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
