"""Pruebas de los comandos de cola (sin red)."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from ytm_dl.cli import queue_cmd
from ytm_dl.cli.main import main
from ytm_dl.cli.queue_cmd import QueueSummary
from ytm_dl.config import db_path, state_dir
from ytm_dl.core.locks import single_instance
from ytm_dl.db import TrackRepository, initialize_database
from ytm_dl.models import Track, TrackStatus

NOW = datetime.now(UTC)


def open_db() -> sqlite3.Connection:
    conn, _before, _after = initialize_database(db_path())
    return conn


def seed(*video_ids: str) -> None:
    conn = open_db()
    try:
        repo = TrackRepository(conn)
        for video_id in video_ids:
            repo.insert(Track(video_id=video_id, title=f"Pista {video_id}"))
    finally:
        conn.close()


def repo_call(video_id: str) -> Track:
    conn = open_db()
    try:
        track = TrackRepository(conn).get(video_id)
        assert track is not None
        return track
    finally:
        conn.close()


class StubRunner:
    def __init__(self, summary: QueueSummary) -> None:
        self.summary = summary

    def run(self) -> QueueSummary:
        return self.summary


@pytest.fixture
def stub_runner(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    state: dict[str, Any] = {
        "summary": QueueSummary(done=2, bytes_written=10_000_000, elapsed_s=30)
    }

    def factory(*args: Any, **kwargs: Any) -> StubRunner:
        state["kwargs"] = kwargs
        return StubRunner(state["summary"])

    monkeypatch.setattr(queue_cmd, "build_runner", factory)
    return state


class TestQueueRun:
    def test_runs_and_exits_zero(
        self, sandbox: Path, stub_runner: dict[str, Any], capsys: pytest.CaptureFixture[str]
    ) -> None:
        seed("aaa11111111", "bbb22222222")

        assert main(["queue", "run"]) == 0

        out = capsys.readouterr().out
        assert "descargadas:      2" in out
        assert "Resumen" in out
        assert stub_runner["kwargs"]["source_id"] is None

    def test_errors_exit_one(
        self, sandbox: Path, stub_runner: dict[str, Any], capsys: pytest.CaptureFixture[str]
    ) -> None:
        seed("aaa11111111")
        stub_runner["summary"] = QueueSummary(
            done=1, errors=1, elapsed_s=10, error_details=[("bbb", "Tema", "Video unavailable")]
        )

        assert main(["queue", "run"]) == 1
        out = capsys.readouterr().out
        assert "errores:          1" in out
        assert "Video unavailable" in out

    def test_interrupted_exits_130(
        self, sandbox: Path, stub_runner: dict[str, Any], capsys: pytest.CaptureFixture[str]
    ) -> None:
        seed("aaa11111111")
        stub_runner["summary"] = QueueSummary(done=1, elapsed_s=5, interrupted=True)

        assert main(["queue", "run"]) == 130
        assert "Resumen" in capsys.readouterr().out

    def test_no_pending_tracks(
        self, sandbox: Path, stub_runner: dict[str, Any], capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert main(["queue", "run"]) == 0
        assert "No hay pistas pendientes" in capsys.readouterr().out

    def test_space_preflight_blocks(
        self,
        sandbox: Path,
        stub_runner: dict[str, Any],
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        seed("aaa11111111")
        monkeypatch.setattr(queue_cmd, "has_room", lambda *args, **kwargs: False)

        assert main(["queue", "run"]) == 1
        err = capsys.readouterr().err
        assert "espacio insuficiente" in err
        assert "--ignore-space" in err

    def test_secon_instance_is_rejected(
        self, sandbox: Path, stub_runner: dict[str, Any], capsys: pytest.CaptureFixture[str]
    ) -> None:
        seed("aaa11111111")

        with single_instance(state_dir()):
            assert main(["queue", "run"]) == 1

        assert "otro ytm-dl" in capsys.readouterr().err

    def test_concurrency_is_validated(self, sandbox: Path) -> None:
        with pytest.raises(SystemExit) as excinfo:
            main(["queue", "run", "--concurrency", "9"])
        assert excinfo.value.code == 2


class TestQueueStatus:
    def test_reports_counts_waiting_and_errors(
        self, sandbox: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        seed("aaa11111111", "bbb22222222", "ccc33333333")
        conn = open_db()
        try:
            repo = TrackRepository(conn)
            repo.mark_done("aaa11111111", file_path="/música/a.opus", when=NOW, size_bytes=1)
            repo.mark_error("bbb22222222", kind="permanent", message="Video unavailable", when=NOW)
            repo.schedule_retry(
                "ccc33333333",
                kind="transient",
                message="429",
                next_attempt_at=NOW + timedelta(seconds=42),
                when=NOW,
            )
        finally:
            conn.close()

        assert main(["queue", "status"]) == 0

        out = capsys.readouterr().out
        assert "Pistas: 3" in out
        assert "done" in out and "1" in out
        assert "error" in out
        assert "En espera de reintento" in out
        assert "Últimos errores" in out
        assert "Video unavailable" in out


class TestQueueRetry:
    def test_all_errors_are_requeued(
        self, sandbox: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        seed("aaa11111111", "bbb22222222")
        conn = open_db()
        try:
            repo = TrackRepository(conn)
            repo.mark_error("aaa11111111", kind="permanent", message="x", when=NOW)
            repo.mark_error("bbb22222222", kind="permanent", message="y", when=NOW)
        finally:
            conn.close()

        assert main(["queue", "retry", "--all-errors"]) == 0

        assert "2 pistas devueltas" in capsys.readouterr().out
        track = repo_call("aaa11111111")
        assert track.status is TrackStatus.PENDING
        assert track.attempts == 0
        assert track.error_msg is None

    def test_specific_ids(self, sandbox: Path) -> None:
        seed("aaa11111111")
        conn = open_db()
        try:
            TrackRepository(conn).mark_error("aaa11111111", kind="permanent", message="x", when=NOW)
        finally:
            conn.close()

        assert main(["queue", "retry", "aaa11111111"]) == 0
        assert repo_call("aaa11111111").status is TrackStatus.PENDING

    def test_unknown_id_warns_but_continues(
        self, sandbox: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        seed("aaa11111111")
        conn = open_db()
        try:
            TrackRepository(conn).mark_error("aaa11111111", kind="permanent", message="x", when=NOW)
        finally:
            conn.close()

        assert main(["queue", "retry", "zzzzzzzzzzz", "aaa11111111"]) == 0
        captured = capsys.readouterr()
        assert "no existe" in captured.err
        assert "1 pistas devueltas" in captured.out

    def test_without_arguments_is_usage_error(
        self, sandbox: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert main(["queue", "retry"]) == 2
        assert "--all-errors" in capsys.readouterr().err


class TestQueueVerify:
    def test_missing_files_go_back_to_pending(
        self, sandbox: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        seed("aaa11111111", "bbb22222222")
        existing = tmp_path / "existe.opus"
        existing.write_bytes(b"x")
        conn = open_db()
        try:
            repo = TrackRepository(conn)
            repo.mark_done("aaa11111111", file_path=str(existing), when=NOW)
            repo.mark_done("bbb22222222", file_path=str(tmp_path / "borrado.opus"), when=NOW)
        finally:
            conn.close()

        assert main(["queue", "verify"]) == 0

        out = capsys.readouterr().out
        assert "Revisadas 2 pistas" in out
        assert "1 sin archivo" in out
        assert repo_call("bbb22222222").status is TrackStatus.PENDING
        assert repo_call("aaa11111111").status is TrackStatus.DONE

    def test_all_present(
        self, sandbox: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        seed("aaa11111111")
        file = tmp_path / "ok.opus"
        file.write_bytes(b"x")
        conn = open_db()
        try:
            TrackRepository(conn).mark_done("aaa11111111", file_path=str(file), when=NOW)
        finally:
            conn.close()

        assert main(["queue", "verify"]) == 0
        assert "Todas tienen su archivo" in capsys.readouterr().out


class TestHelpers:
    def test_format_bytes(self) -> None:
        assert queue_cmd.format_bytes(0) == "0 B"
        assert queue_cmd.format_bytes(2048) == "2 KiB"
        assert queue_cmd.format_bytes(5 * 1024 * 1024) == "5.0 MiB"
        assert queue_cmd.format_bytes(3 * 1024**3) == "3.0 GiB"

    def test_format_duration(self) -> None:
        assert queue_cmd.format_duration(45) == "0m45s"
        assert queue_cmd.format_duration(3725) == "1h02m"
