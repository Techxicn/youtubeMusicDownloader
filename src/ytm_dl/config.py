"""Configuración de ytm-dl: rutas XDG, lectura de `config.toml` y validación.

Reglas:

* Las rutas se resuelven en cada llamada (no en constantes de módulo) para que
  `XDG_CONFIG_HOME`, `XDG_DATA_HOME` y `XDG_STATE_HOME` se respeten siempre.
* Si no hay archivo de configuración se usan los valores por defecto **sin
  crear nada**; el archivo solo aparece al ejecutar `ytm-dl config init`.
* La escritura de TOML es manual: la estructura es plana y no queremos añadir
  dependencias (ni `tomli-w` ni similares).
"""

from __future__ import annotations

import json
import os
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from string import Formatter
from typing import Any, Final

APP_NAME: Final = "ytm-dl"
CONFIG_FILENAME: Final = "config.toml"
DB_FILENAME: Final = "ytm-dl.db"

DEFAULT_FILENAME_TEMPLATE: Final = "{album_artist}/{album} ({year})/{track:02d} - {title}"
SUPPORTED_AUDIO_FORMATS: Final = ("opus", "m4a")
#: Modos de la carpeta extra de cada playlist (fase 6b).
PLAYLIST_FOLDERS: Final = ("off", "hardlink", "copy")
DEFAULT_PLAYLIST_FOLDER: Final = "hardlink"
MIN_CONCURRENCY: Final = 1
MAX_CONCURRENCY: Final = 3
MAX_RETRIES_LIMIT: Final = 10

# Campos de la plantilla de nombres admitidos por la fase 3 (etiquetado).
TEMPLATE_FIELDS: Final = (
    "album_artist",
    "artist",
    "album",
    "year",
    "track",
    "title",
    "video_id",
)

# Orden en el que `config show` presenta los valores.
CONFIG_FIELDS: Final = (
    "music_dir",
    "filename_template",
    "concurrency",
    "pause_min_s",
    "pause_max_s",
    "audio_format",
    "max_retries",
    "playlist_folder",
    "playlist_numbering",
)

ORIGIN_DEFAULT: Final = "defecto"
ORIGIN_FILE: Final = "archivo"

CONFIG_KEYS: Final = frozenset(CONFIG_FIELDS)


class ConfigError(Exception):
    """Configuración inválida o ilegible."""


class ConfigExistsError(ConfigError):
    """El archivo de configuración ya existe y no se pidió sobrescribirlo."""


# --------------------------------------------------------------------------- #
# Rutas XDG
# --------------------------------------------------------------------------- #


def _xdg_dir(variable: str, default_parts: tuple[str, ...]) -> Path:
    raw = os.environ.get(variable, "").strip()
    if raw:
        return Path(raw).expanduser()
    return Path.home().joinpath(*default_parts)


def config_dir() -> Path:
    """`$XDG_CONFIG_HOME/ytm-dl` (por defecto `~/.config/ytm-dl`)."""
    return _xdg_dir("XDG_CONFIG_HOME", (".config",)) / APP_NAME


def config_path() -> Path:
    """Ruta del archivo `config.toml`."""
    return config_dir() / CONFIG_FILENAME


def data_dir() -> Path:
    """`$XDG_DATA_HOME/ytm-dl` (por defecto `~/.local/share/ytm-dl`)."""
    return _xdg_dir("XDG_DATA_HOME", (".local", "share")) / APP_NAME


def db_path() -> Path:
    """Ruta de la base de datos SQLite."""
    return data_dir() / DB_FILENAME


def state_dir() -> Path:
    """`$XDG_STATE_HOME/ytm-dl` (por defecto `~/.local/state/ytm-dl`)."""
    return _xdg_dir("XDG_STATE_HOME", (".local", "state")) / APP_NAME


def logs_dir() -> Path:
    """Directorio de logs rotados."""
    return state_dir() / "logs"


