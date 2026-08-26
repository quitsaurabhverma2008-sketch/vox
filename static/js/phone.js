/**
 * Softphone — browser voice client.
 *
 * Audio path : mic → AnalyserNode (VU) → AudioWorklet (int16 PCM)
 *              → binary WebSocket frames → server VAD/STT/LLM/TTS
 *              → base64 MP3 back → <audio> playback → "played" ack.
 *
 * Half-duplex: capture is muted while the agent speaks, which kills echo
 * and self-transcription without tearing down the worklet graph.
 */
'use strict';

const PHONE_EVENTS = new EventTarget();

class Softphone {
  constructor() {
    this.ws = null;
    this.ctx = null;
    this.analyser = null;
    this.micStream = null;
    this.workletNode = null;
    this.sourceNode = null;
    this.player = new Audio();
    this.player.addEventListener('ended', () => this.onPlaybackDone());

    this.state = 'idle';            // idle|dialing|listening|thinking|speaking|ended|error
    this.callId = null;
    this.extension = null;
    this.startedAt = 0;
    this.voice = localStorage.getItem('vox.voice') || 'en-US-AriaNeural';
    this.provider = localStorage.getItem('vox.provider') || 'auto';
  }

  // ── public API ─────────────────────────────────────────────────────
  async call(extension, caller = 'browser') {
    if (this.state !== 'idle' && this.state !== 'error' && this.state !== 'ended') {
      await this.hangup();
      await new Promise((r) => setTimeout(r, 250));
    }

    this._setState('dialing');
    try {
      const res = await fetch('/api/calls', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ caller, callee: extension }),
      });
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        throw new Error(body.detail || `Call rejected (${res.status})`);
      }
      const call = await res.json();
      this.callId = call.call_id;
      this.extension = extension;
      this.startedAt = Date.now();
    } catch (err) {
      this._fail(err.message);
      return;
    }

    await this._openChannel();
  }

  async hangup() {
    if (this.ws && this.ws.readyState === WebSocket.OPEN) {
      this.ws.send(JSON.stringify({ type: 'hangup' }));
    }
    this._teardown();
    this._setState('ended');
    PHONE_EVENTS.dispatchEvent(new CustomEvent('hangup'));
  }

  setVoice(voice) { this.voice = voice; localStorage.setItem('vox.voice', voice); }
  setProvider(p) { this.provider = p; localStorage.setItem('vox.provider', p); }
  durationLabel() {
    const s = Math.floor((Date.now() - this.startedAt) / 1000);
    return `${String(Math.floor(s / 60)).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}`;
  }

  // ── internals ──────────────────────────────────────────────────────
  async _openChannel() {
    const proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
    const ws = new WebSocket(`${proto}//${location.host}/ws/audio/${this.callId}`);
    ws.binaryType = 'arraybuffer';
    this.ws = ws;

    try {
      await new Promise((resolve, reject) => {
        ws.onopen = resolve;
        ws.onerror = () => reject(new Error('Audio channel refused'));
        setTimeout(() => reject(new Error('Channel timeout')), 8000);
      });
    } catch (err) {
      this._fail(err.message);
      return;
    }

    ws.send(JSON.stringify({
      type: 'hello',
      voice: this.voice,
      provider: this.provider,
    }));

    ws.onmessage = (event) => {
      if (typeof event.data !== 'string') return;
      let msg;
      try { msg = JSON.parse(event.data); } catch { return; }
      this._handle(msg);
    };
    ws.onclose = () => { if (this.state !== 'idle' && this.state !== 'ended') this.hangup(); };

    const micReady = await this._startMic();
    if (!micReady) return;
    this._setState('listening');
    PHONE_EVENTS.dispatchEvent(new CustomEvent('connected', {
      detail: { extension: this.extension, callId: this.callId },
    }));
  }

  async _startMic() {
    try {
      this.micStream = await navigator.mediaDevices.getUserMedia({
        audio: {
          channelCount: 1,
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
        },
      });
      this.ctx = new AudioContext({ sampleRate: 16000 });
      if (this.ctx.state === 'suspended') await this.ctx.resume();

      this.sourceNode = this.ctx.createMediaStreamSource(this.micStream);

      this.analyser = this.ctx.createAnalyser();
      this.analyser.fftSize = 512;

      await this.ctx.audioWorklet.addModule('/static/js/worklet.js');
      this.workletNode = new AudioWorkletNode(this.ctx, 'capture-processor');
      this.workletNode.port.onmessage = ({ data }) => {
        if (this.ws?.readyState === WebSocket.OPEN) this.ws.send(data);
      };

      this.sourceNode.connect(this.analyser);
      this.sourceNode.connect(this.workletNode);
      // worklet deliberately NOT connected to destination — no feedback loop
      return true;
    } catch (err) {
      this._fail(
        err.name === 'NotAllowedError'
          ? 'Microphone permission denied — allow access and retry.'
          : `Mic init failed: ${err.message}`,
      );
      return false;
    }
  }

  _handle(msg) {
    switch (msg.type) {
      case 'state':
        this._setState(msg.state);
        if (msg.state === 'speaking') this._muteCapture(true);
        break;

      case 'transcript':
        PHONE_EVENTS.dispatchEvent(new CustomEvent('transcript', { detail: msg }));
        break;

      case 'response': {
        PHONE_EVENTS.dispatchEvent(new CustomEvent('response', { detail: msg }));
        if (msg.audio_b64) this._play(msg.audio_b64);
        else this.onPlaybackDone();     // nothing to play → resume immediately
        break;
      }

      case 'bye':
        this._teardown();
        this._setState('ended');
        break;

      case 'error':
        this._fail(msg.message);
        break;

      default:
        break;
    }
  }

  _play(b64) {
    const bytes = Uint8Array.from(atob(b64), (c) => c.charCodeAt(0));
    this.player.src = URL.createObjectURL(new Blob([bytes], { type: 'audio/mpeg' }));
    this.player.play().catch(() => this.onPlaybackDone());
  }

  onPlaybackDone() {
    if (this.player.src) URL.revokeObjectURL(this.player.src);
    this.player.removeAttribute('src');
    this._muteCapture(false);
    if (this.ws?.readyState === WebSocket.OPEN) {
      this.ws.send(JSON.stringify({ type: 'played' }));
    }
  }

  _muteCapture(muted) {
    this.workletNode?.port.postMessage({ type: 'enable', value: !muted });
  }

  /** RMS level 0…1 for the VU meter; read via requestAnimationFrame in UI. */
  level() {
    if (!this.analyser) return 0;
    const buf = new Float32Array(this.analyser.fftSize);
    this.analyser.getFloatTimeDomainData(buf);
    let sum = 0;
    for (let i = 0; i < buf.length; i++) sum += buf[i] * buf[i];
    return Math.min(1, Math.sqrt(sum / buf.length) * 6);
  }

  _setState(state) {
    this.state = state;
    PHONE_EVENTS.dispatchEvent(new CustomEvent('state', { detail: state }));
  }

  _fail(message) {
    this._teardown();
    this.lastError = message;
    this._setState('error');
    PHONE_EVENTS.dispatchEvent(new CustomEvent('error', { detail: message }));
  }

  _teardown() {
    this.workletNode?.port.close();
    this.workletNode?.disconnect();
    this.sourceNode?.disconnect();
    this.micStream?.getTracks().forEach((t) => t.stop());
    if (this.ctx && this.ctx.state !== 'closed') this.ctx.close().catch(() => {});
    if (this.ws) { try { this.ws.close(); } catch { /* noop */ } }
    this.workletNode = this.sourceNode = this.micStream = this.ctx = this.ws = null;
  }
}

window.Softphone = Softphone;
window.PHONE_EVENTS = PHONE_EVENTS;
