"""Opciones efectivas de una descarga y raíces de destino registradas.

Precedencia única (se resuelve **al encolar** y se persiste en `tracks`):

    opción explícita de la descarga > opciones de la suscripción > configuración

Persistir el resultado permite que un `Ctrl+C`, un `kill -9` o un reinicio sigan
escribiendo en la carpeta elegida, no en la predeterminada.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from ytm_dl.config import PLAYLIST_FOLDERS, Config
from ytm_dl.core.subscriptions import SubscriptionError, SubscriptionOptions
from ytm_dl.db.repositories import DestRootRepository, TrackRepository, _row_to_source
from ytm_dl.models import Source, Track, utcnow


@dataclass(frozen=True)
class JobOptions:
    """Todo lo que necesita una descarga para acabar en su sitio correcto."""

    dest_root: Path
    audio_format: str
    template: str
    playlist_folder: str = "hardlink"
    playlist_numbering: bool = False


def subscription_for(conn: sqlite3.Connection, video_id: str) -> Source | None:
    """Suscripción (playlist o álbum) que contiene la pista, si hay alguna."""
    row = conn.execute(
        "SELECT s.* FROM sources AS s "
        "JOIN source_tracks AS st ON st.source_id = s.id "
        "WHERE st.video_id = ? AND s.subscribed = 1 ORDER BY s.id LIMIT 1",
        (video_id,),
    ).fetchone()
    if row is None:
        return None
    return _row_to_source(row)


def _subscription_options(source: Source | None) -> SubscriptionOptions | None:
    if source is None:
        return None
    try:
        return SubscriptionOptions.from_json(source.options_json, target_dir=source.target_dir)
    except SubscriptionError:
        return None


def resolve_job_options(
    conn: sqlite3.Connection,
    track: Track,
    config: Config,
    *,
    dest: Path | str | None = None,
    audio_format: str | None = None,
    template: str | None = None,
    playlist_folder: str | None = None,
    playlist_numbering: bool | None = None,
) -> JobOptions:
    """Resuelve la config efectiva de una pista con la precedencia documentada."""
    source = subscription_for(conn, track.video_id)
    options = _subscription_options(source)

    root = dest or track.target_dir or (options.target_dir if options else None)
    dest_root = Path(str(root)).expanduser() if root else Path(config.music_dir)

    chosen_format = (
        audio_format
        or track.audio_format
        or (options.format if options else None)
        or config.audio_format
    )
    chosen_template = (
        template
        or track.filename_template
        or (options.template if options else None)
        or config.filename_template
    )
    folder = (
        playlist_folder
        or track.playlist_folder
        or (options.playlist_folder if options else None)
        or config.playlist_folder
    )
    if folder not in PLAYLIST_FOLDERS:  # defensa ante datos antiguos
        folder = config.playlist_folder

    numbering = playlist_numbering
    if numbering is None:
        numbering = track.playlist_numbering
    if numbering is None:
        numbering = options.playlist_numbering if options else None
    if numbering is None:
        numbering = config.playlist_numbering

    return JobOptions(
        dest_root=dest_root,
        audio_format=chosen_format,
        template=chosen_template,
        playlist_folder=folder,
        playlist_numbering=bool(numbering),
    )


def persist_job_options(
    conn: sqlite3.Connection,
    video_ids: list[str] | tuple[str, ...],
    options: JobOptions,
    *,
    when: datetime | None = None,
) -> int:
    """Guarda las opciones resueltas en cada pista y registra la raíz."""
    moment = when or utcnow()
    register_root(conn, options.dest_root, when=moment)
    return TrackRepository(conn).set_job_options(
        video_ids,
        target_dir=str(options.dest_root),
        audio_format=options.audio_format,
        filename_template=options.template,
        playlist_folder=options.playlist_folder,
        playlist_numbering=options.playlist_numbering,
        when=moment,
    )


def register_root(
    conn: sqlite3.Connection, path: Path | str, *, when: datetime | None = None
) -> None:
    """Anota una raíz de destino para permitir borrados controlados dentro de ella."""
    DestRootRepository(conn).register(Path(path).expanduser(), when=when)


def known_roots(conn: sqlite3.Connection, config: Config) -> list[Path]:
    """Raíces permitidas para borrar: la de configuración y las usadas en la BD."""
    roots: list[Path] = [Path(config.music_dir).expanduser()]
    roots.extend(DestRootRepository(conn).all())
    unique: list[Path] = []
    for root in roots:
        resolved = root.resolve()
        if resolved not in unique:
            unique.append(resolved)
    return unique


def inside_roots(path: Path, roots: list[Path]) -> bool:
    """¿La ruta está dentro de alguna raíz registrada? (para borrar con seguridad)."""
    try:
        target = Path(path).resolve()
    except OSError:  # pragma: no cover - rutas inválidas
        return False
    return any(target.is_relative_to(root) for root in roots)


def file_extension(audio_format: str) -> str:
    return "opus" if audio_format == "opus" else "m4a"


__all__ = [
    "JobOptions",
    "file_extension",
    "inside_roots",
    "known_roots",
    "persist_job_options",
    "register_root",
    "resolve_job_options",
    "subscription_for",
]
