"""Auditoría y mejora de la biblioteca (sin red)."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest

from fakes import FakeApi
from ytm_dl.cli.main import main
from ytm_dl.config import db_path
from ytm_dl.core.library import apply_upgrades, audit_library, find_upgrades
from ytm_dl.db import initialize_database
from ytm_dl.db.repositories import SourceRepository, TrackRepository
from ytm_dl.models import Source, SourceType, Track, TrackStatus

NOW = datetime(2026, 7, 1, 10, 0, 0, tzinfo=UTC)


def track(video_id: str, **kwargs: object) -> Track:
    data = {
        "video_id": video_id,
        "title": "Pista",
        "artist": "Artista",
        "duration_s": 180,
        "album": "Álbum",
    }
    data.update(kwargs)
    return Track(**data)


def open_db() -> sqlite3.Connection:
    conn, _b, _a = initialize_database(db_path())
    return conn


def seed_library(conn: sqlite3.Connection, tmp_path: Path) -> None:
    repo = TrackRepository(conn)
    rows = [
        track("atv11111111", video_type="ATV"),
        track("omv11111111", video_type="OMV"),
        track("omv22222222", video_type="OMV", counterpart_video_id="atv33333333"),
        track("ugc11111111", video_type="UGC", title="Mezcla de usuario"),
        track("new11111111", video_type="ATV"),
    ]
    for item in rows:
        repo.insert(item)
        file = tmp_path / f"{item.video_id}.opus"
        file.write_bytes(b"x")
        repo.mark_done(
            item.video_id,
            file_path=str(file),
            when=NOW,
            downloaded_video_id=item.counterpart_video_id or item.video_id,
        )
    corrupted = track("omv99999999", video_type="OMV", title="Rota")
    repo.insert(corrupted)
    repo.mark_error("omv99999999", kind="permanent", message="x", when=NOW)

    source = SourceRepository(conn).insert(
        Source(
            url="https://music.youtube.com/playlist?list=PLlib1234567890", type=SourceType.PLAYLIST
        )
    )
    for video_id in ("atv11111111", "omv11111111", "ugc11111111"):
        SourceRepository(conn).link_track(source.id or 0, video_id, 1)


class TestAudit:
    def test_finds_suspects_and_upgraded(self, sandbox: Path, tmp_path: Path) -> None:
        conn = open_db()
        try:
            seed_library(conn, tmp_path)
            audit = audit_library(conn)
        finally:
            conn.close()

        assert audit.total_done == 5
        assert audit.by_type == {"ATV": 2, "OMV": 2, "UGC": 1}
        assert sorted(t.video_id for t in audit.suspects) == ["omv11111111", "ugc11111111"]
        assert audit.already_upgraded == 1
        assert audit.by_source
        assert {row.video_type for row in audit.by_source} == {"ATV", "OMV", "UGC"}

    def test_empty_library(self, sandbox: Path) -> None:
        conn = open_db()
        try:
            audit = audit_library(conn)
        finally:
            conn.close()
        assert audit.total_done == 0
        assert audit.suspects == []


class TestFindUpgrades:
    @pytest.fixture
    def suspects(self, sandbox: Path, tmp_path: Path) -> sqlite3.Connection:
        conn = open_db()
        seed_library(conn, tmp_path)
        return conn

    def candidate(self, **overrides: object) -> dict[str, object]:
        data = {
            "videoId": "atvAAAAAAA1",
            "videoType": "MUSIC_VIDEO_TYPE_ATV",
            "title": "Pista",
            "duration_seconds": 180,
            "album": {"name": "Álbum"},
            "artists": [{"name": "Artista"}],
        }
        data.update(overrides)
        return data

    def test_unique_match_becomes_candidate(self, suspects: sqlite3.Connection) -> None:
        api = FakeApi(search=[self.candidate()])

        report = find_upgrades(suspects, api)

        assert [c.track.video_id for c in report.candidates] == ["omv11111111"]
        assert report.candidates[0].atv_id == "atvAAAAAAA1"
        assert [s.track.video_id for s in report.skipped] == ["ugc11111111"]
        assert report.searches == 2

    def test_network_error_is_a_skip_not_a_crash(self, suspects: sqlite3.Connection) -> None:
        api = FakeApi(search=[self.candidate()])
        api.failures["search_songs"] = 1

        report = find_upgrades(suspects, api)

        assert report.failures == 1
        assert report.candidates == []  # la que falló no se sustituye a ciegas

    def test_no_candidates_means_no_changes(self, suspects: sqlite3.Connection) -> None:
        api = FakeApi(search=[])
        report = find_upgrades(suspects, api)

        assert report.candidates == []
        assert len(report.skipped) == 2

    def test_apply_sets_counterpart_and_requeues(self, suspects: sqlite3.Connection) -> None:
        api = FakeApi(search=[self.candidate()])
        report = find_upgrades(suspects, api)

        requeued = apply_upgrades(suspects, report.candidates, when=NOW)

        assert requeued == ["omv11111111"]
        stored = TrackRepository(suspects).get("omv11111111")
        assert stored is not None
        assert stored.counterpart_video_id == "atvAAAAAAA1"
        assert stored.status is TrackStatus.PENDING
        assert stored.attempts == 0


class TestLibraryCli:
    def test_dry_run_reports_without_changing(
        self,
        sandbox: Path,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        conn = open_db()
        try:
            seed_library(conn, tmp_path)
        finally:
            conn.close()

        from ytm_dl.cli import library_cmd

        class FakeClient:
            def search_songs(self, *, query: str, limit: int = 10):
                return [
                    {
                        "videoId": "atvAAAAAAA1",
                        "videoType": "MUSIC_VIDEO_TYPE_ATV",
                        "title": "Pista",
                        "duration_seconds": 180,
                        "album": {"name": "Álbum"},
                        "artists": [{"name": "Artista"}],
                    }
                ]

        monkeypatch.setattr(library_cmd, "YTMusicClient", FakeClient)
        monkeypatch.setattr(library_cmd.time, "sleep", lambda _s: None)

        assert main(["library", "upgrade", "--dry-run"]) == 0

        out = capsys.readouterr().out
        assert "sospechosas" in out
        assert "se mejorarían" in out and "atvAAAAAAA1" in out
        conn = open_db()
        try:
            stored = TrackRepository(conn).get("omv11111111")
            assert stored is not None and stored.status is TrackStatus.DONE
            assert stored.counterpart_video_id is None
        finally:
            conn.close()