def default_music_dir() -> Path:
    """Directorio de destino por defecto: `~/Music/ytm-dl`."""
    return Path.home() / "Music" / APP_NAME


# --------------------------------------------------------------------------- #
# Modelo de configuración
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class Config:
    """Configuración efectiva de la aplicación (valores ya validados)."""

    music_dir: Path = field(default_factory=default_music_dir)
    filename_template: str = DEFAULT_FILENAME_TEMPLATE
    concurrency: int = 2
    pause_min_s: float = 1.0
    pause_max_s: float = 4.0
    audio_format: str = "opus"
    max_retries: int = 3
    #: Carpeta extra por playlist: `off`, `hardlink` (por defecto) o `copy`.
    playlist_folder: str = DEFAULT_PLAYLIST_FOLDER
    #: Prefijo numérico `001 - ` en la carpeta de la playlist.
    playlist_numbering: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.music_dir, Path):
            object.__setattr__(self, "music_dir", Path(self.music_dir).expanduser())
        self.validate()

    def validate(self) -> None:
        """Comprueba todas las invariantes; lanza `ConfigError` con el detalle."""
        music_dir = self.music_dir
        if not str(music_dir).strip():
            raise ConfigError("music_dir no puede estar vacío")
        if not music_dir.is_absolute():
            raise ConfigError(
                f"music_dir debe ser una ruta absoluta (valor recibido: {music_dir}); "
                "usa una ruta que empiece por '/' o por '~'"
            )

        self._validate_template()

        if isinstance(self.concurrency, bool) or not isinstance(self.concurrency, int):
            raise ConfigError(
                f"concurrency debe ser un entero (valor recibido: {self.concurrency!r})"
            )
        if not MIN_CONCURRENCY <= self.concurrency <= MAX_CONCURRENCY:
            raise ConfigError(
                f"concurrency debe estar entre {MIN_CONCURRENCY} y {MAX_CONCURRENCY} "
                f"(valor recibido: {self.concurrency}); se recomienda 2 para no abusar del servidor"
            )

        for name, value in (("pause_min_s", self.pause_min_s), ("pause_max_s", self.pause_max_s)):
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ConfigError(
                    f"{name} debe ser un número en segundos (valor recibido: {value!r})"
                )
            if value < 0:
                raise ConfigError(f"{name} no puede ser negativo (valor recibido: {value})")
        if self.pause_max_s < self.pause_min_s:
            raise ConfigError(
                "pause_max_s debe ser mayor o igual que pause_min_s "
                f"(recibido: {self.pause_min_s}–{self.pause_max_s})"
            )

        if self.audio_format not in SUPPORTED_AUDIO_FORMATS:
            allowed = ", ".join(SUPPORTED_AUDIO_FORMATS)
            raise ConfigError(
                f"audio_format debe ser uno de: {allowed} (valor recibido: {self.audio_format!r})"
            )

        if isinstance(self.max_retries, bool) or not isinstance(self.max_retries, int):
            raise ConfigError(
                f"max_retries debe ser un entero (valor recibido: {self.max_retries!r})"
            )
        if not 0 <= self.max_retries <= MAX_RETRIES_LIMIT:
            raise ConfigError(
                f"max_retries debe estar entre 0 y {MAX_RETRIES_LIMIT} "
                f"(valor recibido: {self.max_retries})"
            )

        if self.playlist_folder not in PLAYLIST_FOLDERS:
            allowed = ", ".join(PLAYLIST_FOLDERS)
            raise ConfigError(
                f"playlist_folder debe ser uno de: {allowed} "
                f"(valor recibido: {self.playlist_folder!r})"
            )
        if not isinstance(self.playlist_numbering, bool):
            raise ConfigError("playlist_numbering debe ser true o false en config.toml")

    def _validate_template(self) -> None:
        template = self.filename_template
        if not isinstance(template, str) or not template.strip():
            raise ConfigError("filename_template no puede estar vacío")

        fields: list[str] = []
        try:
            for _literal, field_name, _spec, _conv in Formatter().parse(template):
                if field_name:
                    fields.append(field_name)
        except ValueError as exc:  # llaves desbalanceadas o mal formadas
            raise ConfigError(f"filename_template no es válido: {exc}") from exc

        unknown = sorted(set(fields) - set(TEMPLATE_FIELDS))
        if unknown:
            allowed = ", ".join(TEMPLATE_FIELDS)
            raise ConfigError(
                f"filename_template usa campos desconocidos: {', '.join(unknown)}; "
                f"los permitidos son: {allowed}"
            )
        if "title" not in fields:
            raise ConfigError("filename_template debe incluir el campo {title}")


