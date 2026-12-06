#!/usr/bin/env bash
# Comprobaciones previas a una release de ytm-dl.
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd -- "$SCRIPT_DIR/.." && pwd)"
cd "$ROOT"

RUN_NETWORK="${YTM_DL_RELEASE_NETWORK:-1}"
REQUIRE_TAG=0
for arg in "$@"; do
  case "$arg" in
    --fast) RUN_NETWORK=0 ;;
    --require-tag) REQUIRE_TAG=1 ;;
    -h|--help)
      echo "Uso: $0 [--fast] [--require-tag]"
      echo "  --fast         omite pytest -m network"
      echo "  --require-tag  exige que HEAD esté etiquetado con v<versión>"
      exit 0
      ;;
    *) echo "Opción desconocida: $arg" >&2; exit 2 ;;
  esac
done

PYTHON="${PYTHON:-}"
if [[ -z "$PYTHON" ]]; then
  if [[ -x "$ROOT/.venv/bin/python" ]]; then
    PYTHON="$ROOT/.venv/bin/python"
  else
    PYTHON="python3"
  fi
fi

step() { printf '\n\033[1;34m==>\033[0m %s\n' "$*"; }
fail() { printf '\033[1;31m✘\033[0m %s\n' "$*" >&2; }

step "Versión coherente (pyproject ↔ paquete)"
"$PYTHON" - <<'PY'
import pathlib
import sys
import tomllib

root = pathlib.Path.cwd()
version = tomllib.loads((root / "pyproject.toml").read_text())["project"]["version"]
sys.path.insert(0, str(root / "src"))
import ytm_dl  # noqa: E402

if ytm_dl.__version__ != version:
    print(f"✘ pyproject={version} pero ytm_dl.__version__={ytm_dl.__version__}")
    raise SystemExit(1)
print(f"✔ versión {version}")
PY

if [[ "$REQUIRE_TAG" == "1" ]]; then
  step "Etiqueta git de la versión"
  VERSION="$("$PYTHON" -c 'import tomllib,pathlib;print(tomllib.loads(pathlib.Path("pyproject.toml").read_text())["project"]["version"])')"
  TAG="$(git describe --tags --exact-match HEAD 2>/dev/null || true)"
  if [[ "$TAG" != "v$VERSION" ]]; then
    fail "HEAD no está etiquetado como v$VERSION (actual: ${TAG:-sin etiqueta})"
    exit 1
  fi
  echo "✔ $TAG"
fi

step "Ruff (lint y formato)"
"$PYTHON" -m ruff check src tests tools
"$PYTHON" -m ruff format --check src tests tools

step "Shellcheck de los scripts"
if command -v shellcheck >/dev/null 2>&1; then
  shellcheck -x scripts/*.sh
  echo "✔ shellcheck"
else
  echo "! shellcheck no está instalado; se omite"
fi

step "Suite sin red"
"$PYTHON" -m pytest -q

if [[ "$RUN_NETWORK" == "1" ]]; then
  step "Suite de red (descargas reales)"
  "$PYTHON" -m pytest -m network -q
else
  echo "! Red omitida (--fast)"
fi

step "Todo correcto"
