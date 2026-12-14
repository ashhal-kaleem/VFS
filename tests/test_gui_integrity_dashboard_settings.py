"""Headless GUI tests for the Stage 6.4/6.5 screens: Integrity,
Dashboard and Settings. Runs offscreen (see conftest.py) and drives
real widgets - clicking the actual QPushButton Qt renders in each
table cell, not calling the handler methods directly - against a real
AppContext on a temp storage root.
"""

import time

import pytest
from PySide6.QtWidgets import QLabel, QMessageBox, QPushButton

from app_context import AppContext
from database.db_manager import SCHEMA_VERSION
from ui.main_window import MainWindow
from tests.test_gui_foundation import pump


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
    """QMessageBox.exec() would block forever headless. A confirmation
    box (built by ui.dialogs.build_confirm_box) carries _confirm_button;
    clicking it simulates the user accepting. A plain info/error box
    has no such attribute, so it's just dismissed."""
    def fake_exec(self):
        if hasattr(self, "_confirm_button"):
            self._confirm_button.click()
    monkeypatch.setattr(QMessageBox, "exec", fake_exec)


def _button_in_cell(table, row, col):
    container = table.cellWidget(row, col)
    if container is None:
        return None
    buttons = container.findChildren(QPushButton)
    return buttons[0] if buttons else None


def _stat_value(card: QLabel):
    """StatCard's children are (heading, value, description) QLabels,
    in that fixed construction order - see ui/components.py."""
    return card.findChildren(QLabel)[1].text()


# -- Integrity -------------------------------------------------------------

def test_integrity_starts_with_empty_state_and_no_report(qapp, window):
    page = window.integrity_page
    assert page._report is None
    assert not page.empty_state.isHidden()
    assert page.files_table.isHidden()


def test_run_audit_button_reports_a_clean_file(qapp, ctx, window, auto_confirm):
    node = ctx.files.create_file(ctx.db.get_root_id(), "a.txt")
    ctx.files.write_file(node["id"], b"hello")

    page = window.integrity_page
    page.run_button.click()
    pump(qapp, lambda: page._report is not None)

    summary = page._report["summary"]
    assert summary["files_ok"] == 1
    assert summary["files_missing"] == 0
    assert page.files_table.isHidden() is False
    assert page.empty_state.isHidden() is True
    assert _stat_value(page.files_card) == "1"


def test_recover_button_restores_a_missing_file_from_its_latest_version(
    qapp, ctx, window, auto_confirm
):
    node = ctx.files.create_file(ctx.db.get_root_id(), "a.txt")
    ctx.files.write_file(node["id"], b"version one")
    ctx.versions.save_version(node["id"], "v1")
    on_disk = ctx.storage_root / "files" / str(node["id"])
    on_disk.unlink()

    page = window.integrity_page
    page.run_audit()
    pump(qapp, lambda: page._report is not None)
    assert page._report["summary"]["files_missing"] == 1

    button = _button_in_cell(page.files_table, 0, 3)
    assert button is not None and button.text() == "Recover"
    button.click()

    pump(qapp, lambda: page._report["summary"]["files_missing"] == 0)
    assert on_disk.exists()
    assert on_disk.read_bytes() == b"version one"


def test_accept_external_change_button_resyncs_a_modified_file(
    qapp, ctx, window, auto_confirm
):
    node = ctx.files.create_file(ctx.db.get_root_id(), "a.txt")
    ctx.files.write_file(node["id"], b"original")
    on_disk = ctx.storage_root / "files" / str(node["id"])
    on_disk.write_bytes(b"edited outside VFS")

    page = window.integrity_page
    page.run_audit()
    pump(qapp, lambda: page._report is not None)
    assert page._report["summary"]["files_modified"] == 1

    button = _button_in_cell(page.files_table, 0, 3)
    assert button is not None and button.text() == "Accept external change"
    button.click()

    pump(qapp, lambda: page._report["summary"]["files_modified"] == 0)
    updated = ctx.db.get_node(node["id"])
    assert updated["size_bytes"] == len(b"edited outside VFS")


