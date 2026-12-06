#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="/Users/macos/jarvis"
VENV_PY="$ROOT_DIR/.venv/bin/python"
HUD_RELEASE="$ROOT_DIR/macos-hud/.build/release/JarvisHUD"
HUD_DEBUG="$ROOT_DIR/macos-hud/.build/debug/JarvisHUD"
INVOKED_NAME="$(basename "$0" | tr '[:upper:]' '[:lower:]')"

is_setup_complete() {
  [[ -x "$VENV_PY" ]] || return 1
  "$VENV_PY" -c "import fastapi, uvicorn, pydantic" >/dev/null 2>&1 || return 1
  [[ -x "$HUD_RELEASE" || -x "$HUD_DEBUG" ]] || return 1
  return 0
}

run_setup() {
  echo "Initializing J.A.R.V.I.S. setup..."
  "$ROOT_DIR/setup.sh"
}

CMD="${1:-}"
CMD_LOWER="$(printf '%s' "$CMD" | tr '[:upper:]' '[:lower:]')"

case "$CMD_LOWER" in
  -h|--help|help)
    cat <<'EOF'
J.A.R.V.I.S. CLI Launcher
Usage:
  jarvis              Run setup if needed, then launch J.A.R.V.I.S. backend + HUD
  jarvis setup        (Re-)run setup.sh, then launch J.A.R.V.I.S.
  jarvis --setup-only Run setup.sh without launching
  jarvis test         Run backend pytest suite
  jarvis status       Check if J.A.R.V.I.S. backend is running
EOF
    exit 0
    ;;
  --setup-only)
    run_setup
    exit 0
    ;;
  setup|--setup|install|reinstall)
    run_setup
    exec "$ROOT_DIR/scripts/run_jarvis.sh"
    ;;
  test)
    if ! is_setup_complete; then
      run_setup
    fi
    exec "$VENV_PY" -m pytest "$ROOT_DIR/backend/tests"
    ;;
  status)
    curl -sS http://127.0.0.1:8765/health && echo "" || { echo "J.A.R.V.I.S. backend is not running."; exit 1; }
    exit 0
    ;;
esac

if [[ "$INVOKED_NAME" == "jarvis-setup" ]]; then
  run_setup
  exec "$ROOT_DIR/scripts/run_jarvis.sh"
fi

if ! is_setup_complete; then
  echo "J.A.R.V.I.S. is not fully set up yet. Running setup first..."
  run_setup
fi

exec "$ROOT_DIR/scripts/run_jarvis.sh"
