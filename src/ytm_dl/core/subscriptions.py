"""Suscripciones: opciones por fuente y establecimiento de la línea base.

Una suscripción es una fuente (`playlist` o `album`) marcada como `subscribed`
con sus opciones de descarga y una foto de sus pistas en `source_tracks`.

Las opciones viven en `sources.target_dir` (carpeta) y `sources.options_json`
(`{"format": "opus|m4a", "template": "…"}`). Todo se valida al guardar para que
un `sync` posterior no falle por una opción mal escrita.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any, Final

from ytm_dl.config import (
    DEFAULT_PLAYLIST_FOLDER,
    PLAYLIST_FOLDERS,
    SUPPORTED_AUDIO_FORMATS,
    Config,
    ConfigError,
)
from ytm_dl.core.persist import save_resolution
from ytm_dl.core.resolver import ResolveResult
from ytm_dl.core.urls import ParsedUrl
from ytm_dl.db.repositories import SourceRepository, SourceTrackRepository
from ytm_dl.models import SourceType, utcnow

#: Solo se pueden suscribir listas comparables entre ejecuciones.
SUBSCRIBABLE_TYPES: Final = (SourceType.PLAYLIST, SourceType.ALBUM)
OPTIONS_KEYS: Final = ("format", "template", "playlist_folder", "playlist_numbering")


class SubscriptionError(Exception):
    """La fuente no se puede suscribir o las opciones no son válidas."""


@dataclass(frozen=True)
class SubscriptionOptions:
    """Opciones de descarga propias de una suscripción."""

    format: str = "opus"
    template: str | None = None
    target_dir: str | None = None
    playlist_folder: str = DEFAULT_PLAYLIST_FOLDER
    playlist_numbering: bool = False

    def __post_init__(self) -> None:
        if self.format not in SUPPORTED_AUDIO_FORMATS:
            allowed = ", ".join(SUPPORTED_AUDIO_FORMATS)
            raise SubscriptionError(f"formato no válido: {self.format!r}; elige uno de: {allowed}")
        if self.template is not None:
            try:
                # Reutiliza la validación de la configuración global.
                Config(music_dir="/tmp", filename_template=self.template)
            except ConfigError as exc:
                raise SubscriptionError(f"plantilla no válida: {exc}") from exc
        if self.target_dir is not None and not str(self.target_dir).strip():
            raise SubscriptionError("la carpeta de destino no puede estar vacía")
        if self.playlist_folder not in PLAYLIST_FOLDERS:
            allowed = ", ".join(PLAYLIST_FOLDERS)
            raise SubscriptionError(
                f"carpeta de playlist no válida: {self.playlist_folder!r}; usa: {allowed}"
            )
        if not isinstance(self.playlist_numbering, bool):
            raise SubscriptionError("playlist_numbering debe ser true o false")

    @classmethod
    def from_json(cls, raw: str | None, *, target_dir: str | None = None) -> SubscriptionOptions:
        """Lee `options_json` tolerando valores ausentes o corruptos."""
        data: dict[str, Any] = {}
        if raw:
            try:
                loaded = json.loads(raw)
            except json.JSONDecodeError as exc:
                raise SubscriptionError(f"options_json no es JSON válido: {exc}") from exc
            if not isinstance(loaded, dict):
                raise SubscriptionError("options_json debe ser un objeto JSON")
            data = loaded
        unknown = sorted(set(data) - set(OPTIONS_KEYS))
        if unknown:
            raise SubscriptionError(
                f"opciones desconocidas en options_json: {', '.join(unknown)}; "
                f"las permitidas son: {', '.join(OPTIONS_KEYS)}"
            )
        return cls(
            format=str(data.get("format") or "opus"),
            template=data.get("template"),
            target_dir=target_dir,
            playlist_folder=str(data.get("playlist_folder") or DEFAULT_PLAYLIST_FOLDER),
            playlist_numbering=bool(data.get("playlist_numbering", False)),
        )

    def to_json(self) -> str:
        payload: dict[str, Any] = {"format": self.format}
        if self.template:
            payload["template"] = self.template
        if self.playlist_folder != DEFAULT_PLAYLIST_FOLDER:
            payload["playlist_folder"] = self.playlist_folder
        if self.playlist_numbering:
            payload["playlist_numbering"] = True
        return json.dumps(payload, ensure_ascii=False, sort_keys=True)

    def apply(self, config: Config) -> Config:
        """Config efectiva para descargar lo de esta suscripción.

        La carpeta de destino se aplica aparte (`target_dir`), porque el servicio
        de descarga la recibe por separado.
        """
        return replace(
            config,
            audio_format=self.format,
            filename_template=self.template or config.filename_template,
            playlist_folder=self.playlist_folder,
            playlist_numbering=self.playlist_numbering,
        )


@dataclass(frozen=True)
class SubscribeSummary:
    """Resultado de suscribirse a una fuente."""

    source_id: int
    tracks: int
    created: bool


def ensure_subscribable(parsed: ParsedUrl) -> None:
    """Rechaza radios y canciones sueltas con un mensaje explícito."""
    if parsed.type in SUBSCRIBABLE_TYPES:
        return
    if parsed.type is SourceType.RADIO:
        raise SubscriptionError(
            "no se pueden suscribir radios: su contenido cambia en cada consulta, "
            "así que no hay forma de comparar novedades; descárgala con «ytm-dl download»"
        )
    raise SubscriptionError(
        "solo se pueden suscribir playlists y álbumes; "
        "para una canción suelta usa «ytm-dl download»"
    )


def external_id(parsed: ParsedUrl) -> str | None:
    """Identificador para volver a consultar la lista (playlist id o browse id)."""
    if parsed.type is SourceType.ALBUM:
        return parsed.browse_id or parsed.list_id
    return parsed.list_id


def subscribe(
    conn: sqlite3.Connection,
    parsed: ParsedUrl,
    result: ResolveResult,
    *,
    options: SubscriptionOptions | None = None,
    when: datetime | None = None,
) -> SubscribeSummary:
    """Guarda la fuente como suscrita y establece la línea base.

    Todas las pistas actuales quedan como «conocidas»: no son novedades. Las que
    falten por descargar quedan en `pending` (las ya `done` no se tocan); el
    comando decide si ejecuta la cola con `--download-now`.
    """
    ensure_subscribable(parsed)
    moment = when or utcnow()
    opts = options or SubscriptionOptions()
    sources = SourceRepository(conn)
    links = SourceTrackRepository(conn)

    saved = save_resolution(conn, result, now=moment)
    stored = sources.get(saved.source_id)
    created = stored is not None and not stored.subscribed

    sources.set_subscription(
        saved.source_id,
        subscribed=True,
        external_id=external_id(parsed),
        target_dir=opts.target_dir,
        options_json=opts.to_json(),
        title=result.title,
        when=moment,
    )
    for position, track in enumerate(result.tracks, start=1):
        links.upsert_seen(saved.source_id, track.video_id, position=position, when=moment)
    sources.update_check(
        saved.source_id, when=moment, track_count=len(result.tracks), changed=False
    )
    return SubscribeSummary(source_id=saved.source_id, tracks=len(result.tracks), created=created)


__all__ = [
    "OPTIONS_KEYS",
    "SUBSCRIBABLE_TYPES",
    "SubscribeSummary",
    "SubscriptionError",
    "SubscriptionOptions",
    "ensure_subscribable",
    "external_id",
    "subscribe",
]
