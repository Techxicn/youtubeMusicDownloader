"""Fixtures compartidas: todo ocurre en directorios temporales.

Ninguna prueba toca el HOME real ni requiere red.
"""

from __future__ import annotations

import shutil
import sqlite3
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest

from ytm_dl.db import apply_migrations, connect
from ytm_dl.models import Track

FFMPEG = shutil.which("ffmpeg")


@pytest.fixture
def sandbox(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """HOME y los tres directorios XDG apuntan dentro de `tmp_path`."""
    home = tmp_path / "home"
    home.mkdir()
    for variable, subdir in (
        ("XDG_CONFIG_HOME", "config"),
        ("XDG_DATA_HOME", "data"),
        ("XDG_STATE_HOME", "state"),
    ):
        target = tmp_path / subdir
        target.mkdir()
        monkeypatch.setenv(variable, str(target))
    monkeypatch.setenv("HOME", str(home))
    return tmp_path


@pytest.fixture
def music_dir(sandbox: Path) -> Path:
    """Directorio de música por defecto ya creado dentro del sandbox."""
    target = sandbox / "home" / "Music" / "ytm-dl"
    target.mkdir(parents=True)
    return target


@pytest.fixture
def memory_db() -> sqlite3.Connection:
    """Conexión en memoria con el esquema al día."""
    conn = connect(":memory:")
    apply_migrations(conn)
    yield conn
    conn.close()


@pytest.fixture
def tiny_audio(tmp_path: Path) -> Callable[..., Path]:
    """Genera un audio mínimo real con ffmpeg (o salta la prueba sin él)."""

    def make(extension: str = ".opus", *, seconds: float = 1.0) -> Path:
        if FFMPEG is None:
            pytest.skip("ffmpeg no está disponible: no se puede generar audio de prueba")
        target = tmp_path / f"audio{extension}"
        codec = "libopus" if extension in {".opus", ".ogg"} else "aac"
        command = [
            FFMPEG,
            "-hide_banner",
            "-nostdin",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=r=48000:cl=stereo",
            "-t",
            str(seconds),
            "-c:a",
            codec,
            str(target),
        ]
        subprocess.run(command, check=True, capture_output=True)
        return target

    return make


@pytest.fixture
def track() -> Track:
    """Pista de ejemplo con todos los campos rellenos."""
    return Track(
        video_id="dQw4w9WgXcQ",
        title="Never Gonna Give You Up",
        artist="Rick Astley",
        album="Whenever You Need Somebody",
        album_artist="Rick Astley",
        album_id="MPREb_prueba123",
        year=1987,
        duration_s=213,
        track_number=1,
        cover_url="https://example.invalid/cover.jpg",
        video_type="ATV",
    )
