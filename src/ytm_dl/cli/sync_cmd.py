"""Comandos `ytm-dl sync`: revisar suscripciones, listar y confirmar novedades."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from ytm_dl.cli.queue_cmd import execute_queue
from ytm_dl.cli.sub_cmd import find_source, source_options
from ytm_dl.config import Config, ConfigError, db_path, load_config
from ytm_dl.core.sync import SuggestedTrack, SyncEngine, SyncResult
from ytm_dl.db import initialize_database
from ytm_dl.db.repositories import (
    SourceRepository,
    SuggestionRepository,
    TrackRepository,
)
from ytm_dl.logging_setup import get_logger
from ytm_dl.models import Source, Suggestion, Track, utcnow

log = get_logger("cli.sync")

MAX_LISTED = 25


# --------------------------------------------------------------------------- #
# Utilidades
# --------------------------------------------------------------------------- #
def track_payload(track: Track) -> dict[str, Any]:
    return {
        "video_id": track.video_id,
        "title": track.title,
        "artist": track.artist,
        "album": track.album,
        "year": track.year,
        "duration_s": track.duration_s,
    }


def suggestion_payload(item: SuggestedTrack) -> dict[str, Any]:
    return {**track_payload(item.track), "kind": item.kind.value, "note": item.note}


def result_payload(result: SyncResult) -> dict[str, Any]:
    return {
        "source_id": result.source.id,
        "url": result.source.url,
        "title": result.title,
        "type": result.source.type.value,
        "total": result.total,
        "suggested": [suggestion_payload(item) for item in result.suggested],
        "library": [track_payload(track) for track in result.library],
        "queued": [track_payload(track) for track in result.queued],
        "removed": [track_payload(track) for track in result.removed],
        "returned": [track.video_id for track in result.returned],
        "anomalies": result.anomalies,
        "aborted": result.aborted,
        "error": result.error,
        "elapsed_s": result.elapsed_s,
        "suggestions_added": result.suggestions_added,
    }


def format_seconds(value: int | None) -> str:
    if not value:
        return "—"
    minutes, seconds = divmod(int(value), 60)
    return f"{minutes}:{seconds:02d}"


def render_result(result: SyncResult) -> list[str]:
    source = result.source
    header = (
        f"«{result.title}» [{source.type.value}] · {result.total} pistas · {result.elapsed_s:.1f} s"
    )
    lines = [header]
    if result.aborted:
        lines.append(f"  ⚠ anomalía: {result.error}")
        return lines
    if not result.changes and not result.library and not result.queued:
        lines.append("  sin novedades")
        return lines
    for item in result.suggested[:MAX_LISTED]:
        track = item.track
        mark = "≈ duplicado" if item.note else "nueva"
        lines.append(
            f"  + {track.artist or '—'} — {track.title}  "
            f"[{track.album or 'sin álbum'}"
            + (f", {track.year}" if track.year else "")
            + f"] {format_seconds(track.duration_s)} · {mark}"
        )
        if item.note:
            lines.append(f"      ⚠ {item.note}")
    extra = len(result.suggested) - MAX_LISTED
    if extra > 0:
        lines.append(f"  … y {extra} más")
    if result.library:
        lines.append(f"  · {len(result.library)} ya estaban en tu biblioteca (solo vinculadas)")
    if result.queued:
        lines.append(f"  · {len(result.queued)} ya estaban en la cola")
    if result.removed:
        lines.append(
            f"  − {len(result.removed)} ya no están en la lista "
            "(se marcan, no se borra ningún archivo)"
        )
        for track in result.removed[:MAX_LISTED]:
            lines.append(f"      {track.artist or '—'} — {track.title}")
    if result.returned:
        lines.append(f"  ↺ {len(result.returned)} volvieron a la lista")
    return lines


def _config_for_source(config: Config, source: Source) -> tuple[Config, Path | None]:
    effective, options = source_options(source, config)
    dest = Path(options.target_dir).expanduser() if options.target_dir else None
    return effective, dest


def _accept(conn: Any, suggestions: list[Suggestion], *, when: Any) -> dict[int, list[str]]:
    """Marca aceptadas y devuelve `{source_id: [video_id, …]}`."""
    repo = SuggestionRepository(conn)
    tracks = TrackRepository(conn)
    accepted: dict[int, list[str]] = {}
    for suggestion in suggestions:
        if repo.accept([suggestion.video_id], source_id=suggestion.source_id, when=when):
            tracks.requeue(suggestion.video_id, reset_attempts=True, when=when)
            accepted.setdefault(suggestion.source_id, []).append(suggestion.video_id)
    return accepted


def _run_sources(
    conn: Any, config: Config, sources: dict[int, Source], accepted: dict[int, list[str]]
) -> int:
    """Ejecuta la cola de cada fuente con **sus** opciones."""
    code = 0
    for source_id, video_ids in accepted.items():
        source = sources[source_id]
        effective, dest = _config_for_source(config, source)
        print(
            f"Descargando {len(video_ids)} novedades de «{source.title or source.url}»…",
            file=sys.stderr,
        )
        result = execute_queue(
            conn,
            effective,
            source_id=source_id,
            audio_format=effective.audio_format,
            dest=dest,
        )
        code = max(code, result)
    return code


# --------------------------------------------------------------------------- #
# Comandos
# --------------------------------------------------------------------------- #
def build_engine(conn: Any, config: Config) -> SyncEngine:
    """Fábrica del motor real (las pruebas la sustituyen)."""
    from ytm_dl.cli.resolve_cmd import build_resolver

    resolver = build_resolver(config, limit=100, enrich=False)
    return SyncEngine(conn, resolver.api, config=config)


def cmd_sync_entry(args: argparse.Namespace) -> int:
    """Despacha `sync [id|url]` y `sync suggestions|accept|dismiss`."""
    tokens = list(args.args)
    action = tokens[0] if tokens else None
    if action == "suggestions":
        if len(tokens) > 1:
            print("error: «sync suggestions» no acepta argumentos posicionales", file=sys.stderr)
            return 2
        return cmd_sync_suggestions(argparse.Namespace(source=args.source, json=args.json))
    if action == "accept":
        if len(tokens) == 1 and not args.all:
            print(
                "error: indica al menos un video_id o usa --all",
                file=sys.stderr,
            )
            return 2
        return cmd_sync_accept(
            argparse.Namespace(video_ids=tokens[1:], all=args.all, no_run=args.no_run)
        )
    if action == "dismiss":
        if len(tokens) == 1:
            print("error: indica al menos un video_id", file=sys.stderr)
            return 2
        return cmd_sync_dismiss(argparse.Namespace(video_ids=tokens[1:]))
    if len(tokens) > 1:
        print("error: «sync» acepta como mucho un id o una URL", file=sys.stderr)
        return 2
    return cmd_sync(
        argparse.Namespace(
            target=tokens[0] if tokens else None,
            all=args.all,
            yes=args.yes,
            dry_run=args.dry_run,
            json=args.json,
        )
    )


def cmd_sync(args: argparse.Namespace) -> int:
    try:
        config = load_config().config
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    conn, _before, _after = initialize_database(db_path())
    try:
        repo = SourceRepository(conn)
        targets: list[Source] | None = None
        if args.target and args.target != "--all":
            source = find_source(repo, args.target)
            if source is None or not source.subscribed:
                print(
                    f"error: «{args.target}» no es una suscripción existente",
                    file=sys.stderr,
                )
                return 2
            targets = [source]

        engine = build_engine(conn, config)
        results = engine.check_all(sources=targets, dry_run=args.dry_run)
        suggestions = SuggestionRepository(conn)
        pending = suggestions.count_pending()
        anomalies = [result for result in results if result.aborted]

        if args.json:
            print(
                json.dumps(
                    {
                        "sources": [result_payload(result) for result in results],
                        "pending": pending,
                        "aborted": len(anomalies),
                        "dry_run": args.dry_run,
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
        else:
            if not results:
                print("No hay suscripciones. Añade una con «ytm-dl sub add <url>».")
            for result in results:
                for line in render_result(result):
                    print(line)
                print()

        if args.dry_run:
            if anomalies:
                return 1
            pending_now = pending or any(result.suggested for result in results)
            return 10 if pending_now else 0

        if pending and _interactive(args):
            applied = _ask_and_apply(conn, config, suggestions, results, args)
            if applied is not None:
                return applied

        if anomalies:
            return 1
        return 10 if pending else 0
    finally:
        conn.close()


def _interactive(args: argparse.Namespace) -> bool:
    return bool(args.yes) or sys.stdin.isatty()


def _ask_and_apply(
    conn: Any,
    config: Config,
    suggestions: SuggestionRepository,
    results: list[SyncResult],
    args: argparse.Namespace,
) -> int | None:
    """Pregunta por fuente y aplica. Devuelve el código o `None` si no se aplica nada."""
    sources = {source.id: source for source in SourceRepository(conn).list_subscribed()}
    chosen: list[Suggestion] = []
    aborted = [result for result in results if result.aborted]

    for source in sources.values():
        pending = suggestions.list_pending(source_id=source.id)
        if not pending:
            continue
        if args.yes:
            chosen.extend(pending)
            continue
        answer = (
            input(
                f"¿Descargar {len(pending)} canciones nuevas de «{source.title or source.url}»? "
                "[s/N/elegir] "
            )
            .strip()
            .lower()
        )
        if answer in {"s", "si", "sí", "y", "yes"}:
            chosen.extend(pending)
        elif answer in {"e", "elegir"}:
            for index, suggestion in enumerate(pending, start=1):
                print(f"  {index:>2}. {suggestion.video_id}")
            picked = input("Números separados por comas (enter = ninguna): ").strip()
            for chunk in picked.replace(" ", "").split(","):
                if chunk.isdigit() and 1 <= int(chunk) <= len(pending):
                    chosen.append(pending[int(chunk) - 1])

    if not chosen:
        print("Sin cambios: las novedades siguen como sugerencias pendientes.")
        return 1 if aborted else 10
    accepted = _accept(conn, chosen, when=utcnow())
    code = _run_sources(conn, config, sources, accepted)
    if aborted:
        return 1
    return code


def cmd_sync_suggestions(args: argparse.Namespace) -> int:
    conn, _before, _after = initialize_database(db_path())
    try:
        repo = SourceRepository(conn)
        source_id = None
        if args.source:
            source = find_source(repo, args.source)
            if source is None:
                print(f"error: no existe la suscripción «{args.source}»", file=sys.stderr)
                return 2
            source_id = source.id
        pending = SuggestionRepository(conn).list_pending(source_id=source_id)
        tracks = TrackRepository(conn)
        rows = []
        for suggestion in pending:
            track = tracks.get(suggestion.video_id)
            if track is None:
                continue
            rows.append((suggestion, track))
        if args.json:
            print(
                json.dumps(
                    [
                        {
                            "source_id": suggestion.source_id,
                            "kind": suggestion.kind.value,
                            "note": suggestion.note,
                            **track_payload(track),
                        }
                        for suggestion, track in rows
                    ],
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 0
        if not rows:
            print("No hay sugerencias pendientes.")
            return 0
        print(f"Sugerencias pendientes ({len(rows)}):")
        for suggestion, track in rows:
            title = repo.get(suggestion.source_id)
            origin = title.title if title else str(suggestion.source_id)
            extra = f" · ⚠ {suggestion.note}" if suggestion.note else ""
            print(
                f"  [{origin[:28]:<28}] {track.artist or '—'} — {track.title} "
                f"({format_seconds(track.duration_s)}){extra}"
            )
        print("\nConfirma con «ytm-dl sync accept <video_id>…» o «ytm-dl sync accept --all».")
        return 0
    finally:
        conn.close()


def cmd_sync_accept(args: argparse.Namespace) -> int:
    try:
        config = load_config().config
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    conn, _before, _after = initialize_database(db_path())
    try:
        suggestions = SuggestionRepository(conn)
        pending = suggestions.list_pending()
        if args.all:
            targets = pending
        else:
            wanted = set(args.video_ids)
            targets = [suggestion for suggestion in pending if suggestion.video_id in wanted]
            unknown = wanted - {suggestion.video_id for suggestion in targets}
            for video_id in sorted(unknown):
                print(f"aviso: no hay sugerencia pendiente para {video_id}", file=sys.stderr)
        if not targets:
            print("No hay sugerencias que aceptar.")
            return 0

        sources = {source.id: source for source in SourceRepository(conn).list_subscribed()}
        accepted = _accept(conn, targets, when=utcnow())
        print(f"{sum(len(ids) for ids in accepted.values())} sugerencias aceptadas.")
        if args.no_run:
            print("Quedan en cola: ejecuta «ytm-dl queue run» para descargarlas.")
            return 0
        return _run_sources(conn, config, sources, accepted)
    finally:
        conn.close()


def cmd_sync_dismiss(args: argparse.Namespace) -> int:
    conn, _before, _after = initialize_database(db_path())
    try:
        dismissed = SuggestionRepository(conn).dismiss(args.video_ids, when=utcnow())
        print(f"{dismissed} sugerencias descartadas (no volverán a proponerse).")
        return 0
    finally:
        conn.close()


__all__ = [
    "build_engine",
    "cmd_sync",
    "cmd_sync_accept",
    "cmd_sync_dismiss",
    "cmd_sync_entry",
    "cmd_sync_suggestions",
    "render_result",
    "result_payload",
    "source_options",
]
