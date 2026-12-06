"""Puente observador→señales y ajustes de ventana (offscreen)."""

from __future__ import annotations

import os
import threading

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PySide6")

from ytm_dl.gui.adapters import (
    CooldownLabelState,
    ObserverBridge,
    app_settings,
    restore_geometry,
    save_geometry,
)
from ytm_dl.models import Track

pytestmark = pytest.mark.gui


def make_track(video_id: str = "aaa11111111") -> Track:
    return Track(video_id=video_id, title="Uno", artist="Artista")


class TestObserverBridge:
    def test_signal_from_worker_thread_reaches_the_gui_thread(self, qtbot) -> None:
        bridge = ObserverBridge()
        track = make_track()
        received: dict[str, object] = {}

        def on_started(value: Track) -> None:
            received["track"] = value
            received["thread"] = threading.current_thread()

        bridge.track_started.connect(on_started)
        worker = threading.Thread(target=bridge.on_track_started, args=(track,))
        worker.start()
        worker.join()
        qtbot.waitUntil(lambda: "track" in received, timeout=2000)

        assert received["track"] is track
        assert received["thread"] is threading.main_thread()

    def test_progress_is_throttled(self, qtbot) -> None:
        bridge = ObserverBridge(interval_s=10.0)
        received: list[float] = []
        bridge.track_progress.connect(lambda _id, percent, _speed: received.append(percent))

        for percent in (1.0, 2.0, 3.0, 4.0):
            bridge.on_track_progress("aaa11111111", percent, "1 MiB/s")
        qtbot.wait(50)

        assert received == [1.0]

    def test_cooldown_and_errors_are_forwarded(self, qtbot) -> None:
        bridge = ObserverBridge()
        track = make_track()
        seen: dict[str, object] = {}
        bridge.track_error.connect(lambda t, message, kind: seen.update(message=message, kind=kind))
        bridge.on_cooldown(seconds_left=30.0, reason="429")

        bridge.on_track_error(track, "Video unavailable", "permanent")
        qtbot.waitUntil(lambda: "message" in seen, timeout=2000)
        assert seen == {"message": "Video unavailable", "kind": "permanent"}


class TestCooldownState:
    def test_counts_down(self) -> None:
        state = CooldownLabelState()
        state.start(2.0, "429")
        assert state.tick(0.5) is True
        assert state.seconds_left == pytest.approx(1.5)
        state.tick(2.0)
        assert state.tick(0.5) is False


class TestGeometry:
    def test_geometry_is_saved_and_restored(self, qtbot, sandbox) -> None:
        from PySide6.QtWidgets import QWidget

        widget = QWidget()
        qtbot.addWidget(widget)
        widget.resize(640, 480)

        save_geometry(widget, "test-geometry")
        assert app_settings().value("geometry/test-geometry") is not None

        other = QWidget()
        qtbot.addWidget(other)
        restore_geometry(other, "test-geometry")
        assert other.size().width() == 640
