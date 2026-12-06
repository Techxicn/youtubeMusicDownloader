"""Pruebas del servicio de descarga: estados, ATV/OMV/UGC, fallos y atomicidad."""

from __future__ import annotations

import sqlite3
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from ytm_dl.config import Config
from ytm_dl.core.download import DownloadService, choose_target
from ytm_dl.core.downloader import AudioDownload, RawDownload
from ytm_dl.core.errors import PermanentDownloadError, TaggerError, TransientDownloadError
from ytm_dl.core.tagger import TagResult
from ytm_dl.db import TrackRepository
from ytm_dl.models import Track, TrackStatus, utcnow


class FakeDownloader:
    def __init__(self, *, music_dir: Path, fail: Exception | None = None) -> None:
        self.music_dir = music_dir
        self.fail = fail
        self.calls: list[dict[str, Any]] = []

    def workdir_for(self, video_id: str) -> Path:
        return self.music_dir / ".ytm-dl-tmp" / video_id

    def download(
        self,
        video_id: str,
        *,
        audio_format: str,
        expected_duration_s: int | None,
        workdir: Path,
        progress: Any = None,
        cancel_event: Any = None,
    ) -> AudioDownload:
        self.calls.append(
            {
                "video_id": video_id,
                "audio_format": audio_format,
                "expected_duration_s": expected_duration_s,
                "workdir": workdir,
            }
        )
        if self.fail is not None:
            raise self.fail
        workdir.mkdir(parents=True, exist_ok=True)
        path = workdir / "audio.opus"
        path.write_bytes(b"audio falso")
        return AudioDownload(
            path=path,
            audio_format="opus",
            container="ogg",
            codec="opus",
            bitrate_kbps=137.55,
            duration_s=176,
            size_bytes=len(b"audio falso"),
            source=RawDownload(
                path=workdir / "origen.webm",
                video_id=video_id,
                format_id="251",
                ext="webm",
                acodec="opus",
                abr=137.55,
                asr=48000,
                duration_s=176.0,
                filesize=1_000,
            ),
            remuxed=True,
            format_fallback=False,
        )


class FakeTagger:
    def __init__(self, *, fail: Exception | None = None) -> None:
        self.calls: list[tuple[Path, Track, bytes | None]] = []
        self.fail = fail

    def __call__(self, path: Path, track: Track, *, cover: bytes | None = None) -> TagResult:
        self.calls.append((path, track, cover))
        if self.fail is not None:
            raise self.fail
        return TagResult(
            path=path,
            container="ogg",
            fields={"title": track.title},
            track_number=track.track_number,
            has_cover=cover is not None,
            cover_bytes=len(cover or b""),
        )


class FakeCovers:
    def __init__(self, *, data: bytes | None = b"jpeg-falso") -> None:
        self.data = data
        self.calls: list[str] = []

    def get(self, url: str | None) -> bytes | None:
        if url:
            self.calls.append(url)
        return self.data


def make_track(**overrides: Any) -> Track:
    base = Track(
        video_id="dQw4w9WgXcQ",
        title="Never Gonna Give You Up",
        artist="Rick Astley",
        album="Whenever You Need Somebody",
        album_artist="Rick Astley",
        year=1987,
        duration_s=176,
        track_number=1,
        cover_url="https://example.invalid/cover=w1200-h1200-l90-rj",
        video_type="ATV",
    )
    return replace(base, **overrides)


@pytest.fixture
def service(
    memory_db: sqlite3.Connection, music_dir: Path
) -> tuple[DownloadService, FakeDownloader, FakeTagger, FakeCovers]:
    downloader = FakeDownloader(music_dir=music_dir)
    tagger = FakeTagger()
    covers = FakeCovers()
    svc = DownloadService(
        memory_db,
        Config(music_dir=music_dir),
        downloader=downloader,  # type: ignore[arg-type]
        covers=covers,  # type: ignore[arg-type]
        tagger=tagger,  # type: ignore[arg-type]
    )
    TrackRepository(memory_db).insert(make_track())
    return svc, downloader, tagger, covers


