"""Edge-TTS engine — free Microsoft neural voices, streamed or whole-file.

Generates MP3 bytes suitable for direct playback in the browser.
"""
from __future__ import annotations

import io
import logging
import time

logger = logging.getLogger("vox.tts")


class TTSEngine:
    def __init__(self, default_voice: str = "en-US-AriaNeural",
                 rate: str = "+0%", volume: str = "+0%"):
        self.default_voice = default_voice
        self.rate = rate
        self.volume = volume

    async def synthesize(self, text: str, voice: str | None = None,
                         rate: str | None = None) -> bytes:
        """Return complete MP3 audio for `text` (b"" on failure)."""
        if not text.strip():
            return b""
        import edge_tts  # lazy import keeps boot fast

        t0 = time.monotonic()
        try:
            communicate = edge_tts.Communicate(
                text=text,
                voice=voice or self.default_voice,
                rate=rate or self.rate,
                volume=self.volume,
            )
            buf = io.BytesIO()
            async for chunk in communicate.stream():
                if chunk["type"] == "audio":
                    buf.write(chunk["data"])
            audio = buf.getvalue()
        except Exception as exc:
            logger.error("TTS failed (%s): %s", voice or self.default_voice, exc)
            return b""

        latency_ms = round((time.monotonic() - t0) * 1000, 1)
        logger.info("TTS %dms → %d bytes", latency_ms, len(audio))
        return audio

    async def list_voices(self) -> list[dict]:
        import edge_tts

        voices = await edge_tts.list_voices()
        return [
            {
                "name": v["ShortName"],
                "gender": v["Gender"],
                "locale": v["Locale"],
            }
            for v in sorted(voices, key=lambda x: x["ShortName"])
        ]
