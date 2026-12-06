"""Pruebas de `ytm-dl download` (sin red)."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

import pytest

from fakes import TRACK_ALBUM, FakeApi, load_fixture
from ytm_dl.cli import download_cmd
from ytm_dl.cli.main import main
from ytm_dl.config import db_path
from ytm_dl.core.download import DownloadOutcome, DownloadTarget
from ytm_dl.core.errors import PermanentDownloadError, TaggerError
from ytm_dl.core.resolver import Resolver
from ytm_dl.db import TrackRepository, initialize_database
from ytm_dl.models import Track


def open_db() -> sqlite3.Connection:
    """Conexión a la BD del sandbox, con el esquema al día."""
    conn, _before, _after = initialize_database(db_path())
    return conn


TRACK_URL = "https://music.youtube.com/watch?v=GaEG7K2xs6o&drli=1"
ALBUM_URL = "https://music.youtube.com/playlist?list=OLAK5uy_nlyLo7NWbsfom-CbEH4vpxghVIaoegeYc"
PLAYLIST_URL = "https://music.youtube.com/playlist?list=PLnmGglTWI8qttk2Dsmftf7CW4dKvesiTq"


def sample_outcome(
    track: Track, *, dry_run: bool = False, skipped: bool = False
) -> DownloadOutcome:
    return DownloadOutcome(
        track=track,
        target=DownloadTarget(
            video_id=track.video_id, video_type="ATV", note=None, used_counterpart=False
        ),
        path=Path("/música/Rick/Álbum/01 - Tema.opus"),
        audio_format="opus",
        container="ogg",
        codec="opus",
        bitrate_kbps=137.55,
        duration_s=176,
        size_bytes=3_000_000,
        has_cover=True,
        cover_bytes=250_000,
        album_cover_path=Path("/música/Rick/Álbum/cover.jpg"),
        tags={"TITLE": track.title},
        warnings=["OMV: se descarga el audio de la contraparte ATV"],
        skipped=skipped,
        dry_run=dry_run,
    )


class FakeService:
    def __init__(self, *, outcome: DownloadOutcome | None = None, error: Exception | None = None):
        self.outcome = outcome
        self.error = error
        self.calls: list[dict[str, Any]] = []

    def download_one(
        self,
        video_id: str,
        *,
        audio_format: str | None = None,
        dest: Path | None = None,
        template: str | None = None,
        playlist_folder: str | None = None,
        playlist_numbering: bool | None = None,
        force: bool = False,
        dry_run: bool = False,
    ) -> DownloadOutcome:
        self.calls.append(
            {
                "video_id": video_id,
                "audio_format": audio_format,
                "dest": dest,
                "template": template,
                "playlist_folder": playlist_folder,
                "playlist_numbering": playlist_numbering,
                "force": force,
                "dry_run": dry_run,
            }
        )
        if self.error is not None:
            raise self.error
        assert self.outcome is not None
        return self.outcome


@pytest.fixture
def patched(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Permite instalar el resolutor y el servicio falsos."""
    state: dict[str, Any] = {"service": FakeService(), "configs": []}

    def install_service(service: FakeService) -> None:
        state["service"] = service

        def factory(conn: sqlite3.Connection, config: Any) -> FakeService:
            state["configs"].append(config)
            return service

        monkeypatch.setattr(download_cmd, "build_service", factory)

    def install_resolver(api: FakeApi) -> None:
        def factory(config: Any, *, limit: int, enrich: bool, progress: Any = None) -> Resolver:
            return Resolver(api, config=config, limit=limit, enrich=enrich, sleep=lambda _s: None)

        monkeypatch.setattr(download_cmd, "build_resolver", factory)

    state["install_service"] = install_service
    state["install_resolver"] = install_resolver
    return state


