"""GUI opcional en PySide6 (fase 6).

La CLI no importa este paquete: `ytm-dl gui` y `ytm-dl-gui` cargan PySide6 de
forma diferida. Sin PySide6 instalado, la CLI sigue funcionando y este `main`
devuelve un error claro.
"""

from __future__ import annotations

import sys
from collections.abc import Sequence


def main(argv: Sequence[str] | None = None) -> int:
    """Punto de entrada de `ytm-dl-gui` (importa PySide6 en el último momento)."""
    try:
        from ytm_dl.gui.app import main as app_main
    except ImportError as exc:  # pragma: no cover - depende del entorno
        print(
            'error: la interfaz gráfica necesita PySide6; instálalo con: pip install -e ".[gui]"',
            file=sys.stderr,
        )
        print(f"detalle: {exc}", file=sys.stderr)
        return 1
    return app_main(argv)


__all__ = ["main"]
