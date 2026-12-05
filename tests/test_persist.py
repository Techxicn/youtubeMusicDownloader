"""Pruebas de la persistencia idempotente (`resolve --save`)."""

from __future__ import annotations

import sqlite3
from dataclasses import replace
from datetime import UTC, datetime

import pytest

from ytm_dl.core.persist import SaveSummary, save_resolution
from ytm_dl.core.resolver import ResolveResult
from ytm_dl.db import SourceRepository, TrackRepository
from ytm_dl.db.repositories import RepositoryError
from ytm_dl.models import Source, SourceType, Track, TrackStatus

URL = "https://music.youtube.com/playlist?list=PLnmGglTWI8qttk2Dsmftf7CW4dKvesiTq"
NOW = datetime(2026, 12, 5, 12, 0, 0, tzinfo=UTC)


def make_result(tracks: list[Track], *, title: str | None = "Playlist") -> ResolveResult:
    return ResolveResult(
        source_url=URL, source_type=SourceType.PLAYLIST, title=title, tracks=tracks
    )


def sample_tracks() -> list[Track]:
    return [
        Track(video_id="aaaaaaaaaaa", title="Uno", artist="A", album="Álbum", year=2001),
        Track(video_id="bbbbbbbbbbb", title="Dos", artist="B", album="Álbum", year=2002),
        Track(video_id="ccccccccccc", title="Tres", artist="C", album=None, year=None),
    ]


def count(conn: sqlite3.Connection, table: str) -> int:
    return int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])


class TestSaveResolution:
    def test_inserts_source_tracks_and_links(self, memory_db: sqlite3.Connection) -> None:
        result = make_result(sample_tracks())

        summary = save_resolution(memory_db, result, now=NOW)

        assert isinstance(summary, SaveSummary)
        assert (summary.inserted, summary.updated, summary.linked) == (3, 0, 3)
        assert count(memory_db, "sources") == 1
        assert count(memory_db, "tracks") == 3
        assert count(memory_db, "source_tracks") == 3

        source = SourceRepository(memory_db).get_by_url(URL)
        assert source is not None
        assert source.id == summary.source_id
        assert source.title == "Playlist"
        assert source.type is SourceType.PLAYLIST
        assert source.subscribed is False

        stored = TrackRepository(memory_db).get("aaaaaaaaaaa")
        assert stored is not None
        assert stored.status is TrackStatus.PENDING
        assert stored.file_path is None
        assert stored.attempts == 0

    def test_positions_follow_the_list_order(self, memory_db: sqlite3.Connection) -> None:
        save_resolution(memory_db, make_result(sample_tracks()), now=NOW)

        rows = memory_db.execute(
            "SELECT video_id, position FROM source_tracks ORDER BY position"
        ).fetchall()
        assert [(row["video_id"], row["position"]) for row in rows] == [
            ("aaaaaaaaaaa", 1),
            ("bbbbbbbbbbb", 2),
            ("ccccccccccc", 3),
        ]

    def test_second_save_is_idempotent(self, memory_db: sqlite3.Connection) -> None:
        result = make_result(sample_tracks())
        first = save_resolution(memory_db, result, now=NOW)
        second = save_resolution(memory_db, result, now=NOW)

        assert (first.inserted, first.updated) == (3, 0)
        assert (second.inserted, second.updated) == (0, 3)
        assert count(memory_db, "sources") == 1
        assert count(memory_db, "tracks") == 3
        assert count(memory_db, "source_tracks") == 3

    def test_metadata_is_refreshed_on_the_second_save(self, memory_db: sqlite3.Connection) -> None:
        save_resolution(memory_db, make_result(sample_tracks()), now=NOW)
        renamed = sample_tracks()
        renamed[0] = replace(renamed[0], title="Uno (remaster)", year=2020, album_artist="AA")

        save_resolution(memory_db, make_result(renamed), now=NOW)

        stored = TrackRepository(memory_db).get("aaaaaaaaaaa")
        assert stored is not None
        assert stored.title == "Uno (remaster)"
        assert stored.year == 2020
        assert stored.album_artist == "AA"

    def test_done_tracks_keep_status_and_file_path(self, memory_db: sqlite3.Connection) -> None:
        tracks = TrackRepository(memory_db)
        save_resolution(memory_db, make_result(sample_tracks()), now=NOW)
        tracks.update_status("aaaaaaaaaaa", TrackStatus.DONE, file_path="/música/uno.opus")
        before = tracks.get("aaaaaaaaaaa")
        assert before is not None

        refreshed = sample_tracks()
        refreshed[0] = replace(refreshed[0], title="Título nuevo")
        summary = save_resolution(memory_db, make_result(refreshed), now=NOW)

        after = tracks.get("aaaaaaaaaaa")
        assert after is not None
        assert summary.done_untouched == 1
        assert after.status is TrackStatus.DONE
        assert after.file_path == "/música/uno.opus"
        assert after.attempts == before.attempts
        assert after.title == "Título nuevo"

    def test_subscription_and_target_dir_are_preserved(self, memory_db: sqlite3.Connection) -> None:
        sources = SourceRepository(memory_db)
        existing = sources.insert(
            Source(
                url=URL,
                type=SourceType.PLAYLIST,
                title="Viejo",
                subscribed=True,
                target_dir="/música/playlist",
            )
        )

        save_resolution(memory_db, make_result(sample_tracks(), title="Nuevo"), now=NOW)

        stored = sources.get(existing.id or 0)
        assert stored is not None
        assert stored.subscribed is True
        assert stored.target_dir == "/música/playlist"
        assert stored.title == "Nuevo"
        assert count(memory_db, "sources") == 1

    def test_empty_result_still_registers_the_source(self, memory_db: sqlite3.Connection) -> None:
        summary = save_resolution(memory_db, make_result([], title=None), now=NOW)

        assert (summary.inserted, summary.updated, summary.linked) == (0, 0, 0)
        assert count(memory_db, "sources") == 1
        assert count(memory_db, "tracks") == 0

    def test_failure_rolls_back_everything(
        self, memory_db: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def boom(self: SourceRepository, source_id: int, video_id: str, position: int = 0) -> None:
            raise RepositoryError("fallo simulado al vincular")

        monkeypatch.setattr(SourceRepository, "link_track", boom)

        with pytest.raises(RepositoryError, match="fallo simulado"):
            save_resolution(memory_db, make_result(sample_tracks()), now=NOW)

        assert count(memory_db, "sources") == 0
        assert count(memory_db, "tracks") == 0
        assert count(memory_db, "source_tracks") == 0
