"""Shared pytest setup for GUI tests.

Qt is forced onto the 'offscreen' platform so widget tests run without a
display (WSL, CI). This must be set before PySide6 creates a
QApplication, which is why it lives here at import time. Backend-only
tests never import PySide6 and are unaffected.
"""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest


@pytest.fixture(scope="session")
def qapp():
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    yield app
