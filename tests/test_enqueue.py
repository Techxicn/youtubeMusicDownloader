"""Encolar subconjuntos (vista previa) y el flag `wanted`."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from fakes import FakeApi
from ytm_dl.config import Config, db_path
from ytm_dl.core.enqueue import enqueue_selection
from ytm_dl.core.resolver import Resolver
from ytm_dl.core.subscriptions import SubscriptionOptions
from ytm_dl.core.urls import parse_url
from ytm_dl.db import initialize_database
from ytm_dl.db.repositories import SourceRepository, TrackRepository
from ytm_dl.models import TrackStatus

NOW = datetime(2026, 8, 1, 12, 0, 0, tzinfo=UTC)
URL = "https://music.youtube.com/playlist?list=PLsel1234567890"


def entry(video_id: str, title: str) -> dict[str, Any]:
    return {
        "videoId": video_id,
        "title": title,
        "duration_seconds": 180,
        "videoType": "MUSIC_VIDEO_TYPE_ATV",
        "artists": [{"name": "Artista"}],
        "album": {"name": "Álbum", "id": "MPREb_x"},
    }


PAYLOAD = {
    "title": "Lista",
    "trackCount": 3,
    "tracks": [
        entry("aaa11111111", "Uno"),
        entry("bbb22222222", "Dos"),
        entry("ccc33333333", "Tres"),
    ],
}
ALBUM = {"title": "Álbum", "trackCount": 3, "tracks": []}


@pytest.fixture
def resolved():
    api = FakeApi(playlist=PAYLOAD, album=ALBUM, search=[])
    resolver = Resolver(api, enrich=False, sleep=lambda _s: None)
    return parse_url(URL), resolver.resolve(parse_url(URL))


@pytest.fixture
def conn(sandbox: Path):
    connection = initialize_database(db_path())[0]
    yield connection
    connection.close()


class TestEnqueueSelection:
    def test_only_selected_tracks_are_queued(self, conn, resolved) -> None:
        parsed, result = resolved

        summary = enqueue_selection(
            conn, parsed, result, ["aaa11111111", "ccc33333333"], config=Config(), when=NOW
        )

        assert summary.queued == 2
        assert summary.skipped_done == 0
        assert summary.known == 1
        assert summary.subscribed is False
        tracks = TrackRepository(conn)
        assert tracks.get("bbb22222222") is None  # ni siquiera se guardó
        assert tracks.pending_count() == 2
        source = SourceRepository(conn).get(summary.source_id)
        assert source is not None and source.subscribed is False
        assert SourceRepository(conn).count_source_tracks(summary.source_id) == 2

    def test_subscribe_keeps_unselected_as_known_only(self, conn, resolved) -> None:
        parsed, result = resolved

        summary = enqueue_selection(
            conn,
            parsed,
            result,
            ["aaa11111111"],
            config=Config(),
            subscribe_to=True,
            options=SubscriptionOptions(format="m4a"),
            when=NOW,
        )

        assert summary.subscribed is True
        assert summary.queued == 1
        assert summary.known == 2
        tracks = TrackRepository(conn)
        assert tracks.pending_count() == 1
        assert tracks.get("bbb22222222").wanted is False  # type: ignore[union-attr]
        assert tracks.get("ccc33333333").wanted is False  # type: ignore[union-attr]
        # la cola no puede reclamarlas
        claimed = tracks.claim_next(NOW)
        assert claimed is not None and claimed.video_id == "aaa11111111"
        assert tracks.claim_next(NOW) is None
        source = SourceRepository(conn).get(summary.source_id)
        assert source is not None and source.subscribed is True
        assert SourceRepository(conn).count_source_tracks(summary.source_id) == 3

    def test_done_tracks_are_not_requeued(self, conn, resolved) -> None:
        parsed, result = resolved
        tracks = TrackRepository(conn)
        for track in result.tracks:
            tracks.upsert_metadata(track)
        tracks.mark_done("aaa11111111", file_path="/tmp/a.opus", when=NOW)

        summary = enqueue_selection(
            conn, parsed, result, ["aaa11111111", "bbb22222222"], config=Config(), when=NOW
        )

        assert summary.skipped_done == 1
        assert summary.queued == 1
        assert tracks.get("aaa11111111").status is TrackStatus.DONE  # type: ignore[union-attr]

    def test_empty_selection_is_an_error(self, conn, resolved) -> None:
        parsed, result = resolved
        with pytest.raises(ValueError):
            enqueue_selection(conn, parsed, result, [], config=Config(), when=NOW)


class TestWantedFilter:
    def test_unwanted_tracks_are_skipped_by_the_queue(self, conn, resolved) -> None:
        parsed, result = resolved
        enqueue_selection(
            conn, parsed, result, ["aaa11111111"], config=Config(), subscribe_to=True, when=NOW
        )
        tracks = TrackRepository(conn)

        assert tracks.pending_count() == 1
        first = tracks.claim_next(NOW)
        assert first is not None and first.video_id == "aaa11111111"
        assert tracks.claim_next(NOW) is None

        # al marcarla «querida», vuelve a ser descargable
        tracks.set_wanted(["bbb22222222"], wanted=True, when=NOW)
        second = tracks.claim_next(NOW)
        assert second is not None and second.video_id == "bbb22222222"
