"""FastAPI application: dashboard, REST API, and realtime WebSockets.

Wire protocol on /ws/audio/{call_id}:
  client → server : binary frames = raw int16 PCM @16 kHz mono
                    text frames   = JSON control ({type: hello|played|hangup|ping})
  server → client : JSON only  ({type: state|transcript|response|error|pong})
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from contextlib import asynccontextmanager

import psutil
from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import config
from core import AudioBridge, AsteriskARI, LLMEngine, STTEngine, TTSEngine, VirtualNumberManager
from core.channels import WhatsAppChannel
from core.history import HistoryStore
from core.providers import catalog as provider_catalog

logger = logging.getLogger("vox.server")
BOOT_TS = time.time()


# ── singletons ────────────────────────────────────────────────────────────
stt = STTEngine(
    model_size=config.WHISPER_MODEL_SIZE,
    device=config.WHISPER_DEVICE,
    compute_type=config.WHISPER_COMPUTE_TYPE,
    language=config.WHISPER_LANGUAGE,
)
llm = LLMEngine(
    secrets_path=config.DATA_DIR / "secrets.json",
    temperature=config.LLM_TEMPERATURE,
    max_tokens=config.LLM_MAX_TOKENS,
    timeout_s=config.LLM_TIMEOUT_S,
)
tts = TTSEngine(default_voice=config.DEFAULT_VOICE, rate=config.TTS_RATE)
bridge = AudioBridge(stt=stt, llm=llm, tts=tts)
pbx = VirtualNumberManager(default_extensions=None)  # seeded at startup
ari = AsteriskARI(config.ASTERISK_ARI_URL, config.ASTERISK_ARI_USER,
                  config.ASTERISK_ARI_PASS, config.ASTERISK_APP_NAME)

runtime = {
    "system_prompt": config.DEFAULT_SYSTEM_PROMPT,
    "default_provider": "auto",
}

HISTORY = HistoryStore(config.DATA_DIR / "call_history.json")

wa = WhatsAppChannel(
    stt=stt,
    llm=llm,
    tts=tts,
    sidecar_dir=config.BASE_DIR / "whatsapp" / "sidecar",
    media_dir=config.WA_MEDIA_DIR,
    sidecar_url=config.WA_SIDECAR_URL,
    callback_url=f"http://127.0.0.1:{config.SERVER_PORT}/api/whatsapp/inbound",
)
bridge.history = HISTORY
wa.history = HISTORY

log_clients: set[WebSocket] = set()


async def push_log(message: str, level: str = "info", ts: float | None = None) -> None:
    entry = {"type": "log", "message": message, "level": level, "ts": ts or time.time()}
    dead: list[WebSocket] = []
    for ws in list(log_clients):
        try:
            await ws.send_json(entry)
        except Exception:
            dead.append(ws)
    for ws in dead:
        log_clients.discard(ws)


bridge.bind_logger(push_log)


async def _warm_model_cache() -> None:
    """Fetch full model catalogues in the background after boot."""
    await asyncio.sleep(2)                    # let the server settle first
    try:
        counts = await llm.gateway.refresh_all()
        total = sum(counts.values())
        await push_log(f"Model Hub warmed: {total} models across "
                       f"{len(counts)} providers", level="info")
    except Exception as exc:
        logger.warning("model cache warm-up failed: %s", exc)


# ── lifespan ──────────────────────────────────────────────────────────────
@asynccontextmanager
async def lifespan(app: FastAPI):
    for number, spec in config.VIRTUAL_EXTENSIONS.items():
        pbx.register(number=number, name=spec["name"],
                     ext_type=spec.get("type", "ai"), voice=spec.get("voice"))
    stt.load_in_background()          # non-blocking; UI is up instantly
    await llm.probe_ollama()
    if config.ASTERISK_ENABLED:
        await ari.probe()
    wa.bind_logger(push_log)
    if config.WA_ENABLED:
        asyncio.create_task(wa.start())   # never blocks boot
    asyncio.create_task(_warm_model_cache())
    await push_log("VOX control room online", level="info")
    yield
    await wa.stop()
    await llm.close()
    logger.info("shutdown complete")


app = FastAPI(title="VOX — AI Calling Agent", version="2.0.0", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=str(config.BASE_DIR / "static")), name="static")


# ── page ──────────────────────────────────────────────────────────────────
@app.get("/", response_class=HTMLResponse)
async def index() -> HTMLResponse:
    return HTMLResponse((config.BASE_DIR / "templates" / "index.html").read_text(encoding="utf-8"))


# ── setup wizard (web) ────────────────────────────────────────────────────
@app.get("/api/setup/status")
async def setup_status() -> dict:
    """Same checks the terminal wizard runs — rendered in the Setup tab."""
    import vox_cli

    checks = await asyncio.to_thread(vox_cli.run_checks)
    return {
        "checks": checks,
        "complete": vox_cli.setup_complete(checks),
        "voice": (config.DATA_DIR / "setup_done").read_text()
                 if (config.DATA_DIR / "setup_done").exists() else "",
    }


# ── health & metrics ──────────────────────────────────────────────────────
@app.get("/api/health")
async def health() -> dict:
    mem = psutil.virtual_memory()
    return {
        "status": "ok",
        "uptime_s": round(time.time() - BOOT_TS, 1),
        "cpu_percent": psutil.cpu_percent(interval=None),
        "ram_percent": mem.percent,
        "ram_used_mb": round(mem.used / 1048576),
        "ram_total_mb": round(mem.total / 1048576),
        "engines": {
            "stt": {"status": stt.status, "model": stt.model_size,
                    "device": stt.resolved_device, "error": stt.error},
            "llm": await llm.health(),
            "tts": {"status": "ready", "voice": tts.default_voice},
            "asterisk": {"available": ari.available},
        },
        "sessions": len(bridge.sessions),
        "active_calls": len(pbx.active_calls()),
        "extensions": len(pbx.list()),
    }


# ── agent configuration ───────────────────────────────────────────────────
class SettingsIn(BaseModel):
    system_prompt: str | None = Field(None, max_length=4000)
    voice: str | None = Field(None, pattern=r"^[A-Za-z]{2}-[A-Za-z]{2}-[A-Za-z]+Neural$")
    provider: str | None = Field(None, max_length=32)
    primary_model: str | None = Field(None, max_length=120)
    tts_rate: str | None = Field(None, pattern=r"^[+-]\d{1,2}%$")


@app.get("/api/settings")
async def get_settings() -> dict:
    return {
        "system_prompt": runtime["system_prompt"],
        "provider": llm.gateway.primary,
        "primary_model": llm.gateway.primary_model,
        "chain": llm.gateway.chain,
        "voice": tts.default_voice,
        "tts_rate": tts.rate,
        "whisper_model": stt.model_size,
        "ollama_model": llm.gateway.model_for(provider_catalog.get("ollama")),
        "groq_configured": bool(llm.gateway.resolve_key(
            provider_catalog.get("groq") or provider_catalog.CATALOG["groq"])),
        "sample_rate": config.SAMPLE_RATE,
    }


@app.post("/api/settings")
async def post_settings(payload: SettingsIn) -> dict:
    if payload.system_prompt is not None:
        runtime["system_prompt"] = payload.system_prompt.strip()
    if payload.voice is not None:
        tts.default_voice = payload.voice
    if payload.tts_rate is not None:
        tts.rate = payload.tts_rate
    if payload.provider is not None:
        if payload.provider == "auto":
            runtime["default_provider"] = "auto"
        elif provider_catalog.get(payload.provider):
            llm.set_primary(payload.provider, payload.primary_model)
            runtime["default_provider"] = payload.provider
        else:
            raise HTTPException(status_code=422, detail="Unknown provider id.")
    await push_log(f"Settings updated: {', '.join(k for k, v in payload.model_dump().items() if v)}",
                   level="info")
    return {"saved": True}


# ── provider hub (multi-LLM gateway) ──────────────────────────────────────
class KeyIn(BaseModel):
    api_key: str = Field(min_length=1, max_length=400)
    base_url: str | None = Field(None, max_length=300)
    model: str | None = Field(None, max_length=120)


class ProviderTestIn(BaseModel):
    model: str | None = Field(None, max_length=120)


@app.get("/api/providers")
async def list_providers() -> list[dict]:
    health = await llm.gateway.health()
    out = []
    for p in provider_catalog.list_all():
        h = health.get(p["id"], {})
        out.append({
            **p,
            "has_key": h.get("has_key", False),
            "reachable": h.get("reachable", False),
            "key_masked": _mask(llm.gateway.resolve_key(provider_catalog.get(p["id"]))),
            "saved_base_url": llm.gateway.secrets.get(p["id"], "base_url"),
            "saved_model": llm.gateway.secrets.get(p["id"], "model"),
        })
    return out


def _mask(key: str | None) -> str | None:
    if not key:
        return None
    return f"{key[:6]}…{key[-4:]}" if len(key) > 14 else "•••"


@app.post("/api/providers/{pid}/key")
async def save_provider_key(pid: str, payload: KeyIn) -> dict:
    if not provider_catalog.get(pid):
        raise HTTPException(status_code=404, detail="Unknown provider.")
    fields = {"api_key": payload.api_key.strip()}
    if payload.base_url:
        fields["base_url"] = payload.base_url.strip().rstrip("/")
    if payload.model:
        fields["model"] = payload.model.strip()
    llm.gateway.secrets.set(pid, **fields)
    await push_log(f"Credentials saved for {pid}", level="info")
    return {"saved": pid}


@app.delete("/api/providers/{pid}/key")
async def delete_provider_key(pid: str) -> dict:
    if not provider_catalog.get(pid):
        raise HTTPException(status_code=404, detail="Unknown provider.")
    llm.gateway.secrets.delete(pid)
    return {"deleted": pid}


@app.get("/api/providers/{pid}/models")
async def provider_models(pid: str, force: bool = False) -> dict:
    p = provider_catalog.get(pid)
    if not p:
        raise HTTPException(status_code=404, detail="Unknown provider.")
    return await llm.gateway.get_models(p, force=force)


@app.post("/api/providers/{pid}/models/refresh")
async def provider_models_refresh(pid: str) -> dict:
    p = provider_catalog.get(pid)
    if not p:
        raise HTTPException(status_code=404, detail="Unknown provider.")
    return await llm.gateway.refresh_provider(p)


@app.post("/api/providers/models/refresh-all")
async def provider_models_refresh_all() -> dict:
    counts = await llm.gateway.refresh_all()
    return {"refreshed": counts}


@app.post("/api/providers/{pid}/test")
async def test_provider(pid: str,
                        body: ProviderTestIn | None = None) -> dict:
    try:
        result = await llm.gateway.test_provider(pid, body.model if body else None)
        await push_log(f"Provider {pid} test OK "
                       f"({result.get('latency_ms')}ms)", level="info")
        return result
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


# ── extensions ────────────────────────────────────────────────────────────
class ExtensionIn(BaseModel):
    number: str = Field(min_length=2, max_length=12)
    name: str = Field(min_length=1, max_length=60)
    ext_type: str = Field("ai", pattern=r"^(ai|device)$")
    voice: str = "en-US-AriaNeural"


@app.get("/api/extensions")
async def list_extensions() -> list[dict]:
    return pbx.list()


@app.post("/api/extensions", status_code=201)
async def add_extension(payload: ExtensionIn) -> dict:
    ext = pbx.register(number=payload.number, name=payload.name,
                       ext_type=payload.ext_type, voice=payload.voice)
    if not ext:
        raise HTTPException(status_code=422, detail="Number and name are required.")
    await push_log(f"Extension {ext.number} “{ext.name}” created", level="info")
    return ext.to_dict()


@app.delete("/api/extensions/{number}")
async def remove_extension(number: str) -> dict:
    if not pbx.unregister(number):
        raise HTTPException(status_code=409,
                            detail="Extension missing or on an active call.")
    return {"removed": number}


# ── calls ─────────────────────────────────────────────────────────────────
class CallIn(BaseModel):
    caller: str = Field(min_length=2, max_length=12)
    callee: str = Field(min_length=2, max_length=12)


@app.post("/api/calls", status_code=201)
async def place_call(payload: CallIn) -> dict:
    call = pbx.place_call(caller=payload.caller, callee=payload.callee)
    if not call:
        raise HTTPException(status_code=409,
                            detail=f"Extension {payload.callee} is unknown or busy.")
    await push_log(f"Outbound call {payload.caller} → {payload.callee} "
                   f"[{call.call_id}]", level="info")
    return call.to_dict()


@app.get("/api/calls")
async def active_and_recent() -> dict:
    return {"active": pbx.active_calls(), "recent": pbx.recent_calls()}


@app.get("/api/calls/events")
async def call_events() -> list[dict]:
    return pbx.events()


@app.post("/api/calls/{call_id}/answer")
async def answer_call(call_id: str) -> dict:
    call = pbx.answer(call_id)
    if not call:
        raise HTTPException(status_code=404, detail="Call not found.")
    return call.to_dict()


@app.post("/api/calls/{call_id}/hangup")
async def hangup_call(call_id: str) -> dict:
    call = pbx.hangup(call_id)
    if not call:
        raise HTTPException(status_code=404, detail="Call not found.")
    await push_log(f"Call {call.call_id} ended after {call.duration_s:.0f}s",
                   level="info")
    return {"ended": True}


# ── sessions ──────────────────────────────────────────────────────────────
@app.get("/api/sessions")
async def list_sessions() -> list[dict]:
    return [s.summary() for s in bridge.sessions.values()]


# ── history (call log + transcripts) ──────────────────────────────────────
@app.get("/api/history")
async def history_list(limit: int = 100, channel: str | None = None,
                       q: str | None = None) -> list[dict]:
    return HISTORY.list_summaries(limit=min(limit, 300), channel=channel, q=q)


@app.get("/api/history/{rid}")
async def history_detail(rid: str) -> dict:
    rec = HISTORY.get_full(rid)
    if not rec:
        raise HTTPException(status_code=404, detail="Record not found.")
    return rec


@app.delete("/api/history/{rid}")
async def history_delete(rid: str) -> dict:
    if not HISTORY.delete(rid):
        raise HTTPException(status_code=404, detail="Record not found.")
    return {"deleted": rid}


# ── whatsapp channel ──────────────────────────────────────────────────────
class PairIn(BaseModel):
    phone: str = Field(min_length=8, max_length=15, pattern=r"^[0-9]+$",
                       description="Country code + number, digits only")


class TestInboundIn(BaseModel):
    mode: str = Field("text", pattern=r"^(text|voice)$")
    text: str = Field("", max_length=500)


@app.get("/api/whatsapp/status")
async def wa_status() -> dict:
    return await wa.status()


@app.get("/api/whatsapp/qr")
async def wa_qr() -> dict:
    return {"dataurl": await wa.qr_dataurl()}


@app.post("/api/whatsapp/pair")
async def wa_pair(payload: PairIn) -> dict:
    try:
        return await wa.pair(payload.phone)
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post("/api/whatsapp/logout")
async def wa_logout() -> dict:
    return await wa.logout()


@app.post("/api/whatsapp/inbound", status_code=202)
async def wa_inbound(payload: dict) -> dict:
    """Callback target for the sidecar. Never blocks it."""
    asyncio.create_task(wa.handle_inbound(payload, runtime["system_prompt"]))
    return {"accepted": True}


@app.post("/api/whatsapp/test-inbound")
async def wa_test_inbound(payload: TestInboundIn) -> dict:
    """Full pipeline self-test without a real phone."""
    try:
        return await wa.test_inbound(payload.mode, payload.text,
                                     runtime["system_prompt"])
    except Exception as exc:
        raise HTTPException(status_code=503,
                            detail=f"Pipeline error: {exc}") from exc


@app.get("/api/whatsapp/chats")
async def wa_chats() -> list[dict]:
    return wa.chats_summary()


# ── voices (Edge catalogue) ───────────────────────────────────────────────
@app.get("/api/voices")
async def voices() -> JSONResponse:
    try:
        return JSONResponse(await tts.list_voices())
    except Exception as exc:
        raise HTTPException(status_code=503,
                            detail=f"Voice catalogue unavailable: {exc}") from exc


# ── log stream ────────────────────────────────────────────────────────────
@app.websocket("/ws/logs")
async def ws_logs(websocket: WebSocket) -> None:
    await websocket.accept()
    log_clients.add(websocket)
    try:
        while True:
            msg = await websocket.receive_text()
            if msg == "ping":
                await websocket.send_json({"type": "pong"})
    except WebSocketDisconnect:
        pass
    finally:
        log_clients.discard(websocket)


# ── audio channel ─────────────────────────────────────────────────────────
@app.websocket("/ws/audio/{call_id}")
async def ws_audio(websocket: WebSocket, call_id: str) -> None:
    await websocket.accept()
    hello_raw = await websocket.receive_text()
    try:
        hello = json.loads(hello_raw)
    except json.JSONDecodeError:
        hello = {}

    session_id = f"s-{int(time.time()*1000):x}"
    call = pbx.answer(call_id) or pbx.receive_call(
        caller=str(hello.get("caller", "browser")), callee=str(hello.get("callee", call_id)))
    if not call:
        await websocket.send_json({"type": "error",
                                   "message": "Unknown extension. Create it first."})
        await websocket.close(code=4404)
        return

    session = bridge.open_session(
        session_id=session_id,
        call_id=call.call_id,
        system_prompt=runtime["system_prompt"],
        voice=str(hello.get("voice") or tts.default_voice),
        peer=call.callee,
        peer_name=(pbx.get(call.callee).name if pbx.get(call.callee) else ""),
        direction="outbound",
    )
    provider_hint = hello.get("provider") or runtime["default_provider"]
    if provider_hint == "auto":
        provider_hint = None

    send_lock = asyncio.Lock()

    async def send(msg: dict) -> None:
        async with send_lock:
            try:
                await websocket.send_json(msg)
            except Exception:
                pass

    turn_tasks: set[asyncio.Task] = set()
    await send({"type": "state", "state": "listening"})
    await push_log(f"Session {session_id} live on extension {call.callee}", level="info")

    try:
        while True:
            frame = await websocket.receive()

            if frame.get("bytes") is not None:
                utterance = bridge.feed_audio(session, frame["bytes"])
                if utterance:
                    task = asyncio.create_task(
                        bridge.process_turn(session, utterance, send, provider_hint))
                    turn_tasks.add(task)
                    task.add_done_callback(turn_tasks.discard)
                continue

            text = frame.get("text")
            if not text:
                continue
            try:
                ctrl = json.loads(text)
            except json.JSONDecodeError:
                continue

            match ctrl.get("type"):
                case "played":
                    # browser finished playback → resume listening
                    if session.state == "speaking":
                        session.state = "listening"
                        session.vad.reset()
                        await send({"type": "state", "state": "listening"})
                case "hangup":
                    stats = bridge.close_session(session_id)
                    pbx.hangup(call.call_id, reason="caller")
                    await push_log(f"Session closed ({stats['turns']} turns)",
                                   level="info")
                    await send({"type": "bye", "stats": stats})
                    break
                case "ping":
                    await send({"type": "pong"})

    except WebSocketDisconnect:
        pass
    except Exception as exc:  # pragma: no cover
        logger.exception("audio ws error: %s", exc)
    finally:
        for t in turn_tasks:
            t.cancel()
        if session_id in bridge.sessions:
            bridge.close_session(session_id)
        pbx.hangup(call.call_id, reason="disconnect")
        await push_log(f"Audio channel closed for extension {call.callee}", level="info")
