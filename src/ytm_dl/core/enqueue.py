"""Encolar solo las pistas elegidas de una resolución (vista previa de la GUI).

Reglas:

* Las pistas **desmarcadas** no se encolan. Si la lista se suscribe, quedan
  «conocidas» (`source_tracks` + `wanted = 0`): no son novedades ni se descargan.
* Si no se suscribe, la fuente se guarda solo con las pistas elegidas.
* Una pista ya descargada no se vuelve a encolar (requiere `--force` explícito).
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, replace
from datetime import datetime

from ytm_dl.config import Config
from ytm_dl.core.jobs import persist_job_options, resolve_job_options
from ytm_dl.core.resolver import ResolveResult
from ytm_dl.core.subscriptions import (
    SubscriptionOptions,
    external_id,
    subscribe,
)
from ytm_dl.core.urls import ParsedUrl
from ytm_dl.db.repositories import (
    SourceRepository,
    SourceTrackRepository,
    TrackRepository,
)
from ytm_dl.models import Source, TrackStatus, utcnow


@dataclass(frozen=True)
class EnqueueSummary:
    """Resultado de encolar una selección."""

    source_id: int
    queued: int
    skipped_done: int
    known: int
    subscribed: bool


def enqueue_selection(
    conn: sqlite3.Connection,
    parsed: ParsedUrl,
    result: ResolveResult,
    selected_ids: list[str] | set[str] | tuple[str, ...],
    *,
    config: Config,
    subscribe_to: bool = False,
    options: SubscriptionOptions | None = None,
    when: datetime | None = None,
) -> EnqueueSummary:
    """Guarda la fuente/pistas y deja en cola únicamente las seleccionadas."""
    moment = when or utcnow()
    selected = set(selected_ids)
    chosen = [track for track in result.tracks if track.video_id in selected]
    if not chosen:
        raise ValueError("no hay ninguna pista seleccionada")

    tracks = TrackRepository(conn)
    links = SourceTrackRepository(conn)
    sources = SourceRepository(conn)

    if subscribe_to:
        summary = subscribe(conn, parsed, result, options=options, when=moment)
        source_id = summary.source_id
        # Todo queda conocido; lo desmarcado no debe descargarse nunca.
        tracks.set_wanted(
            [track.video_id for track in result.tracks if track.video_id not in selected],
            wanted=False,
            when=moment,
        )
        tracks.set_wanted([track.video_id for track in chosen], wanted=True, when=moment)
    else:
        stored = sources.upsert(
            Source(
                url=result.source_url,
                type=result.source_type,
                title=result.title,
                external_id=external_id(parsed),
                created_at=moment,
                updated_at=moment,
            )
        )
        source_id = stored.id or 0
        for position, track in enumerate(result.tracks, start=1):
            if track.video_id not in selected:
                continue
            tracks.upsert_metadata(replace(track, updated_at=moment))
            links.upsert_seen(source_id, track.video_id, position=position, when=moment)

    # Resolver y persistir las opciones de **cada** pista al encolar: así una
    # interrupción o un reinicio no pierden la carpeta/formato elegidos.
    overrides = {
        "dest": options.target_dir if options else None,
        "audio_format": options.format if options else None,
        "template": options.template if options else None,
        "playlist_folder": options.playlist_folder if options else None,
        "playlist_numbering": options.playlist_numbering if options else None,
    }
    for track in chosen:
        resolved = resolve_job_options(conn, track, config, **overrides)
        persist_job_options(conn, [track.video_id], resolved, when=moment)

    queued = 0
    skipped_done = 0
    for track in chosen:
        stored_track = tracks.get(track.video_id)
        if stored_track is not None and stored_track.status is TrackStatus.DONE:
            skipped_done += 1
            continue
        tracks.requeue(track.video_id, reset_attempts=True, when=moment)
        queued += 1

    return EnqueueSummary(
        source_id=source_id,
        queued=queued,
        skipped_done=skipped_done,
        known=max(0, len(result.tracks) - len(chosen)),
        subscribed=subscribe_to,
    )


__all__ = ["EnqueueSummary", "enqueue_selection"]
