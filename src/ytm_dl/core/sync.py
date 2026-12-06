"""Detección de novedades en playlists y álbumes suscritos.

Diseño (fase 5):

* **Ruta rápida**: se consulta la lista sin enriquecer (una o dos peticiones) y
  solo se enriquecen las canciones que no estaban.
* **Clasificación**: nueva, ya en tu biblioteca, ya en la cola, posible
  duplicado de una pista `done` con otro `video_id`, desaparecida o devuelta.
* **Solo se sugieren** las nuevas y los posibles duplicados; nada entra en la
  cola hasta que el usuario lo acepte. `removed_at` marca lo que dejó de estar,
  pero **no se borra nada**.
* **Protecciones**: una respuesta incompleta, vacía, un error de red o una caída
  de más de la mitad de las pistas conocidas (en listas de 10 o más) abortan la
  revisión de esa fuente **sin tocar su estado** y se registran en
  `last_check_error`. Las demás fuentes se revisan igualmente.
"""

from __future__ import annotations

import random
import sqlite3
import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any, Final

from ytm_dl.config import Config
from ytm_dl.core.errors import NetworkError, ResolveError
from ytm_dl.core.matching import looks_like_same_song
from ytm_dl.core.queue import is_rate_limit_error
from ytm_dl.core.resolver import Resolver, ResolveResult
from ytm_dl.core.urls import parse_url
from ytm_dl.db.repositories import (
    SourceRepository,
    SourceTrackRepository,
    SuggestionRepository,
    TrackRepository,
)
from ytm_dl.logging_setup import get_logger
from ytm_dl.models import Source, SuggestionKind, Track, TrackStatus, utcnow

log = get_logger("core.sync")

#: A partir de este número de pistas conocidas se vigila una caída masiva.
MIN_TRACKS_FOR_DROP_PROTECTION: Final = 10
#: Si desaparece más de esta fracción, se interpreta como respuesta rota.
DROP_THRESHOLD: Final = 0.5
#: Pausa de cortesía entre fuentes (se suma a la pausa aleatoria configurada).
PAUSE_BETWEEN_SOURCES_S: Final = 1.0
#: Pausa extra cuando la fuente anterior pareció toparse con un límite.
RATE_LIMIT_EXTRA_PAUSE_S: Final = 20.0
#: Tolerancia de duración para avisar de un posible duplicado.
DUPLICATE_TOLERANCE_S: Final = 2


@dataclass
class SuggestedTrack:
    """Novedad propuesta al usuario, con el motivo."""

    track: Track
    kind: SuggestionKind = SuggestionKind.NEW
    note: str | None = None


@dataclass
class SyncResult:
    """Resultado de revisar una suscripción (sin dependencias de CLI ni Qt)."""

    source: Source
    total: int = 0
    suggested: list[SuggestedTrack] = field(default_factory=list)
    library: list[Track] = field(default_factory=list)
    queued: list[Track] = field(default_factory=list)
    removed: list[Track] = field(default_factory=list)
    returned: list[Track] = field(default_factory=list)
    anomalies: list[str] = field(default_factory=list)
    aborted: bool = False
    error: str | None = None
    elapsed_s: float = 0.0
    suggestions_added: int = 0

    @property
    def title(self) -> str:
        return self.source.title or self.source.url

    @property
    def changes(self) -> int:
        return len(self.suggested) + len(self.removed) + len(self.returned)

    @property
    def changed(self) -> bool:
        return self.changes > 0


