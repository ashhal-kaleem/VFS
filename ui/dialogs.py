"""Shared dialogs, so every screen asks, confirms and reports errors the
same way.

  * TextInputDialog / ask_text   - name a file, rename, commit message.
  * build_confirm_box / confirm  - "are you sure?", with a destructive
                                   variant that defaults to Cancel.
  * describe_error / show_error  - turn a backend exception into a
                                   readable message instead of a
                                   traceback or a raw "node 7 does not
                                   exist".
  * show_info                    - plain notice.

Dialogs are given the window as their parent so they inherit the active
dark/light stylesheet.

The dialog classes and builders are separate from the functions that
run them modally (ask_text, confirm, show_error), so tests can build and
inspect a dialog without having to block on exec().
"""

from typing import Callable, Optional, Tuple

from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QLabel, QLineEdit, QMessageBox,
    QVBoxLayout, QWidget,
)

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
from app_context import StorageInitError


# -- error descriptions ----------------------------------------------------

# Checked top to bottom, so every subclass must come before its base
# class (e.g. SnapshotCorruptedError before VersionControlError,
# PermissionError before OSError).
_ERROR_HEADLINES = [
    (DuplicateNameError, "That name is already in use"),
    (NodeNotFoundError, "That item no longer exists"),
    (RestoreConflictError, "Can't restore: the name is taken"),
    (InvalidOperationError, "That action isn't allowed"),
    (FileManagerError, "The file operation failed"),
    (SnapshotCorruptedError, "A saved version is damaged"),
    (NothingToCompareError, "Nothing to compare"),
    (VersionControlError, "The version operation failed"),
    (NothingToRecoverError, "Nothing to recover from"),
    (IntegrityError, "The integrity action failed"),
    (FileLockTimeoutError, "The file is busy"),
    (StoragePathError, "Invalid storage path"),
    (StorageInitError, "Storage couldn't be opened"),
    (PermissionError, "Permission denied"),
    (FileNotFoundError, "A file was not found on disk"),
    (OSError, "The operating system reported an error"),
]


def describe_error(exc: BaseException) -> Tuple[str, str]:
    """(headline, detail) for showing an exception to the user.

    The headline says what kind of problem it was in plain words; the
    detail is the backend's own message, which names the specifics.
    Unknown exception types still produce something honest rather than
    being hidden.
    """
    detail = str(exc).strip()
    for exc_type, headline in _ERROR_HEADLINES:
        if isinstance(exc, exc_type):
            return headline, detail or type(exc).__name__
    return "Something unexpected went wrong", f"{type(exc).__name__}: {detail}".rstrip(": ")


def show_error(parent: Optional[QWidget], error, title: str = "VFS") -> None:
    """Show an exception (or a plain message string) in an error box."""
    if isinstance(error, BaseException):
        headline, detail = describe_error(error)
    else:
        headline, detail = str(error), ""

    box = QMessageBox(QMessageBox.Icon.Critical, title, headline, parent=parent)
    if detail:
        box.setInformativeText(detail)
    box.setStandardButtons(QMessageBox.StandardButton.Ok)
    box.exec()


def show_info(parent: Optional[QWidget], message: str, title: str = "VFS", detail: str = "") -> None:
    box = QMessageBox(QMessageBox.Icon.Information, title, message, parent=parent)
    if detail:
        box.setInformativeText(detail)
    box.setStandardButtons(QMessageBox.StandardButton.Ok)
    box.exec()


# -- confirmation ------------------------------------------------------------

def build_confirm_box(
    parent: Optional[QWidget],
    title: str,
    message: str,
    confirm_text: str = "Confirm",
    *,
    detail: str = "",
    destructive: bool = False,
) -> QMessageBox:
    """Build (without showing) a two-button confirmation box.

    Cancel is always the default and the Escape button, so pressing
    Enter or Esc can never confirm something. A destructive box is
    given a warning icon and a red confirm button.
    """
    icon = QMessageBox.Icon.Warning if destructive else QMessageBox.Icon.Question
    box = QMessageBox(icon, title, message, parent=parent)
    if detail:
        box.setInformativeText(detail)

    confirm_button = box.addButton(confirm_text, QMessageBox.ButtonRole.AcceptRole)
    cancel_button = box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(cancel_button)
    box.setEscapeButton(cancel_button)
    if destructive:
        confirm_button.setObjectName("dangerButton")
    box._confirm_button = confirm_button  # read by confirm() and by tests
    return box


def confirm(
    parent: Optional[QWidget],
    title: str,
    message: str,
    confirm_text: str = "Confirm",
    *,
    detail: str = "",
    destructive: bool = False,
) -> bool:
    """True only if the user explicitly clicked the confirm button."""
    box = build_confirm_box(
        parent, title, message, confirm_text,
        detail=detail, destructive=destructive,
    )
    box.exec()
    return box.clickedButton() is box._confirm_button


# -- text input --------------------------------------------------------------

class TextInputDialog(QDialog):
    """Single-line text prompt with live validation.

    The OK button stays disabled while the text is blank (unless
    allow_empty) or while ``validator`` returns an error message, which
    is shown inline under the field. Whitespace around the value is
    stripped.
    """

    def __init__(
        self,
        title: str,
        label: str,
        text: str = "",
        *,
        ok_text: str = "OK",
        placeholder: str = "",
        allow_empty: bool = False,
        validator: Optional[Callable[[str], Optional[str]]] = None,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setModal(True)
        self.setMinimumWidth(380)
        self._allow_empty = allow_empty
        self._validator = validator

        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        self._label = QLabel(label)
        layout.addWidget(self._label)

        self._edit = QLineEdit(text)
        self._edit.setPlaceholderText(placeholder)
        layout.addWidget(self._edit)

        self._error = QLabel("")
        self._error.setObjectName("dialogError")
        self._error.setWordWrap(True)
        self._error.hide()
        layout.addWidget(self._error)

        self._buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        self._ok = self._buttons.button(QDialogButtonBox.StandardButton.Ok)
        self._ok.setText(ok_text)
        self._buttons.accepted.connect(self.accept)
        self._buttons.rejected.connect(self.reject)
        layout.addWidget(self._buttons)

        self._edit.textChanged.connect(self._revalidate)
        self._revalidate()
        self._edit.selectAll()
        self._edit.setFocus()

    def value(self) -> str:
        return self._edit.text().strip()

    def set_text(self, text: str) -> None:
        self._edit.setText(text)

    def error_text(self) -> str:
        return self._error.text()

    def ok_enabled(self) -> bool:
        return self._ok.isEnabled()

    def _revalidate(self) -> None:
        value = self.value()
        problem = None
        if not value:
            # Blank: no scolding message, OK is simply unavailable
            # unless an empty answer is allowed.
            valid = self._allow_empty
        else:
            problem = self._validator(value) if self._validator else None
            valid = problem is None

        self._error.setText(problem or "")
        self._error.setVisible(bool(problem))
        self._ok.setEnabled(valid)

    def accept(self) -> None:
        # Guard against Enter pressed while OK is disabled.
        if self._ok.isEnabled():
            super().accept()


def ask_text(
    parent: Optional[QWidget],
    title: str,
    label: str,
    text: str = "",
    **options,
) -> Optional[str]:
    """Run a TextInputDialog modally. Returns the stripped text, or
    None if the user cancelled."""
    dialog = TextInputDialog(title, label, text, parent=parent, **options)
    if dialog.exec() == QDialog.DialogCode.Accepted:
        return dialog.value()
    return None
