"""Resolución de un enlace en la lista de pistas con metadatos.

Diseño:

* Los clientes (`music_api`, `fallback`) se inyectan; las pruebas usan dobles.
* Concurrencia 1 y una pausa aleatoria breve entre consultas de enriquecimiento
  (una fracción de la pausa configurada para descargas, ver `ENRICH_PAUSE_FACTOR`).
* Caché de álbumes en memoria: N pistas del mismo álbum ⇒ 1 sola consulta.
* Reintentos con espera creciente solo para fallos de red transitorios.
* Una pista no disponible se omite con `WARNING`; nunca detiene la resolución.
"""

from __future__ import annotations

import random
import re
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from ytm_dl.config import Config
from ytm_dl.core.errors import NetworkError, ResolveCancelled, ResolveError
from ytm_dl.core.matching import CounterpartMatch, find_atv_counterpart, normalize_text
from ytm_dl.core.urls import ParsedUrl
from ytm_dl.logging_setup import get_logger
from ytm_dl.models import SourceType, Track

DEFAULT_RADIO_LIMIT: Final = 100
BASE_BACKOFF_S: Final = 1.0
MAX_BACKOFF_S: Final = 8.0
#: La pausa configurada (1–4 s) está pensada para descargas de audio; una
#: consulta de metadatos es una petición pequeña, así que se usa una fracción.
ENRICH_RETRY_WAIT_S: Final = 0.5  # espera corta antes del reintento
ENRICH_PAUSE_FACTOR: Final = 0.25
COVER_SIZE: Final = 1200
#: Una playlist que declara más pistas de las que devuelve se vuelve a pedir.
INCOMPLETE_RETRIES: Final = 2
SEARCH_LIMIT: Final = 10

_VIDEO_TYPE_PREFIX: Final = "MUSIC_VIDEO_TYPE_"
_GOOGLE_SIZE = re.compile(r"=w(\d+)-h(\d+)(.*)$")
_YTIMG_SIZE = re.compile(r"=s(\d+)(.*)$")

log = get_logger("core.resolver")

SleepFn = Callable[[float], None]
RandomFn = Callable[[float, float], float]
ProgressFn = Callable[[int, int], None]
ClockFn = Callable[[], float]


# --------------------------------------------------------------------------- #
# Normalización de valores
# --------------------------------------------------------------------------- #


def clean_text(value: Any) -> str | None:
    """Recorta y colapsa espacios sin alterar mayúsculas ni acentos."""
    if value is None:
        return None
    text = " ".join(str(value).split())
    return text or None


def format_artists(artists: Iterable[Any] | None, fallback: str | None = None) -> str | None:
    """Une los artistas en `A, B` conservando el orden y sin repetir."""
    names: list[str] = []
    for artist in artists or []:
        name = clean_text(artist.get("name") if isinstance(artist, Mapping) else artist)
        if name and name not in names:
            names.append(name)
    return ", ".join(names) or clean_text(fallback)


