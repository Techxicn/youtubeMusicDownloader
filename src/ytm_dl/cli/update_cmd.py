"""`ytm-dl update`: actualiza yt-dlp/ytmusicapi y vuelve a diagnosticar."""

from __future__ import annotations

import argparse
import importlib.metadata
import subprocess
import sys

from ytm_dl.logging_setup import get_logger

log = get_logger("cli.update")

PACKAGES = ("yt-dlp", "ytmusicapi")


def _version(package: str) -> str:
    try:
        return importlib.metadata.version(package)
    except importlib.metadata.PackageNotFoundError:
        return "no instalado"


def cmd_update(args: argparse.Namespace) -> int:
    """Actualiza las dependencias de extracción dentro del entorno actual."""
    before = {package: _version(package) for package in PACKAGES}
    print("Versiones actuales:")
    for package, version in before.items():
        print(f"  {package} {version}")

    command = [sys.executable, "-m", "pip", "install", "--upgrade", *PACKAGES]
    print("\nActualizando…")
    proc = subprocess.run(command, check=False)
    if proc.returncode != 0:
        print("error: pip no pudo actualizar las dependencias", file=sys.stderr)
        return 1

    after = {package: _version(package) for package in PACKAGES}
    print("\nVersiones después:")
    for package in PACKAGES:
        change = "" if before[package] == after[package] else " (actualizado)"
        print(f"  {package} {before[package]} → {after[package]}{change}")
    log.info("Dependencias actualizadas: %s", after)

    from ytm_dl.cli.doctor import collect_checks
    from ytm_dl.cli.main import _print_report
    from ytm_dl.config import ConfigError, load_config

    try:
        config = load_config().config
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print()
    return _print_report(collect_checks(config=config))


__all__ = ["cmd_update"]