def test_quarantine_button_moves_an_orphaned_file_off_disk(
    qapp, ctx, window, auto_confirm
):
    orphan_path = ctx.storage_root / "files" / "999999"
    orphan_path.write_bytes(b"nobody owns me")

    page = window.integrity_page
    page.run_audit()
    pump(qapp, lambda: page._report is not None)
    assert page._report["summary"]["orphaned_files"] == 1

    button = _button_in_cell(page.orphans_table, 0, 3)
    assert button is not None and button.text() == "Quarantine"
    button.click()

    pump(qapp, lambda: page._report["summary"]["orphaned_files"] == 0)
    assert not orphan_path.exists()
    assert (ctx.storage_root / "quarantine" / "999999").exists()


def test_quarantine_declined_leaves_the_orphan_in_place(qapp, ctx, window, monkeypatch):
    def decline_exec(self):
        if hasattr(self, "_confirm_button"):
            self.escapeButton().click()
    monkeypatch.setattr(QMessageBox, "exec", decline_exec)

    orphan_path = ctx.storage_root / "files" / "999999"
    orphan_path.write_bytes(b"nobody owns me")

    page = window.integrity_page
    page.run_audit()
    pump(qapp, lambda: page._report is not None)

    button = _button_in_cell(page.orphans_table, 0, 3)
    button.click()
    # Declining submits no background task, so there is no condition to
    # pump toward - just give the event loop a moment to prove nothing
    # happened.
    for _ in range(10):
        qapp.processEvents()
        time.sleep(0.005)

    assert orphan_path.exists()
    assert page._report["summary"]["orphaned_files"] == 1


# -- Dashboard ---------------------------------------------------------------

def test_dashboard_starts_from_real_zero_counts_not_dashes(qapp, window):
    page = window.dashboard_page
    assert _stat_value(page.files_card) == "0"
    assert _stat_value(page.versions_card) == "0"
    assert not page.empty_state.isHidden()


def test_dashboard_reflects_real_files_and_versions_after_creation(qapp, ctx, window):
    node = ctx.files.create_file(ctx.db.get_root_id(), "notes.txt")
    ctx.files.write_file(node["id"], b"hello world")
    ctx.versions.save_version(node["id"], "v1")

    window.events.files_changed.emit()
    window.events.versions_changed.emit(node["id"])

    page = window.dashboard_page
    assert _stat_value(page.files_card) == "1"
    assert _stat_value(page.versions_card) == "1"
    assert _stat_value(page.storage_card) == "11 B"
    assert page.empty_state.isHidden()


def test_dashboard_recent_list_shows_opened_files(qapp, ctx, window):
    node = ctx.files.create_file(ctx.db.get_root_id(), "notes.txt")
    ctx.files.open_file(node["id"])
    window.events.files_changed.emit()

    page = window.dashboard_page
    text = " ".join(
        page.recent_list.itemAt(i).widget().text()
        for i in range(page.recent_list.count())
    )
    assert "notes.txt" in text


# -- Settings ----------------------------------------------------------------

def test_settings_shows_real_storage_location_and_schema_version(qapp, ctx, window):
    page = window.settings_page
    all_text = " ".join(lbl.text() for lbl in page.findChildren(QLabel))
    assert str(ctx.storage_root) in all_text
    assert f"Database schema version: {SCHEMA_VERSION}" in all_text


def test_settings_run_audit_shortcut_switches_screen_and_runs_audit(
    qapp, ctx, window, auto_confirm
):
    ctx.files.create_file(ctx.db.get_root_id(), "a.txt")

    audit_button = next(
        b for b in window.settings_page.findChildren(QPushButton)
        if b.text() == "Run integrity audit"
    )
    audit_button.click()

    assert window.stack.currentWidget() is window.integrity_page
    pump(qapp, lambda: window.integrity_page._report is not None)
    assert window.integrity_page._report["summary"]["files_ok"] == 1
