"""Comando `ytm-dl download`: una canción, de la URL al archivo etiquetado."""

from __future__ import annotations

import argparse
import re
import sqlite3
import sys
from pathlib import Path
from typing import Final

from ytm_dl.cli.resolve_cmd import build_resolver
from ytm_dl.config import Config, ConfigError, db_path, load_config
from ytm_dl.core.download import DownloadOutcome, DownloadService
from ytm_dl.core.errors import (
    DownloadError,
    NetworkError,
    ResolveError,
    TaggerError,
    UnsupportedUrlError,
)
from ytm_dl.core.persist import save_resolution
from ytm_dl.core.urls import parse_url
from ytm_dl.db import initialize_database
from ytm_dl.db.repositories import TrackRepository
from ytm_dl.logging_setup import get_logger
from ytm_dl.models import SourceType, Track

log = get_logger("cli.download")

VIDEO_ID_RE: Final = re.compile(r"^[A-Za-z0-9_-]{11}$")


def _looks_like_url(value: str) -> bool:
    return "://" in value or value.startswith(
        ("music.youtube.com", "www.", "youtube.com", "youtu.be")
    )


def format_size(size: int | None) -> str:
    if not size:
        return "—"
    if size >= 1024 * 1024:
        return f"{size / (1024 * 1024):.1f} MiB"
    return f"{size / 1024:.0f} KiB"


def format_duration(seconds: int | None) -> str:
    if not seconds:
        return "—"
    minutes, rest = divmod(int(seconds), 60)
    return f"{minutes}:{rest:02d}"


def render_outcome(outcome: DownloadOutcome) -> list[str]:
    """Líneas de salida de una descarga."""
    if outcome.skipped:
        return [
            f"= Ya descargada: {outcome.path}",
            "  Usa --force para volver a descargarla.",
        ]

    track = outcome.track
    lines: list[str] = []
    if outcome.dry_run:
        lines.append("Simulación (--dry-run): no se descarga nada")
        lines.append(f"  pista:   {track.artist or '—'} — {track.title}")
        lines.append(f"  formato: {outcome.audio_format}")
    else:
        lines.append(f"✔ Descargada: {outcome.path}")
        lines.append(
            f"  audio:   {outcome.audio_format} ({outcome.container}, "
            f"{outcome.bitrate_kbps or 0:.1f} kbps) · {format_duration(outcome.duration_s)}"
            f" · {format_size(outcome.size_bytes)}"
        )
        lines.append(
            f"  portada: {'sí' if outcome.has_cover else 'no'}"
            f" ({format_size(outcome.cover_bytes)})"
            + (f" · {outcome.album_cover_path.name}" if outcome.album_cover_path else "")
        )

    target = outcome.target
    lines.append(f"  fuente:  {target.video_type or 'ATV'} → {target.video_id}")
    if target.note:
        lines.append(f"  nota:    {target.note}")
    if outcome.dry_run:
        lines.append(f"  ruta:    {outcome.path}")
        if outcome.tags:
            lines.append("  etiquetas:")
            for key, value in outcome.tags.items():
                lines.append(f"    {key}={value}")
        if track.cover_url:
            lines.append(f"  portada: {track.cover_url}")
    for warning in outcome.warnings:
        lines.append(f"  aviso:   {warning}")
    return lines


def build_service(conn: sqlite3.Connection, config: Config) -> DownloadService:
    """Fábrica del servicio real (las pruebas la sustituyen)."""
    return DownloadService(conn, config)


def _resolve_and_save(url: str, conn: sqlite3.Connection, config: Config) -> Track | None:
    parsed = parse_url(url)
    if parsed.type is not SourceType.TRACK:
        print(
            f"error: «{url}» es un enlace de tipo {parsed.type.value}; en esta fase solo "
            "se descarga una canción. Álbumes, playlists y radios llegan en la Fase 4.",
            file=sys.stderr,
        )
        return None

    resolver = build_resolver(config, limit=1, enrich=True)
    result = resolver.resolve(parsed)
    if not result.tracks:
        raise ResolveError("la canción no devolvió metadatos")
    save_resolution(conn, result)
    return result.tracks[0]


def _config_with_dest(config: Config, dest: str | None) -> Config:
    if dest is None:
        return config
    return Config(
        music_dir=Path(dest).expanduser(),
        filename_template=config.filename_template,
        concurrency=config.concurrency,
        pause_min_s=config.pause_min_s,
        pause_max_s=config.pause_max_s,
        audio_format=config.audio_format,
        max_retries=config.max_retries,
    )


def cmd_download(args: argparse.Namespace) -> int:
    """Descarga una pista y devuelve el código de salida de la CLI."""
    try:
        config = load_config().config
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    try:
        config = _config_with_dest(config, args.dest)
    except ConfigError as exc:
        print(f"error: --dest: {exc}", file=sys.stderr)
        return 2

    conn, _before, _after = initialize_database(db_path())
    try:
        track: Track | None
        if _looks_like_url(args.target):
            try:
                track = _resolve_and_save(args.target, conn, config)
            except UnsupportedUrlError as exc:
                print(f"error: {exc}", file=sys.stderr)
                return 2
            except (NetworkError, ResolveError) as exc:
                print(f"error al resolver: {exc}", file=sys.stderr)
                return 1
            if track is None:
                return 2
        elif VIDEO_ID_RE.match(args.target):
            track = TrackRepository(conn).get(args.target)
            if track is None:
                print(
                    f"error: la pista «{args.target}» no está en la base de datos; "
                    "pásame su URL para resolverla primero",
                    file=sys.stderr,
                )
                return 2
        else:
            print(
                f"error: «{args.target}» no es ni una URL de YouTube Music "
                "ni un video_id de 11 caracteres",
                file=sys.stderr,
            )
            return 2

        service = build_service(conn, config)
        try:
            outcome = service.download_one(
                track.video_id,
                audio_format=args.format,
                force=args.force,
                dry_run=args.dry_run,
            )
        except DownloadError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        except TaggerError as exc:
            print(f"error de etiquetado: {exc}", file=sys.stderr)
            return 1
        except OSError as exc:
            print(f"error de archivos: {exc}", file=sys.stderr)
            return 1

        for line in render_outcome(outcome):
            print(line)
        return 0
    finally:
        conn.close()


__all__ = [
    "VIDEO_ID_RE",
    "build_service",
    "cmd_download",
    "format_duration",
    "format_size",
    "render_outcome",
]
