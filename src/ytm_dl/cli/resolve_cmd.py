"""Comando `ytm-dl resolve`: resuelve un enlace y muestra/guarda las pistas."""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from typing import Any, Final, TextIO

from ytm_dl.config import Config, ConfigError, db_path, load_config
from ytm_dl.core.clients import YTDLPFallback, YTMusicClient
from ytm_dl.core.errors import NetworkError, ResolveError, UnsupportedUrlError
from ytm_dl.core.persist import SaveSummary, save_resolution
from ytm_dl.core.resolver import DEFAULT_RADIO_LIMIT, Resolver, ResolveResult
from ytm_dl.core.urls import parse_url
from ytm_dl.db import initialize_database
from ytm_dl.logging_setup import get_logger
from ytm_dl.models import Track

log = get_logger("cli.resolve")

MAX_SKIPPED_SHOWN: Final = 10
COLUMNS: Final = (("Nº", 4), ("Artista", 24), ("Título", 34), ("Álbum", 26), ("Año", 5), ("Dur", 6))


class ProgressPrinter:
    """Contador de progreso en `stderr` (no ensucia `stdout`)."""

    def __init__(self, stream: TextIO | None = None, every: int = 10) -> None:
        self.stream = stream if stream is not None else sys.stderr
        self.every = max(1, every)
        self._tty = bool(getattr(self.stream, "isatty", lambda: False)())

    def __call__(self, done: int, total: int) -> None:
        if total <= 1:
            return
        if self._tty:
            self.stream.write(f"\rResolviendo {done}/{total} ({done * 100 // total}%)")
            if done == total:
                self.stream.write("\n")
        elif done % self.every == 0 or done == total:
            self.stream.write(f"resueltas {done}/{total}\n")
        self.stream.flush()


def format_duration(seconds: int | None) -> str:
    if not seconds:
        return "--:--"
    minutes, rest = divmod(int(seconds), 60)
    return f"{minutes}:{rest:02d}"


def _clip(value: str | None, width: int) -> str:
    text = value or ""
    if len(text) <= width:
        return text
    return text[: width - 1] + "…"


def render_table(tracks: list[Track]) -> list[str]:
    """Tabla legible: nº, artista, título, álbum, año y duración mm:ss."""
    header = "  ".join(
        ["Nº".rjust(COLUMNS[0][1])]
        + [title.ljust(width) for title, width in COLUMNS[1:-1]]
        + ["Dur".rjust(COLUMNS[-1][1])]
    )
    lines = [header, "-" * len(header)]
    for index, track in enumerate(tracks, start=1):
        lines.append(
            "  ".join(
                [
                    str(index).rjust(COLUMNS[0][1]),
                    _clip(track.artist, COLUMNS[1][1]).ljust(COLUMNS[1][1]),
                    _clip(track.title, COLUMNS[2][1]).ljust(COLUMNS[2][1]),
                    _clip(track.album, COLUMNS[3][1]).ljust(COLUMNS[3][1]),
                    (str(track.year) if track.year else "—").rjust(COLUMNS[4][1]),
                    format_duration(track.duration_s).rjust(COLUMNS[5][1]),
                ]
            )
        )
    return lines


def render_summary(result: ResolveResult, saved: SaveSummary | None) -> list[str]:
    stats = result.stats
    count = len(result.tracks)
    total = (
        f"Total: {count} {'pista' if count == 1 else 'pistas'}"
        f" · {len(result.skipped)} omitidas"
        f" · {result.missing_year} sin año"
        f" · {result.missing_album} sin álbum"
        f" · {stats.elapsed_s:.1f} s"
    )
    lines = [total]
    if stats.expected is not None:
        lines.append(f"La lista declara {stats.expected} pistas.")
    lines.append(
        f"Consultas: {stats.album_lookups} de álbum ({stats.album_cache_hits} desde caché)"
        f" · {stats.fallback_lookups} con yt-dlp · {stats.retries} reintentos"
    )
    if stats.enrich_failures:
        lines.append(
            f"Sin enriquecer: {stats.enrich_failures} pistas (álbum no disponible; "
            "se intentó una vez más y se siguió)."
        )
    if stats.truncated:
        lines.append(f"Recortadas {stats.truncated} pistas por --limit.")
    if result.skipped:
        lines.append("Omitidas:")
        for skipped in result.skipped[:MAX_SKIPPED_SHOWN]:
            label = skipped.title or "(sin título)"
            lines.append(f"  - {skipped.position}. {label}: {skipped.reason}")
        if len(result.skipped) > MAX_SKIPPED_SHOWN:
            lines.append(f"  … y {len(result.skipped) - MAX_SKIPPED_SHOWN} más (ver el log)")
    if saved is not None:
        lines.append(
            f"Guardado: {saved.inserted} nuevas, {saved.updated} actualizadas"
            f" ({saved.done_untouched} ya descargadas se dejaron intactas),"
            f" {saved.linked} vínculos."
        )
    return lines


