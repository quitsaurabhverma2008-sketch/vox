"""Shared channel contracts.

A Channel is any transport that carries conversations to/from the AI
brain — browser softphone, WhatsApp, a future PSTN dongle. Channels own
their transport plumbing; the brain (LLM/STT/TTS) is injected.
"""
from __future__ import annotations

from abc import ABC
from dataclasses import dataclass, field


@dataclass
class ChannelMessage:
    """Normalized inbound message from any channel."""
    channel: str                       # "whatsapp" | "softphone" | ...
    sender_id: str                     # jid / extension / session id
    sender_name: str = ""
    kind: str = "text"                 # text | voice | other
    text: str = ""
    media: bytes | None = None         # raw audio bytes when kind == voice
    mime: str = ""
    ts: float = 0.0


@dataclass
class ConversationStore:
    """Per-sender rolling history shared by channels."""
    limit_per_sender: int = 16
    max_senders: int = 50
    _hist: dict[str, list[dict]] = field(default_factory=dict)

    def get(self, sender_id: str) -> list[dict]:
        return self._hist.get(sender_id, [])

    def append(self, sender_id: str, role: str, content: str) -> None:
        h = self._hist.setdefault(sender_id, [])
        h.append({"role": role, "content": content})
        if len(h) > self.limit_per_sender:
            del h[: len(h) - self.limit_per_sender]
        if len(self._hist) > self.max_senders:
            oldest = next(iter(self._hist))
            self._hist.pop(oldest, None)

    def reset(self, sender_id: str) -> None:
        self._hist.pop(sender_id, None)

    def reset_all(self) -> None:
        self._hist.clear()


class BaseChannel(ABC):
    name = "channel"

    def __init__(self) -> None:
        self.memory = ConversationStore()
        self._log_sink = None

    def bind_logger(self, sink) -> None:
        self._log_sink = sink

    async def log(self, message: str, level: str = "info") -> None:
        if self._log_sink:
            try:
                await self._log_sink(message=message, level=level)
            except Exception:
                pass
