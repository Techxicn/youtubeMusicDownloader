"""Correspondencia entre versiones de una misma canción (videoclip → audio oficial).

Reglas (ver `docs/fase5_hallazgos.md`):

* El título se compara **normalizado**: sin mayúsculas, sin acentos, sin
  paréntesis de colaboración (`(feat. …)`, `(with …)`, `(prod. …)`) y sin
  puntuación.
* La duración debe coincidir con tolerancia (por defecto ±3 s); si falta en
  cualquiera de los dos lados, el candidato se descarta: sustituir a ciegas
  empeora la calidad.
* Si ambas partes conocen el álbum, deben coincidir (también normalizado).
* Si ambas partes listan artistas, debe haber al menos uno en común.
* **Solo se sustituye cuando hay un único candidato.** Con dos o más
  coincidencias se deja el original y se informa del motivo.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

from ytm_dl.models import Track

COUNTERPART_TOLERANCE_S: Final = 3
_ATV: Final = "ATV"

_COLLAB = re.compile(r"\((?:feat|ft\.?|featuring|with|prod\.?|con)\b[^)]*\)", re.IGNORECASE)
_BRACKETS = re.compile(r"\[[^\]]*\]")
_NON_WORD = re.compile(r"[^\w\s]", re.UNICODE)
_SPACES = re.compile(r"\s+")


def normalize_text(value: Any) -> str:
    """Minúsculas, sin acentos, sin colaboraciones entre paréntesis y sin puntuación."""
    if value is None:
        return ""
    text = unicodedata.normalize("NFKD", str(value))
    text = "".join(char for char in text if not unicodedata.combining(char))
    text = text.lower()
    text = _COLLAB.sub(" ", text)
    text = _BRACKETS.sub(" ", text)
    text = _NON_WORD.sub(" ", text)
    return _SPACES.sub(" ", text).strip()


def _split_names(value: Any) -> list[str]:
    """Nombres de artista normalizados, aceptando `"A, B"` o `[{"name": …}]`."""
    if isinstance(value, str):
        raw = value.split(",")
    elif isinstance(value, Iterable):
        raw = [
            item.get("name") if isinstance(item, Mapping) else str(item)
            for item in value
            if item is not None
        ]
    else:
        raw = []
    names = [normalize_text(item) for item in raw]
    return [name for name in names if name]


def _video_type(value: Any) -> str:
    text = str(value or "").strip().upper()
    return text.rsplit("_", 1)[-1] if text else ""


def _candidate_album(candidate: Mapping[str, Any]) -> str:
    album = candidate.get("album")
    if isinstance(album, Mapping):
        return normalize_text(album.get("name"))
    return normalize_text(album)


def _candidate_duration(candidate: Mapping[str, Any]) -> int | None:
    for key in ("duration_seconds", "length", "duration"):
        value = candidate.get(key)
        if isinstance(value, bool) or value is None:
            continue
        if isinstance(value, (int, float)) and value > 0:
            return int(value)
    return None


@dataclass(frozen=True)
class CounterpartMatch:
    """Resultado de buscar la versión ATV de una pista."""

    video_id: str | None
    reason: str
    candidates: int = 0

    @property
    def found(self) -> bool:
        return self.video_id is not None


def find_atv_counterpart(
    track: Track,
    candidates: Sequence[Mapping[str, Any]],
    *,
    tolerance_s: int = COUNTERPART_TOLERANCE_S,
) -> CounterpartMatch:
    """Elige el ATV que corresponde a `track` entre los resultados de búsqueda."""
    if not candidates:
        return CounterpartMatch(None, "sin candidatos", 0)

    track_title = normalize_text(track.title)
    track_artists = set(_split_names(track.artist))
    track_album = normalize_text(track.album)

    matches: list[str] = []
    discarded = 0
    for candidate in candidates:
        if not isinstance(candidate, Mapping):
            continue
        video_id = candidate.get("videoId")
        if not video_id or video_id == track.video_id:
            continue
        if _video_type(candidate.get("videoType")) != _ATV:
            continue
        if normalize_text(candidate.get("title")) != track_title:
            continue

        duration = _candidate_duration(candidate)
        if track.duration_s and duration is None:
            discarded += 1
            continue
        if (
            track.duration_s
            and duration is not None
            and abs(track.duration_s - duration) > tolerance_s
        ):
            discarded += 1
            continue

        album = _candidate_album(candidate)
        if track_album and album and album != track_album:
            discarded += 1
            continue

        candidate_artists = set(_split_names(candidate.get("artists")))
        if track_artists and candidate_artists and not (track_artists & candidate_artists):
            discarded += 1
            continue

        matches.append(str(video_id))

    if not matches:
        reason = "sin coincidencias" if not discarded else f"{discarded} candidatas descartadas"
        return CounterpartMatch(None, reason, 0)
    if len(matches) > 1:
        return CounterpartMatch(None, f"ambiguo: {len(matches)} candidatos ATV", len(matches))
    return CounterpartMatch(matches[0], "coincidencia por título, duración y álbum", 1)


def looks_like_same_song(
    *,
    title_a: str,
    title_b: str,
    duration_a: int | None,
    duration_b: int | None,
    tolerance_s: int = 2,
) -> bool:
    """¿Son la misma canción con otro `video_id`? (avisos de posible duplicado)."""
    if normalize_text(title_a) != normalize_text(title_b):
        return False
    if duration_a is None or duration_b is None:
        return False
    return abs(duration_a - duration_b) <= tolerance_s


__all__ = [
    "COUNTERPART_TOLERANCE_S",
    "CounterpartMatch",
    "find_atv_counterpart",
    "looks_like_same_song",
    "normalize_text",
]
