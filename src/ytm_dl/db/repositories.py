"""Repositorios mínimos sobre SQLite. Todas las consultas son parametrizadas."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable, Sequence
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Any, Final

from ytm_dl.models import (
    Source,
    SourceTrack,
    SourceType,
    Suggestion,
    SuggestionKind,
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
    "next_attempt_at",
    "last_error_kind",
    "size_bytes",
    "bitrate_kbps",
    "measured_duration_s",
    "status",
    "file_path",
    "error_msg",
    "attempts",
    "wanted",
    "target_dir",
    "audio_format",
    "filename_template",
    "playlist_folder",
    "playlist_numbering",
    "downloaded_at",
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
    "external_id",
    "last_changed_at",
    "last_track_count",
    "last_check_error",
    "created_at",
    "updated_at",
)


def _row_to_track(row: sqlite3.Row) -> Track:
    next_attempt = row["next_attempt_at"]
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
        next_attempt_at=parse_timestamp(next_attempt) if next_attempt else None,
        last_error_kind=row["last_error_kind"],
        size_bytes=row["size_bytes"],
        bitrate_kbps=row["bitrate_kbps"],
        measured_duration_s=row["measured_duration_s"],
        status=TrackStatus(row["status"]),
        file_path=row["file_path"],
        error_msg=row["error_msg"],
        attempts=row["attempts"],
        wanted=bool(row["wanted"]),
        target_dir=row["target_dir"],
        audio_format=row["audio_format"],
        filename_template=row["filename_template"],
        playlist_folder=row["playlist_folder"],
        playlist_numbering=(
            bool(row["playlist_numbering"]) if row["playlist_numbering"] is not None else None
        ),
        downloaded_at=_optional_timestamp(row["downloaded_at"]),
        created_at=parse_timestamp(row["created_at"]),
        updated_at=parse_timestamp(row["updated_at"]),
    )


def _optional_timestamp(value: str | None) -> datetime | None:
    return parse_timestamp(value) if value else None


def _row_to_source(row: sqlite3.Row) -> Source:
    return Source(
        id=row["id"],
        url=row["url"],
        type=SourceType(row["type"]),
        title=row["title"],
        subscribed=bool(row["subscribed"]),
        target_dir=row["target_dir"],
        options_json=row["options_json"],
        last_checked_at=_optional_timestamp(row["last_checked_at"]),
        external_id=row["external_id"],
        last_changed_at=_optional_timestamp(row["last_changed_at"]),
        last_track_count=row["last_track_count"],
        last_check_error=row["last_check_error"],
        created_at=parse_timestamp(row["created_at"]),
        updated_at=parse_timestamp(row["updated_at"]),
    )


def _row_to_source_track(row: sqlite3.Row) -> SourceTrack:
    return SourceTrack(
        source_id=int(row["source_id"]),
        video_id=row["video_id"],
        position=int(row["position"]),
        first_seen_at=parse_timestamp(row["first_seen_at"]),
        last_seen_at=_optional_timestamp(row["last_seen_at"]),
        removed_at=_optional_timestamp(row["removed_at"]),
    )


def _row_to_suggestion(row: sqlite3.Row) -> Suggestion:
    return Suggestion(
        id=int(row["id"]),
        source_id=int(row["source_id"]),
        video_id=row["video_id"],
        kind=SuggestionKind(row["kind"]),
        note=row["note"],
        found_at=parse_timestamp(row["found_at"]),
        dismissed_at=_optional_timestamp(row["dismissed_at"]),
        accepted_at=_optional_timestamp(row["accepted_at"]),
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

    def list_all(self, *, limit: int | None = None) -> list[Track]:
        """Todas las pistas, de la más antigua a la más reciente (GUI)."""
        sql = f"SELECT {', '.join(_TRACK_COLUMNS)} FROM tracks ORDER BY created_at, video_id"
        params: tuple[Any, ...] = ()
        if limit is not None:
            sql += " LIMIT ?"
            params = (int(limit),)
        rows = self._conn.execute(sql, params).fetchall()
        return [_row_to_track(row) for row in rows]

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

    # ------------------------------------------------------- cola (fase 4)
    def claim_next(
        self,
        now: datetime,
        *,
        source_id: int | None = None,
        video_ids: Sequence[str] | None = None,
    ) -> Track | None:
        """Reclama atómicamente la siguiente pista lista (`pending` y vencida).

        Una sola sentencia `UPDATE … RETURNING`: dos hilos nunca obtienen la
        misma fila, aunque consulten a la vez. Las sugerencias sin confirmar
        (fase 5) quedan fuera: solo se descarga lo que el usuario aceptó.
        """
        moment = serialize_timestamp(now)
        sql = (
            "UPDATE tracks SET status = ?, updated_at = ? WHERE video_id = ("
            "  SELECT video_id FROM tracks WHERE status = ? "
            "  AND wanted = 1 "
            "  AND (next_attempt_at IS NULL OR next_attempt_at <= ?) "
            "  AND NOT EXISTS (SELECT 1 FROM suggestions AS s "
            "      WHERE s.video_id = tracks.video_id AND s.accepted_at IS NULL) "
            "  {source_filter}"
            "  ORDER BY created_at, video_id LIMIT 1"
            ") RETURNING *"
        )
        params: list[Any] = [
            TrackStatus.DOWNLOADING.value,
            moment,
            TrackStatus.PENDING.value,
            moment,
        ]
        source_filter = ""
        if source_id is not None:
            source_filter = (
                "AND video_id IN (SELECT video_id FROM source_tracks WHERE source_id = ?) "
            )
            params.append(source_id)
        if video_ids is not None:
            if not video_ids:
                return None
            placeholders = ", ".join("?" for _ in video_ids)
            source_filter += f"AND video_id IN ({placeholders}) "
            params.extend(video_ids)
        row = self._conn.execute(sql.format(source_filter=source_filter), params).fetchone()
        return _row_to_track(row) if row is not None else None

    def mark_done(
        self,
        video_id: str,
        *,
        file_path: str,
        when: datetime,
        size_bytes: int | None = None,
        bitrate_kbps: float | None = None,
        measured_duration_s: int | None = None,
        downloaded_video_id: str | _Unset | None = UNSET,
        source_note: str | _Unset | None = UNSET,
    ) -> None:
        """Cierra una descarga correcta y guarda las medidas reales del archivo."""
        assignments = [
            "status = ?",
            "file_path = ?",
            "downloaded_at = ?",
            "error_msg = NULL",
            "last_error_kind = NULL",
            "next_attempt_at = NULL",
            "size_bytes = ?",
            "bitrate_kbps = ?",
            "measured_duration_s = ?",
            "updated_at = ?",
        ]
        params: list[Any] = [
            TrackStatus.DONE.value,
            file_path,
            serialize_timestamp(when),
            size_bytes,
            bitrate_kbps,
            measured_duration_s,
            serialize_timestamp(when),
        ]
        if not isinstance(downloaded_video_id, _Unset):
            assignments.append("downloaded_video_id = ?")
            params.append(downloaded_video_id)
        if not isinstance(source_note, _Unset):
            assignments.append("source_note = ?")
            params.append(source_note)
        params.append(video_id)
        cursor = self._conn.execute(
            f"UPDATE tracks SET {', '.join(assignments)} WHERE video_id = ?", params
        )
        if cursor.rowcount == 0:
            raise TrackNotFoundError(f"no existe la pista {video_id!r}")

    def mark_error(self, video_id: str, *, kind: str, message: str, when: datetime) -> None:
        """Fallo definitivo: `error`, sin más reintentos automáticos."""
        cursor = self._conn.execute(
            "UPDATE tracks SET status = ?, error_msg = ?, last_error_kind = ?, "
            "next_attempt_at = NULL, attempts = attempts + 1, updated_at = ? "
            "WHERE video_id = ?",
            (TrackStatus.ERROR.value, message, kind, serialize_timestamp(when), video_id),
        )
        if cursor.rowcount == 0:
            raise TrackNotFoundError(f"no existe la pista {video_id!r}")

    def schedule_retry(
        self,
        video_id: str,
        *,
        kind: str,
        message: str,
        next_attempt_at: datetime,
        when: datetime,
    ) -> None:
        """Fallo transitorio: vuelve a `pending` con una espera futura."""
        cursor = self._conn.execute(
            "UPDATE tracks SET status = ?, error_msg = ?, last_error_kind = ?, "
            "next_attempt_at = ?, attempts = attempts + 1, updated_at = ? WHERE video_id = ?",
            (
                TrackStatus.PENDING.value,
                message,
                kind,
                serialize_timestamp(next_attempt_at),
                serialize_timestamp(when),
                video_id,
            ),
        )
        if cursor.rowcount == 0:
            raise TrackNotFoundError(f"no existe la pista {video_id!r}")

    def requeue(self, video_id: str, *, reset_attempts: bool = True, when: datetime) -> None:
        """Devuelve una pista a `pending` (retry manual o verify)."""
        cursor = self._conn.execute(
            "UPDATE tracks SET status = ?, error_msg = NULL, last_error_kind = NULL, "
            "next_attempt_at = NULL, attempts = CASE WHEN ? THEN 0 ELSE attempts END, "
            "updated_at = ? WHERE video_id = ?",
            (
                TrackStatus.PENDING.value,
                int(reset_attempts),
                serialize_timestamp(when),
                video_id,
            ),
        )
        if cursor.rowcount == 0:
            raise TrackNotFoundError(f"no existe la pista {video_id!r}")

    def set_job_options(
        self,
        video_ids: Iterable[str],
        *,
        target_dir: str,
        audio_format: str,
        filename_template: str,
        playlist_folder: str,
        playlist_numbering: bool,
        when: datetime,
    ) -> int:
        """Persiste las opciones resueltas de una descarga (para reanudar igual)."""
        changed = 0
        for video_id in video_ids:
            cursor = self._conn.execute(
                "UPDATE tracks SET target_dir = ?, audio_format = ?, filename_template = ?, "
                "playlist_folder = ?, playlist_numbering = ?, updated_at = ? WHERE video_id = ?",
                (
                    target_dir,
                    audio_format,
                    filename_template,
                    playlist_folder,
                    int(playlist_numbering),
                    serialize_timestamp(when),
                    video_id,
                ),
            )
            changed += int(cursor.rowcount or 0)
        return changed

    def set_wanted(self, video_ids: Iterable[str], *, wanted: bool, when: datetime) -> int:
        """Marca pistas como «encoladas» o solo «conocidas» (sin descargar)."""
        changed = 0
        for video_id in video_ids:
            cursor = self._conn.execute(
                "UPDATE tracks SET wanted = ?, updated_at = ? WHERE video_id = ?",
                (int(wanted), serialize_timestamp(when), video_id),
            )
            changed += int(cursor.rowcount or 0)
        return changed

    def recover_downloading(self, when: datetime) -> int:
        """Pistas que quedaron en `downloading` (proceso caído) vuelven a `pending`."""
        cursor = self._conn.execute(
            "UPDATE tracks SET status = ?, next_attempt_at = NULL, updated_at = ? WHERE status = ?",
            (
                TrackStatus.PENDING.value,
                serialize_timestamp(when),
                TrackStatus.DOWNLOADING.value,
            ),
        )
        return int(cursor.rowcount or 0)

    def count_by_status(self) -> dict[str, int]:
        """Conteo por estado (incluye `pending` en espera de reintento)."""
        rows = self._conn.execute(
            "SELECT status, COUNT(*) AS total FROM tracks GROUP BY status"
        ).fetchall()
        return {str(row["status"]): int(row["total"]) for row in rows}

    def pending_roots(self, default_root: str) -> list[tuple[str, int]]:
        """Pendientes agrupadas por raíz de destino efectiva (para el espacio libre)."""
        rows = self._conn.execute(
            "SELECT COALESCE(NULLIF(t.target_dir, ''), ?) AS root, COUNT(*) AS n "
            "FROM tracks AS t WHERE t.status = ? AND t.wanted = 1 "
            "AND NOT EXISTS (SELECT 1 FROM suggestions AS s "
            "    WHERE s.video_id = t.video_id AND s.accepted_at IS NULL) "
            "GROUP BY root ORDER BY root",
            (default_root, TrackStatus.PENDING.value),
        ).fetchall()
        return [(row["root"], int(row["n"])) for row in rows]

    def pending_count(
        self, *, source_id: int | None = None, video_ids: Sequence[str] | None = None
    ) -> int:
        """Pistas en `pending` descargables (sin sugerencias sin confirmar)."""
        queued = (
            "t.status = ? AND t.wanted = 1 AND NOT EXISTS (SELECT 1 FROM suggestions AS s "
            "WHERE s.video_id = t.video_id AND s.accepted_at IS NULL)"
        )
        if video_ids is not None:
            if not video_ids:
                return 0
            placeholders = ", ".join("?" for _ in video_ids)
            row = self._conn.execute(
                f"SELECT COUNT(*) FROM tracks AS t WHERE {queued} "
                f"AND t.video_id IN ({placeholders})",
                (TrackStatus.PENDING.value, *video_ids),
            ).fetchone()
            return int(row[0]) if row is not None else 0
        if source_id is None:
            row = self._conn.execute(
                f"SELECT COUNT(*) FROM tracks AS t WHERE {queued}", (TrackStatus.PENDING.value,)
            ).fetchone()
        else:
            row = self._conn.execute(
                f"SELECT COUNT(*) FROM tracks AS t WHERE {queued} AND t.video_id IN "
                "(SELECT video_id FROM source_tracks WHERE source_id = ?)",
                (TrackStatus.PENDING.value, source_id),
            ).fetchone()
        return int(row[0]) if row is not None else 0

    def count_done(self, *, source_id: int | None = None) -> int:
        """Pistas `done`, opcionalmente de una fuente."""
        if source_id is None:
            row = self._conn.execute(
                "SELECT COUNT(*) FROM tracks WHERE status = ?", (TrackStatus.DONE.value,)
            ).fetchone()
        else:
            row = self._conn.execute(
                "SELECT COUNT(*) FROM tracks AS t WHERE t.status = ? AND t.video_id IN "
                "(SELECT video_id FROM source_tracks WHERE source_id = ?)",
                (TrackStatus.DONE.value, source_id),
            ).fetchone()
        return int(row[0]) if row is not None else 0

    def waiting_retry(self, now: datetime, limit: int = 20) -> list[Track]:
        """Pistas pendientes con reintento programado en el futuro."""
        rows = self._conn.execute(
            f"SELECT {', '.join(_TRACK_COLUMNS)} FROM tracks "
            "WHERE status = ? AND next_attempt_at IS NOT NULL AND next_attempt_at > ? "
            "ORDER BY next_attempt_at LIMIT ?",
            (TrackStatus.PENDING.value, serialize_timestamp(now), limit),
        ).fetchall()
        return [_row_to_track(row) for row in rows]

    def avg_size_bytes(self) -> float | None:
        """Media de bytes descargados (para estimar espacio libre necesario)."""
        row = self._conn.execute(
            "SELECT AVG(size_bytes) FROM tracks WHERE size_bytes IS NOT NULL AND size_bytes > 0"
        ).fetchone()
        return float(row[0]) if row is not None and row[0] is not None else None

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
            serialize_timestamp(track.next_attempt_at) if track.next_attempt_at else None,
            track.last_error_kind,
            track.size_bytes,
            track.bitrate_kbps,
            track.measured_duration_s,
            TrackStatus(track.status).value,
            track.file_path,
            track.error_msg,
            int(track.attempts),
            int(track.wanted),
            track.target_dir,
            track.audio_format,
            track.filename_template,
            track.playlist_folder,
            None if track.playlist_numbering is None else int(track.playlist_numbering),
            serialize_timestamp(track.downloaded_at) if track.downloaded_at else None,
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
            "last_checked_at, external_id, last_changed_at, last_track_count, "
            "last_check_error, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            self._source_values(source),
        )
        return replace(source, id=int(cursor.lastrowid or 0))

    def upsert(self, source: Source) -> Source:
        """Inserta o actualiza por URL canónica sin tocar `subscribed`.

        Devuelve la fuente con el `id` real de la base.
        """
        cursor = self._conn.execute(
            "INSERT INTO sources (url, type, title, subscribed, target_dir, options_json, "
            "last_checked_at, external_id, last_changed_at, last_track_count, "
            "last_check_error, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT (url) DO UPDATE SET "
            "type = excluded.type, "
            "title = COALESCE(excluded.title, sources.title), "
            "target_dir = COALESCE(excluded.target_dir, sources.target_dir), "
            "external_id = COALESCE(excluded.external_id, sources.external_id), "
            "updated_at = excluded.updated_at "
            "RETURNING id",
            self._source_values(source),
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

    def set_target_dir(self, source_id: int, target_dir: Path | str, *, when: datetime) -> None:
        self._conn.execute(
            "UPDATE sources SET target_dir = ?, updated_at = ? WHERE id = ?",
            (str(Path(target_dir).expanduser()), serialize_timestamp(when), source_id),
        )

    def set_options(self, source_id: int, options_json: str, *, when: datetime) -> None:
        self._conn.execute(
            "UPDATE sources SET options_json = ?, updated_at = ? WHERE id = ?",
            (options_json, serialize_timestamp(when), source_id),
        )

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

    def set_subscription(
        self,
        source_id: int,
        *,
        subscribed: bool,
        external_id: str | None = None,
        target_dir: str | None = None,
        options_json: str | None = None,
        title: str | None = None,
        when: datetime,
    ) -> None:
        """Marca/desmarca una fuente como suscrita y guarda sus opciones."""
        assignments = ["subscribed = ?", "updated_at = ?"]
        params: list[Any] = [int(subscribed), serialize_timestamp(when)]
        if external_id is not None:
            assignments.append("external_id = ?")
            params.append(external_id)
        if target_dir is not None:
            assignments.append("target_dir = ?")
            params.append(target_dir)
        if options_json is not None:
            assignments.append("options_json = ?")
            params.append(options_json)
        if title is not None:
            assignments.append("title = ?")
            params.append(title)
        params.append(source_id)
        cursor = self._conn.execute(
            f"UPDATE sources SET {', '.join(assignments)} WHERE id = ?", params
        )
        if cursor.rowcount == 0:
            raise SourceNotFoundError(f"no existe la fuente {source_id}")

    def update_check(
        self,
        source_id: int,
        *,
        when: datetime,
        track_count: int | None = None,
        error: str | None = None,
        changed: bool = False,
    ) -> None:
        """Registra el resultado de una revisión (éxito o error)."""
        assignments = ["last_checked_at = ?", "last_check_error = ?", "updated_at = ?"]
        params: list[Any] = [
            serialize_timestamp(when),
            error,
            serialize_timestamp(when),
        ]
        if track_count is not None:
            assignments.append("last_track_count = ?")
            params.append(int(track_count))
        if changed:
            assignments.append("last_changed_at = ?")
            params.append(serialize_timestamp(when))
        params.append(source_id)
        cursor = self._conn.execute(
            f"UPDATE sources SET {', '.join(assignments)} WHERE id = ?", params
        )
        if cursor.rowcount == 0:
            raise SourceNotFoundError(f"no existe la fuente {source_id}")

    def count_source_tracks(self, source_id: int) -> int:
        """Número de pistas vinculadas a la fuente."""
        row = self._conn.execute(
            "SELECT COUNT(*) FROM source_tracks WHERE source_id = ?", (source_id,)
        ).fetchone()
        return int(row[0]) if row is not None else 0

    def titles_by_track(self) -> dict[str, str]:
        """`video_id` → título de la primera fuente que lo contiene (GUI)."""
        rows = self._conn.execute(
            "SELECT st.video_id AS video_id, s.title AS title, s.type AS type, "
            "s.id AS source_id FROM source_tracks AS st "
            "JOIN sources AS s ON s.id = st.source_id ORDER BY s.id"
        ).fetchall()
        titles: dict[str, str] = {}
        for row in rows:
            # Nunca vacío: si la fuente no tiene título, tipo e id.
            label = row["title"] or f"{row['type']} #{row['source_id']}"
            titles.setdefault(row["video_id"], label)
        return titles

    def count_tracks_by_status(
        self, source_id: int, *, include_removed: bool = False
    ) -> dict[str, int]:
        """Conteo de las pistas vinculadas a una fuente, por estado de descarga."""
        removed_filter = "" if include_removed else " AND st.removed_at IS NULL"
        rows = self._conn.execute(
            "SELECT t.status AS status, COUNT(*) AS total "
            "FROM source_tracks AS st JOIN tracks AS t ON t.video_id = st.video_id "
            f"WHERE st.source_id = ?{removed_filter} GROUP BY t.status",
            (source_id,),
        ).fetchall()
        return {str(row["status"]): int(row["total"]) for row in rows}

    @staticmethod
    def _source_values(source: Source) -> tuple[Any, ...]:
        return (
            source.url,
            SourceType(source.type).value,
            source.title,
            int(source.subscribed),
            source.target_dir,
            source.options_json,
            serialize_timestamp(source.last_checked_at) if source.last_checked_at else None,
            source.external_id,
            serialize_timestamp(source.last_changed_at) if source.last_changed_at else None,
            source.last_track_count,
            source.last_check_error,
            serialize_timestamp(source.created_at),
            serialize_timestamp(source.updated_at),
        )


class SourceTrackRepository:
    """Foto de qué pistas contiene cada fuente y cuáles dejaron de estar."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def upsert_seen(self, source_id: int, video_id: str, *, position: int, when: datetime) -> None:
        """Marca la pista como presente ahora y limpia un `removed_at` anterior."""
        moment = serialize_timestamp(when)
        self._conn.execute(
            "INSERT INTO source_tracks "
            "(source_id, video_id, position, first_seen_at, last_seen_at) "
            "VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT (source_id, video_id) DO UPDATE SET "
            "position = excluded.position, last_seen_at = excluded.last_seen_at, removed_at = NULL",
            (source_id, video_id, position, moment, moment),
        )

    def snapshot(self, source_id: int) -> dict[str, datetime | None]:
        """`video_id` → `removed_at` (None si sigue en la lista)."""
        rows = self._conn.execute(
            "SELECT video_id, removed_at FROM source_tracks WHERE source_id = ?", (source_id,)
        ).fetchall()
        return {row["video_id"]: _optional_timestamp(row["removed_at"]) for row in rows}

    def get(self, source_id: int, video_id: str) -> SourceTrack | None:
        row = self._conn.execute(
            "SELECT * FROM source_tracks WHERE source_id = ? AND video_id = ?",
            (source_id, video_id),
        ).fetchone()
        return _row_to_source_track(row) if row is not None else None

    def list_removed(self, source_id: int) -> list[SourceTrack]:
        rows = self._conn.execute(
            "SELECT * FROM source_tracks WHERE source_id = ? AND removed_at IS NOT NULL "
            "ORDER BY removed_at DESC",
            (source_id,),
        ).fetchall()
        return [_row_to_source_track(row) for row in rows]

    def mark_removed(self, source_id: int, video_ids: Iterable[str], *, when: datetime) -> int:
        """Marca como desaparecidas (sin borrar nada) y devuelve cuántas cambiaron."""
        moment = serialize_timestamp(when)
        changed = 0
        for video_id in video_ids:
            cursor = self._conn.execute(
                "UPDATE source_tracks SET removed_at = ? "
                "WHERE source_id = ? AND video_id = ? AND removed_at IS NULL",
                (moment, source_id, video_id),
            )
            changed += int(cursor.rowcount or 0)
        return changed


