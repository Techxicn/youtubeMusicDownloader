"""Carpeta extra por playlist: enlaces físicos y `.m3u8` en el orden original.

El archivo **real** sigue en la estructura canónica (`{album_artist}/{album}…`).
Para cada playlist se crea además:

    <raíz>/Playlists/<Nombre>/
        <Artista> - <Título>.opus     # hardlink (o copia) al archivo real
        <Nombre>.m3u8                # orden de `source_tracks.position`

Nunca se borra nada automáticamente: una pista retirada conserva su enlace y
solo desaparece del `.m3u8`.
"""

from __future__ import annotations

import os
import shutil
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Final

from ytm_dl.config import Config
from ytm_dl.core.jobs import JobOptions, resolve_job_options
from ytm_dl.core.paths import ARTIST_FALLBACK, sanitize_segment
from ytm_dl.core.text import strip_ansi
from ytm_dl.db.repositories import TrackRepository
from ytm_dl.logging_setup import get_logger
from ytm_dl.models import Source, SourceType, Track, TrackStatus

log = get_logger("core.playlists")

PLAYLISTS_DIRNAME: Final = "Playlists"
M3U_HEADER: Final = "#EXTM3U"


@dataclass
class PlaylistReport:
    """Resultado de construir o reparar la carpeta de una playlist."""

    source_id: int
    title: str
    folder: Path
    mode: str
    linked: int = 0
    copied: int = 0
    repaired: int = 0
    unchanged: int = 0
    skipped: list[str] = field(default_factory=list)
    missing: int = 0
    m3u8: Path | None = None
    entries: int = 0
    bytes_written: int = 0
    dry_run: bool = False

    @property
    def problems(self) -> int:
        return len(self.skipped) + self.missing


def playlist_sources(conn: sqlite3.Connection) -> list[Source]:
    """Todas las playlists guardadas (suscripción o descarga puntual)."""
    rows = conn.execute(
        "SELECT * FROM sources WHERE type = ? ORDER BY id", (SourceType.PLAYLIST.value,)
    ).fetchall()
    from ytm_dl.db.repositories import _row_to_source

    return [_row_to_source(row) for row in rows]


def playlist_sources_for(conn: sqlite3.Connection, video_id: str) -> list[Source]:
    rows = conn.execute(
        "SELECT s.* FROM sources AS s JOIN source_tracks AS st ON st.source_id = s.id "
        "WHERE st.video_id = ? AND s.type = ? ORDER BY s.id",
        (video_id, SourceType.PLAYLIST.value),
    ).fetchall()
    from ytm_dl.db.repositories import _row_to_source

    return [_row_to_source(row) for row in rows]


def _base_name(source: Source) -> str:
    fallback = f"Playlist {source.external_id or source.id or ''}".strip()
    return sanitize_segment(strip_ansi(source.title or fallback))


def folder_name(conn: sqlite3.Connection, source: Source) -> str:
    """Nombre estable y sin mezclas: si dos playlists se llaman igual, sufijo con id."""
    base = _base_name(source)
    same = [other for other in playlist_sources(conn) if _base_name(other) == base]
    if len(same) <= 1:
        return base
    return sanitize_segment(f"{base} [{source.id}]")


def folder_for(conn: sqlite3.Connection, source: Source, root: Path) -> Path:
    return Path(root) / PLAYLISTS_DIRNAME / folder_name(conn, source)


def _track_title(track: Track) -> str:
    artist = track.artist or track.album_artist or ARTIST_FALLBACK
    return sanitize_segment(f"{artist} - {track.title}")


def _extension(track: Track) -> str:
    if track.file_path:
        suffix = PurePosixPath(track.file_path).suffix.lstrip(".")
        if suffix:
            return suffix.lower()
    return "opus"


def link_name(track: Track, position: int, *, numbering: bool) -> str:
    stem = _track_title(track)
    if numbering:
        # `source_tracks.position` es 1-based; las llamadas internas con 0-based
        # (primera pista) también empiezan en 001.
        index = position if position >= 1 else 1
        stem = f"{index:03d} - {stem}"
    return sanitize_segment(f"{stem}.{_extension(track)}")


