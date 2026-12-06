"""Notificación de novedades: resumen, no repetición y ausencia de efectos."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from ytm_dl.config import Config
from ytm_dl.core.notify import (
    build_suggestion_message,
    notify_send,
    run_notify_sync,
)
from ytm_dl.core.sync import SyncResult
from ytm_dl.db import initialize_database
from ytm_dl.db.repositories import SourceRepository, SuggestionRepository, TrackRepository
from ytm_dl.models import Source, SourceType, Track, TrackStatus

NOW = datetime(2026, 12, 6, 8, 0, tzinfo=UTC)


class FakeEngine:
    def __init__(self, results: list[SyncResult]) -> None:
        self.results = results
        self.calls = 0

    def check_all(self) -> list[SyncResult]:
        self.calls += 1
        return self.results


def seed(conn) -> tuple[Source, Source]:
    repo = SourceRepository(conn)
    first = repo.insert(
        Source(
            url="https://music.youtube.com/playlist?list=PL1",
            type=SourceType.PLAYLIST,
            title="Lista A",
        )
    )
    second = repo.insert(
        Source(
            url="https://music.youtube.com/playlist?list=PL2",
            type=SourceType.PLAYLIST,
            title="Lista B",
        )
    )
    tracks = TrackRepository(conn)
    tracks.insert(
        Track(video_id="aaa11111111", title="Uno", status=TrackStatus.DONE, file_path="/tmp/a.opus")
    )
    tracks.insert(
        Track(video_id="bbb22222222", title="Dos", status=TrackStatus.PENDING, wanted=False)
    )
    suggestions = SuggestionRepository(conn)
    suggestions.add(int(first.id), "aaa11111111", when=NOW)
    suggestions.add(int(second.id), "bbb22222222", when=NOW)
    return first, second


def test_message_names_at_most_three_sources() -> None:
    sources = [
        Source(url=f"https://x/{index}", type=SourceType.PLAYLIST, title=f"L{index}", id=index)
        for index in range(1, 6)
    ]
    groups = [(source, index) for index, source in enumerate(sources, start=1)]

    title, body, total = build_suggestion_message(groups)

    assert title == "ytm-dl: novedades en tus playlists"
    assert total == 15
    assert "«L1» (1)" in body and "«L2» (2)" in body and "«L3» (3)" in body
    assert "y 2 listas más" in body
    assert "no se ha descargado nada" in body


def test_suggests_once_and_only_again_with_changes(sandbox: Path) -> None:
    conn = initialize_database(sandbox / "n.db")[0]
    try:
        first, second = seed(conn)
        sent: list[tuple[str, str]] = []
        engine = FakeEngine([SyncResult(source=first), SyncResult(source=second)])
        state = sandbox / "state" / "notify.json"

        outcome = run_notify_sync(
            conn,
            Config(),
            engine=engine,
            notifier=lambda title, body: sent.append((title, body)) or True,
            state_path=state,
            now=NOW,
        )
        assert (outcome.code, outcome.pending, outcome.notified) == (10, 2, True)
        assert len(sent) == 1 and "2 canciones nuevas" in sent[0][1]

        again = run_notify_sync(
            conn,
            Config(),
            engine=engine,
            notifier=lambda title, body: sent.append((title, body)) or True,
            state_path=state,
            now=NOW,
        )
        assert again.notified is False and len(sent) == 1

        TrackRepository(conn).insert(
            Track(video_id="ccc33333333", title="Tres", status=TrackStatus.PENDING, wanted=False)
        )
        SuggestionRepository(conn).add(int(first.id), "ccc33333333", when=NOW)
        third = run_notify_sync(
            conn,
            Config(),
            engine=engine,
            notifier=lambda title, body: sent.append((title, body)) or True,
            state_path=state,
            now=NOW,
        )
        assert third.notified is True and len(sent) == 2
    finally:
        conn.close()


def test_anomaly_has_its_own_notification(sandbox: Path) -> None:
    conn = initialize_database(sandbox / "n.db")[0]
    try:
        source = Source(
            url="https://music.youtube.com/playlist?list=PL1",
            type=SourceType.PLAYLIST,
            title="Lista A",
        )
        aborted = SyncResult(
            source=source, aborted=True, error="la lista llegó vacía; no se toca nada"
        )
        sent: list[tuple[str, str]] = []
        state = sandbox / "state" / "notify.json"

        outcome = run_notify_sync(
            conn,
            Config(),
            engine=FakeEngine([aborted]),
            notifier=lambda title, body: sent.append((title, body)) or True,
            state_path=state,
            now=NOW,
        )
        assert outcome.code == 1
        assert "no se pudo revisar" in sent[0][0].lower()
        assert "reintentará" in sent[0][1]

        second = run_notify_sync(
            conn,
            Config(),
            engine=FakeEngine([aborted]),
            notifier=lambda title, body: sent.append((title, body)) or True,
            state_path=state,
            now=NOW,
        )
        assert second.notified is False and len(sent) == 1
    finally:
        conn.close()


def test_notify_never_touches_the_queue(sandbox: Path) -> None:
    conn = initialize_database(sandbox / "n.db")[0]
    try:
        source, _ = seed(conn)
        keep = SuggestionRepository(conn).list_pending()
        run_notify_sync(
            conn,
            Config(),
            engine=FakeEngine([SyncResult(source=source)]),
            notifier=lambda title, body: True,
            state_path=sandbox / "state" / "notify.json",
            now=NOW,
        )
        tracks = TrackRepository(conn)
        assert tracks.pending_count() == 0  # nada aceptado ni encolado
        assert tracks.get("aaa11111111").status is TrackStatus.DONE
        assert len(SuggestionRepository(conn).list_pending()) == len(keep)
    finally:
        conn.close()


def test_notify_send_skips_without_binary(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("shutil.which", lambda name: None)
    assert notify_send("t", "b", env={"DISPLAY": ":0"}) is False


def test_notify_send_skips_without_graphical_session(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/notify-send")
    assert notify_send("t", "b", env={}) is False
