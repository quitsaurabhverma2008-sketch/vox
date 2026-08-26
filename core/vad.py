"""Energy-based voice-activity detector.

Tracks a slowly-adapting noise floor and flags speech when the incoming
RMS rises clearly above it. Zero external dependencies — runs on raw
int16 PCM frames so it adds no latency to the audio path.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np


@dataclass
class VADConfig:
    frame_ms: int = 100
    end_silence_ms: int = 700
    min_utterance_ms: int = 400
    max_utterance_ms: int = 15000
    absolute_threshold: float = 0.006   # reject rooms that are pure silence
    noise_adapt_rate: float = 0.05      # EMA speed while below threshold
    speech_ratio: float = 2.8           # trigger when rms > floor * ratio


@dataclass
class VADState:
    triggered: bool = False
    trailing_silence_frames: int = 0
    voiced_frames: int = 0
    noise_floor: float = 0.0035
    _preroll: list[bytes] = field(default_factory=list)
    _utterance: list[bytes] = field(default_factory=list)


class EnergyVAD:
    """Feed 16-bit mono PCM frames; get back utterances."""

    def __init__(self, sample_rate: int = 16000, cfg: VADConfig | None = None):
        self.sample_rate = sample_rate
        self.cfg = cfg or VADConfig(frame_ms=100)
        self.state = VADState()
        self._preroll_max = max(1, int(250 / self.cfg.frame_ms))  # ~250 ms

    @property
    def preroll_ms(self) -> int:
        return self._preroll_max * self.cfg.frame_ms

    def is_speech(self, pcm_frame: bytes) -> bool:
        """Classify one frame; also adapts the noise floor during quiet."""
        audio = np.frombuffer(pcm_frame, dtype=np.int16).astype(np.float32)
        if audio.size == 0:
            return False
        rms = float(np.sqrt(np.mean(np.square(audio))) / 32768.0)

        st = self.state
        threshold = max(
            st.noise_floor * self.cfg.speech_ratio,
            self.cfg.absolute_threshold,
        )
        if rms >= threshold:
            return True

        # Quiet frame: pull the floor toward the current level (slow EMA).
        st.noise_floor += (rms - st.noise_floor) * self.cfg.noise_adapt_rate
        return False

    def feed(self, pcm_frame: bytes) -> bytes | None:
        """Consume one frame. Returns a complete utterance or None."""
        cfg, st = self.cfg, self.state
        speech = self.is_speech(pcm_frame)

        if not st.triggered:
            st._preroll.append(pcm_frame)
            if len(st._preroll) > self._preroll_max:
                st._preroll.pop(0)
            if speech:
                st.triggered = True
                st.voiced_frames = 1
                st.trailing_silence_frames = 0
                st._utterance = list(st._preroll)
                st._utterance.append(pcm_frame)
            return None

        # Inside an utterance.
        st._utterance.append(pcm_frame)
        if speech:
            st.voiced_frames += 1
            st.trailing_silence_frames = 0
        else:
            st.trailing_silence_frames += 1

        duration_ms = len(st._utterance) * cfg.frame_ms
        ended = (
            (st.trailing_silence_frames * cfg.frame_ms >= cfg.end_silence_ms
             and duration_ms >= cfg.min_utterance_ms)
            or duration_ms >= cfg.max_utterance_ms
        )
        if ended:
            return self.take_utterance()
        return None

    def take_utterance(self) -> bytes:
        """Finalize whatever is buffered and reset for the next turn."""
        st = self.state
        utterance = b"".join(st._utterance)
        voiced = st.voiced_frames
        st.triggered = False
        st.trailing_silence_frames = 0
        st.voiced_frames = 0
        st._utterance.clear()
        st._preroll.clear()

        voiced_ms = voiced * self.cfg.frame_ms
        if voiced_ms < self.cfg.min_utterance_ms:
            return b""  # was only breath/noise
        return utterance

    def reset(self) -> None:
        st = self.state
        st.triggered = False
        st.trailing_silence_frames = 0
        st.voiced_frames = 0
        st._utterance.clear()
        st._preroll.clear()
