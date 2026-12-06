"""Motor de sincronización: novedades, protecciones e idempotencia (sin red)."""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from fakes import FakeApi
from ytm_dl.config import Config, db_path
from ytm_dl.core.errors import NetworkError
from ytm_dl.core.resolver import Resolver
from ytm_dl.core.subscriptions import (
    SubscriptionError,
    SubscriptionOptions,
    ensure_subscribable,
    subscribe,
)
from ytm_dl.core.sync import SyncEngine
from ytm_dl.core.urls import parse_url
from ytm_dl.db import initialize_database
from ytm_dl.db.repositories import (
    SourceRepository,
    SourceTrackRepository,
    SuggestionRepository,
    TrackRepository,
)
from ytm_dl.models import Source, SourceType, SuggestionKind, Track, TrackStatus, utcnow

NOW = datetime(2026, 5, 1, 12, 0, 0, tzinfo=UTC)
URL = "https://music.youtube.com/playlist?list=PLsync1234567890"
QUIET = Config(pause_min_s=0.0, pause_max_s=0.0)


def entry(
    video_id: str,
    *,
    title: str = "Pista",
    artist: str = "Artista",
    duration: int = 180,
    album: str = "Álbum",
    album_id: str = "MPREb_x",
) -> dict[str, Any]:
    return {
        "videoId": video_id,
        "title": title,
        "duration_seconds": duration,
        "videoType": "MUSIC_VIDEO_TYPE_ATV",
        "artists": [{"name": artist}],
        "album": {"name": album, "id": album_id},
    }


def payload(*tracks: dict[str, Any], title: str = "Lista", declared: int | None = None) -> dict:
    return {
        "title": title,
        "trackCount": declared if declared is not None else len(tracks),
        "tracks": list(tracks),
    }


def three_tracks() -> list[dict[str, Any]]:
    return [
        entry("aaa11111111", title="Uno"),
        entry("bbb22222222", title="Dos"),
        entry("ccc33333333", title="Tres"),
    ]


ALBUM_PAYLOAD = {"title": "Álbum", "trackCount": 3, "tracks": []}


def open_db() -> sqlite3.Connection:
    conn, _before, _after = initialize_database(db_path())
    return conn


def fake_api(listing: dict, *, album: dict | None = None) -> Any:
    return FakeApi(playlist=listing, album=album or ALBUM_PAYLOAD)


def seed_subscription(
    conn: sqlite3.Connection,
    listing: dict,
    *,
    options: SubscriptionOptions | None = None,
) -> int:
    api = fake_api(listing)
    resolver = Resolver(api, config=QUIET, enrich=False, sleep=lambda _s: None)
    parsed = parse_url(URL)
    result = resolver.resolve(parsed)
    summary = subscribe(conn, parsed, result, options=options, when=NOW)
    return summary.source_id


def engine(conn: sqlite3.Connection, listing: dict, **kwargs: Any) -> SyncEngine:
    return SyncEngine(
        conn,
        fake_api(listing),
        config=QUIET,
        now=lambda: NOW,
        clock=lambda: 0.0,
        sleep=kwargs.pop("sleep", lambda _s: None),
        rng=lambda low, _high: low,
        **kwargs,
    )


def source_by_id(conn: sqlite3.Connection, source_id: int) -> Source:
    stored = SourceRepository(conn).get(source_id)
    assert stored is not None
    return stored


@pytest.fixture
def conn(sandbox: Path) -> sqlite3.Connection:
    connection = open_db()
    yield connection
    connection.close()


