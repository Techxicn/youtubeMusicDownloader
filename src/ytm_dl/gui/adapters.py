"""Puentes entre el núcleo y Qt: observador→señales, control de cola y ajustes de ventana.

Ningún hilo del núcleo toca widgets: `QueueObserver` se implementa aquí emitiendo
señales, y Qt entrega cada emisión al hilo de la interfaz con `QueuedConnection`
automáticamente porque el receptor vive en el hilo principal.
"""

from __future__ import annotations

import threading
import time
from typing import Any

from PySide6.QtCore import QObject, QSettings, Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QWidget

from ytm_dl.models import Track

PROGRESS_INTERVAL_S = 0.25  # máx. ~4 actualizaciones por segundo y pista


class ObserverBridge(QObject):
    """Implementa `QueueObserver` y reemite cada evento como señal Qt."""

    queue_state = Signal(str)
    track_started = Signal(object)
    track_progress = Signal(str, float, str)
    track_done = Signal(object, object)
    track_error = Signal(object, str, str)
    cooldown = Signal(float, str)

    def __init__(self, parent: QObject | None = None, *, interval_s: float = PROGRESS_INTERVAL_S):
        super().__init__(parent)
        self._interval = interval_s
        self._last: dict[str, float] = {}
        self._lock = threading.Lock()

    def on_queue_state(self, state: str) -> None:
        self.queue_state.emit(state)

    def on_track_started(self, track: Track) -> None:
        self.track_started.emit(track)

    def on_track_progress(self, video_id: str, percent: float | None, speed: str | None) -> None:
        now = time.monotonic()
        with self._lock:
            if now - self._last.get(video_id, 0.0) < self._interval:
                return
            self._last[video_id] = now
        self.track_progress.emit(video_id, float(percent or 0.0), speed or "")

    def on_track_done(self, track: Track, outcome: Any) -> None:
        self.track_done.emit(track, outcome)

    def on_track_error(self, track: Track, message: str, kind: str) -> None:
        self.track_error.emit(track, message, kind)

    def on_cooldown(self, seconds_left: float, reason: str) -> None:
        self.cooldown.emit(float(seconds_left), reason)


class CooldownLabelState:
    """Cuenta atrás local del enfriamiento (sin lógica de negocio)."""

    def __init__(self) -> None:
        self.seconds_left = 0.0
        self.reason = ""

    def start(self, seconds: float, reason: str) -> None:
        self.seconds_left = max(0.0, float(seconds))
        self.reason = reason

    def tick(self, elapsed_s: float) -> bool:
        if self.seconds_left <= 0:
            return False
        self.seconds_left = max(0.0, self.seconds_left - float(elapsed_s))
        return self.seconds_left > 0


# --------------------------------------------------------------------------- #
# Iconos y geometría
# --------------------------------------------------------------------------- #
def theme_icon(*names: str) -> QIcon:
    """Icono del tema con alternativas; nunca devuelve un icono vacío si hay tema."""
    for name in names:
        icon = QIcon.fromTheme(name)
        if not icon.isNull():
            return icon
    return QIcon.fromTheme("audio-x-generic")


def app_settings() -> QSettings:
    """`QSettings` en la ruta XDG de configuración (`~/.config/ytm-dl`)."""
    return QSettings("ytm-dl", "ytm-dl")


def restore_geometry(widget: QWidget, key: str) -> None:
    data = app_settings().value(f"geometry/{key}")
    if data is not None:
        widget.restoreGeometry(data)


def save_geometry(widget: QWidget, key: str) -> None:
    settings = app_settings()
    settings.setValue(f"geometry/{key}", widget.saveGeometry())
    settings.sync()


__all__ = [
    "PROGRESS_INTERVAL_S",
    "CooldownLabelState",
    "ObserverBridge",
    "app_settings",
    "restore_geometry",
    "save_geometry",
    "theme_icon",
]
