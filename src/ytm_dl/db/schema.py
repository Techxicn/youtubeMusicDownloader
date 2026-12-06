"""Esquema inicial y migraciones basadas en `PRAGMA user_version`.

Para añadir una migración futura: agrega una entrada nueva al final de
`MIGRATIONS` con un `version` correlativo y la lista de sentencias. Las bases
existentes la aplicarán en el siguiente `apply_migrations()`; las nuevas las
aplican todas en orden.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final


class SchemaError(Exception):
    """El esquema no se pudo aplicar o no es compatible."""


class SchemaTooNewError(SchemaError):
    """La base fue creada por una versión más reciente de ytm-dl."""


@dataclass(frozen=True)
class Migration:
    """Una migración atómica del esquema."""

    version: int
    description: str
    statements: tuple[str, ...]


_V1 = (
    # ------------------------------------------------------------------ tracks
    """
    CREATE TABLE tracks (
        video_id     TEXT PRIMARY KEY,
        title        TEXT NOT NULL,
        artist       TEXT,
        album        TEXT,
        year         INTEGER CHECK (year IS NULL OR (year BETWEEN 1900 AND 2200)),
        duration_s   INTEGER CHECK (duration_s IS NULL OR duration_s >= 0),
        track_number INTEGER CHECK (track_number IS NULL OR track_number >= 1),
        cover_url    TEXT,
        status       TEXT NOT NULL DEFAULT 'pending'
                     CHECK (status IN ('pending', 'downloading', 'done', 'error')),
        file_path    TEXT,
        error_msg    TEXT,
        attempts     INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
        created_at   TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
        updated_at   TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
        CHECK (length(trim(video_id)) > 0),
        CHECK (length(trim(title)) > 0)
    )
    """,
    "CREATE INDEX idx_tracks_status ON tracks (status)",
    "CREATE INDEX idx_tracks_artist_album ON tracks (artist, album)",
    # ----------------------------------------------------------------- sources
    """
    CREATE TABLE sources (
        id              INTEGER PRIMARY KEY AUTOINCREMENT,
        url             TEXT NOT NULL UNIQUE,
        type            TEXT NOT NULL
                        CHECK (type IN ('track', 'album', 'playlist', 'radio')),
        title           TEXT,
        subscribed      INTEGER NOT NULL DEFAULT 0 CHECK (subscribed IN (0, 1)),
        target_dir      TEXT,
        options_json    TEXT NOT NULL DEFAULT '{}',
        last_checked_at TEXT,
        created_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
        updated_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
        CHECK (length(trim(url)) > 0)
    )
    """,
    "CREATE INDEX idx_sources_type ON sources (type)",
    "CREATE INDEX idx_sources_subscribed ON sources (subscribed)",
    # ---------------------------------------------------------- source_tracks
    """
    CREATE TABLE source_tracks (
        source_id     INTEGER NOT NULL REFERENCES sources (id) ON DELETE CASCADE,
        video_id      TEXT NOT NULL REFERENCES tracks (video_id) ON DELETE CASCADE,
        position      INTEGER NOT NULL DEFAULT 0 CHECK (position >= 0),
        first_seen_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
        PRIMARY KEY (source_id, video_id)
    )
    """,
    "CREATE INDEX idx_source_tracks_video ON source_tracks (video_id)",
    "CREATE INDEX idx_source_tracks_order ON source_tracks (source_id, position)",
)

MIGRATIONS: Final[tuple[Migration, ...]] = (
    Migration(
        version=1, description="esquema inicial: tracks, sources, source_tracks", statements=_V1
    ),
    Migration(
        version=2,
        description="metadatos de álbum y tipo de vídeo en tracks (fase 2)",
        statements=(
            "ALTER TABLE tracks ADD COLUMN album_artist TEXT",
            "ALTER TABLE tracks ADD COLUMN album_id TEXT",
            "ALTER TABLE tracks ADD COLUMN video_type TEXT",
            "CREATE INDEX IF NOT EXISTS idx_tracks_album_id ON tracks (album_id)",
        ),
    ),
    Migration(
        version=3,
        description="identificador descargado, contraparte ATV y nota de fuente (fase 3)",
        statements=(
            "ALTER TABLE tracks ADD COLUMN counterpart_video_id TEXT",
            "ALTER TABLE tracks ADD COLUMN downloaded_video_id TEXT",
            "ALTER TABLE tracks ADD COLUMN source_note TEXT",
        ),
    ),
    Migration(
        version=4,
        description="cola persistente: reintentos, medidas y clasificación de errores (fase 4)",
        statements=(
            "ALTER TABLE tracks ADD COLUMN next_attempt_at TEXT",
            "ALTER TABLE tracks ADD COLUMN last_error_kind TEXT "
            "CHECK (last_error_kind IS NULL OR last_error_kind IN ('transient', 'permanent'))",
            "ALTER TABLE tracks ADD COLUMN size_bytes INTEGER "
            "CHECK (size_bytes IS NULL OR size_bytes >= 0)",
            "ALTER TABLE tracks ADD COLUMN bitrate_kbps REAL "
            "CHECK (bitrate_kbps IS NULL OR bitrate_kbps >= 0)",
            "ALTER TABLE tracks ADD COLUMN measured_duration_s INTEGER "
            "CHECK (measured_duration_s IS NULL OR measured_duration_s >= 0)",
            "CREATE INDEX IF NOT EXISTS idx_tracks_queue ON tracks (status, next_attempt_at)",
        ),
    ),
    Migration(
        version=5,
        description="suscripciones, foto con estado y sugerencias de novedades (fase 5)",
        statements=(
            "ALTER TABLE sources ADD COLUMN external_id TEXT",
            "ALTER TABLE sources ADD COLUMN last_changed_at TEXT",
            "ALTER TABLE sources ADD COLUMN last_track_count INTEGER "
            "CHECK (last_track_count IS NULL OR last_track_count >= 0)",
            "ALTER TABLE sources ADD COLUMN last_check_error TEXT",
            "ALTER TABLE source_tracks ADD COLUMN last_seen_at TEXT",
            "ALTER TABLE source_tracks ADD COLUMN removed_at TEXT",
            "UPDATE source_tracks SET last_seen_at = first_seen_at WHERE last_seen_at IS NULL",
            "CREATE INDEX IF NOT EXISTS idx_source_tracks_state "
            "ON source_tracks (source_id, removed_at)",
            """
            CREATE TABLE IF NOT EXISTS suggestions (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                source_id    INTEGER NOT NULL REFERENCES sources (id) ON DELETE CASCADE,
                video_id     TEXT NOT NULL REFERENCES tracks (video_id) ON DELETE CASCADE,
                kind         TEXT NOT NULL DEFAULT 'new'
                             CHECK (kind IN ('new', 'duplicate')),
                note         TEXT,
                found_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
                dismissed_at TEXT,
                accepted_at  TEXT,
                UNIQUE (source_id, video_id)
            )
            """,
            "CREATE INDEX IF NOT EXISTS idx_suggestions_pending "
            "ON suggestions (source_id, dismissed_at, accepted_at)",
        ),
    ),
    Migration(
        version=6,
        description="pistas conocidas pero no encoladas (vista previa selectiva, fase 6)",
        statements=(
            "ALTER TABLE tracks ADD COLUMN wanted INTEGER NOT NULL DEFAULT 1 "
            "CHECK (wanted IN (0, 1))",
            "CREATE INDEX IF NOT EXISTS idx_tracks_wanted ON tracks (status, wanted)",
        ),
    ),
    Migration(
        version=7,
        description="opciones por descarga, raíces de destino y fecha de descarga (fase 6b)",
        statements=(
            "ALTER TABLE tracks ADD COLUMN downloaded_at TEXT",
            "ALTER TABLE tracks ADD COLUMN target_dir TEXT",
            "ALTER TABLE tracks ADD COLUMN audio_format TEXT "
            "CHECK (audio_format IS NULL OR audio_format IN ('opus', 'm4a'))",
            "ALTER TABLE tracks ADD COLUMN filename_template TEXT",
            "ALTER TABLE tracks ADD COLUMN playlist_folder TEXT "
            "CHECK (playlist_folder IS NULL OR playlist_folder IN ('off', 'hardlink', 'copy'))",
            "ALTER TABLE tracks ADD COLUMN playlist_numbering INTEGER "
            "CHECK (playlist_numbering IS NULL OR playlist_numbering IN (0, 1))",
            "CREATE INDEX IF NOT EXISTS idx_tracks_downloaded ON tracks (downloaded_at)",
            """
            CREATE TABLE IF NOT EXISTS dest_roots (
                path       TEXT PRIMARY KEY,
                created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
                CHECK (length(trim(path)) > 0)
            )
            """,
            "UPDATE tracks SET downloaded_at = updated_at "
            "WHERE status = 'done' AND downloaded_at IS NULL",
        ),
    ),
)

SCHEMA_VERSION: Final = max(migration.version for migration in MIGRATIONS)

EXPECTED_TABLES: Final = ("tracks", "sources", "source_tracks", "suggestions", "dest_roots")


def current_version(conn: sqlite3.Connection) -> int:
    """Lee `PRAGMA user_version` de la base."""
    row = conn.execute("PRAGMA user_version").fetchone()
    return int(row[0]) if row is not None else 0


def _set_version(conn: sqlite3.Connection, version: int) -> None:
    # PRAGMA no admite parámetros; el valor es un int validado.
    conn.execute(f"PRAGMA user_version = {int(version)}")


def pending_migrations(
    version: int, migrations: Sequence[Migration] = MIGRATIONS
) -> tuple[Migration, ...]:
    """Migraciones que faltan para llegar a la última versión del código."""
    return tuple(sorted((m for m in migrations if m.version > version), key=lambda m: m.version))


def apply_migrations(
    conn: sqlite3.Connection, migrations: Sequence[Migration] = MIGRATIONS
) -> list[Migration]:
    """Aplica en orden las migraciones pendientes y devuelve las aplicadas.

    Cada migración corre en su propia transacción: o se aplican todas sus
    sentencias y se actualiza `user_version`, o no se aplica ninguna.
    """
    if not migrations:
        return []

    sorted_migrations = tuple(sorted(migrations, key=lambda m: m.version))
    latest = sorted_migrations[-1].version
    version = current_version(conn)

    if version > latest:
        raise SchemaTooNewError(
            f"la base de datos está en la versión {version}, pero esta versión de ytm-dl "
            f"solo conoce hasta la {latest}; actualiza ytm-dl"
        )

    applied: list[Migration] = []
    for migration in sorted_migrations:
        if migration.version <= version:
            continue
        try:
            conn.execute("BEGIN IMMEDIATE")
            for statement in migration.statements:
                conn.execute(statement)
            _set_version(conn, migration.version)
            conn.execute("COMMIT")
        except sqlite3.Error as exc:
            conn.execute("ROLLBACK")
            raise SchemaError(
                f"fallo al aplicar la migración {migration.version} "
                f"({migration.description}): {exc}"
            ) from exc
        version = migration.version
        applied.append(migration)
    return applied


def table_names(conn: sqlite3.Connection) -> set[str]:
    """Tablas de usuario presentes en la base."""
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
    ).fetchall()
    return {str(row[0]) for row in rows}


__all__ = [
    "EXPECTED_TABLES",
    "MIGRATIONS",
    "SCHEMA_VERSION",
    "Migration",
    "SchemaError",
    "SchemaTooNewError",
    "apply_migrations",
    "current_version",
    "pending_migrations",
    "table_names",
]
