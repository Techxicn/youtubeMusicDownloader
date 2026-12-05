"""Pruebas de portadas: recorte, compresión, memoización y guardado."""

from __future__ import annotations

import io
import os
from pathlib import Path

import pytest
from PIL import Image

from ytm_dl.core.cover import (
    MIN_SIDE,
    TARGET_BYTES,
    CoverFetcher,
    process_cover,
    save_album_cover,
)


def make_image(width: int, height: int, *, mode: str = "RGB", noise: bool = False) -> bytes:
    if noise:
        image = Image.frombytes("RGB", (width, height), os.urandom(width * height * 3))
    else:
        image = Image.new("RGB", (width, height), (40, 120, 200))
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    return buffer.getvalue()


def is_jpeg(payload: bytes) -> bool:
    return payload[:3] == b"\xff\xd8\xff"


class TestProcessCover:
    def test_landscape_is_cropped_to_square(self) -> None:
        result = process_cover(make_image(1600, 900))

        assert is_jpeg(result)
        with Image.open(io.BytesIO(result)) as image:
            assert image.size == (900, 900)
            assert image.mode == "RGB"

    def test_large_cover_is_downscaled_to_1200(self) -> None:
        result = process_cover(make_image(1600, 1600))

        with Image.open(io.BytesIO(result)) as image:
            assert image.size == (1200, 1200)

    def test_small_cover_is_never_upscaled(self) -> None:
        result = process_cover(make_image(400, 400))

        with Image.open(io.BytesIO(result)) as image:
            assert image.size == (400, 400)

    def test_result_is_under_the_target_when_possible(self) -> None:
        result = process_cover(make_image(1200, 1200))
        assert len(result) <= TARGET_BYTES

    def test_noisy_image_lowers_the_quality_not_the_resolution(self) -> None:
        raw = make_image(1200, 1200, noise=True)
        baseline = io.BytesIO()
        with Image.open(io.BytesIO(raw)) as image:
            image.save(baseline, "JPEG", quality=90, progressive=True, optimize=True)

        result = process_cover(raw)

        with Image.open(io.BytesIO(result)) as image:
            assert image.size == (1200, 1200)
        # El ruido no baja de 300 KB ni con calidad 60: se acepta, pero se ha
        # bajado la calidad, nunca la resolución.
        assert len(result) < len(baseline.getvalue())

    def test_transparency_is_composited_on_white(self) -> None:
        image = Image.new("RGBA", (300, 300), (0, 0, 0, 0))
        buffer = io.BytesIO()
        image.save(buffer, "PNG")

        result = process_cover(buffer.getvalue())

        with Image.open(io.BytesIO(result)) as processed:
            assert processed.convert("RGB").getpixel((10, 10))[0] > 240

    def test_small_image_stays_above_min_side_rule(self) -> None:
        # Una imagen menor que MIN_SIDE no se amplía ni se reduce.
        result = process_cover(make_image(MIN_SIDE - 100, MIN_SIDE - 100))
        with Image.open(io.BytesIO(result)) as image:
            assert image.size == (MIN_SIDE - 100, MIN_SIDE - 100)


class TestCoverFetcher:
    def test_downloads_and_processes(self) -> None:
        calls: list[str] = []

        def fetch(url: str, *, timeout: int = 20) -> bytes:
            calls.append(url)
            return make_image(800, 800)

        fetcher = CoverFetcher(fetch=fetch)
        result = fetcher.get("https://example.invalid/cover=w1200-h1200-l90-rj")

        assert result is not None and is_jpeg(result)
        assert calls == ["https://example.invalid/cover=w1200-h1200-l90-rj"]

    def test_is_memoized_by_url(self) -> None:
        calls: list[str] = []

        def fetch(url: str, *, timeout: int = 20) -> bytes:
            calls.append(url)
            return make_image(600, 600)

        fetcher = CoverFetcher(fetch=fetch)
        first = fetcher.get("https://example.invalid/a")
        second = fetcher.get("https://example.invalid/a")

        assert first == second
        assert len(calls) == 1
        assert fetcher.cache_hits == 1

    def test_missing_url_returns_none(self) -> None:
        assert CoverFetcher(fetch=lambda *a, **k: b"").get(None) is None

    def test_download_failure_does_not_raise(self) -> None:
        def fetch(url: str, *, timeout: int = 20) -> bytes:
            raise OSError("sin red")

        assert CoverFetcher(fetch=fetch).get("https://example.invalid/x") is None

    def test_invalid_image_returns_none(self) -> None:
        fetcher = CoverFetcher(fetch=lambda *a, **k: b"no soy una imagen")
        assert fetcher.get("https://example.invalid/x") is None

    def test_failures_are_cached_too(self) -> None:
        calls: list[str] = []

        def fetch(url: str, *, timeout: int = 20) -> bytes:
            calls.append(url)
            raise OSError("sin red")

        fetcher = CoverFetcher(fetch=fetch)
        fetcher.get("https://example.invalid/x")
        fetcher.get("https://example.invalid/x")
        assert len(calls) == 1


class TestSaveAlbumCover:
    def test_writes_once_and_never_overwrites(self, tmp_path: Path) -> None:
        jpeg = process_cover(make_image(600, 600))
        album_dir = tmp_path / "Artista" / "Álbum (2001)"
        album_dir.mkdir(parents=True)

        first = save_album_cover(jpeg, album_dir)
        second = save_album_cover(b"otra cosa", album_dir)

        assert first == album_dir / "cover.jpg"
        assert second is None
        assert (album_dir / "cover.jpg").read_bytes() == jpeg
        assert list(album_dir.glob(".*tmp*")) == []

    def test_creates_the_album_directory(self, tmp_path: Path) -> None:
        jpeg = process_cover(make_image(600, 600))
        target = save_album_cover(jpeg, tmp_path / "nuevo" / "álbum")

        assert target is not None and target.exists()

    def test_unwritable_directory_returns_none(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        jpeg = process_cover(make_image(600, 600))
        album_dir = tmp_path / "album"
        album_dir.mkdir()

        def boom(*args, **kwargs) -> None:
            raise OSError("permiso denegado")

        monkeypatch.setattr(Path, "write_bytes", boom)
        assert save_album_cover(jpeg, album_dir) is None
