"""Pruebas de los modelos y de la serialización de marcas de tiempo."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone

import pytest

from ytm_dl.models import (
    Source,
    SourceType,
    Track,
    TrackStatus,
    parse_timestamp,
    serialize_timestamp,
    utcnow,
)


def test_utcnow_is_aware() -> None:
    now = utcnow()
    assert now.tzinfo is UTC
    assert now.microsecond == 0


def test_timestamp_roundtrip() -> None:
    moment = datetime(2026, 12, 5, 18, 30, 45, tzinfo=UTC)
    text = serialize_timestamp(moment)

    assert text == "2026-12-05T18:30:45Z"
    assert parse_timestamp(text) == moment


def test_timestamp_converts_to_utc() -> None:
    moment = datetime(2026, 12, 5, 12, 0, tzinfo=timezone(timedelta(hours=-6)))
    assert serialize_timestamp(moment) == "2026-12-05T18:00:00Z"


def test_timestamp_naive_is_assumed_utc() -> None:
    naive = datetime(2026, 1, 2, 3, 4, 5)
    assert serialize_timestamp(naive) == "2026-01-02T03:04:05Z"
    assert parse_timestamp("2026-01-02T03:04:05Z").tzinfo is UTC


def test_track_defaults() -> None:
    track = Track(video_id="abc", title="Canción")

    assert track.status is TrackStatus.PENDING
    assert track.attempts == 0
    assert track.file_path is None
    assert track.error_msg is None
    assert track.created_at.tzinfo is UTC


def test_track_accepts_status_as_string() -> None:
    track = Track(video_id="abc", title="Canción", status="done")  # type: ignore[arg-type]
    assert track.status is TrackStatus.DONE


def test_track_rejects_unknown_status() -> None:
    with pytest.raises(ValueError):
        Track(video_id="abc", title="Canción", status="finished")  # type: ignore[arg-type]


def test_track_rejects_empty_video_id() -> None:
    with pytest.raises(ValueError, match="video_id"):
        Track(video_id="  ", title="Canción")


def test_source_defaults_and_enum() -> None:
    source = Source(url="https://music.youtube.com/playlist?list=OLAK5uy_x", type=SourceType.ALBUM)
    assert source.type is SourceType.ALBUM
    assert source.subscribed is False
    assert source.options_json == "{}"
    assert source.id is None

    coerced = Source(url="https://example.invalid/x", type="playlist")  # type: ignore[arg-type]
    assert coerced.type is SourceType.PLAYLIST


def test_source_rejects_unknown_type() -> None:
    with pytest.raises(ValueError):
        Source(url="https://example.invalid/x", type="mixtape")  # type: ignore[arg-type]
