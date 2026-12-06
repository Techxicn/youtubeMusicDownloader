"""Icono de la aplicación a partir del SVG incluido (sin depender del tema)."""

from __future__ import annotations

from PySide6.QtCore import QByteArray, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

from ytm_dl.core.desktop import icon_bytes


def app_icon() -> QIcon:
    """QPixmap renderizado desde el SVG propio en varios tamaños."""
    data = icon_bytes()
    renderer = QSvgRenderer(QByteArray(data))
    icon = QIcon()
    if renderer.isValid():
        for size in (16, 24, 32, 48, 64, 128, 256):
            pixmap = QPixmap(size, size)
            pixmap.fill(Qt.GlobalColor.transparent)
            painter = QPainter(pixmap)
            try:
                renderer.render(painter)
            finally:
                painter.end()
            icon.addPixmap(pixmap)
    return icon


__all__ = ["app_icon"]
