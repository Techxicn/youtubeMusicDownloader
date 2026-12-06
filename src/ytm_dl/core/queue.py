"""Cola persistente: concurrencia, reintentos, enfriamiento y recuperación.

Diseño (fase 4):

* Cada trabajador tiene **su propia conexión** SQLite y reclama pistas con una
  única sentencia atómica (`UPDATE … RETURNING`): dos hilos nunca repiten pista.
* Un fallo transitorio devuelve la pista a `pending` con `next_attempt_at`
  creciente; uno permanente la deja en `error`. Al agotar `max_retries`, error.
* Limitador de ritmo **global**, enfriamiento global ante señales de límite
  (429, «sign in to confirm»…) y cortacircuitos tras N fallos transitorios.
* El núcleo no importa `cli/` ni `gui/`: todo se comunica por `QueueObserver`.
"""

from __future__ import annotations

import random
import sqlite3
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Final

from ytm_dl.config import Config
from ytm_dl.core.download import DownloadService
from ytm_dl.core.downloader import cleanup_tmp
from ytm_dl.core.errors import (
    DownloadCancelled,
    NetworkError,
    PermanentDownloadError,
    TaggerError,
    TransientDownloadError,
)
from ytm_dl.core.jobs import known_roots, resolve_job_options
from ytm_dl.core.space import MIN_FREE_BYTES, SpaceGuard
from ytm_dl.db.connection import connect
from ytm_dl.db.repositories import TrackRepository
from ytm_dl.logging_setup import get_logger
from ytm_dl.models import Track, utcnow

log = get_logger("core.queue")

# ---- constantes de la cola (único lugar donde se ajustan) -------------------
RETRY_BASE_S: Final = 30.0
RETRY_MAX_S: Final = 3600.0
COOLDOWN_STEPS_S: Final = (30.0, 60.0, 120.0, 240.0, 480.0, 600.0)
COOLDOWN_SUCCESS_THRESHOLD: Final = 3
CIRCUIT_BREAKER_THRESHOLD: Final = 5
GRACEFUL_TIMEOUT_S: Final = 60.0
IMMEDIATE_JOIN_TIMEOUT_S: Final = 5.0
ERROR_MESSAGE_LIMIT: Final = 500

CIRCUIT_BREAKER_MESSAGE: Final = (
    "posible bloqueo temporal de YouTube; la cola se detiene. "
    "Las pistas pendientes no han consumido reintentos: vuelve a intentarlo más tarde."
)
SPACE_MESSAGE: Final = "espacio libre insuficiente en el directorio de música"

# Señales de límite/bloqueo temporal. Ojo: «sign in to confirm your age» es un
# bloqueo por edad (permanente), no un límite de peticiones; por eso se exige la
# frase completa del muro anti-bot.
RATE_LIMIT_MARKERS: Final = (
    "429",
    "too many requests",
    "rate limit",
    "rate-limit",
    "confirm you're not a bot",
    "confirm you’re not a bot",
    "unusual traffic",
    "try again later",
    "quota",
)


class StopRequested(Exception):
    """Se pidió parar la cola (interna: termina el bucle del trabajador)."""


def is_rate_limit_error(message: str) -> bool:
    text = message.lower()
    return any(marker in text for marker in RATE_LIMIT_MARKERS)


# --------------------------------------------------------------------------- #
# Observador
# --------------------------------------------------------------------------- #
class QueueObserver:
    """Interfaz de eventos hacia CLI/GUI. Todos los métodos son opcionales."""

    def on_queue_state(self, state: str) -> None:
        """`running`, `paused`, `cooldown`, `stopped`."""

    def on_track_started(self, track: Track) -> None:
        pass

    def on_track_progress(self, video_id: str, percent: float | None, speed: str | None) -> None:
        pass

    def on_track_done(self, track: Track, outcome: Any) -> None:
        pass

    def on_track_error(self, track: Track, message: str, kind: str) -> None:
        pass

    def on_cooldown(self, seconds_left: float, reason: str) -> None:
        pass


class NullObserver(QueueObserver):
    """Observador vacío (por defecto)."""


