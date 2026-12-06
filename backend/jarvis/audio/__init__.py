"""Local audio I/O: wake word, VAD, Whisper STT, and streaming British TTS."""

from .chime import play_activation_chime
from .stt import WhisperSTT
from .tts import SentenceStreamTTS, TTSEngine, split_complete_sentences
from .wake_word import VoiceActivationPipeline

__all__ = [
    "SentenceStreamTTS",
    "TTSEngine",
    "VoiceActivationPipeline",
    "WhisperSTT",
    "play_activation_chime",
    "split_complete_sentences",
]
