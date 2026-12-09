"""File browsing screens: 'My Files' and 'Recent Files', both backed by
core.file_manager / database.db_manager for real.

FileExplorerPage browses one directory at a time (breadcrumb + a flat
list of that directory's children, like a conventional file manager
pane) rather than a full expandable tree - matching the Stage 6 plan's
"real tree/list with breadcrumb navigation". Every mutating action goes
through FileManager/VersionControl and then announces itself on the
shared RefreshBus so every other screen (Dashboard, Trash, Recent
Files) re-reads the real backend instead of drifting out of sync.
"""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QFrame, QHBoxLayout, QHeaderView, QLabel,
    QListWidget, QListWidgetItem, QPlainTextEdit, QPushButton,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from app_context import AppContext
from ui.components import EmptyState, PageHeader, format_timestamp, row_icon
from ui.dialogs import ask_text, confirm, show_error, show_info
from ui.refresh import RefreshBus
from ui.workers import TaskRunner


def _breadcrumb_path(db, node_id: int) -> list:
    """[root, ..., node_id] as full node dicts, root first."""
    chain = []
    current = db.get_node(node_id)
    while current is not None:
        chain.append(current)
        if current["parent_id"] is None:
            break
        current = db.get_node(current["parent_id"])
    return list(reversed(chain))


def _no_slash_validator(name: str):
    return "Names can't contain '/' or '\\'." if ("/" in name or "\\" in name) else None


# -- the editor dialog, shared by My Files and Recent Files -----------------

