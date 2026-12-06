"""Texto seguro para mostrar: sin secuencias ANSI y números con formato propio."""

from __future__ import annotations

import re
from typing import Final

#: Secuencias CSI (colores, borrados, cursores) que yt-dlp/fd pueden colar.
_ANSI_RE: Final = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
#: También OSC (títulos de terminal) y controles sueltos.
_OSC_RE: Final = re.compile(r"\x1b\][^\x07\x1b]*(\x07|\x1b\\)")
_CONTROL_RE: Final = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def strip_ansi(text: str) -> str:
    """Elimina secuencias de escape de una cadena (nunca lanza)."""
    if not text:
        return ""
    clean = _ANSI_RE.sub("", str(text))
    clean = _OSC_RE.sub("", clean)
    return _CONTROL_RE.sub("", clean)


def format_speed(bytes_per_second: float | int | None) -> str:
    """Velocidad en MiB/s o KiB/s a partir del número del hook (nunca de su texto)."""
    if not bytes_per_second or bytes_per_second <= 0:
        return ""
    value = float(bytes_per_second)
    if value >= 1024 * 1024:
        return f"{value / (1024 * 1024):.1f} MiB/s"
    return f"{value / 1024:.0f} KiB/s"


__all__ = ["format_speed", "strip_ansi"]
