# VOX · AI Calling Agent

Self-hosted, ₹0/month AI voice + WhatsApp agent. Ek hi codebase:
browser softphone, WhatsApp channel (voice notes!), 20-provider LLM
gateway with auto-fallback, web dashboard **aur** terminal TUI.
No Twilio. No OpenAI bill. No cloud lock-in.

```
 🎤 mic ──► VAD ──► Whisper STT ──► LLM Gateway ──► Edge-TTS ──► 🔊 speaker
 💬 WhatsApp voice-note ──► same pipeline ──► 🎙️ voice note reply
        brain: ollama → groq → cerebras → gemini → …(auto-fallback)
```

## ⚡ One-Command Install

**Linux / macOS:**
```bash
bash install.sh
```
**Windows:** `install.bat` double-click karo.

Script sab khud karta hai — Python check/install, Node check/install,
ffmpeg, venv, pip deps (~150 MB), npm sidecar deps. Bas chahiye:
internet aur sudo (apt/dnf/pacman/brew me se jo mile).

## 🚀 Run

| Kya | Command |
|---|---|
| Guided setup (terminal wizard) | `python main.py --setup` |
| Web server + dashboard | `python main.py` → http://localhost:8000 |
| Terminal dashboard (TUI) | `python tui.py` *(server chalu ho to)* |
| pip package mode | `pip install .` phir kahin se bhi `vox` command |

Pehli baar web kholo to **Setup tab** khud khul jayega — har check ka
green/red status, fix hint, aur free keys yahin paste karo.

## 🖥️ Do UIs, ek system

**Web dashboard** (`:8000`) — 9 sections:
Setup · Console (CPU/RAM/calls) · Softphone (dialpad+VU meter+waveform)
· Model Hub (20 providers, 400+ models searchable) · Agent Brain
(prompt/voice/rate) · Extensions · History (kis number pe call,
kitni der, poora transcript) · WhatsApp (QR + pairing) · Signal Log.

**Terminal TUI** (`python tui.py`) — wahi data terminal me:
live stats cards, provider table, history table, streaming log pane.
Keys: `1-4` panes · `r` refresh · `t` test brain · `b` browser · `q` quit.
Door ke server pe: `VOX_URL=http://ip:8000 python tui.py`.

## 📱 Channels

| Channel | Setup | Cost |
|---|---|---|
| Browser Softphone | Dashboard → Softphone → dial 1001 | ₹0 |
| WhatsApp | Dashboard → WhatsApp → QR scan ya 8-digit pair | ₹0* |
| Real PSTN (dongle) | Phase-2 plan ready, ASTERISK_ENABLED=1 | ~₹500 once |

\* unofficial Baileys method — secondary number recommended.

## 🧠 Model Hub

20 providers, sab OpenAI-format, ek fallback chain:
`ollama → groq → cerebras → gemini → mistral → nvidia → openrouter`.
Free tiers: Groq 14K req/day · Gemini Flash · Cerebras 1M tok/day ·
Mistral · NVIDIA NIM · OpenRouter `:free`. Keys sirf aapke server pe
(`data/secrets.json`, chmod 600). Custom gateway? LiteLLM/OmniRoute ka
URL daalo — done.

Full architecture: [ARCHITECTURE.md](ARCHITECTURE.md)

## Config quick reference

| Env | Default | |
|---|---|---|
| `AI_AGENT_PORT` | `8000` | web port |
| `OLLAMA_MODEL` | `llama3:8b` | local model |
| `WHISPER_MODEL_SIZE` | `base` | tiny/base/small… |
| `WA_ENABLED` | `1` | sidecar auto-start |
| `LOG_LEVEL` | `INFO` | DEBUG = pipeline detail |

## Troubleshooting

- **Mic blocked** → localhost chalega; HTTPS chahiye remote ke liye
- **Whisper “loading…”** → first run weights download karta hai (~150 MB)
- **LLM chip red** → `ollama serve` ya free key Model Hub me
- **npm git-dep error** → `--allow-git=all` flag (README commands me hai)
- **TUI khali** → server pehle start karo (`python main.py`)
