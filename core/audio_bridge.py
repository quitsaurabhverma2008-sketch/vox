"""Full-duplex voice pipeline: VAD → Whisper → LLM → Edge-TTS.

Each WebSocket session owns a VoiceSession. Binary audio frames feed
the VAD; a completed utterance spawns one `process_turn()` task that
runs STT → LLM → TTS and pushes typed JSON messages back to the caller.
While the agent is thinking/speaking, incoming audio is discarded
(half-duplex guard against echo/self-transcription).
"""
from __future__ import annotations

import asyncio
import base64
import logging
import time
from dataclasses import dataclass, field

import numpy as np

from config import (
    ABS_SPEECH_THRESHOLD,
    END_SILENCE_MS,
    FRAME_MS,
    PREROLL_MS,
    SAMPLE_RATE,
    UTTERANCE_MAX_MS,
    UTTERANCE_MIN_MS,
)
from core.llm_engine import LLMEngine
from core.stt_engine import STTEngine
from core.tts_engine import TTSEngine
from core.vad import EnergyVAD

logger = logging.getLogger("vox.bridge")


@dataclass
class TurnMetrics:
    stt_ms: float = 0.0
    llm_ms: float = 0.0
    tts_ms: float = 0.0
    provider: str = ""
    user_text: str = ""
    agent_text: str = ""


@dataclass
class VoiceSession:
    session_id: str
    call_id: str
    system_prompt: str
    voice: str
    vad: EnergyVAD
    history: list[dict] = field(default_factory=list)
    state: str = "listening"          # listening|thinking|speaking|closed
    turns: int = 0
    started_at: float = field(default_factory=time.time)
    last_metrics: TurnMetrics | None = None
    metrics_history: list[TurnMetrics] = field(default_factory=list)
    record_id: str = ""               # persistent HistoryStore entry

    def summary(self) -> dict:
        return {
            "session_id": self.session_id,
            "call_id": self.call_id,
            "state": self.state,
            "turns": self.turns,
            "duration_s": round(time.time() - self.started_at, 1),
        }


