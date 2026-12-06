"""GUI opcional en PySide6 (fase 6).

La CLI no importa este paquete: `ytm-dl gui` y `ytm-dl-gui` cargan PySide6 de
forma diferida. Solo la ausencia real de PySide6 muestra el mensaje de
instalación; cualquier otro ImportError enseña su traza (un fallo de empaquetado
no debe disfrazarse de «falta PySide6»).
"""

from __future__ import annotations

import os
import sys
import traceback
from collections.abc import Sequence

INSTALL_HINT = 'error: falta PySide6; instálalo con: pip install -e ".[gui]"'


def _qt_module_missing(exc: BaseException) -> bool:
    """¿El error es exactamente que PySide6/shiboken6 no está instalado?"""
    if not isinstance(exc, ModuleNotFoundError):
        return False
    name = (exc.name or "").split(".")[0]
    return name in {"PySide6", "shiboken6"}


def report_import_error(exc: BaseException) -> int:
    """Mensaje correcto según la causa; siempre devuelve 1."""
    if _qt_module_missing(exc):
        print(INSTALL_HINT, file=sys.stderr)
        print(f"detalle: {exc}", file=sys.stderr)
        return 1
    print("error: no se pudo importar la GUI (el problema no es PySide6):", file=sys.stderr)
    traceback.print_exception(type(exc), exc, exc.__traceback__, file=sys.stderr)
    return 1


def main(argv: Sequence[str] | None = None) -> int:
    """Punto de entrada de `ytm-dl-gui` y de `ytm-dl gui`."""
    args = list(sys.argv[1:] if argv is None else argv)
    if "--check" in args:
        return check()
    try:
        from ytm_dl.gui.app import main as app_main
    except BaseException as exc:
        return report_import_error(exc)
    return app_main([])


def check() -> int:
    """Arranca la GUI en `offscreen`, la cierra y devuelve 0 o el error real."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    try:
        from PySide6.QtCore import qVersion
        from PySide6.QtWidgets import QApplication

        from ytm_dl.config import load_config
        from ytm_dl.gui.icon import app_icon
        from ytm_dl.gui.main_window import MainWindow
    except BaseException as exc:
        return report_import_error(exc)

    try:
        app = QApplication.instance() or QApplication([])
        app.setApplicationName("ytm-dl")
        app.setDesktopFileName("ytm-dl")
        app.setWindowIcon(app_icon())
        config = load_config().config
        window = MainWindow(config)
        print(
            f"GUI OK · Qt {qVersion()} · plataforma {app.platformName()} · "
            f"ventana «{window.windowTitle()}» · icono "
            f"{'sí' if not app.windowIcon().isNull() else 'no'}"
        )
        window.close()
        return 0
    except BaseException:
        traceback.print_exc()
        return 1


__all__ = ["INSTALL_HINT", "check", "main", "report_import_error"]
