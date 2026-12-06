"""Pruebas de esquema, migraciones, restricciones y repositorios."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from ytm_dl.db import (
    EXPECTED_TABLES,
    MIGRATIONS,
    SCHEMA_VERSION,
    Migration,
    RepositoryError,
    SchemaError,
    SchemaTooNewError,
    SourceRepository,
    TrackNotFoundError,
    TrackRepository,
    apply_migrations,
    connect,
    current_version,
    foreign_keys_enabled,
    initialize_database,
    journal_mode,
)
from ytm_dl.db.schema import table_names
from ytm_dl.models import Source, SourceType, Track, TrackStatus, utcnow

NOW = datetime(2026, 12, 5, 12, 0, 0, tzinfo=UTC)


class TestSchema:
    def test_creates_all_tables(self, memory_db: sqlite3.Connection) -> None:
        assert table_names(memory_db) == set(EXPECTED_TABLES)
        assert current_version(memory_db) == SCHEMA_VERSION

    def test_creates_indexes(self, memory_db: sqlite3.Connection) -> None:
        rows = memory_db.execute(
            "SELECT name FROM sqlite_master WHERE type = 'index' AND name LIKE 'idx_%'"
        ).fetchall()
        names = {row[0] for row in rows}
        assert {
            "idx_tracks_status",
            "idx_tracks_artist_album",
            "idx_tracks_album_id",
            "idx_sources_type",
            "idx_sources_subscribed",
            "idx_source_tracks_video",
            "idx_source_tracks_order",
        } <= names

    def test_pragmas_on_memory(self, memory_db: sqlite3.Connection) -> None:
        assert foreign_keys_enabled(memory_db) is True
        assert journal_mode(memory_db) == "memory"

    def test_pragmas_on_file(self, tmp_path: Path) -> None:
        conn = connect(tmp_path / "prueba.db")
        try:
            assert foreign_keys_enabled(conn) is True
            assert journal_mode(conn) == "wal"
        finally:
            conn.close()


class TestMigrations:
    def test_applies_from_version_zero(self, tmp_path: Path) -> None:
        conn = connect(tmp_path / "nueva.db")
        try:
            assert current_version(conn) == 0
            applied = apply_migrations(conn)
            assert [m.version for m in applied] == [m.version for m in MIGRATIONS]
            assert current_version(conn) == SCHEMA_VERSION
        finally:
            conn.close()

    def test_second_run_applies_nothing(self, memory_db: sqlite3.Connection) -> None:
        assert apply_migrations(memory_db) == []
        assert current_version(memory_db) == SCHEMA_VERSION

    def test_initialize_database_reports_versions(self, tmp_path: Path) -> None:
        path = tmp_path / "sub" / "dir" / "ytm.db"
        conn, before, after = initialize_database(path)
        conn.close()

        assert path.exists()
        assert (before, after) == (0, SCHEMA_VERSION)

        conn, before, after = initialize_database(path)
        conn.close()
        assert (before, after) == (SCHEMA_VERSION, SCHEMA_VERSION)

    def test_applies_pending_migrations_in_order(self) -> None:
        conn = connect(":memory:")
        custom = (
            Migration(1, "primera", ("CREATE TABLE a (id INTEGER PRIMARY KEY)",)),
            Migration(2, "segunda", ("CREATE TABLE b (id INTEGER PRIMARY KEY)",)),
        )
        try:
            assert [m.version for m in apply_migrations(conn, custom)] == [1, 2]
            assert current_version(conn) == 2
            assert {"a", "b"} <= table_names(conn)
        finally:
            conn.close()

    def test_resumes_from_an_older_version(self) -> None:
        conn = connect(":memory:")
        step_one = (Migration(1, "primera", ("CREATE TABLE a (id INTEGER PRIMARY KEY)",)),)
        both = (
            *step_one,
            Migration(2, "segunda", ("CREATE TABLE b (id INTEGER PRIMARY KEY)",)),
        )
        try:
            apply_migrations(conn, step_one)
            assert current_version(conn) == 1

            applied = apply_migrations(conn, both)
            assert [m.version for m in applied] == [2]
            assert current_version(conn) == 2
        finally:
            conn.close()

    def test_refuses_unknown_future_version(self, memory_db: sqlite3.Connection) -> None:
        memory_db.execute("PRAGMA user_version = 99")
        with pytest.raises(SchemaTooNewError, match="versión 99"):
            apply_migrations(memory_db)

    def test_failed_migration_rolls_back(self) -> None:
        conn = connect(":memory:")
        broken = (Migration(1, "rota", ("CREATE TABLE ok (id INTEGER)", "NO ES SQL")),)
        try:
            with pytest.raises(SchemaError, match="migración 1"):
                apply_migrations(conn, broken)
            assert current_version(conn) == 0
            assert "ok" not in table_names(conn)
        finally:
            conn.close()


class TestMigrationV2:
    """La migración 2 añade columnas sin perder los datos de una base v1."""

    def test_schema_version_is_current(self) -> None:
        assert SCHEMA_VERSION == 6

    def test_v1_database_is_upgraded_without_losing_rows(self, tmp_path: Path) -> None:
        path = tmp_path / "v1.db"
        conn = connect(path)
        try:
            apply_migrations(conn, MIGRATIONS[:1])
            assert current_version(conn) == 1
            conn.execute(
                "INSERT INTO tracks (video_id, title, artist, year) VALUES (?, ?, ?, ?)",
                ("vieja", "Canción antigua", "Artista", 1999),
            )

            applied = apply_migrations(conn)

            assert [migration.version for migration in applied] == list(
                range(2, SCHEMA_VERSION + 1)
            )
            assert current_version(conn) == SCHEMA_VERSION

            columns = {row[1] for row in conn.execute("PRAGMA table_info(tracks)")}
            assert {"album_artist", "album_id", "video_type"} <= columns

            row = conn.execute("SELECT * FROM tracks WHERE video_id = 'vieja'").fetchone()
            assert row["title"] == "Canción antigua"
            assert row["artist"] == "Artista"
            assert row["year"] == 1999
            assert row["album_artist"] is None
            assert row["album_id"] is None
            assert row["video_type"] is None

            indexes = {
                row[0]
                for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'index'")
            }
            assert "idx_tracks_album_id" in indexes
        finally:
            conn.close()

    def test_new_columns_roundtrip_through_the_repository(
        self, memory_db: sqlite3.Connection
    ) -> None:
        repo = TrackRepository(memory_db)
        repo.insert(
            Track(
                video_id="abc12345678",
                title="Título",
                album="Álbum",
                album_artist="Artista del álbum",
                album_id="MPREb_XJuqoI2ouSf",
                video_type="OMV",
            )
        )

        stored = repo.get("abc12345678")
        assert stored is not None
        assert stored.album_artist == "Artista del álbum"
        assert stored.album_id == "MPREb_XJuqoI2ouSf"
        assert stored.video_type == "OMV"

    def test_upsert_updates_the_new_metadata_columns(self, memory_db: sqlite3.Connection) -> None:
        repo = TrackRepository(memory_db)
        repo.insert(Track(video_id="v1", title="T"))
        repo.upsert_metadata(
            Track(
                video_id="v1",
                title="T",
                album="Nuevo álbum",
                album_artist="Otro",
                album_id="MPREb_otro",
                video_type="ATV",
            )
        )

        stored = repo.get("v1")
        assert stored is not None
        assert (stored.album, stored.album_artist, stored.album_id) == (
            "Nuevo álbum",
            "Otro",
            "MPREb_otro",
        )
        assert stored.video_type == "ATV"


class TestMigrationV3:
    """La migración 3 añade el seguimiento de descarga sin tocar filas existentes."""

    def test_upgrade_from_v2_keeps_rows_and_adds_columns(self, tmp_path: Path) -> None:
        path = tmp_path / "v2.db"
        conn = connect(path)
        try:
            apply_migrations(conn, MIGRATIONS[:2])
            assert current_version(conn) == 2
            conn.execute(
                "INSERT INTO tracks (video_id, title, album_artist) VALUES (?, ?, ?)",
                ("v2track", "Canción v2", "Artista"),
            )

            applied = apply_migrations(conn)

            assert [migration.version for migration in applied] == list(
                range(3, SCHEMA_VERSION + 1)
            )
            columns = {row[1] for row in conn.execute("PRAGMA table_info(tracks)")}
            assert {"counterpart_video_id", "downloaded_video_id", "source_note"} <= columns

            row = conn.execute("SELECT * FROM tracks WHERE video_id = 'v2track'").fetchone()
            assert row["title"] == "Canción v2"
            assert row["album_artist"] == "Artista"
            assert row["counterpart_video_id"] is None
            assert row["downloaded_video_id"] is None
            assert row["source_note"] is None
        finally:
            conn.close()

    def test_download_fields_roundtrip(self, memory_db: sqlite3.Connection) -> None:
        repo = TrackRepository(memory_db)
        repo.insert(
            Track(
                video_id="omvtrack123",
                title="Videoclip",
                video_type="OMV",
                counterpart_video_id="atvtrack123",
                downloaded_video_id="atvtrack123",
                source_note="OMV: se descargó el audio de la contraparte ATV",
            )
        )

        stored = repo.get("omvtrack123")
        assert stored is not None
        assert stored.counterpart_video_id == "atvtrack123"
        assert stored.downloaded_video_id == "atvtrack123"
        assert stored.source_note and "contraparte" in stored.source_note

    def test_upsert_metadata_updates_counterpart_but_not_download_tracking(
        self, memory_db: sqlite3.Connection
    ) -> None:
        repo = TrackRepository(memory_db)
        repo.insert(Track(video_id="v3", title="T"))
        repo.update_status("v3", TrackStatus.DONE, file_path="/música/v3.opus")
        memory_db.execute(
            "UPDATE tracks SET downloaded_video_id = 'otro', source_note = 'nota' "
            "WHERE video_id = 'v3'"
        )

        repo.upsert_metadata(Track(video_id="v3", title="T", counterpart_video_id="nueva"))

        stored = repo.get("v3")
        assert stored is not None
        assert stored.counterpart_video_id == "nueva"
        assert stored.downloaded_video_id == "otro"
        assert stored.source_note == "nota"
        assert stored.status is TrackStatus.DONE
        assert stored.file_path == "/música/v3.opus"


class TestMigrationV4:
    """La migración 4 añade el estado de cola y las medidas sin tocar datos viejos."""

    def test_upgrade_from_v3_keeps_rows(self, tmp_path: Path) -> None:
        path = tmp_path / "v3.db"
        conn = connect(path)
        try:
            apply_migrations(conn, MIGRATIONS[:3])
            assert current_version(conn) == 3
            conn.execute(
                "INSERT INTO tracks (video_id, title, status, attempts) VALUES (?, ?, 'done', 2)",
                ("v3track", "Canción v3"),
            )

            applied = apply_migrations(conn)

            assert [migration.version for migration in applied] == list(
                range(4, SCHEMA_VERSION + 1)
            )
            columns = {row[1] for row in conn.execute("PRAGMA table_info(tracks)")}
            assert {
                "next_attempt_at",
                "last_error_kind",
                "size_bytes",
                "bitrate_kbps",
                "measured_duration_s",
            } <= columns
            row = conn.execute("SELECT * FROM tracks WHERE video_id = 'v3track'").fetchone()
            assert row["title"] == "Canción v3"
            assert row["attempts"] == 2
            assert row["next_attempt_at"] is None
            assert row["last_error_kind"] is None
            indexes = {
                r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'index'")
            }
            assert "idx_tracks_queue" in indexes
        finally:
            conn.close()

    def test_last_error_kind_is_constrained(self, memory_db: sqlite3.Connection) -> None:
        memory_db.execute("INSERT INTO tracks (video_id, title) VALUES ('x', 'y')")
        with pytest.raises(sqlite3.IntegrityError):
            memory_db.execute("UPDATE tracks SET last_error_kind = 'raro' WHERE video_id = 'x'")


class TestQueueRepository:
    def test_claim_next_moves_to_downloading(self, memory_db: sqlite3.Connection) -> None:
        repo = TrackRepository(memory_db)
        repo.insert(Track(video_id="a", title="A"))

        claimed = repo.claim_next(NOW)

        assert claimed is not None
        assert claimed.video_id == "a"
        assert claimed.status is TrackStatus.DOWNLOADING
        assert repo.claim_next(NOW) is None

    def test_claim_respects_next_attempt_at(self, memory_db: sqlite3.Connection) -> None:
        repo = TrackRepository(memory_db)
        repo.insert(Track(video_id="futura", title="Futura"))
        repo.schedule_retry(
            "futura",
            kind="transient",
            message="503",
            next_attempt_at=NOW + timedelta(minutes=5),
            when=NOW,
        )

        assert repo.claim_next(NOW) is None
        later = repo.claim_next(NOW + timedelta(minutes=6))
        assert later is not None and later.video_id == "futura"

    def test_claim_filters_by_source(self, memory_db: sqlite3.Connection) -> None:
        tracks = TrackRepository(memory_db)
        sources = SourceRepository(memory_db)
        tracks.insert(Track(video_id="aaa", title="A"))
        tracks.insert(Track(video_id="bbb", title="B"))
        source = sources.insert(Source(url="https://x.invalid/p", type=SourceType.PLAYLIST))
        sources.link_track(source.id or 0, "bbb", 1)

        claimed = tracks.claim_next(NOW, source_id=source.id)

        assert claimed is not None
        assert claimed.video_id == "bbb"
        assert tracks.get("aaa") is not None

    def test_mark_done_stores_measurements(self, memory_db: sqlite3.Connection) -> None:
        repo = TrackRepository(memory_db)
        repo.insert(Track(video_id="m", title="M"))
        repo.claim_next(NOW)

        repo.mark_done(
            "m",
            file_path="/música/m.opus",
            when=NOW,
            size_bytes=123456,
            bitrate_kbps=137.5,
            measured_duration_s=176,
            downloaded_video_id="otro",
            source_note="nota",
        )

        stored = repo.get("m")
        assert stored is not None
        assert stored.status is TrackStatus.DONE
        assert stored.size_bytes == 123456
        assert stored.bitrate_kbps == 137.5
        assert stored.measured_duration_s == 176
        assert stored.downloaded_video_id == "otro"
        assert stored.last_error_kind is None
        assert stored.next_attempt_at is None
        assert stored.attempts == 0

    def test_mark_error_counts_attempts(self, memory_db: sqlite3.Connection) -> None:
        repo = TrackRepository(memory_db)
        repo.insert(Track(video_id="e", title="E"))

        repo.mark_error("e", kind="permanent", message="Video unavailable", when=NOW)

        stored = repo.get("e")
        assert stored is not None
        assert stored.status is TrackStatus.ERROR
        assert stored.last_error_kind == "permanent"
        assert stored.attempts == 1
        assert stored.error_msg == "Video unavailable"

    def test_schedule_retry_sets_future_time(self, memory_db: sqlite3.Connection) -> None:
        repo = TrackRepository(memory_db)
        repo.insert(Track(video_id="r", title="R"))
        when = NOW + timedelta(seconds=30)

        repo.schedule_retry("r", kind="transient", message="503", next_attempt_at=when, when=NOW)

        stored = repo.get("r")
        assert stored is not None
        assert stored.status is TrackStatus.PENDING
        assert stored.next_attempt_at == when
        assert stored.attempts == 1
        assert stored.last_error_kind == "transient"

    def test_requeue_resets_attempts(self, memory_db: sqlite3.Connection) -> None:
        repo = TrackRepository(memory_db)
        repo.insert(Track(video_id="q", title="Q"))
        repo.mark_error("q", kind="permanent", message="x", when=NOW)

        repo.requeue("q", when=NOW)

        stored = repo.get("q")
        assert stored is not None
        assert stored.status is TrackStatus.PENDING
        assert stored.attempts == 0
        assert stored.error_msg is None
        assert stored.last_error_kind is None

    def test_recover_downloading(self, memory_db: sqlite3.Connection) -> None:
        repo = TrackRepository(memory_db)
        repo.insert(Track(video_id="d1", title="D1"))
        repo.insert(Track(video_id="d2", title="D2"))
        repo.claim_next(NOW)
        repo.claim_next(NOW)
        assert repo.count_by_status()["downloading"] == 2

        recovered = repo.recover_downloading(NOW + timedelta(seconds=1))

        assert recovered == 2
        assert repo.count_by_status()["pending"] == 2
        assert repo.claim_next(NOW + timedelta(seconds=2)) is not None

    def test_counts_and_average_size(self, memory_db: sqlite3.Connection) -> None:
        repo = TrackRepository(memory_db)
        for video_id in ("c1", "c2"):
            repo.insert(Track(video_id=video_id, title=video_id))
        repo.claim_next(NOW)
        repo.mark_done("c1", file_path="/a.opus", when=NOW, size_bytes=4_000_000)
        repo.mark_error("c2", kind="permanent", message="nope", when=NOW)

        counts = repo.count_by_status()

        assert counts["done"] == 1
        assert counts["error"] == 1
        assert repo.avg_size_bytes() == pytest.approx(4_000_000)
        assert repo.pending_count() == 0

    def test_waiting_retry_lists_future_pending(self, memory_db: sqlite3.Connection) -> None:
        repo = TrackRepository(memory_db)
        repo.insert(Track(video_id="w", title="W"))
        repo.schedule_retry(
            "w",
            kind="transient",
            message="429",
            next_attempt_at=NOW + timedelta(minutes=1),
            when=NOW,
        )

        waiting = repo.waiting_retry(NOW)

        assert [track.video_id for track in waiting] == ["w"]
        assert repo.waiting_retry(NOW + timedelta(minutes=2)) == []


class TestConstraints:
    def test_foreign_keys_are_enforced(self, memory_db: sqlite3.Connection) -> None:
        with pytest.raises(sqlite3.IntegrityError):
            memory_db.execute(
                "INSERT INTO source_tracks (source_id, video_id) VALUES (999, 'nada')"
            )

    def test_status_must_be_known(self, memory_db: sqlite3.Connection) -> None:
        with pytest.raises(sqlite3.IntegrityError):
            memory_db.execute(
                "INSERT INTO tracks (video_id, title, status) VALUES ('x', 'y', 'terminado')"
            )

    def test_source_type_must_be_known(self, memory_db: sqlite3.Connection) -> None:
        with pytest.raises(sqlite3.IntegrityError):
            memory_db.execute(
                "INSERT INTO sources (url, type) VALUES ('https://x.invalid', 'mixtape')"
            )

    def test_url_is_unique(self, memory_db: sqlite3.Connection) -> None:
        memory_db.execute("INSERT INTO sources (url, type) VALUES ('u', 'track')")
        with pytest.raises(sqlite3.IntegrityError):
            memory_db.execute("INSERT INTO sources (url, type) VALUES ('u', 'track')")

    def test_year_range_and_attempts(self, memory_db: sqlite3.Connection) -> None:
        with pytest.raises(sqlite3.IntegrityError):
            memory_db.execute("INSERT INTO tracks (video_id, title, year) VALUES ('a', 'b', 12)")
        with pytest.raises(sqlite3.IntegrityError):
            memory_db.execute(
                "INSERT INTO tracks (video_id, title, attempts) VALUES ('c', 'd', -1)"
            )

    def test_deleting_a_source_cascades(self, memory_db: sqlite3.Connection) -> None:
        repo_tracks = TrackRepository(memory_db)
        repo_sources = SourceRepository(memory_db)
        repo_tracks.insert(Track(video_id="v1", title="T"))
        source = repo_sources.insert(Source(url="https://x.invalid/p", type=SourceType.PLAYLIST))
        repo_sources.link_track(source.id or 0, "v1", 1)

        memory_db.execute("DELETE FROM sources WHERE id = ?", (source.id,))

        assert repo_sources.count_source_tracks(source.id or 0) == 0


class TestTrackRepository:
    def test_insert_and_get(self, memory_db: sqlite3.Connection, track: Track) -> None:
        repo = TrackRepository(memory_db)
        repo.insert(track)

        stored = repo.get(track.video_id)

        assert stored is not None
        assert stored.video_id == track.video_id
        assert stored.title == track.title
        assert stored.artist == track.artist
        assert stored.album == track.album
        assert stored.album_artist == track.album_artist
        assert stored.album_id == track.album_id
        assert stored.year == track.year
        assert stored.duration_s == track.duration_s
        assert stored.track_number == track.track_number
        assert stored.cover_url == track.cover_url
        assert stored.video_type == track.video_type
        assert stored.status is TrackStatus.PENDING
        assert stored.attempts == 0
        assert stored.created_at == track.created_at

    def test_get_returns_none_when_missing(self, memory_db: sqlite3.Connection) -> None:
        assert TrackRepository(memory_db).get("no-existe") is None

    def test_duplicate_insert_fails(self, memory_db: sqlite3.Connection, track: Track) -> None:
        repo = TrackRepository(memory_db)
        repo.insert(track)
        with pytest.raises(RepositoryError, match="no se pudo insertar"):
            repo.insert(track)

    def test_upsert_updates_metadata_but_keeps_status(
        self, memory_db: sqlite3.Connection, track: Track
    ) -> None:
        repo = TrackRepository(memory_db)
        repo.insert(track)
        repo.update_status(track.video_id, TrackStatus.DONE, file_path="/tmp/a.opus")

        changed = Track(
            video_id=track.video_id,
            title="Otro título",
            artist="Otro artista",
            album="Otro álbum",
            year=2001,
            status=TrackStatus.PENDING,
        )
        repo.upsert_metadata(changed)

        stored = repo.get(track.video_id)
        assert stored is not None
        assert stored.title == "Otro título"
        assert stored.artist == "Otro artista"
        assert stored.year == 2001
        assert stored.status is TrackStatus.DONE
        assert stored.file_path == "/tmp/a.opus"

    def test_update_status_only_touches_given_fields(
        self, memory_db: sqlite3.Connection, track: Track
    ) -> None:
        repo = TrackRepository(memory_db)
        repo.insert(track)

        repo.update_status(track.video_id, TrackStatus.ERROR, error_msg="403", attempts=2)

        stored = repo.get(track.video_id)
        assert stored is not None
        assert stored.status is TrackStatus.ERROR
        assert stored.error_msg == "403"
        assert stored.attempts == 2
        assert stored.file_path is None

        repo.update_status(track.video_id, TrackStatus.DONE, file_path="a/b.opus", error_msg=None)
        stored = repo.get(track.video_id)
        assert stored is not None
        assert stored.status is TrackStatus.DONE
        assert stored.file_path == "a/b.opus"
        assert stored.error_msg is None
        assert stored.attempts == 2

    def test_update_status_bumps_updated_at(
        self, memory_db: sqlite3.Connection, track: Track
    ) -> None:
        repo = TrackRepository(memory_db)
        repo.insert(track)
        later = utcnow().replace(year=utcnow().year + 1)

        repo.update_status(track.video_id, TrackStatus.DOWNLOADING, when=later)

        stored = repo.get(track.video_id)
        assert stored is not None
        assert stored.updated_at == later
        assert stored.created_at == track.created_at

    def test_update_unknown_track_fails(self, memory_db: sqlite3.Connection) -> None:
        with pytest.raises(TrackNotFoundError, match="fantasma"):
            TrackRepository(memory_db).update_status("fantasma", TrackStatus.DONE)

    def test_list_by_status(self, memory_db: sqlite3.Connection) -> None:
        repo = TrackRepository(memory_db)
        for video_id in ("a", "b", "c"):
            repo.insert(Track(video_id=video_id, title=video_id))
        repo.update_status("b", TrackStatus.DONE)

        pending = [t.video_id for t in repo.list_by_status(TrackStatus.PENDING)]
        done = [t.video_id for t in repo.list_by_status(TrackStatus.DONE)]

        assert pending == ["a", "c"]
        assert done == ["b"]


class TestSourceRepository:
    def test_insert_returns_identifier(self, memory_db: sqlite3.Connection) -> None:
        repo = SourceRepository(memory_db)
        source = repo.insert(
            Source(
                url="https://music.youtube.com/playlist?list=OLAK5uy_abc",
                type=SourceType.PLAYLIST,
                title="Mi playlist",
                subscribed=True,
                target_dir="/tmp/musica",
            )
        )

        assert source.id is not None
        stored = repo.get(source.id)
        assert stored is not None
        assert stored.url == source.url
        assert stored.type is SourceType.PLAYLIST
        assert stored.subscribed is True
        assert stored.target_dir == "/tmp/musica"

    def test_get_by_url(self, memory_db: sqlite3.Connection) -> None:
        repo = SourceRepository(memory_db)
        repo.insert(Source(url="https://x.invalid/a", type=SourceType.TRACK))

        assert repo.get_by_url("https://x.invalid/a") is not None
        assert repo.get_by_url("https://x.invalid/b") is None
        assert repo.get(4242) is None

    def test_list_subscribed(self, memory_db: sqlite3.Connection) -> None:
        repo = SourceRepository(memory_db)
        repo.insert(Source(url="https://x.invalid/1", type=SourceType.PLAYLIST, subscribed=True))
        repo.insert(Source(url="https://x.invalid/2", type=SourceType.PLAYLIST))
        repo.insert(Source(url="https://x.invalid/3", type=SourceType.ALBUM, subscribed=True))

        urls = [source.url for source in repo.list_subscribed()]
        assert urls == ["https://x.invalid/1", "https://x.invalid/3"]

    def test_link_tracks_keeps_order_and_is_idempotent(self, memory_db: sqlite3.Connection) -> None:
        tracks = TrackRepository(memory_db)
        sources = SourceRepository(memory_db)
        for video_id, title in (("a", "Uno"), ("b", "Dos"), ("c", "Tres")):
            tracks.insert(Track(video_id=video_id, title=title))
        source = sources.insert(Source(url="https://x.invalid/p", type=SourceType.PLAYLIST))
        source_id = source.id or 0

        sources.link_track(source_id, "c", 3)
        sources.link_track(source_id, "a", 1)
        sources.link_track(source_id, "b", 2)
        sources.link_track(source_id, "a", 1)

        assert sources.count_source_tracks(source_id) == 3
        assert [t.video_id for t in sources.list_tracks(source_id)] == ["a", "b", "c"]

        sources.link_track(source_id, "a", 5)
        assert [t.video_id for t in sources.list_tracks(source_id)] == ["b", "c", "a"]

    def test_link_requires_existing_rows(self, memory_db: sqlite3.Connection) -> None:
        sources = SourceRepository(memory_db)
        with pytest.raises(RepositoryError, match="no se pudo vincular"):
            sources.link_track(999, "nada", 1)


class TestConnections:
    def test_sqlite_exceptions_are_not_swallowed(self, tmp_path: Path) -> None:
        conn = connect(tmp_path / "r.db")
        try:
            with pytest.raises(sqlite3.OperationalError):
                conn.execute("SELECT * FROM tabla_inexistente")
        finally:
            conn.close()

    def test_read_only_connection_cannot_write(self, tmp_path: Path) -> None:
        path = tmp_path / "ro.db"
        conn, _before, _after = initialize_database(path)
        conn.close()

        ro = connect(path, read_only=True)
        try:
            with pytest.raises(sqlite3.OperationalError):
                ro.execute("INSERT INTO tracks (video_id, title) VALUES ('a', 'b')")
        finally:
            ro.close()
