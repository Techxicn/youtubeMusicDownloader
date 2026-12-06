"""Comando `ytm-dl download`: una canción o una lista completa (álbum/playlist/radio)."""

from __future__ import annotations

import argparse
import re
import sqlite3
import sys
from pathlib import Path
from typing import Final

from ytm_dl.cli.queue_cmd import (
    config_with,
    execute_queue,
    format_bytes,
    format_size,
)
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
from ytm_dl.core.jobs import persist_job_options, resolve_job_options
from ytm_dl.core.persist import SaveSummary, save_resolution
from ytm_dl.core.resolver import ResolveResult
from ytm_dl.core.space import estimate_required, free_bytes
from ytm_dl.core.subscriptions import (
    SubscriptionError,
    SubscriptionOptions,
    ensure_subscribable,
    subscribe,
)
from ytm_dl.core.urls import parse_url
from ytm_dl.db import initialize_database
from ytm_dl.db.repositories import SourceRepository, TrackRepository
from ytm_dl.logging_setup import get_logger
from ytm_dl.models import SourceType, TrackStatus, utcnow

log = get_logger("cli.download")

VIDEO_ID_RE: Final = re.compile(r"^[A-Za-z0-9_-]{11}$")


def _looks_like_url(value: str) -> bool:
    return "://" in value or value.startswith(
        ("music.youtube.com", "www.", "youtube.com", "youtu.be")
    )


def format_duration_s(seconds: int | None) -> str:
    if not seconds:
        return "—"
    minutes, rest = divmod(int(seconds), 60)
    return f"{minutes}:{rest:02d}"


def render_outcome(outcome: DownloadOutcome) -> list[str]:
    """Líneas de salida de una descarga suelta."""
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
            f"{outcome.bitrate_kbps or 0:.1f} kbps) · {format_duration_s(outcome.duration_s)}"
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


def _resolve_and_save(
    target: str, conn: sqlite3.Connection, config: Config, *, limit: int
) -> tuple[SourceType, ResolveResult, SaveSummary]:
    parsed = parse_url(target)
    resolver = build_resolver(config, limit=limit, enrich=True)
    result = resolver.resolve(parsed)
    if not result.tracks:
        raise ResolveError("la fuente no devolvió pistas")
    saved = save_resolution(conn, result)
    return parsed.type, result, saved


def _render_list_plan(
    conn: sqlite3.Connection,
    result: ResolveResult,
    saved: SaveSummary,
    parsed_type: SourceType,
    config: Config,
    dest: Path | None,
) -> list[str]:
    repo = TrackRepository(conn)
    pending = repo.pending_count(source_id=saved.source_id)
    already = repo.count_done(source_id=saved.source_id)
    needed = estimate_required(conn, pending)
    target_dir = Path(dest or config.music_dir)
    free = free_bytes(target_dir)
    return [
        "Simulación (--dry-run): no se descarga nada",
        f"  fuente:    {result.title or '(sin título)'} [{parsed_type.value}]",
        f"  resueltas: {len(result.tracks)} pistas (omitidas: {len(result.skipped)})",
        f"  ya hechas: {already} · por descargar: {pending}",
        f"  destino:   {target_dir}" + ("" if target_dir.exists() else " (se creará)"),
        f"  espacio:   ~{format_bytes(needed)} necesarios · {format_bytes(free)} libres",
        f"  formato:   {config.audio_format} · concurrencia {config.concurrency}",
    ]


