"""Capa de persistencia: conexión, esquema/migraciones y repositorios.

Este paquete no importa `ytm_dl.cli` ni `ytm_dl.gui` (regla de oro del proyecto).
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from ytm_dl.db.backup import backup_database
from ytm_dl.db.connection import connect, foreign_keys_enabled, journal_mode
from ytm_dl.db.repositories import (
    RepositoryError,
    SourceNotFoundError,
    SourceRepository,
    TrackNotFoundError,
    TrackRepository,
)
from ytm_dl.db.schema import (
    EXPECTED_TABLES,
    MIGRATIONS,
    SCHEMA_VERSION,
    Migration,
    SchemaError,
    SchemaTooNewError,
    apply_migrations,
    current_version,
)


def initialize_database(path: str | Path | None = None) -> tuple[sqlite3.Connection, int, int]:
    """Abre la base, crea los directorios necesarios y aplica migraciones.

    Devuelve `(conexión, versión_inicial, versión_final)`; el llamador es
    responsable de cerrar la conexión.
    """
    if path is not None and str(path) != ":memory:":
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
    conn = connect(path)
    initial = current_version(conn)
    if path is not None and str(path) != ":memory:" and initial < SCHEMA_VERSION:
        # Copia consistente **antes** de tocar el esquema; si la migración
        # falla, la original queda intacta (transacción + respaldo).
        backup_database(Path(path), version=initial)
    apply_migrations(conn)
    return conn, initial, current_version(conn)


__all__ = [
    "EXPECTED_TABLES",
    "MIGRATIONS",
    "SCHEMA_VERSION",
    "Migration",
    "RepositoryError",
    "SchemaError",
    "SchemaTooNewError",
    "SourceNotFoundError",
    "SourceRepository",
    "TrackNotFoundError",
    "TrackRepository",
    "apply_migrations",
    "backup_database",
    "connect",
    "current_version",
    "foreign_keys_enabled",
    "initialize_database",
    "journal_mode",
]
