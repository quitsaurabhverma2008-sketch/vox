"""WhatsApp channel — Baileys sidecar bridge.

Transport : local Node sidecar (whatsapp/sidecar) speaking HTTP.
Inbound   : text → LLM;  voice note → ffmpeg→PCM → Whisper → LLM
Outbound  : text always; Edge-TTS MP3 → ffmpeg Opus/OGG → PTT voice note.

The sidecar is fully optional: if Node or the process is missing the
rest of VOX keeps working and this channel reports offline.
"""
from __future__ import annotations

import asyncio
import base64
import logging
import shutil
import subprocess
import time
from pathlib import Path

import httpx

from .base import BaseChannel, ChannelMessage

logger = logging.getLogger("vox.wa")


class WhatsAppChannel(BaseChannel):
    name = "whatsapp"

    def __init__(
        self,
        stt,
        llm,
        tts,
        sidecar_dir: Path,
        media_dir: Path,
        sidecar_url: str = "http://127.0.0.1:8001",
        callback_url: str = "http://127.0.0.1:8000/api/whatsapp/inbound",
    ):
        super().__init__()
        self.stt, self.llm, self.tts = stt, llm, tts
        self.sidecar_dir = Path(sidecar_dir)
        self.media_dir = Path(media_dir)
        self.media_dir.mkdir(parents=True, exist_ok=True)
        self.sidecar_url = sidecar_url.rstrip("/")
        self.callback_url = callback_url
        self.http = httpx.AsyncClient(timeout=httpx.Timeout(20))
        self._proc: subprocess.Popen | None = None
        self.chats: dict[str, dict] = {}          # jid → {name, messages, last_ts}
        self._sidecar_ok = False
        self.history = None                       # HistoryStore, injected by app
        self._open_records: dict[str, str] = {}   # jid → record_id

    # ── lifecycle ──────────────────────────────────────────────────────
    async def start(self) -> bool:
        """Spawn the sidecar unless one is already listening."""
        if await self._probe():
            await self.log("WhatsApp sidecar already running", level="info")
            self._sidecar_ok = True
            return True

        node = shutil.which("node")
        if not node:
            await self.log("Node.js not found — WhatsApp channel disabled "
                           "(install Node ≥18 to enable)", level="warn")
            return False
        if not (self.sidecar_dir / "node_modules").exists():
            await self.log("Sidecar deps missing — run: npm install "
                           "(in whatsapp/sidecar). Channel disabled for now.",
                           level="warn")
            return False

        env_note = {
            "SIDECAR_PORT": str(self.sidecar_url.rsplit(":", 1)[-1]),
            "PY_CALLBACK": self.callback_url,
        }
        try:
            self._proc = subprocess.Popen(
                [node, "index.js"],
                cwd=str(self.sidecar_dir),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
                env={**__import__("os").environ, **env_note},
            )
        except Exception as exc:
            await self.log(f"Sidecar spawn failed: {exc}", level="error")
            return False

        for _ in range(60):                      # ~30s grace: baileys require is slow
            await asyncio.sleep(0.5)
            if await self._probe():
                self._sidecar_ok = True
                await self.log("WhatsApp sidecar started "
                               f"(pid {self._proc.pid})", level="info")
                return True
        await self.log("Sidecar did not become healthy in 30s "
                       "(it may still be warming up — status polls live)",
                       level="warn")
        return False

    async def stop(self) -> None:
        if self._proc:
            self._proc.terminate()
            try:
                self._proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self._proc.kill()
            logger.info("sidecar stopped")
        await self.http.aclose()

    async def _probe(self) -> bool:
        try:
            r = await self.http.get(f"{self.sidecar_url}/status", timeout=1.5)
            return r.status_code == 200
        except Exception:
            return False

    @property
    def online(self) -> bool:
        return self._sidecar_ok

    # ── sidecar proxies ───────────────────────────────────────────────
    async def status(self) -> dict:
        if not await self._probe():
            return {"connected": False, "qr_pending": False,
                    "bridge": "offline"}
        r = await self.http.get(f"{self.sidecar_url}/status")
        data = r.json()
        data["bridge"] = "online"
        return data

    async def qr_dataurl(self) -> str | None:
        try:
            r = await self.http.get(f"{self.sidecar_url}/qr", timeout=3)
            return r.json().get("dataurl")
        except Exception:
            return None

    async def pair(self, phone: str) -> dict:
        r = await self.http.post(f"{self.sidecar_url}/pair",
                                 json={"phone": phone})
        if r.status_code != 200:
            detail = r.json().get("error", "pairing failed")
            raise RuntimeError(detail)
        code = r.json().get("code", "")
        await self.log(f"Pairing code issued for +{phone}: {code}", level="info")
        return {"code": code}

    async def logout(self) -> dict:
        r = await self.http.post(f"{self.sidecar_url}/logout")
        self.memory.reset_all()
        await self.log("WhatsApp logout requested", level="info")
        return {"ok": r.status_code == 200}

    # ── outbound helpers ──────────────────────────────────────────────
    async def send_text(self, jid: str, text: str) -> bool:
        try:
            r = await self.http.post(f"{self.sidecar_url}/send-text",
                                     json={"jid": jid, "text": text})
            ok = r.status_code == 200
        except Exception as exc:
            logger.error("send_text failed: %s", exc)
            ok = False
        if not ok:
            await self.log(f"Could not deliver text to {jid}", level="warn")
        return ok

    async def send_voice_note(self, jid: str, mp3: bytes) -> bool:
        ogg = await self._ffmpeg_convert(mp3, [
            "-c:a", "libopus", "-b:a", "24k",
            "-ar", "16000", "-ac", "1", "-application", "voip", "-vn",
        ], suffix_out=".ogg")
        if not ogg:
            await self.log("Voice note skipped (ffmpeg/opus unavailable)",
                           level="warn")
            return False
        b64 = base64.b64encode(ogg).decode()
        try:
            r = await self.http.post(f"{self.sidecar_url}/send-audio",
                                     json={"jid": jid, "audio_b64": b64},
                                     timeout=30)
            return r.status_code == 200
        except Exception as exc:
            logger.error("send_voice_note failed: %s", exc)
            return False

    # ── inbound entrypoint ────────────────────────────────────────────
    async def handle_inbound(self, payload: dict, system_prompt: str) -> None:
        ptype = payload.get("type")

        if ptype == "event":
            event = payload.get("event", "")
            extra = payload.get("user") or payload.get("code") or ""
            await self.log(f"[WA] {event} {extra}".strip(),
                           level="info" if event == "connected" else "info")
            return

        if ptype != "message":
            return

        msg = ChannelMessage(
            channel=self.name,
            sender_id=payload.get("jid", ""),
            sender_name=payload.get("push_name", ""),
            kind=payload.get("kind", "text"),
            text=(payload.get("text") or "").strip(),
            ts=float(payload.get("ts") or time.time()),
        )
        if not msg.sender_id:
            return

        if msg.kind == "voice":
            raw = base64.b64decode(payload.get("media_b64") or "")
            if not raw:
                return
            user_label = msg.sender_name or msg.sender_id[-12:]
            await self.log(f"[WA] Voice note from {user_label} "
                           f"({len(raw)} bytes) — transcribing…", level="info")
            transcript = await self._transcribe_media(raw)
            if not transcript:
                await self.send_text(msg.sender_id,
                                     "Sorry, aapki awaaz clear nahi aayi. "
                                     "Text me likh dein?")
                return
            msg.text = transcript
            await self.log(f"[WA] {user_label}: {transcript}", level="info")
        elif msg.kind == "text":
            if not msg.text:
                return
            await self.log(f"[WA] {msg.sender_name or 'User'}: {msg.text[:80]}",
                           level="info")
        else:
            await self.send_text(
                msg.sender_id,
                "Is waqt main sirf text aur voice notes samajh sakta hoon.")
            return

        await self._reply(msg, system_prompt)

    async def _reply(self, msg: ChannelMessage, system_prompt: str) -> None:
        history = self.memory.get(msg.sender_id)
        reply = await self.llm.generate(
            user_text=msg.text,
            system_prompt=system_prompt,
            history=history[:-1] if history else [],
            provider=None,
        )
        answer = reply["text"]
        self.memory.append(msg.sender_id, "user", msg.text)
        self.memory.append(msg.sender_id, "assistant", answer)
        self._record_history(msg, answer, reply["provider"])
        self._record_chat(msg, answer, reply["provider"])

        await self.log(f"[WA] Agent ({reply['provider']}, "
                       f"{reply['latency_ms']}ms): {answer[:80]}", level="info")
        await self.send_text(msg.sender_id, answer)

        mp3 = await self.tts.synthesize(answer)          # default voice
        if mp3:
            await self.send_voice_note(msg.sender_id, mp3)

    # ── simulation (no real phone needed) ────────────────────────────
    async def test_inbound(self, mode: str, text: str,
                           system_prompt: str) -> dict:
        """Run the full pipeline locally; returns what WOULD be sent.
        Never raises — every stage reports its own status."""
        out: dict = {"mode": mode}
        t0 = time.monotonic()

        if mode == "voice":
            try:
                mp3 = await self.tts.synthesize(
                    text or "Hello, this is a test message.")
            except Exception as exc:
                return {**out, "error": f"TTS unavailable for test audio: {exc}"}
            pcm = await self._ffmpeg_to_pcm(mp3) if mp3 else b""
            if not pcm:
                return {**out, "error": "ffmpeg missing or conversion failed"}
            stt = await self.stt.transcribe(pcm, 16000)
            user_text = (stt.get("text") or "").strip()
            out["stt_ms"] = stt.get("latency_ms", 0)
            if not user_text:
                return {**out, "error":
                        "STT returned nothing — is Whisper still loading?"}
        else:
            user_text = text or "Hello!"
            out["stt_ms"] = 0

        out["heard"] = user_text
        reply = await self.llm.generate(user_text=user_text,
                                        system_prompt=system_prompt)
        out["reply"] = reply["text"]
        out["provider"] = reply["provider"]
        out["llm_ms"] = reply["latency_ms"]

        try:
            mp3 = await self.tts.synthesize(reply["text"])
            out["tts_bytes"] = len(mp3)
        except Exception as exc:
            out["tts_bytes"] = 0
            out["note"] = f"reply voice note skipped ({exc})"

        out["total_ms"] = round((time.monotonic() - t0) * 1000, 1)
        await self.log(f"[WA] Simulation complete in {out['total_ms']}ms",
                       level="info")
        return out

    # ── chat store for dashboard ──────────────────────────────────────
    def _record_history(self, msg: ChannelMessage, answer: str,
                        provider: str) -> None:
        """Mirror the exchange into the shared persistent history."""
        if not self.history:
            return
        rid = self._open_records.get(msg.sender_id)
        last_active = self.chats.get(msg.sender_id, {}).get("last_ts", 0)
        # idle >30 min ⇒ purana record band karo, naya message nayi entry
        if rid and last_active and time.time() - last_active > 1800:
            self.history.finish(rid)
            rid = None
        if not rid:
            rid = self.history.begin(
                channel="whatsapp", peer=msg.sender_id,
                name=msg.sender_name or "", direction="inbound")
            self._open_records[msg.sender_id] = rid
        self.history.add_turn(rid, "caller", msg.text)
        self.history.add_turn(rid, "agent", answer, extra={"provider": provider})

    def _record_chat(self, msg: ChannelMessage, answer: str, provider: str) -> None:
        chat = self.chats.setdefault(msg.sender_id, {
            "name": msg.sender_name or msg.sender_id.split("@")[0],
            "messages": [], "last_ts": 0})
        now = time.time()
        chat["messages"] += [
            {"role": "caller", "text": msg.text, "ts": now},
            {"role": "agent", "text": answer, "ts": now, "via": provider},
        ]
        chat["messages"] = chat["messages"][-50:]
        chat["last_ts"] = now
        if len(self.chats) > 30:
            oldest = min(self.chats, key=lambda k: self.chats[k]["last_ts"])
            self.chats.pop(oldest, None)

    def chats_summary(self) -> list[dict]:
        out = []
        for jid, c in sorted(self.chats.items(),
                             key=lambda kv: kv[1]["last_ts"], reverse=True):
            out.append({"jid": jid, "name": c["name"],
                        "last_ts": c["last_ts"],
                        "messages": c["messages"][-8:]})
        return out

    # ── ffmpeg plumbing ───────────────────────────────────────────────
    async def _ffmpeg_convert(self, audio: bytes, extra_args: list[str],
                              suffix_out: str) -> bytes | None:
        src, dst = self.media_dir / f"in{int(time.time()*1000)}.tmp", \
                   self.media_dir / f"out{int(time.time()*1000)}{suffix_out}"
        src.write_bytes(audio)
        try:
            proc = await asyncio.create_subprocess_exec(
                "ffmpeg", "-hide_banner", "-loglevel", "error",
                "-y", "-i", str(src), *extra_args, str(dst),
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL)
            if await proc.wait() != 0 or not dst.exists():
                return None
            return dst.read_bytes()
        except FileNotFoundError:
            return None                              # ffmpeg missing
        except Exception as exc:
            logger.error("ffmpeg convert error: %s", exc)
            return None
        finally:
            src.unlink(missing_ok=True)
            dst.unlink(missing_ok=True)

    async def _ffmpeg_to_pcm(self, audio: bytes) -> bytes:
        return await self._ffmpeg_convert(audio, [
            "-f", "s16le", "-acodec", "pcm_s16le",
            "-ar", "16000", "-ac", "1"], ".pcm") or b""

    async def _transcribe_media(self, ogg: bytes) -> str:
        pcm = await self._ffmpeg_to_pcm(ogg)
        if not pcm:
            return ""
        stt = await self.stt.transcribe(pcm, 16000)
        return stt["text"].strip()
