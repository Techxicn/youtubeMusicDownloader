"""Rutas de los lanzadores instalados (sin lógica de negocio)."""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path


def ytm_exec_path() -> Path:
    """Ruta absoluta del `ytm-dl` que debe usar el servicio systemd."""
    override = os.environ.get("YTM_DL_EXEC")
    if override:
        return Path(override).expanduser()
    candidate = Path(sys.argv[0])
    if candidate.name == "ytm-dl" and candidate.exists():
        return candidate.resolve()
    found = shutil.which("ytm-dl")
    if found:
        return Path(found).resolve()
    return Path(sys.executable).parent / "ytm-dl"


def gui_exec_path() -> Path:
    override = os.environ.get("YTM_DL_GUI_EXEC")
    if override:
        return Path(override).expanduser()
    sibling = ytm_exec_path().parent / "ytm-dl-gui"
    if sibling.exists():
        return sibling
    found = shutil.which("ytm-dl-gui")
    if found:
        return Path(found).resolve()
    return Path(sys.executable).parent / "ytm-dl-gui"


__all__ = ["gui_exec_path", "ytm_exec_path"]
