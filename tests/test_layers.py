"""Regla de oro: `core/` y `db/` no importan `cli/` ni `gui/`."""

from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"
PACKAGE = SRC / "ytm_dl"
FORBIDDEN = ("ytm_dl.cli", "ytm_dl.gui")


def python_files(*relative: str) -> list[Path]:
    paths: list[Path] = []
    for part in relative:
        paths.extend(sorted((PACKAGE / part).rglob("*.py")))
    return paths


def module_of(path: Path) -> str:
    parts = list(path.relative_to(PACKAGE).with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(["ytm_dl", *parts])


def imported_modules(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    package = module_of(path).split(".")
    if path.name == "__init__.py" and path.parent != PACKAGE:
        base = ".".join(package)
    else:
        base = ".".join(package[:-1])

    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                parts = base.split(".") if base else []
                if node.level > 1:
                    parts = parts[: -(node.level - 1)]
                prefix = ".".join(parts + ([node.module] if node.module else []))
                found.add(prefix)
            elif node.module:
                found.add(node.module)
    return found


@pytest.mark.parametrize("path", python_files("core", "db"), ids=lambda p: p.name)
def test_core_and_db_do_not_import_ui_or_cli(path: Path) -> None:
    offenders = {
        module
        for module in imported_modules(path)
        if any(module == forbidden or module.startswith(f"{forbidden}.") for forbidden in FORBIDDEN)
    }
    assert not offenders, (
        f"{path.relative_to(PACKAGE)} importa capas prohibidas: {sorted(offenders)}"
    )


def test_importing_core_does_not_load_cli() -> None:
    code = (
        "import sys\n"
        "import ytm_dl.core\n"
        "import ytm_dl.db\n"
        "loaded = sorted(m for m in sys.modules if m.startswith(('ytm_dl.cli', 'ytm_dl.gui')))\n"
        "assert not loaded, loaded\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stderr
