"""Entry point. All actual UI lives in ui/ - this just boots the app.

It builds the shared backend context (opening, never resetting,
~/VFS/storage), hands it to the window, and closes it on the way out.
"""

import sys

from PySide6.QtWidgets import QApplication, QMessageBox

from app_context import AppContext, StorageInitError
from ui.main_window import MainWindow


def main() -> int:
    app = QApplication(sys.argv)

    try:
        ctx = AppContext.open()
    except StorageInitError as exc:
        QMessageBox.critical(None, "VFS can't start", str(exc))
        return 1

    try:
        window = MainWindow(ctx)
        window.show()
        return app.exec()
    finally:
        # The window has already stopped its background workers by the
        # time exec() returns, so nothing is still using the database.
        ctx.close()


if __name__ == "__main__":
    sys.exit(main())
