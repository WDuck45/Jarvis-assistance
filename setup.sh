#!/usr/bin/env bash
set -euo pipefail

# ==============================================================================
# J.A.R.V.I.S. macOS Assistant — One-Command Setup Script
# ==============================================================================

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BACKEND_DIR="$ROOT_DIR/backend"
HUD_DIR="$ROOT_DIR/macos-hud"
MODELS_DIR="$ROOT_DIR/models"
VENV_DIR="$ROOT_DIR/.venv"

export PIP_DEFAULT_TIMEOUT=30
export PIP_DISABLE_PIP_VERSION_CHECK=1

echo "============================================================"
echo "  J.A.R.V.I.S. macOS Desktop Assistant — Setup"
echo "============================================================"

# 1. Locate Python 3.11+
PYTHON_BIN=""
for candidate in python3.12 python3.11 python3.13 python3; do
  if command -v "$candidate" >/dev/null 2>&1; then
    VER="$("$candidate" -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')"
    MAJOR="${VER%%.*}"
    MINOR="${VER#*.}"
    if [[ "$MAJOR" -ge 3 && "$MINOR" -ge 11 ]]; then
      PYTHON_BIN="$(command -v "$candidate")"
      break
    fi
  fi
done

if [[ -z "$PYTHON_BIN" ]]; then
  echo "[ERROR] Python 3.11+ is required."
  if command -v brew >/dev/null 2>&1; then
    echo "Installing python@3.12 via Homebrew..."
    brew install python@3.12
    PYTHON_BIN="$(brew --prefix)/bin/python3.12"
  else
    echo "Install Homebrew or Python 3.12 first, then re-run ./setup.sh"
    exit 1
  fi
fi

echo "[1/6] Using Python: $PYTHON_BIN"

# 2. Check PortAudio (needed by sounddevice) and ffmpeg (optional acoustic polish)
if command -v brew >/dev/null 2>&1; then
  if ! brew list portaudio >/dev/null 2>&1; then
    echo "[2/6] Installing PortAudio via Homebrew for CoreAudio mic/speaker I/O..."
    brew install portaudio
  else
    echo "[2/6] PortAudio already installed."
  fi
  if ! command -v ffmpeg >/dev/null 2>&1; then
    echo " -> Note: 'ffmpeg' not found; using built-in macOS afconvert + NumPy studio polish (or install with 'brew install ffmpeg')."
  fi
else
  echo "[2/6] Homebrew not found; ensure PortAudio is available if sounddevice fails."
fi

# 3. Create Python virtual environment and install dependencies
echo "[3/6] Creating virtual environment and installing Python packages..."
if [[ ! -d "$VENV_DIR" ]]; then
  "$PYTHON_BIN" -m venv "$VENV_DIR"
fi
source "$VENV_DIR/bin/activate"

# Detect if IPv6 to PyPI hangs while IPv4 works; force IPv4 inside pip if so.
FORCE_IPV4=0
if ! curl -6 -sI --max-time 4 https://pypi.org/simple/ >/dev/null 2>&1; then
  if curl -4 -sI --max-time 6 https://pypi.org/simple/ >/dev/null 2>&1; then
    FORCE_IPV4=1
    echo " -> PyPI IPv6 unreachable/slow; using IPv4 for package downloads."
  else
    echo "[WARN] Slow or unreachable connection to https://pypi.org/simple/."
  fi
fi

pip_install() {
  if [[ "$FORCE_IPV4" -eq 1 ]]; then
    python - "$@" <<'PY'
import socket, sys
orig_getaddrinfo = socket.getaddrinfo
def ipv4_only(host, port, family=0, type=0, proto=0, flags=0):
    return orig_getaddrinfo(host, port, socket.AF_INET, type, proto, flags)
socket.getaddrinfo = ipv4_only
from pip._internal.cli.main import main as pip_main
sys.exit(pip_main(["install", "--timeout", "30", "--retries", "3", *sys.argv[1:]]))
PY
  else
    pip install --timeout 30 --retries 3 "$@"
  fi
}

# Install only missing core packages so re-running setup is fast and resilient
MISSING_CORE="$(python - "$BACKEND_DIR/requirements-core.txt" <<'PY'
import importlib.metadata, re, sys
from pathlib import Path
req_file = Path(sys.argv[1])
missing = []
for raw in req_file.read_text().splitlines():
    line = raw.split("#", 1)[0].strip()
    if not line:
        continue
    pkg = re.split(r"[<>=!~;\[]", line, maxsplit=1)[0].strip()
    try:
        importlib.metadata.version(pkg)
    except importlib.metadata.PackageNotFoundError:
        missing.append(line)
print("\n".join(missing))
PY
)"

if [[ -n "$MISSING_CORE" ]]; then
  echo " -> Installing missing core packages..."
  echo "$MISSING_CORE" | while IFS= read -r req; do
    [[ -n "$req" ]] && pip_install "$req"
  done
else
  echo " -> All core Python packages already installed."
fi

if python -c "import setuptools" 2>/dev/null; then
  pip install --no-build-isolation --no-deps -e "$BACKEND_DIR" || true
fi

echo " -> Checking optional voice & speech packages (edge-tts, Whisper STT, Kokoro TTS, VAD, Wake Word)..."
python -c "import edge_tts" 2>/dev/null || pip_install "edge-tts>=6.1.12" || echo "[WARN] edge-tts install failed; offline Kokoro / macOS 'say' will be used."
python -c "import pydub" 2>/dev/null || pip_install "pydub>=0.25.1" || echo "[WARN] pydub install skipped; NumPy/afconvert studio polish remains active."
python -c "import faster_whisper" 2>/dev/null || pip_install faster-whisper || echo "[WARN] faster-whisper install failed; voice STT will be unavailable."
python -c "import kokoro_onnx" 2>/dev/null || pip_install kokoro-onnx || echo "[WARN] kokoro-onnx install failed; falling back to macOS native 'say -v Daniel'."
python -c "import silero_vad" 2>/dev/null || pip_install silero-vad || echo "[WARN] silero-vad optional install skipped; RMS energy VAD fallback will be used."

