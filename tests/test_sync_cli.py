"""CLI de suscripciones y sync (sin red ni descargas reales)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from fakes import FakeApi
from ytm_dl.cli import download_cmd, sub_cmd, sync_cmd
from ytm_dl.cli.main import main
from ytm_dl.config import db_path
from ytm_dl.core.resolver import Resolver
from ytm_dl.core.sync import SyncEngine
from ytm_dl.db import initialize_database
from ytm_dl.db.repositories import (
    SourceRepository,
    SourceTrackRepository,
    SuggestionRepository,
    TrackRepository,
)
from ytm_dl.models import SourceType, TrackStatus

NOW = datetime(2026, 6, 1, 9, 0, 0, tzinfo=UTC)
PLAYLIST_URL = "https://music.youtube.com/playlist?list=PLcli1234567890"


def entry(video_id: str, *, title: str = "Pista", duration: int = 180) -> dict[str, Any]:
    return {
        "videoId": video_id,
        "title": title,
        "duration_seconds": duration,
        "videoType": "MUSIC_VIDEO_TYPE_ATV",
        "artists": [{"name": "Artista"}],
        "album": {"name": "Álbum", "id": "MPREb_x"},
    }


def payload(*tracks: dict[str, Any], title: str = "Lista", declared: int | None = None) -> dict:
    return {
        "title": title,
        "trackCount": declared if declared is not None else len(tracks),
        "tracks": list(tracks),
    }


def base_tracks() -> list[dict[str, Any]]:
    return [
        entry("aaa11111111", title="Uno"),
        entry("bbb22222222", title="Dos"),
        entry("ccc33333333", title="Tres"),
    ]


ALBUM = {"title": "Álbum", "trackCount": 3, "tracks": []}


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Resolutor falso compartido por `sub add`, `download --subscribe` y `sync`."""
    state: dict[str, Any] = {"listing": payload(*base_tracks())}

    def make_api() -> FakeApi:
        return FakeApi(playlist=state["listing"], album=ALBUM, search=[])

    def fake_engine(conn: Any, config: Any) -> SyncEngine:
        return SyncEngine(
            conn,
            make_api(),
            config=config,
            now=lambda: NOW,
            clock=lambda: 0.0,
            sleep=lambda _s: None,
        )

    monkeypatch.setattr(sync_cmd, "build_engine", fake_engine)

    resolver = Resolver(make_api(), enrich=False, sleep=lambda _s: None)
    factory = lambda config, limit, enrich, progress=None: resolver  # noqa: E731
    monkeypatch.setattr(download_cmd, "build_resolver", factory)
    monkeypatch.setattr(sub_cmd, "build_resolver", factory)
    return state


