"""Orquestación de la descarga de una pista: BD → audio → portada → etiquetas → destino.

Este es el bloque que la cola de la fase 4 reutilizará: recibe una conexión y
una `Config`, hace las transiciones de estado y deja el archivo final en su
sitio con `os.replace` (atómico), limpiando siempre el directorio temporal.
"""

from __future__ import annotations

import os
import shutil
import sqlite3
import subprocess
import threading
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import Any, Final

from ytm_dl.config import Config
from ytm_dl.core.cover import CoverFetcher, save_album_cover
from ytm_dl.core.downloader import (
    AudioDownload,
    Downloader,
    remove_empty_tmp_root,
    tmp_root,
)
from ytm_dl.core.errors import DownloadError, PermanentDownloadError, TaggerError
from ytm_dl.core.jobs import (
    JobOptions,
    inside_roots,
    known_roots,
    register_root,
    resolve_job_options,
)
from ytm_dl.core.paths import ALBUM_FALLBACK, build_path, unique_path
from ytm_dl.core.playlists import refresh_track
from ytm_dl.core.tagger import TagResult, tag_file
from ytm_dl.db.repositories import TrackRepository
from ytm_dl.logging_setup import get_logger
from ytm_dl.models import Track, TrackStatus, utcnow

log = get_logger("core.download")

ERROR_MESSAGE_LIMIT: Final = 500


@dataclass(frozen=True)
class DownloadTarget:
    """Qué vídeo se descarga realmente y por qué."""

    video_id: str
    video_type: str | None
    note: str | None
    used_counterpart: bool


def choose_target(track: Track) -> DownloadTarget:
    """ATV tal cual; OMV con contraparte → audio ATV; UGC/OMV suelto tal cual."""
    video_type = (track.video_type or "").upper()
    if video_type == "OMV":
        if track.counterpart_video_id:
            return DownloadTarget(
                video_id=track.counterpart_video_id,
                video_type=video_type,
                note="OMV: se descarga el audio de la contraparte ATV",
                used_counterpart=True,
            )
        return DownloadTarget(
            video_id=track.video_id,
            video_type=video_type,
            note="OMV sin contraparte conocida: se descarga el audio del videoclip",
            used_counterpart=False,
        )
    if video_type == "UGC":
        return DownloadTarget(
            video_id=track.video_id,
            video_type=video_type,
            note="UGC: audio de contenido de usuario, no es el audio oficial",
            used_counterpart=False,
        )
    return DownloadTarget(
        video_id=track.video_id,
        video_type=video_type or None,
        note=None,
        used_counterpart=False,
    )


@dataclass
class DownloadOutcome:
    """Resultado de `download_one` (lo que la CLI imprime)."""

    track: Track
    target: DownloadTarget
    path: Path | None = None
    audio_format: str | None = None
    container: str | None = None
    codec: str | None = None
    bitrate_kbps: float | None = None
    duration_s: int | None = None
    size_bytes: int | None = None
    has_cover: bool = False
    cover_bytes: int = 0
    album_cover_path: Path | None = None
    tags: dict[str, str] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    skipped: bool = False
    dry_run: bool = False


