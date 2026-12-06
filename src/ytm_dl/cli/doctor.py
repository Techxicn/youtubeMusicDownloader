"""Diagnóstico del entorno para `ytm-dl doctor`.

Todo es inyectable (`which`, `run`, `package_version`) para poder probar la
lógica sin depender de lo que haya instalado en la máquina.
"""

from __future__ import annotations

import contextlib
import importlib.metadata
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Final
from urllib.parse import unquote

from ytm_dl.config import Config, db_path
from ytm_dl.core.runtime import MINIMAL_PATH, find_runtime
from ytm_dl.db import SCHEMA_VERSION, connect, current_version

MIN_PYTHON: Final = (3, 11)
REQUIRED_PACKAGES: Final = ("yt-dlp", "ytmusicapi", "mutagen", "Pillow")

FEDORA_FFMPEG_HINT: Final = (
    "Fedora: RPM Fusion trae el ffmpeg completo (con libopus):\n"
    "  sudo dnf install https://download1.rpmfusion.org/free/fedora/"
    "rpmfusion-free-release-$(rpm -E %fedora).noarch.rpm\n"
    "  sudo dnf install ffmpeg"
)
FEDORA_FFPROBE_HINT: Final = "Fedora: ffprobe se instala junto con ffmpeg (ver arriba)."
FEDORA_LIBOPUS_HINT: Final = (
    "El paquete ffmpeg-free de Fedora puede venir sin libopus; cambia al de RPM Fusion:\n"
    "  sudo dnf swap ffmpeg-free ffmpeg --allowerasing"
)
FEDORA_PYTHON_HINT: Final = (
    "Fedora: se requiere Python >= 3.11 (sudo dnf install python3.13) "
    "o un entorno creado con una versión reciente."
)
PACKAGES_HINT: Final = 'Reinstala las dependencias con: python -m pip install -e ".[dev]"'
DB_HINT: Final = "Ejecuta: ytm-dl db init"
JS_RUNTIME_HINT: Final = (
    "yt-dlp 2026 necesita un runtime de JavaScript (EJS) para extraer todos los formatos:\n"
    "  sudo dnf install deno        # Fedora 39+, runtime por defecto de yt-dlp\n"
    "  sudo dnf install nodejs      # alternativa que ytm-dl también habilita"
)
JS_RUNTIMES: Final = ("deno", "node")

RunFn = Callable[..., "subprocess.CompletedProcess[str]"]

_CODEC_LINE = re.compile(r"^(?P<flags>[.A-Z]{6})\s+(?P<name>\S+)")


@dataclass(frozen=True)
class CheckResult:
    """Resultado de una verificación del entorno."""

    name: str
    ok: bool
    detail: str
    hint: str | None = None
    #: Una comprobación opcional (p. ej. la GUI) no hace fallar el diagnóstico.
    optional: bool = False
    #: Advertencia: informa pero no cuenta como fallo.
    warning: bool = False