class FileEditorDialog(QDialog):
    """Plain-text editor for one file's content. Save writes the
    current text back; Save Version first saves, then records an
    explicit, user-commented snapshot - so a version always reflects
    what's actually on disk, never unsaved text sitting only in the
    editor."""

    def __init__(self, ctx: AppContext, events: RefreshBus, node: dict, initial_text: str, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.events = events
        self.node_id = node["id"]
        self.setWindowTitle(node["name"])
        self.setModal(True)
        self.resize(640, 480)

        layout = QVBoxLayout(self)
        self.editor = QPlainTextEdit(initial_text)
        layout.addWidget(self.editor)

        button_row = QHBoxLayout()
        self.save_button = QPushButton("Save")
        self.save_button.clicked.connect(self._save)
        self.save_version_button = QPushButton("Save version\u2026")
        self.save_version_button.clicked.connect(self._save_version)
        close_button = QPushButton("Close")
        close_button.clicked.connect(self.accept)
        button_row.addWidget(self.save_button)
        button_row.addWidget(self.save_version_button)
        button_row.addStretch()
        button_row.addWidget(close_button)
        layout.addLayout(button_row)

    def _current_bytes(self) -> bytes:
        return self.editor.toPlainText().encode("utf-8")

    def _save(self) -> bool:
        try:
            self.ctx.files.write_file(self.node_id, self._current_bytes())
        except Exception as exc:
            show_error(self, exc)
            return False
        self.events.files_changed.emit()
        return True

    def _save_version(self):
        message = ask_text(
            self, "Save version", "Describe this version:",
            ok_text="Save version",
        )
        if message is None:
            return
        if not self._save():
            return
        try:
            self.ctx.versions.save_version(self.node_id, message)
        except Exception as exc:
            show_error(self, exc)
            return
        self.events.versions_changed.emit(self.node_id)
        show_info(self, "Version saved.")


# -- a minimal destination picker for Move ----------------------------------

class _MoveDialog(QDialog):
    def __init__(self, ctx: AppContext, exclude_id: int, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Move to\u2026")
        self.setModal(True)
        self.resize(420, 420)
        self._destination_id = None

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Choose a destination folder:"))
        self.list_widget = QListWidget()
        layout.addWidget(self.list_widget)

        root_id = ctx.db.get_root_id()
        for node in sorted(
            (n for n in ctx.db.list_all() if n["type"] == "directory"),
            key=lambda n: n["name"].lower(),
        ):
            if node["id"] == exclude_id:
                continue
            path = _breadcrumb_path(ctx.db, node["id"])
            label = "/" + "/".join(n["name"] for n in path if n["parent_id"] is not None)
            item = QListWidgetItem(label or "/")
            item.setData(Qt.ItemDataRole.UserRole, node["id"])
            self.list_widget.addItem(item)

        if exclude_id != root_id:
            root_item = QListWidgetItem("/  (My Files root)")
            root_item.setData(Qt.ItemDataRole.UserRole, root_id)
            self.list_widget.insertItem(0, root_item)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _accept(self):
        item = self.list_widget.currentItem()
        if item is not None:
            self._destination_id = item.data(Qt.ItemDataRole.UserRole)
            self.accept()

    def destination_id(self):
        return self._destination_id


# -- My Files ----------------------------------------------------------------

class FileExplorerPage(QWidget):
    """'My Files' - browse, create, rename, move, delete and open
    everything VFS is tracking, one directory at a time."""

    def __init__(self, ctx: AppContext, events: RefreshBus, tasks: TaskRunner, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.events = events
        self.tasks = tasks
        self.current_parent_id = ctx.db.get_root_id()
        self.selected_node = None
        self._row_nodes = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(35, 25, 35, 25)
        layout.setSpacing(16)

        layout.addWidget(
            PageHeader("My Files", "Browse and manage files tracked by VFS")
        )

        self.breadcrumb_row = QHBoxLayout()
        self.breadcrumb_row.setSpacing(4)
        layout.addLayout(self.breadcrumb_row)

        toolbar = QHBoxLayout()
        toolbar.setSpacing(8)
        self.new_file_button = QPushButton("New File")
        self.new_folder_button = QPushButton("New Folder")
        self.open_button = QPushButton("Open")
        self.rename_button = QPushButton("Rename")
        self.move_button = QPushButton("Move")
        self.delete_button = QPushButton("Delete")
        self.delete_button.setObjectName("dangerButton")
        # Primary (creation) actions keep the bold accent button; the
        # selection-dependent actions get a quieter outline style so
        # the toolbar reads as two groups rather than six identical
        # buttons, with the destructive one set further apart still.
        for button in (self.open_button, self.rename_button, self.move_button):
            button.setObjectName("toolbarButton")
        for button, handler in (
            (self.new_file_button, self._new_file),
            (self.new_folder_button, self._new_folder),
            (self.open_button, self._open_selected),
            (self.rename_button, self._rename_selected),
            (self.move_button, self._move_selected),
            (self.delete_button, self._delete_selected),
        ):
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(handler)
        toolbar.addWidget(self.new_file_button)
        toolbar.addWidget(self.new_folder_button)
        toolbar_divider = QFrame()
        toolbar_divider.setObjectName("sidebarDivider")
        toolbar_divider.setFixedWidth(1)
        toolbar.addWidget(toolbar_divider)
        toolbar.addWidget(self.open_button)
        toolbar.addWidget(self.rename_button)
        toolbar.addWidget(self.move_button)
        toolbar.addStretch()
        toolbar.addWidget(self.delete_button)
        layout.addLayout(toolbar)

        content = QHBoxLayout()
        content.setSpacing(16)

        self.table = QTableWidget(0, 3)
        self.table.setObjectName("dataTable")
        self.table.setHorizontalHeaderLabels(["Name", "Type", "Modified"])
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(38)
        self.table.setIconSize(QSize(16, 16))
        self.table.setAlternatingRowColors(True)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.itemSelectionChanged.connect(self._on_selection_changed)
        self.table.cellDoubleClicked.connect(self._on_row_double_clicked)
        content.addWidget(self.table, stretch=2)

        self.metadata_panel = self._build_metadata_panel()
        content.addWidget(self.metadata_panel, stretch=1)

        layout.addLayout(content, stretch=1)

        self.empty_state = EmptyState(
            "\u25a4", "This folder is empty",
            "Create a file or folder to start browsing it here.",
        )
        layout.addWidget(self.empty_state, stretch=1)

        self.events.files_changed.connect(self.refresh)
        self.events.trash_changed.connect(self.refresh)

        self.refresh()

    # -- metadata panel ------------------------------------------------

    def _build_metadata_panel(self) -> QFrame:
        panel = QFrame()
        panel.setObjectName("statCard")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(8)

        heading = QLabel("DETAILS")
        heading.setObjectName("cardHeading")
        layout.addWidget(heading)

        self.metadata_labels = {}
        for key in ("name", "type", "size", "mode", "owner", "modified"):
            label = QLabel("\u2014")
            label.setObjectName("muted")
            label.setWordWrap(True)
            layout.addWidget(label)
            self.metadata_labels[key] = label
        layout.addStretch()
        return panel

    def _update_metadata_panel(self):
        node = self.selected_node
        labels = self.metadata_labels
        if node is None:
            for label in labels.values():
                label.setText("\u2014")
            return

        labels["name"].setText(f"Name: {node['name']}")
        labels["type"].setText(f"Type: {node['type']}")
        labels["modified"].setText(f"Modified: {format_timestamp(node['modified_at'])}")

        if node["type"] == "file":
            labels["size"].setText(f"Size: {node['size_bytes']} bytes")
            try:
                meta = self.ctx.integrity.get_file_metadata(node["id"])
            except Exception:
                labels["mode"].setText("Permissions: unavailable")
                labels["owner"].setText("Owner: unavailable")
            else:
                labels["mode"].setText(f"Permissions: {meta['mode']}")
                labels["owner"].setText(f"Owner: uid={meta['uid']} gid={meta['gid']}")
        else:
            labels["size"].setText("Size: \u2014 (folder)")
            labels["mode"].setText("Permissions: \u2014")
            labels["owner"].setText("Owner: \u2014")

    # -- breadcrumb & listing --------------------------------------------

    def navigate(self, node_id: int):
        self.current_parent_id = node_id
        self.refresh()

    def _rebuild_breadcrumbs(self):
        while self.breadcrumb_row.count():
            item = self.breadcrumb_row.takeAt(0)
            widget = item.widget()
            if widget is not None:
                # Detach + hide now; deleteLater alone leaves the old
                # button painted at a stale position until destroyed.
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()

        path = _breadcrumb_path(self.ctx.db, self.current_parent_id)
        for i, node in enumerate(path):
            label = "My Files" if node["parent_id"] is None else node["name"]
            button = QPushButton(label)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setFlat(True)
            button.setObjectName("breadcrumb")
            button.clicked.connect(lambda _, nid=node["id"]: self.navigate(nid))
            self.breadcrumb_row.addWidget(button)
            if i < len(path) - 1:
                sep = QLabel("/")
                sep.setObjectName("muted")
                self.breadcrumb_row.addWidget(sep)
        self.breadcrumb_row.addStretch()

    def refresh(self):
        self._rebuild_breadcrumbs()
        children = self.ctx.files.browse(self.current_parent_id)
        self._row_nodes = children

        self.table.setRowCount(len(children))
        for row, node in enumerate(children):
            name_item = QTableWidgetItem(node["name"])
            name_item.setIcon(row_icon(node["type"]))
            self.table.setItem(row, 0, name_item)
            self.table.setItem(row, 1, QTableWidgetItem(node["type"]))
            self.table.setItem(row, 2, QTableWidgetItem(format_timestamp(node["modified_at"])))

        has_children = bool(children)
        self.table.setVisible(has_children)
        self.metadata_panel.setVisible(has_children)
        self.empty_state.setVisible(not has_children)

        self.selected_node = None
        self._update_metadata_panel()
        self._update_button_states()

    def _on_selection_changed(self):
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            self.selected_node = None
        else:
            index = rows[0].row()
            self.selected_node = self._row_nodes[index] if index < len(self._row_nodes) else None
        self._update_metadata_panel()
        self._update_button_states()

    def _update_button_states(self):
        has_selection = self.selected_node is not None
        for button in (
            self.open_button, self.rename_button,
            self.move_button, self.delete_button,
        ):
            button.setEnabled(has_selection)

    def _on_row_double_clicked(self, row: int, _column: int):
        if row >= len(self._row_nodes):
            return
        node = self._row_nodes[row]
        if node["type"] == "directory":
            self.navigate(node["id"])
        else:
            self.selected_node = node
            self._open_selected()

    # -- toolbar actions ---------------------------------------------------

    def _new_file(self):
        name = ask_text(
            self, "New file", "File name:",
            placeholder="notes.txt", validator=_no_slash_validator,
        )
        if not name:
            return
        try:
            self.ctx.files.create_file(self.current_parent_id, name)
        except Exception as exc:
            show_error(self, exc)
            return
        self.events.files_changed.emit()

    def _new_folder(self):
        name = ask_text(
            self, "New folder", "Folder name:",
            placeholder="Project", validator=_no_slash_validator,
        )
        if not name:
            return
        try:
            self.ctx.files.create_directory(self.current_parent_id, name)
        except Exception as exc:
            show_error(self, exc)
            return
        self.events.files_changed.emit()

    def _open_selected(self):
        node = self.selected_node
        if node is None or node["type"] != "file":
            return
        try:
            data = self.ctx.files.open_file(node["id"])
        except Exception as exc:
            show_error(self, exc)
            return
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            show_error(self, "This file isn't plain text and can't be edited here.")
            self.events.files_changed.emit()  # last_opened_at still changed
            return
        self.events.files_changed.emit()
        dialog = FileEditorDialog(self.ctx, self.events, node, text, parent=self)
        dialog.exec()
        self.refresh()

    def _rename_selected(self):
        node = self.selected_node
        if node is None:
            return
        new_name = ask_text(
            self, "Rename", "New name:", node["name"],
            validator=_no_slash_validator,
        )
        if not new_name or new_name == node["name"]:
            return
        try:
            if node["type"] == "file":
                self.ctx.files.rename_file(node["id"], new_name)
            else:
                self.ctx.files.rename_directory(node["id"], new_name)
        except Exception as exc:
            show_error(self, exc)
            return
        self.events.files_changed.emit()

    def _move_selected(self):
        node = self.selected_node
        if node is None:
            return
        dialog = _MoveDialog(self.ctx, node["id"], parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        destination_id = dialog.destination_id()
        if destination_id is None:
            return
        try:
            self.ctx.files.move_node(node["id"], destination_id)
        except Exception as exc:
            show_error(self, exc)
            return
        self.events.files_changed.emit()

    def _delete_selected(self):
        node = self.selected_node
        if node is None:
            return
        if not confirm(
            self, "Move to trash?",
            f"'{node['name']}' will be moved to the trash.",
            "Delete", destructive=True,
        ):
            return
        try:
            if node["type"] == "file":
                self.ctx.versions.delete_file_with_safety_snapshot(node["id"])
            else:
                self.ctx.files.delete_directory(node["id"])
        except Exception as exc:
            show_error(self, exc)
            return
        self.events.notify_trash_moved()


# -- Recent Files --------------------------------------------------------

class RecentFilesPage(QWidget):
    """'Recent Files' - files opened or changed recently, newest first.
    Backed by FileManager.list_recent_files, which only ever includes a
    file that was explicitly opened via open_file()."""

    def __init__(self, ctx: AppContext, events: RefreshBus, tasks: TaskRunner, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.events = events
        self.tasks = tasks
        self._row_nodes = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(35, 25, 35, 25)
        layout.setSpacing(16)

        layout.addWidget(
            PageHeader("Recent Files", "Files you've opened or changed recently")
        )

        self.table = QTableWidget(0, 2)
        self.table.setObjectName("dataTable")
        self.table.setHorizontalHeaderLabels(["Name", "Last opened"])
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(38)
        self.table.setIconSize(QSize(16, 16))
        self.table.setAlternatingRowColors(True)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.cellDoubleClicked.connect(self._open_row)
        layout.addWidget(self.table, stretch=1)

        self.empty_state = EmptyState(
            "\u25f7", "Nothing recent",
            "Files you open or edit will appear here, most recent first.",
        )
        layout.addWidget(self.empty_state, stretch=1)

        self.events.files_changed.connect(self.refresh)
        self.refresh()

    def refresh(self):
        recent = self.ctx.files.list_recent_files(limit=50)
        self._row_nodes = recent
        self.table.setRowCount(len(recent))
        for row, node in enumerate(recent):
            name_item = QTableWidgetItem(node["name"])
            name_item.setIcon(row_icon(node["type"]))
            self.table.setItem(row, 0, name_item)
            self.table.setItem(row, 1, QTableWidgetItem(format_timestamp(node["last_opened_at"])))

        has_data = bool(recent)
        self.table.setVisible(has_data)
        self.empty_state.setVisible(not has_data)

    def _open_row(self, row: int, _column: int):
        if row >= len(self._row_nodes):
            return
        node = self._row_nodes[row]
        try:
            data = self.ctx.files.open_file(node["id"])
        except Exception as exc:
            show_error(self, exc)
            return
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            show_error(self, "This file isn't plain text and can't be edited here.")
            self.events.files_changed.emit()
            return
        self.events.files_changed.emit()
        dialog = FileEditorDialog(self.ctx, self.events, node, text, parent=self)
        dialog.exec()
        self.refresh()