def _link_file(source_path: Path, target: Path, mode: str) -> tuple[str, str | None]:
    """Crea el enlace/copia. Devuelve (`linked|copy|same`, aviso)."""
    if mode == "hardlink":
        try:
            os.link(source_path, target)
            return "linked", None
        except OSError as exc:
            warning = f"sin enlace físico en {target.parent}: {exc.strerror or exc}; se copia"
            log.warning("Playlist: %s", warning)
            shutil.copy2(source_path, target)
            return "copy", warning
    shutil.copy2(source_path, target)
    return "copy", None


def _candidate_name(name: str, video_id: str) -> str:
    stem, dot, ext = name.partition(".")
    return f"{stem} [{video_id}]{dot}{ext}"


def _relative(path: Path, start: Path) -> str:
    return PurePosixPath(os.path.relpath(path, start)).as_posix()


def write_m3u8(
    conn: sqlite3.Connection, source: Source, folder: Path, *, title: str | None = None
) -> tuple[Path | None, int]:
    """Regenera el `.m3u8` con el orden de `source_tracks.position`."""
    rows = conn.execute(
        "SELECT st.position AS position, st.removed_at AS removed_at, t.* "
        "FROM source_tracks AS st JOIN tracks AS t ON t.video_id = st.video_id "
        "WHERE st.source_id = ? ORDER BY st.position, t.video_id",
        (source.id,),
    ).fetchall()
    from ytm_dl.db.repositories import _row_to_track

    position = 0
    lines = [M3U_HEADER]
    for row in rows:
        track = _row_to_track(row)
        if row["removed_at"] is not None or track.status is not TrackStatus.DONE:
            continue
        if not track.file_path or not Path(track.file_path).exists():
            continue
        position += 1
        seconds = int(track.duration_s or track.measured_duration_s or 0)
        artist = track.artist or track.album_artist or ARTIST_FALLBACK
        lines.append(f"#EXTINF:{seconds},{strip_ansi(artist)} - {strip_ansi(track.title)}")
        lines.append(_relative(Path(track.file_path), folder))
    name = sanitize_segment(f"{title or folder.name}.m3u8")
    target = folder / name
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return target, position


def build_source(
    conn: sqlite3.Connection,
    source: Source,
    config: Config,
    *,
    mode: str,
    numbering: bool,
    dry_run: bool = False,
) -> PlaylistReport:
    """Crea o repara la carpeta de una playlist (idempotente)."""
    root = Path(config.music_dir).expanduser()
    folder = folder_for(conn, source, root)
    report = PlaylistReport(
        source_id=int(source.id or 0),
        title=source.title or "",
        folder=folder,
        mode=mode,
        dry_run=dry_run,
    )
    rows = conn.execute(
        "SELECT st.position AS position, st.removed_at AS removed_at, t.* "
        "FROM source_tracks AS st JOIN tracks AS t ON t.video_id = st.video_id "
        "WHERE st.source_id = ? ORDER BY st.position, t.video_id",
        (source.id,),
    ).fetchall()
    from ytm_dl.db.repositories import _row_to_track

    tracks: list[tuple[Track, int]] = []
    for row in rows:
        track = _row_to_track(row)
        if track.status is not TrackStatus.DONE:
            continue
        if not track.file_path or not Path(track.file_path).exists():
            report.missing += 1
            continue
        tracks.append((track, int(row["position"])))

    if not dry_run:
        folder.mkdir(parents=True, exist_ok=True)

    for track, position in tracks:
        name = link_name(track, position, numbering=numbering)
        real = Path(track.file_path or "")
        target = folder / name
        if target.exists():
            try:
                if target.samefile(real):
                    report.unchanged += 1
                    continue
            except OSError:
                pass
            # Nombre ocupado por otro archivo: no se sobrescribe; se usa el sufijo
            # estable con el video_id y se deja constancia.
            alternate = folder / _candidate_name(name, track.video_id)
            if alternate.exists():
                try:
                    if alternate.samefile(real):
                        report.unchanged += 1
                        continue
                except OSError:
                    pass
                report.skipped.append(f"{alternate.name}: ya existe y apunta a otro archivo")
                continue
            report.skipped.append(f"{name}: nombre ocupado; se usa {alternate.name}")
            target = alternate

        if dry_run:
            if mode == "copy":
                report.bytes_written += int(track.size_bytes or 0)
            report.linked += 1
            continue
        outcome, warning = _link_file(real, target, mode)
        if warning:
            report.skipped.append(warning)
        if outcome == "linked":
            report.linked += 1
        else:
            report.copied += 1
            report.bytes_written += int(track.size_bytes or 0)

    if dry_run:
        report.entries = len(tracks)
        report.m3u8 = folder / sanitize_segment(f"{folder.name}.m3u8")
        return report

    m3u8, entries = write_m3u8(conn, source, folder)
    report.m3u8 = m3u8
    report.entries = entries
    return report


