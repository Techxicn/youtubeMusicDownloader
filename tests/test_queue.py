"""Pruebas de la cola: reclamo atómico, reintentos, enfriamiento, parada y estrés."""

from __future__ import annotations

import random
import threading
import time
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from ytm_dl.config import Config
from ytm_dl.core.download import DownloadTarget
from ytm_dl.core.errors import (
    DownloadCancelled,
    PermanentDownloadError,
    TransientDownloadError,
)
from ytm_dl.core.locks import AlreadyRunningError, single_instance
from ytm_dl.core.queue import (
    CIRCUIT_BREAKER_MESSAGE,
    SPACE_MESSAGE,
    CooldownGate,
    QueueController,
    QueueObserver,
    QueueRunner,
    RateLimiter,
    is_rate_limit_error,
)
from ytm_dl.db import TrackRepository, initialize_database
from ytm_dl.models import Track, TrackStatus

START = datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC)


class FakeClock:
    """Reloj falso compartido: `sleep` avanza el tiempo en vez de esperar."""

    def __init__(self, start: datetime = START) -> None:
        self._lock = threading.Lock()
        self._now = start
        self._mono = 0.0

    def now(self) -> datetime:
        with self._lock:
            return self._now

    def monotonic(self) -> float:
        with self._lock:
            return self._mono

    def sleep(self, seconds: float) -> None:
        with self._lock:
            self._mono += max(0.0, seconds)
            self._now += timedelta(seconds=max(0.0, seconds))

    def advance(self, seconds: float) -> None:
        with self._lock:
            self._mono += seconds
            self._now += timedelta(seconds=seconds)


class RecordingObserver(QueueObserver):
    def __init__(self) -> None:
        self.states: list[str] = []
        self.started: list[str] = []
        self.done: list[str] = []
        self.errors: list[tuple[str, str]] = []
        self.cooldowns: list[tuple[float, str]] = []
        self.progress: list[tuple[str, float | None]] = []
        self._lock = threading.Lock()

    def on_queue_state(self, state: str) -> None:
        with self._lock:
            self.states.append(state)

    def on_track_started(self, track: Track) -> None:
        with self._lock:
            self.started.append(track.video_id)

    def on_track_progress(self, video_id: str, percent: float | None, speed: str | None) -> None:
        with self._lock:
            self.progress.append((video_id, percent))

    def on_track_done(self, track: Track, outcome: Any) -> None:
        with self._lock:
            self.done.append(track.video_id)

    def on_track_error(self, track: Track, message: str, kind: str) -> None:
        with self._lock:
            self.errors.append((track.video_id, kind))

    def on_cooldown(self, seconds_left: float, reason: str) -> None:
        with self._lock:
            self.cooldowns.append((seconds_left, reason))


class FakeService:
    """Servicio simulado: éxito, fallos programados o bloqueo hasta cancelar."""

    def __init__(
        self,
        *,
        behaviors: dict[str, list[str]] | None = None,
        latency_s: float = 0.0,
        size_bytes: int = 5_000_000,
        note: str | None = None,
        used_counterpart: bool = False,
    ) -> None:
        self.behaviors = {key: list(value) for key, value in (behaviors or {}).items()}
        self.latency_s = latency_s
        self.size_bytes = size_bytes
        self.note = note
        self.used_counterpart = used_counterpart
        self.processed: list[str] = []
        self.attempts: dict[str, int] = {}
        self._lock = threading.Lock()

    def process_track(
        self,
        track: Track,
        *,
        audio_format: str | None = None,
        dest: Path | None = None,
        force: bool = False,
        progress: Any = None,
        cancel_event: Any = None,
    ) -> Any:
        with self._lock:
            self.processed.append(track.video_id)
            self.attempts[track.video_id] = self.attempts.get(track.video_id, 0) + 1
        if self.latency_s:
            time.sleep(self.latency_s)
        if progress is not None:
            progress(50.0, "1.0MiB/s")

        action = "ok"
        with self._lock:
            queue = self.behaviors.get(track.video_id)
            if queue:
                action = queue.pop(0)
        if action == "ok":
            target = DownloadTarget(
                track.video_id, "OMV" if self.note else "ATV", self.note, self.used_counterpart
            )
            return SimpleNamespace(size_bytes=self.size_bytes, target=target)
        if action == "transient":
            raise TransientDownloadError("HTTP Error 503: Service Unavailable")
        if action == "ratelimit":
            raise TransientDownloadError("HTTP Error 429: Too Many Requests")
        if action == "permanent":
            raise PermanentDownloadError("Video unavailable")
        if action == "cancel":
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                if cancel_event is not None and cancel_event.is_set():
                    raise DownloadCancelled("descarga cancelada")
                time.sleep(0.01)
            raise DownloadCancelled("descarga cancelada")
        raise AssertionError(f"acción desconocida: {action}")


