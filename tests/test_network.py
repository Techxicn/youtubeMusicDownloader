"""Pruebas de integración reales contra YouTube Music.

Se omiten por defecto (`addopts = -m "not network"`); se ejecutan con:

    pytest -m network

Las pausas se acortan a 0,2–0,6 s para que la suite sea rápida sin dejar de
ser cortés con el servidor.
"""

from __future__ import annotations

import time
import urllib.request
from pathlib import Path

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


def test_download_one_track_end_to_end(
    resolver: Resolver, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Resuelve, guarda y descarga una canción real con ffmpeg y mutagen."""
    from ytm_dl.core.download import DownloadService
    from ytm_dl.core.downloader import probe_media
    from ytm_dl.core.persist import save_resolution
    from ytm_dl.core.tagger import read_cover, read_tags
    from ytm_dl.db import apply_migrations, connect

    result = resolver.resolve(parse_url(TRACK_URL))
    conn = connect(":memory:")
    apply_migrations(conn)
    try:
        save_resolution(conn, result)
        service = DownloadService(conn, Config(music_dir=tmp_path))
        outcome = service.download_one(result.tracks[0].video_id)
    finally:
        conn.close()

    assert outcome.path is not None and outcome.path.exists()
    assert outcome.path.suffix == ".opus"
    assert outcome.audio_format == "opus"
    info = probe_media(outcome.path)
    assert info.codec == "opus"
    assert info.duration_s and abs(info.duration_s - 176) <= 3

    tags, has_cover = read_tags(outcome.path)
    assert tags["title"] == "Mi Deseo"
    assert tags["artist"] == "Paco Amoroso"
    assert has_cover is True
    cover = read_cover(outcome.path)
    assert cover and cover[:3] == b"\xff\xd8\xff"

    album_cover = outcome.path.parent / "cover.jpg"
    assert album_cover.exists()


def test_download_short_album_through_the_queue(tmp_path: Path) -> None:
    """Cola real: resuelve un álbum de 16 pistas y las descarga todas."""
    from ytm_dl.core.persist import save_resolution
    from ytm_dl.core.queue import QueueRunner
    from ytm_dl.core.tagger import read_tags
    from ytm_dl.db import connect, initialize_database

    resolver = Resolver(
        YTMusicClient(),
        fallback=YTDLPFallback(),
        config=Config(pause_min_s=0.2, pause_max_s=0.6),
    )
    result = resolver.resolve(parse_url(ALBUM_URL))
    music_dir = tmp_path / "música"
    db_file = tmp_path / "cola.db"
    initialize_database(db_file)[0].close()

    conn = connect(db_file)
    try:
        saved = save_resolution(conn, result)
    finally:
        conn.close()

    config = Config(
        music_dir=music_dir,
        concurrency=2,
        pause_min_s=0.2,
        pause_max_s=0.4,
        max_retries=2,
    )
    summary = QueueRunner(db_file, config, source_id=saved.source_id).run()

    # Este álbum incluye 2 pistas con muro de edad: no son descargables sin sesión.
    # Un fallo transitorio deja la pista en `pending` con reintento programado;
    # también cuenta como «atendida» para no depender de la red del momento.
    assert summary.done + summary.errors + summary.retries_scheduled == len(result.tracks)
    assert summary.done >= 12
    assert summary.errors <= 2
    assert summary.bytes_written > 10_000_000

    files = sorted(music_dir.rglob("*.opus"))
    assert len(files) == summary.done
    assert not (music_dir / ".ytm-dl-tmp").exists()

    tags, has_cover = read_tags(files[0])
    assert tags["album"] == "HELLBOY"
    assert tags["year"] == "2016"
    assert has_cover is True

    conn = connect(db_file)
    try:
        rows = conn.execute("SELECT COUNT(*) FROM tracks WHERE status = 'done'").fetchone()
        assert rows[0] == summary.done
        measured = conn.execute(
            "SELECT COUNT(*) FROM tracks WHERE size_bytes IS NOT NULL "
            "AND measured_duration_s IS NOT NULL"
        ).fetchone()
        assert measured[0] == summary.done
    finally:
        conn.close()


def test_subscribe_and_sync_a_real_list_without_false_news(tmp_path: Path) -> None:
    """Ruta rápida real: suscribir un álbum y revisarlo no inventa novedades."""
    from ytm_dl.core.subscriptions import subscribe
    from ytm_dl.core.sync import SyncEngine
    from ytm_dl.db import connect, initialize_database
    from ytm_dl.db.repositories import SourceRepository

    db_file = tmp_path / "sync.db"
    initialize_database(db_file)[0].close()
    parsed = parse_url(ALBUM_URL)
    resolver = Resolver(YTMusicClient(), fallback=YTDLPFallback(), config=Config())

    started = time.monotonic()
    result = resolver.resolve(parsed)
    full_seconds = time.monotonic() - started

    conn = connect(db_file)
    try:
        summary = subscribe(conn, parsed, result)
        engine = SyncEngine(conn, YTMusicClient(), config=Config(pause_min_s=0.2, pause_max_s=0.5))
        synced = engine.check(SourceRepository(conn).get(summary.source_id))  # type: ignore[arg-type]
    finally:
        conn.close()

    assert not synced.aborted, synced.error
    assert synced.total == len(result.tracks) >= 10
    assert synced.suggested == []
    assert synced.removed == []
    assert synced.elapsed_s < full_seconds
    assert synced.elapsed_s < 15
