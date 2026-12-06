"""Punto de entrada de la CLI: `ytm-dl`.

La CLI es una capa delgada: parsea argumentos, configura logging y delega en
los comandos. No contiene lógica de negocio.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from typing import Final

from ytm_dl import __version__
from ytm_dl.cli.config_cmd import cmd_config_init, cmd_config_show
from ytm_dl.cli.db_cmd import cmd_db_backup, cmd_db_init
from ytm_dl.cli.doctor import CheckResult, collect_checks
from ytm_dl.cli.download_cmd import cmd_download
from ytm_dl.cli.library_cmd import cmd_library_playlists, cmd_library_upgrade
from ytm_dl.cli.queue_cmd import (
    cmd_queue_retry,
    cmd_queue_run,
    cmd_queue_status,
    cmd_queue_verify,
)
from ytm_dl.cli.resolve_cmd import DEFAULT_RADIO_LIMIT, cmd_resolve, positive_int
from ytm_dl.cli.sub_cmd import cmd_sub_add, cmd_sub_list, cmd_sub_remove
from ytm_dl.cli.sync_cmd import cmd_sync_entry
from ytm_dl.cli.system_cmd import cmd_desktop, cmd_notify_sync, cmd_timer
from ytm_dl.cli.update_cmd import cmd_update
from ytm_dl.config import ConfigError, load_config
from ytm_dl.logging_setup import get_logger, setup_logging

PROG: Final = "ytm-dl"


def _add_playlist_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--playlist-folder",
        choices=("off", "hardlink", "copy"),
        default=None,
        help="carpeta extra de la playlist: off, hardlink (defecto) o copy",
    )
    parser.add_argument(
        "--playlist-numbering",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="prefijo «001 - » en los nombres de la carpeta de la playlist",
    )


def _add_verbosity(parser: argparse.ArgumentParser, *, default: int | str) -> None:
    parser.add_argument(
        "-v",
        "--verbose",
        action="count",
        dest="verbose",
        default=default,
        help="más detalle (repetible: -v INFO+debug, -vv) ",
    )
    parser.add_argument(
        "-q",
        "--quiet",
        action="count",
        dest="quiet",
        default=default,
        help="menos detalle: solo advertencias y errores",
    )


def _verbosity_parent() -> argparse.ArgumentParser:
    """Permite `-v`/`-q` también después del subcomando (sin pisar el valor global)."""
    parent = argparse.ArgumentParser(add_help=False)
    parent.add_argument(
        "-v",
        "--verbose",
        action="count",
        dest="verbose",
        default=argparse.SUPPRESS,
        help=argparse.SUPPRESS,
    )
    parent.add_argument(
        "-q",
        "--quiet",
        action="count",
        dest="quiet",
        default=argparse.SUPPRESS,
        help=argparse.SUPPRESS,
    )
    return parent


def build_parser() -> argparse.ArgumentParser:
    """Construye el parser completo (público para las pruebas)."""
    parser = argparse.ArgumentParser(
        prog=PROG,
        description="Descarga música de YouTube Music en tu biblioteca local.",
    )
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {__version__}", help="muestra la versión"
    )
    _add_verbosity(parser, default=0)

    verbosity = _verbosity_parent()
    subparsers = parser.add_subparsers(dest="command", metavar="COMANDO")

    config_parser = subparsers.add_parser(
        "config", parents=[verbosity], help="gestiona config.toml"
    )
    config_actions = config_parser.add_subparsers(dest="config_action", metavar="ACCIÓN")
    config_actions.required = True

    init_parser = config_actions.add_parser(
        "init", parents=[verbosity], help="crea config.toml con los valores por defecto"
    )
    init_parser.add_argument(
        "--force", action="store_true", help="sobrescribe el archivo si ya existe"
    )
    init_parser.set_defaults(func=lambda args: cmd_config_init(force=args.force))

    show_parser = config_actions.add_parser(
        "show", parents=[verbosity], help="muestra la configuración efectiva y su origen"
    )
    show_parser.set_defaults(func=lambda args: cmd_config_show())

    db_parser = subparsers.add_parser("db", parents=[verbosity], help="gestiona la base de datos")
    db_actions = db_parser.add_subparsers(dest="db_action", metavar="ACCIÓN")
    db_actions.required = True
    db_init_parser = db_actions.add_parser(
        "init", parents=[verbosity], help="crea la base y aplica migraciones"
    )
    db_init_parser.set_defaults(func=lambda args: cmd_db_init())

    db_backup_parser = db_actions.add_parser(
        "backup", parents=[verbosity], help="copia consistente de la base de datos"
    )
    db_backup_parser.set_defaults(func=lambda args: cmd_db_backup())

    doctor_parser = subparsers.add_parser(
        "doctor", parents=[verbosity], help="diagnostica el entorno"
    )
    doctor_parser.set_defaults(func=cmd_doctor)

    resolve_parser = subparsers.add_parser(
        "resolve", parents=[verbosity], help="resuelve un enlace en una lista de pistas"
    )
    resolve_parser.add_argument("url", help="enlace de YouTube Music")
    resolve_parser.add_argument(
        "--save", action="store_true", help="guarda la fuente y las pistas como pendientes"
    )
    resolve_parser.add_argument(
        "--limit",
        type=positive_int,
        default=DEFAULT_RADIO_LIMIT,
        metavar="N",
        help=f"máximo de pistas para radios (por defecto {DEFAULT_RADIO_LIMIT})",
    )
    resolve_parser.add_argument(
        "--json", action="store_true", help="imprime solo JSON (pensado para la GUI)"
    )
    resolve_parser.add_argument(
        "--no-enrich", action="store_true", help="omite las consultas adicionales de año/álbum"
    )
    resolve_parser.set_defaults(func=cmd_resolve)

    download_parser = subparsers.add_parser(
        "download", parents=[verbosity], help="descarga y etiqueta una sola canción"
    )
    download_parser.add_argument("target", help="URL de una canción o video_id ya conocido")
    download_parser.add_argument(
        "--format",
        choices=("opus", "m4a"),
        default=None,
        help="formato preferido (por defecto, el de config.toml)",
    )
    download_parser.add_argument(
        "--dest", metavar="DIR", default=None, help="directorio de música alternativo"
    )
    download_parser.add_argument(
        "--template", metavar="T", default=None, help="plantilla de nombres para esta descarga"
    )
    _add_playlist_flags(download_parser)
    download_parser.add_argument(
        "--force", action="store_true", help="vuelve a descargar aunque ya esté hecha"
    )
    download_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="muestra formato, fuente, ruta y etiquetas sin descargar",
    )
    download_parser.add_argument(
        "--limit",
        type=positive_int,
        default=DEFAULT_RADIO_LIMIT,
        metavar="N",
        help=f"máximo de pistas al resolver radios (por defecto {DEFAULT_RADIO_LIMIT})",
    )
    download_parser.add_argument(
        "--concurrency",
        type=_concurrency,
        default=None,
        metavar="N",
        help="descargas simultáneas para listas (1–3)",
    )
    download_parser.add_argument(
        "--ignore-space",
        action="store_true",
        help="no comprobar el espacio libre antes de la cola",
    )
    download_parser.add_argument(
        "--subscribe",
        action="store_true",
        help="suscribe la playlist/álbum en vez de descargarla ahora",
    )
    download_parser.set_defaults(func=cmd_download)

    queue_parser = subparsers.add_parser("queue", help="gestiona la cola de descargas")
    queue_actions = queue_parser.add_subparsers(dest="queue_action", metavar="ACCIÓN")
    queue_actions.required = True

    run_parser = queue_actions.add_parser(
        "run", parents=[verbosity], help="procesa todas las pistas pendientes"
    )
    run_parser.add_argument(
        "--concurrency",
        type=_concurrency,
        default=None,
        metavar="N",
        help="descargas simultáneas (1–3)",
    )
    run_parser.add_argument(
        "--ignore-space", action="store_true", help="no comprobar el espacio libre"
    )
    run_parser.set_defaults(func=cmd_queue_run)

    status_parser = queue_actions.add_parser(
        "status", parents=[verbosity], help="muestra el estado de la cola"
    )
    status_parser.add_argument("--json", action="store_true", help="solo datos JSON")
    status_parser.set_defaults(func=cmd_queue_status)

    retry_parser = queue_actions.add_parser(
        "retry", parents=[verbosity], help="devuelve pistas en error a pendiente"
    )
    retry_parser.add_argument("video_ids", nargs="*", metavar="VIDEO_ID")
    retry_parser.add_argument(
        "--all-errors", action="store_true", help="todas las pistas en estado error"
    )
    retry_parser.set_defaults(func=cmd_queue_retry)

    verify_parser = queue_actions.add_parser(
        "verify", parents=[verbosity], help="comprueba que cada pista done tenga su archivo"
    )
    verify_parser.set_defaults(func=cmd_queue_verify)

    sub_parser = subparsers.add_parser("sub", help="gestiona las suscripciones")
    sub_actions = sub_parser.add_subparsers(dest="sub_action", metavar="ACCIÓN")
    sub_actions.required = True

    add_parser = sub_actions.add_parser(
        "add", parents=[verbosity], help="suscribe una playlist o un álbum"
    )
    add_parser.add_argument("url", help="enlace de la playlist o del álbum")
    add_parser.add_argument("--dest", metavar="DIR", default=None, help="carpeta de destino")
    add_parser.add_argument(
        "--format", choices=("opus", "m4a"), default=None, help="formato para esta suscripción"
    )
    add_parser.add_argument(
        "--template", metavar="T", default=None, help="plantilla de nombres para esta suscripción"
    )
    add_parser.add_argument(
        "--download-now", action="store_true", help="descarga lo que falte tras suscribirse"
    )
    add_parser.add_argument(
        "--limit",
        type=positive_int,
        default=DEFAULT_RADIO_LIMIT,
        metavar="N",
        help="máximo de pistas al resolver (por defecto 100)",
    )
    add_parser.add_argument(
        "--ignore-space", action="store_true", help="no comprobar el espacio libre"
    )
    add_parser.set_defaults(func=cmd_sub_add)

    list_parser = sub_actions.add_parser(
        "list", parents=[verbosity], help="lista las suscripciones"
    )
    list_parser.add_argument("--json", action="store_true", help="solo datos JSON")
    list_parser.set_defaults(func=cmd_sub_list)

    remove_parser = sub_actions.add_parser(
        "remove", parents=[verbosity], help="elimina una suscripción (sin borrar archivos)"
    )
    remove_parser.add_argument("target", metavar="ID|URL")
    remove_parser.set_defaults(func=cmd_sub_remove)

    sync_parser = subparsers.add_parser(
        "sync",
        parents=[verbosity],
        help="revisa suscripciones: sync [id|url] · sync suggestions|accept|dismiss",
    )
    sync_parser.add_argument(
        "args",
        nargs="*",
        metavar="ARG",
        help="id/url a revisar, o la acción (suggestions, accept, dismiss) y sus video_ids",
    )
    sync_parser.add_argument(
        "--all", action="store_true", help="todas (review) o todas las sugerencias (accept)"
    )
    sync_parser.add_argument("--yes", "-y", action="store_true", help="acepta sin preguntar")
    sync_parser.add_argument("--dry-run", action="store_true", help="no descarga ni encola nada")
    sync_parser.add_argument("--json", action="store_true", help="solo datos JSON")
    sync_parser.add_argument("--source", metavar="ID|URL", default=None, help="filtra por fuente")
    sync_parser.add_argument("--no-run", action="store_true", help="acepta pero no ejecuta la cola")
    sync_parser.set_defaults(func=cmd_sync_entry)

    library_parser = subparsers.add_parser(
        "library", help="audita y mejora la biblioteca ya descargada"
    )
    library_actions = library_parser.add_subparsers(dest="library_action", metavar="ACCIÓN")
    library_actions.required = True
    upgrade_parser = library_actions.add_parser(
        "upgrade",
        parents=[verbosity],
        help="re-descarga en audio oficial las pistas que aún eran videoclip",
    )
    upgrade_parser.add_argument(
        "--dry-run", action="store_true", help="solo informa de lo que cambiaría"
    )
    upgrade_parser.add_argument(
        "--ignore-space", action="store_true", help="no comprobar el espacio libre"
    )
    upgrade_parser.set_defaults(func=cmd_library_upgrade)

    playlists_parser = library_actions.add_parser(
        "playlists", parents=[verbosity], help="carpetas extra de playlist (enlaces y .m3u8)"
    )
    playlists_actions = playlists_parser.add_subparsers(dest="playlists_action", metavar="ACCIÓN")
    playlists_actions.required = True
    rebuild_parser = playlists_actions.add_parser(
        "rebuild", parents=[verbosity], help="crea o repara las carpetas de playlist"
    )
    rebuild_parser.add_argument("--source", type=int, default=None, metavar="ID")
    rebuild_parser.add_argument("--all", action="store_true", help="todas las playlists")
    rebuild_parser.add_argument(
        "--mode", choices=("hardlink", "copy"), default=None, help="fuerza el modo"
    )
    rebuild_parser.add_argument("--dry-run", action="store_true")
    rebuild_parser.set_defaults(func=cmd_library_playlists)

    update_parser = subparsers.add_parser(
        "update",
        parents=[verbosity],
        help="actualiza yt-dlp y ytmusicapi, y vuelve a diagnosticar",
    )
    update_parser.set_defaults(func=cmd_update)

    notify_parser = subparsers.add_parser(
        "notify-sync",
        parents=[verbosity],
        help="revisa suscripciones y avisa por notificación (no descarga)",
    )
    notify_parser.set_defaults(func=cmd_notify_sync)

    desktop_parser = subparsers.add_parser(
        "desktop", parents=[verbosity], help="instala o quita la entrada de menú y el icono"
    )
    desktop_actions = desktop_parser.add_subparsers(dest="desktop_action", metavar="ACCIÓN")
    desktop_actions.required = True
    desktop_install = desktop_actions.add_parser("install", parents=[verbosity])
    desktop_install.add_argument("--exec", default=None, help="ruta del lanzador de la GUI")
    desktop_install.set_defaults(func=cmd_desktop)
    desktop_uninstall = desktop_actions.add_parser("uninstall", parents=[verbosity])
    desktop_uninstall.set_defaults(func=cmd_desktop)

    timer_parser = subparsers.add_parser(
        "timer", parents=[verbosity], help="timer de systemd para la revisión automática"
    )
    timer_actions = timer_parser.add_subparsers(dest="timer_action", metavar="ACCIÓN")
    timer_actions.required = True
    timer_install = timer_actions.add_parser("install", parents=[verbosity])
    timer_install.add_argument(
        "--every", default="daily", help="daily, weekly o HH:MM (por defecto daily)"
    )
    timer_install.add_argument("--dry-run", action="store_true")
    timer_install.add_argument("--exec", default=None, help="ruta del ejecutable ytm-dl")
    timer_install.add_argument("--directory", default=None, help="directorio de unidades")
    timer_install.set_defaults(func=cmd_timer)
    timer_uninstall = timer_actions.add_parser("uninstall", parents=[verbosity])
    timer_uninstall.add_argument("--directory", default=None)
    timer_uninstall.set_defaults(func=cmd_timer)
    timer_status_parser = timer_actions.add_parser("status", parents=[verbosity])
    timer_status_parser.add_argument("--directory", default=None)
    timer_status_parser.set_defaults(func=cmd_timer)

    gui_parser = subparsers.add_parser(
        "gui", parents=[verbosity], help="abre la interfaz gráfica (necesita PySide6)"
    )
    gui_parser.add_argument(
        "--check",
        action="store_true",
        help="comprueba que la GUI importa y arranca en offscreen, sin abrir ventana",
    )
    gui_parser.set_defaults(func=cmd_gui)

    return parser


def cmd_gui(args: argparse.Namespace) -> int:
    """Abre la interfaz gráfica (PySide6 se importa solo aquí)."""
    from ytm_dl.gui import main as gui_main

    return gui_main(["--check"] if getattr(args, "check", False) else [])


def _concurrency(value: str) -> int:
    try:
        number = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"«{value}» no es un número entero") from exc
    if not 1 <= number <= 3:
        raise argparse.ArgumentTypeError("la concurrencia debe estar entre 1 y 3")
    return number


def _print_report(checks: Sequence[CheckResult]) -> int:
    results = list(checks)
    print("Diagnóstico de ytm-dl")
    print("-" * 22)
    for check in results:
        if check.warning:
            symbol = "⚠"
        elif check.optional and not check.ok:
            symbol = "○"
        else:
            symbol = "✔" if check.ok else "✘"
        detail = f" {check.detail}" if check.detail else ""
        print(f"{symbol} {check.name}:{detail}")
        if check.hint and (not check.ok or check.warning) and not check.optional:
            for line in check.hint.splitlines():
                print(f"    {line}")

    failures = [check for check in results if not check.ok and not check.optional]
    print()
    if failures:
        plural = "verificación" if len(failures) == 1 else "verificaciones"
        print(f"{len(failures)} {plural} con problemas.")
        return 1
    print("Todo correcto.")
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    """Diagnóstico del entorno con código de salida distinto de cero si falla algo."""
    try:
        loaded = load_config()
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    checks = collect_checks(config=loaded.config)
    if not getattr(args, "quiet", 0):
        print(f"Configuración: {loaded.path} {'(existe)' if loaded.exists else '(por defecto)'}")
        print(f"Música:        {loaded.config.music_dir}")
        print()
    return _print_report(checks)


def main(argv: Sequence[str] | None = None) -> int:
    """Entrada del script `ytm-dl`; devuelve el código de salida."""
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)

    verbosity = getattr(args, "verbose", 0) - getattr(args, "quiet", 0)
    setup_logging(verbosity=verbosity)
    log = get_logger("cli")
    log.debug("Comando: %s", " ".join(sys.argv) if argv is None else " ".join(argv))

    handler = getattr(args, "func", None)
    if handler is None:
        parser.print_help()
        return 0

    try:
        result = int(handler(args))
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        result = 1
    log.debug("Código de salida: %d", result)
    return result


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