class TestTracksFromUrl:
    def test_url_is_resolved_saved_and_downloaded(
        self, sandbox: Path, patched: dict[str, Any], capsys: pytest.CaptureFixture[str]
    ) -> None:
        track = Track(
            video_id="GaEG7K2xs6o",
            title="Mi Deseo",
            artist="Paco Amoroso",
            album="Mi Deseo/Las Vegas Strip",
            year=2020,
            duration_s=176,
        )
        service = FakeService(outcome=sample_outcome(track))
        patched["install_service"](service)
        patched["install_resolver"](
            FakeApi(watch=load_fixture("watch_track.json"), album=TRACK_ALBUM)
        )

        assert main(["download", TRACK_URL]) == 0

        out = capsys.readouterr().out
        assert "✔ Descargada:" in out
        assert "audio:   opus (ogg, 137.6 kbps) · 2:56 · 2.9 MiB" in out
        assert "portada: sí" in out
        assert "fuente:  ATV → GaEG7K2xs6o" in out
        assert service.calls[0]["video_id"] == "GaEG7K2xs6o"

    def test_track_is_persisted_after_resolving(
        self, sandbox: Path, patched: dict[str, Any]
    ) -> None:
        track = Track(video_id="GaEG7K2xs6o", title="Mi Deseo")
        patched["install_service"](FakeService(outcome=sample_outcome(track)))
        patched["install_resolver"](
            FakeApi(watch=load_fixture("watch_track.json"), album=TRACK_ALBUM)
        )

        assert main(["download", TRACK_URL]) == 0

        conn = open_db()
        try:
            stored = TrackRepository(conn).get("GaEG7K2xs6o")
            assert stored is not None
            assert stored.title == "Mi Deseo"
            assert conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0] == 1
        finally:
            conn.close()


