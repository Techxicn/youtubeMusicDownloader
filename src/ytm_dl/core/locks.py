"""Bloqueo de instancia única y utilidades de espacio en disco."""

from __future__ import annotations

import fcntl
import os
from contextlib import contextmanager
from pathlib import Path
from typing import Final

LOCK_FILENAME: Final = "queue.lock"


class AlreadyRunningError(Exception):
    """Otro proceso `ytm-dl` está ejecutando la cola."""


@contextmanager
def single_instance(state_dir: Path, *, name: str = LOCK_FILENAME):
    """Toma un `flock` exclusivo; si ya está tomado, falla con un mensaje claro."""
    path = Path(state_dir) / name
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise AlreadyRunningError(
                f"ya hay otro ytm-dl ejecutando la cola; espera a que termine (bloqueo en {path})"
            ) from exc
        os.truncate(fd, 0)
        os.write(fd, str(os.getpid()).encode("ascii"))
        os.fsync(fd)
        yield path
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


__all__ = ["LOCK_FILENAME", "AlreadyRunningError", "single_instance"]
