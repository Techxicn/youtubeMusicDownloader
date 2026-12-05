"""Pruebas del logging: niveles, formato, archivo con rotación y consola."""

from __future__ import annotations

import logging
import re
from pathlib import Path

import pytest

from ytm_dl.logging_setup import (
    BACKUP_COUNT,
    MAX_BYTES,
    get_logger,
    setup_logging,
    verbosity_to_level,
)

LOGGER_NAME = "ytm_dl"


@pytest.fixture(autouse=True)
def clean_handlers() -> None:
    """Evita que los handlers de una prueba se filtren a la siguiente."""
    yield
    logger = logging.getLogger(LOGGER_NAME)
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()


def test_verbosity_mapping() -> None:
    assert verbosity_to_level(-1) == logging.WARNING
    assert verbosity_to_level(0) == logging.INFO
    assert verbosity_to_level(1) == logging.DEBUG
    assert verbosity_to_level(3) == logging.DEBUG


def test_writes_formatted_lines_to_file(tmp_path: Path) -> None:
    log_file = setup_logging(log_dir=tmp_path, verbosity=1)
    assert log_file is not None

    get_logger("prueba").debug("hola archivo")

    content = log_file.read_text(encoding="utf-8")
    assert "DEBUG" in content
    assert "ytm_dl.prueba: hola archivo" in content
    assert re.search(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}", content)


def test_default_verbosity_skips_debug_in_file(tmp_path: Path) -> None:
    log_file = setup_logging(log_dir=tmp_path, verbosity=0)
    assert log_file is not None

    logger = get_logger("prueba")
    logger.debug("no debe aparecer")
    logger.info("sí debe aparecer")

    content = log_file.read_text(encoding="utf-8")
    assert "no debe aparecer" not in content
    assert "sí debe aparecer" in content


def test_console_level_follows_verbosity(tmp_path: Path) -> None:
    import io

    quiet = io.StringIO()
    setup_logging(log_dir=tmp_path / "a", verbosity=-1, console_stream=quiet)
    get_logger("prueba").info("info silenciada")
    assert "info silenciada" not in quiet.getvalue()

    normal = io.StringIO()
    setup_logging(log_dir=tmp_path / "b", verbosity=0, console_stream=normal)
    get_logger("prueba").info("info visible")
    get_logger("prueba").debug("debug silenciado")
    output = normal.getvalue()
    assert "info visible" in output
    assert "debug silenciado" not in output

    verbose = io.StringIO()
    setup_logging(log_dir=tmp_path / "c", verbosity=1, console_stream=verbose)
    get_logger("prueba").debug("debug visible")
    assert "debug visible" in verbose.getvalue()


def test_file_handler_rotates(tmp_path: Path) -> None:
    setup_logging(log_dir=tmp_path, verbosity=0)

    handlers = [
        handler
        for handler in logging.getLogger(LOGGER_NAME).handlers
        if isinstance(handler, logging.handlers.RotatingFileHandler)
    ]

    assert len(handlers) == 1
    assert handlers[0].maxBytes == MAX_BYTES
    assert handlers[0].backupCount == BACKUP_COUNT
    assert handlers[0].baseFilename == str(tmp_path / "ytm-dl.log")


def test_unusable_log_directory_degrades_gracefully(tmp_path: Path) -> None:
    blocker = tmp_path / "archivo"
    blocker.write_text("no soy un directorio", encoding="utf-8")

    assert setup_logging(log_dir=blocker, verbosity=0) is None


def test_get_logger_uses_package_namespace() -> None:
    assert get_logger().name == LOGGER_NAME
    assert get_logger("db").name == "ytm_dl.db"
    assert get_logger("ytm_dl.db").name == "ytm_dl.db"
