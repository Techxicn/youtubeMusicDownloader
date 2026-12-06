"""Comandos de la cola (`queue run|status|retry|verify`) y su ejecución."""

from __future__ import annotations

import argparse
import signal
import sqlite3
import sys
import threading
from pathlib import Path
from typing import Any, Final

from ytm_dl.cli.observer import CLIObserver
from ytm_dl.config import Config, ConfigError, db_path, load_config, state_dir
from ytm_dl.core.locks import AlreadyRunningError, single_instance
from ytm_dl.core.playlists import copy_extra_by_root
from ytm_dl.core.queue import (
    QueueController,
    QueueRunner,
    QueueSummary,
    is_rate_limit_error,  # noqa: F401 - reexportado para las pruebas
)
from ytm_dl.core.space import estimate_required, free_bytes, has_room
from ytm_dl.db import SCHEMA_VERSION, initialize_database
from ytm_dl.db.repositories import TrackNotFoundError, TrackRepository
from ytm_dl.logging_setup import get_logger
from ytm_dl.models import Track, TrackStatus, utcnow

log = get_logger("cli.queue")

MAX_LINES: Final = 10


def format_bytes(size: int | None) -> str:
    if not size:
        return "0 B"
    if size >= 1024 * 1024 * 1024:
        return f"{size / (1024**3):.1f} GiB"
    if size >= 1024 * 1024:
        return f"{size / (1024**2):.1f} MiB"
    return f"{size / 1024:.0f} KiB"


def format_size(size: int | None) -> str:
    """Alias histórico de `format_bytes` (mismo formato legible)."""
    return format_bytes(size)


def format_duration(seconds: float) -> str:
    total = int(seconds)
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}h{minutes:02d}m"
    return f"{minutes}m{secs:02d}s"


def build_runner(
    db_file: Path,
    config: Config,
    *,
    source_id: int | None,
    audio_format: str | None,
    dest: Path | None,
    observer: CLIObserver,
    controller: QueueController,
    video_ids: tuple[str, ...] | None = None,
) -> QueueRunner:
    """Fábrica del ejecutor real (las pruebas la sustituyen)."""
    return QueueRunner(
        db_file,
        config,
        source_id=source_id,
        video_ids=video_ids,
        audio_format=audio_format,
        dest=dest,
        observer=observer,
        controller=controller,
    )


class _Signals:
    """Primer Ctrl+C: ordenado. Segundo: inmediato."""

    def __init__(self, controller: QueueController) -> None:
        self.controller = controller
        self._previous: dict[int, Any] = {}

    def __enter__(self) -> _Signals:
        if threading.current_thread() is not threading.main_thread():
            return self
        for signum in (signal.SIGINT, signal.SIGTERM):
            self._previous[signum] = signal.getsignal(signum)
            signal.signal(signum, self._handle)
        return self

    def __exit__(self, *exc: object) -> None:
        for signum, handler in self._previous.items():
            signal.signal(signum, handler)
        self._previous.clear()

    def _handle(self, signum: int, frame: Any) -> None:
        if self.controller.stop_requested:
            print(
                "\nSegundo Ctrl+C: cancelando ya (las pistas en curso vuelven a pendiente)…",
                file=sys.stderr,
            )
            self.controller.request_stop(
                immediate=True, reason="cancelado con doble Ctrl+C", by_user=True
            )
        else:
            print(
                "\nParando: no se toman más pistas; termina la descarga en curso. "
                "Pulsa Ctrl+C otra vez para cancelar de inmediato.",
                file=sys.stderr,
            )
            self.controller.request_stop(reason="interrumpido con Ctrl+C", by_user=True)


def print_summary(summary: QueueSummary, *, already_done: int, pending: int) -> None:
    print()
    print("Resumen")
    print(f"  descargadas:      {summary.done}")
    print(f"  ya existentes:    {already_done}")
    print(f"  errores:          {summary.errors}")
    if summary.retries_scheduled:
        print(f"  reintentos:       {summary.retries_scheduled} programados")
    if summary.recovered or summary.cleaned_temp:
        print(
            f"  recuperación:     {summary.recovered} pistas a medias · "
            f"{summary.cleaned_temp} temporales limpiados"
        )
    print(
        f"  tiempo:           {format_duration(summary.elapsed_s)}"
        f" · {summary.downloads_per_minute:.1f} descargas/min"
        f" · {format_bytes(summary.bytes_written)} escritos"
    )
    if pending and summary.interrupted:
        print(f"  pendientes:       {pending - summary.done - summary.errors} (siguen en la BD)")
    if summary.stopped_reason:
        print(f"  detenida:         {summary.stopped_reason}")
    if summary.error_details:
        print("  errores:")
        for video_id, title, message in summary.error_details[:MAX_LINES]:
            print(f"    - {video_id} · {title}: {message[:160]}")
        extra = len(summary.error_details) - MAX_LINES
        if extra > 0:
            print(f"    … y {extra} más (usa «queue status»)")
    if summary.unofficial:
        print("  fuentes no oficiales (revísalas):")
        for video_id, title in summary.unofficial[:MAX_LINES]:
            print(f"    - {video_id} · {title}")


