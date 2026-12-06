"""Comandos `ytm-dl db ...`."""

from __future__ import annotations

import sqlite3
import sys

from ytm_dl.config import db_path
from ytm_dl.db import SCHEMA_VERSION, SchemaError, initialize_database
from ytm_dl.db.backup import BACKUP_KEEP, backup_database, list_backups
from ytm_dl.logging_setup import get_logger

log = get_logger("db")


def cmd_db_init() -> int:
    """Crea la base de datos y aplica las migraciones pendientes (idempotente)."""
    path = db_path()
    conn = None
    try:
        conn, before, after = initialize_database(path)
    except SchemaError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"error: no se pudo crear la base de datos en {path}: {exc}", file=sys.stderr)
        return 1
    finally:
        if conn is not None:
            conn.close()

    print(f"Base de datos: {path}")
    if after > before:
        print(f"Esquema migrado de v{before} a v{after} (esperado: v{SCHEMA_VERSION})")
        log.debug("Esquema migrado de v%s a v%s en %s", before, after, path)
    else:
        print(f"Esquema ya al día (v{after})")
        log.debug("Esquema ya al día (v%s) en %s", after, path)
    return 0


__all__ = ["cmd_db_init"]


def cmd_db_backup() -> int:
    """Copia consistente de la base de datos (y muestra dónde quedó)."""
    path = db_path()
    target = backup_database(path, version=current_version_of(path))
    if target is None:
        print(f"No hay base de datos que copiar en {path}.", file=sys.stderr)
        return 1
    backups = list_backups(target.parent)
    print(f"Copia creada: {target}")
    print(f"Copias conservadas: {len(backups)} (máximo {BACKUP_KEEP}) en {target.parent}")
    return 0


def current_version_of(path: object) -> int | None:
    """Versión de esquema de la base indicada, sin migrarla."""
    from pathlib import Path

    target = Path(str(path))
    if not target.exists():
        return None
    conn = sqlite3.connect(str(target))
    try:
        row = conn.execute("PRAGMA user_version").fetchone()
        return int(row[0]) if row else None
    finally:
        conn.close()
