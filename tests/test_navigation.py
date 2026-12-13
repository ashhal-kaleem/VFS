"""Automated check that sidebar navigation and the theme toggle really
work, not just that the UI builds. Run headless via QT_QPA_PLATFORM=
offscreen since CI/dev containers usually have no display.
"""

import pytest
from PySide6.QtWidgets import QApplication

from app_context import AppContext
from ui.main_window import MainWindow


@pytest.fixture(scope="module")
def app():
    application = QApplication.instance() or QApplication([])
    yield application


@pytest.fixture
def window(app, tmp_path):
    # Since Stage 6.0 MainWindow takes the shared AppContext. Built on a
    # temp folder so these tests never touch the real ~/VFS/storage.
    ctx = AppContext.open(tmp_path / "storage")
    win = MainWindow(ctx)
    yield win
    win.close()
    ctx.close()


def test_starts_on_dashboard(window):
    assert window.stack.currentWidget() is window.dashboard_page
    assert window.nav_buttons[0].isChecked()


def test_each_nav_button_switches_to_its_page(window):
    for index, page in enumerate(window.pages):
        window.nav_buttons[index].click()
        assert window.stack.currentWidget() is page
        assert window.nav_buttons[index].isChecked()
        for other in range(len(window.pages)):
            if other != index:
                assert not window.nav_buttons[other].isChecked()
        assert not window.settings_button.isChecked()


def test_settings_button_shows_settings_page(window):
    window.settings_button.click()
    assert window.stack.currentWidget() is window.settings_page
    assert window.settings_button.isChecked()
    assert all(not b.isChecked() for b in window.nav_buttons)


def test_theme_toggle_from_settings_changes_window_stylesheet(window):
    from ui.styles import DARK_STYLESHEET, LIGHT_STYLESHEET

    assert window.current_theme == "dark"
    assert window.styleSheet() == DARK_STYLESHEET

    window.settings_page.light_button.click()
    assert window.current_theme == "light"
    assert window.styleSheet() == LIGHT_STYLESHEET
    assert window.settings_page.light_button.isChecked()
    assert not window.settings_page.dark_button.isChecked()

    window.settings_page.dark_button.click()
    assert window.current_theme == "dark"
    assert window.styleSheet() == DARK_STYLESHEET
