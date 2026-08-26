/**
 * VOX WhatsApp Sidecar
 *
 * A tiny Node/Express process wrapping @whiskeysockets/baileys so the
 * Python core can use WhatsApp without SDK lock-in. Supports BOTH login
 * methods: QR scan and 8-digit phone pairing code.
 *
 * HTTP API (localhost only):
 *   GET  /status                 → {connected, user, qr_pending, pairing}
 *   GET  /qr                     → {dataurl|null}   (PNG data URL)
 *   POST /pair {phone}           → {code}           (8-digit)
 *   POST /send-text {jid, text}
 *   POST /send-audio {jid, audio_b64}                 (opus/ogg voice note)
 *   POST /logout
 *
 * Pushes every inbound event to Python:
 *   POST http://127.0.0.1:<PYPORT>/api/whatsapp/inbound
 */
'use strict';

const path = require('path');
const express = require('express');
const pino = require('pino');
const qrcode = require('qrcode');

// Baileys' require() costs several seconds (protobuf tree) — load it
// lazily so Express binds instantly and /status answers during warmup.
let baileys = null;
function loadBaileys() {
  if (!baileys) baileys = require('@whiskeysockets/baileys');
  return baileys;
}

// ── config ──────────────────────────────────────────────────────────────
const PORT = parseInt(process.env.SIDECAR_PORT || '8001', 10);
const PY_CALLBACK = process.env.PY_CALLBACK ||
  'http://127.0.0.1:8000/api/whatsapp/inbound';
const AUTH_DIR = path.join(__dirname, 'session');
const QR_TTL_MS = 60_000;          // stop advertising a stale QR
const RECONNECT_DELAY_MS = 4_000;
const MAX_QR = 5;                  // then wait for manual restart/logout

// ── state ───────────────────────────────────────────────────────────────
let sock = null;
let connected = false;
let connectedUser = null;
let qrString = null;               // latest raw QR content
let qrAt = 0;                      // when it was issued
let qrCount = 0;
let pairingPhone = null;           // set while pairing-code flow is active
let booting = true;                // baileys still loading

const log = pino({ level: process.env.LOG_LEVEL || 'warn' });