class TestSubscribe:
    def test_baseline_has_no_suggestions(self, conn: sqlite3.Connection) -> None:
        source_id = seed_subscription(conn, payload(*three_tracks()))

        stored = source_by_id(conn, source_id)
        assert stored.subscribed is True
        assert stored.external_id == "PLsync1234567890"
        assert stored.last_track_count == 3
        assert SuggestionRepository(conn).count_pending() == 0
        assert len(SourceTrackRepository(conn).snapshot(source_id)) == 3
        assert TrackRepository(conn).pending_count(source_id=source_id) == 3

    def test_options_are_saved_and_validated(self, conn: sqlite3.Connection) -> None:
        options = SubscriptionOptions(
            format="m4a", template="{artist}/{title}", target_dir="/música"
        )
        source_id = seed_subscription(conn, payload(*three_tracks()), options=options)

        stored = source_by_id(conn, source_id)
        assert stored.target_dir == "/música"
        assert json.loads(stored.options_json) == {
            "format": "m4a",
            "template": "{artist}/{title}",
        }

    @pytest.mark.parametrize("bad", [{"format": "flac"}, {"template": "{desconocido}"}])
    def test_invalid_options_are_rejected(self, bad: dict[str, str]) -> None:
        with pytest.raises(SubscriptionError):
            SubscriptionOptions(format=bad.get("format", "opus"), template=bad.get("template"))

    def test_unknown_keys_are_rejected(self) -> None:
        with pytest.raises(SubscriptionError, match="desconocidas"):
            SubscriptionOptions.from_json('{"format": "opus", "bitrate": 320}')

    def test_radio_and_track_are_rejected(self) -> None:
        radio = parse_url("https://music.youtube.com/watch?v=GaEG7K2xs6o&list=RDAMVMGaEG7K2xs6o")
        track = parse_url("https://music.youtube.com/watch?v=GaEG7K2xs6o")
        with pytest.raises(SubscriptionError, match="radios"):
            ensure_subscribable(radio)
        with pytest.raises(SubscriptionError, match="playlists y álbumes"):
            ensure_subscribable(track)


class TestNewsDetection:
    def test_new_track_is_suggested_but_not_queued(self, conn: sqlite3.Connection) -> None:
        source_id = seed_subscription(conn, payload(*three_tracks()))
        fourth = entry("ddd44444444", title="Cuatro")

        result = engine(conn, payload(*three_tracks(), fourth)).check(source_by_id(conn, source_id))

        assert not result.aborted
        assert [item.track.video_id for item in result.suggested] == ["ddd44444444"]
        assert result.suggested[0].kind is SuggestionKind.NEW
        assert result.suggestions_added == 1
        assert SuggestionRepository(conn).count_pending() == 1
        # el track existe (FK) pero la cola no lo toca sin confirmar
        stored = TrackRepository(conn).get("ddd44444444")
        assert stored is not None and stored.status is TrackStatus.PENDING
        # el conteo descargable sigue siendo 3: la sugerencia no cuenta
        assert TrackRepository(conn).pending_count(source_id=source_id) == 3
        assert TrackRepository(conn).claim_next(utcnow()) is not None

    def test_suggested_track_is_not_claimable(self, conn: sqlite3.Connection) -> None:
        source_id = seed_subscription(conn, payload(*three_tracks()))
        engine(conn, payload(*three_tracks(), entry("ddd44444444"))).check(
            source_by_id(conn, source_id)
        )
        tracks = TrackRepository(conn)
        # descarga las tres confirmadas
        while (track := tracks.claim_next(utcnow())) is not None:
            tracks.mark_done(track.video_id, file_path=f"/tmp/{track.video_id}.opus", when=NOW)

        assert tracks.claim_next(utcnow()) is None
        assert tracks.get("ddd44444444").status is TrackStatus.PENDING  # type: ignore[union-attr]
        assert tracks.pending_count() == 0  # la sugerencia no es descargable

    def test_second_sync_does_not_duplicate(self, conn: sqlite3.Connection) -> None:
        source_id = seed_subscription(conn, payload(*three_tracks()))
        listing = payload(*three_tracks(), entry("ddd44444444"))
        engine(conn, listing).check(source_by_id(conn, source_id))

        second = engine(conn, listing).check(source_by_id(conn, source_id))

        assert second.suggested == []
        assert second.suggestions_added == 0
        assert SuggestionRepository(conn).count_pending() == 1

    def test_accepting_makes_it_downloadable(self, conn: sqlite3.Connection) -> None:
        source_id = seed_subscription(conn, payload(*three_tracks()))
        engine(conn, payload(*three_tracks(), entry("ddd44444444"))).check(
            source_by_id(conn, source_id)
        )
        suggestions = SuggestionRepository(conn)

        assert suggestions.accept(["ddd44444444"], when=NOW) == 1

        tracks = TrackRepository(conn)
        claimed = tracks.claim_next(utcnow())
        assert claimed is not None
        assert claimed.video_id in {"aaa11111111", "bbb22222222", "ccc33333333", "ddd44444444"}

    def test_dismissed_never_comes_back(self, conn: sqlite3.Connection) -> None:
        source_id = seed_subscription(conn, payload(*three_tracks()))
        listing = payload(*three_tracks(), entry("ddd44444444"))
        engine(conn, listing).check(source_by_id(conn, source_id))
        suggestions = SuggestionRepository(conn)

        assert suggestions.dismiss(["ddd44444444"], when=NOW) == 1
        engine(conn, listing).check(source_by_id(conn, source_id))

        assert suggestions.count_pending() == 0
        assert TrackRepository(conn).pending_count() == 3

    def test_track_already_downloaded_is_linked_not_suggested(
        self, conn: sqlite3.Connection, tmp_path: Path
    ) -> None:
        source_id = seed_subscription(conn, payload(*three_tracks()))
        tracks = TrackRepository(conn)
        tracks.insert(Track(video_id="ddd44444444", title="Cuatro", status=TrackStatus.DONE))
        file = tmp_path / "cuatro.opus"
        file.write_bytes(b"x")
        tracks.mark_done("ddd44444444", file_path=str(file), when=NOW)

        result = engine(conn, payload(*three_tracks(), entry("ddd44444444"))).check(
            source_by_id(conn, source_id)
        )

        assert [track.video_id for track in result.library] == ["ddd44444444"]
        assert result.suggested == []
        assert SourceTrackRepository(conn).snapshot(source_id)["ddd44444444"] is None

    def test_possible_duplicate_is_flagged(self, conn: sqlite3.Connection) -> None:
        source_id = seed_subscription(conn, payload(*three_tracks()))
        tracks = TrackRepository(conn)
        tracks.insert(Track(video_id="old11111111", title="Cuatro", duration_s=180))
        tracks.mark_done(
            "old11111111", file_path="/tmp/old.opus", when=NOW, measured_duration_s=180
        )

        result = engine(conn, payload(*three_tracks(), entry("new11111111", title="Cuatro"))).check(
            source_by_id(conn, source_id)
        )

        assert len(result.suggested) == 1
        assert result.suggested[0].kind is SuggestionKind.DUPLICATE
        assert "old11111111" in (result.suggested[0].note or "")


