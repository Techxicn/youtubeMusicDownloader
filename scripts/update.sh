#!/usr/bin/env bash
# Actualiza las dependencias de extracción y el proyecto dentro del entorno instalado.
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd -- "$SCRIPT_DIR/.." && pwd)"
PREFIX="${YTM_DL_PREFIX:-$HOME/.local/share/ytm-dl}"
VENV="$PREFIX/venv"

info() { printf '\033[1;34m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m!\033[0m %s\n' "$*" >&2; }

if [[ ! -x "$VENV/bin/python" ]]; then
  warn "No hay entorno en $VENV. Ejecuta primero scripts/install.sh."
  exit 1
fi

versions() {
  "$VENV/bin/python" - <<'EOF'
import importlib.metadata
for name in ("yt-dlp", "ytmusicapi"):
    try:
        print(f"  {name} {importlib.metadata.version(name)}")
    except importlib.metadata.PackageNotFoundError:
        print(f"  {name} no instalado")
EOF
}

echo "Antes:"
versions

info "Actualizando yt-dlp y ytmusicapi…"
"$VENV/bin/python" -m pip install --upgrade yt-dlp ytmusicapi

if [[ -f "$ROOT/pyproject.toml" ]]; then
  info "Reinstalando ytm-dl desde $ROOT…"
  "$VENV/bin/python" -m pip install -e "${ROOT}[gui]"
fi

echo
echo "Después:"
versions
echo
info "Diagnóstico posterior:"
"$VENV/bin/ytm-dl" doctor
