# VOX — Complete System Architecture

Ek hi Python process (`python main.py`) → poora AI calling + WhatsApp system.
Neeche har layer ka naksha, data-flow ke saath.

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                                                                             │
│   python  main.py  ════════►  http://localhost:8000  (ek command, sab andar)│
│                                    │                                        │
│          ┌─────────────────────────┼──────────────────────────┐             │
│          ▼                         ▼                          ▼             │
│  ┌──────────────┐        ┌──────────────┐          ┌────────────────┐       │
│  │ FastAPI      │        │ WhatsApp     │          │ Background     │       │
│  │ server/      │        │ sidecar      │          │ warm-up tasks  │       │
│  │ app.py       │        │ (Node/Baileys│          │ • whisper load │       │
│  │ REST+WS      │◄──────►│ port 8001)   │          │ • model cache  │       │
│  └──────┬───────┘        └──────┬───────┘          └────────────────┘       │
│         │                       │                                           │
│  ═══════╪═══════════════════════╪═════════════════════════════════════      │
│  DASHBOARD  templates/index.html + static/js/          (browser pe kholo)  │
│  ┌─────────┬─────────┬─────────┬──────────┬──────────┬─────────┐            │
│  │Console  │Softphone│Model Hub│Agent     │Extensions│WhatsApp │Signals    │
│  │CPU/RAM  │📞 dial  │20 provs │prompt/   │virtual # │QR+pair  │live log   │
│  │calls    │VU meter │417+ mod.│voice     │CRUD      │chats    │WS stream  │
│  └─────────┴─────────┴─────────┴──────────┴──────────┴─────────┘            │
│                                                                             │
└─────────────────────────────────────────────────────────────────────────────┘
```

---

## 1) PHONE CALL — poora round trip (~2-5 sec)

```
 🎤 AAP BOLTE HO                    SERVER (aapka laptop, ₹0)
┌──────────────┐   PCM 16kHz    ┌─────────────────────────────────────────┐
│ Browser mic  │ ─binary WS───► │ ① core/vad.py — Energy VAD              │
│ static/js/   │                │    • noise floor khud seekhta hai       │
│ phone.js     │                │    • chuppi 700ms = turn khatam         │
│ (AudioWorklet│                │    ✓ sirf asli speech aage jaata hai    │
│  half-duplex:│                └──────────────┬──────────────────────────┘
│  AI bole to  │                               ▼
│  mic auto-   │                ┌─────────────────────────────────────────┐
│  mute—echo   │                │ ② core/stt_engine.py — Faster-Whisper   │
│  khatam)     │                │    GPU? CUDA float16 : CPU int8         │
└──────────────┘                │    → "billing address update karna hai" │
                                └──────────────┬──────────────────────────┘
                                               ▼
        ┌───────────────────────────────────────────────────────────────┐
        │ ③ core/providers/gateway.py — LLM GATEWAY (dil hai system ka) │
        │                                                               │
        │   messages ──► primary try ──fail──► chain walk ──► answer    │
        │                 ollama              groq → cerebras           │
        │                 (local)            → gemini → mistral → …     │
        │                                                               │
        │   • 20 providers, SAB OpenAI-format (ek hi code path)         │
        │   • keys: data/secrets.json (chmod 600) ya env vars           │
        │   • model lists cached: data/models_cache.json (24h TTL)      │
        └──────────────────────────────┬────────────────────────────────┘
                                       ▼
                        ┌─────────────────────────────────┐
                        │ ④ core/tts_engine.py — Edge-TTS │
                        │    text → MP3 (Aria/Swara/Guy…) │
                        └──────────────┬──────────────────┘
                                       │ base64 JSON WS
 ┌──────────────┐   ◄──────────────────┘
 │ 🔊 Browser    │  {type:"response", audio, text, stt_ms, llm_ms, tts_ms}
 │ speaker play  │  playback khatam ► {type:"played"} ► mic unmute ► loop
 └──────────────┘

 Dashboard Signal Log me har step live:
 [STT] Caller: billing address…   [LLM ollama 843ms]   [TTS 612ms]
```

---

## 2) WHATSAPP CHANNEL — WiFi pe, ₹0

```
 📱 Dost ka WhatsApp                     VOX
