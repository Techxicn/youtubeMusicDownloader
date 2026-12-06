"""Migración v5 y repositorios de suscripciones/sugerencias."""

from __future__ import annotations

import sqlite3
from datetime import timedelta

import pytest

from ytm_dl.db.connection import connect
from ytm_dl.db.repositories import (
    SourceRepository,
    SourceTrackRepository,
    SuggestionRepository,
    TrackRepository,
)
from ytm_dl.db.schema import (
    MIGRATIONS,
    SCHEMA_VERSION,
    apply_migrations,
    current_version,
    table_names,
)
from ytm_dl.models import Source, SourceType, SuggestionKind, Track, TrackStatus, utcnow

NOW = utcnow()


def database_at(version: int) -> sqlite3.Connection:
    conn = connect(":memory:")
    apply_migrations(conn, tuple(m for m in MIGRATIONS if m.version <= version))
    assert current_version(conn) == version
    return conn


def seed_v4(conn: sqlite3.Connection) -> None:
    """Datos con SQL directo: los repositorios actuales ya esperan columnas de v5."""
    conn.execute(
        "INSERT INTO tracks (video_id, title, artist, status) VALUES (?, ?, ?, 'pending')",
        ("aaa11111111", "Uno", "A"),
    )
    conn.execute(
        "INSERT INTO tracks (video_id, title, artist, status) VALUES (?, ?, ?, 'pending')",
        ("bbb22222222", "Dos", "B"),
    )
    conn.execute(
        "INSERT INTO sources (url, type, title) VALUES (?, 'playlist', 'Lista')",
        ("https://music.youtube.com/playlist?list=PLx",),
    )
    source_id = int(conn.execute("SELECT id FROM sources").fetchone()[0])
    conn.execute(
        "INSERT INTO source_tracks (source_id, video_id, position, first_seen_at) "
        "VALUES (?, ?, ?, '2026-01-02T03:04:05Z')",
        (source_id, "aaa11111111", 1),
    )
    conn.execute(
        "INSERT INTO source_tracks (source_id, video_id, position, first_seen_at) "
        "VALUES (?, ?, ?, '2026-01-03T00:00:00Z')",
        (source_id, "bbb22222222", 2),
    )


class TestMigrationV5:
    def test_v4_database_is_upgraded_keeping_rows(self) -> None:
        conn = database_at(4)
        try:
            seed_v4(conn)
            applied = apply_migrations(conn)

            assert [m.version for m in applied] == list(range(5, SCHEMA_VERSION + 1))
            assert current_version(conn) == SCHEMA_VERSION >= 5
            assert "suggestions" in table_names(conn)

            source_columns = {
                row["name"] for row in conn.execute("PRAGMA table_info(sources)").fetchall()
            }
            assert {
                "external_id",
                "last_changed_at",
                "last_track_count",
                "last_check_error",
            } <= source_columns

            link_columns = {
                row["name"] for row in conn.execute("PRAGMA table_info(source_tracks)").fetchall()
            }
            assert {"last_seen_at", "removed_at"} <= link_columns

            rows = conn.execute(
                "SELECT video_id, first_seen_at, last_seen_at, removed_at FROM source_tracks "
                "ORDER BY video_id"
            ).fetchall()
            assert [row["video_id"] for row in rows] == ["aaa11111111", "bbb22222222"]
            # el backfill copia first_seen_at en las filas antiguas
            assert rows[0]["last_seen_at"] == "2026-01-02T03:04:05Z"
            assert rows[0]["removed_at"] is None
            assert conn.execute("SELECT COUNT(*) FROM tracks").fetchone()[0] == 2
        finally:
            conn.close()

    def test_migrations_are_idempotent(self) -> None:
        conn = database_at(SCHEMA_VERSION)
        try:
            assert apply_migrations(conn) == []
        finally:
            conn.close()


class TestSourceSubscription:
    def test_set_and_clear_subscription(self, memory_db: sqlite3.Connection) -> None:
        repo = SourceRepository(memory_db)
        source = repo.insert(
            Source(url="https://music.youtube.com/playlist?list=PL1", type=SourceType.PLAYLIST)
        )

        repo.set_subscription(
            source.id or 0,
            subscribed=True,
            external_id="PL1",
            target_dir="/música/uno",
            options_json='{"format": "m4a"}',
            when=NOW,
        )
        stored = repo.get(source.id or 0)
        assert stored is not None
        assert stored.subscribed is True
        assert stored.external_id == "PL1"
        assert stored.target_dir == "/música/uno"
        assert stored.options_json == '{"format": "m4a"}'

        repo.set_subscription(source.id or 0, subscribed=False, when=NOW)
        stored = repo.get(source.id or 0)
        assert stored is not None
        assert stored.subscribed is False
        assert stored.target_dir == "/música/uno"  # desuscribir no borra opciones

    def test_update_check_records_result(self, memory_db: sqlite3.Connection) -> None:
        repo = SourceRepository(memory_db)
        source = repo.insert(
            Source(url="https://music.youtube.com/playlist?list=PL2", type=SourceType.PLAYLIST)
        )

        repo.update_check(source.id or 0, when=NOW, track_count=12, changed=True)
        stored = repo.get(source.id or 0)
        assert stored is not None
        assert stored.last_track_count == 12
        assert stored.last_check_error is None
        assert stored.last_changed_at == NOW

        repo.update_check(source.id or 0, when=NOW, error="resolución incompleta")
        stored = repo.get(source.id or 0)
        assert stored is not None
        assert stored.last_check_error == "resolución incompleta"
        assert stored.last_track_count == 12