class TestTracksFromDatabase:
    def _insert(self, track: Track) -> None:
        conn = open_db()
        try:
            TrackRepository(conn).insert(track)
        finally:
            conn.close()

    def test_video_id_present_in_database(
        self, sandbox: Path, patched: dict[str, Any], capsys: pytest.CaptureFixture[str]
    ) -> None:
        track = Track(video_id="GaEG7K2xs6o", title="Mi Deseo")
        self._insert(track)
        service = FakeService(outcome=sample_outcome(track))
        patched["install_service"](service)

        assert main(["download", "GaEG7K2xs6o"]) == 0
        assert service.calls[0]["video_id"] == "GaEG7K2xs6o"
        assert "Descargada" in capsys.readouterr().out

    def test_unknown_video_id_exits_two(
        self, sandbox: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert main(["download", "zzzzzzzzzzz"]) == 2
        assert "no está en la base de datos" in capsys.readouterr().err

    def test_garbage_target_exits_two(
        self, sandbox: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert main(["download", "esto no es nada"]) == 2
        assert "no es ni una URL" in capsys.readouterr().err


class TestLists:
    """Desde la fase 4, álbum/playlist/radio van a la cola de esa fuente."""

    @pytest.fixture
    def queue_spy(self, monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
        calls: list[dict[str, Any]] = []

        def fake_execute(conn: Any, config: Any, **kwargs: Any) -> int:
            calls.append({"config": config, **kwargs})
            return 0

        monkeypatch.setattr(download_cmd, "execute_queue", fake_execute)
        return calls

    def test_playlist_goes_to_the_queue(
        self,
        sandbox: Path,
        patched: dict[str, Any],
        queue_spy: list[dict[str, Any]],
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        patched["install_resolver"](
            FakeApi(playlist=load_fixture("playlist.json"), album=load_fixture("album.json"))
        )

        assert main(["download", PLAYLIST_URL]) == 0

        assert queue_spy and queue_spy[0]["source_id"] >= 1
        assert "Playlist de prueba" in capsys.readouterr().err

    def test_album_goes_to_the_queue(
        self, sandbox: Path, patched: dict[str, Any], queue_spy: list
    ) -> None:
        patched["install_resolver"](
            FakeApi(playlist=load_fixture("album_playlist.json"), album=load_fixture("album.json"))
        )

        assert main(["download", ALBUM_URL]) == 0
        assert queue_spy and queue_spy[0]["source_id"] >= 1

    def test_dry_run_does_not_run_the_queue(
        self,
        sandbox: Path,
        patched: dict[str, Any],
        queue_spy: list[dict[str, Any]],
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        patched["install_resolver"](
            FakeApi(playlist=load_fixture("playlist.json"), album=load_fixture("album.json"))
        )

        assert main(["download", PLAYLIST_URL, "--dry-run"]) == 0

        out = capsys.readouterr().out
        assert "Simulación (--dry-run)" in out
        assert "por descargar: 40" in out
        assert "espacio:" in out
        assert queue_spy == []

    def test_other_domain_exits_two(
        self, sandbox: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert main(["download", "https://open.spotify.com/track/abc"]) == 2
        assert "No se puede procesar" in capsys.readouterr().err


class TestOptions:
    def test_dry_run_is_forwarded(
        self, sandbox: Path, patched: dict[str, Any], capsys: pytest.CaptureFixture[str]
    ) -> None:
        track = Track(video_id="GaEG7K2xs6o", title="Mi Deseo")
        self_insert = TrackRepository
        conn = open_db()
        try:
            self_insert(conn).insert(track)
        finally:
            conn.close()
        patched["install_service"](FakeService(outcome=sample_outcome(track, dry_run=True)))

        assert main(["download", "GaEG7K2xs6o", "--dry-run"]) == 0

        out = capsys.readouterr().out
        assert "Simulación (--dry-run)" in out
        assert "etiquetas:" in out

    def test_force_and_format_are_forwarded(self, sandbox: Path, patched: dict[str, Any]) -> None:
        track = Track(video_id="GaEG7K2xs6o", title="Mi Deseo")
        conn = open_db()
        try:
            TrackRepository(conn).insert(track)
        finally:
            conn.close()
        service = FakeService(outcome=sample_outcome(track))
        patched["install_service"](service)

        assert main(["download", "GaEG7K2xs6o", "--force", "--format", "m4a"]) == 0
        assert service.calls[0]["force"] is True
        assert service.calls[0]["audio_format"] == "m4a"

    def test_dest_is_applied_to_the_config(
        self, sandbox: Path, patched: dict[str, Any], tmp_path: Path
    ) -> None:
        track = Track(video_id="GaEG7K2xs6o", title="Mi Deseo")
        conn = open_db()
        try:
            TrackRepository(conn).insert(track)
        finally:
            conn.close()
        patched["install_service"](FakeService(outcome=sample_outcome(track)))
        destino = tmp_path / "otra"
        destino.mkdir()

        assert main(["download", "GaEG7K2xs6o", "--dest", str(destino)]) == 0
        assert patched["configs"][0].music_dir == destino

    def test_dest_and_template_reach_the_download(
        self, sandbox: Path, patched: dict[str, Any], tmp_path: Path
    ) -> None:
        track = Track(video_id="GaEG7K2xs6o", title="Mi Deseo")
        conn = open_db()
        try:
            TrackRepository(conn).insert(track)
        finally:
            conn.close()
        service = FakeService(outcome=sample_outcome(track))
        patched["install_service"](service)
        destino = tmp_path / "elegida"
        destino.mkdir()

        assert (
            main(
                [
                    "download",
                    "GaEG7K2xs6o",
                    "--dest",
                    str(destino),
                    "--template",
                    "{artist}/{title}",
                    "--format",
                    "m4a",
                ]
            )
            == 0
        )
        call = service.calls[0]
        assert call["dest"] == destino
        assert call["template"] == "{artist}/{title}"
        assert call["audio_format"] == "m4a"

    def test_relative_dest_is_rejected(
        self, sandbox: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert main(["download", "GaEG7K2xs6o", "--dest", "relativa"]) == 2
        assert "ruta absoluta" in capsys.readouterr().err

    def test_skipped_track_is_reported(
        self, sandbox: Path, patched: dict[str, Any], capsys: pytest.CaptureFixture[str]
    ) -> None:
        track = Track(video_id="GaEG7K2xs6o", title="Mi Deseo")
        conn = open_db()
        try:
            TrackRepository(conn).insert(track)
        finally:
            conn.close()
        patched["install_service"](FakeService(outcome=sample_outcome(track, skipped=True)))

        assert main(["download", "GaEG7K2xs6o"]) == 0
        out = capsys.readouterr().out
        assert "Ya descargada" in out
        assert "--force" in out


class TestFailures:
    def test_download_error_exits_one(
        self, sandbox: Path, patched: dict[str, Any], capsys: pytest.CaptureFixture[str]
    ) -> None:
        track = Track(video_id="GaEG7K2xs6o", title="Mi Deseo")
        conn = open_db()
        try:
            TrackRepository(conn).insert(track)
        finally:
            conn.close()
        patched["install_service"](FakeService(error=PermanentDownloadError("Video unavailable")))

        assert main(["download", "GaEG7K2xs6o"]) == 1
        assert "Video unavailable" in capsys.readouterr().err

    def test_tagger_error_exits_one(
        self, sandbox: Path, patched: dict[str, Any], capsys: pytest.CaptureFixture[str]
    ) -> None:
        track = Track(video_id="GaEG7K2xs6o", title="Mi Deseo")
        conn = open_db()
        try:
            TrackRepository(conn).insert(track)
        finally:
            conn.close()
        patched["install_service"](FakeService(error=TaggerError("mutagen roto")))

        assert main(["download", "GaEG7K2xs6o"]) == 1
        assert "etiquetado" in capsys.readouterr().err