if ! python -c "import openwakeword" 2>/dev/null; then
  if ! pip_install openwakeword; then
    echo " -> Retrying openwakeword with ONNX runtime dependencies (skipping tflite-runtime)..."
    pip_install scipy tqdm requests || true
    pip_install --no-deps openwakeword || echo "[WARN] openwakeword install failed; manual mic button & Cmd+/ remain available."
  fi
fi

# 4. Download local Whisper STT + Wake Word + British Kokoro TTS models
echo "[4/6] Downloading local Whisper, openWakeWord, and Kokoro British TTS models..."
mkdir -p "$MODELS_DIR/kokoro" "$MODELS_DIR/piper"

python - <<'PY'
print(" -> Pre-caching faster-whisper 'base.en' model...")
try:
    from faster_whisper import WhisperModel
    WhisperModel("base.en", device="cpu", compute_type="int8")
    print("    faster-whisper 'base.en' ready.")
except Exception as exc:
    print(f"    [WARN] Whisper download skipped: {exc}")

print(" -> Pre-caching openWakeWord 'hey_jarvis' model...")
try:
    import openwakeword.utils
    openwakeword.utils.download_models(["hey_jarvis"])
    print("    openWakeWord 'hey_jarvis' ready.")
except Exception as exc:
    print(f"    [WARN] openWakeWord download skipped: {exc}")
PY

KOKORO_MODEL="$MODELS_DIR/kokoro/kokoro-v1.0.onnx"
KOKORO_VOICES="$MODELS_DIR/kokoro/voices-v1.0.bin"

if [[ ! -f "$KOKORO_MODEL" ]]; then
  echo " -> Downloading Kokoro-TTS v1.0 ONNX weights..."
  curl -4 -fL --connect-timeout 20 --max-time 300 --progress-bar \
    "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/kokoro-v1.0.onnx" \
    -o "$KOKORO_MODEL" || echo "[WARN] Could not download kokoro-v1.0.onnx; macOS 'say -v Daniel' fallback remains available."
fi

if [[ ! -f "$KOKORO_VOICES" ]]; then
  echo " -> Downloading Kokoro-TTS v1.0 voice pack (includes bm_george / bm_lewis)..."
  curl -4 -fL --connect-timeout 20 --max-time 300 --progress-bar \
    "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/voices-v1.0.bin" \
    -o "$KOKORO_VOICES" || echo "[WARN] Could not download voices-v1.0.bin."
fi

# 5. Check Ollama for local LLM fallback
echo "[5/6] Checking Ollama local LLM availability..."
if command -v ollama >/dev/null 2>&1; then
  echo " -> Ollama found at $(command -v ollama)."
  if curl -sSf http://127.0.0.1:11434/api/tags >/dev/null 2>&1; then
    echo " -> Ollama server is running."
    MODELS="$(ollama list || true)"
    if ! echo "$MODELS" | grep -qE "llama3\.1|qwen2\.5|qwen3"; then
      echo " -> Pulling llama3.1:8b for local offline fallback (this may take a few minutes)..."
      ollama pull llama3.1:8b || echo "[WARN] Could not pull llama3.1:8b automatically."
    else
      echo " -> Local fallback model already present in Ollama."
    fi
  else
    echo " -> Start Ollama with 'ollama serve' (or open Ollama.app) and pull a fallback model: ollama pull llama3.1:8b"
  fi
else
  echo " -> Ollama not installed. Install from https://ollama.com or 'brew install ollama', then run: ollama pull llama3.1:8b"
fi

# 6. Build native SwiftUI Floating HUD + copy .env if absent
echo "[6/6] Building native SwiftUI Floating HUD (JarvisHUD)..."
if [[ ! -f "$ROOT_DIR/.env" ]]; then
  cp "$ROOT_DIR/.env.example" "$ROOT_DIR/.env"
  echo " -> Created $ROOT_DIR/.env from .env.example"
fi

(cd "$HUD_DIR" && swift build -c release)

# Install global CLI launcher symlinks into ~/.local/bin
mkdir -p "$HOME/.local/bin"
chmod +x "$ROOT_DIR/scripts/jarvis-cli.sh" "$ROOT_DIR/scripts/run_jarvis.sh"
for cmd_name in jarvis j.a.r.v.i.s j.a.r.v.i.s. hey-jarvis heyjarvis jarvis-setup; do
  ln -sf "$ROOT_DIR/scripts/jarvis-cli.sh" "$HOME/.local/bin/$cmd_name"
done

echo ""
echo "============================================================"
echo "  Setup Complete!"
echo "============================================================"
echo "Launch J.A.R.V.I.S. anytime with:"
echo "  jarvis   (or $ROOT_DIR/scripts/run_jarvis.sh)"
echo ""
echo "Required macOS Permissions (System Settings -> Privacy & Security):"
echo "  1. Microphone: Allow Terminal / Python / JarvisHUD to hear 'Hey Jarvis'."
echo "  2. Accessibility: Grant access if using Brightness/System Events automation."
echo "     (Note: Cmd + / global hotkey uses Carbon RegisterEventHotKey and works immediately.)"
echo "  3. Automation: Allow Terminal / Python to control Finder, Calendar, Reminders,"
echo "     and System Events when prompted."
echo "============================================================"
