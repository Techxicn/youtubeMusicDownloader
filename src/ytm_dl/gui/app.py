"""Arranque de la GUI: QApplication, configuración, ventanas y cierre."""

from __future__ import annotations

import sys
from collections.abc import Sequence

from ytm_dl.config import ConfigError, load_config
from ytm_dl.gui import strings
from ytm_dl.logging_setup import get_logger, setup_logging


def main(argv: Sequence[str] | None = None) -> int:
    """Punto de entrada de `ytm-dl gui` / `ytm-dl-gui`."""
    try:
        from PySide6.QtWidgets import QApplication, QMessageBox
    except ImportError as exc:  # pragma: no cover - entorno sin extra gui
        print(
            'error: falta PySide6; instálalo con: pip install -e ".[gui]"',
            file=sys.stderr,
        )
        print(f"detalle: {exc}", file=sys.stderr)
        return 1

    from ytm_dl.gui.icon import app_icon
    from ytm_dl.gui.main_window import MainWindow

    app = QApplication.instance() or QApplication(list(argv) if argv else sys.argv[:1])
    app.setApplicationName(strings.APP_NAME)
    app.setApplicationDisplayName(strings.APP_NAME)
    app.setOrganizationName(strings.APP_NAME)
    # Wayland asocia la ventana con ytm-dl.desktop (icono y entrada de menú).
    app.setDesktopFileName(strings.APP_NAME)
    app.setWindowIcon(app_icon())

    setup_logging(verbosity=0)
    log = get_logger("gui")

    try:
        loaded = load_config()
    except ConfigError as exc:
        QMessageBox.critical(None, strings.ERROR_TITLE, str(exc))
        log.error("Configuración inválida: %s", exc)
        return 1

    window = MainWindow(loaded.config)
    window.show()
    log.info("GUI abierta con la configuración de %s", loaded.path)
    return int(app.exec())


__all__ = ["main"]
