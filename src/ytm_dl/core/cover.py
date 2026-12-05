"""Portada: descarga, recorte cuadrado a JPEG ligero y memoización por URL.

La portada **nunca bloquea** la descarga: si falla, se registra un aviso y la
pista se guarda sin ella.
"""

from __future__ import annotations

import io
import os
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Final

from PIL import Image, UnidentifiedImageError

from ytm_dl.logging_setup import get_logger

log = get_logger("core.cover")

MAX_SIDE: Final = 1200
MIN_SIDE: Final = 600
TARGET_BYTES: Final = 300_000
JPEG_QUALITIES: Final = (90, 85, 80, 75, 70, 65, 60)
COVER_FILENAME: Final = "cover.jpg"


def fetch_bytes(url: str, *, timeout: int = 20) -> bytes:
    """Descarga la imagen de la portada (inyectable en las pruebas)."""
    request = urllib.request.Request(url, headers={"User-Agent": "ytm-dl/0.1"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return bytes(response.read())


class CoverFetcher:
    """Descarga memorizada: la cola reutiliza la portada de un álbum entero."""

    def __init__(
        self,
        *,
        fetch: Callable[..., bytes] = fetch_bytes,
        timeout: int = 20,
    ) -> None:
        self._fetch = fetch
        self._timeout = timeout
        self._cache: dict[str, bytes | None] = {}
        self.cache_hits = 0

    def get(self, url: str | None) -> bytes | None:
        """Devuelve el JPEG procesado o `None` si no hay portada utilizable."""
        if not url:
            return None
        if url in self._cache:
            self.cache_hits += 1
            return self._cache[url]

        try:
            raw = self._fetch(url, timeout=self._timeout)
        except Exception as exc:  # red, 404, TLS…: nunca bloquea el audio
            log.warning("No se pudo descargar la portada %s: %s", url, exc)
            self._cache[url] = None
            return None

        try:
            processed = process_cover(raw)
        except (UnidentifiedImageError, OSError, ValueError) as exc:
            log.warning("La portada de %s no es una imagen válida: %s", url, exc)
            processed = None
        self._cache[url] = processed
        return processed


def _to_rgb(image: Image.Image) -> Image.Image:
    """Convierte a RGB componiendo la transparencia sobre blanco."""
    if image.mode in {"RGBA", "LA", "P"}:
        rgba = image.convert("RGBA")
        background = Image.new("RGB", rgba.size, (255, 255, 255))
        background.paste(rgba, mask=rgba.split()[-1])
        return background
    return image.convert("RGB")


def process_cover(raw: bytes, *, target_bytes: int = TARGET_BYTES) -> bytes:
    """Recorta al centro a cuadrado, no amplía y comprime a JPEG ≈ < 300 KB."""
    with Image.open(io.BytesIO(raw)) as opened:
        image = _to_rgb(opened)

    width, height = image.size
    side = min(width, height)
    left = (width - side) // 2
    top = (height - side) // 2
    image = image.crop((left, top, left + side, top + side))

    if side > MAX_SIDE:
        image = image.resize((MAX_SIDE, MAX_SIDE), Image.Resampling.LANCZOS)

    best = b""
    for quality in JPEG_QUALITIES:
        buffer = io.BytesIO()
        image.save(buffer, "JPEG", quality=quality, progressive=True, optimize=True)
        best = buffer.getvalue()
        if len(best) <= target_bytes:
            break
    # Si ni con calidad 60 baja de 300 KB se acepta: nunca se reduce por debajo
    # de MIN_SIDE px de resolución para cumplir el peso.
    return best


def save_album_cover(jpeg: bytes, album_dir: Path) -> Path | None:
    """Escribe `cover.jpg` en la carpeta del álbum solo si no existe todavía."""
    target = Path(album_dir) / COVER_FILENAME
    if target.exists():
        return None
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(f".{target.name}.tmp-{os.getpid()}")
        temporary.write_bytes(jpeg)
        os.replace(temporary, target)
    except OSError as exc:
        log.warning("No se pudo guardar %s: %s", target, exc)
        return None
    return target


__all__ = [
    "COVER_FILENAME",
    "MAX_SIDE",
    "MIN_SIDE",
    "TARGET_BYTES",
    "CoverFetcher",
    "fetch_bytes",
    "process_cover",
    "save_album_cover",
]
