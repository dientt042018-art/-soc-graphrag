"""Nonblocking local kernel lock, shared by both workers."""

import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path


class FileLockUnavailable(RuntimeError):
    """Another holder or an OS error prevents exclusive access."""


@contextmanager
def exclusive_file_lock(path: Path) -> Iterator[None]:
    # Keep the file identity in place. Closing the handle releases the lock.
    with path.open("a+b") as lock:
        lock.seek(0)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise FileLockUnavailable(
                "Could not acquire the local kernel lock"
            ) from exc
        yield
