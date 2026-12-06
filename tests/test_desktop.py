"""Entrada de escritorio e icono propio."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import shutil
import subprocess
from pathlib import Path

import pytest

from ytm_dl.core.desktop import (
    DESKTOP_FILENAME,
    desktop_entry,
    icon_bytes,
    install_desktop,
    uninstall_desktop,
)


def test_entry_has_required_fields(tmp_path: Path) -> None:
    exec_path = tmp_path / "venv" / "bin" / "ytm-dl-gui"
    text = desktop_entry(exec_path)

    assert text.startswith("[Desktop Entry]\nType=Application\n")
    assert f"Exec={exec_path}" in text
    assert "Icon=ytm-dl" in text
    assert "Categories=AudioVideo;Audio;" in text
    assert "StartupWMClass=ytm-dl" in text
    assert "Terminal=false" in text
    assert "Comment=" in text


def test_install_and_uninstall(tmp_path: Path) -> None:
    apps = tmp_path / "applications"
    icons = tmp_path / "icons"
    entry, icon = install_desktop(exec_path=tmp_path / "bin" / "ytm-dl-gui", apps=apps, icons=icons)

    assert entry == apps / DESKTOP_FILENAME and entry.exists()
    assert icon.exists() and icon.suffix == ".svg"
    assert b"<svg" in icon.read_bytes()

    removed = uninstall_desktop(apps=apps, icons=icons)
    assert set(removed) == {entry, icon}
    assert not entry.exists() and not icon.exists()


def test_icon_is_original_svg() -> None:
    data = icon_bytes()
    assert data.startswith(b"<svg")
    assert b"ytm-dl" in data
    assert b"<path" in data  # nota + flecha, sin logotipos ajenos


def test_desktop_file_validates_when_tool_exists(tmp_path: Path) -> None:
    tool = shutil.which("desktop-file-validate")
    if tool is None:
        pytest.skip("desktop-file-validate no está instalado")
    path = tmp_path / DESKTOP_FILENAME
    path.write_text(desktop_entry(tmp_path / "ytm-dl-gui"))
    proc = subprocess.run(
        [tool, str(path)], capture_output=True, text=True, timeout=30, check=False
    )
    assert proc.returncode == 0, proc.stderr


def test_gui_exposes_icon(qapp) -> None:
    from ytm_dl.gui.icon import app_icon

    icon = app_icon()
    assert not icon.isNull()
    assert icon.availableSizes()
