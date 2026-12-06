"""Comando `ytm-dl library`: auditoría y mejora de la biblioteca."""

from __future__ import annotations

import argparse
import sys
import time
from typing import Final

from ytm_dl.cli.queue_cmd import execute_queue
from ytm_dl.config import ConfigError, db_path, load_config
from ytm_dl.core.clients import YTMusicClient
from ytm_dl.core.library import (
    LibraryAudit,
    UpgradeReport,
    apply_upgrades,
    audit_library,
    find_upgrades,
)
from ytm_dl.core.playlists import rebuild
from ytm_dl.db import initialize_database
from ytm_dl.logging_setup import get_logger
from ytm_dl.models import utcnow

log = get_logger("cli.library")

MAX_LISTED: Final = 20


def render_audit(audit: LibraryAudit) -> list[str]:
    lines = [
        f"Pistas descargadas: {audit.total_done}",
        "  por tipo de vídeo: "
        + " · ".join(f"{kind} {count}" for kind, count in sorted(audit.by_type.items())),
    ]
    if audit.already_upgraded:
        lines.append(f"  ya con audio oficial (contraparte ATV): {audit.already_upgraded}")
    lines.append(f"  sospechosas de no ser el audio oficial: {len(audit.suspects)}")
    for suspect in audit.suspects[:MAX_LISTED]:
        lines.append(
            f"    - {suspect.video_id} · {suspect.artist or '—'} — {suspect.title} "
            f"({suspect.video_type})"
        )
    extra = len(audit.suspects) - MAX_LISTED
    if extra > 0:
        lines.append(f"    … y {extra} más")
    if audit.by_source:
        lines.append("  por fuente:")
        for row in audit.by_source:
            lines.append(
                f"    #{row.source_id} {row.title[:36]:<36} [{row.source_type}] "
                f"{row.video_type}: {row.total}"
            )
    return lines


def render_report(report: UpgradeReport, *, dry_run: bool) -> list[str]:
    lines: list[str] = []
    if report.candidates:
        verb = "se mejorarían" if dry_run else "se mejoran"
        lines.append(f"{len(report.candidates)} pistas {verb}:")
        for candidate in report.candidates[:MAX_LISTED]:
            track = candidate.track
            lines.append(
                f"  ↑ {track.video_id} · {track.artist or '—'} — {track.title} "
                f"({track.video_type}) → ATV {candidate.atv_id}"
            )
        extra = len(report.candidates) - MAX_LISTED
        if extra > 0:
            lines.append(f"  … y {extra} más")
    else:
        lines.append("Ninguna pista se puede mejorar.")
    if report.skipped:
        lines.append(f"{len(report.skipped)} sin alternativa:")
        for skip in report.skipped[:MAX_LISTED]:
            lines.append(
                f"  = {skip.track.video_id} · {skip.track.artist or '—'} — "
                f"{skip.track.title}: {skip.reason}"
            )
        extra = len(report.skipped) - MAX_LISTED
        if extra > 0:
            lines.append(f"  … y {extra} más")
    if report.searches:
        lines.append(f"Búsquedas: {report.searches} · fallos de red: {report.failures}")
    return lines


def cmd_library_upgrade(args: argparse.Namespace) -> int:
    try:
        config = load_config().config
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    conn, _before, _after = initialize_database(db_path())
    try:
        audit = audit_library(conn)
        for line in render_audit(audit):
            print(line)
        if not audit.suspects:
            print("\nNada que revisar: todas las pistas descargadas son audio oficial.")
            return 0

        print()
        api = YTMusicClient()
        pause_s = max(0.2, float(config.pause_min_s) * 0.25)

        def pause() -> None:
            time.sleep(pause_s)

        report = find_upgrades(conn, api, pause=pause)
        for line in render_report(report, dry_run=args.dry_run):
            print(line)

        if args.dry_run:
            print("\nSimulación (--dry-run): no se ha modificado nada.")
            return 0
        if not report.candidates:
            return 0

        requeued = apply_upgrades(conn, report.candidates, when=utcnow())
        print(f"\nRe-descargando {len(requeued)} pistas con su audio oficial…")
        return execute_queue(
            conn, config, video_ids=tuple(requeued), ignore_space=args.ignore_space
        )
    finally:
        conn.close()


__all__ = ["cmd_library_upgrade", "render_audit", "render_report"]


def cmd_library_playlists(args: argparse.Namespace) -> int:
    """`library playlists rebuild`: crea o repara las carpetas de playlist."""
    try:
        config = load_config().config
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if args.source is None and not args.all:
        print("error: indica --source ID o --all", file=sys.stderr)
        return 2

    conn, _before, _after = initialize_database(db_path())
    try:
        reports = rebuild(
            conn,
            config,
            source_id=args.source,
            mode=args.mode,
            dry_run=args.dry_run,
        )
        if not reports:
            print("No hay playlists que requieran carpeta.")
            return 0
        total_mib = 0.0
        for report in reports:
            header = f"#{report.source_id} {report.title or '(sin título)'} · {report.folder}"
            print(header)
            if report.dry_run:
                print(
                    f"  {report.linked} enlaces por crear · {report.entries} pistas en el .m3u8"
                    + (f" · {format_mib(report.bytes_written)}" if report.bytes_written else "")
                )
            else:
                print(
                    f"  enlaces nuevos: {report.linked} · copias: {report.copied} · "
                    f"reparados: {report.repaired} · sin cambios: {report.unchanged}"
                )
            if report.m3u8 is not None:
                print(f"  lista: {report.m3u8.name} ({report.entries} entradas)")
            if report.missing:
                print(f"  aviso: {report.missing} pistas sin archivo (no se enlazan)")
            for problem in report.skipped[:5]:
                print(f"  aviso: {problem}")
            total_mib += report.bytes_written / (1024 * 1024)
        if args.dry_run:
            print(
                f"\nSimulación (--dry-run): {total_mib:.1f} MiB adicionales. No se ha creado nada."
            )
        else:
            print(f"\nCarpetas de playlist listas · {total_mib:.1f} MiB copiados.")
        return 0
    finally:
        conn.close()


def format_mib(value: int) -> str:
    return f"{value / (1024 * 1024):.1f} MiB"
