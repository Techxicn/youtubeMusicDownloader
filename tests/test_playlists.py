"""Carpetas extra de playlist: enlaces físicos, copias, `.m3u8` y reparaciones."""

from __future__ import annotations

import errno
import os
from datetime import UTC, datetime
from pathlib import Path

import pytest

from ytm_dl.config import Config
from ytm_dl.core.jobs import JobOptions
from ytm_dl.core.playlists import (
    build_source,
    folder_for,
    link_name,
    playlist_sources,
    rebuild,
    refresh_track,
    write_m3u8,
)
from ytm_dl.db import initialize_database
from ytm_dl.db.repositories import SourceRepository, TrackRepository
from ytm_dl.models import Source, SourceType, Track, TrackStatus

NOW = datetime(2026, 12, 6, 4, 0, tzinfo=UTC)


@pytest.fixture()
def db(tmp_path: Path):
    conn, _, _ = initialize_database(tmp_path / "pl.db")
    try:
        yield conn, tmp_path
    finally:
        conn.close()


def make_source(conn, *, title="Lista", url="https://music.youtube.com/playlist?list=PL1"):
    source = Source(
        url=url,
        type=SourceType.PLAYLIST,
        external_id=url.rsplit("=", 1)[-1],
        title=title,
        subscribed=True,
        created_at=NOW,
        updated_at=NOW,
    )
    return SourceRepository(conn).insert(source)


def make_done(conn, root: Path, video_id: str, title: str, *, artist="Artista", seconds=180):
    path = root / "Artista" / "Álbum" / f"{title}.opus"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\x00" * 1024)
    track = Track(
        video_id=video_id,
        title=title,
        artist=artist,
        album="Álbum",
        album_artist=artist,
        duration_s=seconds,
        status=TrackStatus.DONE,
        file_path=str(path),
        size_bytes=1024,
        downloaded_at=NOW,
    )
    TrackRepository(conn).insert(track)
    return track


def with_tracks(conn, *, title="Lista", url="https://music.youtube.com/playlist?list=PL1"):
    source = make_source(conn, title=title, url=url)
    return source


def config_for(root: Path, **kwargs) -> Config:
    return Config(music_dir=root, **kwargs)


def test_hardlink_shares_the_inode(tmp_path: Path) -> None:
    conn, _, _ = initialize_database(tmp_path / "pl.db")
    try:
        root = tmp_path / "música"
        source = with_tracks(conn)
        track = make_done(conn, root, "aaa11111111", "Primera")
        SourceRepository(conn).link_track(int(source.id), track.video_id, 0)
        cfg = config_for(root)

        report = build_source(conn, source, cfg, mode="hardlink", numbering=False)

        link = report.folder / link_name(track, 0, numbering=False)
        assert link.exists()
        assert link.samefile(track.file_path)
        stat = link.stat()
        assert stat.st_nlink == 2
        assert report.bytes_written == 0
        assert report.m3u8 is not None and report.m3u8.exists()
    finally:
        conn.close()


def test_copy_mode_duplicates_bytes(tmp_path: Path) -> None:
    conn, _, _ = initialize_database(tmp_path / "pl.db")
    try:
        root = tmp_path / "música"
        source = with_tracks(conn)
        track = make_done(conn, root, "aaa11111111", "Primera")
        SourceRepository(conn).link_track(int(source.id), track.video_id, 0)

        report = build_source(conn, source, config_for(root), mode="copy", numbering=False)

        link = report.folder / link_name(track, 0, numbering=False)
        assert link.exists() and not link.samefile(track.file_path)
        assert report.bytes_written == 1024
        assert report.copied == 1
    finally:
        conn.close()


def test_hardlink_falls_back_to_copy(tmp_path: Path, monkeypatch) -> None:
    conn, _, _ = initialize_database(tmp_path / "pl.db")
    try:
        root = tmp_path / "música"
        source = with_tracks(conn)
        track = make_done(conn, root, "aaa11111111", "Primera")
        SourceRepository(conn).link_track(int(source.id), track.video_id, 0)

        def broken_link(*args, **kwargs):
            raise OSError(errno.EXDEV, "sistema de archivos distinto")

        monkeypatch.setattr(os, "link", broken_link)
        report = build_source(conn, source, config_for(root), mode="hardlink", numbering=False)

        link = report.folder / link_name(track, 0, numbering=False)
        assert link.exists() and not link.samefile(track.file_path)
        assert report.copied == 1
        assert any("sin enlace físico" in problem for problem in report.skipped)
    finally:
        conn.close()


