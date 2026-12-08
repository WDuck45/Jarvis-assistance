"""Always-on local wake-word detection ("Hey Jarvis") + Silero VAD speech capture."""

from __future__ import annotations

import asyncio
from collections import deque
import logging
from typing import Awaitable, Callable

import numpy as np
import torch

from jarvis.audio.chime import play_activation_chime
from jarvis.audio.devices import refreshed_device
from jarvis.audio.stt import WhisperSTT
from jarvis.config import Settings

logger = logging.getLogger(__name__)

SAMPLE_RATE = 16000
FRAME_SAMPLES = 1280  # 80ms at 16kHz (optimal for openWakeWord)
VAD_CHUNK_SAMPLES = 512  # 32ms at 16kHz (required by Silero VAD v5)


class SileroVADWrapper:
    """Voice Activity Detection using silero-vad with adaptive energy fallback."""

    def __init__(self, threshold: float = 0.48) -> None:
        self.threshold = threshold
        self._model = None
        self._use_silero = False
        self._load_model()

    def _load_model(self) -> None:
        try:
            from silero_vad import load_silero_vad

            self._model = load_silero_vad(onnx=True)
            self._use_silero = True
            logger.info("Silero VAD (ONNX) loaded.")
        except Exception as exc:
            logger.info("Silero VAD unavailable (%s); using RMS energy VAD fallback.", exc)
            self._use_silero = False

    def reset(self) -> None:
        if self._use_silero and self._model is not None and hasattr(self._model, "reset_states"):
            self._model.reset_states()

    def is_speech(self, frame_int16: np.ndarray) -> bool:
        """Evaluate 16kHz mono int16 audio frame for speech activity."""
        if frame_int16.size == 0:
            return False

        if self._use_silero and self._model is not None:
            float_audio = frame_int16.astype(np.float32) / 32768.0
            # Process in 512-sample windows for Silero VAD v5
            max_prob = 0.0
            for start in range(0, len(float_audio) - VAD_CHUNK_SAMPLES + 1, VAD_CHUNK_SAMPLES):
                chunk = float_audio[start : start + VAD_CHUNK_SAMPLES]
                tensor_chunk = torch.from_numpy(chunk).unsqueeze(0)
                prob = float(self._model(tensor_chunk, SAMPLE_RATE))
                if prob > max_prob:
                    max_prob = prob
            return max_prob >= self.threshold

        rms = float(np.sqrt(np.mean(np.square(frame_int16.astype(np.float32) / 32768.0))))
        return rms >= 0.018


