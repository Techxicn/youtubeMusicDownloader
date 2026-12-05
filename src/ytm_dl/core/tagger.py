"""Etiquetado con `mutagen`: Opus (Ogg) y M4A (MP4).

* Opus: `TITLE`, `ARTIST`, `ALBUM`, `ALBUMARTIST`, `DATE`, `TRACKNUMBER` y la
  portada como `METADATA_BLOCK_PICTURE` (bloque FLAC tipo 3, base64).
* M4A: `©nam`, `©ART`, `©alb`, `aART`, `©day`, `trkn` y `covr`.
* Nunca se escriben campos vacíos y, tras guardar, se relee el archivo para
  verificar etiquetas y portada.
"""

from __future__ import annotations

import base64
import io
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from mutagen.flac import Picture
from mutagen.mp4 import MP4, MP4Cover
from mutagen.oggopus import OggOpus

from ytm_dl.core.errors import TaggerError
from ytm_dl.logging_setup import get_logger
from ytm_dl.models import Track

log = get_logger("core.tagger")

OGG_SUFFIXES: Final = {".opus", ".ogg"}
MP4_SUFFIXES: Final = {".m4a", ".mp4", ".m4b"}
PICTURE_TYPE_FRONT_COVER: Final = 3

#: claves canónicas → etiqueta en cada formato
_FIELD_MAP: Final = {
    "title": {"ogg": "TITLE", "mp4": "\xa9nam"},
    "artist": {"ogg": "ARTIST", "mp4": "\xa9ART"},
    "album": {"ogg": "ALBUM", "mp4": "\xa9alb"},
    "album_artist": {"ogg": "ALBUMARTIST", "mp4": "aART"},
    "year": {"ogg": "DATE", "mp4": "\xa9day"},
}


@dataclass(frozen=True)
class TagResult:
    """Lo que quedó realmente escrito en el archivo."""

    path: Path
    container: str
    fields: dict[str, str]
    track_number: int | None
    has_cover: bool
    cover_bytes: int


def _picture_block(jpeg: bytes, *, width: int, height: int) -> str:
    picture = Picture()
    picture.type = PICTURE_TYPE_FRONT_COVER
    picture.mime = "image/jpeg"
    picture.desc = "Cover"
    picture.data = jpeg
    picture.width = width
    picture.height = height
    picture.depth = 24
    return base64.b64encode(picture.write()).decode("ascii")


def _jpeg_size(jpeg: bytes) -> tuple[int, int]:
    from PIL import Image

    with Image.open(io.BytesIO(jpeg)) as image:
        return image.size


def _desired_fields(track: Track) -> dict[str, str]:
    values = {
        "title": track.title,
        "artist": track.artist,
        "album": track.album,
        "album_artist": track.album_artist,
        "year": str(track.year) if track.year else None,
    }
    return {key: value.strip() for key, value in values.items() if value and value.strip()}


def _container_for(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix in OGG_SUFFIXES:
        return "ogg"
    if suffix in MP4_SUFFIXES:
        return "mp4"
    raise TaggerError(f"contenedor no soportado para etiquetar: {path.name}")


def tag_file(path: Path, track: Track, *, cover: bytes | None = None) -> TagResult:
    """Escribe etiquetas y portada y verifica el resultado releyendo el archivo."""
    target = Path(path)
    if not target.exists():
        raise TaggerError(f"no existe el archivo a etiquetar: {target}")

    container = _container_for(target)
    fields = _desired_fields(track)
    if not fields.get("title"):
        raise TaggerError("no se puede etiquetar una pista sin título")

    try:
        if container == "ogg":
            _write_ogg(target, fields, track, cover)
        else:
            _write_mp4(target, fields, track, cover)
    except TaggerError:
        raise
    except Exception as exc:  # mutagen lanza tipos propios y genéricos
        raise TaggerError(f"no se pudieron escribir las etiquetas en {target.name}: {exc}") from exc

    read_fields, has_cover = read_tags(target)
    mismatched = {key: value for key, value in fields.items() if read_fields.get(key) != value}
    if mismatched:
        raise TaggerError(
            f"las etiquetas no se leyeron igual después de escribir: {sorted(mismatched)}"
        )
    if track.track_number is not None and read_fields.get("track_number") != str(
        track.track_number
    ):
        raise TaggerError("el número de pista no quedó escrito")
    if cover is not None and not has_cover:
        raise TaggerError("la portada no quedó incrustada")

    log.debug("Etiquetas verificadas en %s (%d campos)", target.name, len(fields))
    return TagResult(
        path=target,
        container=container,
        fields=read_fields,
        track_number=track.track_number,
        has_cover=has_cover,
        cover_bytes=len(cover) if cover else 0,
    )


def _write_ogg(path: Path, fields: dict[str, str], track: Track, cover: bytes | None) -> None:
    audio = OggOpus(str(path))
    for key, value in fields.items():
        audio[_FIELD_MAP[key]["ogg"]] = [value]
    if track.track_number:
        audio["TRACKNUMBER"] = [str(track.track_number)]
    if cover is not None:
        width, height = _jpeg_size(cover)
        audio["METADATA_BLOCK_PICTURE"] = [_picture_block(cover, width=width, height=height)]
    audio.save()


def _write_mp4(path: Path, fields: dict[str, str], track: Track, cover: bytes | None) -> None:
    audio = MP4(str(path))
    for key, value in fields.items():
        audio[_FIELD_MAP[key]["mp4"]] = [value]
    if track.track_number:
        audio["trkn"] = [(track.track_number, 0)]
    if cover is not None:
        audio["covr"] = [MP4Cover(cover, imageformat=MP4Cover.FORMAT_JPEG)]
    audio.save()


def read_tags(path: Path) -> tuple[dict[str, str], bool]:
    """Lee las etiquetas con nuestras claves canónicas y si hay portada."""
    target = Path(path)
    container = _container_for(target)
    result: dict[str, str] = {}

    if container == "ogg":
        audio: Any = OggOpus(str(target))
        for key, names in _FIELD_MAP.items():
            value = audio.get(names["ogg"])
            if value:
                result[key] = str(value[0])
        track_numbers = audio.get("TRACKNUMBER")
        if track_numbers:
            result["track_number"] = str(track_numbers[0]).split("/")[0]
        has_cover = bool(audio.get("METADATA_BLOCK_PICTURE"))
    else:
        audio = MP4(str(target))
        for key, names in _FIELD_MAP.items():
            value = audio.get(names["mp4"])
            if value:
                result[key] = str(value[0])
        tracks = audio.get("trkn")
        if tracks:
            result["track_number"] = str(tracks[0][0])
        has_cover = bool(audio.get("covr"))

    return result, has_cover


def read_cover(path: Path) -> bytes | None:
    """Devuelve el JPEG incrustado (para verificar que es el mismo)."""
    target = Path(path)
    container = _container_for(target)
    if container == "ogg":
        blocks = OggOpus(str(target)).get("METADATA_BLOCK_PICTURE")
        if not blocks:
            return None
        return Picture(base64.b64decode(blocks[0])).data
    covers = MP4(str(target)).get("covr")
    if not covers:
        return None
    return bytes(covers[0])


__all__ = ["TagResult", "read_cover", "read_tags", "tag_file"]