# --------------------------------------------------------------------------- #
# Control (pausa / parada)
# --------------------------------------------------------------------------- #
class QueueController:
    """Control thread-safe: `pause()`, `resume()`, `stop()`."""

    def __init__(self) -> None:
        self._stop = threading.Event()
        self._immediate = threading.Event()
        self._paused = threading.Event()
        self._cond = threading.Condition()
        self._reason: str | None = None
        self._user_interrupt = False

    # -- estado
    @property
    def stop_requested(self) -> bool:
        return self._stop.is_set()

    @property
    def immediate_stop(self) -> bool:
        return self._immediate.is_set()

    @property
    def paused(self) -> bool:
        return self._paused.is_set()

    @property
    def stop_reason(self) -> str | None:
        return self._reason

    @property
    def user_interrupt(self) -> bool:
        """Parada pedida por el usuario (Ctrl+C/SIGTERM), no por un cortacircuitos."""
        return self._user_interrupt

    @property
    def cancel_event(self) -> threading.Event:
        """Se activa en parada inmediata (lo consultan las descargas)."""
        return self._immediate

    # -- acciones
    def request_stop(
        self,
        *,
        immediate: bool = False,
        reason: str | None = None,
        by_user: bool = False,
    ) -> None:
        with self._cond:
            if reason and self._reason is None:
                self._reason = reason
            if by_user:
                self._user_interrupt = True
            self._stop.set()
            if immediate:
                self._immediate.set()
                self._paused.clear()
            self._cond.notify_all()

    def pause(self) -> None:
        self._paused.set()

    def resume(self) -> None:
        with self._cond:
            self._paused.clear()
            self._cond.notify_all()

    def checkpoint(self) -> None:
        """Bloquea mientras está en pausa y lanza `StopRequested` si hay parada."""
        with self._cond:
            while self._paused.is_set() and not self._stop.is_set():
                self._cond.wait(timeout=0.1)
        if self._stop.is_set():
            raise StopRequested


# --------------------------------------------------------------------------- #
# Ritmo y enfriamiento
# --------------------------------------------------------------------------- #
class RateLimiter:
    """Intervalo mínimo **global** entre inicios de descarga."""

    def __init__(
        self,
        pause_min_s: float,
        pause_max_s: float,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        rng: Callable[[float, float], float] = random.uniform,
    ) -> None:
        self.min_s = max(0.0, float(pause_min_s))
        self.max_s = max(self.min_s, float(pause_max_s))
        self._clock = clock
        self._sleep = sleep
        self._rng = rng
        self._lock = threading.Lock()
        self._next_allowed = 0.0

    def wait(self) -> float:
        with self._lock:
            now = self._clock()
            start = max(now, self._next_allowed)
            self._next_allowed = start + self._rng(self.min_s, self.max_s)
        delay = start - now
        if delay > 0:
            self._sleep(delay)
        return max(0.0, delay)


class CooldownGate:
    """Enfriamiento global + concurrencia 1 temporal tras un límite de peticiones."""

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        steps: tuple[float, ...] = COOLDOWN_STEPS_S,
        success_threshold: int = COOLDOWN_SUCCESS_THRESHOLD,
        on_cooldown: Callable[[float, str], None] | None = None,
    ) -> None:
        self.steps = steps
        self.success_threshold = max(1, success_threshold)
        self._clock = clock
        self._sleep = sleep
        self._on_cooldown = on_cooldown
        self._lock = threading.Lock()
        self._slot_lock = threading.Lock()
        self._until = 0.0
        self._level = 0
        self._throttled = False
        self._successes = 0

    @property
    def throttled(self) -> bool:
        return self._throttled

    @property
    def cooldown_remaining(self) -> float:
        return max(0.0, self._until - self._clock())

    def trigger(self, reason: str) -> float:
        """Activa el enfriamiento y devuelve la espera aplicada."""
        with self._lock:
            delay = self.steps[min(self._level, len(self.steps) - 1)]
            self._level += 1
            self._until = max(self._until, self._clock() + delay)
            self._throttled = True
            self._successes = 0
        log.warning("Enfriamiento global %.0f s por posible límite: %s", delay, reason)
        if self._on_cooldown is not None:
            self._on_cooldown(delay, reason)
        return delay

    def wait(self, controller: QueueController) -> None:
        """Espera (interrumpible) mientras dure el enfriamiento."""
        while True:
            controller.checkpoint()
            remaining = self.cooldown_remaining
            if remaining <= 0:
                return
            self._sleep(min(remaining, 0.5))

    @contextmanager
    def slot(self) -> Iterator[None]:
        """Mientras está enfriada, solo un trabajador ejecuta a la vez."""
        if self._throttled:
            self._slot_lock.acquire()
            try:
                yield
            finally:
                self._slot_lock.release()
        else:
            yield

    def record_success(self) -> None:
        with self._lock:
            if not self._throttled:
                return
            self._successes += 1
            if self._successes >= self.success_threshold:
                self._throttled = False
                self._level = 0
                self._successes = 0
                log.info("Enfriamiento superado: se restablece la concurrencia")


