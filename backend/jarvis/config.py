"""Centralized configuration loaded from environment and .env."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]
ENV_FILE = PROJECT_ROOT / ".env"


class Settings(BaseSettings):
    """Runtime settings for J.A.R.V.I.S. backend."""

    model_config = SettingsConfigDict(
        env_file=str(ENV_FILE) if ENV_FILE.exists() else ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Persona
    jarvis_honorific: str = Field(default="Sir")
    jarvis_user_name: str = Field(default="")

    # Cloud LLM.  All three expose the OpenAI chat-completions shape.
    groq_api_key: str = Field(default="")
    groq_model: str = Field(default="openai/gpt-oss-20b")
    groq_tool_model: str = Field(default="openai/gpt-oss-120b")
    gemini_api_key: str = Field(default="")
    gemini_model: str = Field(default="gemini-2.5-flash")
    openrouter_api_key: str = Field(default="")
    openrouter_model: str = Field(default="meta-llama/llama-3.3-70b-instruct:free")
    # Deprecated compatibility only; new deployments should use the three keys above.
    llm_primary_cloud: Literal["openai", "gemini"] = Field(default="openai")
    openai_api_key: str = Field(default="")
    openai_model: str = Field(default="gpt-4o-mini")
    allow_secondary_cloud_failover: bool = Field(default=True)

    # Local Ollama
    ollama_base_url: str = Field(default="http://127.0.0.1:11434")
    ollama_model: str = Field(default="qwen2.5:1.5b")
    ollama_fallback_model: str = Field(default="llama3.2:3b")

    # Audio / Wake Word / STT / TTS
    voice_activation_enabled: bool = Field(default=True)
    wake_word_engine: Literal["openwakeword", "porcupine", "none"] = Field(default="openwakeword")
    wake_word_model: str = Field(default="hey_jarvis")
    wake_word_threshold: float = Field(default=0.5)
    porcupine_access_key: str = Field(default="")

    whisper_model: str = Field(default="tiny.en")
    whisper_device: str = Field(default="cpu")
    whisper_compute_type: str = Field(default="int8")

    tts_engine: Literal["edge", "kokoro", "piper", "macos_say"] = Field(default="edge")
    tts_edge_voice: str = Field(default="en-GB-RyanNeural")
    tts_edge_pitch: str = Field(default="-3Hz")
    tts_edge_rate: str = Field(default="+4%")
    tts_kokoro_voice: str = Field(default="bm_george")
    tts_kokoro_secondary_voice: str = Field(default="bm_lewis")
    tts_kokoro_blend_ratio: float = Field(default=0.7)
    tts_kokoro_model_path: str = Field(default=str(PROJECT_ROOT / "models" / "kokoro" / "kokoro-v1.0.onnx"))
    tts_kokoro_voices_path: str = Field(default=str(PROJECT_ROOT / "models" / "kokoro" / "voices-v1.0.bin"))
    tts_piper_model_path: str = Field(default=str(PROJECT_ROOT / "models" / "piper" / "en_GB-alan-medium.onnx"))
    tts_macos_voice: str = Field(default="Daniel")
    tts_acoustic_polish: bool = Field(default=True)
    # Optional sounddevice device index or identifying name. Empty uses the current
    # macOS default, which is refreshed immediately before each stream opens.
    jarvis_audio_input_device: str = Field(default="")
    jarvis_audio_output_device: str = Field(default="")

    # Server
    jarvis_host: str = Field(default="127.0.0.1")
    jarvis_port: int = Field(default=8765)

    # Safety
    require_destructive_confirmation: bool = Field(default=True)


def load_settings() -> Settings:
    """Create a fresh Settings instance."""
    return Settings()
