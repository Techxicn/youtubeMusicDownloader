"""Conexión a SQLite con las PRAGMA obligatorias.

`foreign_keys=ON` es por conexión (SQLite lo apaga por defecto) y `WAL` es
persistente por archivo. Las bases en memoria no admiten WAL, así que se
detectan y se dejan en modo `memory` sin fallar.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Final

BUSY_TIMEOUT_MS: Final = 5_000

IN_MEMORY: Final = ":memory:"


def connect(path: str | Path | None = None, *, read_only: bool = False) -> sqlite3.Connection:
    """Abre una conexión y aplica las PRAGMA de integridad y rendimiento.

    `path` puede ser `None`/`":memory:"` (base en memoria, para pruebas), una
    ruta de archivo (sus directorios deben existir) o una ruta con extensión.
    """
    if path is None or str(path) == IN_MEMORY:
        if read_only:
            raise ValueError("una base en memoria no puede abrirse en modo de solo lectura")
        conn = sqlite3.connect(
            IN_MEMORY,
            detect_types=0,
            check_same_thread=False,
            isolation_level=None,  # transacciones explícitas
        )
        is_memory = True
    else:
        target = Path(path)
        if read_only:
            uri = f"file:{target.resolve().as_posix()}?mode=ro"
            conn = sqlite3.connect(uri, uri=True, check_same_thread=False, isolation_level=None)
        else:
            conn = sqlite3.connect(str(target), check_same_thread=False, isolation_level=None)
        is_memory = False

    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS}")
    if not is_memory:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
    return conn


def journal_mode(conn: sqlite3.Connection) -> str:
    """Modo de journal actual (`wal` en archivos, `memory` en memoria)."""
    row = conn.execute("PRAGMA journal_mode").fetchone()
    return str(row[0]).lower() if row is not None else ""


def foreign_keys_enabled(conn: sqlite3.Connection) -> bool:
    """Comprueba que las claves foráneas estén activas en esta conexión."""
    row = conn.execute("PRAGMA foreign_keys").fetchone()
    return bool(row[0]) if row is not None else False


__all__ = ["connect", "foreign_keys_enabled", "journal_mode"]