# --------------------------------------------------------------------------- #
# Resultado
# --------------------------------------------------------------------------- #
@dataclass
class QueueSummary:
    attempted: int = 0
    done: int = 0
    errors: int = 0
    retries_scheduled: int = 0
    recovered: int = 0
    cleaned_temp: int = 0
    bytes_written: int = 0
    elapsed_s: float = 0.0
    stopped_reason: str | None = None
    interrupted: bool = False
    error_details: list[tuple[str, str, str]] = field(default_factory=list)
    unofficial: list[tuple[str, str]] = field(default_factory=list)

    @property
    def downloads_per_minute(self) -> float:
        if self.elapsed_s <= 0:
            return 0.0
        return self.done / (self.elapsed_s / 60)


@dataclass(frozen=True)
class RecoveryReport:
    recovered: int
    cleaned: int


def recover(conn: sqlite3.Connection, music_dir: Path, when: datetime) -> RecoveryReport:
    """Devuelve a `pending` lo que quedó `downloading` y limpia temporales."""
    recovered = TrackRepository(conn).recover_downloading(when)
    cleaned = cleanup_tmp(Path(music_dir))
    return RecoveryReport(recovered=recovered, cleaned=cleaned)


# --------------------------------------------------------------------------- #
# Ejecutor
# --------------------------------------------------------------------------- #
class QueueRunner:
    """Procesa las pistas pendientes con N trabajadores."""

    def __init__(
        self,
        db_path: Path,
        config: Config,
        *,
        source_id: int | None = None,
        video_ids: Sequence[str] | None = None,
        audio_format: str | None = None,
        dest: Path | None = None,
        observer: QueueObserver | None = None,
        controller: QueueController | None = None,
        service_factory: Callable[[sqlite3.Connection], Any] | None = None,
        clock: Callable[[], datetime] = utcnow,
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        rng: Callable[[float, float], float] = random.uniform,
        rate_limiter: RateLimiter | None = None,
        gate: CooldownGate | None = None,
        breaker_threshold: int = CIRCUIT_BREAKER_THRESHOLD,
        space_guard: SpaceGuard | None = None,
        graceful_timeout_s: float = GRACEFUL_TIMEOUT_S,
        recover_on_start: bool = True,
    ) -> None:
        self.db_path = Path(db_path)
        self.config = config
        self.source_id = source_id
        self.video_ids = tuple(video_ids) if video_ids is not None else None
        self.audio_format = audio_format
        self.dest = dest
        self.observer = observer or NullObserver()
        self.controller = controller or QueueController()
        self.concurrency = max(1, min(3, int(config.concurrency)))
        self._service_factory = service_factory
        self._clock = clock
        self._monotonic = monotonic
        self._sleep = sleep
        self._rng = rng
        self._graceful_timeout = graceful_timeout_s
        self._recover_on_start = recover_on_start
        self.rate_limiter = rate_limiter or RateLimiter(
            config.pause_min_s,
            config.pause_max_s,
            clock=monotonic,
            sleep=sleep,
            rng=rng,
        )
        self.gate = gate or CooldownGate(
            clock=monotonic,
            sleep=sleep,
            on_cooldown=self._on_cooldown,
        )
        self.space = space_guard or SpaceGuard(Path(dest or config.music_dir))
        self._space_guards: dict[Path, SpaceGuard] = {Path(dest or config.music_dir): self.space}
        self.breaker_threshold = max(1, breaker_threshold)
        self.summary = QueueSummary()
        self._lock = threading.Lock()
        self._consecutive_transient = 0
        self._covers: Any = None

    # ------------------------------------------------------------------ API
    def run(self) -> QueueSummary:
        started = self._monotonic()
        if self._recover_on_start:
            self._recover_if_needed()
        self.observer.on_queue_state("running")

        threads = [
            threading.Thread(target=self._worker, name=f"ytm-dl-{index}", daemon=True)
            for index in range(self.concurrency)
        ]
        for thread in threads:
            thread.start()
        self._wait_for_threads(threads)

        # Red de seguridad: si no queda ningún trabajador vivo, ninguna pista
        # puede seguir legítimamente en `downloading`.
        if not any(thread.is_alive() for thread in threads):
            self._requeue_leftovers()

        self.summary.elapsed_s = round(self._monotonic() - started, 2)
        self.summary.interrupted = self.controller.user_interrupt
        self.summary.stopped_reason = self.controller.stop_reason
        self.observer.on_queue_state("stopped")
        return self.summary

    # ---------------------------------------------------------- recuperación
    def _recover_if_needed(self) -> None:
        conn = connect(self.db_path)
        try:
            roots = known_roots(conn, self.config)
            for root in roots:
                report = recover(conn, root, self._clock())
                self.summary.recovered += report.recovered
                self.summary.cleaned_temp += report.cleaned
        finally:
            conn.close()
        if self.summary.recovered:
            log.info("Recuperadas %d pistas que quedaron a medias", self.summary.recovered)

    def _requeue_leftovers(self) -> None:
        conn = connect(self.db_path)
        try:
            TrackRepository(conn).recover_downloading(self._clock())
            for root in known_roots(conn, self.config):
                cleanup_tmp(root)
        finally:
            conn.close()

    # --------------------------------------------------------------- workers
    def _worker(self) -> None:
        conn = connect(self.db_path)
        repo = TrackRepository(conn)
        service = self._build_service(conn)
        try:
            while True:
                self.controller.checkpoint()
                self.gate.wait(self.controller)
                with self.gate.slot():
                    self.rate_limiter.wait()
                    if self.controller.stop_requested:
                        break
                    track = repo.claim_next(
                        self._clock(), source_id=self.source_id, video_ids=self.video_ids
                    )
                    if track is None:
                        break
                    # El espacio se evalúa sobre la raíz **efectiva** de esta pista.
                    job = resolve_job_options(conn, track, self.config)
                    if not self._space_ok(job.dest_root):
                        repo.requeue(track.video_id, when=self._clock())
                        break
                    self._process(service, repo, track)
        except StopRequested:
            return
        except Exception as exc:  # pragma: no cover - nunca debe tumbar la cola
            log.exception("Fallo inesperado en un trabajador")
            self.controller.request_stop(reason=f"error interno: {exc}")
        finally:
            conn.close()

    def _build_service(self, conn: sqlite3.Connection) -> Any:
        if self._service_factory is not None:
            return self._service_factory(conn)
        return DownloadService(conn, self.config, covers=self._shared_covers())

    def _shared_covers(self) -> Any:
        if self._covers is None:
            from ytm_dl.core.cover import CoverFetcher

            self._covers = CoverFetcher()
        return self._covers

    def _space_ok(self, root: Path | None = None) -> bool:
        guard = self.space
        if root is not None:
            guard = self._space_guards.get(root)
            if guard is None:
                guard = SpaceGuard(root)
                self._space_guards[root] = guard
        if guard.ok():
            return True
        self.controller.request_stop(reason=SPACE_MESSAGE)
        log.error("Se detiene la cola: %s", SPACE_MESSAGE)
        return False

    # ------------------------------------------------------------ una pista
    def _process(self, service: Any, repo: TrackRepository, track: Track) -> None:
        with self._lock:
            self.summary.attempted += 1
        self.observer.on_track_started(track)
        try:
            outcome = service.process_track(
                track,
                audio_format=self.audio_format,
                dest=self.dest,
                progress=lambda percent, speed, vid=track.video_id: self.observer.on_track_progress(
                    vid, percent, speed
                ),
                cancel_event=self.controller.cancel_event,
            )
        except DownloadCancelled:
            repo.requeue(track.video_id, reset_attempts=False, when=self._clock())
            self.controller.request_stop(reason="cancelado por el usuario")
            raise StopRequested from None
        except (PermanentDownloadError, TaggerError) as exc:
            self._register_failure(repo, track, exc, kind="permanent")
        except (TransientDownloadError, NetworkError, OSError) as exc:
            self._register_failure(repo, track, exc, kind="transient")
        except Exception as exc:
            log.warning("Error inesperado en %s: %s", track.video_id, exc)
            self._register_failure(repo, track, exc, kind="transient")
        else:
            self._register_success(track, outcome)

    def _register_success(self, track: Track, outcome: Any) -> None:
        target = getattr(outcome, "target", None)
        with self._lock:
            self.summary.done += 1
            self.summary.bytes_written += int(getattr(outcome, "size_bytes", 0) or 0)
            self._consecutive_transient = 0
            # Con contraparte ATV el audio sí es el oficial: solo se avisa de
            # OMV sin contraparte y de UGC.
            if target is not None and target.note and not target.used_counterpart:
                self.summary.unofficial.append((track.video_id, track.title))
        self.gate.record_success()
        self.observer.on_track_done(track, outcome)

    def _register_failure(
        self, repo: TrackRepository, track: Track, exc: Exception, *, kind: str
    ) -> None:
        message = f"{type(exc).__name__}: {exc}"[:ERROR_MESSAGE_LIMIT]
        now = self._clock()

        if kind == "transient":
            if is_rate_limit_error(str(exc)):
                self.gate.trigger(str(exc)[:200])
            attempts = track.attempts + 1
            with self._lock:
                self._consecutive_transient += 1
                consecutive = self._consecutive_transient
            if attempts > self.config.max_retries:
                repo.mark_error(track.video_id, kind="transient", message=message, when=now)
                with self._lock:
                    self.summary.errors += 1
                    self.summary.error_details.append((track.video_id, track.title, message))
                self.observer.on_track_error(track, message, "transient")
                log.warning("Sin reintentos para %s: %s", track.video_id, message)
            else:
                delay = min(RETRY_MAX_S, RETRY_BASE_S * 2 ** (attempts - 1))
                delay += self._rng(0.0, delay * 0.2)
                repo.schedule_retry(
                    track.video_id,
                    kind="transient",
                    message=message,
                    next_attempt_at=now + timedelta(seconds=delay),
                    when=now,
                )
                with self._lock:
                    self.summary.retries_scheduled += 1
                self.observer.on_track_error(track, message, "transient")
                log.info(
                    "Reintento %d/%d de %s en %.0f s: %s",
                    attempts,
                    self.config.max_retries,
                    track.video_id,
                    delay,
                    message,
                )
            if consecutive >= self.breaker_threshold:
                self.controller.request_stop(reason=CIRCUIT_BREAKER_MESSAGE)
            return

        repo.mark_error(track.video_id, kind="permanent", message=message, when=now)
        with self._lock:
            self.summary.errors += 1
            self.summary.error_details.append((track.video_id, track.title, message))
        self.observer.on_track_error(track, message, "permanent")
        log.warning("Error permanente en %s: %s", track.video_id, message)

    # --------------------------------------------------------------- parada
    def _wait_for_threads(self, threads: list[threading.Thread]) -> None:
        deadline: float | None = None
        while True:
            alive = [thread for thread in threads if thread.is_alive()]
            if not alive:
                return
            if self.controller.immediate_stop:
                for thread in alive:
                    thread.join(timeout=IMMEDIATE_JOIN_TIMEOUT_S)
                return
            if self.controller.stop_requested and deadline is None:
                deadline = self._monotonic() + self._graceful_timeout
            if deadline is not None and self._monotonic() >= deadline:
                log.warning("Parada ordenada: se agotó el tiempo de espera")
                self.controller.request_stop(immediate=True, reason="tiempo de espera agotado")
                for thread in alive:
                    thread.join(timeout=IMMEDIATE_JOIN_TIMEOUT_S)
                return
            for thread in alive:
                thread.join(timeout=0.05)

    # ------------------------------------------------------------- observer
    def _on_cooldown(self, seconds: float, reason: str) -> None:
        self.observer.on_cooldown(seconds, reason)
        self.observer.on_queue_state("cooldown")


__all__ = [
    "CIRCUIT_BREAKER_MESSAGE",
    "CIRCUIT_BREAKER_THRESHOLD",
    "COOLDOWN_STEPS_S",
    "GRACEFUL_TIMEOUT_S",
    "MIN_FREE_BYTES",
    "RATE_LIMIT_MARKERS",
    "RETRY_BASE_S",
    "SPACE_MESSAGE",
    "CooldownGate",
    "NullObserver",
    "QueueController",
    "QueueObserver",
    "QueueRunner",
    "QueueSummary",
    "RateLimiter",
    "RecoveryReport",
    "StopRequested",
    "is_rate_limit_error",
    "recover",
]