@pytest.fixture
def queue_env(sandbox: Path, music_dir: Path) -> tuple[Path, Config]:
    db_path = sandbox / "data" / "ytm-dl" / "ytm-dl.db"
    initialize_database(db_path)[0].close()
    config = Config(
        music_dir=music_dir,
        concurrency=2,
        pause_min_s=0.0,
        pause_max_s=0.0,
        max_retries=2,
    )
    return db_path, config


def insert_tracks(db_path: Path, video_ids: list[str]) -> None:
    conn = initialize_database(db_path)[0]
    try:
        repo = TrackRepository(conn)
        for video_id in video_ids:
            repo.insert(Track(video_id=video_id, title=f"Pista {video_id}"))
    finally:
        conn.close()


class ServiceProxy:
    """Como el `DownloadService` real: delega el trabajo y persiste `done`."""

    def __init__(self, inner: FakeService, conn: Any) -> None:
        self.inner = inner
        self.conn = conn

    def process_track(self, track: Track, **kwargs: Any) -> Any:
        outcome = self.inner.process_track(track, **kwargs)
        TrackRepository(self.conn).mark_done(
            track.video_id,
            file_path=f"/música/{track.video_id}.opus",
            when=datetime.now(UTC),
            size_bytes=outcome.size_bytes,
            bitrate_kbps=135.0,
            measured_duration_s=200,
            downloaded_video_id=track.video_id,
            source_note=outcome.target.note,
        )
        return outcome


def make_runner(
    db_path: Path,
    config: Config,
    clock: FakeClock,
    service: FakeService,
    **kwargs: Any,
) -> QueueRunner:
    observer = kwargs.pop("observer", RecordingObserver())
    return QueueRunner(
        db_path,
        config,
        observer=observer,
        service_factory=lambda conn: ServiceProxy(service, conn),
        clock=clock.now,
        monotonic=clock.monotonic,
        sleep=clock.sleep,
        rng=lambda low, high: high,
        **kwargs,
    )


def status_of(db_path: Path, video_id: str) -> Track:
    conn = initialize_database(db_path)[0]
    try:
        track = TrackRepository(conn).get(video_id)
        assert track is not None
        return track
    finally:
        conn.close()


def counts(db_path: Path) -> dict[str, int]:
    conn = initialize_database(db_path)[0]
    try:
        return TrackRepository(conn).count_by_status()
    finally:
        conn.close()


class TestRateLimiter:
    def test_global_spacing(self) -> None:
        clock = FakeClock()
        limiter = RateLimiter(
            2.0, 2.0, clock=clock.monotonic, sleep=clock.sleep, rng=lambda low, high: high
        )

        first = limiter.wait()
        second = limiter.wait()
        third = limiter.wait()

        assert first == 0.0
        assert second == pytest.approx(2.0)
        assert third == pytest.approx(2.0)
        assert clock.monotonic() == pytest.approx(4.0)


