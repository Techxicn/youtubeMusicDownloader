"""Integración con el escritorio: entrada `.desktop`, icono y cachés."""

from __future__ import annotations

import os
import shutil
import subprocess
from importlib import resources
from pathlib import Path
from typing import Final

from ytm_dl.logging_setup import get_logger

log = get_logger("core.desktop")

APP_ID: Final = "ytm-dl"
ICON_NAME: Final = "ytm-dl"
DESKTOP_FILENAME: Final = "ytm-dl.desktop"


def data_home() -> Path:
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")


def apps_dir() -> Path:
    return data_home() / "applications"


def icons_dir() -> Path:
    return data_home() / "icons" / "hicolor" / "scalable" / "apps"


def icon_bytes() -> bytes:
    """SVG original incluido en el paquete."""
    try:
        return resources.files("ytm_dl").joinpath("assets/ytm-dl.svg").read_bytes()
    except (FileNotFoundError, ModuleNotFoundError):  # pragma: no cover - paquete raro
        return _FALLBACK_ICON.encode("utf-8")


_FALLBACK_ICON: Final = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">'
    '<rect x="3" y="3" width="58" height="58" rx="14" fill="#1f2a44"/>'
    '<path d="M25 18.5 44 32 25 45.5Z" fill="#f2f4f8"/></svg>'
)


def desktop_entry(exec_path: Path | str) -> str:
    """Contenido exacto de la entrada de menú."""
    return (
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Version=1.0\n"
        f"Name={APP_ID}\n"
        "GenericName=Descargador de YouTube Music\n"
        "Comment=Descarga música de YouTube Music sin recodificar, con etiquetas y portada\n"
        f"Exec={Path(exec_path)}\n"
        f"Icon={ICON_NAME}\n"
        "Terminal=false\n"
        "Categories=AudioVideo;Audio;\n"
        "Keywords=music;música;youtube;descargar;opus;\n"
        "StartupNotify=true\n"
        f"StartupWMClass={APP_ID}\n"
    )


def _run(command: list[str]) -> None:
    try:
        subprocess.run(command, capture_output=True, text=True, timeout=30, check=False)
    except (OSError, subprocess.SubprocessError) as exc:  # pragma: no cover - herramientas ausentes
        log.debug("No se pudo ejecutar %s: %s", command[0], exc)


def refresh_caches(*, run: object = _run) -> None:
    """Actualiza cachés si las herramientas existen (tolera su ausencia)."""
    if shutil.which("update-desktop-database"):
        run(["update-desktop-database", str(apps_dir())])  # type: ignore[operator]
    if shutil.which("gtk-update-icon-cache"):
        run(["gtk-update-icon-cache", "-f", "-t", str(data_home() / "icons" / "hicolor")])  # type: ignore[operator]


def install_desktop(
    *, exec_path: Path, apps: Path | None = None, icons: Path | None = None
) -> tuple[Path, Path]:
    """Escribe la entrada y el icono; devuelve las rutas creadas."""
    apps_target = Path(apps) if apps is not None else apps_dir()
    icons_target = Path(icons) if icons is not None else icons_dir()
    apps_target.mkdir(parents=True, exist_ok=True)
    icons_target.mkdir(parents=True, exist_ok=True)
    entry = apps_target / DESKTOP_FILENAME
    entry.write_text(desktop_entry(exec_path), encoding="utf-8")
    entry.chmod(0o644)
    icon = icons_target / f"{ICON_NAME}.svg"
    icon.write_bytes(icon_bytes())
    icon.chmod(0o644)
    refresh_caches()
    return entry, icon


def uninstall_desktop(*, apps: Path | None = None, icons: Path | None = None) -> list[Path]:
    """Elimina entrada e icono; devuelve lo que existía y se borró."""
    apps_target = Path(apps) if apps is not None else apps_dir()
    icons_target = Path(icons) if icons is not None else icons_dir()
    removed: list[Path] = []
    for path in (apps_target / DESKTOP_FILENAME, icons_target / f"{ICON_NAME}.svg"):
        if path.exists():
            path.unlink()
            removed.append(path)
    refresh_caches()
    return removed


__all__ = [
    "APP_ID",
    "DESKTOP_FILENAME",
    "ICON_NAME",
    "apps_dir",
    "data_home",
    "desktop_entry",
    "icon_bytes",
    "icons_dir",
    "install_desktop",
    "refresh_caches",
    "uninstall_desktop",
]