// ── helpers ─────────────────────────────────────────────────────────────
async function pushToPython(payload) {
  try {
    const res = await fetch(PY_CALLBACK, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    if (!res.ok) log.warn({ status: res.status }, 'python callback rejected');
  } catch (err) {
    log.warn({ err: err.message }, 'python callback unreachable');
  }
}

function classifyMessage(m) {
  const mm = m.message;
  if (!mm) return 'unknown';
  // ephemeral / view-once wrappers hold the real payload one level deep
  const inner = mm.ephemeralMessage?.message || mm.viewOnceMessage?.message ||
                mm.documentWithCaptionMessage?.message || mm;
  if (inner.conversation || inner.extendedTextMessage) return 'text';
  if (inner.audioMessage) return 'voice';       // ptt or attached audio
  return 'other';                               // images/video/docs ignored for now
}

function unwrapMessage(m) {
  const mm = m.message;
  return mm.ephemeralMessage?.message || mm.viewOnceMessage?.message ||
         mm.documentWithCaptionMessage?.message || mm;
}

function extractText(inner) {
  return (
    inner.conversation ||
    inner.extendedTextMessage?.text ||
    inner.imageMessage?.caption ||
    inner.videoMessage?.caption ||
    ''
  ).trim();
}

// ── socket lifecycle ────────────────────────────────────────────────────
async function startSocket() {
  const {
    default: makeWASocket,
    useMultiFileAuthState,
    fetchLatestBaileysVersion,
    DisconnectReason,
  } = loadBaileys();

  const { state, saveCreds } = await useMultiFileAuthState(AUTH_DIR);
  const { version } = await fetchLatestBaileysVersion();

  sock = makeWASocket({
    version,
    auth: state,
    printQRInTerminal: false,          // we surface QR over HTTP instead
    browser: ['VOX Agent', 'Chrome', '1.0'],   // desktop-web identity → enables pairing code
    syncFullHistory: false,
    markOnlineOnConnect: false,        // keep phone notifications alive
    logger: log.child({ module: 'baileys' }),
  });

  booting = false;

  sock.ev.on('creds.update', saveCreds);

  sock.ev.on('connection.update', async (update) => {
    const { connection, lastDisconnect, qr } = update;

    if (qr) {
      qrString = qr;
      qrAt = Date.now();
      qrCount += 1;
      await pushToPython({ type: 'event', event: 'qr', attempt: qrCount });
      console.log(`[vox] QR #${qrCount} ready — open dashboard or GET /qr`);
    }

    if (connection === 'open') {
      connected = true;
      qrString = null;
      qrCount = 0;
      pairingPhone = null;
      connectedUser = sock.user?.id || null;
      console.log('[vox] WhatsApp connected as', connectedUser);
      await pushToPython({ type: 'event', event: 'connected', user: connectedUser });
    }

    if (connection === 'close') {
      connected = false;
      connectedUser = null;
      const code = lastDisconnect?.error?.output?.statusCode;
      const loggedOut = code === DisconnectReason.loggedOut;

      if (loggedOut) {
        console.log('[vox] Logged out — session cleared. Restart to re-link.');
        await pushToPython({ type: 'event', event: 'logged_out' });
        return;                        // do not auto-reconnect after logout
      }
      console.log(`[vox] Connection closed (${code ?? '?'}) — retrying in ${RECONNECT_DELAY_MS / 1000}s`);
      await pushToPython({ type: 'event', event: 'disconnected', code });
      setTimeout(() => startSocket().catch((e) => console.error(e)), RECONNECT_DELAY_MS);
    }
  });

  sock.ev.on('messages.upsert', async ({ messages, type }) => {
    if (type !== 'notify') return;     // ignore history/sends of our own
    for (const m of messages) {
      if (!m.message || m.key.fromMe) continue;
      if (m.key.remoteJid === 'status@broadcast') continue;

      const kind = classifyMessage(m);
      const payload = {
        type: 'message',
        jid: m.key.remoteJid,
        push_name: m.pushName || '',
        kind,
        text: extractText(unwrapMessage(m)),
        ts: Math.floor((m.messageTimestamp || Date.now() / 1000)),
      };

      if (kind === 'voice') {
        try {
          const { downloadMediaMessage } = loadBaileys();
          const buf = await downloadMediaMessage(
            m, 'buffer', { reuploadRequest: sock.updateMediaMessage });
          payload.media_b64 = buf.toString('base64');
          payload.mime = unwrapMessage(m).audioMessage?.mimetype ||
                         'audio/ogg; codecs=opus';
        } catch (err) {
          log.error({ err: err.message }, 'media download failed');
          payload.kind = 'other';
        }
      }
      await pushToPython(payload);
    }
  });
}

// ── express ─────────────────────────────────────────────────────────────
const app = express();
app.use(express.json({ limit: '25mb' }));

app.get('/status', (_req, res) => {
  const qrFresh = qrString && Date.now() - qrAt < QR_TTL_MS && !connected;
  res.json({
    connected,
    user: connectedUser,
    booting,
    qr_pending: Boolean(qrFresh),
    qr_attempts: qrCount,
    pairing_phone: pairingPhone,
  });
});

app.get('/qr', async (_req, res) => {
  const qrFresh = qrString && Date.now() - qrAt < QR_TTL_MS && !connected;
  if (!qrFresh) return res.json({ dataurl: null });
  try {
    const dataurl = await qrcode.toDataURL(qrString, { margin: 1, width: 320 });
    res.json({ dataurl });
  } catch (err) {
    res.status(500).json({ error: err.message });
  }
});

app.post('/pair', async (req, res) => {
  const phone = String(req.body.phone || '').replace(/[^0-9]/g, '');
  if (phone.length < 8) {
    return res.status(422).json({ error: 'Number with country code, e.g. 919876543210' });
  }
  if (!sock) return res.status(503).json({ error: 'socket not running yet' });

  try {
    pairingPhone = phone;
    // Baileys needs the socket in "connecting" state with no auth — exactly ours.
    const code = await sock.requestPairingCode(phone);
    res.json({ code });               // e.g. "AB12-CD34" style 8 chars
  } catch (err) {
    pairingPhone = null;
    res.status(500).json({ error: `Pairing failed: ${err.message}` });
  }
});

app.post('/send-text', async (req, res) => {
  const { jid, text } = req.body;
  if (!connected) return res.status(409).json({ error: 'not connected' });
  try {
    await sock.sendMessage(jid, { text });
    res.json({ sent: true });
  } catch (err) {
    res.status(500).json({ error: err.message });
  }
});

app.post('/send-audio', async (req, res) => {
  const { jid, audio_b64 } = req.body;
  if (!connected) return res.status(409).json({ error: 'not connected' });
  try {
    const buf = Buffer.from(audio_b64, 'base64');
    await sock.sendMessage(jid, {
      audio: buf,
      ptt: true,                                    // push-to-talk voice note
      mimetype: 'audio/ogg; codecs=opus',
    });
    res.json({ sent: true });
  } catch (err) {
    res.status(500).json({ error: err.message });
  }
});

app.post('/logout', async (_req, res) => {
  try {
    if (sock) {
      try { await sock.logout(); } catch { /* already gone */ }
    }
    connected = false;
    connectedUser = null;
    qrString = null;
    qrCount = 0;
    pairingPhone = null;
    res.json({ ok: true });
  } catch (err) {
    res.status(500).json({ error: err.message });
  }
});

// ── boot ────────────────────────────────────────────────────────────────
app.listen(PORT, '127.0.0.1', () => {
  console.log(`[vox] sidecar listening on 127.0.0.1:${PORT}`);
});

startSocket().catch((err) => {
  console.error('[vox] fatal:', err);
  process.exit(1);
});
