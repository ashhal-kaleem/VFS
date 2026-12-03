"""Exclusive file locking so two operations can never write to - or
move - the same physical file at the same time and interleave or
corrupt its bytes. Uses fcntl.flock, which is advisory and Linux/WSL2
appropriate for this project's Ubuntu-over-WSL2 target.

One lock file per node id, kept separate from the data file itself so
locking never interferes with atomic replace (os.replace) of the real
file.
"""

from __future__ import annotations

import fcntl
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Optional


class FileLockTimeoutError(Exception):
    """Raised when a lock could not be acquired within the given
    timeout, instead of waiting forever."""


@contextmanager
def file_lock(lock_path: Path, timeout: Optional[float] = None):
    """Hold an exclusive lock on lock_path for the 'with' block.

    Blocks until the lock is free (or, if timeout is given, raises
    FileLockTimeoutError after that many seconds) rather than letting
    two operations on the same node proceed at once. This is a
    single-process desktop app, so blocking briefly is harmless - the
    alternative is risking torn writes.
    """
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fd = open(lock_path, "a+")
    try:
        if timeout is None:
            fcntl.flock(fd, fcntl.LOCK_EX)
        else:
            _acquire_with_timeout(fd, timeout, lock_path)
        try:
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        fd.close()


def _acquire_with_timeout(fd, timeout: float, lock_path: Path) -> None:
    deadline = time.monotonic() + timeout
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except BlockingIOError:
            if time.monotonic() >= deadline:
                raise FileLockTimeoutError(
                    f"could not acquire lock on {lock_path} within "
                    f"{timeout}s - another operation is still using it"
                )
            time.sleep(0.02)
