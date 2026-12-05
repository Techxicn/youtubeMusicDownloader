"""Pruebas de etiquetado real con mutagen sobre archivos generados por ffmpeg."""

from __future__ import annotations

import io
from pathlib import Path

import pytest
from PIL import Image

from ytm_dl.core import tagger
from ytm_dl.core.errors import TaggerError
from ytm_dl.core.tagger import read_cover, read_tags, tag_file
from ytm_dl.models import Track


def jpeg_cover(size: int = 300) -> bytes:
    image = Image.new("RGB", (size, size), (12, 34, 56))
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=90)
    return buffer.getvalue()


def make_track(**overrides: object) -> Track:
    base = Track(
        video_id="dQw4w9WgXcQ",
        title="Never Gonna Give You Up",
        artist="Rick Astley",
        album="Whenever You Need Somebody",
        album_artist="Rick Astley",
        year=1987,
        track_number=1,
    )
    return Track(**{**base.__dict__, **overrides})


class TestOpusTags:
    def test_writes_and_verifies_all_fields(self, tiny_audio: object) -> None:
        path = tiny_audio(".opus")  # type: ignore[operator]
        cover = jpeg_cover()

        result = tag_file(path, make_track(), cover=cover)

        fields, has_cover = read_tags(path)
        assert result.has_cover is True
        assert has_cover is True
        assert fields == {
            "title": "Never Gonna Give You Up",
            "artist": "Rick Astley",
            "album": "Whenever You Need Somebody",
            "album_artist": "Rick Astley",
            "year": "1987",
            "track_number": "1",
        }
        assert read_cover(path) == cover

    def test_non_ascii_survives(self, tiny_audio: object) -> None:
        path = tiny_audio(".opus")  # type: ignore[operator]
        track = make_track(
            title="Ñandú 日本 🎵", artist="Rosalía", album="El Mal Querer", album_artist="Rosalía"
        )

        tag_file(path, track)

        fields, _ = read_tags(path)
        assert fields["title"] == "Ñandú 日本 🎵"
        assert fields["artist"] == "Rosalía"

    def test_empty_fields_are_not_written(self, tiny_audio: object) -> None:
        path = tiny_audio(".opus")  # type: ignore[operator]
        track = make_track(album=None, album_artist=None, year=None, track_number=None)

        tag_file(path, track)

        fields, _ = read_tags(path)
        assert set(fields) == {"title", "artist"}
        assert "None" not in str(fields)

    def test_without_cover(self, tiny_audio: object) -> None:
        path = tiny_audio(".opus")  # type: ignore[operator]
        result = tag_file(path, make_track())

        assert result.has_cover is False
        assert read_cover(path) is None


class TestMp4Tags:
    def test_writes_and_verifies_all_fields(self, tiny_audio: object) -> None:
        path = tiny_audio(".m4a")  # type: ignore[operator]
        cover = jpeg_cover()

        result = tag_file(path, make_track(), cover=cover)

        fields, has_cover = read_tags(path)
        assert result.container == "mp4"
        assert has_cover is True
        assert fields["title"] == "Never Gonna Give You Up"
        assert fields["album_artist"] == "Rick Astley"
        assert fields["year"] == "1987"
        assert fields["track_number"] == "1"
        assert read_cover(path) == cover

    def test_non_ascii_survives(self, tiny_audio: object) -> None:
        path = tiny_audio(".m4a")  # type: ignore[operator]
        tag_file(path, make_track(title="ÁÉÍÓÚ ñ 日本", artist="Ñandú"))

        fields, _ = read_tags(path)
        assert fields["title"] == "ÁÉÍÓÚ ñ 日本"
        assert fields["artist"] == "Ñandú"


class TestErrors:
    def test_missing_file(self, tmp_path: Path) -> None:
        with pytest.raises(TaggerError, match="no existe el archivo"):
            tag_file(tmp_path / "nada.opus", make_track())

    def test_unsupported_container(self, tmp_path: Path) -> None:
        path = tmp_path / "audio.wav"
        path.write_bytes(b"RIFF")
        with pytest.raises(TaggerError, match="contenedor no soportado"):
            tag_file(path, make_track())

    def test_title_is_required(self, tiny_audio: object) -> None:
        path = tiny_audio(".opus")  # type: ignore[operator]
        with pytest.raises(TaggerError, match="sin título"):
            tag_file(path, make_track(title="   "))

    def test_verification_failure_is_reported(
        self, tiny_audio: object, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        path = tiny_audio(".opus")  # type: ignore[operator]
        monkeypatch.setattr(tagger, "read_tags", lambda _path: ({"title": "otra cosa"}, False))

        with pytest.raises(TaggerError, match="no se leyeron igual"):
            tag_file(path, make_track())
