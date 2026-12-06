"""Modelos de datos de ytm-dl.

El identificador único de una canción es `video_id` (nunca el nombre del
archivo). Las marcas de tiempo se manejan como `datetime` con zona UTC y se
serializan en la base de datos como texto ISO 8601 (`...Z`).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Final

TIMESTAMP_FORMAT: Final = "%Y-%m-%dT%H:%M:%SZ"


def utcnow() -> datetime:
    """Instante actual en UTC (sin microsegundos, como se guarda en SQLite)."""
    return datetime.now(UTC).replace(microsecond=0)


def serialize_timestamp(value: datetime) -> str:
    """Convierte un `datetime` a texto ISO 8601 UTC apto para SQLite."""
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).strftime(TIMESTAMP_FORMAT)


def parse_timestamp(value: str) -> datetime:
    """Convierte el texto ISO 8601 de SQLite a `datetime` con zona UTC."""
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


class TrackStatus(StrEnum):
    """Estado de descarga de una pista."""

    PENDING = "pending"
    DOWNLOADING = "downloading"
    DONE = "done"
    ERROR = "error"


class ErrorKind(StrEnum):
    """Clasificación del último fallo de una pista."""

    TRANSIENT = "transient"
    PERMANENT = "permanent"


class SuggestionKind(StrEnum):
    """Motivo por el que una novedad aparece como sugerencia."""

    NEW = "new"
    DUPLICATE = "duplicate"


class SourceType(StrEnum):
    """Tipo de origen del que se resuelven las pistas."""

    TRACK = "track"
    ALBUM = "album"
    PLAYLIST = "playlist"
    RADIO = "radio"


@dataclass
class Track:
    """Una canción concreta, identificada por su `video_id` de YouTube."""

    video_id: str
    title: str
    artist: str | None = None
    album: str | None = None
    album_artist: str | None = None
    album_id: str | None = None
    year: int | None = None
    duration_s: int | None = None
    track_number: int | None = None
    cover_url: str | None = None
    video_type: str | None = None
    counterpart_video_id: str | None = None
    downloaded_video_id: str | None = None
    source_note: str | None = None
    status: TrackStatus = TrackStatus.PENDING
    next_attempt_at: datetime | None = None
    last_error_kind: str | None = None
    size_bytes: int | None = None
    bitrate_kbps: float | None = None
    measured_duration_s: int | None = None
    file_path: str | None = None
    error_msg: str | None = None
    attempts: int = 0
    #: False = conocida (vinculada a una fuente) pero no encolada por el usuario.
    wanted: bool = True
    #: Opciones resueltas **al encolar** (sobreviven a interrupciones y reinicios).
    target_dir: str | None = None
    audio_format: str | None = None
    filename_template: str | None = None
    playlist_folder: str | None = None
    playlist_numbering: bool | None = None
    #: Cuándo se marcó `done` (para ordenar por fecha de descarga).
    downloaded_at: datetime | None = None
    created_at: datetime = field(default_factory=utcnow)
    updated_at: datetime = field(default_factory=utcnow)

    def __post_init__(self) -> None:
        if not self.video_id or not self.video_id.strip():
            raise ValueError("video_id no puede estar vacío")
        if not isinstance(self.status, TrackStatus):
            self.status = TrackStatus(self.status)


@dataclass
class Source:
    """Un enlace de YouTube Music ya resuelto (canción, álbum, playlist o radio)."""

    url: str
    type: SourceType
    id: int | None = None
    title: str | None = None
    subscribed: bool = False
    target_dir: str | None = None
    options_json: str = "{}"
    last_checked_at: datetime | None = None
    #: Identificador externo (playlist id o browse id) para volver a consultar.
    external_id: str | None = None
    last_changed_at: datetime | None = None
    last_track_count: int | None = None
    last_check_error: str | None = None
    created_at: datetime = field(default_factory=utcnow)
    updated_at: datetime = field(default_factory=utcnow)

    def __post_init__(self) -> None:
        if not self.url or not self.url.strip():
            raise ValueError("url no puede estar vacía")
        if not isinstance(self.type, SourceType):
            self.type = SourceType(self.type)


@dataclass
class SourceTrack:
    """Vínculo entre una fuente y una pista, con su posición en la lista."""

    source_id: int
    video_id: str
    position: int = 0
    first_seen_at: datetime = field(default_factory=utcnow)
    last_seen_at: datetime | None = None
    removed_at: datetime | None = None

    @property
    def present(self) -> bool:
        return self.removed_at is None


@dataclass
class Suggestion:
    """Novedad detectada en una suscripción, pendiente de confirmación."""

    source_id: int
    video_id: str
    kind: SuggestionKind = SuggestionKind.NEW
    note: str | None = None
    id: int | None = None
    found_at: datetime = field(default_factory=utcnow)
    dismissed_at: datetime | None = None
    accepted_at: datetime | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.kind, SuggestionKind):
            self.kind = SuggestionKind(self.kind)

    @property
    def pending(self) -> bool:
        return self.dismissed_at is None and self.accepted_at is None


__all__ = [
    "TIMESTAMP_FORMAT",
    "ErrorKind",
    "Source",
    "SourceTrack",
    "SourceType",
    "Suggestion",
    "SuggestionKind",
    "Track",
    "TrackStatus",
    "parse_timestamp",
    "serialize_timestamp",
    "utcnow",
]
