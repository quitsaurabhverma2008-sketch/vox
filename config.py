"""Central configuration for the AI Calling Agent.

Every value can be overridden with an environment variable so the same
codebase runs unchanged on a laptop, a GPU box, or a headless server.
"""
from __future__ import annotations

import os
from pathlib import Path

BASE_DIR: Path = Path(__file__).resolve().parent
DATA_DIR: Path = Path(os.getenv("AI_AGENT_DATA_DIR", BASE_DIR / "data"))
DATA_DIR.mkdir(parents=True, exist_ok=True)

# ── Web server ────────────────────────────────────────────────────────────
SERVER_HOST: str = os.getenv("AI_AGENT_HOST", "0.0.0.0")
SERVER_PORT: int = int(os.getenv("AI_AGENT_PORT", "8000"))
LOG_LEVEL: str = os.getenv("LOG_LEVEL", "INFO").upper()

# ── Speech-to-Text (Faster-Whisper) ───────────────────────────────────────
WHISPER_MODEL_SIZE: str = os.getenv("WHISPER_MODEL_SIZE", "base")  # tiny|base|small|medium|large-v3
WHISPER_DEVICE: str = os.getenv("WHISPER_DEVICE", "auto")          # auto|cuda|cpu
WHISPER_COMPUTE_TYPE: str = os.getenv("WHISPER_COMPUTE_TYPE", "auto")  # auto|float16|int8|int8_float16
WHISPER_LANGUAGE: str | None = os.getenv("WHISPER_LANGUAGE") or None  # None = auto-detect

# ── LLM (Ollama local, Groq free-tier fallback) ───────────────────────────
OLLAMA_BASE_URL: str = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
OLLAMA_MODEL: str = os.getenv("OLLAMA_MODEL", "llama3:8b")
GROQ_API_KEY: str = os.getenv("GROQ_API_KEY", "")
GROQ_MODEL: str = os.getenv("GROQ_MODEL", "llama3-8b-8192")
LLM_TEMPERATURE: float = float(os.getenv("LLM_TEMPERATURE", "0.7"))
LLM_MAX_TOKENS: int = int(os.getenv("LLM_MAX_TOKENS", "300"))
LLM_TIMEOUT_S: float = float(os.getenv("LLM_TIMEOUT_S", "45"))

# ── Text-to-Speech (Edge-TTS) ─────────────────────────────────────────────
DEFAULT_VOICE: str = os.getenv("DEFAULT_VOICE", "en-US-AriaNeural")
TTS_RATE: str = os.getenv("TTS_RATE", "+0%")
TTS_VOLUME: str = os.getenv("TTS_VOLUME", "+0%")

# ── Audio pipeline ────────────────────────────────────────────────────────
SAMPLE_RATE: int = 16000            # Hz, matches browser capture context
FRAME_MS: int = 100                 # one VAD frame
UTTERANCE_MIN_MS: int = 400         # shorter than this = noise, discard
UTTERANCE_MAX_MS: int = 15000       # force-finalize long monologues
END_SILENCE_MS: int = 700           # trailing silence that ends a turn
PREROLL_MS: int = 250               # audio kept before speech trigger
ABS_SPEECH_THRESHOLD: float = 0.006 # absolute RMS floor (rejects silence-only rooms)

# ── Asterisk ARI (optional SIP trunk integration) ─────────────────────────
ASTERISK_ARI_URL: str = os.getenv("ASTERISK_ARI_URL", "http://localhost:8088")
ASTERISK_ARI_USER: str = os.getenv("ASTERISK_ARI_USER", "ai-agent")
ASTERISK_ARI_PASS: str = os.getenv("ASTERISK_ARI_PASS", "")
ASTERISK_APP_NAME: str = os.getenv("ASTERISK_APP_NAME", "ai-agent")
ASTERISK_ENABLED: bool = os.getenv("ASTERISK_ENABLED", "0") == "1"

# ── WhatsApp channel (Baileys sidecar) ───────────────────────────────────
WA_ENABLED: bool = os.getenv("WA_ENABLED", "1") == "1"   # auto-start sidecar
WA_SIDECAR_PORT: int = int(os.getenv("WA_SIDECAR_PORT", "8001"))
WA_SIDECAR_URL: str = os.getenv("WA_SIDECAR_URL", f"http://127.0.0.1:{WA_SIDECAR_PORT}")
WA_MEDIA_DIR: Path = DATA_DIR / "wa_media"
WA_MAX_HISTORY: int = int(os.getenv("WA_MAX_HISTORY", "16"))

# ── Defaults ──────────────────────────────────────────────────────────────
DEFAULT_SYSTEM_PROMPT: str = (
    "You are VOX, a friendly AI voice agent answering phone calls. "
    "Keep every reply short and conversational — one to three sentences — "
    "because it will be spoken aloud. Never use markdown, lists, or emoji. "
    "If you do not know something, say so plainly and offer the next best step. "
    "Always reply in the language the caller is using."
)

VIRTUAL_EXTENSIONS: dict[str, dict] = {
    "1001": {"name": "Front Desk (EN)", "type": "ai", "voice": "en-US-AriaNeural"},
    "1002": {"name": "Front Desk (HI)", "type": "ai", "voice": "hi-IN-SwaraNeural"},
    "1003": {"name": "Support (Hinglish)", "type": "ai", "voice": "en-IN-PrabhatNeural"},
}

MAX_CONCURRENT_SESSIONS: int = 8


def as_dict() -> dict:
    """Public view of config used by /api/config (secrets masked)."""
    return {
        "server_host": SERVER_HOST,
        "server_port": SERVER_PORT,
        "whisper_model_size": WHISPER_MODEL_SIZE,
        "ollama_base_url": OLLAMA_BASE_URL,
        "ollama_model": OLLAMA_MODEL,
        "groq_configured": bool(GROQ_API_KEY),
        "default_voice": DEFAULT_VOICE,
        "tts_rate": TTS_RATE,
        "system_prompt": DEFAULT_SYSTEM_PROMPT,
        "sample_rate": SAMPLE_RATE,
        "asterisk_enabled": ASTERISK_ENABLED,
    }
