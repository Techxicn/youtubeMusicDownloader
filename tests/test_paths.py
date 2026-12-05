"""Pruebas del renderizado de rutas: plantilla, huecos, saneamiento y colisiones."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from ytm_dl.config import DEFAULT_FILENAME_TEMPLATE, Config
from ytm_dl.core.paths import (
    ALBUM_FALLBACK,
    ARTIST_FALLBACK,
    MAX_SEGMENT_BYTES,
    build_path,
    render_relative,
    sanitize_segment,
    truncate_segment,
    unique_path,
)
from ytm_dl.models import Track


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
    return replace(base, **overrides)  # type: ignore[arg-type]


class TestRendering:
    def test_default_template_with_all_data(self, music_dir: Path) -> None:
        config = Config(music_dir=music_dir)
        assert config.filename_template == DEFAULT_FILENAME_TEMPLATE

        relative = render_relative(make_track(), config.filename_template)

        assert relative == Path(
            "Rick Astley/Whenever You Need Somebody (1987)/01 - Never Gonna Give You Up"
        )
        assert build_path(make_track(), config) == music_dir / f"{relative}.opus"

    def test_album_artist_wins_over_artist(self) -> None:
        track = make_track(artist="Rick Astley feat. Otro", album_artist="Rick Astley")
        assert render_relative(track, DEFAULT_FILENAME_TEMPLATE).parts[0] == "Rick Astley"

    def test_album_artist_falls_back_to_artist(self) -> None:
        track = make_track(artist="Paco Amoroso", album_artist=None)
        assert render_relative(track, DEFAULT_FILENAME_TEMPLATE).parts[0] == "Paco Amoroso"

    def test_missing_album_goes_to_singles_without_empty_parentheses(self) -> None:
        track = make_track(album=None, album_artist="Paco Amoroso", year=None, track_number=None)

        relative = render_relative(track, DEFAULT_FILENAME_TEMPLATE)

        assert relative.parts == ("Paco Amoroso", ALBUM_FALLBACK, "Never Gonna Give You Up")
        assert "()" not in str(relative)

    def test_missing_album_with_year_goes_to_singles_without_year(self) -> None:
        track = make_track(album=None, year=2021)

        relative = render_relative(track, DEFAULT_FILENAME_TEMPLATE)

        assert relative.parts == ("Rick Astley", ALBUM_FALLBACK, "01 - Never Gonna Give You Up")
        assert "2021" not in str(relative)

    def test_missing_year_removes_the_parentheses(self) -> None:
        track = make_track(year=None)

        relative = render_relative(track, DEFAULT_FILENAME_TEMPLATE)

        assert relative.parts[1] == "Whenever You Need Somebody"
        assert "(" not in str(relative)

    def test_missing_track_number_removes_the_prefix(self) -> None:
        track = make_track(track_number=None)

        relative = render_relative(track, DEFAULT_FILENAME_TEMPLATE)

        assert relative.parts[2] == "Never Gonna Give You Up"

    def test_missing_artist_uses_a_fallback(self) -> None:
        track = make_track(artist=None, album_artist=None)
        assert render_relative(track, DEFAULT_FILENAME_TEMPLATE).parts[0] == ARTIST_FALLBACK

    def test_custom_template_without_directories(self) -> None:
        track = make_track()
        assert render_relative(track, "{title}") == Path("Never Gonna Give You Up")

    def test_video_id_field_is_allowed(self) -> None:
        track = make_track()
        assert render_relative(track, "{video_id} - {title}").name.startswith("dQw4w9WgXcQ")

    def test_different_tracks_do_not_collide_by_name(self) -> None:
        first = make_track(video_id="aaaaaaaaaaa")
        second = make_track(video_id="bbbbbbbbbbb")
        assert render_relative(first, "{title}") == render_relative(second, "{title}")


class TestSanitization:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("AC/DC", "AC-DC"),
            ("back\\slash", "back-slash"),
            ("con\x00nul", "connul"),
            ("tab\there", "tabhere"),
            ("dos  espacios", "dos espacios"),
            ("  bordes  ", "bordes"),
            ("puntos...", "puntos"),
            (".oculto", "oculto"),
            ("", "_"),
            (".", "_"),
            ("..", "_"),
            ("   ", "_"),
            ("...", "_"),
            ("Ñandú 日本 🎵", "Ñandú 日本 🎵"),
            ("a:b?c", "a:b?c"),
        ],
    )
    def test_segments(self, raw: str, expected: str) -> None:
        assert sanitize_segment(raw) == expected

    def test_long_titles_are_truncated_at_character_boundary(self) -> None:
        raw = "ñ" * 300  # 2 bytes cada una
        result = truncate_segment(raw)

        assert len(result.encode("utf-8")) <= MAX_SEGMENT_BYTES
        assert result == "ñ" * 127
        assert len(result) == 127

    def test_emoji_boundary_is_respected(self) -> None:
        raw = "a" + "🎵" * 100
        result = truncate_segment(raw, 10)
        assert result == "a🎵🎵"
        assert len(result.encode("utf-8")) == 9

    def test_rendered_segments_respect_the_byte_limit(self) -> None:
        track = make_track(title="largo " * 80)
        relative = render_relative(track, DEFAULT_FILENAME_TEMPLATE)
        assert all(len(part.encode("utf-8")) <= MAX_SEGMENT_BYTES for part in relative.parts)


class TestCollisions:
    def test_free_path_is_used_as_is(self) -> None:
        base = Path("/música/A/Álbum/01 - Tema.opus")
        assert unique_path(base, "abc", taken=lambda _path: False) == base

    def test_occupied_path_gets_the_video_id(self) -> None:
        base = Path("/música/A/Álbum/01 - Tema.opus")
        taken = {base}
        assert unique_path(base, "abc", taken=lambda path: path in taken) == Path(
            "/música/A/Álbum/01 - Tema [abc].opus"
        )

    def test_repeated_collisions_get_a_counter(self) -> None:
        base = Path("/música/A/Álbum/01 - Tema.opus")
        taken = {base, Path("/música/A/Álbum/01 - Tema [abc].opus")}
        assert unique_path(base, "abc", taken=lambda path: path in taken) == Path(
            "/música/A/Álbum/01 - Tema [abc] (2).opus"
        )

    def test_same_video_id_is_not_a_collision_for_the_caller(self) -> None:
        base = Path("/música/A/Álbum/01 - Tema.opus")
        assert unique_path(base, "abc", taken=lambda path: path != base) == base
