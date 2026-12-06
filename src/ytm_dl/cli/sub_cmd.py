"""Comandos `ytm-dl sub`: suscripciones a playlists y álbumes."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from ytm_dl.cli.queue_cmd import config_with, execute_queue
from ytm_dl.cli.resolve_cmd import build_resolver
from ytm_dl.config import Config, ConfigError, db_path, load_config
from ytm_dl.core.errors import NetworkError, ResolveError, UnsupportedUrlError
from ytm_dl.core.subscriptions import (
    SubscriptionError,
    SubscriptionOptions,
    ensure_subscribable,
    subscribe,
)
from ytm_dl.core.urls import parse_url
from ytm_dl.db import initialize_database
from ytm_dl.db.repositories import SourceRepository, SuggestionRepository
from ytm_dl.models import Source, utcnow


def source_options(source: Source, config: Config) -> tuple[Config, SubscriptionOptions]:
    """Config efectiva y opciones de una suscripción (con aviso si están mal)."""
    try:
        options = SubscriptionOptions.from_json(source.options_json, target_dir=source.target_dir)
    except SubscriptionError as exc:
        print(
            f"aviso: las opciones guardadas de «{source.title or source.url}» no son válidas "
            f"({exc}); se usan las globales",
            file=sys.stderr,
        )
        options = SubscriptionOptions(format=config.audio_format)
    return options.apply(config), options


def _fmt_time(value: datetime | None) -> str:
    """Fecha en hora local (la base guarda UTC)."""
    return value.astimezone().strftime("%Y-%m-%d %H:%M") if value else "nunca"


def find_source(repo: SourceRepository, value: str) -> Source | None:
    """Busca por id numérico o por URL (también acepta el id externo)."""
    if value.isdigit():
        return repo.get(int(value))
    try:
        parsed = parse_url(value)
    except UnsupportedUrlError:
        return repo.get_by_url(value)
    return repo.get_by_url(parsed.url)


def source_payload(
    conn: Any, source: Source, *, suggestions: SuggestionRepository | None = None
) -> dict[str, Any]:
    """Datos de una suscripción para `--json` y para la GUI."""
    counts = SourceRepository(conn).count_tracks_by_status(source.id or 0)
    suggestions = suggestions or SuggestionRepository(conn)
    return {
        "id": source.id,
        "url": source.url,
        "title": source.title,
        "type": source.type.value,
        "subscribed": source.subscribed,
        "tracks": sum(counts.values()),
        "done": counts.get("done", 0),
        "pending": counts.get("pending", 0),
        "downloading": counts.get("downloading", 0),
        "error": counts.get("error", 0),
        "suggestions": suggestions.count_pending(source_id=source.id or 0),
        "last_checked_at": source.last_checked_at.isoformat() if source.last_checked_at else None,
        "last_checked_local": (
            source.last_checked_at.astimezone().strftime("%Y-%m-%d %H:%M")
            if source.last_checked_at
            else None
        ),
        "last_changed_at": source.last_changed_at.isoformat() if source.last_changed_at else None,
        "last_track_count": source.last_track_count,
        "last_check_error": source.last_check_error,
        "target_dir": source.target_dir,
        "options": json.loads(source.options_json or "{}"),
    }


def render_source_line(conn: Any, source: Source) -> str:
    data = source_payload(conn, source)
    state = "error" if data["last_check_error"] else "ok"
    suggestions = f" · {data['suggestions']} novedades" if data["suggestions"] else ""
    return (
        f"#{data['id']:<3} {str(data['title'] or '(sin título)')[:40]:<40} "
        f"[{data['type']:<8}] {data['tracks']:>3} pistas · {data['done']:>3} hechas · "
        f"{data['pending']:>3} pendientes · {data['error']} error{suggestions} · "
        f"revisada {_fmt_time(source.last_checked_at)} ({state})"
    )


def cmd_sub_add(args: argparse.Namespace) -> int:
    """Suscribe una playlist/álbum y fija la línea base."""
    try:
        config = load_config().config
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    try:
        parsed = parse_url(args.url)
    except UnsupportedUrlError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    try:
        ensure_subscribable(parsed)
    except SubscriptionError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    try:
        options = SubscriptionOptions(
            format=args.format or config.audio_format,
            template=args.template,
            target_dir=str(Path(args.dest).expanduser()) if args.dest else None,
            playlist_folder=getattr(args, "playlist_folder", None) or config.playlist_folder,
            playlist_numbering=(
                config.playlist_numbering
                if getattr(args, "playlist_numbering", None) is None
                else args.playlist_numbering
            ),
        )
    except SubscriptionError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    conn, _before, _after = initialize_database(db_path())
    try:
        resolver = build_resolver(config, limit=args.limit, enrich=True)
        try:
            result = resolver.resolve(parsed)
        except (NetworkError, ResolveError) as exc:
            print(f"error al resolver: {exc}", file=sys.stderr)
            return 1
        if result.incomplete:
            print(
                "error: la lista llegó incompleta "
                f"({len(result.tracks)} de {result.stats.expected} pistas); "
                "no se suscribe nada, inténtalo más tarde",
                file=sys.stderr,
            )
            return 1
        if not result.tracks:
            print("error: la lista no devolvió pistas", file=sys.stderr)
            return 1

        summary = subscribe(conn, parsed, result, options=options)
        print(
            f"✔ Suscrito a «{result.title or parsed.url}» "
            f"({result.source_type.value}) · {summary.tracks} pistas en la línea base"
        )
        print(
            f"  fuente #{summary.source_id} · formato {options.format}"
            + (f" · destino {options.target_dir}" if options.target_dir else "")
            + (f" · plantilla «{options.template}»" if options.template else "")
        )
        print("  Las pistas actuales no son novedades: usa «ytm-dl sync» para revisar cambios.")

        if args.download_now:
            print()
            return execute_queue(
                conn,
                options.apply(config_with(config, dest=options.target_dir)),
                source_id=summary.source_id,
                audio_format=options.format,
                dest=Path(options.target_dir) if options.target_dir else None,
                ignore_space=args.ignore_space,
            )
        return 0
    finally:
        conn.close()


def cmd_sub_list(args: argparse.Namespace) -> int:
    conn, _before, _after = initialize_database(db_path())
    try:
        repo = SourceRepository(conn)
        sources = repo.list_subscribed()
        if args.json:
            print(
                json.dumps(
                    {
                        "subscriptions": [source_payload(conn, source) for source in sources],
                        "count": len(sources),
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 0
        if not sources:
            print("No hay suscripciones. Añade una con «ytm-dl sub add <url>».")
            return 0
        print(f"Suscripciones ({len(sources)}):")
        for source in sources:
            print("  " + render_source_line(conn, source))
            if source.last_check_error:
                print(f"      último error: {source.last_check_error[:160]}")
        return 0
    finally:
        conn.close()


def cmd_sub_remove(args: argparse.Namespace) -> int:
    conn, _before, _after = initialize_database(db_path())
    try:
        repo = SourceRepository(conn)
        source = find_source(repo, args.target)
        if source is None:
            print(f"error: no existe la suscripción «{args.target}»", file=sys.stderr)
            return 2
        if not source.subscribed:
            print(f"aviso: «{source.title or source.url}» no estaba suscrita")
            return 0
        repo.set_subscription(source.id or 0, subscribed=False, when=utcnow())
        print(
            f"✔ Suscripción eliminada: «{source.title or source.url}» "
            f"({source.url})\n  No se borra ninguna pista ni archivo."
        )
        return 0
    finally:
        conn.close()


__all__ = [
    "cmd_sub_add",
    "cmd_sub_list",
    "cmd_sub_remove",
    "find_source",
    "render_source_line",
    "source_options",
    "source_payload",
]