class SyncEngine:
    """Revisa suscripciones y deja las novedades como sugerencias."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        api: Any,
        *,
        config: Config | None = None,
        resolver_factory: Callable[[bool], Resolver] | None = None,
        now: Callable[[], datetime] = utcnow,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        rng: Callable[[float, float], float] = random.uniform,
    ) -> None:
        self.conn = conn
        self.api = api
        self.config = config or Config()
        self.sources = SourceRepository(conn)
        self.tracks = TrackRepository(conn)
        self.links = SourceTrackRepository(conn)
        self.suggestions = SuggestionRepository(conn)
        self._resolver_factory = resolver_factory
        self._now = now
        self._clock = clock
        self._sleep = sleep
        self._rng = rng
        self._done: list[Track] | None = None

    # ------------------------------------------------------------------ API
    def check_all(
        self, *, sources: Sequence[Source] | None = None, dry_run: bool = False
    ) -> list[SyncResult]:
        """Revisa las fuentes en serie, con pausas, sin que una tumbe a las demás."""
        targets = list(sources) if sources is not None else self.sources.list_subscribed()
        results: list[SyncResult] = []
        for index, source in enumerate(targets):
            if index:
                self._pause_between(last_error=results[-1].error if results else None)
            result = self.check(source, dry_run=dry_run)
            results.append(result)
        return results

    def check(self, source: Source, *, dry_run: bool = False) -> SyncResult:
        """Revisa una fuente y (salvo `dry_run`) aplica los cambios de forma atómica."""
        started = self._clock()
        result = SyncResult(source=source)
        if source.id is None:
            return self._abort(result, started, "la fuente no está guardada en la base de datos")

        try:
            listing = self._listing(source)
        except (NetworkError, ResolveError) as exc:
            return self._abort(result, started, f"no se pudo consultar la lista: {exc}")

        result.total = len(listing.tracks)
        if not listing.tracks:
            return self._abort(result, started, "la lista llegó vacía; no se toca nada")
        if listing.incomplete:
            expected = listing.stats.expected
            return self._abort(
                result,
                started,
                f"resolución incompleta: {len(listing.tracks)} de {expected} pistas",
            )

        known = self.links.snapshot(source.id)
        current = [track.video_id for track in listing.tracks]
        current_set = set(current)
        present_known = {video_id for video_id, removed in known.items() if removed is None}
        gone_ids = sorted(present_known - current_set)

        if (
            len(present_known) >= MIN_TRACKS_FOR_DROP_PROTECTION
            and len(gone_ids) > len(present_known) * DROP_THRESHOLD
        ):
            return self._abort(
                result,
                started,
                f"caída masiva: {len(gone_ids)} de {len(present_known)} pistas conocidas "
                "ya no aparecen; se interpreta como respuesta rota",
            )

        new_tracks = [track for track in listing.tracks if track.video_id not in known]
        returned = [track for track in listing.tracks if known.get(track.video_id) is not None]

        fresh: list[Track] = []
        for track in new_tracks:
            stored = self.tracks.get(track.video_id)
            if stored is None:
                fresh.append(track)
            elif stored.status is TrackStatus.DONE:
                result.library.append(track)
            else:
                result.queued.append(track)

        if fresh:
            self._enrich(fresh)
            result.suggested = [self._classify(track) for track in fresh]

        stored_removed = (self.tracks.get(video_id) for video_id in gone_ids)
        result.removed = [track for track in stored_removed if track is not None]
        result.returned = returned

        if not dry_run:
            self._persist(source, listing, known, gone_ids, result)

        result.elapsed_s = round(self._clock() - started, 3)
        log.info(
            "sync %s: %d pistas · %d sugeridas · %d biblioteca · %d en cola · "
            "%d desaparecidas · %d devueltas (%.1f s)",
            source.title or source.url,
            result.total,
            len(result.suggested),
            len(result.library),
            len(result.queued),
            len(result.removed),
            len(result.returned),
            result.elapsed_s,
        )
        return result

    # ------------------------------------------------------------- interno
    def _resolver(self, *, enrich: bool) -> Resolver:
        if self._resolver_factory is not None:
            return self._resolver_factory(enrich)
        return Resolver(self.api, config=self.config, enrich=enrich)

    def _listing(self, source: Source) -> ResolveResult:
        """Consulta la lista **sin enriquecer** (ruta rápida)."""
        if not source.url:
            raise ResolveError("la fuente no tiene URL")
        return self._resolver(enrich=False).resolve(parse_url(source.url))

    def _enrich(self, tracks: Iterable[Track]) -> None:
        self._resolver(enrich=True).enrich_many(list(tracks))

    def _done_tracks(self) -> list[Track]:
        if self._done is None:
            self._done = self.tracks.list_by_status(TrackStatus.DONE)
        return self._done

    def _classify(self, track: Track) -> SuggestedTrack:
        duplicate = self._find_duplicate(track)
        if duplicate is not None:
            return SuggestedTrack(
                track,
                SuggestionKind.DUPLICATE,
                f"posible duplicado de {duplicate.artist or '?'} — {duplicate.title} "
                f"({duplicate.video_id})",
            )
        return SuggestedTrack(track, SuggestionKind.NEW, None)

    def _find_duplicate(self, track: Track) -> Track | None:
        duration = track.duration_s
        if duration is None:
            return None
        for done in self._done_tracks():
            if done.video_id == track.video_id:
                continue
            other = done.measured_duration_s or done.duration_s
            if looks_like_same_song(
                title_a=track.title,
                title_b=done.title,
                duration_a=duration,
                duration_b=other,
                tolerance_s=DUPLICATE_TOLERANCE_S,
            ):
                return done
        return None

    def _persist(
        self,
        source: Source,
        listing: ResolveResult,
        known: dict[str, datetime | None],
        gone_ids: list[str],
        result: SyncResult,
    ) -> None:
        """Aplica los cambios en una sola transacción; nunca borra pistas."""
        moment = self._now()
        added = 0
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            for position, track in enumerate(listing.tracks, start=1):
                if track.video_id not in known:
                    self.tracks.upsert_metadata(replace(track, updated_at=moment))
                self.links.upsert_seen(
                    source.id or 0, track.video_id, position=position, when=moment
                )
            if gone_ids:
                self.links.mark_removed(source.id or 0, gone_ids, when=moment)
            for suggestion in result.suggested:
                if self.suggestions.add(
                    source.id or 0,
                    suggestion.track.video_id,
                    kind=suggestion.kind,
                    note=suggestion.note,
                    when=moment,
                ):
                    added += 1
            self.sources.update_check(
                source.id or 0,
                when=moment,
                track_count=len(listing.tracks),
                error=None,
                changed=bool(result.suggested or gone_ids or result.returned),
            )
        except Exception:
            self.conn.execute("ROLLBACK")
            raise
        self.conn.execute("COMMIT")
        result.suggestions_added = added

    def _abort(self, result: SyncResult, started: float, message: str) -> SyncResult:
        """Anomalía: no se toca nada y queda registrada en la fuente."""
        result.aborted = True
        result.error = message
        result.anomalies.append(message)
        result.elapsed_s = round(self._clock() - started, 3)
        log.error("sync %s abortado: %s", result.source.title or result.source.url, message)
        if result.source.id is not None:
            self.sources.update_check(result.source.id, when=self._now(), error=message)
        return result

    def _pause_between(self, *, last_error: str | None) -> None:
        low = float(self.config.pause_min_s)
        high = float(self.config.pause_max_s)
        delay = self._rng(low, high) if high > low else low
        delay += PAUSE_BETWEEN_SOURCES_S
        if last_error and is_rate_limit_error(last_error):
            delay += RATE_LIMIT_EXTRA_PAUSE_S
        if delay > 0:
            self._sleep(delay)


__all__ = [
    "DROP_THRESHOLD",
    "MIN_TRACKS_FOR_DROP_PROTECTION",
    "SuggestedTrack",
    "SyncEngine",
    "SyncResult",
]