def refresh_track(conn: sqlite3.Connection, track: Track, config: Config, job: JobOptions) -> None:
    """Actualiza enlace y `.m3u8` de las playlists que contienen esta pista.

    Se llama al terminar una descarga (incluido `--force`/`library upgrade`):
    si el archivo real cambió, el enlace debe apuntar al nuevo inodo.
    """
    if job.playlist_folder == "off" or not track.file_path:
        return
    root = Path(job.dest_root).expanduser()
    real = Path(track.file_path)
    if not real.exists():
        return
    for source in playlist_sources_for(conn, track.video_id):
        folder = folder_for(conn, source, root)
        try:
            folder.mkdir(parents=True, exist_ok=True)
            row = conn.execute(
                "SELECT position FROM source_tracks WHERE source_id = ? AND video_id = ?",
                (source.id, track.video_id),
            ).fetchone()
            position = int(row["position"]) if row is not None else 0
            target = folder / link_name(track, position, numbering=job.playlist_numbering)
            if target.exists():
                try:
                    if target.samefile(real):
                        pass
                    else:
                        target.unlink()
                        _link_file(real, target, job.playlist_folder)
                except OSError as exc:
                    log.warning(
                        "Playlist %s: no se pudo actualizar %s (%s)", source.id, target, exc
                    )
            else:
                _link_file(real, target, job.playlist_folder)
            write_m3u8(conn, source, folder)
        except OSError as exc:
            log.warning("Playlist %s: %s", source.id, exc)


def rebuild(
    conn: sqlite3.Connection,
    config: Config,
    *,
    source_id: int | None = None,
    mode: str | None = None,
    dry_run: bool = False,
) -> list[PlaylistReport]:
    """Repara todas las playlists (o una) usando las pistas ya descargadas."""
    reports: list[PlaylistReport] = []
    for source in playlist_sources(conn):
        if source_id is not None and source.id != source_id:
            continue
        view = SubscriptionOptionsView(conn, source, config)
        chosen = mode or view.playlist_folder
        if chosen == "off":
            continue
        reports.append(
            build_source(
                conn,
                source,
                config,
                mode=chosen,
                numbering=view.playlist_numbering,
                dry_run=dry_run,
            )
        )
    return reports


class SubscriptionOptionsView:
    """Opciones efectivas de una fuente; lo que falta cae a la configuración."""

    def __init__(self, conn: sqlite3.Connection, source: Source, config: Config) -> None:
        import json

        try:
            data = json.loads(source.options_json or "{}")
        except ValueError:
            data = {}
        if not isinstance(data, dict):
            data = {}
        folder = data.get("playlist_folder") or config.playlist_folder
        self.playlist_folder = folder if folder in ("off", "hardlink", "copy") else "off"
        self.playlist_numbering = bool(data.get("playlist_numbering", config.playlist_numbering))


def copy_extra_by_root(conn: sqlite3.Connection, config: Config) -> dict[str, int]:
    """Bytes extra (copia) que ocuparán las pistas pendientes de playlists en modo `copy`."""
    repo = TrackRepository(conn)
    extra: dict[str, int] = {}
    for track in repo.list_by_status(TrackStatus.PENDING):
        if not track.wanted:
            continue
        job = resolve_job_options(conn, track, config)
        if job.playlist_folder != "copy":
            continue
        if not playlist_sources_for(conn, track.video_id):
            continue
        size = int(track.size_bytes or 0) or 4 * 1024 * 1024
        extra[str(job.dest_root)] = extra.get(str(job.dest_root), 0) + size
    return extra


__all__ = [
    "PlaylistReport",
    "build_source",
    "copy_extra_by_root",
    "folder_for",
    "folder_name",
    "link_name",
    "playlist_sources",
    "playlist_sources_for",
    "rebuild",
    "refresh_track",
    "write_m3u8",
]
