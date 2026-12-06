"""Timer de systemd de usuario para la revisión automática (`notify-sync`)."""

from __future__ import annotations

import os
import re
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from ytm_dl.logging_setup import get_logger

log = get_logger("core.timers")

SERVICE_NAME: Final = "ytm-dl-sync.service"
TIMER_NAME: Final = "ytm-dl-sync.timer"
UNIT_TIMER: Final = "ytm-dl-sync.timer"
RANDOMIZED_DELAY: Final = "15m"

RunFn = Callable[..., "subprocess.CompletedProcess[str]"]


def config_home() -> Path:
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")


def systemd_dir() -> Path:
    override = os.environ.get("YTM_DL_SYSTEMD_DIR")
    return Path(override) if override else config_home() / "systemd" / "user"


def calendar_for(every: str) -> str:
    """`daily`, `weekly` o `HH:MM` → expresión `OnCalendar`."""
    value = every.strip().lower()
    if value in {"daily", "diario"}:
        return "daily"
    if value in {"weekly", "semanal"}:
        return "weekly"
    match = re.fullmatch(r"([01]?\d|2[0-3]):([0-5]\d)", every.strip())
    if match is None:
        raise ValueError(f"frecuencia no válida: {every!r} (usa daily, weekly o HH:MM)")
    hour, minute = int(match.group(1)), int(match.group(2))
    return f"*-*-* {hour:02d}:{minute:02d}:00"


def _exec_line(exec_path: Path) -> str:
    return f'"{Path(exec_path)}" notify-sync'


def build_units(exec_path: Path, every: str) -> tuple[str, str]:
    """Texto exacto de las dos unidades (sin tocar el disco)."""
    calendar = calendar_for(every)
    service = (
        "[Unit]\n"
        "Description=ytm-dl: revisa playlists suscritas y avisa de novedades\n"
        "Documentation=https://hermes-agent.nousresearch.com/docs\n"
        "\n"
        "[Service]\n"
        "Type=oneshot\n"
        f"ExecStart={_exec_line(exec_path)}\n"
        "SuccessExitStatus=10\n"
        "Nice=10\n"
        "IOSchedulingClass=best-effort\n"
        "IOSchedulingPriority=7\n"
        "# Sin network-online.target: si no hay red, sync sale limpio y reintenta.\n"
    )
    timer = (
        "[Unit]\n"
        "Description=ytm-dl: revisión periódica de playlists suscritas\n"
        "\n"
        "[Timer]\n"
        f"OnCalendar={calendar}\n"
        "Persistent=true\n"
        f"RandomizedDelaySec={RANDOMIZED_DELAY}\n"
        f"Unit={SERVICE_NAME}\n"
        "\n"
        "[Install]\n"
        "WantedBy=timers.target\n"
    )
    return service, timer


@dataclass(frozen=True)
class TimerInstall:
    service_path: Path
    timer_path: Path
    service_text: str
    timer_text: str
    calendar: str
    dry_run: bool = False


def _systemctl(run: RunFn, *args: str) -> subprocess.CompletedProcess[str] | None:
    try:
        return run(
            ["systemctl", "--user", *args],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:  # pragma: no cover - sin systemd
        log.warning("No se pudo ejecutar systemctl: %s", exc)
        return None


def install_timer(
    exec_path: Path,
    every: str,
    *,
    directory: Path | None = None,
    dry_run: bool = False,
    run: RunFn = subprocess.run,
) -> TimerInstall:
    """Escribe y activa el timer (o solo lo muestra con `dry_run`)."""
    service_text, timer_text = build_units(exec_path, every)
    target = Path(directory) if directory is not None else systemd_dir()
    service_path = target / SERVICE_NAME
    timer_path = target / TIMER_NAME
    result = TimerInstall(
        service_path=service_path,
        timer_path=timer_path,
        service_text=service_text,
        timer_text=timer_text,
        calendar=calendar_for(every),
        dry_run=dry_run,
    )
    if dry_run:
        return result
    target.mkdir(parents=True, exist_ok=True)
    service_path.write_text(service_text, encoding="utf-8")
    timer_path.write_text(timer_text, encoding="utf-8")
    _systemctl(run, "daemon-reload")
    _systemctl(run, "enable", "--now", UNIT_TIMER)
    return result


def uninstall_timer(*, directory: Path | None = None, run: RunFn = subprocess.run) -> list[Path]:
    target = Path(directory) if directory is not None else systemd_dir()
    removed: list[Path] = []
    _systemctl(run, "disable", "--now", UNIT_TIMER)
    for path in (target / TIMER_NAME, target / SERVICE_NAME):
        if path.exists():
            path.unlink()
            removed.append(path)
    _systemctl(run, "daemon-reload")
    return removed


def timer_status(
    *, directory: Path | None = None, run: RunFn = subprocess.run
) -> dict[str, str | bool | None]:
    """Estado legible para la GUI y `ytm-dl timer status`."""
    target = Path(directory) if directory is not None else systemd_dir()
    installed = (target / TIMER_NAME).exists()
    info: dict[str, str | bool | None] = {
        "installed": installed,
        "enabled": False,
        "next": None,
        "last": None,
    }
    if not installed:
        return info
    enabled = _systemctl(run, "is-enabled", UNIT_TIMER)
    if enabled is not None:
        info["enabled"] = enabled.stdout.strip() in {"enabled", "static"}
    shown = _systemctl(
        run,
        "show",
        UNIT_TIMER,
        "-p",
        "NextElapseUSecRealtime",
        "-p",
        "LastTriggerUSec",
        "--value",
    )
    if shown is not None:
        lines = [line.strip() for line in shown.stdout.splitlines() if line.strip()]
        if lines and lines[0] not in {"0", "n/a"}:
            info["next"] = lines[0]
        if len(lines) > 1 and lines[1] not in {"0", "n/a"}:
            info["last"] = lines[1]
    return info


__all__ = [
    "RANDOMIZED_DELAY",
    "SERVICE_NAME",
    "TIMER_NAME",
    "UNIT_TIMER",
    "TimerInstall",
    "build_units",
    "calendar_for",
    "config_home",
    "install_timer",
    "systemd_dir",
    "timer_status",
    "uninstall_timer",
]