class TestCooldownGate:
    def test_trigger_steps_and_reset(self) -> None:
        clock = FakeClock()
        events: list[tuple[float, str]] = []
        gate = CooldownGate(
            clock=clock.monotonic,
            sleep=clock.sleep,
            on_cooldown=lambda seconds, reason: events.append((seconds, reason)),
            success_threshold=2,
        )

        assert gate.trigger("429") == 30.0
        assert gate.throttled is True
        assert gate.cooldown_remaining == pytest.approx(30.0)

        clock.advance(30)
        gate.record_success()
        assert gate.throttled is True
        gate.record_success()

        assert gate.throttled is False
        assert gate.trigger("otra vez") == 30.0  # el nivel se reinició
        assert events[0] == (30.0, "429")

    def test_steps_grow(self) -> None:
        clock = FakeClock()
        gate = CooldownGate(clock=clock.monotonic, sleep=clock.sleep)

        first = gate.trigger("a")
        clock.advance(first)
        second = gate.trigger("b")
        clock.advance(second)
        third = gate.trigger("c")

        assert (first, second, third) == (30.0, 60.0, 120.0)

    def test_wait_blocks_until_cooldown_ends(self) -> None:
        clock = FakeClock()
        gate = CooldownGate(clock=clock.monotonic, sleep=clock.sleep)
        controller = QueueController()
        gate.trigger("429")

        gate.wait(controller)

        assert gate.cooldown_remaining == 0.0
        assert clock.monotonic() >= 30.0

    def test_throttled_slot_serializes_workers(self) -> None:
        clock = FakeClock()
        gate = CooldownGate(clock=clock.monotonic, sleep=clock.sleep)
        gate.trigger("429")
        gate.record_success()
        gate.record_success()
        gate._throttled = True  # sigue enfriada para la prueba

        active = 0
        peak = 0
        lock = threading.Lock()

        def worker() -> None:
            nonlocal active, peak
            with gate.slot():
                with lock:
                    active += 1
                    peak = max(peak, active)
                time.sleep(0.01)
                with lock:
                    active -= 1

        threads = [threading.Thread(target=worker) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        assert peak == 1


class TestRunBasics:
    def test_all_tracks_are_downloaded_once(self, queue_env: tuple[Path, Config]) -> None:
        db_path, config = queue_env
        ids = [f"vid{index:08d}" for index in range(5)]
        insert_tracks(db_path, ids)
        clock = FakeClock()
        service = FakeService(latency_s=0.001)
        runner = make_runner(db_path, config, clock, service)

        summary = runner.run()

        assert summary.done == 5
        assert summary.errors == 0
        assert summary.attempted == 5
        assert sorted(service.processed) == sorted(ids)
        assert counts(db_path) == {"done": 5}
        assert summary.bytes_written == 5 * 5_000_000
        assert summary.downloads_per_minute >= 0

    def test_no_track_is_processed_twice_with_four_workers(
        self, queue_env: tuple[Path, Config]
    ) -> None:
        db_path, config = queue_env
        insert_tracks(db_path, [f"vid{index:08d}" for index in range(20)])
        clock = FakeClock()
        service = FakeService(latency_s=0.002)
        runner = make_runner(db_path, replace(config, concurrency=3), clock, service)

        summary = runner.run()

        assert summary.done == 20
        assert len(service.processed) == 20
        assert len(set(service.processed)) == 20
        assert all(attempts == 1 for attempts in service.attempts.values())

    def test_video_id_filter_processes_only_those(self, queue_env: tuple[Path, Config]) -> None:
        db_path, config = queue_env
        insert_tracks(db_path, ["aaa11111111", "bbb22222222", "ccc33333333"])
        service = FakeService()
        runner = make_runner(db_path, config, FakeClock(), service, video_ids=["bbb22222222"])

        summary = runner.run()

        assert summary.done == 1
        assert service.processed == ["bbb22222222"]
        assert status_of(db_path, "aaa11111111").status is TrackStatus.PENDING
        assert status_of(db_path, "ccc33333333").status is TrackStatus.PENDING

    def test_empty_video_id_filter_processes_nothing(self, queue_env: tuple[Path, Config]) -> None:
        db_path, config = queue_env
        insert_tracks(db_path, ["aaa11111111"])

        summary = make_runner(db_path, config, FakeClock(), FakeService(), video_ids=[]).run()

        assert summary.done == 0
        assert status_of(db_path, "aaa11111111").status is TrackStatus.PENDING

    def test_source_filter_only_processes_that_source(self, queue_env: tuple[Path, Config]) -> None:
        db_path, config = queue_env
        insert_tracks(db_path, ["aaa11111111", "bbb22222222"])
        conn = initialize_database(db_path)[0]
        try:
            from ytm_dl.models import Source, SourceType

            sources = __import__("ytm_dl.db", fromlist=["SourceRepository"]).SourceRepository(conn)
            source = sources.insert(Source(url="https://x.invalid/p", type=SourceType.PLAYLIST))
            sources.link_track(source.id or 0, "bbb22222222", 1)
            source_id = source.id
        finally:
            conn.close()
        clock = FakeClock()
        service = FakeService()
        runner = make_runner(db_path, config, clock, service, source_id=source_id)

        summary = runner.run()

        assert summary.done == 1
        assert service.processed == ["bbb22222222"]
        assert status_of(db_path, "aaa11111111").status is TrackStatus.PENDING

    def test_progress_and_events(self, queue_env: tuple[Path, Config]) -> None:
        db_path, config = queue_env
        insert_tracks(db_path, ["aaa11111111"])
        clock = FakeClock()
        observer = RecordingObserver()
        runner = make_runner(db_path, config, clock, FakeService(), observer=observer)

        runner.run()

        assert observer.states[0] == "running"
        assert observer.states[-1] == "stopped"
        assert observer.started == ["aaa11111111"]
        assert observer.done == ["aaa11111111"]
        assert observer.progress[0] == ("aaa11111111", 50.0)

    def test_unofficial_sources_are_listed(self, queue_env: tuple[Path, Config]) -> None:
        db_path, config = queue_env
        insert_tracks(db_path, ["aaa11111111"])
        clock = FakeClock()
        service = FakeService(note="UGC: contenido de usuario")
        runner = make_runner(db_path, config, clock, service)

        summary = runner.run()

        assert summary.unofficial == [("aaa11111111", "Pista aaa11111111")]

    def test_counterpart_downloads_are_not_listed_as_unofficial(
        self, queue_env: tuple[Path, Config]
    ) -> None:
        db_path, config = queue_env
        insert_tracks(db_path, ["aaa11111111"])
        service = FakeService(
            note="OMV: se descarga el audio de la contraparte ATV", used_counterpart=True
        )
        runner = make_runner(db_path, config, FakeClock(), service)

        summary = runner.run()

        assert summary.done == 1
        assert summary.unofficial == []


class TestRetries:
    def test_transient_failure_schedules_retry(self, queue_env: tuple[Path, Config]) -> None:
        db_path, config = queue_env
        insert_tracks(db_path, ["aaa11111111"])
        clock = FakeClock()
        service = FakeService(behaviors={"aaa11111111": ["transient"]})
        runner = make_runner(db_path, config, clock, service)

        summary = runner.run()

        track = status_of(db_path, "aaa11111111")
        assert track.status is TrackStatus.PENDING
        assert track.attempts == 1
        assert track.last_error_kind == "transient"
        assert track.next_attempt_at is not None
        assert track.next_attempt_at > clock.now()
        assert summary.retries_scheduled == 1
        assert summary.errors == 0

    def test_retry_exhaustion_marks_error(self, queue_env: tuple[Path, Config]) -> None:
        db_path, config = queue_env
        insert_tracks(db_path, ["aaa11111111"])
        clock = FakeClock()
        service = FakeService(behaviors={"aaa11111111": ["transient", "transient", "transient"]})
        runner = make_runner(db_path, config, clock, service)

        runner.run()
        clock.advance(3600)
        runner.run()
        clock.advance(7200)
        summary = runner.run()

        track = status_of(db_path, "aaa11111111")
        assert track.status is TrackStatus.ERROR
        assert track.attempts == 3
        assert track.last_error_kind == "transient"
        assert summary.errors == 1
        assert summary.error_details[0][0] == "aaa11111111"

    def test_permanent_failure_is_not_retried(self, queue_env: tuple[Path, Config]) -> None:
        db_path, config = queue_env
        insert_tracks(db_path, ["aaa11111111"])
        clock = FakeClock()
        service = FakeService(behaviors={"aaa11111111": ["permanent"]})
        runner = make_runner(db_path, config, clock, service)

        summary = runner.run()

        track = status_of(db_path, "aaa11111111")
        assert track.status is TrackStatus.ERROR
        assert track.last_error_kind == "permanent"
        assert track.attempts == 1
        assert track.next_attempt_at is None
        assert summary.errors == 1
        assert service.attempts["aaa11111111"] == 1


class TestCooldownAndBreaker:
    def test_rate_limit_triggers_global_cooldown(self, queue_env: tuple[Path, Config]) -> None:
        db_path, config = queue_env
        insert_tracks(db_path, ["aaa11111111", "bbb22222222"])
        clock = FakeClock()
        service = FakeService(
            behaviors={"aaa11111111": ["ratelimit", "ok", "ok"], "bbb22222222": ["ok"]}
        )
        observer = RecordingObserver()
        gate = CooldownGate(
            clock=clock.monotonic, sleep=clock.sleep, on_cooldown=observer.on_cooldown
        )
        runner = make_runner(
            db_path,
            replace(config, concurrency=1),
            clock,
            service,
            observer=observer,
            gate=gate,
        )

        summary = runner.run()

        assert observer.cooldowns and observer.cooldowns[0][0] == 30.0
        assert summary.retries_scheduled == 1
        assert status_of(db_path, "aaa11111111").status is TrackStatus.PENDING
        # la pista 429 no bloquea a la otra: bbb se descarga
        assert status_of(db_path, "bbb22222222").status is TrackStatus.DONE

    def test_is_rate_limit_error(self) -> None:
        assert is_rate_limit_error("HTTP Error 429: Too Many Requests")
        assert is_rate_limit_error("Sign in to confirm you're not a bot")
        assert is_rate_limit_error("Sign in to confirm you’re not a bot")
        assert not is_rate_limit_error("Video unavailable")
        # El muro por edad es permanente, no un límite: no debe enfriar la cola.
        assert not is_rate_limit_error("Sign in to confirm your age")

    def test_circuit_breaker_stops_queue_without_burning_pending(
        self, queue_env: tuple[Path, Config]
    ) -> None:
        db_path, config = queue_env
        ids = [f"vid{index:08d}" for index in range(10)]
        insert_tracks(db_path, ids)
        clock = FakeClock()
        service = FakeService(behaviors={video_id: ["transient"] * 10 for video_id in ids})
        runner = make_runner(
            db_path,
            replace(config, concurrency=1, max_retries=9),
            clock,
            service,
            breaker_threshold=3,
        )

        summary = runner.run()

        assert summary.stopped_reason is not None
        assert "bloqueo temporal" in summary.stopped_reason
        assert summary.interrupted is False  # no es una interrupción del usuario
        assert summary.done == 0
        assert summary.errors == 0
        assert summary.retries_scheduled == 3
        pending = counts(db_path).get("pending", 0)
        assert pending == 10
        untouched = [video_id for video_id in ids if status_of(db_path, video_id).attempts == 0]
        assert len(untouched) == 7

    def test_circuit_breaker_message_is_clear(self) -> None:
        assert "vuelve a intentarlo" in CIRCUIT_BREAKER_MESSAGE


class TestRecoveryAndControl:
    def test_recovery_resets_downloading_and_cleans_temp(
        self, queue_env: tuple[Path, Config]
    ) -> None:
        db_path, config = queue_env
        insert_tracks(db_path, ["aaa11111111"])
        conn = initialize_database(db_path)[0]
        try:
            repo = TrackRepository(conn)
            repo.update_status("aaa11111111", TrackStatus.DOWNLOADING)
        finally:
            conn.close()
        tmp = config.music_dir / ".ytm-dl-tmp" / "resto-123-456"
        tmp.mkdir(parents=True)
        (tmp / "audio.webm").write_bytes(b"x")

        clock = FakeClock()
        service = FakeService()
        runner = make_runner(db_path, config, clock, service)

        summary = runner.run()

        assert summary.recovered == 1
        assert summary.cleaned_temp == 1
        assert status_of(db_path, "aaa11111111").status is TrackStatus.DONE
        assert not (config.music_dir / ".ytm-dl-tmp").exists()

    def test_pause_blocks_workers_until_resume(self, queue_env: tuple[Path, Config]) -> None:
        db_path, config = queue_env
        insert_tracks(db_path, [f"vid{index:08d}" for index in range(4)])
        clock = FakeClock()
        service = FakeService(latency_s=0.01)
        controller = QueueController()
        controller.pause()
        runner = make_runner(
            db_path, replace(config, concurrency=2), clock, service, controller=controller
        )

        thread = threading.Thread(target=runner.run)
        thread.start()
        time.sleep(0.15)
        assert service.processed == []

        controller.resume()
        thread.join(timeout=10)

        assert not thread.is_alive()
        assert len(service.processed) == 4
        assert all(attempts == 1 for attempts in service.attempts.values())

    def test_graceful_stop_finishes_current_and_stops_claims(
        self, queue_env: tuple[Path, Config]
    ) -> None:
        db_path, config = queue_env
        insert_tracks(db_path, [f"vid{index:08d}" for index in range(20)])
        clock = FakeClock()
        service = FakeService(latency_s=0.02)
        controller = QueueController()
        runner = make_runner(
            db_path, replace(config, concurrency=1), clock, service, controller=controller
        )

        thread = threading.Thread(target=runner.run)
        thread.start()
        time.sleep(0.08)
        controller.request_stop(by_user=True)
        thread.join(timeout=10)

        summary = runner.summary
        assert not thread.is_alive()
        assert summary.interrupted is True
        assert 0 < summary.done < 20
        assert counts(db_path).get("pending", 0) > 0
        assert all(track.status is not TrackStatus.DOWNLOADING for track in _all_tracks(db_path))

    def test_immediate_stop_requeues_the_running_track(
        self, queue_env: tuple[Path, Config]
    ) -> None:
        db_path, config = queue_env
        insert_tracks(db_path, ["aaa11111111"])
        clock = FakeClock()
        service = FakeService(behaviors={"aaa11111111": ["cancel"]})
        controller = QueueController()
        runner = make_runner(
            db_path, replace(config, concurrency=1), clock, service, controller=controller
        )

        thread = threading.Thread(target=runner.run)
        thread.start()
        deadline = time.monotonic() + 5
        while not service.processed and time.monotonic() < deadline:
            time.sleep(0.01)
        controller.request_stop(immediate=True, reason="doble Ctrl+C", by_user=True)
        thread.join(timeout=10)

        track = status_of(db_path, "aaa11111111")
        assert not thread.is_alive()
        assert runner.summary.interrupted is True
        assert track.status is TrackStatus.PENDING
        assert track.attempts == 0
        assert track.next_attempt_at is None

    def test_space_guard_stops_before_claiming(self, queue_env: tuple[Path, Config]) -> None:
        db_path, config = queue_env
        insert_tracks(db_path, ["aaa11111111"])
        clock = FakeClock()
        service = FakeService()

        class NoSpace:
            def ok(self) -> bool:
                return False

        runner = make_runner(db_path, config, clock, service, space_guard=NoSpace())

        summary = runner.run()

        assert summary.stopped_reason == SPACE_MESSAGE
        assert summary.done == 0
        assert service.processed == []
        assert status_of(db_path, "aaa11111111").status is TrackStatus.PENDING


class TestStress:
    def test_500_tracks_with_random_failures(self, queue_env: tuple[Path, Config]) -> None:
        db_path, config = queue_env
        ids = [f"stress{index:05d}" for index in range(500)]
        insert_tracks(db_path, ids)

        rng = random.Random(20261205)
        behaviors: dict[str, list[str]] = {}
        for video_id in ids:
            roll = rng.random()
            if roll < 0.05:
                behaviors[video_id] = ["transient"]
            elif roll < 0.07:
                behaviors[video_id] = ["permanent"]

        clock = FakeClock()
        service = FakeService(behaviors=behaviors, latency_s=0.0002)
        runner = make_runner(
            db_path,
            replace(config, concurrency=3, max_retries=2),
            clock,
            service,
            breaker_threshold=1000,
        )

        summary = runner.run()

        final_counts = counts(db_path)
        total = sum(final_counts.values())
        assert total == 500
        assert summary.done + summary.errors + final_counts.get("pending", 0) == 500
        assert summary.errors == len([v for v, b in behaviors.items() if b == ["permanent"]])
        assert len(service.processed) == len(set(service.processed))
        assert max(service.attempts.values()) <= 3
        assert all(track.status is not TrackStatus.DOWNLOADING for track in _all_tracks(db_path))


class TestSingleInstance:
    def test_second_instance_is_rejected(self, tmp_path: Path) -> None:
        with (
            single_instance(tmp_path),
            pytest.raises(AlreadyRunningError, match="otro ytm-dl"),
            single_instance(tmp_path),
        ):
            pass

    def test_lock_is_released(self, tmp_path: Path) -> None:
        with single_instance(tmp_path):
            pass
        with single_instance(tmp_path):
            pass


def _all_tracks(db_path: Path) -> list[Track]:
    conn = initialize_database(db_path)[0]
    try:
        rows = conn.execute("SELECT video_id FROM tracks").fetchall()
        repo = TrackRepository(conn)
        return [repo.get(row[0]) for row in rows]  # type: ignore[misc]
    finally:
        conn.close()
