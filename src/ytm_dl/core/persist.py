"""Persistencia idempotente de una resolución (`resolve --save`).

Reglas:

* La clave de la fuente es la URL canónica de `parse_url`.
* La clave de una pista es su `video_id`; nunca el nombre del archivo.
* Al repetir la operación se actualizan los metadatos, pero **nunca** el
  `status`/`file_path`/`error_msg`/`attempts` de una pista ya existente.
* Todo ocurre en una sola transacción: o se guarda la lista completa o nada.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, replace
from datetime import datetime

from ytm_dl.core.resolver import ResolveResult
from ytm_dl.db.repositories import SourceRepository, TrackRepository
from ytm_dl.models import Source, TrackStatus, utcnow


@dataclass(frozen=True)
class SaveSummary:
    """Resultado de guardar una resolución."""

    source_id: int
    inserted: int
    updated: int
    done_untouched: int
    linked: int

    @property
    def total(self) -> int:
        return self.inserted + self.updated


def save_resolution(
    conn: sqlite3.Connection, result: ResolveResult, *, now: datetime | None = None
) -> SaveSummary:
    """Guarda/actualiza la fuente, sus pistas y los vínculos con posición."""
    moment = now or utcnow()
    sources = SourceRepository(conn)
    tracks = TrackRepository(conn)

    inserted = updated = done_untouched = linked = 0
    conn.execute("BEGIN IMMEDIATE")
    try:
        stored_source = sources.upsert(
            Source(
                url=result.source_url,
                type=result.source_type,
                title=result.title,
                created_at=moment,
                updated_at=moment,
            )
        )
        source_id = stored_source.id or 0

        for position, track in enumerate(result.tracks, start=1):
            existing = tracks.get(track.video_id)
            if existing is None:
                tracks.insert(
                    replace(
                        track,
                        status=TrackStatus.PENDING,
                        file_path=None,
                        error_msg=None,
                        attempts=0,
                        created_at=moment,
                        updated_at=moment,
                    )
                )
                inserted += 1
            else:
                tracks.upsert_metadata(replace(track, updated_at=moment))
                updated += 1
                if existing.status is TrackStatus.DONE:
                    done_untouched += 1
            sources.link_track(source_id, track.video_id, position)
            linked += 1
    except Exception:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")

    return SaveSummary(
        source_id=source_id,
        inserted=inserted,
        updated=updated,
        done_untouched=done_untouched,
        linked=linked,
    )


__all__ = ["SaveSummary", "save_resolution"]
