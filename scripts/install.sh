#!/usr/bin/env bash
# Instalación reproducible de ytm-dl en Fedora (usuario, sin root salvo que aceptes).
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd -- "$SCRIPT_DIR/.." && pwd)"

PREFIX="${YTM_DL_PREFIX:-$HOME/.local/share/ytm-dl}"
BIN_DIR="${YTM_DL_BIN_DIR:-$HOME/.local/bin}"
VENV="$PREFIX/venv"
SYSTEM_PYTHON="${YTM_DL_SYSTEM_PYTHON:-/usr/bin/python3}"
ASSUME_YES="${YTM_DL_ASSUME_YES:-0}"

info()  { printf '\033[1;34m==>\033[0m %s\n' "$*"; }
ok()    { printf '\033[1;32m✔\033[0m %s\n' "$*"; }
warn()  { printf '\033[1;33m!\033[0m %s\n' "$*" >&2; }
fail()  { printf '\033[1;31m✘\033[0m %s\n' "$*" >&2; }

# ---------------------------------------------------------------- comprobaciones
check_fedora() {
  if [[ ! -r /etc/os-release ]]; then
    fail "No se pudo leer /etc/os-release; se esperaba Fedora."
    exit 1
  fi
  # shellcheck disable=SC1091
  . /etc/os-release
  if [[ "${ID:-}" != "fedora" && "${ID_LIKE:-}" != *fedora* ]]; then
    if [[ "${YTM_DL_SKIP_OS_CHECK:-0}" != "1" ]]; then
      fail "Este instalador es para Fedora (detectado: ${PRETTY_NAME:-desconocido})."
      fail "Usa YTM_DL_SKIP_OS_CHECK=1 solo si sabes lo que haces."
      exit 1
    fi
    warn "Sistema no Fedora; se continúa por YTM_DL_SKIP_OS_CHECK=1."
  fi
}

has_libopus() {
  local codecs
  codecs="$(ffmpeg -hide_banner -codecs 2>/dev/null || true)"
  grep -qi 'libopus' <<<"$codecs"
}

collect_missing() {
  MISSING=()
  [[ -x "$SYSTEM_PYTHON" ]] || MISSING+=("python3")
  "$SYSTEM_PYTHON" -c 'import venv' >/dev/null 2>&1 || MISSING+=("python3-venv (módulo venv)")
  if ! command -v node >/dev/null 2>&1 && ! command -v deno >/dev/null 2>&1; then
    MISSING+=("nodejs o deno (runtime JavaScript de yt-dlp)")
  fi
  if ! command -v ffmpeg >/dev/null 2>&1 || ! has_libopus; then
    MISSING+=("ffmpeg con libopus (RPM Fusion)")
  fi
  command -v notify-send >/dev/null 2>&1 || MISSING+=("libnotify (notify-send)")
}

dnf_instructions() {
  cat <<'EOF'
Comandos sugeridos en Fedora:

  # Python y herramientas base
  sudo dnf install python3 python3-pip

  # Runtime de JavaScript que usa yt-dlp
  sudo dnf install nodejs

  # ffmpeg completo con libopus (RPM Fusion)
  sudo dnf install https://download1.rpmfusion.org/free/fedora/rpmfusion-free-release-$(rpm -E %fedora).noarch.rpm
  sudo dnf install ffmpeg

  # Notificaciones de escritorio
  sudo dnf install libnotify
EOF
}

maybe_install_deps() {
  if [[ ${#MISSING[@]} -eq 0 ]]; then
    ok "Dependencias del sistema presentes."
    return
  fi
  warn "Faltan dependencias del sistema:"
  printf '   - %s\n' "${MISSING[@]}" >&2
  dnf_instructions >&2

  if [[ "$ASSUME_YES" == "1" ]]; then
    warn "No se ejecutará sudo automáticamente (YTM_DL_ASSUME_YES=1). Instálalas a mano y reintenta."
    exit 1
  fi
  if [[ ! -t 0 ]]; then
    warn "Sin terminal interactiva: instala las dependencias y vuelve a ejecutar."
    exit 1
  fi
  read -r -p "¿Quieres que ejecute ahora los comandos de dnf con sudo? [s/N] " answer
  case "$answer" in
    s|S|si|sí|SI|SÍ)
      sudo dnf install -y python3 python3-pip nodejs libnotify
      sudo dnf install -y https://download1.rpmfusion.org/free/fedora/rpmfusion-free-release-"$(rpm -E %fedora)".noarch.rpm || true
      sudo dnf install -y ffmpeg
      ;;
    *)
      fail "Instala las dependencias manualmente y vuelve a ejecutar este script."
      exit 1
      ;;
  esac
}

# ---------------------------------------------------------------- instalación
install_venv() {
  if [[ ! -x "$VENV/bin/python" ]]; then
    info "Creando entorno virtual en $VENV"
    "$SYSTEM_PYTHON" -m venv "$VENV"
  else
    ok "Entorno virtual ya existente (se reutiliza)."
  fi
  info "Instalando ytm-dl con la GUI (puede tardar unos minutos)…"
  "$VENV/bin/python" -m pip install --upgrade pip >/dev/null
  "$VENV/bin/python" -m pip install -e "${ROOT}[gui]"
}

link_binaries() {
  mkdir -p "$BIN_DIR"
  ln -sfn "$VENV/bin/ytm-dl" "$BIN_DIR/ytm-dl"
  ln -sfn "$VENV/bin/ytm-dl-gui" "$BIN_DIR/ytm-dl-gui"
  ok "Enlaces creados en $BIN_DIR"
  case ":$PATH:" in
    *":$BIN_DIR:"*) ;;
    *) warn "$BIN_DIR no está en PATH. Añade: export PATH=\"$BIN_DIR:\$PATH\"" ;;
  esac
}

initialise() {
  mkdir -p "$HOME/Music/ytm-dl"
  info "Configuración (no se sobrescribe si ya existe)…"
  "$VENV/bin/ytm-dl" config init || true
  info "Base de datos y migraciones (con copia previa si hace falta)…"
  "$VENV/bin/ytm-dl" db init
  info "Integración con el escritorio…"
  YTM_DL_GUI_EXEC="$BIN_DIR/ytm-dl-gui" "$VENV/bin/ytm-dl" desktop install
  info "Diagnóstico…"
  "$VENV/bin/ytm-dl" doctor
}

main() {
  check_fedora
  collect_missing
  maybe_install_deps
  install_venv
  link_binaries
  initialise
  ok "Instalación completada."
  echo
  echo "  GUI:   $BIN_DIR/ytm-dl-gui   (o 'ytm-dl gui')"
  echo "  CLI:   $BIN_DIR/ytm-dl"
  echo "  Datos: $PREFIX (BD y entorno); música en ~/Music/ytm-dl"
  echo "  Timer opcional: ytm-dl timer install --every daily"
}

main "$@"
