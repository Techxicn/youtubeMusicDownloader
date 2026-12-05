"""Rutas y nombres de archivo finales a partir de la plantilla de `Config`.

Reglas (fase 3):

* `{album_artist}` cae a `{artist}` cuando no existe (carátulas de álbum).
* Sin `album` → carpeta `Sencillos`; sin `year` → se omite ` (año)`; sin
  `track_number` → se omite el prefijo `NN - `.
* Cada segmento se sanea: separadores y caracteres de control fuera, espacios y
  puntos en los extremos fuera, nombres reservados (`""`, `.`, `..`) sustituidos
  y **255 bytes UTF-8** como máximo, recortando siempre en frontera de carácter.
* Nunca se sobrescribe otro archivo: si la ruta está ocupada por una pista
  distinta se añade ` [video_id]` y, si hiciera falta, ` (2)`, ` (3)`…
"""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path, PurePosixPath
from typing import Any, Final

from ytm_dl.config import Config
from ytm_dl.models import Track

MAX_SEGMENT_BYTES: Final = 255
ALBUM_FALLBACK: Final = "Sencillos"
ARTIST_FALLBACK: Final = "Artista desconocido"
UNKNOWN_SEGMENT: Final = "_"

_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")
_PATH_SEPARATORS = re.compile(r"[/\\]")
_EMPTY_BRACKETS = re.compile(r"\s*[(\[]\s*[)\]]")
_MULTI_SPACE = re.compile(r"\s{2,}")
_EDGE_JUNK = " -–—.,·|;"
_ALBUM_FIELD = re.compile(r"\{album(?![_A-Za-z])")


class _EmptyField:
    """Placeholder que se formatea como cadena vacía para cualquier `spec`."""

    __slots__ = ()

    def __format__(self, format_spec: str) -> str:
        return ""

    def __str__(self) -> str:
        return ""


EMPTY: Final = _EmptyField()


def _values(track: Track) -> dict[str, Any]:
    artist = (track.artist or "").strip()
    album_artist = (track.album_artist or "").strip() or artist
    return {
        "artist": artist or EMPTY,
        "album_artist": album_artist or EMPTY,
        "album": (track.album or "").strip() or EMPTY,
        "year": track.year if track.year else EMPTY,
        "track": track.track_number if track.track_number else EMPTY,
        "title": (track.title or "").strip() or EMPTY,
        "video_id": track.video_id,
    }


def truncate_segment(value: str, limit: int = MAX_SEGMENT_BYTES) -> str:
    """Recorta a `limit` bytes UTF-8 sin partir un carácter por la mitad."""
    encoded = value.encode("utf-8")
    if len(encoded) <= limit:
        return value
    return encoded[:limit].decode("utf-8", errors="ignore")


def sanitize_segment(value: str) -> str:
    """Limpia un segmento de ruta conservando acentos, CJK y emoji."""
    cleaned = _CONTROL_CHARS.sub("", value)
    cleaned = _PATH_SEPARATORS.sub("-", cleaned)
    cleaned = _EMPTY_BRACKETS.sub("", cleaned)
    cleaned = _MULTI_SPACE.sub(" ", cleaned)
    cleaned = cleaned.strip().strip(_EDGE_JUNK).strip()
    if cleaned in {"", ".", ".."}:
        return UNKNOWN_SEGMENT
    return truncate_segment(cleaned)


def _render_segment(pattern: str, values: dict[str, Any]) -> str:
    try:
        rendered = pattern.format_map(values)
    except (KeyError, IndexError, ValueError):
        # No debería ocurrir: `Config` valida los campos de la plantilla.
        return ""
    return sanitize_segment(rendered)


def render_relative(track: Track, template: str) -> PurePosixPath:
    """Renderiza la plantilla y devuelve una ruta relativa ya saneada."""
    values = _values(track)
    segments: list[str] = []
    for pattern in template.split("/"):
        if not pattern:
            continue
        # Sin álbum el segmento entero pasa a «Sencillos» (aunque haya año):
        # «(2021)» como carpeta no significa nada para el usuario.
        if _ALBUM_FIELD.search(pattern) and not (track.album or "").strip():
            segments.append(ALBUM_FALLBACK)
            continue
        rendered = _render_segment(pattern, values)
        if rendered == UNKNOWN_SEGMENT and "{" in pattern:
            # `{album_artist` contiene `{album`, así que el orden importa.
            if "{album_artist" in pattern or "{artist" in pattern:
                rendered = ARTIST_FALLBACK
            elif "{album" in pattern:
                rendered = ALBUM_FALLBACK
            elif "{title" in pattern:
                return PurePosixPath(*segments) / f"{track.video_id}-sin-titulo"
            else:
                continue
        segments.append(rendered)

    if not segments:
        raise ValueError(f"la plantilla {template!r} no produce ninguna ruta para {track.video_id}")
    return PurePosixPath(*segments)


def build_path(
    track: Track, config: Config, *, music_dir: Path | None = None, extension: str = ".opus"
) -> Path:
    """Ruta absoluta final (sin resolver colisiones), con su extensión de audio."""
    base = Path(music_dir) if music_dir is not None else config.music_dir
    relative = render_relative(track, config.filename_template)
    if extension:
        relative = relative.parent / f"{relative.name}{extension}"
    return base / Path(relative)


def with_suffix_before_extension(path: Path, suffix: str) -> Path:
    """`a/b/c.opus` + ` [id]` → `a/b/c [id].opus`."""
    return path.with_name(f"{path.stem}{suffix}{path.suffix}")


def unique_path(base: Path, video_id: str, *, taken: Callable[[Path], bool]) -> Path:
    """Ruta libre: la base, luego ` [video_id]`, luego ` [video_id] (2)`, …"""
    if not taken(base):
        return base

    candidate = with_suffix_before_extension(base, f" [{video_id}]")
    if not taken(candidate):
        return candidate

    for counter in range(2, 100):
        numbered = with_suffix_before_extension(base, f" [{video_id}] ({counter})")
        if not taken(numbered):
            return numbered
    raise ValueError(f"no hay ruta libre para {video_id} en {base.parent}")


__all__ = [
    "ALBUM_FALLBACK",
    "ARTIST_FALLBACK",
    "MAX_SEGMENT_BYTES",
    "build_path",
    "render_relative",
    "sanitize_segment",
    "truncate_segment",
    "unique_path",
]
