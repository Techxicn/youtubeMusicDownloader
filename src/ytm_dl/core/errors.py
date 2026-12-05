"""Excepciones propias del núcleo de ytm-dl.

La CLI las captura en el borde y las convierte en mensaje + código de salida;
`core/` nunca imprime ni llama a `sys.exit`.
"""

from __future__ import annotations


class YtmDlError(Exception):
    """Base de todos los errores controlados de la aplicación."""


class ResolveError(YtmDlError):
    """No se pudo resolver el enlace en una lista de pistas."""


class UnsupportedUrlError(ResolveError):
    """La URL no es de un tipo que sepamos resolver."""


class NetworkError(ResolveError):
    """Fallo de red o del servicio remoto (posiblemente transitorio)."""


__all__ = ["NetworkError", "ResolveError", "UnsupportedUrlError", "YtmDlError"]