class TestSourceTrackRepository:
    def test_seen_removed_and_returned(self, memory_db: sqlite3.Connection) -> None:
        TrackRepository(memory_db).insert(Track(video_id="aaa11111111", title="Uno"))
        sources = SourceRepository(memory_db)
        source = sources.insert(
            Source(url="https://music.youtube.com/playlist?list=PL3", type=SourceType.PLAYLIST)
        )
        links = SourceTrackRepository(memory_db)

        links.upsert_seen(source.id or 0, "aaa11111111", position=1, when=NOW)
        assert links.snapshot(source.id or 0) == {"aaa11111111": None}

        assert links.mark_removed(source.id or 0, ["aaa11111111"], when=NOW) == 1
        assert links.snapshot(source.id or 0)["aaa11111111"] == NOW
        assert [link.video_id for link in links.list_removed(source.id or 0)] == ["aaa11111111"]
        # marcar dos veces no cambia la fecha
        assert (
            links.mark_removed(source.id or 0, ["aaa11111111"], when=NOW + timedelta(days=1)) == 0
        )

        links.upsert_seen(source.id or 0, "aaa11111111", position=2, when=NOW)
        link = links.get(source.id or 0, "aaa11111111")
        assert link is not None
        assert link.removed_at is None
        assert link.position == 2

    def test_unknown_video_is_rejected_by_the_foreign_key(
        self, memory_db: sqlite3.Connection
    ) -> None:
        sources = SourceRepository(memory_db)
        source = sources.insert(
            Source(url="https://music.youtube.com/playlist?list=PL4", type=SourceType.PLAYLIST)
        )
        with pytest.raises(sqlite3.IntegrityError):
            SourceTrackRepository(memory_db).upsert_seen(
                source.id or 0, "noexiste000", position=1, when=NOW
            )


class TestSuggestionRepository:
    def fixture(self, memory_db: sqlite3.Connection) -> tuple[int, SuggestionRepository]:
        TrackRepository(memory_db).insert(Track(video_id="aaa11111111", title="Uno"))
        TrackRepository(memory_db).insert(Track(video_id="bbb22222222", title="Dos"))
        source = SourceRepository(memory_db).insert(
            Source(url="https://music.youtube.com/playlist?list=PL5", type=SourceType.PLAYLIST)
        )
        return source.id or 0, SuggestionRepository(memory_db)

    def test_add_is_idempotent(self, memory_db: sqlite3.Connection) -> None:
        source_id, suggestions = self.fixture(memory_db)

        assert suggestions.add(source_id, "aaa11111111", when=NOW) is True
        assert suggestions.add(source_id, "aaa11111111", when=NOW) is True
        assert suggestions.count_pending(source_id=source_id) == 1

    def test_dismissed_is_not_suggested_again(self, memory_db: sqlite3.Connection) -> None:
        source_id, suggestions = self.fixture(memory_db)
        suggestions.add(source_id, "aaa11111111", when=NOW)

        assert suggestions.dismiss(["aaa11111111"], when=NOW) == 1
        assert suggestions.count_pending(source_id=source_id) == 0
        assert suggestions.add(source_id, "aaa11111111", when=NOW) is False
        assert suggestions.count_pending(source_id=source_id) == 0
        stored = suggestions.get(source_id, "aaa11111111")
        assert stored is not None
        assert stored.pending is False

    def test_accept_and_duplicate_kind(self, memory_db: sqlite3.Connection) -> None:
        source_id, suggestions = self.fixture(memory_db)
        suggestions.add(
            source_id,
            "bbb22222222",
            kind=SuggestionKind.DUPLICATE,
            note="posible duplicado",
            when=NOW,
        )

        stored = suggestions.get(source_id, "bbb22222222")
        assert stored is not None
        assert stored.kind is SuggestionKind.DUPLICATE
        assert stored.note == "posible duplicado"

        assert suggestions.accept(["bbb22222222"], when=NOW) == 1
        assert suggestions.count_pending(source_id=source_id) == 0
        assert suggestions.accept(["bbb22222222"], when=NOW) == 0


class TestStatusBreakdown:
    def test_counts_only_present_links(self, memory_db: sqlite3.Connection) -> None:
        tracks = TrackRepository(memory_db)
        tracks.insert(Track(video_id="aaa11111111", title="Uno"))
        tracks.insert(Track(video_id="bbb22222222", title="Dos"))
        tracks.mark_done("aaa11111111", file_path="/tmp/a.opus", when=NOW)
        sources = SourceRepository(memory_db)
        source = sources.insert(
            Source(url="https://music.youtube.com/playlist?list=PL6", type=SourceType.PLAYLIST)
        )
        links = SourceTrackRepository(memory_db)
        links.upsert_seen(source.id or 0, "aaa11111111", position=1, when=NOW)
        links.upsert_seen(source.id or 0, "bbb22222222", position=2, when=NOW)

        counts = sources.count_tracks_by_status(source.id or 0)
        assert counts == {TrackStatus.DONE.value: 1, TrackStatus.PENDING.value: 1}

        links.mark_removed(source.id or 0, ["bbb22222222"], when=NOW)
        counts = sources.count_tracks_by_status(source.id or 0)
        assert counts == {TrackStatus.DONE.value: 1}
