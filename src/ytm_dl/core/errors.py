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


class ResolveCancelled(ResolveError):
    """El usuario canceló la resolución (la GUI cierra la vista previa)."""


class NetworkError(ResolveError):
    """Fallo de red o del servicio remoto (posiblemente transitorio)."""


class DownloadError(YtmDlError):
    """No se pudo bajar el audio de una pista."""


class TransientDownloadError(DownloadError):
    """Fallo recuperable (red, 5xx, límite de peticiones): la cola reintentará."""


class PermanentDownloadError(DownloadError):
    """Fallo definitivo (no disponible, región, privado, sin audio): no reintentar."""


class DownloadCancelled(YtmDlError):
    """La descarga se canceló a petición del usuario (Ctrl+C inmediato)."""


class TaggerError(YtmDlError):
    """No se pudieron escribir o verificar las etiquetas."""


__all__ = [
    "DownloadCancelled",
    "DownloadError",
    "NetworkError",
    "PermanentDownloadError",
    "ResolveCancelled",
    "ResolveError",
    "TaggerError",
    "TransientDownloadError",
    "UnsupportedUrlError",
    "YtmDlError",
]
