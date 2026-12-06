"""Configuración de logging: archivo con rotación + consola.

El archivo vive en el directorio de estado (`$XDG_STATE_HOME/ytm-dl/logs`) y
rota por tamaño; la consola usa `stderr` y un nivel ajustable con `-v`/`-q`.
"""

from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Final, TextIO

from ytm_dl.config import logs_dir
from ytm_dl.core.text import strip_ansi

LOG_FILENAME: Final = "ytm-dl.log"
MAX_BYTES: Final = 1_000_000  # 1 MB
BACKUP_COUNT: Final = 3
LOG_FORMAT: Final = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"
DATE_FORMAT: Final = "%Y-%m-%d %H:%M:%S"

_ROOT_LOGGER_NAME: Final = "ytm_dl"


class _NoAnsiFilter(logging.Filter):
    """Ningún registro acaba con secuencias de escape (consola, archivo o GUI)."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = strip_ansi(record.msg)
        if record.args:
            record.args = tuple(
                strip_ansi(arg) if isinstance(arg, str) else arg for arg in record.args
            )
        return True


def verbosity_to_level(verbosity: int) -> int:
    """Traduce `-q`/`-v` (contador) al nivel de consola."""
    if verbosity <= -1:
        return logging.WARNING
    if verbosity == 0:
        return logging.INFO
    if verbosity == 1:
        return logging.DEBUG
    return logging.DEBUG


def setup_logging(
    *,
    verbosity: int = 0,
    log_dir: Path | None = None,
    console_stream: TextIO | None = None,
    log_filename: str = LOG_FILENAME,
) -> Path | None:
    """Configura los handlers de `ytm_dl` y devuelve la ruta del archivo de log.

    Si el directorio de logs no se puede crear, sigue funcionando solo con
    consola y devuelve `None` en lugar de abortar la aplicación.
    """
    package_logger = logging.getLogger(_ROOT_LOGGER_NAME)
    package_logger.setLevel(logging.DEBUG)
    package_logger.propagate = False

    for handler in list(package_logger.handlers):
        package_logger.removeHandler(handler)
        handler.close()

    formatter = logging.Formatter(LOG_FORMAT, datefmt=DATE_FORMAT)
    no_ansi = _NoAnsiFilter()

    console_level = verbosity_to_level(verbosity)
    console = logging.StreamHandler(console_stream if console_stream is not None else sys.stderr)
    console.setLevel(console_level)
    console.setFormatter(formatter)
    console.addFilter(no_ansi)
    package_logger.addHandler(console)

    file_level = logging.DEBUG if verbosity >= 1 else logging.INFO
    target_dir = Path(log_dir) if log_dir is not None else logs_dir()
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
        log_file = target_dir / log_filename
        file_handler = RotatingFileHandler(
            log_file,
            maxBytes=MAX_BYTES,
            backupCount=BACKUP_COUNT,
            encoding="utf-8",
        )
    except OSError as exc:
        package_logger.warning("No se pudo abrir el archivo de log en %s: %s", target_dir, exc)
        return None

    file_handler.setLevel(file_level)
    file_handler.setFormatter(formatter)
    file_handler.addFilter(no_ansi)
    package_logger.addHandler(file_handler)
    return log_file


def get_logger(name: str | None = None) -> logging.Logger:
    """Logger dentro del espacio de nombres `ytm_dl`."""
    if name is None or name == _ROOT_LOGGER_NAME:
        return logging.getLogger(_ROOT_LOGGER_NAME)
    if name.startswith(f"{_ROOT_LOGGER_NAME}."):
        return logging.getLogger(name)
    return logging.getLogger(f"{_ROOT_LOGGER_NAME}.{name}")


__all__ = ["LOG_FILENAME", "get_logger", "setup_logging", "verbosity_to_level"]