def parse_duration(value: Any) -> int | None:
    """Convierte `176`, `"2:56"` o `"1:02:03"` a segundos enteros."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        seconds = int(value)
        return seconds if seconds > 0 else None
    text = str(value).strip()
    if not text:
        return None
    if text.isdigit():
        seconds = int(text)
        return seconds if seconds > 0 else None
    parts = text.split(":")
    if not 2 <= len(parts) <= 3 or not all(part.isdigit() for part in parts):
        return None
    seconds = 0
    for part in parts:
        seconds = seconds * 60 + int(part)
    return seconds or None


def parse_year(value: Any) -> int | None:
    """Año como entero entre 1900 y 2100, o `None`."""
    if isinstance(value, bool) or value is None:
        return None
    try:
        year = int(str(value).strip()[:4])
    except (TypeError, ValueError):
        return None
    return year if 1900 <= year <= 2100 else None


def normalize_video_type(value: Any) -> str | None:
    """`MUSIC_VIDEO_TYPE_ATV` → `ATV`; deja intactos valores desconocidos."""
    text = clean_text(value)
    if not text:
        return None
    return text[len(_VIDEO_TYPE_PREFIX) :] if text.startswith(_VIDEO_TYPE_PREFIX) else text


def upgrade_cover_url(url: str, *, size: int = COVER_SIZE) -> str:
    """Pide una miniatura mayor reescribiendo el sufijo de tamaño.

    Verificado con peticiones reales: `…=w120-h120-l90-rj` acepta
    `…=w1200-h1200-l90-rj` y devuelve una imagen mayor (no un error).
    """
    google = _GOOGLE_SIZE.search(url)
    if google and int(google.group(1)) < size:
        return f"{url[: google.start()]}=w{size}-h{size}{google.group(3)}"
    ytimg = _YTIMG_SIZE.search(url)
    if ytimg and int(ytimg.group(1)) < size:
        return f"{url[: ytimg.start()]}=s{size}{ytimg.group(2)}"
    return url


def best_cover_url(
    thumbnails: Sequence[Mapping[str, Any]] | None, *, size: int = COVER_SIZE
) -> str | None:
    """Elige la miniatura de mayor resolución (o la de mayor preferencia si no traen tamaño)."""
    candidates: list[tuple[int, str]] = []
    for thumbnail in thumbnails or []:
        if not isinstance(thumbnail, Mapping):
            continue
        url = thumbnail.get("url")
        if not url:
            continue
        area = int(thumbnail.get("width") or 0) * int(thumbnail.get("height") or 0)
        candidates.append((area, str(url)))
    if not candidates:
        return None
    # `sorted` es estable: con áreas iguales (yt-dlp no da tamaño) gana la última,
    # que es la de mayor preferencia en su lista.
    candidates.sort(key=lambda item: item[0])
    return upgrade_cover_url(candidates[-1][1], size=size)


# --------------------------------------------------------------------------- #
# Resultado
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class SkippedTrack:
    """Pista omitida con el motivo (para el resumen y los logs)."""

    position: int
    title: str | None
    reason: str


@dataclass
class ResolveStats:
    """Contadores de una resolución (se muestran en el resumen y las pruebas)."""

    album_lookups: int = 0
    album_cache_hits: int = 0
    fallback_lookups: int = 0
    fallback_failures: int = 0
    network_attempts: int = 0
    retries: int = 0
    truncated: int = 0
    expected: int | None = None
    fetched: int = 0
    elapsed_s: float = 0.0
    incomplete: bool = False
    incomplete_retries: int = 0
    counterpart_searches: int = 0
    counterpart_found: int = 0
    counterpart_ambiguous: int = 0
    counterpart_failures: int = 0
    #: Reintentos por respuestas inesperadas de la API al leer un álbum.
    enrich_retries: int = 0
    #: Pistas que quedaron sin enriquecer porque el álbum falló de forma persistente.
    enrich_failures: int = 0


@dataclass
class ResolveResult:
    """Fuente resuelta: metadatos de la lista y sus pistas."""

    source_url: str
    source_type: SourceType
    title: str | None
    tracks: list[Track] = field(default_factory=list)
    skipped: list[SkippedTrack] = field(default_factory=list)
    stats: ResolveStats = field(default_factory=ResolveStats)
    #: La lista declaraba más pistas de las recibidas tras reintentar.
    incomplete: bool = False

    @property
    def missing_year(self) -> int:
        return sum(1 for track in self.tracks if track.year is None)

    @property
    def missing_album(self) -> int:
        return sum(1 for track in self.tracks if not track.album)


@dataclass(frozen=True)
class AlbumInfo:
    """Lo que se necesita de un álbum para enriquecer sus pistas."""

    browse_id: str
    title: str | None
    year: int | None
    album_artist: str | None
    cover_url: str | None
    track_numbers: Mapping[str, int] = field(default_factory=dict)
    tracks: tuple[Mapping[str, Any], ...] = ()
    expected: int | None = None


def _album_info_from(data: Mapping[str, Any], browse_id: str) -> AlbumInfo:
    tracks = tuple(entry for entry in data.get("tracks") or [] if isinstance(entry, Mapping))
    numbers = {
        str(entry["videoId"]): int(entry["trackNumber"])
        for entry in tracks
        if entry.get("videoId") and entry.get("trackNumber")
    }
    return AlbumInfo(
        browse_id=browse_id,
        title=clean_text(data.get("title")),
        year=parse_year(data.get("year")),
        album_artist=format_artists(data.get("artists")),
        cover_url=best_cover_url(data.get("thumbnails")),
        track_numbers=numbers,
        tracks=tracks,
        expected=int(data["trackCount"]) if isinstance(data.get("trackCount"), int) else None,
    )


# --------------------------------------------------------------------------- #
# Resolutor
# --------------------------------------------------------------------------- #


class Resolver:
    """Convierte un `ParsedUrl` en una lista de `Track` con metadatos."""

    def __init__(
        self,
        music_api: Any,
        *,
        fallback: Any | None = None,
        config: Config | None = None,
        limit: int = DEFAULT_RADIO_LIMIT,
        enrich: bool = True,
        cache_albums: bool = True,
        progress: ProgressFn | None = None,
        cancel_event: Any | None = None,
        sleep: SleepFn = time.sleep,
        rng: RandomFn = random.uniform,
        clock: ClockFn = time.monotonic,
    ) -> None:
        self.api = music_api
        self.fallback = fallback
        self.config = config or Config()
        self.limit = max(1, int(limit))
        self.enrich = enrich
        self.cache_albums = cache_albums
        self.progress = progress
        self._cancel = cancel_event
        self._sleep = sleep
        self._rng = rng
        self._clock = clock
        self.stats = ResolveStats()
        self._albums: dict[str, AlbumInfo | None] = {}
        self._failed_albums: set[str] = set()
        self._counterparts: dict[tuple[str, str, int | None], CounterpartMatch] = {}

    # ---------------------------------------------------------------- público
    def resolve(self, parsed: ParsedUrl) -> ResolveResult:
        """Resuelve el enlace completo; los errores de red se propagan."""
        self.stats = ResolveStats()
        self._albums = {}
        self._counterparts = {}
        started = self._clock()

        if parsed.type is SourceType.TRACK:
            title, tracks, skipped = self._resolve_track(parsed)
        elif parsed.type is SourceType.ALBUM:
            title, tracks, skipped = self._resolve_album(parsed)
        elif parsed.type is SourceType.PLAYLIST:
            title, tracks, skipped = self._resolve_playlist(parsed)
        elif parsed.type is SourceType.RADIO:
            title, tracks, skipped = self._resolve_radio(parsed)
        else:  # pragma: no cover - SourceType no tiene más miembros
            raise ResolveError(f"tipo de fuente no soportado: {parsed.type}")

        self.stats.elapsed_s = round(self._clock() - started, 3)
        self.stats.fetched = len(tracks)
        return ResolveResult(
            source_url=parsed.url,
            source_type=parsed.type,
            title=title,
            tracks=tracks,
            skipped=skipped,
            stats=self.stats,
            incomplete=self.stats.incomplete,
        )

    # ------------------------------------------------------------ por tipo
    def _resolve_track(
        self, parsed: ParsedUrl
    ) -> tuple[str | None, list[Track], list[SkippedTrack]]:
        video_id = parsed.video_id or ""
        data = self._request("get_watch_playlist", video_id=video_id, list_id=None, limit=1)
        entries = [entry for entry in data.get("tracks") or [] if isinstance(entry, Mapping)]
        seed = next((entry for entry in entries if entry.get("videoId") == video_id), None)
        if seed is None and entries:
            seed = entries[0]

        if seed is None:
            salvaged = self._salvage_with_fallback(video_id)
            if salvaged is None:
                raise ResolveError(f"la canción {video_id} no devolvió metadatos")
            return salvaged.title, [salvaged], []

        tracks, skipped = self._collect([seed])
        if not tracks:
            salvaged = self._salvage_with_fallback(video_id)
            if salvaged is not None:
                return salvaged.title, [salvaged], skipped
            raise ResolveError(f"la canción {video_id} no está disponible")
        return tracks[0].title, tracks, skipped

    def _resolve_album(
        self, parsed: ParsedUrl
    ) -> tuple[str | None, list[Track], list[SkippedTrack]]:
        album: AlbumInfo | None = None
        fallback_title: str | None = None
        entries: Sequence[Mapping[str, Any]] = ()

        if parsed.browse_id:
            album = self._album(parsed.browse_id)
        elif parsed.list_id:
            data = self._request("get_playlist", list_id=parsed.list_id, limit=None)
            entries = tuple(
                entry for entry in data.get("tracks") or [] if isinstance(entry, Mapping)
            )
            fallback_title = clean_text(data.get("title"))
            browse_id = self._album_id_from(entries)
            if browse_id:
                album = self._album(browse_id)

        if album is not None:
            title = album.title or fallback_title
            album_entries = album.tracks or entries
            self._check_album_complete(album, len(album_entries))
            tracks, skipped = self._collect(album_entries, album=album)
            if tracks:
                return title, tracks, skipped
            entries = album_entries

        if not entries:
            raise ResolveError(
                "el álbum no devolvió pistas; puede que no esté disponible en tu región"
            )

        tracks, skipped = self._collect(entries)
        if not tracks:
            raise ResolveError("el álbum no devolvió ninguna pista utilizable")
        return (album.title if album else fallback_title), tracks, skipped

    def _resolve_playlist(
        self, parsed: ParsedUrl
    ) -> tuple[str | None, list[Track], list[SkippedTrack]]:
        data = self._fetch_complete_playlist(parsed.list_id or "")
        entries = tuple(entry for entry in data.get("tracks") or [] if isinstance(entry, Mapping))
        title = clean_text(data.get("title"))

        if not entries:
            raise ResolveError(f"la playlist {parsed.list_id} no devolvió pistas")

        tracks, skipped = self._collect(entries)
        if not tracks:
            raise ResolveError("la playlist no devolvió ninguna pista utilizable")
        return title, tracks, skipped

    def _fetch_complete_playlist(self, list_id: str) -> Mapping[str, Any]:
        """Pide la playlist y reintenta si declara más pistas de las recibidas.

        Protección de la fase 5: una respuesta cortada no debe interpretarse como
        «se borraron canciones». Tras los reintentos queda `stats.incomplete`.
        """
        data = self._request("get_playlist", list_id=list_id, limit=None)
        expected = data.get("trackCount")
        self.stats.expected = int(expected) if isinstance(expected, int) else None
        for attempt in range(1, INCOMPLETE_RETRIES + 1):
            entries = data.get("tracks") or []
            if self.stats.expected is None or len(entries) >= self.stats.expected:
                return data
            self.stats.incomplete_retries += 1
            log.warning(
                "La playlist declara %d pistas y devolvió %d; reintento %d/%d",
                self.stats.expected,
                len(entries),
                attempt,
                INCOMPLETE_RETRIES,
            )
            self._sleep(min(MAX_BACKOFF_S, BASE_BACKOFF_S * attempt))
            data = self._request("get_playlist", list_id=list_id, limit=None)

        entries = data.get("tracks") or []
        if self.stats.expected is not None and len(entries) < self.stats.expected:
            self.stats.incomplete = True
            log.error(
                "Resolución incompleta: se esperaban %d pistas y llegaron %d",
                self.stats.expected,
                len(entries),
            )
        return data

    def _resolve_radio(
        self, parsed: ParsedUrl
    ) -> tuple[str | None, list[Track], list[SkippedTrack]]:
        if not parsed.video_id:
            raise ResolveError(
                "la radio no incluye una canción semilla; usa el enlace con «watch?v=…&list=RD…»"
            )
        data = self._request(
            "get_watch_playlist",
            video_id=parsed.video_id,
            list_id=parsed.list_id,
            limit=self.limit,
        )
        entries = [entry for entry in data.get("tracks") or [] if isinstance(entry, Mapping)]
        if not entries:
            raise ResolveError("la radio no devolvió pistas")

        if len(entries) > self.limit:
            self.stats.truncated = len(entries) - self.limit
            log.info(
                "La radio devolvió %d pistas; se recortan a --limit %d",
                len(entries),
                self.limit,
            )
            entries = entries[: self.limit]

        tracks, skipped = self._collect(entries)
        if not tracks:
            raise ResolveError("la radio no devolvió ninguna pista utilizable")
        return None, tracks, skipped

    # ------------------------------------------------------------- interno
    def _collect(
        self, entries: Sequence[Mapping[str, Any]], *, album: AlbumInfo | None = None
    ) -> tuple[list[Track], list[SkippedTrack]]:
        total = len(entries)
        tracks: list[Track] = []
        skipped: list[SkippedTrack] = []
        seen: set[str] = set()

        for index, entry in enumerate(entries, start=1):
            self._check_cancel()
            track, reason = self._normalize_entry(entry)
            if track is None:
                skipped.append(
                    SkippedTrack(
                        position=index, title=clean_text(entry.get("title")), reason=reason or "?"
                    )
                )
                log.warning("Pista %d omitida: %s", index, reason)
            elif track.video_id in seen:
                skipped.append(
                    SkippedTrack(position=index, title=track.title, reason="repetida en la lista")
                )
                log.debug("Pista %d repetida (%s): se conserva la primera", index, track.video_id)
            else:
                seen.add(track.video_id)
                if album is not None:
                    self._apply_album(track, album)
                self._enrich(track)
                tracks.append(track)

            if self.progress is not None:
                self.progress(index, total)

        return tracks, skipped

    def _normalize_entry(self, entry: Mapping[str, Any]) -> tuple[Track | None, str | None]:
        video_id = clean_text(entry.get("videoId"))
        if not video_id:
            return None, "sin videoId (no disponible o eliminada)"
        if entry.get("isAvailable") is False:
            return None, "marcada como no disponible"

        title = clean_text(entry.get("title"))
        if not title:
            return None, "sin título"

        album_field = entry.get("album")
        if isinstance(album_field, Mapping):
            album_name = clean_text(album_field.get("name"))
            album_id = clean_text(album_field.get("id"))
        else:
            album_name = clean_text(album_field)
            album_id = None

        duration = (
            parse_duration(entry.get("duration_seconds"))
            or parse_duration(entry.get("length"))
            or parse_duration(entry.get("duration"))
        )
        track_number = entry.get("trackNumber")
        counterpart = entry.get("counterpart")
        counterpart_id = (
            clean_text(counterpart.get("videoId")) if isinstance(counterpart, Mapping) else None
        )
        return (
            Track(
                video_id=video_id,
                title=title,
                artist=format_artists(entry.get("artists")),
                album=album_name,
                album_id=album_id,
                year=parse_year(entry.get("year")),
                duration_s=duration,
                track_number=int(track_number) if isinstance(track_number, int) else None,
                cover_url=best_cover_url(entry.get("thumbnails") or entry.get("thumbnail")),
                video_type=normalize_video_type(entry.get("videoType")),
                counterpart_video_id=counterpart_id,
            ),
            None,
        )

    @staticmethod
    def _apply_album(track: Track, album: AlbumInfo) -> None:
        track.album = track.album or album.title
        track.album_artist = track.album_artist or album.album_artist
        track.year = track.year or album.year
        track.cover_url = track.cover_url or album.cover_url
        if track.track_number is None:
            track.track_number = album.track_numbers.get(track.video_id)

    def _enrich(self, track: Track) -> None:
        """Completa año/álbum/artista con el álbum (cacheado) y, si falta, con yt-dlp."""
        if not self.enrich:
            return

        needs_album = track.album_id and (
            track.year is None or not track.album or track.track_number is None
        )
        if needs_album:
            album = self._album(track.album_id or "")
            if album is not None:
                self._apply_album(track, album)
            elif (track.album_id or "") in self._failed_albums:
                self.stats.enrich_failures += 1

        self._lookup_counterpart(track)

        if self.fallback is not None and (
            track.year is None or not track.album or not track.artist or not track.cover_url
        ):
            metadata = self._fallback_lookup(track.video_id)
            if metadata is not None:
                track.title = track.title or metadata.title
                track.artist = track.artist or metadata.artist
                track.album = track.album or metadata.album
                track.album_artist = track.album_artist or metadata.album_artist
                track.year = track.year or metadata.year
                track.duration_s = track.duration_s or metadata.duration_s
                track.cover_url = track.cover_url or metadata.cover_url
                track.video_type = track.video_type or metadata.video_type

    def enrich_many(
        self,
        tracks: Iterable[Track],
        *,
        progress: ProgressFn | None = None,
        cancel_event: Any | None = None,
    ) -> None:
        """Enriquece solo estas pistas (ruta rápida del `sync` y 2.ª fase de la GUI)."""
        items = list(tracks)
        total = len(items)
        for index, track in enumerate(items, start=1):
            cancelled = (cancel_event is not None and cancel_event.is_set()) or (
                self._cancel is not None and self._cancel.is_set()
            )
            if cancelled:
                raise ResolveCancelled("resolución cancelada por el usuario")
            self._enrich(track)
            if progress is not None:
                progress(index, total)

    def _check_cancel(self) -> None:
        if self._cancel is not None and self._cancel.is_set():
            raise ResolveCancelled("resolución cancelada por el usuario")

    def _lookup_counterpart(self, track: Track) -> None:
        """Para un OMV sin contraparte, busca su audio oficial (ATV) por título y duración."""
        if (track.video_type or "").upper() != "OMV" or track.counterpart_video_id:
            return
        if not hasattr(self.api, "search_songs"):
            return

        key = (normalize_text(track.title), normalize_text(track.artist), track.duration_s)
        if key in self._counterparts:
            match = self._counterparts[key]
        else:
            self.stats.counterpart_searches += 1
            query = " ".join(part for part in (track.title, track.artist) if part)
            try:
                candidates = self.api.search_songs(query=query, limit=SEARCH_LIMIT)
            except NetworkError as exc:
                self.stats.counterpart_failures += 1
                log.warning("No se pudo buscar la contraparte ATV de %s: %s", track.video_id, exc)
                return
            match = find_atv_counterpart(track, candidates or [])
            self._counterparts[key] = match
            if match.found:
                self.stats.counterpart_found += 1
                log.info(
                    "OMV %s (%s) → ATV %s (%s)",
                    track.video_id,
                    track.title,
                    match.video_id,
                    match.reason,
                )
            elif match.candidates > 1:
                self.stats.counterpart_ambiguous += 1
                log.warning("Contraparte ambigua para %s: %s", track.video_id, match.reason)

        if match.found:
            track.counterpart_video_id = match.video_id
            if not track.source_note:
                track.source_note = f"OMV con audio oficial ATV ({match.reason})"

    def _album(self, browse_id: str) -> AlbumInfo | None:
        """Álbum con caché en memoria: 1 consulta por álbum y ejecución.

        Cualquier respuesta inesperada (excepción o contenido vacío) se reintenta
        una vez; si persiste, se avisa y se sigue sin enriquecer esa pista.
        """
        if not browse_id:
            return None
        if self.cache_albums and browse_id in self._albums:
            self.stats.album_cache_hits += 1
            return self._albums[browse_id]

        self.stats.album_lookups += 1
        info = self._fetch_album(browse_id)
        if self.cache_albums:
            self._albums[browse_id] = info
        if info is None:
            self._failed_albums.add(browse_id)
        return info

    def _fetch_album(self, browse_id: str) -> AlbumInfo | None:
        last_error: Exception | None = None
        for attempt in (1, 2):
            try:
                data = self._request("get_album", browse_id=browse_id)
                if not data or not isinstance(data, Mapping):
                    raise ValueError("respuesta vacía del álbum")
                info = _album_info_from(data, browse_id)
                if not (info.title or info.tracks or info.album_artist):
                    raise ValueError("respuesta sin datos del álbum")
                self._enrichment_pause()
                return info
            except ResolveCancelled:
                raise
            except ResolveError as exc:  # red: `_request` ya reintenta con espera
                log.warning("No se pudo leer el álbum %s: %s", browse_id, exc)
                return None
            except Exception as exc:  # KeyError/IndexError/TypeError de ytmusicapi
                last_error = exc
                if attempt == 1:
                    self.stats.enrich_retries += 1
                    log.warning(
                        "Respuesta inesperada del álbum %s (%s); reintento en %ss",
                        browse_id,
                        type(exc).__name__,
                        ENRICH_RETRY_WAIT_S,
                    )
                    if ENRICH_RETRY_WAIT_S > 0:
                        self._sleep(ENRICH_RETRY_WAIT_S)
                    continue
                log.warning(
                    "No se pudo enriquecer con el álbum %s: %s: %s",
                    browse_id,
                    type(exc).__name__,
                    exc,
                )
                return None
        _ = last_error
        return None

    def _salvage_with_fallback(self, video_id: str) -> Track | None:
        if self.fallback is None or not video_id:
            return None
        metadata = self._fallback_lookup(video_id)
        if metadata is None or not metadata.title:
            return None
        return Track(
            video_id=video_id,
            title=metadata.title,
            artist=metadata.artist,
            album=metadata.album,
            album_artist=metadata.album_artist,
            year=metadata.year,
            duration_s=metadata.duration_s,
            cover_url=metadata.cover_url,
            video_type=normalize_video_type(metadata.video_type),
        )

    def _fallback_lookup(self, video_id: str) -> Any | None:
        self.stats.fallback_lookups += 1
        try:
            return self.fallback.lookup(video_id)
        except NetworkError as exc:
            self.stats.fallback_failures += 1
            log.warning("El respaldo yt-dlp falló para %s: %s", video_id, exc)
            return None

    def _enrichment_pause(self) -> None:
        low = float(self.config.pause_min_s)
        high = float(self.config.pause_max_s)
        if high <= 0:
            return
        delay = self._rng(low, high) * ENRICH_PAUSE_FACTOR
        if delay > 0:
            self._sleep(delay)

    def _request(self, method: str, **kwargs: Any) -> Any:
        """Llama al cliente aplicando reintentos con espera creciente."""
        max_retries = max(0, int(self.config.max_retries))
        last_error: NetworkError | None = None
        for attempt in range(1, max_retries + 2):
            self.stats.network_attempts += 1
            try:
                return getattr(self.api, method)(**kwargs)
            except NetworkError as exc:
                last_error = exc
                if attempt > max_retries:
                    break
                self.stats.retries += 1
                delay = min(MAX_BACKOFF_S, BASE_BACKOFF_S * 2 ** (attempt - 1))
                delay += self._rng(0.0, 0.5)
                log.warning(
                    "Fallo de red en %s (intento %d/%d); reintento en %.1f s: %s",
                    method,
                    attempt,
                    max_retries + 1,
                    delay,
                    exc,
                )
                self._sleep(delay)
        raise last_error or NetworkError(f"{method}: fallo de red sin detalle")

    def _check_album_complete(self, album: AlbumInfo, received: int) -> None:
        if album.expected and received < album.expected:
            self.stats.incomplete = True
            log.error(
                "Resolución incompleta del álbum %s: %d de %d pistas",
                album.title or album.browse_id,
                received,
                album.expected,
            )

    @staticmethod
    def _album_id_from(entries: Sequence[Mapping[str, Any]]) -> str | None:
        for entry in entries:
            album = entry.get("album")
            if isinstance(album, Mapping) and album.get("id"):
                return str(album["id"])
        return None


__all__ = [
    "DEFAULT_RADIO_LIMIT",
    "ENRICH_PAUSE_FACTOR",
    "INCOMPLETE_RETRIES",
    "AlbumInfo",
    "ResolveResult",
    "ResolveStats",
    "Resolver",
    "SkippedTrack",
    "best_cover_url",
    "clean_text",
    "format_artists",
    "normalize_video_type",
    "parse_duration",
    "parse_year",
    "upgrade_cover_url",
]
