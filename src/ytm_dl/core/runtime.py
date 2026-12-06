"""Detección del runtime JavaScript de yt-dlp (deno/node) y su ruta absoluta.

yt-dlp 2026 acepta `{nombre: {"path": "/ruta/al/binario"}}`; pasar la ruta
absoluta evita depender del PATH de la sesión que lance la descarga (systemd,
GUI, cron).
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Final

RUNTIMES: Final = ("deno", "node")
#: PATH que ven las sesiones gráficas y systemd cuando no hay shell de login.
MINIMAL_PATH: Final = "/usr/local/bin:/usr/bin:/bin"


def resolve_in_path(name: str, path: str | None = None) -> Path | None:
    """Primer ejecutable `name` en `path` (absoluto, ejecutable)."""
    search = path if path is not None else os.environ.get("PATH", "")
    for entry in search.split(os.pathsep):
        if not entry:
            continue
        candidate = Path(entry) / name
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return candidate
    return None


def find_runtime(
    names: tuple[str, ...] = RUNTIMES, *, path: str | None = None
) -> tuple[str, Path] | None:
    """Primer runtime disponible, en orden de preferencia."""
    for name in names:
        found = resolve_in_path(name, path)
        if found is not None:
            return name, found
    return None


def js_runtimes(path: str | None = None) -> dict[str, dict[str, str]]:
    """Valor para la opción `js_runtimes` de yt-dlp (vacío si no hay runtime)."""
    found = find_runtime(path=path)
    if found is None:
        return {}
    name, executable = found
    return {name: {"path": str(executable)}}


__all__ = ["MINIMAL_PATH", "RUNTIMES", "find_runtime", "js_runtimes", "resolve_in_path"]
