# J.A.R.V.I.S. macOS Desktop Assistant

A local-first, macOS-native AI assistant inspired by Paul Bettany's **J.A.R.V.I.S.**, combining a lightweight **SwiftUI floating HUD & menubar app** with a **Python 3.11+ FastAPI/WebSocket backend**.

## Architecture

```text
/Users/macos/jarvis
├── .env.example              # API keys, Ollama, Wake-word, Whisper & TTS config
├── setup.sh                  # One-command installer & model downloader
├── scripts/run_jarvis.sh     # Launches backend + native SwiftUI HUD
├── backend/
│   ├── pyproject.toml
│   ├── requirements.txt
│   ├── jarvis/
│   │   ├── config.py         # Pydantic Settings loader
│   │   ├── persona.py        # J.A.R.V.I.S. persona & tone prompt
│   │   ├── orchestrator.py   # Tool-calling loop, confirmation gates, TTS streaming
│   │   ├── server.py         # FastAPI + WebSocket local IPC (ws://127.0.0.1:8765/ws)
│   │   ├── llm/
│   │   │   └── router.py     # Hybrid Cloud (OpenAI / Gemini) -> Local Ollama failover
│   │   ├── audio/
│   │   │   ├── chime.py      # Synthesized futuristic activation chime
│   │   │   ├── wake_word.py  # Always-on "Hey Jarvis" (openWakeWord/Porcupine) + Silero VAD
│   │   │   ├── stt.py        # Local faster-whisper transcription
│   │   │   └── tts.py        # Sentence-streaming British TTS (Kokoro -> Piper -> macOS say)
│   │   └── tools/
│   │       ├── system.py     # Apps, Dark Mode, Volume, Brightness, Lock, Telemetry
│   │       ├── files.py      # Spotlight (mdfind), file ops, folder organizer, doc reader
│   │       ├── shell.py      # Shell execution with destructive-command confirmation
│   │       └── productivity.py # DuckDuckGo search, URLs, Apple Calendar & Reminders
│   └── tests/                # Pytest suite
└── macos-hud/
    ├── Package.swift         # Swift Package Manager manifest (macOS 14+)
    └── Sources/JarvisHUD/    # Native floating NSPanel orb, glassmorphic card, ⌘/ hotkey
```

## Quick Start

1. Run setup (installs Python deps, downloads Whisper `base.en`, `openWakeWord`, and Kokoro British voices, checks Ollama, and builds `JarvisHUD`):
   ```bash
   cd /Users/macos/jarvis
   chmod +x setup.sh scripts/run_jarvis.sh
   ./setup.sh
   ```

2. Optionally add cloud API keys in `/Users/macos/jarvis/.env` (if omitted, J.A.R.V.I.S. automatically runs locally via Ollama):
   ```env
   OPENAI_API_KEY=...
   GEMINI_API_KEY=...
   ```

3. Launch J.A.R.V.I.S.:
   ```bash
   ./scripts/run_jarvis.sh
   ```

## Controls & Modes

- **Voice Activation (`"Hey Jarvis"`):** Plays an activation chime, captures speech until silence via Silero VAD, transcribes locally with `faster-whisper`, and responds in **Voice + Text** mode with sentence-streamed British TTS.
- **Global Hotkey (`Cmd + /`):** Toggles and focuses the floating prompt bar from any app on macOS. Press `Enter` to submit, or `Esc` to stop speaking / minimize back to the Arc-Reactor orb.
- **Output Mode Slider:** Switch anytime between **Silent** (Text Only) and **Voice** (Auditory + Text).
- **Cloud / Local Status Dot:** Cyan dot = Cloud (`OpenAI` or `Gemini`, click badge to toggle); Amber dot = Local (`Ollama` fallback).
