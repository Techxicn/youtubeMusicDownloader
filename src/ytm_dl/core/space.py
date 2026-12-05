"""Estimación y vigilancia del espacio libre antes y durante la cola."""

from __future__ import annotations

import shutil
import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import Final

from ytm_dl.db.repositories import TrackRepository

DEFAULT_ESTIMATE_BYTES: Final = 5_500_000  # ~5,5 MB por canción Opus
MIN_FREE_BYTES: Final = 500 * 1024 * 1024  # umbral durante la ejecución
SAFETY_FACTOR: Final = 1.1


def estimate_track_bytes(
    conn: sqlite3.Connection, *, fallback: int = DEFAULT_ESTIMATE_BYTES
) -> int:
    """Media medida en la BD; si no hay datos, el valor por defecto."""
    average = TrackRepository(conn).avg_size_bytes()
    return int(average) if average else fallback


def estimate_required(
    conn: sqlite3.Connection, tracks: int, *, fallback: int = DEFAULT_ESTIMATE_BYTES
) -> int:
    return int(tracks * estimate_track_bytes(conn, fallback=fallback) * SAFETY_FACTOR)


def existing_ancestor(path: Path) -> Path:
    """Primer directorio existente hacia arriba (para directorios aún no creados)."""
    current = Path(path)
    while not current.exists() and current != current.parent:
        current = current.parent
    return current


def free_bytes(path: Path, *, disk_usage: Callable[[Path], object] = shutil.disk_usage) -> int:
    return int(disk_usage(existing_ancestor(path)).free)  # type: ignore[attr-defined]


def has_room(
    path: Path,
    needed: int,
    *,
    minimum_free: int = MIN_FREE_BYTES,
    disk_usage: Callable[[Path], object] = shutil.disk_usage,
) -> bool:
    """¿Cabe `needed` dejando al menos `minimum_free` libres?"""
    return free_bytes(path, disk_usage=disk_usage) - needed >= minimum_free


class SpaceGuard:
    """Comprueba el espacio antes de cada descarga (inyectable en pruebas)."""

    def __init__(
        self,
        music_dir: Path,
        *,
        minimum_free: int = MIN_FREE_BYTES,
        disk_usage: Callable[[Path], object] = shutil.disk_usage,
    ) -> None:
        self.music_dir = Path(music_dir)
        self.minimum_free = minimum_free
        self._disk_usage = disk_usage

    def ok(self) -> bool:
        return free_bytes(self.music_dir, disk_usage=self._disk_usage) >= self.minimum_free

    def remaining(self) -> int:
        return free_bytes(self.music_dir, disk_usage=self._disk_usage)


__all__ = [
    "DEFAULT_ESTIMATE_BYTES",
    "MIN_FREE_BYTES",
    "SAFETY_FACTOR",
    "SpaceGuard",
    "estimate_required",
    "estimate_track_bytes",
    "existing_ancestor",
    "free_bytes",
    "has_room",
]
