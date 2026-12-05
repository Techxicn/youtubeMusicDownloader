"""Repositorios mínimos sobre SQLite. Todas las consultas son parametrizadas."""

from __future__ import annotations

import sqlite3
from dataclasses import replace
from typing import Any, Final

from ytm_dl.models import (
    Source,
    SourceType,
    Track,
    TrackStatus,
    parse_timestamp,
    serialize_timestamp,
    utcnow,
)


class RepositoryError(Exception):
    """Error de acceso a datos con contexto del repositorio."""


class TrackNotFoundError(RepositoryError, LookupError):
    """No existe una pista con ese `video_id`."""


class SourceNotFoundError(RepositoryError, LookupError):
    """No existe una fuente con ese `id`."""


class _Unset:
    """Centinela para distinguir "no cambiar" de `None`."""

    def __repr__(self) -> str:  # pragma: no cover - ayuda al depurar
        return "<unset>"


UNSET: Final = _Unset()

_TRACK_COLUMNS: Final = (
    "video_id",
    "title",
    "artist",
    "album",
    "album_artist",
    "album_id",
    "year",
    "duration_s",
    "track_number",
    "cover_url",
    "video_type",
    "counterpart_video_id",
    "downloaded_video_id",
    "source_note",
    "status",
    "file_path",
    "error_msg",
    "attempts",
    "created_at",
    "updated_at",
)

_SOURCE_COLUMNS: Final = (
    "id",
    "url",
    "type",
    "title",
    "subscribed",
    "target_dir",
    "options_json",
    "last_checked_at",
    "created_at",
    "updated_at",
)


def _row_to_track(row: sqlite3.Row) -> Track:
    return Track(
        video_id=row["video_id"],
        title=row["title"],
        artist=row["artist"],
        album=row["album"],
        album_artist=row["album_artist"],
        album_id=row["album_id"],
        year=row["year"],
        duration_s=row["duration_s"],
        track_number=row["track_number"],
        cover_url=row["cover_url"],
        video_type=row["video_type"],
        counterpart_video_id=row["counterpart_video_id"],
        downloaded_video_id=row["downloaded_video_id"],
        source_note=row["source_note"],
        status=TrackStatus(row["status"]),
        file_path=row["file_path"],
        error_msg=row["error_msg"],
        attempts=row["attempts"],
        created_at=parse_timestamp(row["created_at"]),
        updated_at=parse_timestamp(row["updated_at"]),
    )


def _row_to_source(row: sqlite3.Row) -> Source:
    last_checked = row["last_checked_at"]
    return Source(
        id=row["id"],
        url=row["url"],
        type=SourceType(row["type"]),
        title=row["title"],
        subscribed=bool(row["subscribed"]),
        target_dir=row["target_dir"],
        options_json=row["options_json"],
        last_checked_at=parse_timestamp(last_checked) if last_checked else None,
        created_at=parse_timestamp(row["created_at"]),
        updated_at=parse_timestamp(row["updated_at"]),
    )