def execute_queue(
    conn: sqlite3.Connection,
    config: Config,
    *,
    source_id: int | None = None,
    video_ids: tuple[str, ...] | None = None,
    audio_format: str | None = None,
    dest: Path | None = None,
    ignore_space: bool = False,
    controller: QueueController | None = None,
) -> int:
    """Ejecuta la cola para un ámbito y devuelve el código de salida."""
    repo = TrackRepository(conn)
    pending = repo.pending_count(source_id=source_id, video_ids=video_ids)
    already = repo.count_done(source_id=source_id)
    target_dir = Path(dest or config.music_dir)

    if pending == 0:
        print(f"No hay pistas pendientes. Ya descargadas: {already}.")
        return 0

    groups = repo.pending_roots(str(target_dir))
    free_by_root: dict[str, int] = {}
    copy_extra = copy_extra_by_root(conn, config)
    for root, count in groups:
        needed = estimate_required(conn, count) + copy_extra.get(str(Path(root)), 0)
        free = free_bytes(Path(root))
        free_by_root[root] = free
        if not ignore_space and not has_room(Path(root), needed):
            print(
                f"error: espacio insuficiente en {root}: libres {format_bytes(free)}, "
                f"necesarios ~{format_bytes(needed)} para {count} pistas. "
                "Libera espacio o usa --ignore-space.",
                file=sys.stderr,
            )
            return 1

    place = " · ".join(
        f"{'destino' if root == str(target_dir) else root}: "
        f"{format_bytes(free_by_root[root])} libres"
        for root, _ in groups
    )
    print(
        f"Cola: {pending} pendientes · {already} ya descargadas · "
        f"concurrencia {config.concurrency} · {place}",
        file=sys.stderr,
    )
    observer = CLIObserver(pending)
    controller = controller or QueueController()
    try:
        with single_instance(state_dir()), _Signals(controller):
            runner = build_runner(
                db_path(),
                config,
                source_id=source_id,
                audio_format=audio_format,
                dest=dest,
                observer=observer,
                controller=controller,
            )
            summary = runner.run()
    except AlreadyRunningError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    print_summary(summary, already_done=already, pending=pending)
    if summary.interrupted:
        return 130
    if summary.errors or summary.stopped_reason:
        return 1
    return 0


def config_with(
    config: Config, *, concurrency: int | None = None, dest: str | None = None
) -> Config:
    """Copia validada de la configuración con los ajustes de la CLI."""
    return Config(
        music_dir=Path(dest).expanduser() if dest else config.music_dir,
        filename_template=config.filename_template,
        concurrency=concurrency or config.concurrency,
        pause_min_s=config.pause_min_s,
        pause_max_s=config.pause_max_s,
        audio_format=config.audio_format,
        max_retries=config.max_retries,
    )


# --------------------------------------------------------------------------- #
# Comandos
# --------------------------------------------------------------------------- #
def cmd_queue_run(args: argparse.Namespace) -> int:
    try:
        config = load_config().config
        config = config_with(config, concurrency=args.concurrency)
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2 if "concurrency" in str(exc) else 1

    conn, _before, _after = initialize_database(db_path())
    try:
        return execute_queue(conn, config, ignore_space=args.ignore_space)
    finally:
        conn.close()


