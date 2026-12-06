"""Comandos de integración: desktop, timer (dry-run) y notify-sync."""

from __future__ import annotations

from pathlib import Path

import pytest

from ytm_dl.cli.main import main
from ytm_dl.core.notify import NotifyOutcome


def test_desktop_install_and_uninstall(sandbox: Path, capsys: pytest.CaptureFixture[str]) -> None:
    exec_path = sandbox / "bin" / "ytm-dl-gui"

    assert main(["desktop", "install", "--exec", str(exec_path)]) == 0
    entry = sandbox / "data" / "applications" / "ytm-dl.desktop"
    icon = sandbox / "data" / "icons" / "hicolor" / "scalable" / "apps" / "ytm-dl.svg"
    assert entry.exists() and icon.exists()
    assert f"Exec={exec_path}" in entry.read_text()

    assert main(["desktop", "uninstall"]) == 0
    assert not entry.exists() and not icon.exists()


def test_timer_dry_run_does_not_write(sandbox: Path, capsys: pytest.CaptureFixture[str]) -> None:
    directory = sandbox / "units"

    assert main(["timer", "install", "--every", "09:30", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "OnCalendar=*-*-* 09:30:00" in out
    assert "SuccessExitStatus=10" in out
    assert not directory.exists() and not (sandbox / "config" / "systemd").exists()

    assert main(["timer", "status"]) == 0
    assert "Instalado: no" in capsys.readouterr().out


def test_timer_invalid_frequency(sandbox: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["timer", "install", "--every", "25:99", "--dry-run"]) == 2
    assert "frecuencia no válida" in capsys.readouterr().err


def test_notify_sync_returns_exit_code(
    sandbox: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from ytm_dl.cli import system_cmd

    monkeypatch.setattr(
        system_cmd,
        "run_notify_sync",
        lambda conn, config: NotifyOutcome(code=10, pending=2, body="2 canciones nuevas"),
    )

    assert main(["notify-sync"]) == 10
    out = capsys.readouterr().out
    assert "Novedades pendientes: 2" in out