class DownloadService:
    """Descarga una pista que ya está en la base de datos."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        config: Config,
        *,
        downloader: Downloader | None = None,
        covers: CoverFetcher | None = None,
        tagger: Callable[..., TagResult] = tag_file,
        mover: Callable[[Path, Path], None] = os.replace,
        now: Callable[[], datetime] = utcnow,
        ffprobe: str = "ffprobe",
        run: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
    ) -> None:
        self.conn = conn
        self.config = config
        self.downloader = downloader or Downloader(
            music_dir=config.music_dir, audio_format=config.audio_format, ffprobe=ffprobe, run=run
        )
        self.covers = covers or CoverFetcher()
        self._tag = tagger
        self._mover = mover
        self._now = now
        self.tracks = TrackRepository(conn)

    # ------------------------------------------------------------------ API
    def download_one(
        self,
        video_id: str,
        *,
        audio_format: str | None = None,
        dest: Path | None = None,
        template: str | None = None,
        playlist_folder: str | None = None,
        playlist_numbering: bool | None = None,
        force: bool = False,
        dry_run: bool = False,
    ) -> DownloadOutcome:
        track = self.tracks.get(video_id)
        if track is None:
            raise PermanentDownloadError(
                f"la pista {video_id} no está en la base de datos; resuelve primero su enlace"
            )

        options = resolve_job_options(
            self.conn,
            track,
            self.config,
            dest=dest,
            audio_format=audio_format,
            template=template,
            playlist_folder=playlist_folder,
            playlist_numbering=playlist_numbering,
        )
        config = _config_for(options, self.config)
        target = choose_target(track)
        existing = Path(track.file_path) if track.file_path else None

        if (
            not force
            and not dry_run
            and track.status is TrackStatus.DONE
            and existing is not None
            and existing.exists()
        ):
            return DownloadOutcome(
                track=track, target=target, path=existing, skipped=True, has_cover=True
            )

        preview_format = config.audio_format
        final_path = unique_path(
            build_path(
                track, config, extension=f".{'opus' if preview_format == 'opus' else 'm4a'}"
            ),
            track.video_id,
            taken=lambda candidate: self._is_taken(candidate, track),
        )

        if dry_run:
            return DownloadOutcome(
                track=track,
                target=target,
                path=final_path,
                audio_format=preview_format,
                dry_run=True,
                tags=_preview_tags(track),
            )

        if not dry_run:
            register_root(self.conn, options.dest_root, when=self._now())
        self.tracks.update_status(video_id, TrackStatus.DOWNLOADING, when=self._now())
        try:
            return self.process_track(track, options=options, force=force)
        except (DownloadError, TaggerError, OSError) as exc:
            self._mark_error(track, exc)
            raise

    def process_track(
        self,
        track: Track,
        *,
        audio_format: str | None = None,
        dest: Path | None = None,
        template: str | None = None,
        playlist_folder: str | None = None,
        playlist_numbering: bool | None = None,
        options: JobOptions | None = None,
        force: bool = False,
        progress: Callable[[float, str | None], None] | None = None,
        cancel_event: Any | None = None,
    ) -> DownloadOutcome:
        """Descarga una pista **ya reclamada** (estado `downloading`).

        No decide estados de error: la cola clasifica y reintenta; aquí solo se
        hace el trabajo de red/archivo y se marca `done` con las medidas.
        """
        job = options or resolve_job_options(
            self.conn,
            track,
            self.config,
            dest=dest,
            audio_format=audio_format,
            template=template,
            playlist_folder=playlist_folder,
            playlist_numbering=playlist_numbering,
        )
        config = _config_for(job, self.config)
        register_root(self.conn, job.dest_root, when=self._now())
        target = choose_target(track)
        workdir = self._workdir(config, track.video_id)
        try:
            audio = self.downloader.download(
                target.video_id,
                audio_format=job.audio_format,
                expected_duration_s=track.duration_s,
                workdir=workdir,
                progress=progress,
                cancel_event=cancel_event,
            )
            return self._finish(track, target, audio, config, force, job)
        finally:
            shutil.rmtree(workdir, ignore_errors=True)
            remove_empty_tmp_root(Path(config.music_dir))

    @staticmethod
    def _workdir(config: Config, video_id: str) -> Path:
        """Temporal junto al destino efectivo (mismo sistema de archivos)."""
        return tmp_root(Path(config.music_dir)) / (
            f"{video_id}-{os.getpid()}-{threading.get_ident()}"
        )

    # ------------------------------------------------------------- interno
    def _finish(
        self,
        track: Track,
        target: DownloadTarget,
        audio: AudioDownload,
        config: Config,
        force: bool,
        job: JobOptions,
    ) -> DownloadOutcome:
        final_path = unique_path(
            build_path(track, config, extension=f".{audio.extension}"),
            track.video_id,
            taken=lambda candidate: self._is_taken(candidate, track),
        )
        warnings: list[str] = []
        if audio.duration_mismatch_db:
            warnings.append(
                f"la duración de la BD no coincide ({track.duration_s} s frente a "
                f"{audio.duration_s} s medidos); se guarda la medida real"
            )
        if audio.format_fallback:
            warnings.append(
                f"el formato preferido no estaba disponible; se usó {audio.audio_format}"
            )

        cover = None
        if track.cover_url:
            cover = self.covers.get(track.cover_url)
            if cover is None:
                warnings.append("sin portada: no se pudo descargar o procesar")

        tag_result = self._tag(audio.path, track, cover=cover)

        final_path.parent.mkdir(parents=True, exist_ok=True)
        # `Sencillos` mezcla canciones sin álbum: un cover.jpg compartido mostraría
        # la portada de otra pista. Ahí solo vale la portada incrustada.
        album_cover = None
        if cover and final_path.parent.name != ALBUM_FALLBACK:
            album_cover = save_album_cover(cover, final_path.parent)

        previous = Path(track.file_path) if track.file_path else None
        self._mover(audio.path, final_path)
        if previous is not None and previous != final_path:
            removed = _remove_stale_file(previous, known_roots(self.conn, self.config))
            if removed:
                log.info("Eliminado el archivo anterior de %s: %s", track.video_id, previous)
            else:
                warnings.append(f"quedó un archivo anterior fuera del destino: {previous}")

        self.tracks.mark_done(
            track.video_id,
            file_path=str(final_path),
            when=self._now(),
            size_bytes=audio.size_bytes,
            bitrate_kbps=audio.bitrate_kbps,
            measured_duration_s=audio.duration_s,
            downloaded_video_id=target.video_id,
            source_note=target.note,
        )
        log.debug("Descargada %s → %s", track.video_id, final_path)

        stored = self.tracks.get(track.video_id) or track
        # Carpeta de la playlist: el enlace debe apuntar al archivo nuevo
        # (importante tras `--force` o `library upgrade`).
        refresh_track(self.conn, stored, self.config, job)
        return DownloadOutcome(
            track=stored,
            target=target,
            path=final_path,
            audio_format=audio.audio_format,
            container=audio.container,
            codec=audio.codec,
            bitrate_kbps=audio.bitrate_kbps,
            duration_s=audio.duration_s,
            size_bytes=final_path.stat().st_size,
            has_cover=tag_result.has_cover,
            cover_bytes=tag_result.cover_bytes,
            album_cover_path=album_cover,
            tags=tag_result.fields,
            warnings=warnings,
        )

    def _mark_error(self, track: Track, exc: Exception) -> None:
        message = f"{type(exc).__name__}: {exc}"
        self.tracks.update_status(
            track.video_id,
            TrackStatus.ERROR,
            error_msg=message[:ERROR_MESSAGE_LIMIT],
            attempts=track.attempts + 1,
            when=self._now(),
        )
        log.debug("Fallo al descargar %s: %s", track.video_id, message)

    def _is_taken(self, candidate: Path, track: Track) -> bool:
        owner = self.tracks.get_by_file_path(str(candidate))
        if owner is not None and owner.video_id != track.video_id:
            return True
        return candidate.exists() and not self._belongs_to(track, candidate)

    @staticmethod
    def _belongs_to(track: Track, path: Path) -> bool:
        return track.file_path is not None and Path(track.file_path) == path


def _config_for(options: JobOptions, config: Config) -> Config:
    """Config efectiva de una descarga concreta (sin tocar la global)."""
    return replace(
        config,
        music_dir=Path(options.dest_root),
        audio_format=options.audio_format,
        filename_template=options.template,
        playlist_folder=options.playlist_folder,
        playlist_numbering=options.playlist_numbering,
    )


def _remove_stale_file(path: Path, roots: list[Path]) -> bool:
    """Borra el archivo antiguo de una pista re-descargada, solo dentro de raíces registradas."""
    try:
        if not path.exists() or not inside_roots(path, roots):
            return False
        path.unlink()
    except OSError as exc:  # pragma: no cover - permisos raros
        log.warning("No se pudo borrar %s: %s", path, exc)
        return False
    return True


def _preview_tags(track: Track) -> dict[str, str]:
    fields = {
        "TITLE": track.title,
        "ARTIST": track.artist,
        "ALBUM": track.album,
        "ALBUMARTIST": track.album_artist,
        "DATE": str(track.year) if track.year else None,
        "TRACKNUMBER": str(track.track_number) if track.track_number else None,
    }
    return {key: value for key, value in fields.items() if value}


__all__ = ["DownloadOutcome", "DownloadService", "DownloadTarget", "choose_target"]
