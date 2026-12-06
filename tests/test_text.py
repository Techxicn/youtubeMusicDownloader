"""Texto sin ANSI, velocidades numéricas y formato de los mensajes."""

from __future__ import annotations

import io
import logging
import sys
from pathlib import Path
from typing import Any, ClassVar

from ytm_dl.core.downloader import YtDlpClient
from ytm_dl.core.text import format_speed, strip_ansi
from ytm_dl.logging_setup import setup_logging

ANSI_SPEED = "\x1b[0;32m 5.5MiB/s\x1b[0m"


def test_strip_ansi_removes_color_sequences() -> None:
    assert strip_ansi(ANSI_SPEED) == " 5.5MiB/s"
    assert strip_ansi("\x1b[1;31merror\x1b[0m: 403") == "error: 403"
    assert strip_ansi("sin secuencias") == "sin secuencias"
    assert strip_ansi(None) == ""


def test_format_speed_uses_numbers() -> None:
    assert format_speed(1_500_000) == "1.4 MiB/s"
    assert format_speed(2048) == "2 KiB/s"
    assert format_speed(None) == ""
    assert format_speed(0) == ""


def test_log_records_never_keep_escape_sequences(tmp_path: Path) -> None:
    stream = io.StringIO()
    setup_logging(verbosity=1, log_dir=tmp_path, console_stream=stream)
    try:
        logging.getLogger("ytm_dl.test").warning("progreso %s", ANSI_SPEED)
    finally:
        for handler in logging.getLogger("ytm_dl").handlers:
            handler.flush()
    text = stream.getvalue() + (tmp_path / "ytm-dl.log").read_text(encoding="utf-8")
    assert "\x1b[" not in text
    assert "5.5MiB/s" in text


class _FakeYoutubeDL:
    instance_options: ClassVar[dict[str, Any]] = {}

    def __init__(self, options: dict[str, Any]) -> None:
        type(self).instance_options = options

    def __enter__(self) -> _FakeYoutubeDL:
        return self

    def __exit__(self, *exc: object) -> bool:
        return False

    def extract_info(self, url: str, download: bool) -> dict[str, Any]:
        out_dir = Path(self.instance_options["paths"]["temp"])
        out_dir.mkdir(parents=True, exist_ok=True)
        target = out_dir / "GaEG7K2xs6o.webm"
        target.write_bytes(b"\x00" * 1024)
        hook = self.instance_options["progress_hooks"][0]
        hook(
            {
                "status": "downloading",
                "downloaded_bytes": 5,
                "total_bytes": 10,
                "speed": 1_500_000,
                "_speed_str": ANSI_SPEED,
            }
        )
        return {
            "id": "GaEG7K2xs6o",
            "format_id": "251",
            "ext": "webm",
            "acodec": "opus",
            "filesize": 1024,
            "requested_downloads": [{"filepath": str(target), "filesize": 1024}],
        }


def test_progress_hook_never_forwards_formatted_strings(monkeypatch, tmp_path: Path) -> None:
    fake_module = type(sys)("yt_dlp")
    fake_module.YoutubeDL = _FakeYoutubeDL  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "yt_dlp", fake_module)

    seen: list[tuple[float, str | None]] = []
    client = YtDlpClient()
    client.fetch(
        "GaEG7K2xs6o",
        audio_format="opus",
        out_dir=tmp_path / "tmp",
        progress=lambda percent, speed: seen.append((percent, speed)),
    )
    assert seen == [(50.0, "1.4 MiB/s")]
    assert "\x1b[" not in (seen[0][1] or "")
