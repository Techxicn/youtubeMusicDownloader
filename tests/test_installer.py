"""Instalador en HOME temporal: PATH, idempotencia y desinstalación."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MARK = "# >>> ytm-dl >>>"
STUB = """#!/bin/sh
case "$1" in
  --version) echo "ytm-dl 1.0.1-stub"; exit 0 ;;
  gui) echo "GUI OK"; exit 0 ;;
  config)
    if [ "$2" = "init" ]; then
      mkdir -p "$XDG_CONFIG_HOME/ytm-dl"
      echo "# config de prueba" > "$XDG_CONFIG_HOME/ytm-dl/config.toml"
    fi
    exit 0
    ;;
esac
exit 0
"""


def make_env(home: Path, *, extra_path: str = "") -> dict[str, str]:
    env = dict(os.environ)
    env.update(
        {
            "HOME": str(home),
            "XDG_CONFIG_HOME": str(home / ".config"),
            "XDG_DATA_HOME": str(home / ".local" / "share"),
            "XDG_STATE_HOME": str(home / ".local" / "state"),
            "YTM_DL_PREFIX": str(home / ".local" / "share" / "ytm-dl"),
            "YTM_DL_BIN_DIR": str(home / ".local" / "bin"),
            "YTM_DL_SKIP_PIP": "1",
            "YTM_DL_SKIP_DEPS": "1",
            "SHELL": "/bin/bash",
            "PATH": f"{extra_path}:{env.get('PATH', '')}" if extra_path else env.get("PATH", ""),
        }
    )
    return env


def prepare_stub_venv(home: Path) -> Path:
    prefix = home / ".local" / "share" / "ytm-dl"
    venv_bin = prefix / "venv" / "bin"
    venv_bin.mkdir(parents=True)
    (venv_bin / "python").symlink_to("/usr/bin/python3")
    for name in ("ytm-dl", "ytm-dl-gui"):
        target = venv_bin / name
        target.write_text(STUB)
        target.chmod(0o755)
    (prefix / "ytm-dl.db").write_text("bd-de-prueba")
    return prefix


def run_script(
    script: str, home: Path, *, env: dict[str, str] | None = None, args: list[str] | None = None
):
    return subprocess.run(
        ["bash", str(ROOT / "scripts" / script), *(args or [])],
        capture_output=True,
        text=True,
        timeout=120,
        env=env or make_env(home),
    )


def test_clean_install_path_blocks_and_idempotence(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    prefix = prepare_stub_venv(home)

    first = run_script("install.sh", home)
    assert first.returncode == 0, first.stderr + first.stdout
    assert "Abre una terminal nueva" in first.stdout

    bin_dir = home / ".local" / "bin"
    assert (bin_dir / "ytm-dl").is_symlink()
    bashrc = (home / ".bashrc").read_text()
    profile = (home / ".profile").read_text()
    assert bashrc.count(MARK) == 1 and profile.count(MARK) == 1
    assert str(bin_dir) in bashrc
    environment = home / ".config" / "environment.d" / "ytm-dl.conf"
    assert environment.exists() and str(bin_dir) in environment.read_text()

    resolved = subprocess.run(
        ["bash", "-lc", "command -v ytm-dl"],
        capture_output=True,
        text=True,
        timeout=60,
        env=make_env(home),
    )
    assert resolved.returncode == 0
    assert resolved.stdout.strip() == str(bin_dir / "ytm-dl")

    second = run_script("install.sh", home)
    assert second.returncode == 0, second.stderr
    assert "Configuración existente (se conserva)" in second.stdout
    assert "error:" not in second.stdout
    assert (home / ".bashrc").read_text().count(MARK) == 1
    assert (home / ".profile").read_text().count(MARK) == 1

    keep = prefix / "ytm-dl.db"
    assert keep.read_text() == "bd-de-prueba"


def test_conflicting_copy_is_reported_not_removed(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    prepare_stub_venv(home)
    other = tmp_path / "otro-bin"
    other.mkdir()
    fake = other / "ytm-dl"
    fake.write_text(STUB)
    fake.chmod(0o755)

    result = run_script("install.sh", home, env=make_env(home, extra_path=str(other)))

    assert result.returncode == 0, result.stderr
    assert "Otras copias de ytm-dl en PATH" in result.stderr
    assert fake.exists()  # nunca se borra nada


def test_uninstall_removes_only_its_block(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    prepare_stub_venv(home)
    assert run_script("install.sh", home).returncode == 0

    bashrc = home / ".bashrc"
    with bashrc.open("a", encoding="utf-8") as handle:
        handle.write("alias mia='echo hola'\n")
    prefix = home / ".local" / "share" / "ytm-dl"

    result = run_script("uninstall.sh", home)
    assert result.returncode == 0, result.stderr
    text = bashrc.read_text()
    assert MARK not in text and "# <<< ytm-dl <<<" not in text
    assert "alias mia='echo hola'" in text
    assert not (home / ".local" / "bin" / "ytm-dl").exists()
    assert not (home / ".config" / "environment.d" / "ytm-dl.conf").exists()
    assert (prefix / "ytm-dl.db").read_text() == "bd-de-prueba"
