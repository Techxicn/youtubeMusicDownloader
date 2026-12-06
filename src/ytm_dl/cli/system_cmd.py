"""Comandos de integración: `desktop`, `timer` y `notify-sync`."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from ytm_dl.cli.system_helpers import gui_exec_path, ytm_exec_path
from ytm_dl.config import ConfigError, db_path, load_config
from ytm_dl.core.desktop import install_desktop, uninstall_desktop
from ytm_dl.core.notify import run_notify_sync
from ytm_dl.core.timers import install_timer, timer_status, uninstall_timer
from ytm_dl.db import initialize_database
from ytm_dl.logging_setup import get_logger

log = get_logger("cli.system")


def cmd_notify_sync(args: argparse.Namespace) -> int:
    """`notify-sync`: revisa y avisa; nunca acepta ni descarga."""
    try:
        config = load_config().config
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    conn, _before, _after = initialize_database(db_path())
    try:
        outcome = run_notify_sync(conn, config)
    finally:
        conn.close()
    if outcome.pending:
        print(f"Novedades pendientes: {outcome.pending}")
    if outcome.anomalies:
        for message in outcome.anomalies:
            print(f"anomalía: {message}", file=sys.stderr)
    if outcome.notified:
        print(f"Notificación enviada: {outcome.body}")
    else:
        print("Sin notificación nueva." if not outcome.pending else "Novedades ya notificadas.")
    log.debug("notify-sync: código %s, %s pendientes", outcome.code, outcome.pending)
    return outcome.code


def cmd_desktop(args: argparse.Namespace) -> int:
    if args.desktop_action == "install":
        exec_path = Path(getattr(args, "exec", None) or gui_exec_path())
        entry, icon = install_desktop(exec_path=exec_path)
        print(f"Entrada de escritorio: {entry}")
        print(f"Icono: {icon}")
        return 0
    removed = uninstall_desktop()
    if removed:
        for path in removed:
            print(f"Eliminado: {path}")
    else:
        print("No había integración de escritorio instalada.")
    return 0


def cmd_timer(args: argparse.Namespace) -> int:
    if args.timer_action == "install":
        try:
            result = install_timer(
                Path(args.exec or ytm_exec_path()),
                args.every,
                dry_run=args.dry_run,
                directory=Path(args.directory) if args.directory else None,
            )
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        print(f"Servicio: {result.service_path}")
        print(f"Timer:    {result.timer_path}")
        print(f"Calendario: {result.calendar}")
        if result.dry_run:
            print("\n--- ytm-dl-sync.service ---")
            print(result.service_text)
            print("--- ytm-dl-sync.timer ---")
            print(result.timer_text)
            print("Simulación (--dry-run): no se ha escrito ni activado nada.")
            return 0
        print("Timer activado (systemctl --user enable --now ytm-dl-sync.timer).")
        return 0

    if args.timer_action == "uninstall":
        removed = uninstall_timer(directory=Path(args.directory) if args.directory else None)
        print("Timer desactivado." if removed else "El timer no estaba instalado.")
        return 0

    status = timer_status(directory=Path(args.directory) if args.directory else None)
    print(f"Instalado: {'sí' if status['installed'] else 'no'}")
    if status["installed"]:
        print(f"Activo: {'sí' if status['enabled'] else 'no'}")
        print(f"Próxima ejecución: {status['next'] or '—'}")
        print(f"Última ejecución: {status['last'] or '—'}")
    return 0


__all__ = [
    "cmd_desktop",
    "cmd_notify_sync",
    "cmd_timer",
]
