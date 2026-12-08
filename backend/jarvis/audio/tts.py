"""J.A.R.V.I.S. Neural British TTS with offline Kokoro 70/30 blend fallback & studio polish.

Priority:
1. edge-tts (`en-GB-RyanNeural`, pitch="0Hz", rate="+1%") — free neural voice
2. kokoro-onnx (70% `bm_george` + 30% `bm_lewis` blend, or `bm_george` solo) — 100% offline fallback
3. piper-tts (`en_GB-alan-medium`) — offline fallback
4. macOS `say -v Daniel` — zero-setup fallback
"""

from __future__ import annotations

import asyncio
from concurrent.futures import Future
import importlib.util
import logging
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from typing import Awaitable, Callable

import numpy as np

from jarvis.config import Settings
from jarvis.audio.devices import refreshed_device

logger = logging.getLogger(__name__)

_SENTENCE_BOUNDARY_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(])|(?<=\n)\s*")


def clean_text_for_speech(text: str) -> str:
    """Strip markdown/URLs and normalize J.A.R.V.I.S. cadence for natural TTS."""
    # Remove fenced code blocks and inline code backticks
    cleaned = re.sub(r"```[\s\S]*?```", " ", text)
    cleaned = re.sub(r"`([^`]+)`", r"\1", cleaned)
    # Convert markdown links [label](url) -> label, then drop bare URLs
    cleaned = re.sub(r"\[([^\]]+)\]\((?:https?://|www\.)[^)]+\)", r"\1", cleaned)
    cleaned = re.sub(r"https?://\S+|www\.\S+", "", cleaned)
    # Strip markdown headings, blockquotes, list markers, bold/italic/strike
    cleaned = re.sub(r"^\s{0,3}#{1,6}\s+", "", cleaned, flags=re.MULTILINE)
    cleaned = re.sub(r"^\s*>\s?", "", cleaned, flags=re.MULTILINE)
    cleaned = re.sub(r"^\s*(?:[-*•]+|\d+\.)\s+", "", cleaned, flags=re.MULTILINE)
    cleaned = re.sub(r"\*\*([^*]+)\*\*", r"\1", cleaned)
    cleaned = re.sub(r"__([^_]+)__", r"\1", cleaned)
    cleaned = re.sub(r"\*([^*]+)\*", r"\1", cleaned)
    cleaned = re.sub(r"(?<!\w)_([^_]+)_(?!\w)", r"\1", cleaned)
    cleaned = re.sub(r"~~([^~]+)~~", r"\1", cleaned)
    cleaned = re.sub(r"[#*~]", "", cleaned)
    # Pronounce J.A.R.V.I.S. smoothly instead of spelling letters
    cleaned = re.sub(r"\bJ\.A\.R\.V\.I\.S\.?", "Jarvis", cleaned, flags=re.IGNORECASE)
    # Protect ellipses before normalizing punctuation
    cleaned = cleaned.replace("…", "...")
    cleaned = re.sub(r"\.{3,}", " __ELLIPSIS__ ", cleaned)
    cleaned = re.sub(r"\s*(?:—|--)\s*", " — ", cleaned)
    cleaned = re.sub(r"\b(?:um+|uh+|erm+|ah+)\b[,!?.]*", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s+([,.;!?])", r"\1", cleaned)
    cleaned = re.sub(r"\.{2,}", ".", cleaned)
    cleaned = re.sub(r"([!?])\s*[.!?]+\s*", r"\1 ", cleaned)
    cleaned = re.sub(r"\s*__ELLIPSIS__\s*", " ... ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned.strip()


def split_complete_sentences(buffer: str) -> tuple[list[str], str]:
    """Split buffer into complete speakable sentences and remaining tail."""
    smoothed = re.sub(
        r"[.!?]+\s+(?=(?:And|But|So|Then|Also|Because|While|When|If|Though|Although|Unless|Until|Since|Yet|Or|Nor|Which|That)\b)",
        r", ",
        buffer,
    )
    parts = _SENTENCE_BOUNDARY_RE.split(smoothed)
    if len(parts) <= 1:
        trimmed = smoothed.strip()
        # If joining short clauses removed the mid-boundary and the whole phrase
        # already ends with sentence-ending punctuation, treat it as complete.
        if smoothed != buffer and re.search(r'[.!?]["\')\]]*$', trimmed):
            return [trimmed], ""
        # Flush long clauses on comma/semicolon/em-dash if buffer exceeds 150 chars
        if len(smoothed) > 150:
            idx = max(
                smoothed.rfind(", "),
                smoothed.rfind("; "),
                smoothed.rfind(": "),
                smoothed.rfind(" — "),
            )
            if idx > 36:
                split_at = idx + (3 if smoothed[idx : idx + 3] == " — " else 1)
                return [smoothed[:split_at].strip()], smoothed[split_at:].lstrip()
        return [], smoothed
    complete = [p.strip() for p in parts[:-1] if p.strip()]
    remainder = parts[-1]
    return complete, remainder

def apply_studio_polish_pcm(samples: np.ndarray, sample_rate: int) -> np.ndarray:
    """Apply subtle high-pass, vocal compression, and 14ms studio sheen in pure NumPy."""
    if samples.size == 0:
        return samples.astype(np.float32)

    x = np.asarray(samples, dtype=np.float32)
    if x.ndim > 1:
        x = np.mean(x, axis=1)

    # 1. Gentle ~85 Hz first-order high-pass filter to remove low-end mud
    rc = 1.0 / (2.0 * np.pi * 85.0)
    dt = 1.0 / float(max(8000, sample_rate))
    alpha_hp = rc / (rc + dt)
    hp = np.empty_like(x)
    hp[0] = x[0]
    # Vectorized approximation via difference + leaky integrator is avoided for exactness;
    # sentences are short (<10s), or use scipy.signal if available for C-speed filtering.
    try:
        from scipy.signal import lfilter

        hp = lfilter([alpha_hp, -alpha_hp], [1.0, -alpha_hp], x).astype(np.float32)
    except Exception:
        prev_x = float(x[0])
        prev_y = float(x[0])
        for i in range(1, len(x)):
            cur_x = float(x[i])
            prev_y = alpha_hp * (prev_y + cur_x - prev_x)
            hp[i] = prev_y
            prev_x = cur_x

    # 2. Gentle studio vocal compression (block RMS envelope, ~2.4:1 ratio above -18 dBFS)
    win = max(1, int(sample_rate * 0.012))
    padded = np.pad(hp * hp, (win // 2, win - 1 - win // 2), mode="edge")
    csum = np.cumsum(padded, dtype=np.float64)
    rms = np.sqrt(np.maximum(1e-10, (csum[win - 1 :] - np.concatenate(([0.0], csum[:-win]))) / win))
    if len(rms) > len(hp):
        rms = rms[: len(hp)]
    elif len(rms) < len(hp):
        rms = np.pad(rms, (0, len(hp) - len(rms)), mode="edge")

    threshold = 0.125  # ~ -18 dBFS
    ratio = 2.4
    gain = np.ones_like(rms, dtype=np.float32)
    over = rms > threshold
    if np.any(over):
        target_rms = threshold * np.power(rms[over] / threshold, 1.0 / ratio)
        gain[over] = (target_rms / rms[over]).astype(np.float32)
    compressed = hp * gain * 1.12  # subtle +1 dB makeup presence

    # 3. Very subtle 14ms early-reflection studio sheen (8.5% wet, no echo tail)
    delay_samples = max(1, int(sample_rate * 0.014))
    if len(compressed) > delay_samples:
        sheen = np.zeros_like(compressed)
        sheen[delay_samples:] = compressed[:-delay_samples]
        polished = compressed * 0.94 + sheen * 0.085
    else:
        polished = compressed

    # 4. Soft peak limiter at 0.95
    peak = float(np.max(np.abs(polished)))
    if peak > 0.95:
        polished = np.tanh(polished / 0.95) * 0.95
    return polished.astype(np.float32)


def _decode_mp3_to_pcm(mp3_bytes: bytes, polish: bool) -> tuple[np.ndarray, int]:
    """Decode MP3 bytes to float32 PCM using ffmpeg (preferred) or macOS afconvert."""
    import soundfile as sf

    with tempfile.NamedTemporaryFile(suffix=".mp3", delete=True) as mp3_tmp:
        mp3_tmp.write(mp3_bytes)
        mp3_tmp.flush()

        with tempfile.NamedTemporaryFile(suffix=".wav", delete=True) as wav_tmp:
            ffmpeg_bin = shutil.which("ffmpeg")
            if ffmpeg_bin:
                cmd = [ffmpeg_bin, "-y", "-i", mp3_tmp.name]
                if polish:
                    cmd.extend([
                        "-af",
                        "highpass=f=85,acompressor=threshold=-18dB:ratio=2.4:attack=8:release=85:makeup=1.2dB,aecho=0.85:0.88:14:0.085,alimiter=limit=0.95",
                    ])
                cmd.extend(["-ar", "24000", "-ac", "1", "-c:a", "pcm_f32le", wav_tmp.name])
                subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
                samples, sr = sf.read(wav_tmp.name, dtype="float32")
                return np.asarray(samples, dtype=np.float32), int(sr)

            afconvert_bin = shutil.which("afconvert")
            if afconvert_bin:
                subprocess.run(
                    [afconvert_bin, "-f", "WAVE", "-d", "LEF32@24000", mp3_tmp.name, wav_tmp.name],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    check=True,
                )
                samples, sr = sf.read(wav_tmp.name, dtype="float32")
                arr = np.asarray(samples, dtype=np.float32)
                if polish:
                    arr = apply_studio_polish_pcm(arr, int(sr))
                return arr, int(sr)

            if importlib.util.find_spec("pydub") is not None:
                from pydub import AudioSegment

                seg = AudioSegment.from_file(mp3_tmp.name, format="mp3").set_channels(1)
                raw = np.array(seg.get_array_of_samples(), dtype=np.float32)
                raw /= float(1 << (8 * seg.sample_width - 1))
                if polish:
                    raw = apply_studio_polish_pcm(raw, seg.frame_rate)
                return raw, int(seg.frame_rate)

            raise RuntimeError("No MP3 decoder available (install ffmpeg or use macOS afconvert).")


class TTSEngine:
    """British J.A.R.V.I.S. TTS backend: edge-tts primary -> Kokoro 70/30 blend -> Piper -> say."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._kokoro = None
        self._kokoro_voice: str | np.ndarray | None = None
        self._edge_available = importlib.util.find_spec("edge_tts") is not None
        self._piper_available = False
        self._active_engine: str = "macos_say"
        self._stop_requested = False
        self._current_proc: subprocess.Popen[bytes] | None = None
        self._init_engine()

    @property
    def active_engine(self) -> str:
        return self._active_engine

    def _init_engine(self) -> None:
        preferred = self.settings.tts_engine
        self._try_load_kokoro()
        piper_model = Path(self.settings.tts_piper_model_path).expanduser()
        self._piper_available = bool(shutil.which("piper") and piper_model.exists())

        if preferred == "edge" and self._edge_available:
            self._active_engine = "edge-tts"
            logger.info(
                "Primary TTS set to edge-tts (%s, pitch=%s, rate=%s).",
                self.settings.tts_edge_voice,
                self.settings.tts_edge_pitch,
                self.settings.tts_edge_rate,
            )
            return

        if preferred in ("edge", "kokoro") and self._kokoro is not None:
            self._active_engine = "kokoro"
            return

        if preferred in ("edge", "kokoro", "piper") and self._piper_available:
            self._active_engine = "piper"
            return

        self._active_engine = "macos_say"
        logger.info("Using macOS native voice '%s' for local TTS.", self.settings.tts_macos_voice)

    def _try_load_kokoro(self) -> bool:
        if self._kokoro is not None:
            return True
        model_path = Path(self.settings.tts_kokoro_model_path).expanduser()
        voices_path = Path(self.settings.tts_kokoro_voices_path).expanduser()
        if not model_path.exists() or not voices_path.exists():
            return False
        try:
            from kokoro_onnx import Kokoro

            kokoro = Kokoro(str(model_path), str(voices_path))
            primary_name = self.settings.tts_kokoro_voice
            secondary_name = self.settings.tts_kokoro_secondary_voice
            ratio = max(0.0, min(1.0, float(self.settings.tts_kokoro_blend_ratio)))

            try:
                v_primary = kokoro.get_voice_style(primary_name)
                if secondary_name and secondary_name != primary_name and ratio < 1.0:
                    try:
                        v_secondary = kokoro.get_voice_style(secondary_name)
                        self._kokoro_voice = (
                            ratio * v_primary + (1.0 - ratio) * v_secondary
                        ).astype(np.float32)
                        logger.info(
                            "Kokoro offline voice blend loaded: %.0f%% %s + %.0f%% %s.",
                            ratio * 100,
                            primary_name,
                            (1.0 - ratio) * 100,
                            secondary_name,
                        )
                    except KeyError:
                        self._kokoro_voice = primary_name
                else:
                    self._kokoro_voice = primary_name
            except KeyError:
                self._kokoro_voice = primary_name

            self._kokoro = kokoro
            return True
        except Exception as exc:
            logger.warning("Failed to initialize kokoro-onnx: %s", exc)
            return False

    def stop(self) -> None:
        """Immediately interrupt active speech synthesis/playback."""
        self._stop_requested = True
        try:
            import sounddevice as sd

            sd.stop()
        except Exception:
            pass
        if self._current_proc and self._current_proc.poll() is None:
            try:
                self._current_proc.terminate()
            except Exception:
                pass

    def reset_stop(self) -> None:
        self._stop_requested = False

    def _synthesize_edge_sync(self, text: str) -> tuple[np.ndarray, int]:
        import edge_tts

        async def _fetch_mp3() -> bytes:
            communicate = edge_tts.Communicate(
                text=text,
                voice=self.settings.tts_edge_voice,
                pitch=self.settings.tts_edge_pitch,
                rate=self.settings.tts_edge_rate,
            )
            chunks: list[bytes] = []
            async for item in communicate.stream():
                if self._stop_requested:
                    break
                if item.get("type") == "audio":
                    chunks.append(item["data"])
            return b"".join(chunks)

        mp3_bytes = asyncio.run(asyncio.wait_for(_fetch_mp3(), timeout=12.0))
        if not mp3_bytes:
            raise RuntimeError("edge-tts returned empty audio stream")
        return _decode_mp3_to_pcm(mp3_bytes, polish=self.settings.tts_acoustic_polish)

    def _synthesize_kokoro_sync(self, text: str) -> tuple[np.ndarray, int]:
        assert self._kokoro is not None
        voice = self._kokoro_voice if self._kokoro_voice is not None else self.settings.tts_kokoro_voice
        samples, sample_rate = self._kokoro.create(
            text,
            voice=voice,
            speed=0.98,
            lang="en-gb",
        )
        arr = np.asarray(samples, dtype=np.float32)
        if self.settings.tts_acoustic_polish:
            arr = apply_studio_polish_pcm(arr, int(sample_rate))
        return arr, int(sample_rate)

    def _synthesize_piper_sync(self, text: str) -> tuple[np.ndarray, int]:
        import soundfile as sf

        with tempfile.NamedTemporaryFile(suffix=".wav", delete=True) as tmp:
            subprocess.run(
                [
                    "piper",
                    "--model",
                    str(Path(self.settings.tts_piper_model_path).expanduser()),
                    "--output_file",
                    tmp.name,
                ],
                input=text.encode("utf-8"),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=True,
            )
            samples, sr = sf.read(tmp.name, dtype="float32")
            arr = np.asarray(samples, dtype=np.float32)
            if self.settings.tts_acoustic_polish:
                arr = apply_studio_polish_pcm(arr, int(sr))
            return arr, int(sr)

    def synthesize_sentence_sync(self, sentence: str) -> tuple[str, tuple[np.ndarray, int] | str] | None:
        """Synthesize a sentence to polished PCM, or ('say', text) for macOS say fallback."""
        if self._stop_requested:
            return None
        text = clean_text_for_speech(sentence)
        if not text:
            return None

        # 1. Primary: edge-tts neural voice (online)
        if self.settings.tts_engine == "edge" and self._edge_available:
            try:
                pcm = self._synthesize_edge_sync(text)
                self._active_engine = "edge-tts"
                return ("pcm", pcm)
            except Exception as exc:
                logger.warning("edge-tts unavailable (%s); falling back to offline TTS.", exc)

        # 2. Offline neural fallback: kokoro-onnx (70/30 bm_george + bm_lewis blend)
        if self.settings.tts_engine in ("edge", "kokoro") and self._try_load_kokoro():
            try:
                pcm = self._synthesize_kokoro_sync(text)
                self._active_engine = "kokoro"
                return ("pcm", pcm)
            except Exception as exc:
                logger.warning("Kokoro synthesis failed (%s); checking next fallback.", exc)

        # 3. Offline Piper fallback
        if self.settings.tts_engine in ("edge", "kokoro", "piper") and self._piper_available:
            try:
                pcm = self._synthesize_piper_sync(text)
                self._active_engine = "piper"
                return ("pcm", pcm)
            except Exception as exc:
                logger.warning("Piper synthesis failed (%s); falling back to macOS say.", exc)

        # 4. Zero-setup macOS native British butler fallback
        self._active_engine = "macos_say"
        return ("say", text)

    def play_synthesized_sync(self, payload: tuple[str, tuple[np.ndarray, int] | str]) -> None:
        """Play synthesized PCM or invoke macOS `say`, interruptible via stop()."""
        if self._stop_requested:
            return
        kind, data = payload
        if kind == "pcm":
            import sounddevice as sd

            samples, sample_rate = data  # type: ignore[misc]
            if not self._stop_requested:
                output_device = refreshed_device(
                    sd, self.settings.jarvis_audio_output_device, "output"
                )
                sd.play(
                    samples,
                    samplerate=sample_rate,
                    blocking=True,
                    device=output_device,
                )
            return

        voice = self.settings.tts_macos_voice or "Daniel"
        if self._stop_requested:
            return
        self._current_proc = subprocess.Popen(
            ["say", "-v", voice, "-r", "182", str(data)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self._current_proc.wait()
        self._current_proc = None

    def speak_sentence_sync(self, sentence: str) -> None:
        """Convenience synchronous synthesize + play for a single sentence."""
        payload = self.synthesize_sentence_sync(sentence)
        if payload is not None and not self._stop_requested:
            self.play_synthesized_sync(payload)


class SentenceStreamTTS:
    """Streams text deltas into a pipelined sentence queue for instant, gapless playback."""

    def __init__(
        self,
        engine: TTSEngine,
        on_speaking_state: Callable[[bool], Awaitable[None]] | None = None,
        on_sentence_start: Callable[[str], Awaitable[None]] | None = None,
    ) -> None:
        self.engine = engine
        self.on_speaking_state = on_speaking_state
        self.on_sentence_start = on_sentence_start
        self._queue: asyncio.Queue[tuple[str, Future] | None] = asyncio.Queue()
        self._buffer = ""
        self._worker_task: asyncio.Task[None] | None = None
        self._speaking = False
        self._cancelled = False

    def start(self) -> None:
        self.engine.reset_stop()
        self._cancelled = False
        self._buffer = ""
        while not self._queue.empty():
            try:
                self._queue.get_nowait()
            except asyncio.QueueEmpty:
                break
        self._worker_task = asyncio.create_task(self._playback_loop())

    def _enqueue_sentence(self, sentence: str) -> None:
        loop = asyncio.get_running_loop()
        synth_future = loop.run_in_executor(None, self.engine.synthesize_sentence_sync, sentence)
        self._queue.put_nowait((sentence, synth_future))

    async def feed_delta(self, delta: str) -> None:
        if not delta:
            return
        self._buffer += delta
        sentences, self._buffer = split_complete_sentences(self._buffer)
        for sentence in sentences:
            self._enqueue_sentence(sentence)

    async def finish(self) -> None:
        tail = self._buffer.strip()
        self._buffer = ""
        if tail:
            self._enqueue_sentence(tail)
        await self._queue.put(None)
        if self._worker_task:
            await self._worker_task
            self._worker_task = None

    async def cancel(self) -> None:
        self._cancelled = True
        self.engine.stop()
        self._buffer = ""
        while not self._queue.empty():
            try:
                item = self._queue.get_nowait()
                if item is not None and not item[1].done():
                    item[1].cancel()
            except asyncio.QueueEmpty:
                break
        await self._queue.put(None)
        if self._worker_task:
            try:
                await self._worker_task
            except asyncio.CancelledError:
                pass
            self._worker_task = None
        if self._speaking and self.on_speaking_state:
            self._speaking = False
            await self.on_speaking_state(False)

    async def _playback_loop(self) -> None:
        while True:
            item = await self._queue.get()
            if item is None:
                break
            sentence, synth_future = item
            try:
                payload = await synth_future
            except asyncio.CancelledError:
                break
            if payload is None:
                continue
            if self._cancelled or self.engine._stop_requested:
                break
            if not self._speaking:
                self._speaking = True
                if self.on_speaking_state:
                    await self.on_speaking_state(True)
            # Reveal only when sound actually begins; this keeps the HUD and voice aligned.
            if self.on_sentence_start:
                await self.on_sentence_start(sentence)
            await asyncio.to_thread(self.engine.play_synthesized_sync, payload)
        if self._speaking:
            self._speaking = False
            if self.on_speaking_state:
                await self.on_speaking_state(False)