class TrackRepository:
    """Alta, consulta y cambio de estado de pistas."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def insert(self, track: Track) -> None:
        """Inserta una pista nueva; falla si el `video_id` ya existe."""
        placeholders = ", ".join("?" for _ in _TRACK_COLUMNS)
        sql = f"INSERT INTO tracks ({', '.join(_TRACK_COLUMNS)}) VALUES ({placeholders})"
        try:
            self._conn.execute(sql, self._track_values(track))
        except sqlite3.IntegrityError as exc:
            raise RepositoryError(
                f"no se pudo insertar la pista {track.video_id!r}: {exc}"
            ) from exc

    def upsert_metadata(self, track: Track) -> None:
        """Inserta la pista o refresca sus metadatos sin tocar el estado de descarga."""
        placeholders = ", ".join("?" for _ in _TRACK_COLUMNS)
        sql = f"""
            INSERT INTO tracks ({", ".join(_TRACK_COLUMNS)}) VALUES ({placeholders})
            ON CONFLICT (video_id) DO UPDATE SET
                title        = excluded.title,
                artist       = excluded.artist,
                album        = excluded.album,
                album_artist = excluded.album_artist,
                album_id     = excluded.album_id,
                year         = excluded.year,
                duration_s   = excluded.duration_s,
                track_number = excluded.track_number,
                cover_url    = excluded.cover_url,
                video_type   = excluded.video_type,
                counterpart_video_id = excluded.counterpart_video_id,
                updated_at   = excluded.updated_at
        """
        self._conn.execute(sql, self._track_values(track))

    def get(self, video_id: str) -> Track | None:
        """Devuelve la pista o `None` si no existe."""
        row = self._conn.execute(
            f"SELECT {', '.join(_TRACK_COLUMNS)} FROM tracks WHERE video_id = ?",
            (video_id,),
        ).fetchone()
        return _row_to_track(row) if row is not None else None

    def get_by_file_path(self, file_path: str) -> Track | None:
        """Pista cuyo `file_path` es exactamente ese, o `None`."""
        row = self._conn.execute(
            f"SELECT {', '.join(_TRACK_COLUMNS)} FROM tracks WHERE file_path = ?",
            (file_path,),
        ).fetchone()
        return _row_to_track(row) if row is not None else None

    def list_by_status(self, status: TrackStatus) -> list[Track]:
        """Pistas en un estado concreto, de la más antigua a la más reciente."""
        rows = self._conn.execute(
            f"SELECT {', '.join(_TRACK_COLUMNS)} FROM tracks "
            "WHERE status = ? ORDER BY created_at, video_id",
            (TrackStatus(status).value,),
        ).fetchall()
        return [_row_to_track(row) for row in rows]

    def update_status(
        self,
        video_id: str,
        status: TrackStatus,
        *,
        file_path: str | _Unset | None = UNSET,
        error_msg: str | _Unset | None = UNSET,
        attempts: int | _Unset = UNSET,
        downloaded_video_id: str | _Unset | None = UNSET,
        source_note: str | _Unset | None = UNSET,
        when: Any = UNSET,
    ) -> None:
        """Actualiza el estado; los argumentos no indicados se dejan como están."""
        assignments = ["status = ?"]
        params: list[Any] = [TrackStatus(status).value]

        if not isinstance(file_path, _Unset):
            assignments.append("file_path = ?")
            params.append(file_path)
        if not isinstance(error_msg, _Unset):
            assignments.append("error_msg = ?")
            params.append(error_msg)
        if not isinstance(attempts, _Unset):
            assignments.append("attempts = ?")
            params.append(int(attempts))
        if not isinstance(downloaded_video_id, _Unset):
            assignments.append("downloaded_video_id = ?")
            params.append(downloaded_video_id)
        if not isinstance(source_note, _Unset):
            assignments.append("source_note = ?")
            params.append(source_note)

        moment = utcnow() if isinstance(when, _Unset) else when
        assignments.append("updated_at = ?")
        params.append(serialize_timestamp(moment))

        params.append(video_id)
        cursor = self._conn.execute(
            f"UPDATE tracks SET {', '.join(assignments)} WHERE video_id = ?", params
        )
        if cursor.rowcount == 0:
            raise TrackNotFoundError(f"no existe la pista {video_id!r}")

    @staticmethod
    def _track_values(track: Track) -> tuple[Any, ...]:
        return (
            track.video_id,
            track.title,
            track.artist,
            track.album,
            track.album_artist,
            track.album_id,
            track.year,
            track.duration_s,
            track.track_number,
            track.cover_url,
            track.video_type,
            track.counterpart_video_id,
            track.downloaded_video_id,
            track.source_note,
            TrackStatus(track.status).value,
            track.file_path,
            track.error_msg,
            int(track.attempts),
            serialize_timestamp(track.created_at),
            serialize_timestamp(track.updated_at),
        )


class SourceRepository:
    """Alta y consulta de fuentes, y vínculo con sus pistas."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def insert(self, source: Source) -> Source:
        """Inserta la fuente y devuelve una copia con el `id` asignado."""
        cursor = self._conn.execute(
            "INSERT INTO sources (url, type, title, subscribed, target_dir, options_json, "
            "last_checked_at, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                source.url,
                SourceType(source.type).value,
                source.title,
                int(source.subscribed),
                source.target_dir,
                source.options_json,
                serialize_timestamp(source.last_checked_at) if source.last_checked_at else None,
                serialize_timestamp(source.created_at),
                serialize_timestamp(source.updated_at),
            ),
        )
        return replace(source, id=int(cursor.lastrowid or 0))

    def upsert(self, source: Source) -> Source:
        """Inserta o actualiza por URL canónica sin tocar `subscribed`.

        Devuelve la fuente con el `id` real de la base.
        """
        cursor = self._conn.execute(
            "INSERT INTO sources (url, type, title, subscribed, target_dir, options_json, "
            "last_checked_at, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT (url) DO UPDATE SET "
            "type = excluded.type, "
            "title = COALESCE(excluded.title, sources.title), "
            "target_dir = COALESCE(excluded.target_dir, sources.target_dir), "
            "updated_at = excluded.updated_at "
            "RETURNING id",
            (
                source.url,
                SourceType(source.type).value,
                source.title,
                int(source.subscribed),
                source.target_dir,
                source.options_json,
                serialize_timestamp(source.last_checked_at) if source.last_checked_at else None,
                serialize_timestamp(source.created_at),
                serialize_timestamp(source.updated_at),
            ),
        )
        row = cursor.fetchone()
        if row is None:  # pragma: no cover - RETURNING siempre devuelve fila aquí
            raise RepositoryError(f"no se pudo guardar la fuente {source.url!r}")
        return replace(source, id=int(row[0]))

    def get(self, source_id: int) -> Source | None:
        """Fuente por id o `None`."""
        row = self._conn.execute(
            f"SELECT {', '.join(_SOURCE_COLUMNS)} FROM sources WHERE id = ?", (source_id,)
        ).fetchone()
        return _row_to_source(row) if row is not None else None

    def get_by_url(self, url: str) -> Source | None:
        """Fuente por URL exacta o `None`."""
        row = self._conn.execute(
            f"SELECT {', '.join(_SOURCE_COLUMNS)} FROM sources WHERE url = ?", (url,)
        ).fetchone()
        return _row_to_source(row) if row is not None else None

    def list_subscribed(self) -> list[Source]:
        """Fuentes marcadas como suscritas, ordenadas por id."""
        rows = self._conn.execute(
            f"SELECT {', '.join(_SOURCE_COLUMNS)} FROM sources WHERE subscribed = 1 ORDER BY id"
        ).fetchall()
        return [_row_to_source(row) for row in rows]

    def link_track(self, source_id: int, video_id: str, position: int = 0) -> None:
        """Vincula una pista a una fuente; repite la operación sin duplicar filas."""
        try:
            self._conn.execute(
                "INSERT INTO source_tracks (source_id, video_id, position) VALUES (?, ?, ?) "
                "ON CONFLICT (source_id, video_id) DO UPDATE SET position = excluded.position",
                (source_id, video_id, position),
            )
        except sqlite3.IntegrityError as exc:
            raise RepositoryError(
                f"no se pudo vincular la pista {video_id!r} a la fuente {source_id}: {exc}"
            ) from exc

    def list_tracks(self, source_id: int) -> list[Track]:
        """Pistas de una fuente en el orden de la lista original."""
        rows = self._conn.execute(
            f"""
            SELECT {", ".join(f"t.{column}" for column in _TRACK_COLUMNS)}
            FROM source_tracks AS st
            JOIN tracks AS t ON t.video_id = st.video_id
            WHERE st.source_id = ?
            ORDER BY st.position, t.video_id
            """,
            (source_id,),
        ).fetchall()
        return [_row_to_track(row) for row in rows]

    def count_source_tracks(self, source_id: int) -> int:
        """Número de pistas vinculadas a la fuente."""
        row = self._conn.execute(
            "SELECT COUNT(*) FROM source_tracks WHERE source_id = ?", (source_id,)
        ).fetchone()
        return int(row[0]) if row is not None else 0


__all__ = [
    "UNSET",
    "RepositoryError",
    "SourceNotFoundError",
    "SourceRepository",
    "TrackNotFoundError",
    "TrackRepository",
]
