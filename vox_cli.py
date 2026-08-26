"""VOX unified command-line entry point.

    vox serve | (default)   start web server + dashboard
    vox setup               guided terminal wizard
    vox tui                 full-screen terminal dashboard

`python main.py` and `python main.py --setup` also work.
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import os
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

G = "\033[1;32m"; Y = "\033[1;33m"; R = "\033[1;31m"; B = "\033[1;36m"; N = "\033[0m"

BANNER = """
╔══════════════════════════════════════════════════════╗
║   VOX · AI CALLING AGENT — CONTROL ROOM              ║
╠══════════════════════════════════════════════════════╣
║   STT   Faster-Whisper  «local»   GPU/CPU auto       ║
║   LLM   Gateway: ollama → groq → cerebras → gemini…  ║
║   TTS   Edge-TTS neural voices      ₹0               ║
║   SIP   Virtual extensions + browser line            ║
║   WA    Baileys sidecar (QR / pairing code)          ║
║                                                      ║
║   Web : http://localhost:8000    TUI : python tui.py ║
╚══════════════════════════════════════════════════════╝
"""


def _ok(m): print(f"{G}  [OK]{N} {m}")
def _info(m): print(f"{B}  ->{N} {m}")


# ── serve ─────────────────────────────────────────────────────────────────
def serve() -> None:
    import uvicorn

    import config

    logging.basicConfig(
        level=getattr(logging, config.LOG_LEVEL, logging.INFO),
        format="%(asctime)s %(levelname)-7s %(name)s │ %(message)s",
        datefmt="%H:%M:%S",
    )
    for noisy in ("uvicorn.access", "httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    print(BANNER)
    if not config.GROQ_API_KEY:
        print(f"{Y}  note:{N} GROQ_API_KEY unset — Model Hub me key daalo ya "
              f"Ollama chalao")
    print(f"  booting control room on "
          f"{config.SERVER_HOST}:{config.SERVER_PORT} …\n")

    uvicorn.run("server.app:app", host=config.SERVER_HOST,
                port=config.SERVER_PORT, log_level="warning",
                access_log=False, ws="websockets")


# ── environment checks (shared by wizard + web API) ──────────────────────
def run_checks() -> list[dict]:
    import importlib.util
    import socket
    from urllib.parse import urlparse

    def have(mod):
        return importlib.util.find_spec(mod) is not None

    def port_open(host, port):
        s = socket.socket(); s.settimeout(1.2)
        try:
            s.connect((host, port)); return True
        except OSError:
            return False
        finally:
            s.close()

    oll = urlparse(os.getenv("OLLAMA_BASE_URL", "http://localhost:11434"))
    node_major = 0; node_v = ""
    if shutil.which("node"):
        node_v = os.popen("node --version").read().strip().lstrip("v")
        try: node_major = int(node_v.split(".")[0])
        except ValueError: pass

    secrets_path = ROOT / "data" / "secrets.json"
    cloud_keys = []
    if secrets_path.exists():
        import json
        try:
            data = json.loads(secrets_path.read_text() or "{}")
            cloud_keys = [k for k, v in data.items()
                          if isinstance(v, dict) and v.get("api_key")]
        except Exception:
            pass
    env_keys = [e for e in ("GROQ_API_KEY", "GEMINI_API_KEY", "CEREBRAS_API_KEY",
                            "MISTRAL_API_KEY", "NVIDIA_API_KEY",
                            "OPENROUTER_API_KEY") if os.getenv(e)]
    has_cloud = bool(cloud_keys or env_keys)
    ollama_up = port_open(oll.hostname or "localhost", oll.port or 11434)

    return [
        {"id": "python", "label": "Python >= 3.10", "critical": True,
         "ok": sys.version_info >= (3, 10),
         "detail": sys.version.split()[0], "fix": "python.org se install"},
        {"id": "whisper", "label": "Faster-Whisper (STT)", "critical": True,
         "ok": have("faster_whisper"), "detail": "local speech-to-text",
         "fix": "pip install -r requirements.txt"},
        {"id": "edge_tts", "label": "Edge-TTS (voice out)", "critical": True,
         "ok": have("edge_tts"), "detail": "free neural voices",
         "fix": "pip install -r requirements.txt"},
        {"id": "llm", "label": "LLM brain reachable", "critical": True,
         "ok": ollama_up or has_cloud,
         "detail": f"ollama={'up' if ollama_up else 'down'} · "
                   f"cloud keys={len(set(cloud_keys) | set(env_keys))}",
         "fix": "`ollama serve` YA Model Hub me free key daalo"},
        {"id": "node", "label": "Node >= 18 (WhatsApp)", "critical": False,
         "ok": node_major >= 18, "detail": node_v or "missing",
         "fix": "nodejs.org LTS"},
        {"id": "sidecar", "label": "WhatsApp sidecar deps", "critical": False,
         "ok": (ROOT / "whatsapp/sidecar/node_modules").exists(),
         "detail": "npm packages",
         "fix": "cd whatsapp/sidecar && npm i --allow-git=all"},
        {"id": "ffmpeg", "label": "ffmpeg (voice notes)", "critical": False,
         "ok": bool(shutil.which("ffmpeg")),
         "detail": shutil.which("ffmpeg") or "missing",
         "fix": "apt install ffmpeg | winget install ffmpeg"},
        {"id": "wa_session", "label": "WhatsApp linked session",
         "critical": False,
         "ok": (ROOT / "whatsapp/sidecar/session").exists(),
         "detail": "QR/pair once to create",
         "fix": "Dashboard > WhatsApp tab"},
    ]


def setup_complete(checks):
    return all(c["ok"] for c in checks if c["critical"])


# ── terminal wizard ───────────────────────────────────────────────────────
def run_setup() -> int:
    print(f"\n{B}VOX Setup Wizard{N}\n" + "=" * 46)

    print(f"\n{B}[1/4] Environment checks{N}")
    checks = run_checks()
    for c in checks:
        mark = f"{G}OK {N}" if c["ok"] else \
               (f"{R}FAIL" if c["critical"] else f"{Y}opt{N}")
        line = f"  [{mark}] {c['label']:<30} {c['detail']}"
        print(line + ("" if c["ok"] else f"\n           fix: {c['fix']}"))
    if not setup_complete(checks):
        print(f"\n{R}Critical missing — fix upar wale steps, phir dobara:{N}"
              f"\n   python main.py --setup")
        return 1

    print(f"\n{B}[2/4] Agent voice{N}")
    voices = [("en-US-AriaNeural", "English · Aria"),
              ("en-US-GuyNeural", "English · Guy"),
              ("en-GB-SoniaNeural", "British · Sonia"),
              ("hi-IN-SwaraNeural", "Hindi · Swara"),
              ("hi-IN-MadhurNeural", "Hindi · Madhur"),
              ("en-IN-PrabhatNeural", "Hinglish · Prabhat")]
    for i, (_, lbl) in enumerate(voices, 1):
        print(f"   {i}. {lbl}")
    raw = input("   Choose [1-6] (Enter=1): ").strip() or "1"
    voice = voices[int(raw) - 1][0] if raw.isdigit() and 1 <= int(raw) <= 6 \
        else voices[0][0]
    _ok(f"voice: {voice}")

    print(f"\n{B}[3/4] Cloud LLM keys (optional — Ollama skip){N}")
    print("   free: console.groq.com · aistudio.google.com/apikey · "
          "cloud.cerebras.ai")
    from core.providers.gateway import SecretsStore
    store = SecretsStore(ROOT / "data" / "secrets.json")
    store.set("ollama", model=os.getenv("OLLAMA_MODEL", "llama3:8b"))
    for pid in ("groq", "gemini", "cerebras", "openrouter"):
        key = input(f"   {pid} API key (Enter=skip): ").strip()
        if key:
            store.set(pid, api_key=key); _ok(f"{pid} saved")

    marker = ROOT / "data" / "setup_done"
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(voice)

    print(f"\n{B}[4/4]{N}")
    _ok("setup complete!")
    print(f"\n  Start:  {G}python main.py{N}  →  http://localhost:8000"
          f"\n  TUI  :  {G}python tui.py{N}\n")
    return 0


# ── tui passthrough ───────────────────────────────────────────────────────
def tui() -> int:
    from tui import VoxTUI
    VoxTUI().run()
    return 0


def cli_entry(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="vox",
                                 description="VOX AI Calling Agent")
    ap.add_argument("--setup", action="store_true", help="guided wizard")
    ap.add_argument("--tui", action="store_true", help="terminal dashboard")
    args, _rest = ap.parse_known_args(argv)

    if args.setup:
        sys.exit(run_setup())
    if args.tui:
        sys.exit(tui())
    serve()


def main() -> None:  # pyproject console-script entry
    cli_entry(sys.argv[1:])


if __name__ == "__main__":
    cli_entry(sys.argv[1:])
