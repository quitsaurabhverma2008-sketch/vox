"""Faster-Whisper STT engine.

The model loads lazily in a background thread so the web UI is up
immediately; the first transcription simply waits for readiness.
GPU is auto-detected and falls back to CPU (int8) gracefully.
"""
from __future__ import annotations

import asyncio
import logging
import threading
import time

import numpy as np

logger = logging.getLogger("vox.stt")


class STTEngine:
    def __init__(
        self,
        model_size: str = "base",
        device: str = "auto",
        compute_type: str = "auto",
        language: str | None = None,
    ):
        self.model_size = model_size
        self.device_request = device
        self.compute_request = compute_type
        self.language = language
        self.model = None
        self.status: str = "loading"  # loading|ready|error
        self.error: str = ""
        self.resolved_device: str = "?"
        self.resolved_compute: str = "?"
        self._lock = threading.Lock()          # whisper is not reentrant
        self._loop: asyncio.AbstractEventLoop | None = None

    # ── lifecycle ─────────────────────────────────────────────────────
    def load_in_background(self) -> None:
        """Kick off model load on a daemon thread; never blocks startup."""
        def _worker():
            try:
                t0 = time.monotonic()
                self._resolve_device()
                from faster_whisper import WhisperModel  # lazy import

                self.model = WhisperModel(
                    self.model_size,
                    device=self.resolved_device,
                    compute_type=self.resolved_compute,
                )
                self.status = "ready"
                logger.info(
                    "Whisper '%s' ready on %s/%s in %.1fs",
                    self.model_size, self.resolved_device,
                    self.resolved_compute, time.monotonic() - t0,
                )
            except Exception as exc:  # pragma: no cover - depends on env
                self.status = "error"
                self.error = str(exc)
                logger.exception("Whisper load failed: %s", exc)

        threading.Thread(target=_worker, name="whisper-load", daemon=True).start()

    def _resolve_device(self) -> None:
        device = self.device_request
        if device == "auto":
            try:
                import ctranslate2

                device = "cuda" if ctranslate2.get_cuda_device_count() > 0 else "cpu"
            except Exception:
                device = "cpu"
        compute = self.compute_request
        if compute == "auto":
            compute = "float16" if device == "cuda" else "int8"
        self.resolved_device, self.resolved_compute = device, compute

    async def wait_ready(self, timeout: float = 120.0) -> bool:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while self.status == "loading" and loop.time() < deadline:
            await asyncio.sleep(0.25)
        return self.status == "ready"

    # ── transcription ─────────────────────────────────────────────────
    @staticmethod
    def pcm16_to_float32(pcm: bytes) -> np.ndarray:
        return np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0

    async def transcribe(self, pcm16: bytes, sample_rate: int = 16000) -> dict:
        """Transcribe int16 PCM bytes. Returns text + timing metadata."""
        audio = self.pcm16_to_float32(pcm16)
        duration_s = len(audio) / sample_rate
        if audio.size < sample_rate * 0.15 or self.status != "ready":
            return {"text": "", "language": "", "latency_ms": 0.0}

        def _run():
            with self._lock:
                segments, info = self.model.transcribe(
                    audio,
                    language=self.language,
                    beam_size=1,          # latency over marginal accuracy
                    vad_filter=False,     # our VAD already gated the audio
                    condition_on_previous_text=False,
                )
                return " ".join(s.text for s in segments).strip(), info.language

        loop = asyncio.get_running_loop()
        t0 = time.monotonic()
        text, lang = await loop.run_in_executor(None, _run)
        latency_ms = (time.monotonic() - t0) * 1000
        logger.info("STT %dms: %r", latency_ms, text[:80])
        return {
            "text": text,
            "language": lang or "",
            "audio_s": round(duration_s, 2),
            "latency_ms": round(latency_ms, 1),
        }