@dataclass(frozen=True)
class LoadedConfig:
    """Configuración efectiva junto al origen de cada valor."""

    config: Config
    path: Path
    origins: Mapping[str, str] = field(default_factory=dict)
    exists: bool = False

    def origin(self, field_name: str) -> str:
        return self.origins.get(field_name, ORIGIN_DEFAULT)


# --------------------------------------------------------------------------- #
# Lectura y escritura
# --------------------------------------------------------------------------- #


def _expect_int(name: str, value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(f"{name} debe ser un entero en config.toml (valor recibido: {value!r})")
    return value


def _expect_float(name: str, value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"{name} debe ser un número en config.toml (valor recibido: {value!r})")
    return float(value)


def _expect_str(name: str, value: Any) -> str:
    if not isinstance(value, str):
        raise ConfigError(f"{name} debe ser texto en config.toml (valor recibido: {value!r})")
    return value


def _expect_bool(name: str, value: Any) -> bool:
    if not isinstance(value, bool):
        raise ConfigError(
            f"{name} debe ser true o false en config.toml (valor recibido: {value!r})"
        )
    return value


def _expect_path(name: str, value: Any) -> Path:
    text = _expect_str(name, value)
    if not text.strip():
        raise ConfigError(f"{name} no puede estar vacío en config.toml")
    return Path(text).expanduser()


_CONVERTERS = {
    "music_dir": _expect_path,
    "filename_template": _expect_str,
    "concurrency": _expect_int,
    "pause_min_s": _expect_float,
    "pause_max_s": _expect_float,
    "audio_format": _expect_str,
    "max_retries": _expect_int,
    "playlist_folder": _expect_str,
    "playlist_numbering": _expect_bool,
}


def parse_config_data(data: Mapping[str, Any]) -> tuple[Config, dict[str, str]]:
    """Construye `Config` a partir de un diccionario ya leído del TOML."""
    unknown = sorted(set(data) - CONFIG_KEYS)
    if unknown:
        allowed = ", ".join(CONFIG_FIELDS)
        raise ConfigError(
            f"claves desconocidas en config.toml: {', '.join(unknown)}; "
            f"las admitidas son: {allowed}"
        )

    overrides: dict[str, Any] = {}
    origins: dict[str, str] = {}
    for name, converter in _CONVERTERS.items():
        if name in data:
            overrides[name] = converter(name, data[name])
            origins[name] = ORIGIN_FILE

    try:
        config = Config(**overrides)
    except TypeError as exc:  # pragma: no cover - protegido por el filtro de claves
        raise ConfigError(f"config.toml no es válido: {exc}") from exc
    return config, origins


def load_config(path: Path | None = None) -> LoadedConfig:
    """Carga la configuración; sin archivo devuelve los valores por defecto."""
    target = Path(path).expanduser() if path is not None else config_path()

    if not target.exists():
        return LoadedConfig(config=Config(), path=target, origins={}, exists=False)

    try:
        raw_text = target.read_text(encoding="utf-8")
    except OSError as exc:
        raise ConfigError(f"no se pudo leer {target}: {exc}") from exc

    try:
        data = tomllib.loads(raw_text)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{target} no es TOML válido: {exc}") from exc

    config, origins = parse_config_data(data)
    return LoadedConfig(config=config, path=target, origins=origins, exists=True)


def _toml_string(value: str) -> str:
    # Los escapes de JSON son un subconjunto válido de las cadenas básicas de TOML.
    return json.dumps(value, ensure_ascii=False)


def _toml_float(value: float) -> str:
    text = repr(float(value))
    return text if "." in text else f"{text}.0"


def render_toml(config: Config) -> str:
    """Genera el texto de `config.toml` a mano (sin dependencias de escritura)."""
    return (
        "# Configuración de ytm-dl\n"
        "# Generado por `ytm-dl config init`; edítalo a mano o bórralo para volver\n"
        "# a los valores por defecto. Los cambios se aplican en la siguiente ejecución.\n"
        "\n"
        "# Directorio donde se guarda la música (ruta absoluta; admite ~).\n"
        f"music_dir = {_toml_string(str(config.music_dir))}\n"
        "\n"
        "# Plantilla de nombres relativa a music_dir. Campos: "
        f"{', '.join(TEMPLATE_FIELDS)}.\n"
        f"filename_template = {_toml_string(config.filename_template)}\n"
        "\n"
        f"# Descargas simultáneas: {MIN_CONCURRENCY}–{MAX_CONCURRENCY} (2 recomendado).\n"
        f"concurrency = {config.concurrency}\n"
        "\n"
        "# Pausa aleatoria entre descargas, en segundos.\n"
        f"pause_min_s = {_toml_float(config.pause_min_s)}\n"
        f"pause_max_s = {_toml_float(config.pause_max_s)}\n"
        "\n"
        f'# Formato de audio: "opus" (preferido) o "m4a". Sin recodificar.\n'
        f"audio_format = {_toml_string(config.audio_format)}\n"
        "\n"
        "# Reintentos por canción antes de marcarla como error.\n"
        f"max_retries = {config.max_retries}\n"
    )


def save_config(config: Config, path: Path | None = None) -> Path:
    """Escribe la configuración sobrescribiendo de forma atómica (GUI).

    Se escribe en un temporal dentro del mismo directorio y se renombra, así un
    fallo no deja un `config.toml` a medias. `config` ya está validada.
    """
    target = Path(path).expanduser() if path is not None else config_path()
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(f".{target.name}.tmp")
        temporary.write_text(render_toml(config), encoding="utf-8")
        os.replace(temporary, target)
    except OSError as exc:
        raise ConfigError(f"no se pudo escribir {target}: {exc}") from exc
    return target


def write_config(config: Config, path: Path | None = None, *, force: bool = False) -> Path:
    """Escribe `config.toml` con `config`; no sobrescribe si existe salvo `force`."""
    target = Path(path).expanduser() if path is not None else config_path()
    if target.exists() and not force:
        raise ConfigExistsError(f"ya existe {target}; usa --force para sobrescribirlo")
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(render_toml(config), encoding="utf-8")
    except OSError as exc:
        raise ConfigError(f"no se pudo escribir {target}: {exc}") from exc
    return target


__all__ = [
    "APP_NAME",
    "CONFIG_FIELDS",
    "DEFAULT_FILENAME_TEMPLATE",
    "DEFAULT_PLAYLIST_FOLDER",
    "MAX_CONCURRENCY",
    "MIN_CONCURRENCY",
    "ORIGIN_DEFAULT",
    "ORIGIN_FILE",
    "PLAYLIST_FOLDERS",
    "SUPPORTED_AUDIO_FORMATS",
    "TEMPLATE_FIELDS",
    "Config",
    "ConfigError",
    "ConfigExistsError",
    "LoadedConfig",
    "config_dir",
    "config_path",
    "data_dir",
    "db_path",
    "default_music_dir",
    "load_config",
    "logs_dir",
    "parse_config_data",
    "render_toml",
    "save_config",
    "state_dir",
    "write_config",
]
