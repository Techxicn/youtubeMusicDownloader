"""Adaptadores reales de red: `ytmusicapi` (anónimo) y `yt-dlp` como respaldo.

El `Resolver` no los instancia: los recibe inyectados y solo usa los métodos
documentados aquí. Así las pruebas trabajan con dobles sin tocar la red.
"""

from __future__ import annotations

import importlib
from dataclasses import dataclass
from typing import Any, Final

from ytm_dl.core.errors import NetworkError, ResolveError

_DEFAULT_TIMEOUT_S: Final = 20


@dataclass(frozen=True)
class FallbackMetadata:
    """Metadatos recuperados con `yt-dlp`; todos los campos pueden ser `None`."""

    title: str | None = None
    artist: str | None = None
    album: str | None = None
    album_artist: str | None = None
    year: int | None = None
    duration_s: int | None = None
    cover_url: str | None = None
    video_type: str | None = None


class YTMusicClient:
    """Envoltorio fino sobre `ytmusicapi.YTMusic` en modo anónimo.

    Traduce las excepciones de la librería a `NetworkError` (reintentable) o
    `ResolveError` (definitivo) para que el resolutor no dependa de ella.
    """

    def __init__(self, client: Any | None = None, *, language: str = "en") -> None:
        self._language = language
        self._client = client

    @property
    def client(self) -> Any:
        if self._client is None:
            ytmusicapi = importlib.import_module("ytmusicapi")
            self._client = ytmusicapi.YTMusic(language=self._language)
        return self._client

    def _translate(self, operation: str, func: Any, **kwargs: Any) -> Any:
        ytmusicapi = importlib.import_module("ytmusicapi")
        requests = importlib.import_module("requests")
        try:
            return func(**kwargs)
        except ytmusicapi.exceptions.YTMusicServerError as exc:
            raise NetworkError(f"{operation}: el servicio respondió con un error: {exc}") from exc
        except requests.RequestException as exc:
            raise NetworkError(f"{operation}: fallo de red: {exc}") from exc
        except ytmusicapi.exceptions.YTMusicError as exc:
            raise ResolveError(f"{operation}: {exc}") from exc

    def get_watch_playlist(
        self,
        *,
        video_id: str | None = None,
        list_id: str | None = None,
        limit: int = 25,
    ) -> dict[str, Any]:
        return self._translate(
            "consulta de la cola de reproducción",
            self.client.get_watch_playlist,
            videoId=video_id,
            playlistId=list_id,
            limit=limit,
        )

    def get_album(self, *, browse_id: str) -> dict[str, Any]:
        return self._translate("consulta del álbum", self.client.get_album, browseId=browse_id)

    def get_playlist(self, *, list_id: str, limit: int | None = None) -> dict[str, Any]:
        return self._translate(
            "consulta de la playlist", self.client.get_playlist, playlistId=list_id, limit=limit
        )

    def search_songs(self, *, query: str, limit: int = 10) -> list[dict[str, Any]]:
        """Busca canciones (no vídeos) para localizar el audio oficial de un OMV."""
        return self._translate(
            "búsqueda de canciones",
            self.client.search,
            query=query,
            filter="songs",
            limit=limit,
            ignore_spelling=True,
        )


class YTDLPFallback:
    """Extractor `yt-dlp` en modo metadatos (`download=False`) como respaldo."""

    def __init__(self, *, timeout_s: int = _DEFAULT_TIMEOUT_S, quiet: bool = True) -> None:
        self._timeout_s = timeout_s
        self._quiet = quiet

    def lookup(self, video_id: str) -> FallbackMetadata | None:
        """Devuelve metadatos o `None` si `yt-dlp` no puede extraerlos."""
        yt_dlp = importlib.import_module("yt_dlp")
        options = {
            "quiet": self._quiet,
            "no_warnings": self._quiet,
            "skip_download": True,
            "noplaylist": True,
            "socket_timeout": self._timeout_s,
            "extract_flat": False,
        }
        try:
            with yt_dlp.YoutubeDL(options) as ydl:
                info = ydl.extract_info(
                    f"https://music.youtube.com/watch?v={video_id}", download=False
                )
        except Exception as exc:  # yt-dlp lanza tipos propios y genéricos
            raise NetworkError(f"yt-dlp no pudo extraer {video_id}: {exc}") from exc

        if not isinstance(info, dict):
            return None
        thumbnails = info.get("thumbnails") or []
        best_thumb = thumbnails[-1].get("url") if thumbnails else None
        duration = info.get("duration")
        return FallbackMetadata(
            title=info.get("track") or info.get("title"),
            artist=info.get("artist") or info.get("creator"),
            album=info.get("album"),
            album_artist=info.get("album_artist"),
            year=info.get("release_year"),
            duration_s=int(duration) if isinstance(duration, (int, float)) else None,
            cover_url=best_thumb,
            video_type=info.get("video_type"),
        )


__all__ = ["FallbackMetadata", "YTDLPFallback", "YTMusicClient"]
