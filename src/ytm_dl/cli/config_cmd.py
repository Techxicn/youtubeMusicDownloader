"""Comandos `ytm-dl config ...`."""

from __future__ import annotations

import sys

from ytm_dl.config import (
    CONFIG_FIELDS,
    ORIGIN_FILE,
    Config,
    ConfigError,
    ConfigExistsError,
    config_path,
    load_config,
    write_config,
)


def _format_value(value: object) -> str:
    if isinstance(value, bool):
        return "sí" if value else "no"
    return str(value)


def cmd_config_init(*, force: bool = False) -> int:
    """Crea `config.toml` con los valores por defecto."""
    target = config_path()
    try:
        written = write_config(Config(), target, force=force)
    except ConfigExistsError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    print(f"Configuración escrita en {written}")
    return 0


def cmd_config_show() -> int:
    """Muestra la configuración efectiva y el origen de cada valor."""
    try:
        loaded = load_config()
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    state = "existe" if loaded.exists else "no existe: se usan los valores por defecto"
    print(f"Archivo de configuración: {loaded.path} ({state})")

    values = {name: _format_value(getattr(loaded.config, name)) for name in CONFIG_FIELDS}
    width = max(len(value) for value in values.values()) + 2
    for name in CONFIG_FIELDS:
        origin = "archivo" if loaded.origin(name) == ORIGIN_FILE else "defecto"
        print(f"  {name:<17} {values[name]:<{width}}[{origin}]")
    return 0


__all__ = ["cmd_config_init", "cmd_config_show"]
