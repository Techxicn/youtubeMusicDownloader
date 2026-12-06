"""Dobles de prueba compartidos: cliente ytmusicapi, respaldo yt-dlp y helpers."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ytm_dl.config import Config
from ytm_dl.core.clients import FallbackMetadata
from ytm_dl.core.errors import NetworkError
from ytm_dl.core.resolver import Resolver

FIXTURES = Path(__file__).with_name("fixtures")


def load_fixture(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


class FakeApi:
    """Doble de `YTMusicClient`: registra llamadas y puede fallar a la carta."""

    def __init__(
        self,
        *,
        watch: Any = None,
        album: Any = None,
        playlist: Any = None,
        search: Any = None,
    ) -> None:
        self.payloads = {
            "get_watch_playlist": watch,
            "get_album": album,
            "get_playlist": playlist,
            "search_songs": search,
        }
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.failures: dict[str, int] = {}
        self.errors: dict[str, Exception] = {}

    def _call(self, name: str, kwargs: dict[str, Any]) -> Any:
        self.calls.append((name, kwargs))
        pending = self.failures.get(name, 0)
        if pending:
            self.failures[name] = pending - 1
            raise NetworkError(f"fallo simulado en {name}")
        if name in self.errors:
            raise self.errors[name]
        payload = self.payloads[name]
        if payload is None:
            if name == "search_songs":
                # Búsqueda sin resultados programados: no hay contraparte ATV.
                return []
            raise AssertionError(f"llamada inesperada a {name} con {kwargs}")
        if callable(payload):
            return payload(kwargs)
        return payload

    def get_watch_playlist(
        self, *, video_id: str | None = None, list_id: str | None = None, limit: int = 25
    ) -> Any:
        return self._call(
            "get_watch_playlist", {"video_id": video_id, "list_id": list_id, "limit": limit}
        )

    def get_album(self, *, browse_id: str) -> Any:
        return self._call("get_album", {"browse_id": browse_id})

    def get_playlist(self, *, list_id: str, limit: int | None = None) -> Any:
        return self._call("get_playlist", {"list_id": list_id, "limit": limit})

    def search_songs(self, *, query: str, limit: int = 10) -> Any:
        return self._call("search_songs", {"query": query, "limit": limit})

    def count(self, name: str) -> int:
        return sum(1 for called, _ in self.calls if called == name)


class FakeFallback:
    """Doble de `YTDLPFallback`."""

    def __init__(self, metadata: FallbackMetadata | None = None, error: Exception | None = None):
        self.metadata = metadata
        self.error = error
        self.calls: list[str] = []

    def lookup(self, video_id: str) -> FallbackMetadata | None:
        self.calls.append(video_id)
        if self.error is not None:
            raise self.error
        return self.metadata


def make_resolver(
    api: FakeApi,
    *,
    fallback: Any = None,
    enrich: bool = True,
    cache_albums: bool = True,
    limit: int = 100,
    progress: Any = None,
    max_retries: int = 3,
    record_sleeps: bool = True,
) -> tuple[Resolver, list[float]]:
    """Resolutor con pausas capturadas: las pruebas no duermen nunca."""
    sleeps: list[float] = []
    resolver = Resolver(
        api,
        fallback=fallback,
        config=Config(max_retries=max_retries),
        limit=limit,
        enrich=enrich,
        cache_albums=cache_albums,
        progress=progress,
        sleep=sleeps.append if record_sleeps else (lambda _seconds: None),
        rng=lambda low, high: (low + high) / 2,
        clock=lambda: 0.0,
    )
    return resolver, sleeps


TRACK_ALBUM = {
    "title": "Mi Deseo/Las Vegas Strip",
    "type": "Album",
    "year": "2020",
    "artists": [{"name": "Paco Amoroso", "id": "UCxuCGHaBDACUmz9Yq0sv2Nw"}],
    "thumbnails": [
        {"url": "https://yt3.googleusercontent.com/abc=w60-h60-l90-rj", "width": 60, "height": 60},
        {
            "url": "https://yt3.googleusercontent.com/abc=w544-h544-l90-rj",
            "width": 544,
            "height": 544,
        },
    ],
    "tracks": [
        {"videoId": "GaEG7K2xs6o", "title": "Mi Deseo", "trackNumber": 4, "duration_seconds": 176}
    ],
}


__all__ = [
    "FIXTURES",
    "TRACK_ALBUM",
    "FakeApi",
    "FakeFallback",
    "load_fixture",
    "make_resolver",
]