def status_payload(conn: sqlite3.Connection) -> dict[str, Any]:
    """Estado completo de la cola, listo para `--json` y para la GUI."""
    from ytm_dl.cli.sub_cmd import source_payload
    from ytm_dl.db.repositories import SourceRepository

    repo = TrackRepository(conn)
    counts = repo.count_by_status()
    now = utcnow()
    waiting = repo.waiting_retry(now, limit=MAX_LINES)
    errors = repo.list_by_status(TrackStatus.ERROR)
    sources = SourceRepository(conn).list_subscribed()
    return {
        "database": str(db_path()),
        "schema_version": SCHEMA_VERSION,
        "counts": {status.value: counts.get(status.value, 0) for status in TrackStatus},
        "total": sum(counts.values()),
        "pending_retries": [
            {
                "video_id": track.video_id,
                "title": track.title,
                "attempts": track.attempts,
                "next_attempt_at": track.next_attempt_at.isoformat()
                if track.next_attempt_at
                else None,
            }
            for track in waiting
        ],
        "errors": [
            {
                "video_id": track.video_id,
                "title": track.title,
                "kind": track.last_error_kind,
                "message": track.error_msg,
            }
            for track in errors
        ],
        "sources": [source_payload(conn, source) for source in sources],
    }


def cmd_queue_status(args: argparse.Namespace) -> int:
    conn, _before, _after = initialize_database(db_path())
    try:
        repo = TrackRepository(conn)
        counts = repo.count_by_status()
        now = utcnow()
        waiting = repo.waiting_retry(now, limit=MAX_LINES)
        errors = repo.list_by_status(TrackStatus.ERROR)
        total = sum(counts.values())

        if getattr(args, "json", False):
            import json

            print(json.dumps(status_payload(conn), ensure_ascii=False, indent=2))
            return 0

        print(f"Base de datos: {db_path()} (esquema v{SCHEMA_VERSION})")
        print(f"Pistas: {total}")
        for status in TrackStatus:
            print(f"  {status.value:<12} {counts.get(status.value, 0)}")
        if waiting:
            print("En espera de reintento:")
            for track in waiting:
                left = (track.next_attempt_at - now).total_seconds() if track.next_attempt_at else 0
                max_retries = _max_retries()
                print(
                    f"  - {track.video_id} · {track.title}: "
                    f"intento {track.attempts}/{max_retries} en {max(0, int(left))} s"
                )
        if errors:
            print("Últimos errores:")
            for track in errors[-MAX_LINES:]:
                print(f"  - {track.video_id} · {track.title}: {(track.error_msg or '')[:120]}")

        from ytm_dl.cli.sub_cmd import render_source_line
        from ytm_dl.db.repositories import SourceRepository

        subscribed = SourceRepository(conn).list_subscribed()
        if subscribed:
            print("Suscripciones:")
            for source in subscribed:
                print("  " + render_source_line(conn, source))
        return 0
    finally:
        conn.close()


def _max_retries() -> int:
    try:
        return load_config().config.max_retries
    except ConfigError:
        return 3


def cmd_queue_retry(args: argparse.Namespace) -> int:
    conn, _before, _after = initialize_database(db_path())
    try:
        repo = TrackRepository(conn)
        if args.all_errors:
            targets = [track.video_id for track in repo.list_by_status(TrackStatus.ERROR)]
        else:
            targets = list(args.video_ids)
        if not targets:
            print(
                "error: indica al menos un video_id o usa --all-errors",
                file=sys.stderr,
            )
            return 2

        requeued = 0
        for video_id in targets:
            try:
                repo.requeue(video_id, when=utcnow())
            except TrackNotFoundError:
                print(f"aviso: la pista {video_id} no existe", file=sys.stderr)
                continue
            requeued += 1
        print(f"{requeued} pistas devueltas a pendiente (reintentos reiniciados).")
        return 0 if requeued else 1
    finally:
        conn.close()


def cmd_queue_verify(args: argparse.Namespace) -> int:
    conn, _before, _after = initialize_database(db_path())
    try:
        repo = TrackRepository(conn)
        done = repo.list_by_status(TrackStatus.DONE)
        missing: list[Track] = []
        for track in done:
            if not track.file_path or not Path(track.file_path).exists():
                repo.requeue(track.video_id, when=utcnow())
                missing.append(track)
        print(f"Revisadas {len(done)} pistas descargadas.")
        if missing:
            print(f"{len(missing)} sin archivo → devueltas a pendiente:")
            for track in missing[:MAX_LINES]:
                print(f"  - {track.video_id} · {track.title} ({track.file_path or 'sin ruta'})")
            extra = len(missing) - MAX_LINES
            if extra > 0:
                print(f"  … y {extra} más")
            return 0
        print("Todas tienen su archivo.")
        return 0
    finally:
        conn.close()


__all__ = [
    "build_runner",
    "cmd_queue_retry",
    "cmd_queue_run",
    "cmd_queue_status",
    "cmd_queue_verify",
    "config_with",
    "execute_queue",
    "format_bytes",
    "format_duration",
    "format_size",
    "print_summary",
    "status_payload",
]
