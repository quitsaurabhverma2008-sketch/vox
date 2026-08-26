/**
 * TerminalLog — live WebSocket log stream with reconnect, level filters,
 * and DOM-batched rendering. Timestamps via Intl.DateTimeFormat.
 */
'use strict';

class TerminalLog {
  constructor(containerId) {
    this.container = document.getElementById(containerId);
    this.ws = null;
    this.entries = [];
    this.maxEntries = 400;
    this.autoScroll = true;
    this.filter = 'all';           // all|stt|llm|tts|call|system
    this.reconnectMs = 2500;
    this._reconnectTimer = null;
    this._pending = [];            // batched rows awaiting paint
    this._flushScheduled = false;
    this._timeFmt = new Intl.DateTimeFormat('en-GB', {
      hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false,
    });

    if (this.container) {
      this.container.addEventListener('scroll', () => {
        const nearBottom =
          this.container.scrollHeight - this.container.scrollTop -
          this.container.clientHeight < 40;
        this.autoScroll = nearBottom;
        const toggle = document.getElementById('autoscroll-toggle');
        if (toggle) toggle.checked = nearBottom;
      });
    }
  }

  connect() {
    clearTimeout(this._reconnectTimer);
    const proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
    this.ws = new WebSocket(`${proto}//${location.host}/ws/logs`);

    this.ws.onopen = () => this.local('Connected to log stream', 'ok');
    this.ws.onmessage = (event) => {
      try {
        const data = JSON.parse(event.data);
        if (data.type === 'pong') return;
        this.append(data);
      } catch { /* ignore malformed */ }
    };
    this.ws.onclose = () => {
      this.local('Stream lost — retrying…', 'warn');
      this._reconnectTimer = setTimeout(() => this.connect(), this.reconnectMs);
    };
    this.ws.onerror = () => this.ws.close();

    // keepalive
    clearInterval(this._ping);
    this._ping = setInterval(() => {
      if (this.ws && this.ws.readyState === WebSocket.OPEN) this.ws.send('ping');
    }, 30000);
  }

  append(entry) {
    this.entries.push(entry);
    if (this.entries.length > this.maxEntries) this.entries.shift();
    if (!this.passesFilter(entry)) return;

    this._pending.push(entry);
    if (!this._flushScheduled) {
      this._flushScheduled = true;
      requestAnimationFrame(() => this.flush());
    }
  }

  flush() {
    this._flushScheduled = false;
    const frag = document.createDocumentFragment();
    for (const entry of this._pending.splice(0)) frag.appendChild(this.row(entry));

    const atCap = this.container.children.length >= this.maxEntries;
    if (atCap) {
      const excess = this.container.children.length + frag.childNodes.length - this.maxEntries;
      for (let i = 0; i < excess; i++) this.container.firstChild?.remove();
    }
    this.container.appendChild(frag);

    if (this.autoScroll) {
      this.container.scrollTop = this.container.scrollHeight;  // write after reads
    }
  }

  passesFilter(entry) {
    if (this.filter === 'all') return true;
    const msg = entry.message || '';
    const tag = msg.match(/^\[(\w+)\]/);
    if (!tag) return this.filter === 'system';
    const map = { STT: 'stt', LLM: 'llm', TTS: 'tts', CALL: 'call', SIP: 'call' };
    return map[tag[1]] === this.filter;
  }

  row(entry) {
    const div = document.createElement('div');
    div.className = `log-row log-${entry.level || 'info'}`;

    const time = document.createElement('span');
    time.className = 'log-time';
    time.textContent = this._timeFmt.format(new Date((entry.ts || Date.now() / 1000) * 1000));

    const text = document.createElement('span');
    text.className = 'log-text';
    text.textContent = entry.message || '';

    div.append(time, text);
    return div;
  }

  local(message, level = 'info') {
    this.append({ message, level, ts: Date.now() / 1000 });
  }

  setFilter(filter) {
    this.filter = filter;
    this.renderAll();
  }

  renderAll() {
    this.container.textContent = '';
    const frag = document.createDocumentFragment();
    for (const e of this.entries) {
      if (this.passesFilter(e)) frag.appendChild(this.row(e));
    }
    this.container.appendChild(frag);
    this.container.scrollTop = this.container.scrollHeight;
  }

  clear() {
    this.entries = [];
    this.container.textContent = '';
  }
}

window.TerminalLog = TerminalLog;
