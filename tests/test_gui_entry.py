"""Arranque real de la GUI: CLI, entry point y clasificación de ImportError."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest


def _env(home: Path) -> dict[str, str]:
    env = dict(os.environ)
    env["HOME"] = str(home)
    env["XDG_CONFIG_HOME"] = str(home / ".config")
    env["XDG_DATA_HOME"] = str(home / ".local" / "share")
    env["XDG_STATE_HOME"] = str(home / ".local" / "state")
    env.pop("QT_QPA_PLATFORM", None)
    return env


def _prepare(home: Path) -> None:
    from ytm_dl.db import initialize_database

    database = home / ".local" / "share" / "ytm-dl" / "ytm-dl.db"
    database.parent.mkdir(parents=True, exist_ok=True)
    initialize_database(database)[0].close()
    (home / "Music" / "ytm-dl").mkdir(parents=True, exist_ok=True)


def test_cli_gui_check_as_subprocess(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    _prepare(home)
    code = "import sys; from ytm_dl.cli.main import main; sys.exit(main(['gui', '--check']))"
    proc = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        timeout=120,
        env=_env(home),
    )
    assert proc.returncode == 0, proc.stderr
    assert "GUI OK" in proc.stdout
    assert "offscreen" in proc.stdout


def test_console_script_gui_check_as_subprocess(tmp_path: Path) -> None:
    script = Path(sys.executable).parent / "ytm-dl-gui"
    if not script.exists():
        pytest.skip("entry point ytm-dl-gui no instalado en este entorno")
    home = tmp_path / "home"
    home.mkdir()
    _prepare(home)
    proc = subprocess.run(
        [str(script), "--check"],
        capture_output=True,
        text=True,
        timeout=120,
        env=_env(home),
    )
    assert proc.returncode == 0, proc.stderr
    assert "GUI OK" in proc.stdout


def test_only_missing_pyside6_shows_the_install_hint(capsys: pytest.CaptureFixture[str]) -> None:
    from ytm_dl.gui import INSTALL_HINT, report_import_error

    missing = ModuleNotFoundError("No module named 'PySide6'")
    missing.name = "PySide6"
    assert report_import_error(missing) == 1
    err = capsys.readouterr().err
    assert INSTALL_HINT in err
    assert "detalle:" in err


def test_other_import_errors_show_the_real_traceback(
    capsys: pytest.CaptureFixture[str],
) -> None:
    from ytm_dl.gui import INSTALL_HINT, report_import_error

    broken = ModuleNotFoundError("No module named 'ytm_dl.gui.app'")
    broken.name = "ytm_dl.gui.app"
    try:
        raise ImportError("cannot import name 'main' from 'ytm_dl.gui.app'") from broken
    except ImportError as exc:
        assert report_import_error(exc) == 1

    err = capsys.readouterr().err
    assert INSTALL_HINT not in err
    assert "el problema no es PySide6" in err
    assert "cannot import name 'main'" in err
    assert "Traceback" in err