def _run_capture(binary: str, arguments: Sequence[str], run: RunFn) -> str:
    """Ejecuta un binario y devuelve su salida; lanza `OSError` si no se puede."""
    proc = run(
        [binary, *arguments],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    if proc.returncode != 0:
        raise OSError(
            f"`{Path(binary).name} {' '.join(arguments)}` falló con código {proc.returncode}"
        )
    return proc.stdout or ""


def has_libopus(codecs_output: str) -> bool:
    """Detecta el *encoder* libopus en la salida de `ffmpeg -codecs`.

    Cubre los dos formatos vistos en la práctica: la línea propia del códec
    (`A....D libopus ...`) y el listado en línea `(encoders: ... libopus ...)`.
    """
    for line in codecs_output.splitlines():
        if "libopus" not in line:
            continue
        stripped = line.strip()

        if "encoders:" in stripped:
            encoders = stripped.split("encoders:", 1)[1].split(")", 1)[0]
            if "libopus" in encoders:
                return True
            continue

        match = _CODEC_LINE.match(stripped)
        if match and match.group("name") == "libopus":
            flags = match.group("flags")
            if len(flags) > 1 and flags[1] == "E":
                return True
    return False


def _check_pyside6(
    package_version: Callable[[str], str] = importlib.metadata.version,
) -> CheckResult:
    """Presencia de PySide6 (opcional: solo hace falta para `ytm-dl gui`)."""
    try:
        version = package_version("PySide6")
    except importlib.metadata.PackageNotFoundError:
        return CheckResult(
            "PySide6 (GUI)",
            ok=False,
            detail="no instalado (opcional)",
            hint='instálalo con: pip install -e ".[gui]"',
            optional=True,
        )
    return CheckResult("PySide6 (GUI)", ok=True, detail=f"{version}")


YTLDLP_MAX_AGE_DAYS: Final = 30


def ytdlp_age_days(version: str, *, today: date | None = None) -> int | None:
    """Días desde la fecha de versión de yt-dlp (`2026.11.23`)."""
    match = re.match(r"^(\d{4})\.(\d{2})\.(\d{2})", version.strip())
    if match is None:
        return None
    try:
        released = date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
    except ValueError:
        return None
    reference = today or date.today()
    return max(0, (reference - released).days)


def _check_ytdlp_age(
    package_version: Callable[[str], str], *, today: date | None = None
) -> CheckResult | None:
    """Aviso si yt-dlp tiene más de 30 días: YouTube cambia y hay que actualizar."""
    try:
        version = package_version("yt-dlp")
    except Exception:
        return None
    days = ytdlp_age_days(version, today=today)
    if days is None or days <= YTLDLP_MAX_AGE_DAYS:
        return None
    return CheckResult(
        "yt-dlp (antigüedad)",
        ok=True,
        warning=True,
        detail=f"{version} tiene {days} días (>{YTLDLP_MAX_AGE_DAYS}); puede fallar la extracción",
        hint="Actualiza con: ytm-dl update",
    )


def _path_candidates(executable_name: str, path: str) -> list[Path]:
    """Todas las copias de un ejecutable en PATH (sin duplicados reales)."""
    seen: set[Path] = set()
    found: list[Path] = []
    for entry in path.split(os.pathsep):
        if not entry:
            continue
        candidate = Path(entry) / executable_name
        if candidate.is_file() and os.access(candidate, os.X_OK):
            try:
                key = candidate.resolve()
            except OSError:
                key = candidate
            if key not in seen:
                seen.add(key)
                found.append(candidate)
    return found


def _editable_install(package: str = "ytm-dl") -> tuple[bool, Path | None]:
    """¿El paquete en uso está instalado en modo editable y desde dónde?"""
    try:
        distribution = importlib.metadata.distribution(package)
        text = distribution.read_text("direct_url.json")
    except (importlib.metadata.PackageNotFoundError, OSError):
        return False, None
    if not text:
        return False, None
    try:
        data = json.loads(text)
    except ValueError:
        return False, None
    if not data.get("dir_info", {}).get("editable"):
        return False, None
    url = data.get("url", "")
    if url.startswith("file://"):
        return True, Path(unquote(url[len("file://") :]))
    return True, None


def _check_installation(
    *,
    executable: Path | None = None,
    python_version: Sequence[int] | None = None,
    candidates: list[Path] | None = None,
    editable: tuple[bool, Path | None] | None = None,
) -> list[CheckResult]:
    """Ejecutable en uso, su Python y copias que sobran en PATH."""
    in_use = Path(executable) if executable is not None else Path(sys.argv[0])
    with contextlib.suppress(OSError):
        in_use = in_use.resolve()
    version = ".".join(str(part) for part in (python_version or sys.version_info)[:3])
    is_editable, origin = editable if editable is not None else _editable_install()
    detail = f"{in_use} · Python {version}"
    if is_editable:
        detail += f" · editable desde {origin or 'el repositorio'}"
    checks = [CheckResult("ejecutable en uso", True, detail)]

    copies = (
        candidates
        if candidates is not None
        else _path_candidates("ytm-dl", os.environ.get("PATH", ""))
    )
    if len(copies) > 1:
        checks.append(
            CheckResult(
                "copias de ytm-dl en PATH",
                True,
                warning=True,
                detail=f"{len(copies)}: " + ", ".join(str(path) for path in copies),
                hint="Deja solo la instalada (~/.local/bin) o ajusta PATH; no se borra nada.",
            )
        )
    return checks


def _check_python(python_version: Sequence[int]) -> CheckResult:
    version = tuple(python_version[:3])
    text = ".".join(str(part) for part in version)
    minimum = ".".join(str(part) for part in MIN_PYTHON)
    if version[:2] >= MIN_PYTHON:
        return CheckResult("Python", True, f"{text} (>= {minimum})")
    return CheckResult("Python", False, f"{text} es anterior a {minimum}", FEDORA_PYTHON_HINT)


def _check_binary(
    name: str,
    *,
    which: Callable[[str], str | None],
    run: RunFn,
    hint_missing: str,
) -> tuple[CheckResult, str | None]:
    """Verifica existencia y versión de un binario; devuelve también su ruta."""
    path = which(name)
    if path is None:
        return CheckResult(name, False, f"{name} no se encontró en PATH", hint_missing), None

    try:
        output = _run_capture(path, ["-version"], run)
    except (OSError, subprocess.SubprocessError) as exc:
        return CheckResult(name, False, f"{path}: {exc}", hint_missing), path

    first_line = output.splitlines()[0].strip() if output else ""
    match = re.search(r"version\s+(\S+)", first_line)
    version = match.group(1) if match else (first_line[:60] or "versión desconocida")
    return CheckResult(name, True, f"{version} ({path})"), path


def _check_libopus(ffmpeg_path: str | None, run: RunFn) -> CheckResult:
    name = "ffmpeg libopus"
    if ffmpeg_path is None:
        return CheckResult(name, False, "no comprobable: falta ffmpeg", FEDORA_FFMPEG_HINT)
    try:
        codecs = _run_capture(ffmpeg_path, ["-hide_banner", "-codecs"], run)
    except (OSError, subprocess.SubprocessError) as exc:
        return CheckResult(name, False, f"no se pudo listar los códecs: {exc}", None)

    if has_libopus(codecs):
        return CheckResult(name, True, "encoder libopus disponible")
    return CheckResult(name, False, "ffmpeg no incluye el encoder libopus", FEDORA_LIBOPUS_HINT)


def _check_js_runtime(*, which: Callable[[str], str | None], run: RunFn) -> CheckResult:
    """yt-dlp 2026 usa EJS: sin deno o node faltan formatos."""
    name = "runtime JavaScript (yt-dlp)"
    found: list[str] = []
    for runtime in JS_RUNTIMES:
        path = which(runtime)
        if path is None:
            continue
        try:
            output = _run_capture(path, ["--version"], run)
        except (OSError, subprocess.SubprocessError) as exc:
            found.append(f"{runtime}: {exc}")
            continue
        version = output.strip().splitlines()[0] if output.strip() else "versión desconocida"
        prefix = f"{runtime} "
        if version.lower().startswith(prefix):
            version = version[len(prefix) :]
        return CheckResult(name, True, f"{runtime} {version} ({path})")
    if found:
        return CheckResult(name, False, "; ".join(found), JS_RUNTIME_HINT)
    return CheckResult(name, False, "no se encontró deno ni node en PATH", JS_RUNTIME_HINT)


def _check_js_runtime_minimal(
    *,
    minimal_path: str = MINIMAL_PATH,
    current_path: str | None = None,
) -> CheckResult:
    """El runtime debe verse sin cargar nvm/volta/asdf (GUI y systemd no lo hacen)."""
    name = "runtime JS sin shell interactivo"
    hint = (
        "sudo dnf install nodejs\n"
        "Las sesiones gráficas y systemd no cargan el PATH de nvm/volta/asdf; "
        "un node solo visible en tu shell hará fallar la revisión automática."
    )
    visible = find_runtime(path=minimal_path)
    if visible is not None:
        runtime, executable = visible
        return CheckResult(name, True, f"{runtime} {executable} (visible con PATH mínimo)")
    interactive = find_runtime(path=current_path)
    if interactive is not None:
        runtime, executable = interactive
        return CheckResult(
            name,
            True,
            warning=True,
            detail=f"{runtime} solo visible en tu shell: {executable}",
            hint=hint,
        )
    return CheckResult(
        name,
        True,
        warning=True,
        detail="no se encontró node/deno en el PATH mínimo",
        hint=hint,
    )


def _check_packages(
    package_version: Callable[[str], str],
) -> list[CheckResult]:
    results: list[CheckResult] = []
    for package in REQUIRED_PACKAGES:
        try:
            version = package_version(package)
        except importlib.metadata.PackageNotFoundError:
            results.append(CheckResult(package, False, "no instalado", PACKAGES_HINT))
        except Exception as exc:  # pragma: no cover - metadatos corruptos
            results.append(CheckResult(package, False, f"no se pudo leer la versión: {exc}", None))
        else:
            results.append(CheckResult(package, True, version))
    return results


def _check_music_dir(music_dir: Path) -> CheckResult:
    name = "directorio de música"
    path = Path(music_dir)
    hint = f'Créalo con: mkdir -p "{path}"'
    if not path.exists():
        return CheckResult(name, False, f"{path} no existe", hint)
    if not path.is_dir():
        return CheckResult(name, False, f"{path} no es un directorio", hint)
    if not os.access(path, os.W_OK | os.X_OK):
        return CheckResult(name, False, f"{path} no es escribible", f"Revisa permisos: {path}")
    return CheckResult(name, True, f"{path} (escribible)")


def _check_database(database: Path | None) -> CheckResult:
    name = "base de datos"
    path = Path(database) if database is not None else db_path()
    if not path.exists():
        return CheckResult(name, False, f"{path} no existe", DB_HINT)

    try:
        conn = connect(path)
    except (OSError, sqlite3.Error) as exc:
        return CheckResult(name, False, f"no se pudo abrir {path}: {exc}", DB_HINT)

    try:
        version = current_version(conn)
    except sqlite3.Error as exc:
        return CheckResult(name, False, f"no se pudo leer el esquema de {path}: {exc}", DB_HINT)
    finally:
        conn.close()

    if version == SCHEMA_VERSION:
        return CheckResult(name, True, f"{path} (esquema v{version})")
    if version < SCHEMA_VERSION:
        return CheckResult(
            name,
            False,
            f"{path} tiene esquema v{version}; se esperaba v{SCHEMA_VERSION}",
            DB_HINT,
        )
    return CheckResult(
        name,
        False,
        f"{path} tiene esquema v{version}, más reciente que el esperado (v{SCHEMA_VERSION})",
        "Actualiza ytm-dl para usar esta base de datos.",
    )


def collect_checks(
    *,
    config: Config,
    database: Path | None = None,
    which: Callable[[str], str | None] = shutil.which,
    run: RunFn | None = None,
    python_version: Sequence[int] | None = None,
    package_version: Callable[[str], str] = importlib.metadata.version,
) -> list[CheckResult]:
    """Ejecuta todas las verificaciones en orden y devuelve sus resultados."""
    runner: RunFn = run if run is not None else subprocess.run
    version_info = python_version if python_version is not None else sys.version_info

    checks: list[CheckResult] = [_check_python(version_info)]

    ffmpeg_result, ffmpeg_path = _check_binary(
        "ffmpeg", which=which, run=runner, hint_missing=FEDORA_FFMPEG_HINT
    )
    checks.append(ffmpeg_result)
    ffprobe_result, _ = _check_binary(
        "ffprobe", which=which, run=runner, hint_missing=FEDORA_FFPROBE_HINT
    )
    checks.append(ffprobe_result)
    checks.append(_check_libopus(ffmpeg_path, runner))
    checks.append(_check_js_runtime(which=which, run=runner))
    checks.append(_check_js_runtime_minimal())

    checks.extend(_check_installation())
    checks.extend(_check_packages(package_version))
    age_warning = _check_ytdlp_age(package_version)
    if age_warning is not None:
        checks.append(age_warning)
    checks.append(_check_pyside6(package_version))
    checks.append(_check_music_dir(config.music_dir))
    checks.append(_check_database(database))
    return checks


__all__ = [
    "MIN_PYTHON",
    "REQUIRED_PACKAGES",
    "YTLDLP_MAX_AGE_DAYS",
    "CheckResult",
    "_check_installation",
    "_check_js_runtime_minimal",
    "collect_checks",
    "has_libopus",
    "ytdlp_age_days",
]