def cmd_download(args: argparse.Namespace) -> int:
    """Descarga una canción o ejecuta la cola de una lista."""
    try:
        base = load_config().config
        config = config_with(base, concurrency=args.concurrency, dest=args.dest)
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2 if ("concurrency" in str(exc) or "music_dir" in str(exc)) else 1

    conn, _before, _after = initialize_database(db_path())
    try:
        if _looks_like_url(args.target):
            try:
                parsed = parse_url(args.target)
            except UnsupportedUrlError as exc:
                print(f"error: {exc}", file=sys.stderr)
                return 2

            if parsed.type is SourceType.TRACK:
                parsed_type, result, _saved = _resolve_and_save(args.target, conn, config, limit=1)
                service = build_service(conn, config)
                try:
                    outcome = service.download_one(
                        result.tracks[0].video_id,
                        audio_format=args.format,
                        dest=Path(args.dest).expanduser() if args.dest else None,
                        template=args.template,
                        playlist_folder=getattr(args, "playlist_folder", None),
                        playlist_numbering=getattr(args, "playlist_numbering", None),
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

            if args.subscribe:
                try:
                    ensure_subscribable(parsed)
                except SubscriptionError as exc:
                    print(f"error: {exc}", file=sys.stderr)
                    return 2

            try:
                parsed_type, result, saved = _resolve_and_save(
                    args.target, conn, config, limit=args.limit
                )
            except (NetworkError, ResolveError) as exc:
                print(f"error al resolver: {exc}", file=sys.stderr)
                return 1

            if args.subscribe:
                if result.incomplete:
                    print(
                        "error: la lista llegó incompleta y no se suscribe nada",
                        file=sys.stderr,
                    )
                    return 1
                try:
                    options = SubscriptionOptions(
                        format=args.format or config.audio_format,
                        target_dir=str(Path(args.dest).expanduser()) if args.dest else None,
                    )
                except SubscriptionError as exc:
                    print(f"error: {exc}", file=sys.stderr)
                    return 2
                summary = subscribe(conn, parsed, result, options=options)
                print(
                    f"✔ Suscrito a «{result.title or parsed.url}» · "
                    f"{summary.tracks} pistas en la línea base · fuente #{summary.source_id}"
                )
                return 0

            if args.dry_run:
                for line in _render_list_plan(
                    conn, result, saved, parsed_type, config, Path(args.dest) if args.dest else None
                ):
                    print(line)
                return 0

            # Resolver y persistir las opciones de cada pista **al encolar**:
            # flags explícitos > suscripción > configuración. Así la carpeta se
            # conserva tras Ctrl+C, kill -9 o reinicio.
            dest_path = Path(args.dest).expanduser() if args.dest else None
            for track in SourceRepository(conn).list_tracks(saved.source_id):
                resolved = resolve_job_options(
                    conn,
                    track,
                    config,
                    dest=dest_path,
                    audio_format=args.format,
                    template=args.template,
                    playlist_folder=getattr(args, "playlist_folder", None),
                    playlist_numbering=getattr(args, "playlist_numbering", None),
                )
                persist_job_options(conn, [track.video_id], resolved, when=utcnow())

            if args.force:
                pending_now = 0
                for track in SourceRepository(conn).list_tracks(saved.source_id):
                    if track.status is TrackStatus.DOWNLOADING:
                        continue
                    TrackRepository(conn).requeue(
                        track.video_id, reset_attempts=True, when=utcnow()
                    )
                    pending_now += 1
                print(
                    f"--force: {pending_now} pistas de la fuente vuelven a la cola",
                    file=sys.stderr,
                )
            print(
                f"Fuente: {result.title or '(sin título)'} [{parsed_type.value}] · "
                f"{len(result.tracks)} pistas",
                file=sys.stderr,
            )
            return execute_queue(
                conn,
                config,
                source_id=saved.source_id,
                ignore_space=args.ignore_space,
            )

        if VIDEO_ID_RE.match(args.target):
            track = TrackRepository(conn).get(args.target)
            if track is None:
                print(
                    f"error: la pista «{args.target}» no está en la base de datos; "
                    "pásame su URL para resolverla primero",
                    file=sys.stderr,
                )
                return 2
            service = build_service(conn, config)
            try:
                outcome = service.download_one(
                    track.video_id,
                    audio_format=args.format,
                    dest=Path(args.dest).expanduser() if args.dest else None,
                    template=args.template,
                    playlist_folder=getattr(args, "playlist_folder", None),
                    playlist_numbering=getattr(args, "playlist_numbering", None),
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

        print(
            f"error: «{args.target}» no es ni una URL de YouTube Music "
            "ni un video_id de 11 caracteres",
            file=sys.stderr,
        )
        return 2
    finally:
        conn.close()


__all__ = [
    "VIDEO_ID_RE",
    "build_service",
    "cmd_download",
    "render_outcome",
]