def test_rebuild_is_idempotent(tmp_path: Path) -> None:
    conn, _, _ = initialize_database(tmp_path / "pl.db")
    try:
        root = tmp_path / "música"
        source = with_tracks(conn)
        track = make_done(conn, root, "aaa11111111", "Primera")
        SourceRepository(conn).link_track(int(source.id), track.video_id, 0)

        first = build_source(conn, source, config_for(root), mode="hardlink", numbering=False)
        second = build_source(conn, source, config_for(root), mode="hardlink", numbering=False)

        assert first.linked == 1
        assert second.unchanged == 1 and second.linked == 0
        assert len(list(first.folder.iterdir())) == 2  # enlace + m3u8
    finally:
        conn.close()


def test_existing_name_is_never_overwritten(tmp_path: Path) -> None:
    conn, _, _ = initialize_database(tmp_path / "pl.db")
    try:
        root = tmp_path / "música"
        source = with_tracks(conn)
        track = make_done(conn, root, "aaa11111111", "Primera")
        SourceRepository(conn).link_track(int(source.id), track.video_id, 0)
        folder = folder_for(conn, source, root)
        folder.mkdir(parents=True)
        occupied = folder / link_name(track, 0, numbering=False)
        occupied.write_bytes(b"otro archivo")

        report = build_source(conn, source, config_for(root), mode="hardlink", numbering=False)

        assert occupied.read_bytes() == b"otro archivo"
        assert report.skipped and "nombre ocupado" in report.skipped[0]
        assert (folder / "Artista - Primera [aaa11111111].opus").exists()
    finally:
        conn.close()


def test_m3u8_order_relative_paths_and_removed_track(tmp_path: Path) -> None:
    conn, _, _ = initialize_database(tmp_path / "pl.db")
    try:
        root = tmp_path / "música"
        source = with_tracks(conn)
        one = make_done(conn, root, "aaa11111111", "Primera", seconds=100)
        two = make_done(conn, root, "bbb22222222", "Segunda", seconds=200)
        gone = make_done(conn, root, "ccc33333333", "Retirada", seconds=300)
        repo = SourceRepository(conn)
        repo.link_track(int(source.id), one.video_id, 0)
        repo.link_track(int(source.id), two.video_id, 1)
        repo.link_track(int(source.id), gone.video_id, 2)
        conn.execute(
            "UPDATE source_tracks SET removed_at = ? WHERE source_id = ? AND video_id = ?",
            (NOW.isoformat(), source.id, gone.video_id),
        )
        conn.commit()

        report = build_source(conn, source, config_for(root), mode="hardlink", numbering=False)
        text = (report.m3u8 or Path("/nope")).read_text(encoding="utf-8")
        lines = text.splitlines()

        assert lines[0] == "#EXTM3U"
        assert lines[1] == "#EXTINF:100,Artista - Primera"
        assert lines[3] == "#EXTINF:200,Artista - Segunda"
        assert "../../Artista/Álbum/Primera.opus" in lines[2]
        assert "Retirada" not in text
        # La pista retirada conserva su archivo y su enlace.
        assert (root / "Artista" / "Álbum" / "Retirada.opus").exists()
        assert (report.folder / link_name(gone, 2, numbering=False)).exists()
    finally:
        conn.close()


def test_numbering_prefix_and_duplicate_playlist_names(tmp_path: Path) -> None:
    conn, _, _ = initialize_database(tmp_path / "pl.db")
    try:
        root = tmp_path / "música"
        first = with_tracks(conn, title="Igual", url="https://music.youtube.com/playlist?list=PL1")
        second = with_tracks(conn, title="Igual", url="https://music.youtube.com/playlist?list=PL2")
        track = make_done(conn, root, "aaa11111111", "Primera")
        SourceRepository(conn).link_track(int(first.id), track.video_id, 0)
        SourceRepository(conn).link_track(int(second.id), track.video_id, 0)

        report = build_source(conn, first, config_for(root), mode="hardlink", numbering=True)

        assert report.folder.name == f"Igual [{first.id}]"
        assert (report.folder / "001 - Artista - Primera.opus").exists()
        other = folder_for(conn, second, root)
        assert other.name == f"Igual [{second.id}]"
    finally:
        conn.close()


