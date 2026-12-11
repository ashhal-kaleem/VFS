"""Run slow backend work off the UI thread.

A full integrity audit hashes every file and snapshot, and reading or
diffing a large file can take a while. Doing that on the UI thread
would freeze the window. TaskRunner runs a plain Python callable on a
worker thread and delivers the result (or the exception) back on the UI
thread, where it is safe to touch widgets.

    runner.submit(ctx.integrity.full_audit,
                  on_success=self._show_report,
                  on_error=self._audit_failed)

Rules the implementation guarantees:
  * callbacks always run on the UI thread, never on the worker;
  * a failing task is never silently lost - if it has no on_error, the
    exception is emitted on `unhandled_error` (MainWindow shows it);
  * after shutdown(), late results are dropped instead of calling into
    a window that is closing.

Worker threads share the single DatabaseManager. That is safe: its
connection is opened with check_same_thread=False and every access goes
through its internal RLock, and file access goes through os_layer's
per-node file locks.
"""

from typing import Any, Callable, Dict, Optional, Tuple

from PySide6.QtCore import QObject, QRunnable, QThread, QThreadPool, Signal, Slot


class _TaskSignals(QObject):
    # (task id, result, exception) - exactly one of result/exception is
    # meaningful; exception is None on success.
    done = Signal(int, object, object)


class _Task(QRunnable):
    def __init__(self, task_id: int, fn: Callable[[], Any], signals: _TaskSignals):
        super().__init__()
        self._task_id = task_id
        self._fn = fn
        self._signals = signals

    def run(self) -> None:
        try:
            result = self._fn()
        except Exception as exc:  # noqa: BLE001 - forwarded to the UI thread
            self._signals.done.emit(self._task_id, None, exc)
        else:
            self._signals.done.emit(self._task_id, result, None)


class TaskRunner(QObject):
    # Emitted on the UI thread for a failed task that had no on_error.
    unhandled_error = Signal(object)

    def __init__(self, max_threads: int = 4, parent: Optional[QObject] = None):
        super().__init__(parent)
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(max_threads)
        self._next_id = 1
        self._pending: Dict[int, Tuple[Optional[Callable], Optional[Callable], _TaskSignals]] = {}
        self._closed = False

    @property
    def active_count(self) -> int:
        """Tasks submitted whose result has not been delivered yet."""
        return len(self._pending)

    def submit(
        self,
        fn: Callable[[], Any],
        on_success: Optional[Callable[[Any], None]] = None,
        on_error: Optional[Callable[[Exception], None]] = None,
    ) -> int:
        """Run fn() on a worker thread. Must be called from the UI
        thread. Returns the task id."""
        if QThread.currentThread() is not self.thread():
            raise RuntimeError("TaskRunner.submit must be called from the UI thread")
        if self._closed:
            raise RuntimeError("TaskRunner has been shut down")

        task_id = self._next_id
        self._next_id += 1

        signals = _TaskSignals(self)
        # Receiver is a slot on this (UI-thread) object, so Qt queues
        # the delivery onto the UI thread automatically.
        signals.done.connect(self._deliver)
        self._pending[task_id] = (on_success, on_error, signals)
        self._pool.start(_Task(task_id, fn, signals))
        return task_id

    @Slot(int, object, object)
    def _deliver(self, task_id: int, result: Any, error: Optional[Exception]) -> None:
        entry = self._pending.pop(task_id, None)
        if entry is None:
            return
        on_success, on_error, signals = entry
        signals.deleteLater()
        if self._closed:
            return

        if error is None:
            if on_success is not None:
                on_success(result)
        elif on_error is not None:
            on_error(error)
        else:
            self.unhandled_error.emit(error)

    def wait_for_done(self, timeout_ms: int = 5000) -> bool:
        """Block until every started worker has finished (results may
        still be waiting in the event queue). True if all finished."""
        return self._pool.waitForDone(timeout_ms)

    def shutdown(self, timeout_ms: int = 5000) -> None:
        """Stop accepting work, drop tasks that haven't started, wait
        for running ones, and ignore any results still to be delivered.
        Call before the database is closed."""
        self._closed = True
        self._pool.clear()
        self._pool.waitForDone(timeout_ms)