class TestRemovals:
    def test_removed_track_keeps_its_file(self, conn: sqlite3.Connection, tmp_path: Path) -> None:
        source_id = seed_subscription(conn, payload(*three_tracks()))
        tracks = TrackRepository(conn)
        file = tmp_path / "dos.opus"
        file.write_bytes(b"audio")
        tracks.mark_done("bbb22222222", file_path=str(file), when=NOW)

        result = engine(conn, payload(*three_tracks()[:2])).check(source_by_id(conn, source_id))

        assert [track.video_id for track in result.removed] == ["ccc33333333"]
        assert file.exists()
        assert tracks.get("ccc33333333") is not None
        assert SourceTrackRepository(conn).snapshot(source_id)["ccc33333333"] is not None

    def test_returning_track_is_cleared_and_not_new(self, conn: sqlite3.Connection) -> None:
        source_id = seed_subscription(conn, payload(*three_tracks()))
        engine(conn, payload(*three_tracks()[:2])).check(source_by_id(conn, source_id))

        result = engine(conn, payload(*three_tracks())).check(source_by_id(conn, source_id))

        assert [track.video_id for track in result.returned] == ["ccc33333333"]
        assert result.suggested == []
        assert SourceTrackRepository(conn).snapshot(source_id)["ccc33333333"] is None


