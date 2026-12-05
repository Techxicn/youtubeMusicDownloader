"""Análisis de enlaces de YouTube / YouTube Music (función pura, sin red).

Clasifica el enlace en `track | album | playlist | radio`, extrae los
identificadores y devuelve una **URL canónica**: siempre sobre
`music.youtube.com`, sin parámetros de rastreo y con una sola forma por tipo.
Esa URL canónica es la clave única de `sources.url`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final
from urllib.parse import parse_qs, urlencode, urlsplit

from ytm_dl.core.errors import UnsupportedUrlError
from ytm_dl.models import SourceType

CANONICAL_HOST: Final = "music.youtube.com"
ACCEPTED_HOSTS: Final = frozenset(
    {
        "music.youtube.com",
        "www.youtube.com",
        "youtube.com",
        "m.youtube.com",
        "youtu.be",
        "www.youtu.be",
    }
)
RADIO_PREFIX: Final = "RD"
ALBUM_PLAYLIST_PREFIX: Final = "OLAK"
ALBUM_BROWSE_PREFIX: Final = "MPREb_"

_VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
_PLAYLIST_ID = re.compile(r"^[A-Za-z0-9_-]{10,}$")
_BROWSE_ID = re.compile(r"^[A-Za-z0-9_-]{5,}$")

HELP_TEXT: Final = (
    "Se aceptan enlaces de YouTube Music de estos tipos:\n"
    "  canción   https://music.youtube.com/watch?v=<id>\n"
    "  álbum     https://music.youtube.com/playlist?list=OLAK5uy_<id>\n"
    "  álbum     https://music.youtube.com/browse/MPREb_<id>\n"
    "  playlist  https://music.youtube.com/playlist?list=PL<id>\n"
    "  radio     https://music.youtube.com/watch?v=<id>&list=RD<id>\n"
    "  canción   https://youtu.be/<id>"
)


@dataclass(frozen=True)
class ParsedUrl:
    """Resultado de clasificar un enlace: tipo, identificadores y URL canónica."""

    url: str
    type: SourceType
    video_id: str | None = None
    list_id: str | None = None
    browse_id: str | None = None

    @property
    def is_radio(self) -> bool:
        return self.type is SourceType.RADIO


def _fail(url: str, reason: str) -> UnsupportedUrlError:
    return UnsupportedUrlError(f"No se puede procesar «{url}»: {reason}.\n{HELP_TEXT}")


def _host_key(netloc: str) -> str:
    host = netloc.lower().split("@")[-1].split(":")[0].rstrip(".")
    return "youtube.com" if host == "www.youtube.com" else host


def _video_id(raw: str | None, url: str) -> str:
    if not raw:
        raise _fail(url, "falta el identificador del vídeo (v=)")
    if not _VIDEO_ID.match(raw):
        raise _fail(url, f"el identificador de vídeo «{raw}» no tiene el formato esperado")
    return raw


def _list_id(raw: str, url: str) -> str:
    value = raw[2:] if raw.startswith("VL") and len(raw) > 2 else raw
    if not _PLAYLIST_ID.match(value):
        raise _fail(url, f"el identificador de lista «{raw}» no tiene el formato esperado")
    return value


def _classify_list(list_id: str) -> SourceType:
    if list_id.startswith(ALBUM_PLAYLIST_PREFIX):
        return SourceType.ALBUM
    if list_id.startswith(RADIO_PREFIX):
        return SourceType.RADIO
    return SourceType.PLAYLIST


def _first(query: dict[str, list[str]], key: str) -> str | None:
    values = query.get(key)
    return values[0] if values else None


def _playlist_canonical(list_id: str) -> str:
    return f"https://{CANONICAL_HOST}/playlist?{urlencode({'list': list_id})}"


def _watch_canonical(video_id: str, list_id: str | None = None) -> str:
    query: list[tuple[str, str]] = [("v", video_id)]
    if list_id:
        query.append(("list", list_id))
    return f"https://{CANONICAL_HOST}/watch?{urlencode(query)}"


def parse_url(url: str) -> ParsedUrl:
    """Clasifica un enlace y devuelve su URL canónica.

    Lanza `UnsupportedUrlError` con un mensaje que explica qué se acepta.
    """
    text = (url or "").strip()
    if not text:
        raise _fail(url or "", "la URL está vacía")

    candidate = text if "://" in text else f"https://{text}"
    parts = urlsplit(candidate)
    if parts.scheme not in {"http", "https"}:
        raise _fail(text, f"el esquema «{parts.scheme}» no está soportado")
    if _host_key(parts.netloc) not in ACCEPTED_HOSTS:
        raise _fail(text, f"«{parts.netloc}» no es un dominio de YouTube")

    host = _host_key(parts.netloc)
    segments = [segment for segment in parts.path.split("/") if segment]
    query = parse_qs(parts.query)

    if host in {"youtu.be", "www.youtu.be"}:
        if not segments:
            raise _fail(text, "el enlace corto no incluye identificador de vídeo")
        if segments[0] in {"playlist", "channel", "c", "user", "browse"}:
            raise _fail(text, f"los enlaces «youtu.be/{segments[0]}/…» no están soportados")
        video_id = _video_id(segments[0], text)
        list_raw = _first(query, "list")
        if list_raw:
            list_id = _list_id(list_raw, text)
            kind = _classify_list(list_id)
            canonical = (
                _watch_canonical(video_id, list_id)
                if kind is SourceType.RADIO
                else (_playlist_canonical(list_id))
            )
            return ParsedUrl(canonical, kind, video_id=video_id, list_id=list_id)
        return ParsedUrl(_watch_canonical(video_id), SourceType.TRACK, video_id=video_id)

    if not segments:
        raise _fail(text, "la URL no apunta a ningún recurso")

    head = segments[0]

    if head == "watch":
        video_id = _video_id(_first(query, "v"), text)
        list_raw = _first(query, "list")
        if not list_raw:
            return ParsedUrl(_watch_canonical(video_id), SourceType.TRACK, video_id=video_id)

        list_id = _list_id(list_raw, text)
        kind = _classify_list(list_id)
        if kind is SourceType.RADIO:
            return ParsedUrl(
                _watch_canonical(video_id, list_id), kind, video_id=video_id, list_id=list_id
            )
        # Una lista de álbum o de usuario con un vídeo semilla: manda la lista.
        return ParsedUrl(_playlist_canonical(list_id), kind, video_id=video_id, list_id=list_id)

    if head == "playlist":
        raw = _first(query, "list")
        if not raw:
            raise _fail(text, "la URL de playlist no incluye el parámetro «list»")
        list_id = _list_id(raw, text)
        kind = _classify_list(list_id)
        return ParsedUrl(_playlist_canonical(list_id), kind, list_id=list_id)

    if head == "browse":
        if len(segments) < 2:
            raise _fail(text, "la URL de «browse» no incluye identificador")
        browse_id = segments[1]
        if browse_id.startswith(ALBUM_BROWSE_PREFIX) and _BROWSE_ID.match(browse_id):
            return ParsedUrl(
                f"https://{CANONICAL_HOST}/browse/{browse_id}",
                SourceType.ALBUM,
                browse_id=browse_id,
            )
        raise _fail(
            text,
            "los enlaces de canal o artista («browse/UC…») no están soportados todavía; "
            "usa el enlace de una canción, álbum, playlist o radio",
        )

    if head in {"channel", "c", "user", "@"} or head.startswith("@"):
        raise _fail(
            text,
            "los enlaces de canal o artista no están soportados todavía; "
            "usa el enlace de una canción, álbum, playlist o radio",
        )

    if head == "shorts":
        raise _fail(
            text,
            "los enlaces «shorts» no están soportados; usa el enlace de canción "
            "(watch?v=…) o de playlist",
        )

    raise _fail(text, f"la ruta «/{'/'.join(segments)}» no está soportada")


__all__ = ["ACCEPTED_HOSTS", "CANONICAL_HOST", "HELP_TEXT", "ParsedUrl", "parse_url"]