class VoiceActivationPipeline:
    """Continuously listens for 'Hey Jarvis', captures speech via VAD, and runs STT."""

    def __init__(
        self,
        settings: Settings,
        stt: WhisperSTT,
        on_wake: Callable[[], Awaitable[None]],
        on_transcript: Callable[[str], Awaitable[None]],
        on_listening_state: Callable[[bool], Awaitable[None]],
        on_audio_level: Callable[[float], Awaitable[None]],
    ) -> None:
        self.settings = settings
        self.stt = stt
        self.on_wake = on_wake
        self.on_transcript = on_transcript
        self.on_listening_state = on_listening_state
        self.on_audio_level = on_audio_level

        self._vad = SileroVADWrapper()
        self._oww_model = None
        self._porcupine = None
        self._running = False
        self._paused_for_tts = False
        self._manual_trigger_event = asyncio.Event()
        self._task: asyncio.Task[None] | None = None

    def set_tts_active(self, active: bool) -> None:
        """Pause wake-word detection while J.A.R.V.I.S. is speaking to prevent self-triggering."""
        self._paused_for_tts = active

    def trigger_manual_listen(self) -> None:
        """Manually trigger speech capture (e.g. clicking the HUD orb mic button)."""
        self._manual_trigger_event.set()

    def _init_wake_word_model(self) -> str:
        engine = self.settings.wake_word_engine
        if engine == "none":
            return "none"

        if engine == "porcupine" and self.settings.porcupine_access_key.strip():
            try:
                import pvporcupine

                self._porcupine = pvporcupine.create(
                    access_key=self.settings.porcupine_access_key.strip(),
                    keywords=["jarvis"],
                )
                logger.info("Porcupine wake-word engine initialized ('jarvis').")
                return "porcupine"
            except Exception as exc:
                logger.warning("Porcupine init failed (%s); falling back to openWakeWord.", exc)

        try:
            from openwakeword.model import Model
            import openwakeword.utils

            model_name = self.settings.wake_word_model
            try:
                self._oww_model = Model(wakeword_models=[model_name], inference_framework="onnx")
            except Exception:
                openwakeword.utils.download_models([model_name])
                self._oww_model = Model(wakeword_models=[model_name], inference_framework="onnx")
            logger.info("openWakeWord initialized for '%s'.", model_name)
            return "openwakeword"
        except Exception as exc:
            logger.warning(
                "Wake-word engine unavailable (%s). Voice activation can still be triggered manually from the HUD.",
                exc,
            )
            return "manual_only"

    async def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._task = asyncio.create_task(self._run_loop())

    async def stop(self) -> None:
        self._running = False
        self._manual_trigger_event.set()
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        if self._porcupine is not None:
            try:
                self._porcupine.delete()
            except Exception:
                pass
            self._porcupine = None

    async def _run_loop(self) -> None:
        mode = await asyncio.to_thread(self._init_wake_word_model)
        if not self.settings.voice_activation_enabled and mode != "none":
            mode = "manual_only"

        try:
            import sounddevice as sd
        except Exception as exc:
            logger.warning("sounddevice unavailable (%s); microphone listening disabled.", exc)
            return

        loop = asyncio.get_running_loop()
        audio_queue: asyncio.Queue[np.ndarray] = asyncio.Queue(maxsize=64)

        def _enqueue_audio(chunk: np.ndarray) -> None:
            try:
                audio_queue.put_nowait(chunk)
            except asyncio.QueueFull:
                # Drop the oldest queued frame to keep latency bounded.
                try:
                    audio_queue.get_nowait()
                    audio_queue.put_nowait(chunk)
                except (asyncio.QueueEmpty, asyncio.QueueFull):
                    pass

        def _audio_callback(indata: np.ndarray, _frames: int, _time_info: object, status: object) -> None:
            if status:
                logger.debug("Audio input status: %s", status)
            # PortAudio reuses its input buffer after this callback returns.
            chunk = np.array(indata[:, 0], dtype=np.int16, copy=True)
            loop.call_soon_threadsafe(_enqueue_audio, chunk)

        try:
            input_device = refreshed_device(
                sd, self.settings.jarvis_audio_input_device, "input"
            )
            stream = sd.InputStream(
                samplerate=SAMPLE_RATE,
                channels=1,
                dtype="int16",
                blocksize=FRAME_SAMPLES,
                callback=_audio_callback,
                device=input_device,
            )
        except Exception as exc:
            logger.warning("Could not open microphone input stream (%s).", exc)
            return

        try:
            with stream:
                logger.info("Microphone stream active (wake-word mode: %s).", mode)
                cooldown_until = 0.0

                while self._running:
                    if self._manual_trigger_event.is_set():
                        self._manual_trigger_event.clear()
                        await self._handle_wake_and_capture(audio_queue)
                        cooldown_until = loop.time() + 1.0
                        continue

                    try:
                        frame = await asyncio.wait_for(audio_queue.get(), timeout=0.25)
                    except asyncio.TimeoutError:
                        continue

                    if self._paused_for_tts or loop.time() < cooldown_until:
                        continue

                    detected = False
                    if mode == "openwakeword" and self._oww_model is not None:
                        preds = await asyncio.to_thread(self._oww_model.predict, frame)
                        score = max((float(v) for v in preds.values()), default=0.0)
                        if score >= self.settings.wake_word_threshold:
                            detected = True
                            if hasattr(self._oww_model, "reset"):
                                self._oww_model.reset()
                    elif mode == "porcupine" and self._porcupine is not None:
                        fl = self._porcupine.frame_length
                        for start in range(0, len(frame) - fl + 1, fl):
                            if self._porcupine.process(frame[start : start + fl]) >= 0:
                                detected = True
                                break

                    if detected:
                        await self._handle_wake_and_capture(audio_queue)
                        cooldown_until = loop.time() + 1.2
        except asyncio.CancelledError:
            pass

    async def _handle_wake_and_capture(self, audio_queue: asyncio.Queue[np.ndarray]) -> None:
        # Flush stale queued audio
        while not audio_queue.empty():
            try:
                audio_queue.get_nowait()
            except asyncio.QueueEmpty:
                break

        await self.on_wake()
        await play_activation_chime(self.settings)
        await self.on_listening_state(True)

        self._vad.reset()
        pre_roll: deque[np.ndarray] = deque(maxlen=6)  # ~0.48s pre-roll
        recorded: list[np.ndarray] = []
        speech_started = False
        silence_frames = 0
        max_silence_frames = 8  # ~0.64s silence after speech ends (tight VAD)
        max_wait_frames = 60  # ~4.8s before giving up if no speech detected
        max_total_frames = 185  # ~14.8s max command length
        total_frames = 0

        try:
            while self._running and total_frames < max_total_frames:
                try:
                    frame = await asyncio.wait_for(audio_queue.get(), timeout=0.5)
                except asyncio.TimeoutError:
                    break
                total_frames += 1

                rms = float(np.sqrt(np.mean(np.square(frame.astype(np.float32) / 32768.0))))
                level = min(1.0, rms * 8.0)
                await self.on_audio_level(level)

                is_speech = await asyncio.to_thread(self._vad.is_speech, frame)
                if is_speech:
                    if not speech_started:
                        speech_started = True
                        recorded.extend(pre_roll)
                    recorded.append(frame)
                    silence_frames = 0
                else:
                    if speech_started:
                        recorded.append(frame)
                        silence_frames += 1
                        if silence_frames >= max_silence_frames:
                            break
                    else:
                        pre_roll.append(frame)
                        if total_frames >= max_wait_frames:
                            break
        finally:
            await self.on_audio_level(0.0)
            await self.on_listening_state(False)

        if not speech_started or not recorded:
            return

        pcm_int16 = np.concatenate(recorded)
        pcm_float32 = pcm_int16.astype(np.float32) / 32768.0
        transcript = await self.stt.transcribe(pcm_float32, SAMPLE_RATE)
        if transcript:
            await self.on_transcript(transcript)
