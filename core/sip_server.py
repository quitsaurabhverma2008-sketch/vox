"""Virtual extension registry and call-session bookkeeping.

This is the in-process "PBX": extensions are created/removed at runtime
from the dashboard, and every browser softphone call is tracked as a
CallSession with proper lifecycle (ringing → active → ended).
An optional Asterisk ARI connector can be enabled via config for real
SIP trunk dialing.
"""
from __future__ import annotations

import asyncio
import logging
import time
import uuid
from dataclasses import dataclass, field

logger = logging.getLogger("vox.sip")


@dataclass
class CallSession:
    call_id: str
    caller: str
    callee: str
    direction: str = "outbound"          # outbound|inbound
    state: str = "ringing"               # ringing|active|ended|missed
    started_at: float = field(default_factory=time.time)
    answered_at: float = 0.0
    ended_at: float = 0.0
    end_reason: str = ""

    @property
    def duration_s(self) -> float:
        if not self.answered_at:
            return 0.0
        return (self.ended_at or time.time()) - self.answered_at

    def to_dict(self) -> dict:
        return {
            "call_id": self.call_id,
            "caller": self.caller,
            "callee": self.callee,
            "direction": self.direction,
            "state": self.state,
            "duration_s": round(self.duration_s, 1),
            "started_at": self.started_at,
        }


@dataclass
class Extension:
    number: str
    name: str
    ext_type: str = "ai"                 # ai|device
    voice: str = "en-US-AriaNeural"
    created_at: float = field(default_factory=time.time)

    def to_dict(self, busy: bool = False) -> dict:
        return {
            "number": self.number,
            "name": self.name,
            "type": self.ext_type,
            "voice": self.voice,
            "busy": busy,
        }


class VirtualNumberManager:
    def __init__(self, default_extensions: dict[str, dict] | None = None):
        self._extensions: dict[str, Extension] = {}
        self._calls: dict[str, CallSession] = {}
        self._busy: set[str] = set()
        self._events: list[tuple[str, dict]] = []   # ring buffer of last events
        if default_extensions:
            for number, spec in default_extensions.items():
                self.register(number=number, name=spec["name"],
                              ext_type=spec.get("type", "ai"),
                              voice=spec.get("voice", "en-US-AriaNeural"))

    # ── extensions ────────────────────────────────────────────────────
    def register(self, number: str, name: str, ext_type: str = "ai",
                 voice: str = "en-US-AriaNeural") -> Extension | None:
        number = number.strip()
        if not number or not name.strip():
            return None
        ext = Extension(number=number, name=name.strip(), ext_type=ext_type, voice=voice)
        self._extensions[number] = ext
        logger.info("Extension registered %s (%s)", number, name)
        return ext

    def unregister(self, number: str) -> bool:
        if number in self._extensions and number not in self._busy:
            del self._extensions[number]
            logger.info("Extension removed %s", number)
            return True
        return False

    def get(self, number: str) -> Extension | None:
        return self._extensions.get(number)

    def list(self) -> list[dict]:
        return [e.to_dict(busy=e.number in self._busy)
                for e in sorted(self._extensions.values(), key=lambda x: x.number)]

    # ── calls ─────────────────────────────────────────────────────────
    def place_call(self, caller: str, callee: str) -> CallSession | None:
        """Create an outbound call session to a registered extension."""
        ext = self._extensions.get(callee)
        if not ext or callee in self._busy:
            return None
        call = CallSession(
            call_id=uuid.uuid4().hex[:12],
            caller=caller,
            callee=callee,
            direction="outbound",
            state="ringing",
        )
        self._calls[call.call_id] = call
        self._record("call.ringing", call.to_dict())
        return call

    def receive_call(self, caller: str, callee: str) -> CallSession | None:
        ext = self._extensions.get(callee)
        if not ext or callee in self._busy:
            return None
        call = CallSession(
            call_id=uuid.uuid4().hex[:12],
            caller=caller,
            callee=callee,
            direction="inbound",
            state="ringing",
        )
        self._calls[call.call_id] = call
        self._record("call.inbound", call.to_dict())
        return call

    def answer(self, call_id: str) -> CallSession | None:
        call = self._calls.get(call_id)
        if not call:
            return None
        call.state = "active"
        call.answered_at = time.time()
        self._busy.add(call.callee)
        self._record("call.active", call.to_dict())
        return call

    def hangup(self, call_id: str, reason: str = "hangup") -> CallSession | None:
        call = self._calls.get(call_id)
        if not call:
            return None
        call.state = "ended"
        call.ended_at = time.time()
        call.end_reason = reason
        self._busy.discard(call.callee)
        snapshot = call.to_dict()
        self._record("call.ended", {**snapshot, "reason": reason})
        # keep the record briefly for the UI, prune old ones lazily
        asyncio.get_event_loop().call_later(300, self._calls.pop, call_id, None)
        return call

    def get_call(self, call_id: str) -> CallSession | None:
        return self._calls.get(call_id)

    def active_calls(self) -> list[dict]:
        return [c.to_dict() for c in self._calls.values()
                if c.state in ("ringing", "active")]

    def recent_calls(self, limit: int = 20) -> list[dict]:
        calls = sorted(self._calls.values(),
                       key=lambda c: c.started_at, reverse=True)[:limit]
        out = []
        for c in calls:
            d = c.to_dict()
            d["end_reason"] = c.end_reason
            out.append(d)
        return out

    # ── events ────────────────────────────────────────────────────────
    def _record(self, event: str, data: dict) -> None:
        self._events.append((event, data))
        self._events = self._events[-100:]

    def events(self, limit: int = 30) -> list[dict]:
        return [{"event": e, **d} for e, d in reversed(self._events[-limit:])]


# ── Optional Asterisk ARI connector ──────────────────────────────────────
class AsteriskARI:
    """Minimal ARI client. Enabled only when ASTERISK_ENABLED=1.

    Probes the ARI endpoint at startup; every method degrades to a
    no-op returning False when Asterisk is absent so the rest of the
    system keeps working purely on virtual extensions.
    """

    def __init__(self, base_url: str, user: str, password: str, app: str):
        self.base_url = base_url.rstrip("/")
        self.auth = (user, password)
        self.app = app
        self.available = False

    async def probe(self) -> bool:
        import httpx

        try:
            async with httpx.AsyncClient(timeout=3.0) as client:
                r = await client.get(f"{self.base_url}/ari/asterisk/info", auth=self.auth)
                self.available = r.status_code == 200
        except Exception:
            self.available = False
        logger.info("Asterisk ARI %s", "reachable" if self.available else "unavailable")
        return self.available

    async def originate(self, endpoint: str, exten: str) -> bool:
        import httpx

        if not self.available:
            return False
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                r = await client.post(
                    f"{self.base_url}/ari/channels/create",
                    auth=self.auth,
                    params={
                        "endpoint": endpoint,
                        "app": self.app,
                        "channelId": uuid.uuid4().hex,
                    },
                )
                return r.status_code in (200, 201)
        except Exception as exc:
            logger.error("ARI originate failed: %s", exc)
            return False
