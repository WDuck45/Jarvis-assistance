#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VENV_PY="$ROOT_DIR/.venv/bin/python"
HUD_RELEASE="$ROOT_DIR/macos-hud/.build/release/JarvisHUD"
HUD_DEBUG="$ROOT_DIR/macos-hud/.build/debug/JarvisHUD"

if [[ ! -x "$VENV_PY" ]]; then
  echo "Virtual environment not found. Run ./setup.sh first."
  exit 1
fi

if [[ -x "$HUD_RELEASE" ]]; then
  HUD_BIN="$HUD_RELEASE"
elif [[ -x "$HUD_DEBUG" ]]; then
  HUD_BIN="$HUD_DEBUG"
else
  echo "JarvisHUD binary not built. Building debug binary..."
  (cd "$ROOT_DIR/macos-hud" && swift build)
  HUD_BIN="$HUD_DEBUG"
fi

# Automatically start Ollama in the background if not already running
OLLAMA_URL="${OLLAMA_BASE_URL:-http://127.0.0.1:11434}"
if ! curl -sSf --max-time 1.5 "${OLLAMA_URL%/}/api/tags" >/dev/null 2>&1; then
  if [[ -d "/Applications/Ollama.app" ]]; then
    echo "Starting Ollama.app in background for local LLM..."
    open -g -a Ollama || true
  elif command -v ollama >/dev/null 2>&1; then
    echo "Starting 'ollama serve' in background for local LLM..."
    nohup ollama serve >/tmp/jarvis-ollama.log 2>&1 &
  fi

  for _ in $(seq 1 20); do
    if curl -sSf --max-time 1 "${OLLAMA_URL%/}/api/tags" >/dev/null 2>&1; then
      echo "Ollama is ready."
      break
    fi
    sleep 0.4
  done
fi

echo "Starting J.A.R.V.I.S. Python backend on ws://127.0.0.1:8765/ws ..."
PYTHONPATH="$ROOT_DIR/backend" "$VENV_PY" -m jarvis &
BACKEND_PID=$!

cleanup() {
  echo "Shutting down J.A.R.V.I.S. backend (PID $BACKEND_PID)..."
  kill "$BACKEND_PID" 2>/dev/null || true
}
trap cleanup EXIT INT TERM

sleep 1.2
echo "Launching J.A.R.V.I.S. Floating HUD (press Cmd + / anytime)..."
"$HUD_BIN"
