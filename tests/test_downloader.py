"""Pruebas de la descarga: clasificación de errores, remux y verificación (sin red)."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any

import pytest

from ytm_dl.core.downloader import (
    DURATION_TOLERANCE_S,
    AudioDownload,
    Downloader,
    MediaInfo,
    RawDownload,
    classify_download_error,
    probe_media,
    remux_to_ogg,
)
from ytm_dl.core.errors import PermanentDownloadError, TransientDownloadError


def completed(returncode: int = 0, stdout: str = "", stderr: str = "") -> Any:
    return subprocess.CompletedProcess(
        args=["x"], returncode=returncode, stdout=stdout, stderr=stderr
    )


class FakeClient:
    """Escribe un archivo falso y devuelve lo que diría `yt-dlp`."""

    def __init__(
        self,
        *,
        ext: str = "webm",
        acodec: str = "opus",
        abr: float = 137.55,
        duration: float = 176.0,
        error: Exception | None = None,
        creates: bool = True,
    ) -> None:
        self.ext = ext
        self.acodec = acodec
        self.abr = abr
        self.duration = duration
        self.error = error
        self.creates = creates
        self.calls: list[tuple[str, str, Path]] = []

    def fetch(
        self,
        video_id: str,
        *,
        audio_format: str,
        out_dir: Path,
        progress: Any = None,
        cancel_event: Any = None,
    ) -> RawDownload:
        self.calls.append((video_id, audio_format, out_dir))
        if self.error is not None:
            raise self.error
        path = out_dir / f"{video_id}.{self.ext}"
        if self.creates:
            path.write_bytes(b"\x00" * 2048)
            return RawDownload(
                path=path,
                video_id=video_id,
                format_id="251",
                ext=self.ext,
                acodec=self.acodec,
                abr=self.abr,
                asr=48000,
                duration_s=self.duration,
                filesize=2048,
            )
        return RawDownload(
            path=path,
            video_id=video_id,
            format_id="251",
            ext=self.ext,
            acodec=self.acodec,
            abr=self.abr,
            asr=48000,
            duration_s=self.duration,
            filesize=0,
        )


class RecordingRemux:
    def __init__(self, *, fail: bool = False) -> None:
        self.calls: list[tuple[Path, Path, str, Any]] = []
        self.fail = fail

    def __call__(self, source: Path, target: Path, *, ffmpeg: str, run: Any) -> None:
        self.calls.append((source, target, ffmpeg, run))
        if self.fail:
            raise PermanentDownloadError("ffmpeg no pudo remuxear a Ogg: error simulado")
        target.write_bytes(source.read_bytes() + b"ogg")


def fake_probe_factory(
    *,
    codec: str = "opus",
    duration: float = 176.0,
    bitrate: float = 135.75,
    has_video: bool = False,
) -> Any:
    def probe(path: Path, *, ffprobe: str = "ffprobe", run: Any = None) -> MediaInfo:
        return MediaInfo(
            container="ogg" if codec == "opus" else "mov,mp4,m4a",
            codec=codec,
            duration_s=duration,
            bitrate_kbps=bitrate,
            sample_rate=48000,
            has_video=has_video,
        )

    return probe


class TestClassification:
    @pytest.mark.parametrize(
        "message",
        [
            "HTTP Error 503: Service Unavailable",
            "HTTP Error 429: Too Many Requests",
            "The read operation timed out",
            "Connection reset by peer",
            "Unable to download webpage: <urlopen error [Errno 101]>",
            "algo raro sin pistas",
        ],
    )
    def test_transient(self, message: str) -> None:
        assert classify_download_error(message) is TransientDownloadError

    @pytest.mark.parametrize(
        "message",
        [
            "Private video. Sign in if you've been granted access",
            "Video unavailable",
            "This video is not available in your country",
            "The uploader has not made this video available in your country",
            "Requested format is not available",
            "No video formats found",
            "Video does not exist",
        ],
    )
    def test_permanent(self, message: str) -> None:
        assert classify_download_error(message) is PermanentDownloadError

    def test_503_wins_over_unavailable(self) -> None:
        assert classify_download_error("HTTP Error 503: Service Unavailable") is (
            TransientDownloadError
        )


class TestProbe:
    def test_parses_ffprobe_json(self, tmp_path: Path) -> None:
        payload = {
            "streams": [
                {"codec_type": "audio", "codec_name": "opus", "sample_rate": "48000"},
            ],
            "format": {"format_name": "ogg", "duration": "175.62", "bit_rate": "135755"},
        }
        captured: list[list[str]] = []

        def run(command: list[str], **kwargs: Any) -> Any:
            captured.append(command)
            return completed(stdout=json.dumps(payload))

        info = probe_media(tmp_path / "a.opus", run=run)

        assert info.codec == "opus"
        assert info.container == "ogg"
        assert info.duration_s == pytest.approx(175.62)
        assert info.bitrate_kbps == pytest.approx(135.75)
        assert info.sample_rate == 48000
        assert info.has_video is False
        assert captured[0][0] == "ffprobe"
        assert "-show_streams" in captured[0]

    def test_detects_video_stream(self, tmp_path: Path) -> None:
        payload = {
            "streams": [
                {"codec_type": "audio", "codec_name": "aac"},
                {"codec_type": "video", "codec_name": "h264"},
            ],
            "format": {"format_name": "mp4", "duration": "10"},
        }

        def run(command: list[str], **kwargs: Any) -> Any:
            return completed(stdout=json.dumps(payload))

        assert probe_media(tmp_path / "a.m4a", run=run).has_video is True

    def test_attached_cover_is_not_counted_as_video(self, tmp_path: Path) -> None:
        payload = {
            "streams": [
                {"codec_type": "audio", "codec_name": "opus"},
                {"codec_type": "video", "codec_name": "mjpeg", "disposition": {"attached_pic": 1}},
            ],
            "format": {"format_name": "ogg", "duration": "10"},
        }

        def run(command: list[str], **kwargs: Any) -> Any:
            return completed(stdout=json.dumps(payload))

        assert probe_media(tmp_path / "a.opus", run=run).has_video is False

    def test_failure_is_permanent(self, tmp_path: Path) -> None:
        def run(command: list[str], **kwargs: Any) -> Any:
            return completed(returncode=1, stderr="Invalid data found")

        with pytest.raises(PermanentDownloadError, match="ffprobe no pudo leer"):
            probe_media(tmp_path / "roto.opus", run=run)

    def test_file_without_audio_is_permanent(self, tmp_path: Path) -> None:
        def run(command: list[str], **kwargs: Any) -> Any:
            return completed(stdout=json.dumps({"streams": [], "format": {}}))

        with pytest.raises(PermanentDownloadError, match="no tiene ninguna pista de audio"):
            probe_media(tmp_path / "sin_audio.mkv", run=run)

    def test_garbage_json_is_permanent(self, tmp_path: Path) -> None:
        def run(command: list[str], **kwargs: Any) -> Any:
            return completed(stdout="no soy json")

        with pytest.raises(PermanentDownloadError, match="ilegible"):
            probe_media(tmp_path / "x.opus", run=run)


class TestRemux:
    def test_command_copies_the_audio_stream(self, tmp_path: Path) -> None:
        source = tmp_path / "in.webm"
        target = tmp_path / "out.opus"
        source.write_bytes(b"datos")
        captured: list[list[str]] = []

        def run(command: list[str], **kwargs: Any) -> Any:
            captured.append(command)
            target.write_bytes(b"datos")
            return completed()

        remux_to_ogg(source, target, run=run)

        command = captured[0]
        assert command[0] == "ffmpeg"
        assert "-c:a" in command and command[command.index("-c:a") + 1] == "copy"
        assert "-vn" in command
        assert "libopus" not in command
        assert str(source) in command and str(target) in command

    def test_failure_raises_permanent(self, tmp_path: Path) -> None:
        def run(command: list[str], **kwargs: Any) -> Any:
            return completed(returncode=1, stderr="Error while opening encoder")

        with pytest.raises(PermanentDownloadError, match="no pudo remuxear"):
            remux_to_ogg(tmp_path / "in.webm", tmp_path / "out.opus", run=run)

    def test_missing_binary_is_permanent(self, tmp_path: Path) -> None:
        def run(command: list[str], **kwargs: Any) -> Any:
            raise FileNotFoundError("ffmpeg")

        with pytest.raises(PermanentDownloadError, match="no se encontró"):
            remux_to_ogg(tmp_path / "in.webm", tmp_path / "out.opus", run=run)


class TestDownloader:
    def make(self, music_dir: Path, client: Any, **kwargs: Any) -> Downloader:
        return Downloader(
            music_dir=music_dir,
            client=client,
            probe=kwargs.pop("probe", fake_probe_factory()),
            remux=kwargs.pop("remux", RecordingRemux()),
            **kwargs,
        )

    def test_opus_webm_is_remuxed_to_ogg(self, music_dir: Path) -> None:
        client = FakeClient()
        remux = RecordingRemux()
        downloader = self.make(music_dir, client, remux=remux)

        result = downloader.download("GaEG7K2xs6o", expected_duration_s=176)

        assert isinstance(result, AudioDownload)
        assert result.path.name == "audio.opus"
        assert result.audio_format == "opus"
        assert result.codec == "opus"
        assert result.remuxed is True
        assert result.format_fallback is False
        assert result.duration_s == 176
        assert result.size_bytes > 0
        assert len(remux.calls) == 1
        assert client.calls[0][1] == "opus"

    def test_m4a_is_not_remuxed(self, music_dir: Path) -> None:
        client = FakeClient(ext="m4a", acodec="mp4a.40.2", abr=129.6)
        remux = RecordingRemux()
        downloader = self.make(
            music_dir, client, remux=remux, probe=fake_probe_factory(codec="aac")
        )

        result = downloader.download("GaEG7K2xs6o", audio_format="m4a", expected_duration_s=176)

        assert result.path.name == "audio.m4a"
        assert result.audio_format == "m4a"
        assert result.codec == "aac"
        assert result.remuxed is False
        assert remux.calls == []

    def test_fallback_when_the_preferred_format_is_missing(self, music_dir: Path) -> None:
        client = FakeClient(ext="m4a", acodec="mp4a.40.2")
        downloader = self.make(music_dir, client, probe=fake_probe_factory(codec="aac"))

        result = downloader.download("GaEG7K2xs6o", audio_format="opus")

        assert result.format_fallback is True
        assert result.audio_format == "m4a"
        assert client.calls[0][1] == "opus"

    def test_unknown_codec_is_permanent(self, music_dir: Path) -> None:
        client = FakeClient(ext="webm", acodec="vorbis")
        downloader = self.make(music_dir, client)

        with pytest.raises(PermanentDownloadError, match="códec sin soporte"):
            downloader.download("GaEG7K2xs6o")

    def test_duration_out_of_tolerance_is_permanent(self, music_dir: Path) -> None:
        downloader = self.make(
            music_dir,
            FakeClient(),
            probe=fake_probe_factory(duration=176 + DURATION_TOLERANCE_S + 1),
        )

        with pytest.raises(PermanentDownloadError, match="descarga incompleta"):
            downloader.download("GaEG7K2xs6o", expected_duration_s=176)

    def test_duration_within_tolerance_is_accepted(self, music_dir: Path) -> None:
        downloader = self.make(
            music_dir,
            FakeClient(),
            probe=fake_probe_factory(duration=176 + DURATION_TOLERANCE_S - 0.1),
        )

        result = downloader.download("GaEG7K2xs6o", expected_duration_s=176)
        assert result.duration_s == 179

    def test_db_duration_mismatch_is_a_warning_not_an_error(self, music_dir: Path) -> None:
        # Un videoclip puede durar distinto que la pista del álbum: se acepta y
        # se marca para que el servicio avise y guarde la medida real.
        downloader = self.make(
            music_dir, FakeClient(duration=234.3), probe=fake_probe_factory(duration=234.3)
        )

        result = downloader.download("GaEG7K2xs6o", expected_duration_s=241)

        assert result.duration_mismatch_db is True
        assert result.duration_s == 234

    def test_truncated_download_is_permanent(self, music_dir: Path) -> None:
        downloader = self.make(
            music_dir, FakeClient(duration=241.0), probe=fake_probe_factory(duration=120.0)
        )

        with pytest.raises(PermanentDownloadError, match="descarga incompleta"):
            downloader.download("GaEG7K2xs6o", expected_duration_s=241)

    def test_codec_change_after_remux_is_permanent(self, music_dir: Path) -> None:
        downloader = self.make(music_dir, FakeClient(), probe=fake_probe_factory(codec="vorbis"))

        with pytest.raises(PermanentDownloadError, match="el códec cambió"):
            downloader.download("GaEG7K2xs6o")

    def test_unsupported_requested_format(self, music_dir: Path) -> None:
        downloader = self.make(music_dir, FakeClient())
        with pytest.raises(PermanentDownloadError, match="formato de audio no soportado"):
            downloader.download("x", audio_format="mp3")

    def test_cleanup_tmp_removes_orphans_only_inside(self, music_dir: Path) -> None:
        from ytm_dl.core.downloader import cleanup_tmp, tmp_root

        root = tmp_root(music_dir)
        (root / "huerfano-1").mkdir(parents=True)
        (root / "huerfano-1" / "audio.opus").write_bytes(b"x")
        (root / "suelto.webm").write_bytes(b"x")
        outside = music_dir / "importante.opus"
        outside.write_bytes(b"no tocar")

        assert cleanup_tmp(music_dir) == 2
        assert not root.exists()
        assert outside.exists()

    def test_cleanup_tmp_is_idempotent(self, music_dir: Path) -> None:
        from ytm_dl.core.downloader import cleanup_tmp

        assert cleanup_tmp(music_dir) == 0
        (music_dir / ".ytm-dl-tmp").mkdir()
        assert cleanup_tmp(music_dir) == 0
        assert not (music_dir / ".ytm-dl-tmp").exists()

    def test_workdir_lives_inside_music_dir(self, music_dir: Path) -> None:
        downloader = self.make(music_dir, FakeClient())
        workdir = downloader.workdir_for("GaEG7K2xs6o")

        assert music_dir in workdir.parents
        assert workdir.parent.name == ".ytm-dl-tmp"
        assert str(os.getpid()) in workdir.name

    def test_explicit_workdir_is_used(self, music_dir: Path, tmp_path: Path) -> None:
        client = FakeClient()
        downloader = self.make(music_dir, client)
        workdir = tmp_path / "trabajo"

        downloader.download("GaEG7K2xs6o", workdir=workdir)

        assert client.calls[0][2] == workdir
        assert (workdir / "audio.opus").exists()

    def test_client_errors_are_propagated(self, music_dir: Path) -> None:
        downloader = self.make(music_dir, FakeClient(error=TransientDownloadError("sin red")))
        with pytest.raises(TransientDownloadError):
            downloader.download("GaEG7K2xs6o")
