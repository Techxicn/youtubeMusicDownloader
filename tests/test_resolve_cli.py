"""Pruebas de `ytm-dl resolve` con clientes simulados (sin red)."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest

from fakes import TRACK_ALBUM, FakeApi, load_fixture
from ytm_dl.cli import resolve_cmd
from ytm_dl.cli.main import main
from ytm_dl.config import db_path
from ytm_dl.core.resolver import Resolver
from ytm_dl.db import SCHEMA_VERSION, TrackRepository, connect
from ytm_dl.models import TrackStatus

PLAYLIST_URL = "https://music.youtube.com/playlist?list=PLnmGglTWI8qttk2Dsmftf7CW4dKvesiTq&si=x"
RADIO_URL = "https://music.youtube.com/watch?v=D_QLxj8jCF0&list=RDAMVMD_QLxj8jCF0"
TRACK_URL = "https://music.youtube.com/watch?v=GaEG7K2xs6o&drli=1"


@pytest.fixture
def playlist_api() -> FakeApi:
    return FakeApi(playlist=load_fixture("playlist.json"), album=load_fixture("album.json"))


@pytest.fixture
def patch_resolver(monkeypatch: pytest.MonkeyPatch) -> Any:
    """Sustituye la fábrica real por un Resolver con dobles y sin pausas."""

    def install(api: FakeApi, *, fallback: Any = None) -> None:
        def factory(config: Any, *, limit: int, enrich: bool, progress: Any = None) -> Resolver:
            return Resolver(
                api,
                fallback=fallback,
                config=config,
                limit=limit,
                enrich=enrich,
                progress=progress,
                sleep=lambda _seconds: None,
                rng=lambda low, high: (low + high) / 2,
                clock=lambda: 0.0,
            )

        monkeypatch.setattr(resolve_cmd, "build_resolver", factory)

    return install


class TestTableOutput:
    def test_table_and_summary(
        self,
        sandbox: Path,
        playlist_api: FakeApi,
        patch_resolver: Any,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        patch_resolver(playlist_api)

        assert main(["resolve", PLAYLIST_URL]) == 0

        out = capsys.readouterr().out
        lines = out.splitlines()
        rows = [line for line in lines if line[:4].strip().isdigit()]

        assert "Fuente: Playlist de prueba [playlist]" in out
        assert "Nº" in lines[2]
        assert "Artista" in lines[2] and "Título" in lines[2] and "Álbum" in lines[2]
        assert len(rows) == 40
        assert "The White Stripes" in out
        assert "Seven Nation Army" in out
        assert "Elephant" in out
        assert "3:53" in out
        assert "Total: 40 pistas" in out
        assert "40 sin año" not in out  # el enriquecimiento trae el año
        assert "Consultas:" in out and "desde caché" in out

    def test_progress_goes_to_stderr(
        self,
        sandbox: Path,
        playlist_api: FakeApi,
        patch_resolver: Any,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        patch_resolver(playlist_api)

        assert main(["resolve", PLAYLIST_URL]) == 0

        captured = capsys.readouterr()
        assert "resueltas 10/40" in captured.err
        assert "resueltas 40/40" in captured.err
        assert "resueltas" not in captured.out

    def test_missing_years_are_reported(
        self,
        sandbox: Path,
        playlist_api: FakeApi,
        patch_resolver: Any,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        patch_resolver(playlist_api)

        assert main(["resolve", PLAYLIST_URL, "--no-enrich"]) == 0

        out = capsys.readouterr().out
        assert "40 sin año" in out
        assert playlist_api.count("get_album") == 0

    def test_radio_limit_is_applied(
        self,
        sandbox: Path,
        patch_resolver: Any,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        api = FakeApi(watch=load_fixture("radio.json"), album=load_fixture("album.json"))
        patch_resolver(api)

        assert main(["resolve", RADIO_URL, "--limit", "5"]) == 0

        out = capsys.readouterr().out
        rows = [line for line in out.splitlines() if line[:4].strip().isdigit()]
        assert len(rows) == 5
        assert "Total: 5 pistas" in out
        assert "Recortadas 7 pistas por --limit." in out
        assert "Fuente: radio [radio]" in out

    def test_track_url(
        self, sandbox: Path, patch_resolver: Any, capsys: pytest.CaptureFixture[str]
    ) -> None:
        api = FakeApi(watch=load_fixture("watch_track.json"), album=TRACK_ALBUM)
        patch_resolver(api)

        assert main(["resolve", TRACK_URL]) == 0
        out = capsys.readouterr().out

        assert "Fuente: Mi Deseo [track]" in out
        assert "Paco Amoroso" in out
        assert "Mi Deseo" in out
        assert "2020" in out


class TestJsonOutput:
    def test_json_is_valid_and_pure(
        self,
        sandbox: Path,
        playlist_api: FakeApi,
        patch_resolver: Any,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        patch_resolver(playlist_api)

        assert main(["resolve", PLAYLIST_URL, "--json"]) == 0

        captured = capsys.readouterr()
        payload = json.loads(captured.out)

        assert payload["source"]["type"] == "playlist"
        assert payload["source"]["url"] == (
            "https://music.youtube.com/playlist?list=PLnmGglTWI8qttk2Dsmftf7CW4dKvesiTq"
        )
        assert len(payload["tracks"]) == 40
        first = payload["tracks"][0]
        assert first["video_id"] == "D_QLxj8jCF0"
        assert first["artist"] == "The White Stripes"
        assert first["album"] == "Elephant"
        assert isinstance(first["duration_s"], int)
        assert "skipped" in payload and "stats" in payload
        assert payload["saved"] is None
        assert "Fuente:" not in captured.out
        # el log (WARNING incluido) va a stderr, pero el contador de progreso no
        assert "resueltas" not in captured.err
        assert "Resolviendo" not in captured.err

    def test_json_contains_skipped_entries(
        self, sandbox: Path, patch_resolver: Any, capsys: pytest.CaptureFixture[str]
    ) -> None:
        playlist = {
            "title": "Con huecos",
            "trackCount": 2,
            "tracks": [
                {"videoId": "ok123456789", "title": "Buena"},
                {"title": "Sin id"},
            ],
        }
        patch_resolver(FakeApi(playlist=playlist))

        assert (
            main(["resolve", "https://music.youtube.com/playlist?list=PLhuecos12345", "--json"])
            == 0
        )

        payload = json.loads(capsys.readouterr().out)
        assert payload["skipped"][0]["position"] == 2
        assert "sin videoId" in payload["skipped"][0]["reason"]


class TestExitCodes:
    @pytest.mark.parametrize(
        "url",
        [
            "https://open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT",
            "https://music.youtube.com/channel/UCxuCGHaBDACUmz9Yq0sv2Nw",
            "https://music.youtube.com/watch?v=abc",
            "no es una url",
        ],
    )
    def test_unsupported_urls_exit_with_two(
        self, sandbox: Path, url: str, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert main(["resolve", url]) == 2

        captured = capsys.readouterr()
        assert captured.out == ""
        assert "No se puede procesar" in captured.err
        assert "Se aceptan enlaces" in captured.err

    def test_channel_url_explains_the_reason(self, sandbox: Path) -> None:
        code = main(["resolve", "https://music.youtube.com/channel/UCxuCGHaBDACUmz9Yq0sv2Nw"])
        assert code == 2

    def test_network_error_exits_with_one(
        self,
        sandbox: Path,
        playlist_api: FakeApi,
        patch_resolver: Any,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        playlist_api.failures["get_playlist"] = 99
        patch_resolver(playlist_api)

        assert main(["resolve", PLAYLIST_URL]) == 1
        assert "error de red" in capsys.readouterr().err

    def test_invalid_limit_is_a_usage_error(self, sandbox: Path) -> None:
        with pytest.raises(SystemExit) as excinfo:
            main(["resolve", PLAYLIST_URL, "--limit", "0"])
        assert excinfo.value.code == 2


class TestSave:
    def _db(self) -> sqlite3.Connection:
        return connect(db_path())

    def test_save_twice_is_idempotent_and_keeps_done_tracks(
        self,
        sandbox: Path,
        playlist_api: FakeApi,
        patch_resolver: Any,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        patch_resolver(playlist_api)

        assert main(["resolve", PLAYLIST_URL, "--save"]) == 0
        first = capsys.readouterr().out
        assert "Guardado: 40 nuevas, 0 actualizadas" in first

        conn = self._db()
        try:
            assert conn.execute("SELECT COUNT(*) FROM tracks").fetchone()[0] == 40
            assert conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0] == 1
            assert conn.execute("SELECT COUNT(*) FROM source_tracks").fetchone()[0] == 40
            assert conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
            source_url = conn.execute("SELECT url FROM sources").fetchone()[0]
            assert source_url == (
                "https://music.youtube.com/playlist?list=PLnmGglTWI8qttk2Dsmftf7CW4dKvesiTq"
            )
            TrackRepository(conn).update_status(
                "D_QLxj8jCF0", TrackStatus.DONE, file_path="/música/seven.opus"
            )
        finally:
            conn.close()

        assert main(["resolve", PLAYLIST_URL, "--save"]) == 0
        second = capsys.readouterr().out
        assert "Guardado: 0 nuevas, 40 actualizadas (1 ya descargadas" in second

        conn = self._db()
        try:
            assert conn.execute("SELECT COUNT(*) FROM tracks").fetchone()[0] == 40
            assert conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0] == 1
            assert conn.execute("SELECT COUNT(*) FROM source_tracks").fetchone()[0] == 40
            row = conn.execute(
                "SELECT status, file_path FROM tracks WHERE video_id = 'D_QLxj8jCF0'"
            ).fetchone()
            assert row["status"] == "done"
            assert row["file_path"] == "/música/seven.opus"
        finally:
            conn.close()

    def test_json_includes_save_summary(
        self,
        sandbox: Path,
        playlist_api: FakeApi,
        patch_resolver: Any,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        patch_resolver(playlist_api)

        assert main(["resolve", PLAYLIST_URL, "--save", "--json"]) == 0

        payload = json.loads(capsys.readouterr().out)
        assert payload["saved"]["inserted"] == 40
        assert payload["saved"]["linked"] == 40
        assert payload["saved"]["source_id"] >= 1

    def test_metadata_of_done_tracks_is_still_refreshed(
        self,
        sandbox: Path,
        playlist_api: FakeApi,
        patch_resolver: Any,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        patch_resolver(playlist_api)
        assert main(["resolve", PLAYLIST_URL, "--save"]) == 0
        capsys.readouterr()

        conn = self._db()
        try:
            TrackRepository(conn).update_status(
                "D_QLxj8jCF0", TrackStatus.DONE, file_path="/música/seven.opus"
            )
        finally:
            conn.close()

        playlist_api.payloads["get_playlist"] = _renamed_payload()

        assert main(["resolve", PLAYLIST_URL, "--save"]) == 0
        capsys.readouterr()

        conn = self._db()
        try:
            row = conn.execute(
                "SELECT title, status, file_path FROM tracks WHERE video_id = 'D_QLxj8jCF0'"
            ).fetchone()
            assert row["title"] == "Seven Nation Army (remaster)"
            assert row["status"] == "done"
            assert row["file_path"] == "/música/seven.opus"
        finally:
            conn.close()


def _renamed_payload() -> dict[str, Any]:
    payload = load_fixture("playlist.json")
    payload["tracks"] = [dict(track) for track in payload["tracks"]]
    payload["tracks"][0]["title"] = "Seven Nation Army (remaster)"
    return payload
