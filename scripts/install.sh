#!/usr/bin/env bash
# Instalación reproducible de ytm-dl en Fedora (usuario, sin root salvo que aceptes).
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd -- "$SCRIPT_DIR/.." && pwd)"
# shellcheck source=scripts/shellenv.sh
. "$SCRIPT_DIR/shellenv.sh"

DEV=0
for arg in "$@"; do
  case "$arg" in
    --dev) DEV=1 ;;
    -h|--help)
      echo "Uso: $0 [--dev]"
      echo "  --dev  instala el proyecto en modo editable (desarrollo)"
      exit 0
      ;;
    *) echo "Opción desconocida: $arg" >&2; exit 2 ;;
  esac
done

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
  if [[ "${YTM_DL_SKIP_PIP:-0}" == "1" ]]; then
    warn "YTM_DL_SKIP_PIP=1: se omite pip (solo para pruebas del instalador)."
    return
  fi
  "$VENV/bin/python" -m pip install --upgrade pip >/dev/null
  if [[ "$DEV" == "1" ]]; then
    info "Modo desarrollo: instalación editable desde $ROOT"
    "$VENV/bin/python" -m pip install -e "${ROOT}[gui]"
  else
    # Sin -e: la aplicación instalada no depende de la carpeta del repositorio.
    "$VENV/bin/python" -m pip install "${ROOT}[gui]"
  fi
}

link_binaries() {
  mkdir -p "$BIN_DIR"
  ln -sfn "$VENV/bin/ytm-dl" "$BIN_DIR/ytm-dl"
  ln -sfn "$VENV/bin/ytm-dl-gui" "$BIN_DIR/ytm-dl-gui"
  ok "Enlaces creados en $BIN_DIR"
}

configure_path() {
  local file
  if ytm_dir_in_path "$BIN_DIR"; then
    ok "$BIN_DIR ya está en PATH."
  else
    while IFS= read -r file; do
      ytm_install_block "$file" "$BIN_DIR"
      ok "PATH añadido en $file"
    done < <(shell_bootstrap_files)
  fi
  ytm_install_environment "$BIN_DIR"
  ok "Sesiones gráficas: $(ytm_environment_file)"
}

report_conflicts() {
  local -a found extras
  mapfile -t found < <(which -a ytm-dl 2>/dev/null | awk '!seen[$0]++')
  extras=()
  for candidate in "${found[@]}"; do
    [[ "$candidate" == "$BIN_DIR/ytm-dl" ]] || extras+=("$candidate")
  done
  echo "Comando efectivo: $BIN_DIR/ytm-dl"
  if [[ ${#extras[@]} -gt 0 ]]; then
    warn "Otras copias de ytm-dl en PATH (no se borra ninguna):"
    printf '   - %s\n' "${extras[@]}" >&2
  fi
  if [[ -x "$ROOT/.venv/bin/ytm-dl" ]]; then
    warn "Hay un entorno del repositorio en $ROOT/.venv (no se toca)."
  fi
  local user_site
  user_site="$("$SYSTEM_PYTHON" -c 'import site; print(site.getusersitepackages())' 2>/dev/null || true)"
  if [[ -n "$user_site" && -d "$user_site/ytm_dl" ]]; then
    warn "Instalación de pip --user detectada en $user_site (no se toca)."
  fi
}

verify_installation() {
  local shell_bin resolved
  shell_bin="${SHELL:-/bin/bash}"
  command -v "$shell_bin" >/dev/null 2>&1 || shell_bin=/bin/bash
  resolved="$("$shell_bin" -lc 'command -v ytm-dl' 2>/dev/null | tail -1 || true)"
  if [[ -z "$resolved" ]]; then
    fail "En una shell nueva, 'ytm-dl' no resuelve. Revisa $BIN_DIR y los archivos de arranque."
    exit 1
  fi
  if [[ "$resolved" != "$BIN_DIR/ytm-dl" ]]; then
    warn "La shell nueva resuelve '$resolved' (esperado: $BIN_DIR/ytm-dl)."
  fi
  if ! "$shell_bin" -lc 'ytm-dl --version' >/dev/null 2>&1; then
    fail "El lanzador instalado no responde a --version."
    exit 1
  fi
  if ! "$shell_bin" -lc 'cd /tmp && ytm-dl gui --check'; then
    fail "La GUI no arranca en modo --check desde el lanzador instalado."
    exit 1
  fi
  ok "Verificado en shell nueva: $( "$shell_bin" -lc 'ytm-dl --version' )"
}

initialise() {
  mkdir -p "$HOME/Music/ytm-dl"
  local config_file="${XDG_CONFIG_HOME:-$HOME/.config}/ytm-dl/config.toml"
  if [[ -f "$config_file" ]]; then
    ok "Configuración existente (se conserva): $config_file"
  else
    info "Creando configuración inicial…"
    if ! "$VENV/bin/ytm-dl" config init; then
      fail "No se pudo crear $config_file"
      exit 1
    fi
  fi
  info "Base de datos y migraciones (con copia previa si hace falta)…"
  "$VENV/bin/ytm-dl" db init
  info "Integración con el escritorio…"
  YTM_DL_GUI_EXEC="$BIN_DIR/ytm-dl-gui" "$VENV/bin/ytm-dl" desktop install
  info "Diagnóstico…"
  "$VENV/bin/ytm-dl" doctor
}

main() {
  if [[ "${YTM_DL_SKIP_DEPS:-0}" != "1" ]]; then
    check_fedora
    collect_missing
    maybe_install_deps
  fi
  install_venv
  link_binaries
  initialise
  configure_path
  report_conflicts
  verify_installation
  ok "Instalación completada."
  echo
  echo "  GUI:   $BIN_DIR/ytm-dl-gui   (o 'ytm-dl gui')"
  echo "  CLI:   $BIN_DIR/ytm-dl"
  echo "  Datos: $PREFIX (BD y entorno); música en ~/Music/ytm-dl"
  echo "  Timer opcional: ytm-dl timer install --every daily"
  echo
  echo "Abre una terminal nueva (o ejecuta: exec \$SHELL) para usar 'ytm-dl'."
}

main "$@"
