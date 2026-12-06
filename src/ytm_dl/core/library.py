"""Auditoría de la biblioteca y mejora de descargas no oficiales.

La fase 5 demostró que bajar el audio de un videoclip (OMV) o de un vídeo de
usuario (UGC) puede ser otra versión de la canción. Este módulo revisa lo ya
descargado y propone re-descargar solo lo que tiene un ATV único identificable
con las mismas reglas estrictas (`core.matching`).
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Final

from ytm_dl.core.errors import NetworkError
from ytm_dl.core.matching import find_atv_counterpart
from ytm_dl.db.repositories import TrackRepository
from ytm_dl.logging_setup import get_logger
from ytm_dl.models import Track, TrackStatus, utcnow

log = get_logger("core.library")

#: Tipos de vídeo que pueden no ser el audio oficial.
SUSPECT_TYPES: Final = ("OMV", "UGC")
SEARCH_LIMIT: Final = 10


@dataclass(frozen=True)
class SourceBreakdown:
    """Conteo de pistas `done` de una fuente según el tipo de vídeo."""

    source_id: int
    source_type: str
    title: str
    video_type: str
    total: int


@dataclass
class LibraryAudit:
    """Foto del estado de la biblioteca (sin red)."""

    total_done: int = 0
    by_type: dict[str, int] = field(default_factory=dict)
    by_source: list[SourceBreakdown] = field(default_factory=list)
    suspects: list[Track] = field(default_factory=list)
    already_upgraded: int = 0


@dataclass(frozen=True)
class UpgradeCandidate:
    """Pista que se puede mejorar y el ATV encontrado."""

    track: Track
    atv_id: str
    reason: str


@dataclass(frozen=True)
class UpgradeSkip:
    """Pista que no se puede mejorar, con el motivo."""

    track: Track
    reason: str


@dataclass
class UpgradeReport:
    """Resultado de buscar mejoras (solo lectura hasta aplicarlas)."""

    candidates: list[UpgradeCandidate] = field(default_factory=list)
    skipped: list[UpgradeSkip] = field(default_factory=list)
    searches: int = 0
    failures: int = 0


def audit_library(conn: sqlite3.Connection) -> LibraryAudit:
    """Recorre la biblioteca y separa las pistas que podrían ser no oficiales."""
    tracks = TrackRepository(conn)
    done = tracks.list_by_status(TrackStatus.DONE)
    audit = LibraryAudit(total_done=len(done))
    for track in done:
        kind = (track.video_type or "ATV").upper()
        audit.by_type[kind] = audit.by_type.get(kind, 0) + 1
        if kind not in SUSPECT_TYPES:
            continue
        if track.downloaded_video_id and track.downloaded_video_id != track.video_id:
            audit.already_upgraded += 1
            continue
        audit.suspects.append(track)

    rows = conn.execute(
        """
        SELECT s.id AS source_id, s.type AS source_type, s.title AS title,
               COALESCE(t.video_type, 'ATV') AS video_type, COUNT(*) AS total
        FROM tracks AS t
        JOIN source_tracks AS st ON st.video_id = t.video_id
        JOIN sources AS s ON s.id = st.source_id
        WHERE t.status = ?
        GROUP BY s.id, t.video_type
        ORDER BY s.id, t.video_type
        """,
        (TrackStatus.DONE.value,),
    ).fetchall()
    audit.by_source = [
        SourceBreakdown(
            source_id=int(row["source_id"]),
            source_type=str(row["source_type"]),
            title=row["title"] or "(sin título)",
            video_type=str(row["video_type"]),
            total=int(row["total"]),
        )
        for row in rows
    ]
    return audit


def find_upgrades(
    conn: sqlite3.Connection,
    api: Any,
    *,
    tracks: Sequence[Track] | None = None,
    pause: Callable[[], None] | None = None,
    progress: Callable[[int, int], None] | None = None,
    cancel_event: Any | None = None,
) -> UpgradeReport:
    """Busca el ATV de cada pista sospechosa (una búsqueda por pista)."""
    report = UpgradeReport()
    targets = list(tracks) if tracks is not None else audit_library(conn).suspects
    total = len(targets)

    for index, track in enumerate(targets, start=1):
        if cancel_event is not None and cancel_event.is_set():
            break
        if not hasattr(api, "search_songs"):
            report.skipped.append(UpgradeSkip(track, "el cliente no permite buscar"))
            continue
        query = " ".join(part for part in (track.title, track.artist) if part)
        report.searches += 1
        try:
            candidates = api.search_songs(query=query, limit=SEARCH_LIMIT)
        except NetworkError as exc:
            report.failures += 1
            report.skipped.append(UpgradeSkip(track, f"fallo de búsqueda: {exc}"))
        else:
            match = find_atv_counterpart(track, candidates or [])
            if match.found and match.video_id:
                report.candidates.append(UpgradeCandidate(track, match.video_id, match.reason))
            else:
                report.skipped.append(UpgradeSkip(track, match.reason))
        if pause is not None:
            pause()
        if progress is not None:
            progress(index, total)

    return report


def apply_upgrades(
    conn: sqlite3.Connection,
    candidates: Iterable[UpgradeCandidate],
    *,
    when: datetime | None = None,
) -> list[str]:
    """Guarda la contraparte y devuelve las pistas a `pending` para re-descargar."""
    moment = when or utcnow()
    repo = TrackRepository(conn)
    requeued: list[str] = []
    for candidate in candidates:
        conn.execute(
            "UPDATE tracks SET counterpart_video_id = ?, updated_at = ? WHERE video_id = ?",
            (candidate.atv_id, moment.strftime("%Y-%m-%dT%H:%M:%SZ"), candidate.track.video_id),
        )
        repo.requeue(candidate.track.video_id, reset_attempts=True, when=moment)
        requeued.append(candidate.track.video_id)
        log.info(
            "Mejora preparada: %s (%s) → ATV %s",
            candidate.track.video_id,
            candidate.track.title,
            candidate.atv_id,
        )
    return requeued


__all__ = [
    "SUSPECT_TYPES",
    "LibraryAudit",
    "SourceBreakdown",
    "UpgradeCandidate",
    "UpgradeReport",
    "UpgradeSkip",
    "apply_upgrades",
    "audit_library",
    "find_upgrades",
]