@pytest.fixture
def queue_spy(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []

    def fake_execute(conn: Any, config: Any, **kwargs: Any) -> int:
        calls.append({"config": config, **kwargs})
        return 0

    monkeypatch.setattr(sync_cmd, "execute_queue", fake_execute)
    monkeypatch.setattr(download_cmd, "execute_queue", fake_execute)
    monkeypatch.setattr(sub_cmd, "execute_queue", fake_execute)
    return calls


def subscribe_playlist() -> int:
    assert main(["sub", "add", PLAYLIST_URL]) == 0
    conn, _b, _a = initialize_database(db_path())
    try:
        source = SourceRepository(conn).list_subscribed()[0]
        return source.id or 0
    finally:
        conn.close()


class TestSubAdd:
    def test_subscribes_and_sets_the_baseline(
        self, sandbox: Path, api: dict[str, Any], capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert main(["sub", "add", PLAYLIST_URL]) == 0

        out = capsys.readouterr().out
        assert "Suscrito" in out and "3 pistas" in out
        conn, _b, _a = initialize_database(db_path())
        try:
            source = SourceRepository(conn).list_subscribed()[0]
            assert source.type is SourceType.PLAYLIST
            assert source.external_id == "PLcli1234567890"
            assert len(SourceTrackRepository(conn).snapshot(source.id or 0)) == 3
            assert SuggestionRepository(conn).count_pending() == 0
            assert TrackRepository(conn).pending_count(source_id=source.id) == 3
        finally:
            conn.close()

    def test_options_are_stored(self, sandbox: Path, api: dict[str, Any], tmp_path: Path) -> None:
        assert (
            main(
                [
                    "sub",
                    "add",
                    PLAYLIST_URL,
                    "--format",
                    "m4a",
                    "--template",
                    "{artist}/{title}",
                    "--dest",
                    str(tmp_path / "música"),
                ]
            )
            == 0
        )

        conn, _b, _a = initialize_database(db_path())
        try:
            source = SourceRepository(conn).list_subscribed()[0]
            assert source.target_dir == str(tmp_path / "música")
            assert json.loads(source.options_json) == {
                "format": "m4a",
                "template": "{artist}/{title}",
            }
        finally:
            conn.close()

    def test_radio_is_rejected(
        self, sandbox: Path, api: dict[str, Any], capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert (
            main(
                [
                    "sub",
                    "add",
                    "https://music.youtube.com/watch?v=GaEG7K2xs6o&list=RDAMVMGaEG7K2xs6o",
                ]
            )
            == 2
        )
        assert "radios" in capsys.readouterr().err

    def test_track_is_rejected(
        self, sandbox: Path, api: dict[str, Any], capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert main(["sub", "add", "https://music.youtube.com/watch?v=GaEG7K2xs6o"]) == 2
        assert "playlists y álbumes" in capsys.readouterr().err

    def test_download_now_runs_the_queue(
        self,
        sandbox: Path,
        api: dict[str, Any],
        queue_spy: list[dict[str, Any]],
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        assert main(["sub", "add", PLAYLIST_URL, "--download-now"]) == 0

        assert queue_spy and queue_spy[0]["source_id"] >= 1
        assert "Suscrito" in capsys.readouterr().out

    def test_bad_format_is_a_usage_error(self, sandbox: Path, api: dict[str, Any]) -> None:
        with pytest.raises(SystemExit) as excinfo:
            main(["sub", "add", PLAYLIST_URL, "--format", "flac"])
        assert excinfo.value.code == 2


class TestDownloadSubscribe:
    def test_download_subscribe_does_not_enqueue(
        self, sandbox: Path, api: dict[str, Any], queue_spy: list[dict[str, Any]]
    ) -> None:
        assert main(["download", PLAYLIST_URL, "--subscribe"]) == 0

        assert queue_spy == []
        conn, _b, _a = initialize_database(db_path())
        try:
            assert len(SourceRepository(conn).list_subscribed()) == 1
        finally:
            conn.close()


class TestForceListDownload:
    def test_force_requeues_every_track_of_the_source(
        self,
        sandbox: Path,
        api: dict[str, Any],
        queue_spy: list[dict[str, Any]],
        tmp_path: Path,
    ) -> None:
        source_id = subscribe_playlist()
        conn, _b, _a = initialize_database(db_path())
        try:
            file = tmp_path / "uno.opus"
            file.write_bytes(b"x")
            TrackRepository(conn).mark_done("aaa11111111", file_path=str(file), when=NOW)
        finally:
            conn.close()

        assert main(["download", PLAYLIST_URL, "--force"]) == 0

        assert queue_spy
        conn, _b, _a = initialize_database(db_path())
        try:
            assert TrackRepository(conn).pending_count(source_id=source_id) == 3
            track = TrackRepository(conn).get("aaa11111111")
            assert track is not None and track.status is TrackStatus.PENDING
        finally:
            conn.close()


class TestOptionsOnPlainDownload:
    def test_download_of_a_subscribed_source_uses_its_format(
        self, sandbox: Path, api: dict[str, Any], queue_spy: list[dict[str, Any]]
    ) -> None:
        assert main(["sub", "add", PLAYLIST_URL, "--format", "m4a"]) == 0

        assert main(["download", PLAYLIST_URL]) == 0

        # La opción se resuelve **al encolar** y se persiste por pista, para que
        # sobreviva a interrupciones; la cola ya no recibe el formato como flag.
        assert queue_spy and queue_spy[0].get("audio_format") is None
        conn, _, _ = initialize_database(db_path())
        try:
            stored = TrackRepository(conn).get("aaa11111111")
        finally:
            conn.close()
        assert stored is not None and stored.audio_format == "m4a"


class TestSubListAndRemove:
    def test_list_text_and_json(
        self, sandbox: Path, api: dict[str, Any], capsys: pytest.CaptureFixture[str]
    ) -> None:
        subscribe_playlist()

        assert main(["sub", "list"]) == 0
        text = capsys.readouterr().out
        assert "Suscripciones (1)" in text and "3 pistas" in text

        assert main(["sub", "list", "--json"]) == 0
        data = json.loads(capsys.readouterr().out)
        assert data["count"] == 1
        item = data["subscriptions"][0]
        assert item["title"] == "Lista"
        assert item["tracks"] == 3
        assert item["done"] == 0
        assert item["suggestions"] == 0

    def test_remove_keeps_tracks_and_files(
        self, sandbox: Path, api: dict[str, Any], capsys: pytest.CaptureFixture[str]
    ) -> None:
        source_id = subscribe_playlist()

        assert main(["sub", "remove", str(source_id)]) == 0
        assert "No se borra ninguna pista" in capsys.readouterr().out

        conn, _b, _a = initialize_database(db_path())
        try:
            source = SourceRepository(conn).get(source_id)
            assert source is not None and source.subscribed is False
            assert TrackRepository(conn).get("aaa11111111") is not None
            assert len(SourceTrackRepository(conn).snapshot(source_id)) == 3
        finally:
            conn.close()

    def test_remove_unknown_exits_two(
        self, sandbox: Path, api: dict[str, Any], capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert main(["sub", "remove", "999"]) == 2
        assert "no existe" in capsys.readouterr().err


class TestSyncCommand:
    def test_no_news_exits_zero(
        self, sandbox: Path, api: dict[str, Any], capsys: pytest.CaptureFixture[str]
    ) -> None:
        subscribe_playlist()

        assert main(["sync"]) == 0
        out = capsys.readouterr().out
        assert "sin novedades" in out

    def test_news_in_non_interactive_mode_exit_ten(
        self, sandbox: Path, api: dict[str, Any], capsys: pytest.CaptureFixture[str]
    ) -> None:
        subscribe_playlist()
        api["listing"] = payload(*base_tracks(), entry("ddd44444444", title="Cuatro"))

        assert main(["sync"]) == 10
        out = capsys.readouterr().out
        assert "Cuatro" in out and "nueva" in out
        conn, _b, _a = initialize_database(db_path())
        try:
            assert SuggestionRepository(conn).count_pending() == 1
        finally:
            conn.close()

    def test_json_mode_prints_only_json(
        self, sandbox: Path, api: dict[str, Any], capsys: pytest.CaptureFixture[str]
    ) -> None:
        subscribe_playlist()
        api["listing"] = payload(*base_tracks(), entry("ddd44444444", title="Cuatro"))
        capsys.readouterr()  # descarta la salida de `sub add`

        assert main(["sync", "--json"]) == 10
        captured = capsys.readouterr()
        data = json.loads(captured.out)
        assert data["pending"] == 1
        assert data["sources"][0]["suggested"][0]["title"] == "Cuatro"

    def test_yes_accepts_and_runs_the_queue_with_source_options(
        self,
        sandbox: Path,
        api: dict[str, Any],
        queue_spy: list[dict[str, Any]],
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        assert main(["sub", "add", PLAYLIST_URL, "--format", "m4a"]) == 0
        api["listing"] = payload(*base_tracks(), entry("ddd44444444", title="Cuatro"))

        assert main(["sync", "--yes"]) == 0

        assert queue_spy and queue_spy[0]["audio_format"] == "m4a"
        conn, _b, _a = initialize_database(db_path())
        try:
            assert SuggestionRepository(conn).count_pending() == 0
            track = TrackRepository(conn).get("ddd44444444")
            assert track is not None and track.status is TrackStatus.PENDING
        finally:
            conn.close()
        assert "Descargando 1 novedades" in capsys.readouterr().err

    def test_dry_run_does_not_enqueue(
        self, sandbox: Path, api: dict[str, Any], capsys: pytest.CaptureFixture[str]
    ) -> None:
        subscribe_playlist()
        api["listing"] = payload(*base_tracks(), entry("ddd44444444", title="Cuatro"))
        capsys.readouterr()

        assert main(["sync", "--dry-run"]) == 10
        assert "Cuatro" in capsys.readouterr().out
        conn, _b, _a = initialize_database(db_path())
        try:
            assert SuggestionRepository(conn).count_pending() == 0
        finally:
            conn.close()

    def test_single_source_review(
        self, sandbox: Path, api: dict[str, Any], capsys: pytest.CaptureFixture[str]
    ) -> None:
        source_id = subscribe_playlist()
        api["listing"] = payload(*base_tracks(), entry("ddd44444444", title="Cuatro"))
        capsys.readouterr()

        assert main(["sync", str(source_id)]) == 10
        assert "Cuatro" in capsys.readouterr().out

    def test_unknown_target_is_a_usage_error(
        self, sandbox: Path, api: dict[str, Any], capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert main(["sync", "PLnoexiste12345"]) == 2
        assert "no es una suscripción" in capsys.readouterr().err

    def test_anomaly_exits_one(
        self, sandbox: Path, api: dict[str, Any], capsys: pytest.CaptureFixture[str]
    ) -> None:
        subscribe_playlist()
        api["listing"] = payload(base_tracks()[0], declared=3)

        assert main(["sync"]) == 1
        assert "incompleta" in capsys.readouterr().out


class TestSuggestionsCommands:
    def _with_suggestion(self, api: dict[str, Any]) -> None:
        subscribe_playlist()
        api["listing"] = payload(*base_tracks(), entry("ddd44444444", title="Cuatro"))
        assert main(["sync"]) == 10

    def test_list_suggestions(
        self, sandbox: Path, api: dict[str, Any], capsys: pytest.CaptureFixture[str]
    ) -> None:
        self._with_suggestion(api)

        assert main(["sync", "suggestions"]) == 0
        out = capsys.readouterr().out
        assert "Sugerencias pendientes (1)" in out and "Cuatro" in out

        assert main(["sync", "suggestions", "--json"]) == 0
        data = json.loads(capsys.readouterr().out)
        assert data[0]["video_id"] == "ddd44444444"

    def test_dismiss_removes_it_permanently(
        self, sandbox: Path, api: dict[str, Any], capsys: pytest.CaptureFixture[str]
    ) -> None:
        self._with_suggestion(api)

        assert main(["sync", "dismiss", "ddd44444444"]) == 0
        assert "descartadas" in capsys.readouterr().out
        assert main(["sync", "suggestions"]) == 0
        assert "No hay sugerencias" in capsys.readouterr().out
        # el siguiente sync no la resucita
        assert main(["sync"]) == 0

    def test_accept_without_run_leaves_it_queued(
        self, sandbox: Path, api: dict[str, Any], capsys: pytest.CaptureFixture[str]
    ) -> None:
        self._with_suggestion(api)

        assert main(["sync", "accept", "ddd44444444", "--no-run"]) == 0
        assert "aceptadas" in capsys.readouterr().out
        conn, _b, _a = initialize_database(db_path())
        try:
            assert SuggestionRepository(conn).count_pending() == 0
            assert TrackRepository(conn).pending_count() == 4
        finally:
            conn.close()

    def test_accept_requires_arguments(
        self, sandbox: Path, api: dict[str, Any], capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert main(["sync", "accept"]) == 2
        assert "--all" in capsys.readouterr().err


class TestQueueStatusJson:
    def test_status_json_includes_sources(
        self, sandbox: Path, api: dict[str, Any], capsys: pytest.CaptureFixture[str]
    ) -> None:
        subscribe_playlist()
        capsys.readouterr()

        assert main(["queue", "status", "--json"]) == 0
        data = json.loads(capsys.readouterr().out)
        assert data["schema_version"] == 7
        assert data["counts"]["pending"] == 3
        assert data["sources"][0]["title"] == "Lista"
        assert data["sources"][0]["tracks"] == 3
