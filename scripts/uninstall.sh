#!/usr/bin/env bash
# Desinstala ytm-dl del usuario. Nunca toca música, BD ni configuración por defecto.
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/shellenv.sh
. "$SCRIPT_DIR/shellenv.sh"

PREFIX="${YTM_DL_PREFIX:-$HOME/.local/share/ytm-dl}"
BIN_DIR="${YTM_DL_BIN_DIR:-$HOME/.local/bin}"
VENV="$PREFIX/venv"
CONFIG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/ytm-dl"
STATE_DIR="${XDG_STATE_HOME:-$HOME/.local/state}/ytm-dl"

PURGE=0
for arg in "$@"; do
  case "$arg" in
    --purge-data) PURGE=1 ;;
    -h|--help)
      echo "Uso: $0 [--purge-data]"
      echo "  --purge-data  borra también BD, copias, configuración y estado (pide confirmación)"
      exit 0
      ;;
    *)
      echo "Opción desconocida: $arg" >&2
      exit 2
      ;;
  esac
done

info() { printf '\033[1;34m==>\033[0m %s\n' "$*"; }

if [[ "$PURGE" == "1" ]]; then
  echo "Se borrarán la base de datos, las copias de seguridad, la configuración y el estado."
  echo "La MÚSICA NO se borra nunca."
  read -r -p "Escribe BORRAR para confirmar: " answer
  if [[ "$answer" != "BORRAR" ]]; then
    echo "Cancelado: no se ha modificado nada."
    exit 1
  fi
fi

if [[ -x "$VENV/bin/ytm-dl" ]]; then
  info "Desactivando timer (si existe)…"
  "$VENV/bin/ytm-dl" timer uninstall >/dev/null 2>&1 || true
  info "Quitando entrada de escritorio e icono…"
  "$VENV/bin/ytm-dl" desktop uninstall >/dev/null 2>&1 || true
fi

info "Eliminando enlaces de $BIN_DIR…"
rm -f "$BIN_DIR/ytm-dl" "$BIN_DIR/ytm-dl-gui"

info "Quitando el bloque de PATH de los archivos de arranque…"
ytm_remove_blocks
ytm_remove_environment

info "Eliminando entorno virtual $VENV…"
rm -rf "$VENV"

if [[ "$PURGE" == "1" ]]; then
  rm -rf "$PREFIX" "$CONFIG_DIR" "$STATE_DIR"
  info "Datos, configuración y estado eliminados."
else
  echo
  info "Datos conservados:"
  echo "  - Música:        ~/Music/ytm-dl (y carpetas Playlists/)"
  echo "  - Base de datos: $PREFIX/ytm-dl.db y copias en $PREFIX/backups"
  echo "  - Configuración: $CONFIG_DIR/config.toml"
  echo "  - Registros:     $STATE_DIR/logs"
  echo "  - PATH:          se ha quitado solo el bloque «# >>> ytm-dl >>>»"
  echo "Para borrarlos también: $0 --purge-data"
fi

info "ytm-dl desinstalado."
