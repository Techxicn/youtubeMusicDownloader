"""Tareas en segundo plano: nada largo se ejecuta en el hilo de la interfaz.

Cada tarea recibe `progress(done, total)` y un `threading.Event` de cancelación
y devuelve su resultado por señal. La cola usa además su propio `QueueObserver`
(adaptado en `adapters.ObserverBridge`).
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, QRunnable, QThread, QThreadPool, Signal, Slot

from ytm_dl.config import Config, db_path, state_dir
from ytm_dl.core.clients import YTDLPFallback, YTMusicClient
from ytm_dl.core.cover import CoverFetcher
from ytm_dl.core.enqueue import EnqueueSummary, enqueue_selection
from ytm_dl.core.errors import ResolveCancelled
from ytm_dl.core.locks import AlreadyRunningError, single_instance
from ytm_dl.core.queue import QueueController, QueueRunner
from ytm_dl.core.resolver import Resolver, ResolveResult
from ytm_dl.core.subscriptions import SubscriptionOptions
from ytm_dl.core.sync import SyncEngine, SyncResult
from ytm_dl.core.urls import ParsedUrl, parse_url
from ytm_dl.db import connect
from ytm_dl.db.repositories import SourceRepository, SuggestionRepository, TrackRepository
from ytm_dl.gui.adapters import ObserverBridge
from ytm_dl.logging_setup import get_logger
from ytm_dl.models import Track, utcnow

log = get_logger("gui.workers")

ProgressFn = Callable[[int, int], None]


class TaskSignals(QObject):
    """Señales de una tarea (viven en el hilo de la interfaz)."""

    finished = Signal(object)
    failed = Signal(str)
    progress = Signal(int, int)
    cancelled = Signal()


class Task(QRunnable):
    """Ejecuta una función `fn(progress, cancel)` en el pool de hilos."""

    def __init__(self, fn: Callable[[ProgressFn, threading.Event], Any]) -> None:
        super().__init__()
        self.signals = TaskSignals()
        self._fn = fn
        self._cancel = threading.Event()
        self.setAutoDelete(True)

    def start(self) -> None:
        """Arranca en el pool; permite conectar señales antes de empezar."""
        QThreadPool.globalInstance().start(self)

    @property
    def cancel_event(self) -> threading.Event:
        return self._cancel

    def cancel(self) -> None:
        self._cancel.set()

    @Slot()
    def run(self) -> None:
        try:
            result = self._fn(self.signals.progress.emit, self._cancel)
        except ResolveCancelled:
            self.signals.cancelled.emit()
        except Exception as exc:  # la GUI muestra el mensaje, nunca revienta
            log.warning("Tarea fallida: %s", exc)
            self.signals.failed.emit(str(exc))
        else:
            self.signals.finished.emit(result)


def submit(fn: Callable[[ProgressFn, threading.Event], Any]) -> Task:
    task = Task(fn)
    task.start()
    return task


def read_local_cover(path: str) -> Callable[[ProgressFn, threading.Event], Any]:
    """Portada incrustada en un archivo ya descargado (sin red)."""

    def run(_progress: ProgressFn, _cancel: threading.Event) -> bytes | None:
        from ytm_dl.core.tagger import read_cover

        try:
            return read_cover(Path(path))
        except Exception:  # archivo movido o etiqueta corrupta: sin miniatura
            return None

    return run


# --------------------------------------------------------------------------- #
# Funciones que corren en los hilos
# --------------------------------------------------------------------------- #
def resolve_listing(url: str) -> Callable[[ProgressFn, threading.Event], Any]:
    """Fase 1: lista rápida (sin enriquecer) para pintar algo en 1–2 s."""

    def run(progress: ProgressFn, cancel: threading.Event) -> tuple[ParsedUrl, ResolveResult]:
        parsed = parse_url(url)
        resolver = Resolver(
            YTMusicClient(),
            fallback=YTDLPFallback(),
            enrich=False,
            cancel_event=cancel,
        )
        return parsed, resolver.resolve(parsed)

    return run


def enrich_listing(
    tracks: list[Track],
) -> Callable[[ProgressFn, threading.Event], Any]:
    """Fase 2: completa año, álbum, portada y contraparte ATV."""

    def run(progress: ProgressFn, cancel: threading.Event) -> list[Track]:
        resolver = Resolver(YTMusicClient(), fallback=YTDLPFallback(), enrich=True)
        resolver.enrich_many(tracks, progress=progress, cancel_event=cancel)
        return tracks

    return run


def fetch_cover(url: str) -> Callable[[ProgressFn, threading.Event], Any]:
    def run(_progress: ProgressFn, _cancel: threading.Event) -> bytes | None:
        return CoverFetcher().get(url)

    return run


def enqueue_task(
    parsed: ParsedUrl,
    result: ResolveResult,
    selected_ids: list[str],
    *,
    config: Config,
    subscribe_to: bool,
    options: SubscriptionOptions | None,
) -> Callable[[ProgressFn, threading.Event], Any]:
    def run(_progress: ProgressFn, _cancel: threading.Event) -> EnqueueSummary:
        conn = connect(db_path())
        try:
            return enqueue_selection(
                conn,
                parsed,
                result,
                selected_ids,
                config=config,
                subscribe_to=subscribe_to,
                options=options,
                when=utcnow(),
            )
        finally:
            conn.close()

    return run


def sync_task(
    source_ids: list[int] | None,
) -> Callable[[ProgressFn, threading.Event], Any]:
    """Revisa las suscripciones una a una, informando del avance por fuente."""

    def run(progress: ProgressFn, cancel: threading.Event) -> list[SyncResult]:
        conn = connect(db_path())
        try:
            engine = SyncEngine(conn, YTMusicClient())
            sources = SourceRepository(conn).list_subscribed()
            if source_ids is not None:
                wanted = set(source_ids)
                sources = [source for source in sources if source.id in wanted]
            results: list[SyncResult] = []
            total = len(sources)
            for index, source in enumerate(sources, start=1):
                if cancel.is_set():
                    break
                progress(index - 1, total)
                results.append(engine.check(source))
                progress(index, total)
            return results
        finally:
            conn.close()

    return run


def doctor_task() -> Callable[[ProgressFn, threading.Event], Any]:
    from ytm_dl.cli.doctor import collect_checks
    from ytm_dl.config import load_config

    def run(_progress: ProgressFn, cancel: threading.Event) -> list[Any]:
        loaded = load_config()
        checks = collect_checks(config=loaded.config, database=db_path())
        return checks

    return run


def suggestions_task(source_id: int | None = None) -> Callable[[ProgressFn, threading.Event], Any]:
    """Sugerencias pendientes con los datos de su pista y de su fuente."""

    def run(_progress: ProgressFn, _cancel: threading.Event) -> list[dict[str, Any]]:
        conn = connect(db_path())
        try:
            sources = {s.id: s for s in SourceRepository(conn).list_subscribed()}
            tracks = TrackRepository(conn)
            rows: list[dict[str, Any]] = []
            for suggestion in SuggestionRepository(conn).list_pending(source_id=source_id):
                track = tracks.get(suggestion.video_id)
                if track is None:
                    continue
                source = sources.get(suggestion.source_id)
                rows.append(
                    {
                        "video_id": track.video_id,
                        "artist": track.artist,
                        "title": track.title,
                        "album": track.album,
                        "year": track.year,
                        "duration_s": track.duration_s,
                        "note": suggestion.note,
                        "kind": suggestion.kind.value,
                        "source_id": suggestion.source_id,
                        "source": source.title if source else "",
                    }
                )
            return rows
        finally:
            conn.close()

    return run


def accept_suggestions_task(video_ids: list[str]) -> Callable[[ProgressFn, threading.Event], Any]:
    def run(_progress: ProgressFn, _cancel: threading.Event) -> int:
        conn = connect(db_path())
        try:
            repo = SuggestionRepository(conn)
            tracks = TrackRepository(conn)
            accepted = 0
            now = utcnow()
            for video_id in video_ids:
                if repo.accept([video_id], when=now):
                    tracks.requeue(video_id, reset_attempts=True, when=now)
                    accepted += 1
            return accepted
        finally:
            conn.close()

    return run


def dismiss_suggestions_task(video_ids: list[str]) -> Callable[[ProgressFn, threading.Event], Any]:
    def run(_progress: ProgressFn, _cancel: threading.Event) -> int:
        conn = connect(db_path())
        try:
            return SuggestionRepository(conn).dismiss(video_ids, when=utcnow())
        finally:
            conn.close()

    return run


def remove_source_task(source_id: int) -> Callable[[ProgressFn, threading.Event], Any]:
    def run(_progress: ProgressFn, _cancel: threading.Event) -> None:
        conn = connect(db_path())
        try:
            SourceRepository(conn).set_subscription(source_id, subscribed=False, when=utcnow())
        finally:
            conn.close()

    return run


def save_source_options_task(
    source_id: int, options: SubscriptionOptions
) -> Callable[[ProgressFn, threading.Event], Any]:
    def run(_progress: ProgressFn, _cancel: threading.Event) -> None:
        conn = connect(db_path())
        try:
            SourceRepository(conn).set_subscription(
                source_id,
                subscribed=True,
                target_dir=options.target_dir,
                options_json=options.to_json(),
                when=utcnow(),
            )
        finally:
            conn.close()

    return run


# --------------------------------------------------------------------------- #
# Cola
# --------------------------------------------------------------------------- #
class QueueWorker(QThread):
    """Ejecuta `QueueRunner` en su propio hilo y toma el bloqueo de instancia."""

    summary_ready = Signal(object)
    failed = Signal(str)
    started_running = Signal()

    def __init__(
        self,
        config: Config,
        *,
        observer: ObserverBridge,
        controller: QueueController,
        source_id: int | None = None,
        video_ids: tuple[str, ...] | None = None,
    ) -> None:
        super().__init__()
        self.config = config
        self.observer = observer
        self.controller = controller
        self.source_id = source_id
        self.video_ids = video_ids
        self._runner: QueueRunner | None = None

    def run(self) -> None:  # pragma: no cover - se ejercita con la GUI real
        try:
            with single_instance(state_dir()):
                self._runner = QueueRunner(
                    db_path(),
                    self.config,
                    source_id=self.source_id,
                    video_ids=self.video_ids,
                    observer=self.observer,
                    controller=self.controller,
                )
                self.started_running.emit()
                summary = self._runner.run()
                self.summary_ready.emit(summary)
        except AlreadyRunningError as exc:
            log.warning("Otra instancia tiene la cola: %s", exc)
            self.failed.emit(str(exc))
        except Exception as exc:  # pragma: no cover - red de seguridad
            log.exception("La cola falló en la GUI")
            self.failed.emit(str(exc))


__all__ = [
    "QueueWorker",
    "Task",
    "TaskSignals",
    "accept_suggestions_task",
    "dismiss_suggestions_task",
    "doctor_task",
    "enqueue_task",
    "enrich_listing",
    "fetch_cover",
    "remove_source_task",
    "resolve_listing",
    "save_source_options_task",
    "submit",
    "suggestions_task",
    "sync_task",
]
