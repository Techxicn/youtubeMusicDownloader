"""Precedencia de opciones por descarga y raíces de destino registradas."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from ytm_dl.config import Config
from ytm_dl.core.download import _remove_stale_file
from ytm_dl.core.jobs import (
    inside_roots,
    known_roots,
    persist_job_options,
    register_root,
    resolve_job_options,
)
from ytm_dl.core.resolver import ResolveResult
from ytm_dl.core.subscriptions import SubscriptionOptions, subscribe
from ytm_dl.core.urls import ParsedUrl
from ytm_dl.db import initialize_database
from ytm_dl.db.repositories import SourceRepository, TrackRepository
from ytm_dl.models import SourceType, Track, TrackStatus

NOW = datetime(2026, 12, 6, 3, 0, tzinfo=UTC)
VIDEO = "GaEG7K2xs6o"


@pytest.fixture()
def db(tmp_path: Path):
    conn, _, _ = initialize_database(tmp_path / "jobs.db")
    try:
        yield conn, tmp_path
    finally:
        conn.close()


def make_track(video_id: str = VIDEO) -> Track:
    return Track(
        video_id=video_id, title="Mi Deseo", artist="Paco Amoroso", status=TrackStatus.PENDING
    )


def test_persisted_options_win_over_subscription_then_config(db):
    conn, tmp = db
    config = Config(music_dir=tmp / "config-root", audio_format="opus")
    TrackRepository(conn).upsert_metadata(make_track())

    first = resolve_job_options(conn, make_track(), config)
    assert first.dest_root == tmp / "config-root"
    assert first.playlist_folder == "hardlink"  # defecto de config

    persist_job_options(conn, [VIDEO], _options(tmp / "otra"), when=NOW)
    stored = resolve_job_options(conn, TrackRepository(conn).get(VIDEO), config)
    assert stored.dest_root == tmp / "otra"
    assert stored.audio_format == "m4a"
    assert stored.template == "{title}"
    assert stored.playlist_folder == "off"


def _options(root: Path):
    from ytm_dl.core.jobs import JobOptions

    return JobOptions(
        dest_root=root,
        audio_format="m4a",
        template="{title}",
        playlist_folder="off",
        playlist_numbering=True,
    )


def test_subscription_options_apply_when_track_has_none(db):
    conn, tmp = db
    config = Config(music_dir=tmp / "config-root")
    TrackRepository(conn).upsert_metadata(make_track())
    sub_root = tmp / "sub-root"
    result = ResolveResult(
        source_url="https://music.youtube.com/playlist?list=PLx",
        source_type=SourceType.PLAYLIST,
        title="Lista",
        tracks=[make_track()],
    )
    subscribe(
        conn,
        ParsedUrl(url=result.source_url, type=SourceType.PLAYLIST, list_id="PLx"),
        result,
        options=SubscriptionOptions(
            format="m4a", template="{title}", playlist_folder="copy", playlist_numbering=True
        ),
        when=NOW,
    )
    source = SourceRepository(conn).get_by_url(result.source_url)
    assert source is not None
    assert source.id is not None
    SourceRepository(conn).set_target_dir(source.id, sub_root, when=NOW)

    resolved = resolve_job_options(conn, make_track(), config)
    assert resolved.dest_root == sub_root
    assert resolved.audio_format == "m4a"
    assert resolved.template == "{title}"
    assert resolved.playlist_folder == "copy"
    assert resolved.playlist_numbering is True


def test_explicit_override_beats_everything(db):
    conn, tmp = db
    config = Config(music_dir=tmp / "config-root")
    TrackRepository(conn).upsert_metadata(make_track())
    persist_job_options(conn, [VIDEO], _options(tmp / "persistido"), when=NOW)

    explicit = resolve_job_options(
        conn,
        TrackRepository(conn).get(VIDEO),
        config,
        dest=tmp / "elegida",
        audio_format="opus",
        template="{artist}/{title}",
        playlist_folder="copy",
        playlist_numbering=False,
    )
    assert explicit.dest_root == tmp / "elegida"
    assert explicit.audio_format == "opus"
    assert explicit.playlist_folder == "copy"


def test_persisted_destination_survives_a_new_connection(db):
    conn, tmp = db
    config = Config(music_dir=tmp / "config-root")
    TrackRepository(conn).upsert_metadata(make_track())
    persist_job_options(conn, [VIDEO], _options(tmp / "persistido"), when=NOW)

    # Simula reinicio: conexión nueva sobre el mismo archivo.
    from ytm_dl.db import connect

    fresh = connect(tmp / "jobs.db")
    try:
        again = resolve_job_options(fresh, TrackRepository(fresh).get(VIDEO), config)
    finally:
        fresh.close()
    assert again.dest_root == tmp / "persistido"


def test_known_roots_include_config_and_used_destinations(db):
    conn, tmp = db
    config = Config(music_dir=tmp / "config-root")
    register_root(conn, tmp / "usada", when=NOW)
    roots = known_roots(conn, config)
    assert (tmp / "config-root").resolve() in roots
    assert (tmp / "usada").resolve() in roots


def test_stale_file_outside_known_roots_is_never_removed(db, tmp_path: Path):
    conn, tmp = db
    config = Config(music_dir=tmp / "config-root")
    register_root(conn, tmp / "usada", when=NOW)
    roots = known_roots(conn, config)

    outside = tmp_path.parent / "ajeno" / "cancion.opus"
    outside.parent.mkdir(parents=True, exist_ok=True)
    outside.write_bytes(b"no tocar")

    assert inside_roots(outside, roots) is False
    assert _remove_stale_file(outside, roots) is False
    assert outside.exists()

    inside = tmp / "usada" / "Artist" / "Album" / "track.opus"
    inside.parent.mkdir(parents=True)
    inside.write_bytes(b"viejo")
    assert _remove_stale_file(inside, roots) is True
    assert not inside.exists()
