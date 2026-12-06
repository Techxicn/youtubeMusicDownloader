"""Unidades systemd, instalación simulada y estado del timer."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from ytm_dl.core.timers import (
    SERVICE_NAME,
    TIMER_NAME,
    build_units,
    calendar_for,
    install_timer,
    timer_status,
    uninstall_timer,
)

EXEC = Path("/home/ana/.local/share/ytm-dl/venv/bin/ytm-dl")


def fake_run(calls: list[list[str]] | None = None, stdout: str = "") -> Any:
    def run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if calls is not None:
            calls.append(list(command))
        return subprocess.CompletedProcess(command, 0, stdout, "")

    return run


class TestCalendar:
    def test_daily_and_weekly(self) -> None:
        assert calendar_for("daily") == "daily"
        assert calendar_for("WEEKLY") == "weekly"

    @pytest.mark.parametrize(
        ("value", "expected"), [("09:30", "*-*-* 09:30:00"), ("7:05", "*-*-* 07:05:00")]
    )
    def test_explicit_time(self, value: str, expected: str) -> None:
        assert calendar_for(value) == expected

    @pytest.mark.parametrize("value", ["25:00", "9", "cada día", ""])
    def test_invalid(self, value: str) -> None:
        with pytest.raises(ValueError):
            calendar_for(value)


class TestUnits:
    def test_service_never_downloads_and_accepts_exit_10(self) -> None:
        service, _timer = build_units(EXEC, "daily")

        assert f'ExecStart="{EXEC}" notify-sync' in service
        assert "SuccessExitStatus=10" in service
        assert "Accept" not in service and "download" not in service.lower()

    def test_timer_is_persistent_without_network_online(self) -> None:
        _service, timer = build_units(EXEC, "weekly")

        assert "OnCalendar=weekly" in timer
        assert "Persistent=true" in timer
        assert "RandomizedDelaySec=15m" in timer
        assert "network-online" not in timer
        assert "WantedBy=timers.target" in timer

    def test_units_are_valid_when_systemd_analyze_exists(self, tmp_path: Path) -> None:
        service, _timer = build_units(EXEC, "daily")
        (tmp_path / TIMER_NAME).write_text(_timer)
        (tmp_path / SERVICE_NAME).write_text(service)
        tool = shutil.which("systemd-analyze")
        if tool is None:
            pytest.skip("systemd-analyze no está disponible")
        proc = subprocess.run(
            [tool, "--user", "verify", str(tmp_path / TIMER_NAME)],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        if "Failed to connect" in proc.stderr or "Failed to get user bus" in proc.stderr:
            pytest.skip("sin bus de usuario para verificar")
        assert proc.returncode == 0, proc.stderr


class TestInstall:
    def test_dry_run_writes_nothing(self, tmp_path: Path) -> None:
        result = install_timer(EXEC, "daily", directory=tmp_path, dry_run=True)
        assert result.dry_run
        assert not any(tmp_path.iterdir())

    def test_install_and_uninstall(self, tmp_path: Path) -> None:
        calls: list[list[str]] = []
        result = install_timer(EXEC, "09:30", directory=tmp_path, run=fake_run(calls))

        assert result.timer_path.read_text() == result.timer_text
        assert result.service_path.exists()
        assert ["systemctl", "--user", "daemon-reload"] in calls
        assert ["systemctl", "--user", "enable", "--now", "ytm-dl-sync.timer"] in calls

        removed = uninstall_timer(directory=tmp_path, run=fake_run(calls))
        assert len(removed) == 2
        assert not result.timer_path.exists() and not result.service_path.exists()
        assert ["systemctl", "--user", "disable", "--now", "ytm-dl-sync.timer"] in calls

    def test_status_reports_times(self, tmp_path: Path) -> None:
        install_timer(EXEC, "daily", directory=tmp_path, run=fake_run())
        shown = "Sun 2026-12-07 09:00:00 CST\nSun 2026-12-06 09:00:00 CST"

        def run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
            output = "enabled\n" if "is-enabled" in command else shown
            return subprocess.CompletedProcess(command, 0, output, "")

        status = timer_status(directory=tmp_path, run=run)

        assert status["installed"] is True
        assert status["enabled"] is True
        assert "2026-12-07" in str(status["next"])
        assert "2026-12-06" in str(status["last"])

    def test_status_without_installation(self, tmp_path: Path) -> None:
        status = timer_status(directory=tmp_path, run=fake_run())
        assert status["installed"] is False
