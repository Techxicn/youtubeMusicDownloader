#!/usr/bin/env bash
# Utilidades compartidas por install.sh y uninstall.sh (bloques de PATH).
# Se sourcea; no ejecuta nada por sí solo.

YTM_MARK_BEGIN="# >>> ytm-dl >>>"
YTM_MARK_END="# <<< ytm-dl <<<"

# Rutas candidatas de arranque según el shell del usuario.
shell_bootstrap_files() {
  local shell_name
  shell_name="$(basename "${SHELL:-bash}")"
  case "$shell_name" in
    bash)
      printf '%s\n' "$HOME/.bashrc"
      if [[ -f "$HOME/.bash_profile" ]]; then
        printf '%s\n' "$HOME/.bash_profile"
      else
        printf '%s\n' "$HOME/.profile"
      fi
      ;;
    zsh)
      printf '%s\n' "$HOME/.zshrc"
      printf '%s\n' "$HOME/.zprofile"
      ;;
    fish)
      printf '%s\n' "${XDG_CONFIG_HOME:-$HOME/.config}/fish/config.fish"
      ;;
    *)
      printf '%s\n' "$HOME/.profile"
      ;;
  esac
}

_ytm_remove_block() {
  local file="$1"
  [[ -f "$file" ]] || return 0
  awk -v b="$YTM_MARK_BEGIN" -v e="$YTM_MARK_END" '
    $0 == b { skip = 1; next }
    $0 == e { skip = 0; next }
    !skip { print }
  ' "$file" > "$file.ytm-dl.tmp"
  mv "$file.ytm-dl.tmp" "$file"
}

_ytm_block_body() {
  local bin_dir="$1" shell_name
  shell_name="$(basename "${SHELL:-bash}")"
  echo "$YTM_MARK_BEGIN"
  echo "# Añadido por ytm-dl; no editar a mano (se reemplaza al reinstalar)."
  if [[ "$shell_name" == "fish" ]]; then
    echo "if not contains \"$bin_dir\" \$PATH"
    echo "    set -gx PATH \"$bin_dir\" \$PATH"
    echo "end"
  else
    echo "case \":\$PATH:\" in"
    echo "  *\":$bin_dir:\"*) ;;"
    echo "  *) export PATH=\"$bin_dir:\$PATH\" ;;"
    echo "esac"
  fi
  echo "$YTM_MARK_END"
}

# Añade (o reemplaza) el bloque en un archivo, de forma idempotente.
ytm_install_block() {
  local file="$1" bin_dir="$2"
  mkdir -p "$(dirname "$file")"
  touch "$file"
  _ytm_remove_block "$file"
  {
    cat "$file"
    # línea en blanco de separación si el archivo no está vacío
    [[ -s "$file" ]] && echo
    _ytm_block_body "$bin_dir"
  } > "$file.ytm-dl.tmp"
  mv "$file.ytm-dl.tmp" "$file"
}

# Quita el bloque de todos los archivos de arranque conocidos.
ytm_remove_blocks() {
  local file
  while IFS= read -r file; do
    [[ -f "$file" ]] && _ytm_remove_block "$file"
  done < <(shell_bootstrap_files)
}

# Archivo environment.d para sesiones gráficas (systemd --user).
ytm_environment_file() {
  printf '%s\n' "${XDG_CONFIG_HOME:-$HOME/.config}/environment.d/ytm-dl.conf"
}

ytm_install_environment() {
  local bin_dir="$1" file
  file="$(ytm_environment_file)"
  mkdir -p "$(dirname "$file")"
  cat > "$file" <<EOF
# Generado por ytm-dl; se elimina al desinstalar.
PATH=\$PATH:$bin_dir
EOF
}

ytm_remove_environment() {
  rm -f "$(ytm_environment_file)"
}

# ¿El directorio está ya en PATH de esta shell?
ytm_dir_in_path() {
  case ":$PATH:" in
    *":$1:"*) return 0 ;;
    *) return 1 ;;
  esac
}