def test_off_mode_and_albums_are_ignored(tmp_path: Path) -> None:
    conn, _, _ = initialize_database(tmp_path / "pl.db")
    try:
        root = tmp_path / "música"
        playlist = with_tracks(conn)
        album = Source(
            url="https://music.youtube.com/playlist?list=OLAK5uy_x",
            type=SourceType.ALBUM,
            external_id="MPREb_x",
            title="Álbum",
            subscribed=True,
        )
        SourceRepository(conn).insert(album)
        track = make_done(conn, root, "aaa11111111", "Primera")
        SourceRepository(conn).link_track(int(playlist.id), track.video_id, 0)

        reports = rebuild(conn, config_for(root, playlist_folder="off"))
        assert reports == []
        assert not (root / "Playlists").exists()
        assert [s.id for s in playlist_sources(conn)] == [playlist.id]
    finally:
        conn.close()


def test_dry_run_creates_nothing_and_reports_estimated_bytes(tmp_path: Path) -> None:
    conn, _, _ = initialize_database(tmp_path / "pl.db")
    try:
        root = tmp_path / "música"
        source = with_tracks(conn)
        track = make_done(conn, root, "aaa11111111", "Primera")
        SourceRepository(conn).link_track(int(source.id), track.video_id, 0)

        report = rebuild(
            conn, config_for(root), source_id=int(source.id), mode="copy", dry_run=True
        )[0]

        assert report.bytes_written == 1024
        assert report.linked == 1
        assert not (root / "Playlists").exists()
    finally:
        conn.close()


def test_refresh_track_relinks_after_the_file_is_replaced(tmp_path: Path) -> None:
    conn, _, _ = initialize_database(tmp_path / "pl.db")
    try:
        root = tmp_path / "música"
        source = with_tracks(conn)
        track = make_done(conn, root, "aaa11111111", "Primera")
        SourceRepository(conn).link_track(int(source.id), track.video_id, 0)
        build_source(conn, source, config_for(root), mode="hardlink", numbering=False)
        folder = folder_for(conn, source, root)
        link = folder / link_name(track, 0, numbering=False)
        old_inode = link.stat().st_ino

        # Simula `library upgrade`: el archivo real se sustituye por otro.
        new_file = Path(track.file_path or "")
        replacement = new_file.with_suffix(".new")
        replacement.write_bytes(b"\x01" * 2048)
        os.replace(replacement, new_file)
        stored = TrackRepository(conn).get(track.video_id)
        assert stored is not None
        assert stored.file_path == str(new_file)

        job = JobOptions(
            dest_root=root, audio_format="opus", template="{title}", playlist_folder="hardlink"
        )
        refresh_track(conn, stored, config_for(root), job)

        assert link.stat().st_ino != old_inode
        assert link.samefile(new_file)
        assert link.stat().st_nlink == 2
    finally:
        conn.close()


def test_m3u8_skips_missing_files(tmp_path: Path) -> None:
    conn, _, _ = initialize_database(tmp_path / "pl.db")
    try:
        root = tmp_path / "música"
        source = with_tracks(conn)
        track = make_done(conn, root, "aaa11111111", "Primera")
        SourceRepository(conn).link_track(int(source.id), track.video_id, 0)
        (Path(track.file_path or "")).unlink()

        report = build_source(conn, source, config_for(root), mode="hardlink", numbering=False)

        assert report.missing == 1
        text = (report.m3u8 or Path("/nope")).read_text(encoding="utf-8")
        assert text.strip() == "#EXTM3U"
    finally:
        conn.close()


def test_write_m3u8_uses_source_positions(tmp_path: Path) -> None:
    conn, _, _ = initialize_database(tmp_path / "pl.db")
    try:
        root = tmp_path / "música"
        source = with_tracks(conn)
        second = make_done(conn, root, "bbb22222222", "Segunda")
        first = make_done(conn, root, "aaa11111111", "Primera")
        repo = SourceRepository(conn)
        repo.link_track(int(source.id), second.video_id, 0)
        repo.link_track(int(source.id), first.video_id, 1)
        folder = folder_for(conn, source, root)
        folder.mkdir(parents=True)

        _, entries = write_m3u8(conn, source, folder)

        assert entries == 2
        text = (folder / f"{folder.name}.m3u8").read_text(encoding="utf-8")
        assert text.index("Segunda") < text.index("Primera")
    finally:
        conn.close()