class TestProtections:
    def _assert_untouched(self, conn: sqlite3.Connection, source_id: int, before: dict) -> None:
        assert SourceTrackRepository(conn).snapshot(source_id) == before
        assert SuggestionRepository(conn).count_pending() == 0
        stored = source_by_id(conn, source_id)
        assert stored.last_check_error

    def test_incomplete_response_changes_nothing(self, conn: sqlite3.Connection) -> None:
        source_id = seed_subscription(conn, payload(*three_tracks()))
        before = SourceTrackRepository(conn).snapshot(source_id)

        result = engine(conn, payload(three_tracks()[0], declared=3)).check(
            source_by_id(conn, source_id)
        )

        assert result.aborted
        assert "incompleta" in (result.error or "")
        self._assert_untouched(conn, source_id, before)

    def test_empty_response_changes_nothing(self, conn: sqlite3.Connection) -> None:
        source_id = seed_subscription(conn, payload(*three_tracks()))
        before = SourceTrackRepository(conn).snapshot(source_id)

        result = engine(conn, payload()).check(source_by_id(conn, source_id))

        assert result.aborted
        assert "vacía" in (result.error or "") or "no devolvió pistas" in (result.error or "")
        self._assert_untouched(conn, source_id, before)

    def test_massive_drop_changes_nothing(self, conn: sqlite3.Connection) -> None:
        many = [entry(f"vid{i:08d}", title=f"Pista {i}") for i in range(12)]
        source_id = seed_subscription(conn, payload(*many))
        before = SourceTrackRepository(conn).snapshot(source_id)

        result = engine(conn, payload(*many[:4])).check(source_by_id(conn, source_id))

        assert result.aborted and "caída masiva" in (result.error or "")
        self._assert_untouched(conn, source_id, before)

    def test_network_error_does_not_block_other_sources(self, conn: sqlite3.Connection) -> None:
        first = seed_subscription(conn, payload(*three_tracks()))
        second_url = "https://music.youtube.com/playlist?list=PLotra1234567890"
        second_payload = payload(entry("eee55555555", title="Otra"))
        resolver = Resolver(fake_api(second_payload), config=QUIET, enrich=False)
        subscribe(conn, parse_url(second_url), resolver.resolve(parse_url(second_url)), when=NOW)
        second = SourceRepository(conn).get_by_url(second_url)
        assert second is not None and second.id is not None

        class FlakyEngine(SyncEngine):
            def _listing(self, source: Source):
                if source.id == first:
                    raise NetworkError("sin red")
                return super()._listing(source)

        engine = FlakyEngine(
            conn, fake_api(second_payload), config=QUIET, now=lambda: NOW, sleep=lambda _s: None
        )
        results = engine.check_all()

        assert results[0].aborted and "sin red" in (results[0].error or "")
        assert not results[1].aborted
        assert SourceRepository(conn).get(first).last_check_error  # type: ignore[union-attr]

    def test_rate_limit_adds_extra_pause(self, conn: sqlite3.Connection) -> None:
        first = seed_subscription(conn, payload(*three_tracks()))
        second_payload = payload(entry("eee55555555", title="Otra"))
        second_url = "https://music.youtube.com/playlist?list=PLsegunda123456"
        resolver = Resolver(fake_api(second_payload), config=QUIET, enrich=False)
        subscribe(conn, parse_url(second_url), resolver.resolve(parse_url(second_url)), when=NOW)
        sleeps: list[float] = []

        class LimitedEngine(SyncEngine):
            def _listing(self, source: Source):
                if source.id == first:
                    raise NetworkError("HTTP Error 429: Too Many Requests")
                return super()._listing(source)

        sync_engine = LimitedEngine(
            conn,
            fake_api(second_payload),
            config=Config(pause_min_s=1.0, pause_max_s=1.0),
            now=lambda: NOW,
            sleep=sleeps.append,
            rng=lambda low, _high: low,
        )
        results = sync_engine.check_all()

        assert results[0].aborted and results[1].aborted is False
        assert sleeps and sleeps[0] >= 20.0


class TestDryRun:
    def test_dry_run_reports_without_writing(self, conn: sqlite3.Connection) -> None:
        source_id = seed_subscription(conn, payload(*three_tracks()))
        before = SourceTrackRepository(conn).snapshot(source_id)

        result = engine(conn, payload(*three_tracks(), entry("ddd44444444"))).check(
            source_by_id(conn, source_id), dry_run=True
        )

        assert len(result.suggested) == 1
        assert SuggestionRepository(conn).count_pending() == 0
        assert SourceTrackRepository(conn).snapshot(source_id) == before


class TestOptionsApplied:
    def test_source_options_override_global_config(self) -> None:
        options = SubscriptionOptions(format="m4a", template="{artist} - {title}")
        config = options.apply(Config(music_dir="/música", audio_format="opus"))

        assert config.audio_format == "m4a"
        assert config.filename_template == "{artist} - {title}"
        assert config.music_dir == Path("/música")

    def test_album_and_playlist_are_subscribable(self) -> None:
        ensure_subscribable(parse_url(URL))
        ensure_subscribable(parse_url("https://music.youtube.com/playlist?list=OLAK5uy_abc&si=x"))
        assert SourceType.ALBUM.value == "album"


def test_unenriched_new_track_is_a_suggestion_not_an_anomaly(
    sandbox: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    conn = open_db()
    try:
        source_id = seed_subscription(conn, payload(*three_tracks()))
        listing = payload(*three_tracks(), entry("ddd44444444"))
        eng = engine(conn, listing)
        # Simula que el álbum de la pista nueva no se pudo leer (sin enriquecer).
        monkeypatch.setattr(eng, "_enrich", lambda tracks: None)

        result = eng.check(source_by_id(conn, source_id))

        assert not result.aborted
        assert [item.track.video_id for item in result.suggested] == ["ddd44444444"]
        assert result.anomalies == []
        assert result.suggestions_added == 1
    finally:
        conn.close()
