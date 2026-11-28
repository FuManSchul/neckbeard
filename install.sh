#!/usr/bin/env bash
# Build neckbeard from this source checkout and install it outside the repo.
#
#   ./install.sh                      # install to ~/.local/share/neckbeard, commands in ~/.local/bin
#   ./install.sh --prefix DIR         # install the environment somewhere else
#   ./install.sh --bin-dir DIR        # link `neckbeard` and `neckbeard-mcp` somewhere else
#   ./install.sh --uninstall          # remove the install (honours the same --prefix/--bin-dir)
#
# Defaults can also come from the environment: NECKBEARD_PREFIX, NECKBEARD_BIN_DIR, UV.
# Dependencies are installed exactly as pinned in uv.lock, and neckbeard itself is built as a regular
# (non-editable) package, so the install keeps working if this checkout moves or is deleted.
set -euo pipefail

SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PREFIX="${NECKBEARD_PREFIX:-${XDG_DATA_HOME:-$HOME/.local/share}/neckbeard}"
BIN_DIR="${NECKBEARD_BIN_DIR:-$HOME/.local/bin}"
UV_BIN="${UV:-}"
MODE=install
MARKER=".neckbeard-install"
COMMANDS=(neckbeard neckbeard-mcp)

usage() { sed -n '2,11p' "$0" | sed 's/^# \{0,1\}//'; }
die() { echo "error: $*" >&2; exit 1; }

while [[ $# -gt 0 ]]; do
  case "$1" in
    --prefix)    [[ $# -ge 2 ]] || die "--prefix needs a directory"; PREFIX="$2"; shift 2 ;;
    --prefix=*)  PREFIX="${1#*=}"; shift ;;
    --bin-dir)   [[ $# -ge 2 ]] || die "--bin-dir needs a directory"; BIN_DIR="$2"; shift 2 ;;
    --bin-dir=*) BIN_DIR="${1#*=}"; shift ;;
    --uv)        [[ $# -ge 2 ]] || die "--uv needs a path"; UV_BIN="$2"; shift 2 ;;
    --uninstall) MODE=uninstall; shift ;;
    -h|--help)   usage; exit 0 ;;
    *)           die "unknown option: $1 (see --help)" ;;
  esac
done

# Absolute paths, so the links and the printed MCP command work from anywhere.
PREFIX="$(realpath -m "${PREFIX/#\~/$HOME}")"
BIN_DIR="$(realpath -m "${BIN_DIR/#\~/$HOME}")"
case "$PREFIX/" in "$SRC_DIR/"*) die "--prefix must be outside the source checkout ($SRC_DIR)" ;; esac

uninstall() {
  for cmd in "${COMMANDS[@]}"; do
    link="$BIN_DIR/$cmd"
    if [[ -L "$link" && "$(readlink "$link")" == "$PREFIX/"* ]]; then rm "$link"; echo "removed $link"; fi
  done
  if [[ -f "$PREFIX/$MARKER" ]]; then
    rm -rf "$PREFIX"; echo "removed $PREFIX"
  elif [[ -e "$PREFIX" ]]; then
    die "$PREFIX has no $MARKER file, so it wasn't created by this script; not deleting it"
  else
    echo "nothing installed at $PREFIX"
  fi
}

find_uv() {
  local candidates=("$UV_BIN" "$(command -v uv 2>/dev/null || true)" "$HOME/.local/bin/uv" "$HOME/.cargo/bin/uv")
  candidates+=("$HOME"/.pyenv/versions/*/bin/uv)
  for c in "${candidates[@]}"; do
    [[ -n "$c" && -x "$c" ]] && "$c" --version >/dev/null 2>&1 && { echo "$c"; return; }
  done
  die "uv not found (or not runnable). Install it from https://docs.astral.sh/uv/ or pass --uv /path/to/uv"
}

install() {
  if [[ -e "$PREFIX" && ! -f "$PREFIX/$MARKER" ]] && [[ -n "$(ls -A "$PREFIX" 2>/dev/null)" ]]; then
    die "$PREFIX exists and isn't a neckbeard install; choose another --prefix or empty it first"
  fi
  local uv; uv="$(find_uv)"
  echo "building neckbeard from $SRC_DIR"
  echo "  environment: $PREFIX"
  echo "  commands:    $BIN_DIR"
  mkdir -p "$PREFIX" "$BIN_DIR"
  # UV_PROJECT_ENVIRONMENT puts the environment at PREFIX instead of ./.venv inside the checkout.
  (cd "$SRC_DIR" && UV_PROJECT_ENVIRONMENT="$PREFIX" "$uv" sync --locked --no-dev --no-editable \
      --compile-bytecode --quiet)
  for cmd in "${COMMANDS[@]}"; do
    [[ -x "$PREFIX/bin/$cmd" ]] || die "build finished but $PREFIX/bin/$cmd is missing"
    if [[ -e "$BIN_DIR/$cmd" && ! -L "$BIN_DIR/$cmd" ]]; then
      die "$BIN_DIR/$cmd exists and isn't a symlink; not overwriting it"
    fi
    ln -sfn "$PREFIX/bin/$cmd" "$BIN_DIR/$cmd"
  done
  {
    echo "source=$SRC_DIR"
    echo "commit=$(git -C "$SRC_DIR" rev-parse --short HEAD 2>/dev/null || echo unknown)"
    echo "installed=$(date -u +%Y-%m-%dT%H:%M:%SZ)"
    echo "bin_dir=$BIN_DIR"
  } > "$PREFIX/$MARKER"

  echo "installed: $("$PREFIX/bin/python" -c 'import neckbeard; print("neckbeard", neckbeard.__version__)')"
  case ":$PATH:" in *":$BIN_DIR:"*) ;; *) echo "note: $BIN_DIR is not on your PATH; add it, or run $BIN_DIR/neckbeard" ;; esac
  echo
  echo "next:  neckbeard doctor"
  echo "MCP:   claude mcp add neckbeard -- $BIN_DIR/neckbeard-mcp"
}

"$MODE"
