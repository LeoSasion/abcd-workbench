"""Exclusive OS file locking for workspace lifecycle owners."""

from __future__ import annotations

import os
import time
from contextlib import contextmanager
from typing import BinaryIO, Callable, Iterator


def _acquire_file_lock(
    stream: BinaryIO,
    *,
    timeout_seconds: float,
    timeout_error: Exception,
    blocking_posix: bool,
    check_wait: Callable[[], None] | None = None,
) -> None:
    deadline = time.monotonic() + timeout_seconds
    stream.seek(0, os.SEEK_END)
    if stream.tell() == 0:
        stream.write(b"0")
        stream.flush()
        os.fsync(stream.fileno())
    stream.seek(0)

    if os.name == "nt":
        import msvcrt

        def attempt() -> None:
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)

        busy_error = OSError
    else:
        import fcntl

        if blocking_posix and check_wait is None:
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
            return

        def attempt() -> None:
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

        busy_error = BlockingIOError

    while True:
        if check_wait:
            check_wait()
        try:
            attempt()
            return
        except busy_error as error:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise timeout_error from error
            time.sleep(min(0.05, remaining))
            if time.monotonic() >= deadline:
                raise timeout_error from error


def _unlock_file(stream: BinaryIO) -> None:
    stream.seek(0)
    if os.name == "nt":
        import msvcrt

        msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl

        fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


@contextmanager
def exclusive_file_lock(
    stream: BinaryIO,
    *,
    timeout_seconds: float,
    timeout_error: Exception,
    blocking_posix: bool = False,
    check_wait: Callable[[], None] | None = None,
) -> Iterator[None]:
    """Hold an initialized lock file; snapshot locks block without a timeout on POSIX."""
    _acquire_file_lock(
        stream,
        timeout_seconds=timeout_seconds,
        timeout_error=timeout_error,
        blocking_posix=blocking_posix,
        check_wait=check_wait,
    )
    try:
        yield
    finally:
        _unlock_file(stream)
