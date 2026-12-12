#!/usr/bin/env bash
# Verificación local de dev-flow. Se corre desde la raíz del repo (Git Bash o Linux).
#   verificar.sh arbol        imprime el hash del árbol de trabajo (incluye archivos nuevos,
#                             excluye los ignorados), sin tocar el índice real.
#   verificar.sh todo <dir>   corre todas las verificaciones. Log en <dir>/verificacion.log.
#                             Sólo si TODAS terminan con exit 0 escribe en <dir>/verificado
#                             el hash del árbol verificado.
set -uo pipefail

arbol() {
  local tmp hash
  tmp="$(mktemp -d)" || return 1
  cp "$(git rev-parse --git-path index)" "$tmp/index" &&
    GIT_INDEX_FILE="$tmp/index" git add -A 2>/dev/null &&
    hash="$(GIT_INDEX_FILE="$tmp/index" git write-tree)"
  local estado=$?
  rm -rf "$tmp"
  [ "$estado" -eq 0 ] || return 1
  echo "$hash"
}

correr() {
  local nombre="$1" codigo
  shift
  echo "=== $nombre: $*" >>"$log"
  if "$@" >>"$log" 2>&1; then
    echo "OK    $nombre"
  else
    codigo=$?
    echo "FALLA $nombre (exit $codigo)"
    fallas=$((fallas + 1))
  fi
}

todo() {
  local dir="$1" antes despues
  export PATH="$HOME/.cargo/bin:$PATH"
  export CARGO_BUILD_JOBS="${CARGO_BUILD_JOBS:-2}"
  mkdir -p "$dir" || return 1
  log="$dir/verificacion.log"
  : >"$log"
  rm -f "$dir/verificado"
  fallas=0
  antes="$(arbol)" || return 1

  correr fmt cargo fmt --all -- --check
  correr clippy cargo clippy --workspace --all-targets -- -D warnings
  correr test cargo test --workspace
  correr build cargo build --workspace --locked
  correr doc env RUSTDOCFLAGS="-D warnings" cargo doc --workspace --no-deps --locked
  correr deny cargo deny --locked check
  local guarda
  for guarda in scripts/ci/check-*.sh; do
    correr "$(basename "$guarda" .sh)" bash "$guarda"
  done
  correr cdylib-godot bash scripts/build-godot-cdylib.sh

  despues="$(arbol)" || return 1
  if [ "$antes" != "$despues" ]; then
    echo "FALLA el árbol de trabajo cambió durante la verificación"
    fallas=$((fallas + 1))
  fi
  if [ "$fallas" -ne 0 ]; then
    echo "$fallas verificación(es) fallaron. Log: $log"
    return 1
  fi
  echo "$despues" >"$dir/verificado"
  echo "Todo pasó. Árbol verificado: $despues"
}

case "${1:-}" in
  arbol) arbol ;;
  todo) [ -n "${2:-}" ] || { echo "uso: verificar.sh todo <dir>" >&2; exit 2; }; todo "$2" ;;
  *) echo "uso: verificar.sh arbol | todo <dir>" >&2; exit 2 ;;
esac