class AudioBridge:
    def __init__(self, stt: STTEngine, llm: LLMEngine, tts: TTSEngine):
        self.stt = stt
        self.llm = llm
        self.tts = tts
        self.sessions: dict[str, VoiceSession] = {}
        self.history = None                  # HistoryStore, injected by app
        self._log_sink = None  # async callable(dict) set by the server

    # ── logging hub ───────────────────────────────────────────────────
    def bind_logger(self, sink) -> None:
        self._log_sink = sink

    async def log(self, message: str, level: str = "info", session_id: str = "") -> None:
        logger.log(getattr(logging, level.upper(), logging.INFO), "%s", message)
        if self._log_sink:
            try:
                await self._log_sink(message=message, level=level, ts=time.time())
            except Exception:  # sink must never break the pipeline
                pass

    # ── session management ────────────────────────────────────────────
    def open_session(self, session_id: str, call_id: str,
                     system_prompt: str, voice: str,
                     peer: str = "", peer_name: str = "",
                     direction: str = "outbound") -> VoiceSession:
        vad = EnergyVAD(
            sample_rate=SAMPLE_RATE,
            cfg=None,
        )
        vad.cfg.frame_ms = FRAME_MS
        vad.cfg.end_silence_ms = END_SILENCE_MS
        vad.cfg.min_utterance_ms = UTTERANCE_MIN_MS
        vad.cfg.max_utterance_ms = UTTERANCE_MAX_MS
        vad.cfg.absolute_threshold = ABS_SPEECH_THRESHOLD
        vad._preroll_max = max(1, PREROLL_MS // FRAME_MS)
        record_id = ""
        if self.history:
            record_id = self.history.begin(
                channel="softphone", peer=peer or call_id,
                name=peer_name, direction=direction)
        session = VoiceSession(
            session_id=session_id,
            call_id=call_id,
            system_prompt=system_prompt,
            voice=voice,
            vad=vad,
            record_id=record_id,
        )
        self.sessions[session_id] = session
        return session

    def close_session(self, session_id: str) -> dict | None:
        s = self.sessions.pop(session_id, None)
        if not s:
            return None
        s.state = "closed"
        if self.history and s.record_id:
            self.history.finish(
                s.record_id,
                duration_s=time.time() - s.started_at,
                meta={"turns": s.turns},
            )
        return {
            **s.summary(),
            "history_len": len(s.history),
            "avg_turn_s": round(
                sum(
                    (m.stt_ms + m.llm_ms + m.tts_ms) / 1000
                    for m in s.metrics_history
                ) / max(len(s.metrics_history), 1), 2),
        }

    # ── realtime path ─────────────────────────────────────────────────
    def feed_audio(self, session: VoiceSession, pcm16: bytes) -> bytes | None:
        """Feed live mic audio. Returns a finished utterance, if any."""
        if session.state != "listening":
            return None  # half-duplex: ignore audio while thinking/speaking
        return session.vad.feed(pcm_frame=pcm16)

    # ── the turn ──────────────────────────────────────────────────────
    async def process_turn(
        self,
        session: VoiceSession,
        utterance_pcm: bytes,
        send: "asyncio.Callable[[dict], None]",
        provider_hint: str | None = None,
    ) -> None:
        """STT → LLM → TTS for one completed utterance."""
        m = TurnMetrics()
        session.last_metrics = m

        # 1 — Speech-to-text ------------------------------------------------
        session.state = "thinking"
        await send({"type": "state", "state": "thinking"})
        stt = await self.stt.transcribe(utterance_pcm, SAMPLE_RATE)
        m.stt_ms = stt["latency_ms"]
        user_text = stt["text"].strip()

        if not user_text:
            await self.log("VAD fired but no words recovered — back to listening",
                           level="warn", session_id=session.session_id)
            session.state = "listening"
            session.vad.reset()
            await send({"type": "state", "state": "listening"})
            return

        m.user_text = user_text
        session.history.append({"role": "user", "content": user_text})
        if self.history and session.record_id:
            self.history.add_turn(session.record_id, "caller", user_text,
                                  extra={"stt_ms": m.stt_ms})
        await self.log(f"Caller: {user_text}", session_id=session.session_id)
        await send({
            "type": "transcript",
            "role": "user",
            "text": user_text,
            "language": stt.get("language", ""),
            "stt_ms": m.stt_ms,
        })

        # 2 — Brain ----------------------------------------------------------
        reply = await self.llm.generate(
            user_text=user_text,
            system_prompt=session.system_prompt,
            history=session.history[:-1],
            provider=provider_hint,
        )
        m.llm_ms = reply["latency_ms"]
        m.provider = reply["provider"]
        agent_text = reply["text"]

        # 3 — Voice ----------------------------------------------------------
        t0 = time.monotonic()
        mp3 = await self.tts.synthesize(agent_text, voice=session.voice)
        m.tts_ms = round((time.monotonic() - t0) * 1000, 1)

        session.history.append({"role": "assistant", "content": agent_text})
        session.turns += 1
        m.agent_text = agent_text
        session.metrics_history.append(m)
        if self.history and session.record_id:
            self.history.add_turn(session.record_id, "agent", agent_text,
                                  extra={"provider": reply["provider"],
                                         "llm_ms": m.llm_ms,
                                         "tts_ms": m.tts_ms})

        await self.log(f"Agent ({reply['provider']}): {agent_text}",
                       session_id=session.session_id)
        await send({
            "type": "response",
            "role": "agent",
            "text": agent_text,
            "audio_b64": base64.b64encode(mp3).decode() if mp3 else "",
            "has_audio": bool(mp3),
            "provider": reply["provider"],
            "tokens": reply.get("tokens", 0),
            "stt_ms": m.stt_ms,
            "llm_ms": m.llm_ms,
            "tts_ms": m.tts_ms,
            "turn": session.turns,
        })

        if mp3:
            session.state = "speaking"
            await send({"type": "state", "state": "speaking"})
        else:
            session.state = "listening"
            await send({"type": "state", "state": "listening"})

    @staticmethod
    def rms_of(pcm16: bytes) -> float:
        audio = np.frombuffer(pcm16, dtype=np.int16).astype(np.float32)
        if audio.size == 0:
            return 0.0
        return float(np.sqrt(np.mean(np.square(audio))) / 32768.0)