┌───────────────┐                ┌────────────────────────────┐
│ voice note 🎤 │──── WhatsApp ──► whatsapp/sidecar/index.js    │
│ ya text 💬    │   cloud (free)  │ @whiskeysockets/baileys    │
└───────────────┘                 │ QR scan YA 8-digit pair    │
                                  │ session persist hoti hai   │
        ┌─────────────────────────┴────────────┐
        │ media download (.ogg)                │
        ▼                                      │
┌───────────────────────┐                      │
│ ffmpeg: ogg→PCM16     │                      │
│    ↓ Whisper STT ↓    │   ← wahi engine jo   │
│    ↓ Ollama/Gateway ←─┼───── call use karta  │
│    ↓ Edge-TTS (MP3)   │       hai            │
│ ffmpeg: MP3→Opus.ogg  │                      │
└──────────┬────────────┘                      │
           │  🎙️ voice note (PTT) + text       │
           └────────────► wapas uske WhatsApp ◄─┘

 Har jid (number) ki apni memory — ConversationStore (base.py)
 Self-test button: real phone ke bina poora pipeline dry-run
```

---

## 3) MODEL HUB — ek brain, sab providers

```
                 Agent Brain tab / Softphone dropdown
                              │  provider + model chuno
                              ▼
        ┌──────────────────────────────────────────────────┐
        │            PROVIDER CATALOG (22 vetted)          │
        │  LOCAL ₹0      Ollama · LM Studio · llama.cpp · vLLM
        │  FREE          Groq(14K/day) Gemini Cerebras Mistral Pollinations*
        │  FREEMIUM      NVIDIA(95 mod) OpenRouter(417!) SambaNova HF(132)
        │  PAID          OpenAI · Claude · xAI             (*keyless!)
        │  CUSTOM        LiteLLM proxy / OmniRoute / kuch bhi OpenAI-compat
        └───────┬──────────────────────────────────────────┘
                │ GET /api/providers            POST /{pid}/key
                ▼
   data/secrets.json ◄── dashboard se key paste (masked dikhta hai)
   data/models_cache.json ◄── boot pe FULL /models fetch (OpenRouter=417)

   FALLBACK CHAIN (auto):
   [ollama]──✗──►[groq]──✗──►[cerebras]──✗──►[gemini]──✗──►[mistral]──►…
      ▲                                                    |
      └──────────── sabse pehla zinda provider jeeta ──────┘
```

---

## 4) FILES — kaun kya karta hai

```
ai-calling-agent/
├── main.py                  ► ek command; banner; uvicorn start
├── config.py                ► env-overridable settings (ports/models/voices)
├── core/
│   ├── vad.py               ► mic frames → "yeh bolna tha" utterance
│   ├── stt_engine.py        ► PCM bytes → text (Whisper, lazy GPU/CPU)
│   ├── llm_engine.py        ► generate() façade → gateway
│   ├── tts_engine.py        ► text → MP3 (Edge neural voices)
│   ├── audio_bridge.py      ► turn state machine: listening→thinking→speaking
│   ├── sip_server.py        ► virtual extensions + call lifecycle (+ARI stub)
│   ├── channels/
│   │   ├── base.py          ► Channel interface + per-user memory
│   │   └── whatsapp.py      ► sidecar bridge: ogg→STT→LLM→TTS→ogg
│   └── providers/
│       ├── catalog.py       ► 20 providers: tier/base_url/signup/how-to
│       └── gateway.py       ► chat() + fallback chain + secrets + model cache
├── server/app.py            ► REST API + /ws/audio + /ws/logs + inbound hook
├── static/js/
│   ├── worklet.js           ► mic → int16 PCM (AudioWorklet)
│   ├── phone.js             ► softphone client, VU meter feed, half-duplex
│   ├── terminal.js          ► reconnecting log stream + filters
│   └── app.js               ► tabs/hub/chats/settings controller
├── templates/index.html     ► control-room UI (custom CSS, offline-first)
└── whatsapp/sidecar/        ► Node Baileys process (QR + pairing code)
```

---

## 5) EK LINE ME

> **Mic/WhatsApp aawaz → VAD sochta hai bolna hai kya → Whisper likhta hai →
> Gateway kaunsa brain use kare wo tay karta hai (20 me se, fallback ke saath)
> → Edge-TTS bole ga → wapas wahi channel pe — ₹0 me, aapke laptop pe.**
