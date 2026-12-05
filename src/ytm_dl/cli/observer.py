"""Observador de la cola para la CLI: línea de estado en TTY y líneas simples sin TTY."""

from __future__ import annotations

import sys
import threading
import time
from typing import Any, TextIO

from ytm_dl.core.queue import QueueObserver
from ytm_dl.models import Track

STATE_LABELS = {
    "running": "en marcha",
    "paused": "en pausa",
    "cooldown": "enfriando",
    "stopped": "detenida",
}


def _short(value: str | None, limit: int = 40) -> str:
    text = " ".join((value or "").split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


class CLIObserver(QueueObserver):
    """Muestra progreso por `stderr` (nunca por stdout)."""

    def __init__(
        self,
        total: int,
        *,
        stream: TextIO | None = None,
        clock: Any = time.monotonic,
    ) -> None:
        self.total = max(0, total)
        self.stream = stream if stream is not None else sys.stderr
        self._tty = bool(getattr(self.stream, "isatty", lambda: False)())
        self._clock = clock
        self._start = clock()
        self._lock = threading.Lock()
        self.done = 0
        self.errors = 0
        self.state = "running"
        self.cooldown = 0.0
        self._active: dict[str, float] = {}
        self._speed: str | None = None
        self._last_render = 0.0

    # ------------------------------------------------------------- eventos
    def on_queue_state(self, state: str) -> None:
        with self._lock:
            self.state = state
        self._render(force=True)

    def on_track_started(self, track: Track) -> None:
        with self._lock:
            self._active[track.video_id] = 0.0
        self._render(force=True)

    def on_track_progress(self, video_id: str, percent: float | None, speed: str | None) -> None:
        with self._lock:
            if video_id in self._active:
                self._active[video_id] = percent or 0.0
            if speed:
                self._speed = str(speed)
        self._render()

    def on_track_done(self, track: Track, outcome: Any) -> None:
        with self._lock:
            self.done += 1
            self._active.pop(track.video_id, None)
        if not self._tty:
            self._line(f"✔ {_short(track.artist, 30)} — {_short(track.title)}")
        self._render(force=True)

    def on_track_error(self, track: Track, message: str, kind: str) -> None:
        with self._lock:
            self.errors += 1
            self._active.pop(track.video_id, None)
        if not self._tty:
            self._line(
                f"✘ {_short(track.artist, 30)} — {_short(track.title)}: {_short(message, 90)}"
            )
        self._render(force=True)

    def on_cooldown(self, seconds_left: float, reason: str) -> None:
        with self._lock:
            self.cooldown = seconds_left
        if not self._tty:
            self._line(f"⏸ enfriando {seconds_left:.0f} s: {_short(reason, 90)}")
        self._render(force=True)

    # ------------------------------------------------------------ dibujo
    def _line(self, text: str) -> None:
        self.stream.write(text + "\n")
        self.stream.flush()

    def _eta(self) -> str:
        processed = self.done + self.errors
        remaining = max(0, self.total - processed)
        if processed == 0 or remaining == 0:
            return "—"
        elapsed = max(1e-6, self._clock() - self._start)
        rate = processed / elapsed
        seconds = remaining / rate if rate > 0 else 0
        minutes, rest = divmod(int(seconds), 60)
        return f"{minutes}m{rest:02d}s"

    def _render(self, *, force: bool = False) -> None:
        if not self._tty:
            return
        now = self._clock()
        if not force and now - self._last_render < 0.2:
            return
        self._last_render = now
        with self._lock:
            active = len(self._active)
            percent = int(sum(self._active.values()) / active) if active else 0
            status = STATE_LABELS.get(self.state, self.state)
            parts = [
                f"[{self.done + self.errors}/{self.total}]",
                f"ok={self.done}",
                f"err={self.errors}",
                f"activas={active}" + (f" ({percent}%)" if active else ""),
            ]
            if self._speed:
                parts.append(f"↓ {self._speed}")
            parts.append(f"ETA {self._eta()}")
            parts.append(status)
            if self.cooldown:
                parts.append(f"espera {self.cooldown:.0f}s")
        line = " · ".join(parts)
        self.stream.write("\r" + line.ljust(140)[:140])
        if self.state == "stopped":
            self.stream.write("\n")
        self.stream.flush()


__all__ = ["CLIObserver"]