def _track_payload(track: Track) -> dict[str, Any]:
    return {
        "video_id": track.video_id,
        "title": track.title,
        "artist": track.artist,
        "album": track.album,
        "album_artist": track.album_artist,
        "album_id": track.album_id,
        "year": track.year,
        "duration_s": track.duration_s,
        "track_number": track.track_number,
        "cover_url": track.cover_url,
        "video_type": track.video_type,
        "counterpart_video_id": track.counterpart_video_id,
    }


def json_payload(result: ResolveResult, saved: SaveSummary | None) -> dict[str, Any]:
    """Datos puros para la futura GUI (solo JSON por stdout)."""
    return {
        "source": {
            "url": result.source_url,
            "type": result.source_type.value,
            "title": result.title,
        },
        "tracks": [_track_payload(track) for track in result.tracks],
        "skipped": [asdict(skipped) for skipped in result.skipped],
        "stats": asdict(result.stats),
        "saved": asdict(saved) if saved is not None else None,
    }


def build_resolver(config: Config, *, limit: int, enrich: bool, progress: Any = None) -> Resolver:
    """Fábrica del resolutor real (las pruebas la sustituyen)."""
    return Resolver(
        YTMusicClient(),
        fallback=YTDLPFallback(),
        config=config,
        limit=limit,
        enrich=enrich,
        progress=progress,
    )


def _save(result: ResolveResult) -> SaveSummary:
    conn, _before, _after = initialize_database(db_path())
    try:
        return save_resolution(conn, result)
    finally:
        conn.close()


def cmd_resolve(args: argparse.Namespace) -> int:
    """Resuelve el enlace y devuelve el código de salida de la CLI."""
    try:
        parsed = parse_url(args.url)
    except UnsupportedUrlError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    try:
        config = load_config().config
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    progress = None if args.json else ProgressPrinter()
    resolver = build_resolver(
        config, limit=args.limit, enrich=not args.no_enrich, progress=progress
    )
    try:
        result = resolver.resolve(parsed)
    except NetworkError as exc:
        print(f"error de red: {exc}", file=sys.stderr)
        return 1
    except ResolveError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    saved: SaveSummary | None = None
    if args.save:
        try:
            saved = _save(result)
        except Exception as exc:  # sqlite3.Error, OSError…
            print(f"error: no se pudo guardar en la base de datos: {exc}", file=sys.stderr)
            return 1

    if args.json:
        print(json.dumps(json_payload(result, saved), ensure_ascii=False, indent=2))
        return 0

    size = len(result.tracks)
    label = result.title or parsed.type.value
    print(f"Fuente: {label} [{parsed.type.value}] · {parsed.url}")
    print()
    for line in render_table(result.tracks):
        print(line)
    print()
    for line in render_summary(result, saved):
        print(line)
    log.debug("Resolución completada: %d pistas (%d omitidas)", size, len(result.skipped))
    return 0


def positive_int(value: str) -> int:
    """Validador de `--limit` (entero > 0) para argparse."""
    try:
        number = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"«{value}» no es un número entero") from exc
    if number < 1:
        raise argparse.ArgumentTypeError("debe ser mayor que 0")
    return number


__all__ = [
    "DEFAULT_RADIO_LIMIT",
    "ProgressPrinter",
    "build_resolver",
    "cmd_resolve",
    "format_duration",
    "json_payload",
    "positive_int",
    "render_summary",
    "render_table",
]