class TestChooseTarget:
    def test_atv_is_downloaded_as_is(self) -> None:
        target = choose_target(make_track(video_type="ATV"))
        assert target.video_id == "dQw4w9WgXcQ"
        assert target.note is None

    def test_omv_with_counterpart_uses_the_atv_audio(self) -> None:
        target = choose_target(make_track(video_type="OMV", counterpart_video_id="atv11111111"))
        assert target.video_id == "atv11111111"
        assert target.used_counterpart is True
        assert target.note and "contraparte" in target.note

    def test_omv_without_counterpart_is_downloaded_with_a_note(self) -> None:
        target = choose_target(make_track(video_type="OMV"))
        assert target.video_id == "dQw4w9WgXcQ"
        assert target.used_counterpart is False
        assert target.note and "sin contraparte" in target.note

    def test_ugc_is_flagged(self) -> None:
        target = choose_target(make_track(video_type="UGC"))
        assert target.note and "UGC" in target.note


class TestDownloadOne:
    def test_success_updates_the_database(
        self, memory_db: sqlite3.Connection, service: Any
    ) -> None:
        svc, downloader, tagger, covers = service

        outcome = svc.download_one("dQw4w9WgXcQ")

        assert outcome.skipped is False
        assert outcome.path is not None and outcome.path.exists()
        assert str(outcome.path) == memory_db.execute("SELECT file_path FROM tracks").fetchone()[0]
        assert outcome.audio_format == "opus"
        assert outcome.has_cover is True
        assert outcome.album_cover_path is not None and outcome.album_cover_path.exists()

        stored = TrackRepository(memory_db).get("dQw4w9WgXcQ")
        assert stored is not None
        assert stored.status is TrackStatus.DONE
        assert stored.error_msg is None
        assert stored.downloaded_video_id == "dQw4w9WgXcQ"
        assert stored.attempts == 0

        assert downloader.calls[0]["expected_duration_s"] == 176
        assert downloader.calls[0]["audio_format"] == "opus"
        assert len(tagger.calls) == 1
        assert covers.calls == ["https://example.invalid/cover=w1200-h1200-l90-rj"]

    def test_workdir_and_tmp_root_are_cleaned_up(self, service: Any, music_dir: Path) -> None:
        svc, _downloader, _tagger, _covers = service
        svc.download_one("dQw4w9WgXcQ")
        assert not (music_dir / ".ytm-dl-tmp").exists()

    def test_singles_folder_gets_no_album_cover(
        self, memory_db: sqlite3.Connection, music_dir: Path
    ) -> None:
        svc = DownloadService(
            memory_db,
            Config(music_dir=music_dir),
            downloader=FakeDownloader(music_dir=music_dir),  # type: ignore[arg-type]
            covers=FakeCovers(),  # type: ignore[arg-type]
            tagger=FakeTagger(),  # type: ignore[arg-type]
        )
        TrackRepository(memory_db).insert(make_track(album=None, album_artist=None, year=None))

        outcome = svc.download_one("dQw4w9WgXcQ")

        assert outcome.path is not None
        assert outcome.path.parent.name == "Sencillos"
        assert outcome.has_cover is True  # incrustada en el archivo
        assert outcome.album_cover_path is None
        assert not (outcome.path.parent / "cover.jpg").exists()

    def test_done_track_is_skipped(self, service: Any) -> None:
        svc, downloader, _tagger, _covers = service
        first = svc.download_one("dQw4w9WgXcQ")
        second = svc.download_one("dQw4w9WgXcQ")

        assert second.skipped is True
        assert second.path == first.path
        assert len(downloader.calls) == 1

    def test_force_downloads_again(self, service: Any) -> None:
        svc, downloader, _tagger, _covers = service
        svc.download_one("dQw4w9WgXcQ")
        svc.download_one("dQw4w9WgXcQ", force=True)
        assert len(downloader.calls) == 2

    def test_missing_file_is_downloaded_again(
        self, memory_db: sqlite3.Connection, service: Any
    ) -> None:
        svc, downloader, _tagger, _covers = service
        outcome = svc.download_one("dQw4w9WgXcQ")
        outcome.path.unlink()  # type: ignore[union-attr]

        again = svc.download_one("dQw4w9WgXcQ")

        assert again.skipped is False
        assert len(downloader.calls) == 2

    def test_omv_downloads_the_counterpart(
        self, memory_db: sqlite3.Connection, music_dir: Path
    ) -> None:
        TrackRepository(memory_db).insert(
            make_track(video_type="OMV", counterpart_video_id="atv99999999")
        )
        downloader = FakeDownloader(music_dir=music_dir)
        svc = DownloadService(
            memory_db,
            Config(music_dir=music_dir),
            downloader=downloader,  # type: ignore[arg-type]
            covers=FakeCovers(),  # type: ignore[arg-type]
            tagger=FakeTagger(),  # type: ignore[arg-type]
        )

        outcome = svc.download_one("dQw4w9WgXcQ")

        assert downloader.calls[0]["video_id"] == "atv99999999"
        assert outcome.target.used_counterpart is True
        assert outcome.warnings == []  # la nota de fuente no se duplica como aviso
        stored = TrackRepository(memory_db).get("dQw4w9WgXcQ")
        assert stored is not None
        assert stored.downloaded_video_id == "atv99999999"
        assert stored.source_note and "contraparte" in stored.source_note

    def test_transient_error_marks_error_and_propagates(
        self, memory_db: sqlite3.Connection, music_dir: Path
    ) -> None:
        downloader = FakeDownloader(
            music_dir=music_dir, fail=TransientDownloadError("HTTP Error 503")
        )
        svc = DownloadService(
            memory_db,
            Config(music_dir=music_dir),
            downloader=downloader,  # type: ignore[arg-type]
            covers=FakeCovers(),  # type: ignore[arg-type]
            tagger=FakeTagger(),  # type: ignore[arg-type]
        )
        TrackRepository(memory_db).insert(make_track())

        with pytest.raises(TransientDownloadError):
            svc.download_one("dQw4w9WgXcQ")

        stored = TrackRepository(memory_db).get("dQw4w9WgXcQ")
        assert stored is not None
        assert stored.status is TrackStatus.ERROR
        assert stored.attempts == 1
        assert stored.error_msg and "503" in stored.error_msg
        assert stored.file_path is None
        assert not downloader.workdir_for("dQw4w9WgXcQ").exists()

    def test_tagger_error_marks_error(self, memory_db: sqlite3.Connection, music_dir: Path) -> None:
        svc = DownloadService(
            memory_db,
            Config(music_dir=music_dir),
            downloader=FakeDownloader(music_dir=music_dir),  # type: ignore[arg-type]
            covers=FakeCovers(),  # type: ignore[arg-type]
            tagger=FakeTagger(fail=TaggerError("mutagen roto")),  # type: ignore[arg-type]
        )
        TrackRepository(memory_db).insert(make_track())

        with pytest.raises(TaggerError):
            svc.download_one("dQw4w9WgXcQ")

        stored = TrackRepository(memory_db).get("dQw4w9WgXcQ")
        assert stored is not None
        assert stored.status is TrackStatus.ERROR
        assert stored.error_msg and "mutagen roto" in stored.error_msg

    def test_cover_failure_does_not_block_the_audio(
        self, memory_db: sqlite3.Connection, music_dir: Path
    ) -> None:
        svc = DownloadService(
            memory_db,
            Config(music_dir=music_dir),
            downloader=FakeDownloader(music_dir=music_dir),  # type: ignore[arg-type]
            covers=FakeCovers(data=None),  # type: ignore[arg-type]
            tagger=FakeTagger(),  # type: ignore[arg-type]
        )
        TrackRepository(memory_db).insert(make_track())

        outcome = svc.download_one("dQw4w9WgXcQ")

        assert outcome.path is not None and outcome.path.exists()
        assert outcome.has_cover is False
        assert outcome.album_cover_path is None
        assert any("sin portada" in warning for warning in outcome.warnings)

    def test_collision_with_another_track_gets_the_video_id(
        self, memory_db: sqlite3.Connection, music_dir: Path
    ) -> None:
        tracks = TrackRepository(memory_db)
        tracks.insert(make_track(video_id="aaaaaaaaaaa", title="Misma canción"))
        other = make_track(video_id="bbbbbbbbbbb", title="Misma canción")
        tracks.insert(other)
        # El otro archivo ya está en la ruta que produciría esta pista.
        clash = (
            music_dir
            / "Rick Astley"
            / "Whenever You Need Somebody (1987)"
            / ("01 - Misma canción.opus")
        )
        other = tracks.get("bbbbbbbbbbb")
        assert other is not None
        tracks.update_status("bbbbbbbbbbb", TrackStatus.DONE, file_path=str(clash))
        clash.parent.mkdir(parents=True, exist_ok=True)
        clash.write_bytes(b"otra pista")

        svc = DownloadService(
            memory_db,
            Config(music_dir=music_dir),
            downloader=FakeDownloader(music_dir=music_dir),  # type: ignore[arg-type]
            covers=FakeCovers(),  # type: ignore[arg-type]
            tagger=FakeTagger(),  # type: ignore[arg-type]
        )
        outcome = svc.download_one("aaaaaaaaaaa")

        assert outcome.path is not None
        assert outcome.path != clash
        assert "[aaaaaaaaaaa]" in outcome.path.name
        assert clash.read_bytes() == b"otra pista"

    def test_dest_override(
        self, memory_db: sqlite3.Connection, music_dir: Path, tmp_path: Path
    ) -> None:
        alt = tmp_path / "otra-música"
        alt.mkdir()
        downloader = FakeDownloader(music_dir=alt)
        svc = DownloadService(
            memory_db,
            Config(music_dir=music_dir),
            downloader=downloader,  # type: ignore[arg-type]
            covers=FakeCovers(),  # type: ignore[arg-type]
            tagger=FakeTagger(),  # type: ignore[arg-type]
        )
        TrackRepository(memory_db).insert(make_track())

        outcome = svc.download_one("dQw4w9WgXcQ", dest=alt)

        assert outcome.path is not None
        assert alt in outcome.path.parents

    def test_dry_run_does_not_touch_anything(
        self, memory_db: sqlite3.Connection, service: Any
    ) -> None:
        svc, downloader, tagger, covers = service

        outcome = svc.download_one("dQw4w9WgXcQ", dry_run=True)

        assert outcome.dry_run is True
        assert outcome.path is not None
        assert outcome.path.name == "01 - Never Gonna Give You Up.opus"
        assert outcome.tags["TITLE"] == "Never Gonna Give You Up"
        assert downloader.calls == []
        assert tagger.calls == []
        assert covers.calls == []
        stored = TrackRepository(memory_db).get("dQw4w9WgXcQ")
        assert stored is not None
        assert stored.status is TrackStatus.PENDING

    def test_unknown_track_is_permanent_error(
        self, memory_db: sqlite3.Connection, music_dir: Path
    ) -> None:
        svc = DownloadService(
            memory_db,
            Config(music_dir=music_dir),
            downloader=FakeDownloader(music_dir=music_dir),  # type: ignore[arg-type]
        )
        with pytest.raises(PermanentDownloadError, match="no está en la base de datos"):
            svc.download_one("no-existe")


