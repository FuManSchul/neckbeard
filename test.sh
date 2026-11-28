#!/usr/bin/env bash
# Run the test suite without writing anything into the source checkout.
#
#   ./test.sh                 # all tests
#   ./test.sh -k serper -x    # extra arguments go to pytest
#
# The dev environment lives at NECKBEARD_DEV_ENV (default ~/.cache/neckbeard/dev-env), not ./.venv.
set -euo pipefail

SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEV_ENV="${NECKBEARD_DEV_ENV:-${XDG_CACHE_HOME:-$HOME/.cache}/neckbeard/dev-env}"

UV_BIN="${UV:-}"
for c in "$UV_BIN" "$(command -v uv 2>/dev/null || true)" "$HOME/.local/bin/uv" "$HOME/.cargo/bin/uv" "$HOME"/.pyenv/versions/*/bin/uv; do
  if [[ -n "$c" && -x "$c" ]] && "$c" --version >/dev/null 2>&1; then UV_BIN="$c"; break; fi
done
[[ -x "$UV_BIN" ]] || { echo "error: uv not found; set UV=/path/to/uv" >&2; exit 1; }

cd "$SRC_DIR"
export UV_PROJECT_ENVIRONMENT="$DEV_ENV" PYTHONDONTWRITEBYTECODE=1
exec "$UV_BIN" run --locked pytest -p no:cacheprovider "$@"