class SuggestionRepository:
    """Novedades sugeridas: no se descargan hasta que el usuario las acepte."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def add(
        self,
        source_id: int,
        video_id: str,
        *,
        kind: SuggestionKind | str = SuggestionKind.NEW,
        note: str | None = None,
        when: datetime,
    ) -> bool:
        """Añade o refresca una sugerencia pendiente; no resucita descartadas."""
        cursor = self._conn.execute(
            "INSERT INTO suggestions (source_id, video_id, kind, note, found_at) "
            "VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT (source_id, video_id) DO UPDATE SET "
            "kind = excluded.kind, note = excluded.note, found_at = excluded.found_at "
            "WHERE suggestions.dismissed_at IS NULL AND suggestions.accepted_at IS NULL",
            (source_id, video_id, SuggestionKind(kind).value, note, serialize_timestamp(when)),
        )
        return bool(cursor.rowcount)

    def get(self, source_id: int, video_id: str) -> Suggestion | None:
        row = self._conn.execute(
            "SELECT * FROM suggestions WHERE source_id = ? AND video_id = ?",
            (source_id, video_id),
        ).fetchone()
        return _row_to_suggestion(row) if row is not None else None

    def list_pending(self, *, source_id: int | None = None) -> list[Suggestion]:
        sql = (
            "SELECT * FROM suggestions WHERE dismissed_at IS NULL AND accepted_at IS NULL "
            "{filter} ORDER BY found_at, id"
        )
        params: tuple[Any, ...] = ()
        source_filter = ""
        if source_id is not None:
            source_filter = "AND source_id = ?"
            params = (source_id,)
        rows = self._conn.execute(sql.format(filter=source_filter), params).fetchall()
        return [_row_to_suggestion(row) for row in rows]

    def count_pending(self, *, source_id: int | None = None) -> int:
        sql = "SELECT COUNT(*) FROM suggestions WHERE dismissed_at IS NULL AND accepted_at IS NULL"
        params: tuple[Any, ...] = ()
        if source_id is not None:
            sql += " AND source_id = ?"
            params = (source_id,)
        row = self._conn.execute(sql, params).fetchone()
        return int(row[0]) if row is not None else 0

    def dismiss(
        self, video_ids: Iterable[str], *, source_id: int | None = None, when: datetime
    ) -> int:
        """Descarta sugerencias para que no vuelvan a proponerse."""
        moment = serialize_timestamp(when)
        changed = 0
        for video_id in video_ids:
            sql = (
                "UPDATE suggestions SET dismissed_at = ? "
                "WHERE video_id = ? AND dismissed_at IS NULL AND accepted_at IS NULL"
            )
            params: list[Any] = [moment, video_id]
            if source_id is not None:
                sql += " AND source_id = ?"
                params.append(source_id)
            cursor = self._conn.execute(sql, params)
            changed += int(cursor.rowcount or 0)
        return changed

    def accept(
        self, video_ids: Iterable[str], *, source_id: int | None = None, when: datetime
    ) -> int:
        """Marca las sugerencias como aceptadas (la cola se encarga de descargarlas)."""
        moment = serialize_timestamp(when)
        changed = 0
        for video_id in video_ids:
            sql = (
                "UPDATE suggestions SET accepted_at = ? "
                "WHERE video_id = ? AND accepted_at IS NULL AND dismissed_at IS NULL"
            )
            params: list[Any] = [moment, video_id]
            if source_id is not None:
                sql += " AND source_id = ?"
                params.append(source_id)
            cursor = self._conn.execute(sql, params)
            changed += int(cursor.rowcount or 0)
        return changed


class DestRootRepository:
    """Raíces de destino usadas por las descargas (para borrados controlados)."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def register(self, path: Path, *, when: datetime | None = None) -> None:
        moment = when or utcnow()
        self._conn.execute(
            "INSERT INTO dest_roots (path, created_at) VALUES (?, ?) ON CONFLICT (path) DO NOTHING",
            (str(Path(path)), serialize_timestamp(moment)),
        )

    def all(self) -> list[Path]:
        rows = self._conn.execute("SELECT path FROM dest_roots ORDER BY path").fetchall()
        return [Path(row["path"]) for row in rows]


__all__ = [
    "UNSET",
    "DestRootRepository",
    "RepositoryError",
    "SourceNotFoundError",
    "SourceRepository",
    "SourceTrackRepository",
    "SuggestionRepository",
    "TrackNotFoundError",
    "TrackRepository",
]