class TestForceRedownload:
    def test_stale_file_is_removed_when_the_path_changes(
        self,
        service: tuple[Any, Any, Any, Any],
        music_dir: Path,
    ) -> None:
        svc = service[0]
        old = music_dir / "Sencillos" / "viejo.opus"
        old.parent.mkdir(parents=True, exist_ok=True)
        old.write_bytes(b"viejo")
        TrackRepository(svc.conn).mark_done("dQw4w9WgXcQ", file_path=str(old), when=utcnow())

        outcome = svc.download_one("dQw4w9WgXcQ", force=True)

        assert outcome.path is not None and outcome.path != old
        assert outcome.path.exists()
        assert not old.exists()

    def test_stale_file_outside_music_dir_is_kept(
        self,
        service: tuple[Any, Any, Any, Any],
        music_dir: Path,
        tmp_path: Path,
    ) -> None:
        svc = service[0]
        outside = tmp_path / "fuera.opus"
        outside.write_bytes(b"ajeno")
        TrackRepository(svc.conn).mark_done("dQw4w9WgXcQ", file_path=str(outside), when=utcnow())

        outcome = svc.download_one("dQw4w9WgXcQ", force=True)

        assert outside.exists()
        assert any("archivo anterior fuera del destino" in warning for warning in outcome.warnings)
