"""Pruebas de integración reales contra YouTube Music.

Se omiten por defecto (`addopts = -m "not network"`); se ejecutan con:

    pytest -m network

Las pausas se acortan a 0,2–0,6 s para que la suite sea rápida sin dejar de
ser cortés con el servidor.
"""

from __future__ import annotations

import urllib.request

import pytest

from ytm_dl.config import Config
from ytm_dl.core.clients import YTDLPFallback, YTMusicClient
from ytm_dl.core.resolver import Resolver
from ytm_dl.core.urls import parse_url

pytestmark = pytest.mark.network

TRACK_URL = "https://music.youtube.com/watch?v=GaEG7K2xs6o&drli=1"
ALBUM_URL = (
    "https://music.youtube.com/playlist?list=OLAK5uy_nlyLo7NWbsfom-CbEH4vpxghVIaoegeYc"
    "&si=ae4VthNBf13Kx3Zl&drli=1"
)
PLAYLIST_URL = (
    "https://music.youtube.com/playlist?list=PLnmGglTWI8qttk2Dsmftf7CW4dKvesiTq"
    "&si=siOcwnN6QQFIXCR7&drli=1"
)
#: El encargo no tenía enlace de radio; se deriva de la primera pista de la
#: playlist de prueba (radio de canción, formato RDAMVM…).
RADIO_URL = "https://music.youtube.com/watch?v=D_QLxj8jCF0&list=RDAMVMD_QLxj8jCF0"


@pytest.fixture(scope="module")
def resolver() -> Resolver:
    return Resolver(
        YTMusicClient(),
        fallback=YTDLPFallback(),
        config=Config(pause_min_s=0.2, pause_max_s=0.6),
        limit=25,
    )


def test_track(resolver: Resolver) -> None:
    result = resolver.resolve(parse_url(TRACK_URL))

    assert len(result.tracks) == 1
    track = result.tracks[0]
    assert track.video_id == "GaEG7K2xs6o"
    assert track.title
    assert track.artist
    assert track.album
    assert track.year and 1900 <= track.year <= 2100
    assert track.duration_s and track.duration_s > 30
    assert track.video_type in {"ATV", "OMV", "UGC"}
    assert track.cover_url and "=w1200-h1200" in track.cover_url


def test_album(resolver: Resolver) -> None:
    result = resolver.resolve(parse_url(ALBUM_URL))

    assert len(result.tracks) >= 10
    assert result.title
    assert all(track.year for track in result.tracks)
    assert all(track.album for track in result.tracks)
    numbers = [track.track_number for track in result.tracks]
    assert numbers == list(range(1, len(result.tracks) + 1))
    assert result.stats.album_lookups == 1


def test_long_playlist_is_complete_and_cached(resolver: Resolver) -> None:
    result = resolver.resolve(parse_url(PLAYLIST_URL))

    assert len(result.tracks) >= 100
    if result.stats.expected is not None:
        assert len(result.tracks) + len(result.skipped) == result.stats.expected
    assert result.stats.album_lookups < len(result.tracks)  # la caché reduce consultas
    assert result.missing_year <= len(result.tracks) // 10
    durations = [track.duration_s for track in result.tracks]
    assert all(isinstance(duration, int) and duration > 0 for duration in durations)


def test_radio_honours_the_limit(resolver: Resolver) -> None:
    result = resolver.resolve(parse_url(RADIO_URL))

    assert len(result.tracks) == resolver.limit
    assert result.stats.truncated > 0
    assert result.source_type.value == "radio"


def test_cover_url_really_serves_a_large_image(resolver: Resolver) -> None:
    result = resolver.resolve(parse_url(TRACK_URL))
    cover = result.tracks[0].cover_url
    assert cover is not None

    with urllib.request.urlopen(cover, timeout=20) as response:
        payload = response.read()

    assert response.status == 200
    assert payload[:3] == b"\xff\xd8\xff"  # JPEG
    assert len(payload) > 20_000  # miniatura de 1200 px, no de 60 px
