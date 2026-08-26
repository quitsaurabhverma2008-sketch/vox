/**
 * Dashboard controller — wires the UI to REST APIs and realtime events.
 * State in URL hash; toasts announced via aria-live; timestamps via Intl.
 */
'use strict';

(() => {
  const $ = (id) => document.getElementById(id);
  const fmtInt = new Intl.NumberFormat();
  const phone = new Softphone();
  const terminal = new TerminalLog('log-stream');

  // ── tabs (hash-synced) ───────────────────────────────────────────
  const TABS = ['setup', 'console', 'softphone', 'hub', 'agent', 'extensions',
                'history', 'whatsapp', 'signals'];

  // ── setup checklist ──────────────────────────────────────────────
  let setupComplete = null;   // tri-state

  async function loadSetup() {
    let data;
    try {
      data = await (await fetch('/api/setup/status')).json();
    } catch { return; }
    setupComplete = data.complete;

    const verdict = $('setup-verdict');
    if (data.complete) {
      verdict.innerHTML = '<span style="color:var(--green)">✔ Sab ready — VOX on air hai.</span>';
      $('setup-sub').textContent = data.voice ? `Voice: ${data.voice}` : '';
      $('setup-banner').style.borderColor = 'var(--green)';
    } else {
      const bad = data.checks.filter((c) => !c.ok && c.critical);
      verdict.innerHTML = '<span style="color:var(--amber)">▲ Setup adhoora — neeche wale fix karo</span>';
      $('setup-sub').textContent = bad.map((b) => b.label).join(' · ');
      $('setup-banner').style.borderColor = 'var(--amber)';
    }

    const wrap = $('setup-checks');
    wrap.textContent = '';
    for (const c of data.checks) {
      const el = document.createElement('div');
      el.className = 'card';
      el.style.padding = '12px 14px';
      el.innerHTML =
        `<div class="prov-head">
           <span class="ext-dot" style="${c.ok ? '' : 'background:var(--red);box-shadow:none'}"></span>
           <span class="prov-name" style="font-size:13px">${c.label}</span>
           ${c.critical ? '' : '<span class="tier-badge" data-tier="freemium">optional</span>'}
         </div>
         <p class="empty" style="margin:0;font-size:11.5px">${c.detail}</p>` +
        (c.ok ? '' : `<p class="empty" style="margin:6px 0 0;font-size:11.5px;color:var(--amber)">fix: ${c.fix}</p>`);
      wrap.appendChild(el);
    }
  }

  $('btn-save-keys').addEventListener('click', async () => {
    const pairs = [['groq', 'sk-groq'], ['gemini', 'sk-gemini'],
                   ['cerebras', 'sk-cerebras']];
    let saved = 0;
    for (const [pid, inputId] of pairs) {
      const key = $(inputId).value.trim();
      if (!key) continue;
      const res = await fetch(`/api/providers/${pid}/key`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ api_key: key }),
      });
      if (res.ok) { saved++; $(inputId).value = ''; }
    }
    toast(saved ? `${saved} keys saved` : 'Pehle key to daalo', saved ? 'ok' : 'err');
    await fetch('/api/providers/models/refresh-all', { method: 'POST' })
      .catch(() => {});
    loadSetup(); loadHub();
  });
  function activateTab(name) {
    if (!TABS.includes(name)) name = 'console';
    for (const tab of TABS) {
      $(`tab-${tab}`).setAttribute('aria-selected', String(tab === name));
      $(`panel-${tab}`).hidden = tab !== name;
    }
    if (location.hash.slice(1) !== name) location.hash = name;
  }
  TABS.forEach((name) =>
    $(`tab-${name}`).addEventListener('click', () => activateTab(name)));
  window.addEventListener('hashchange', () => activateTab(location.hash.slice(1)));

  // ── toast ────────────────────────────────────────────────────────
  let toastTimer;
  function toast(message, kind = 'info') {
    const el = $('toast');
    el.dataset.kind = kind;
    el.textContent = message;
    el.classList.add('show');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.remove('show'), 3500);
  }

  // ── health poll ──────────────────────────────────────────────────
  async function refreshHealth() {
    try {
      const h = await (await fetch('/api/health')).json();

      for (const id of ['m-cpu', 'm-cpu2']) $(id).textContent = `${Math.round(h.cpu_percent)}%`;
      $('bar-cpu').style.transform = `scaleX(${h.cpu_percent / 100})`;
      for (const id of ['m-ram', 'm-ram2']) $(id).textContent = `${Math.round(h.ram_percent)}%`;
      $('m-ram-detail').textContent =
        `${fmtInt.format(h.ram_used_mb)} / ${fmtInt.format(h.ram_total_mb)} MB`;
      $('bar-ram').style.transform = `scaleX(${h.ram_percent / 100})`;
      for (const id of ['m-calls', 'm-calls2']) $(id).textContent = fmtInt.format(h.active_calls);
      $('m-sessions').textContent = fmtInt.format(h.sessions);
      $('m-ext').textContent = fmtInt.format(h.extensions);

      const up = Math.floor(h.uptime_s);
      $('m-uptime').textContent =
        `${String(Math.floor(up / 3600)).padStart(2, '0')}:` +
        `${String(Math.floor((up % 3600) / 60)).padStart(2, '0')}:` +
        `${String(up % 60).padStart(2, '0')}`;

      // engine chips
      chip('chip-stt', h.engines.stt.status === 'ready' ? 'ready' : 'wait',
        h.engines.stt.status === 'ready'
          ? `Whisper ${h.engines.stt.model} · ${h.engines.stt.device.toUpperCase()}`
          : `Whisper ${h.engines.stt.status}…`);
      const llmUp = h.engines.llm.ollama_available || h.engines.llm.groq_configured;
      chip('chip-llm', llmUp ? 'ready' : 'down',
        h.engines.llm.ollama_available
          ? `Ollama · ${h.engines.llm.ollama_model}`
          : h.engines.llm.groq_configured ? 'Groq fallback' : 'No LLM — start Ollama');
      chip('chip-tts', 'ready', `Edge-TTS · ${h.engines.tts.voice.split('-').slice(2).join(' ')}`);
      chip('chip-sip', 'ready', `${fmtInt.format(h.extensions)} extensions`);
    } catch { /* server briefly down; next tick retries */ }
  }
  function chip(id, kind, label) {
    const el = $(id);
    el.querySelector('.chip-label').textContent = label;
    el.dataset.kind = kind;
  }

  // ── settings ─────────────────────────────────────────────────────
  async function loadSettings() {
    const s = await (await fetch('/api/settings')).json();
    $('sys-prompt').value = s.system_prompt;
    if ($('set-provider').querySelector(`option[value="${s.provider}"]`)) {
      $('set-provider').value = s.provider;
    } else {
      $('set-provider').value = 'auto';
    }
    $('set-rate').value = s.tts_rate;
    $('info-whisper').textContent = s.whisper_model;
    $('info-ollama').textContent = s.ollama_model;
    $('info-groq').textContent = s.groq_configured ? 'configured' : 'not set';
    $('info-sample').textContent = `${s.sample_rate} Hz mono`;

    $('hub-primary').textContent =
      s.provider === 'auto' ? 'AUTO' : `${s.provider}`;
    const chainEl = $('hub-chain');
    chainEl.textContent = '';
    for (const [i, pid] of (s.chain || []).entries()) {
      const chip = document.createElement('span');
      chip.className = 'mono';
      chip.style.cssText =
        `font-size:11px;padding:4px 10px;border:1px solid var(--line);border-radius:999px;color:${i === 0 ? 'var(--amber)' : 'var(--muted)'}`;
      chip.textContent = i === 0 && s.provider !== 'auto' ? `${s.provider} → ${pid}` : pid;
      chainEl.appendChild(chip);
    }
  }

  async function saveSettings() {
    const btn = $('btn-save');
    btn.disabled = true;
    btn.textContent = 'Saving…';
    try {
      const res = await fetch('/api/settings', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          system_prompt: $('sys-prompt').value,
          voice: $('set-voice').value,
          provider: $('set-provider').value,
          tts_rate: $('set-rate').value,
        }),
      });
      if (!res.ok) {
        const b = await res.json().catch(() => ({}));
        throw new Error(b.detail || `HTTP ${res.status}`);
      }
      toast('Agent configuration saved', 'ok');
      loadHub();                                  // refresh active brain card
    } catch (err) {
      toast(`Save failed — check the server log (${err.message})`, 'err');
    } finally {
      btn.disabled = false;
      btn.textContent = 'Save Configuration';
    }
  }

  // ── extensions ───────────────────────────────────────────────────
  async function loadExtensions() {
    try {
      const list = await (await fetch('/api/extensions')).json();
      renderExtensions(list);
    } catch { /* transient */ }
  }

  function renderExtensions(list) {
    const wrap = $('ext-list');
    wrap.textContent = '';
    if (!list.length) {
      wrap.innerHTML =
        '<p class="empty">No extensions yet — create one above to go on air.</p>';
      return;
    }
    for (const ext of list) {
      const row = document.createElement('article');
      row.className = 'ext-row';
      row.innerHTML = `
        <span class="ext-dot" data-busy="${ext.busy}"></span>
        <div class="ext-id">
          <span class="mono">${ext.number}</span>
          <span class="ext-name">${ext.name}</span>
        </div>
        <span class="ext-voice">${ext.voice.replace(/Neural$/, '')}</span>
        <button class="btn btn-ghost btn-dial" data-number="${ext.number}">Dial</button>
        <button class="btn btn-danger-ghost btn-del" data-number="${ext.number}"
                aria-label="Remove extension ${ext.number}">Remove</button>`;
      row.querySelector('.btn-dial').addEventListener('click', () => {
        $('dial-input').value = ext.number;
        activateTab('softphone');
        dial(ext.number);
      });
      row.querySelector('.btn-del').addEventListener('click', () => removeExt(ext.number));
      wrap.appendChild(row);
    }
  }

  async function addExt() {
    const number = $('new-number').value.trim();
    const name = $('new-name').value.trim();
    const voice = $('new-voice').value;
    if (!number || !name) { toast('Extension number and name are required.', 'err'); return; }
    const res = await fetch('/api/extensions', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ number, name, voice }),
    });
    if (!res.ok) {
      const b = await res.json().catch(() => ({}));
      toast(b.detail || 'Could not create extension', 'err');
      return;
    }
    $('new-number').value = '';
    $('new-name').value = '';
    toast(`Extension ${number} is live`, 'ok');
    loadExtensions();
  }

  async function removeExt(number) {
    const res = await fetch(`/api/extensions/${encodeURIComponent(number)}`, { method: 'DELETE' });
    if (!res.ok) { toast('Extension busy or missing', 'err'); return; }
    toast(`Extension ${number} removed`, 'ok');
    loadExtensions();
  }

  // ── recent call log ──────────────────────────────────────────────
  async function loadRecentCalls() {
    try {
      const { active, recent } = await (await fetch('/api/calls')).json();
      $('m-calls').textContent = String(active.length);
      const wrap = $('call-log-list');
      wrap.textContent = '';
      if (!recent.length) {
        wrap.innerHTML = '<p class="empty">No calls placed yet.</p>';
        return;
      }
      for (const c of recent) {
        const li = document.createElement('li');
        const t = new Intl.DateTimeFormat('en-GB', {
          hour: '2-digit', minute: '2-digit',
        }).format(new Date(c.started_at * 1000));
        li.innerHTML =
          `<span class="mono">${t}</span> ` +
          `<span>${c.caller} → ${c.callee}</span> ` +
          `<span class="call-state" data-state="${c.state}">${c.state}</span>` +
          `<span class="mono">${c.duration_s.toFixed(0)}s</span>`;
        wrap.appendChild(li);
      }
    } catch { /* transient */ }
  }

  // ── softphone wiring ─────────────────────────────────────────────
  const STATE_LABELS = {
    idle: 'Standby', dialing: 'Ringing…', listening: 'Listening',
    thinking: 'Thinking…', speaking: 'On Air', ended: 'Call Ended',
    error: 'Fault',
  };

  phoneEvents();
  function phoneEvents() {
    PHONE_EVENTS.addEventListener('state', ({ detail }) => {
      const onAir = detail === 'listening' || detail === 'thinking' || detail === 'speaking';
      $('onair').dataset.live = String(onAir);
      $('onair').dataset.hot = String(detail === 'speaking');
      $('phone-state').textContent = STATE_LABELS[detail] ?? detail;
      document.body.dataset.call = detail;

      $('btn-call').hidden = onAir || detail === 'dialing';
      $('btn-hangup').hidden = !onAir && detail !== 'dialing';
      $('waveform').hidden = !(detail === 'listening' || detail === 'speaking');

      clearInterval(durationTimer);
      if (onAir) durationTimer = setInterval(
        () => { $('phone-duration').textContent = phone.durationLabel(); }, 1000);
      else if (detail !== 'idle') {
        // freeze at final value
      } else $('phone-duration').textContent = '';
    });

    PHONE_EVENTS.addEventListener('transcript', ({ detail }) => {
      addBubble('caller', detail.text);
      terminal.local(`[STT] Caller: ${detail.text}`, 'info');
    });

    PHONE_EVENTS.addEventListener('response', ({ detail }) => {
      addBubble('agent', detail.text);
      terminal.local(
        `[LLM] ${detail.provider} · STT ${Math.round(detail.stt_ms)}ms · ` +
        `LLM ${Math.round(detail.llm_ms)}ms · TTS ${Math.round(detail.tts_ms)}ms`, 'info');
      pushLatencyBar(detail);
    });

    PHONE_EVENTS.addEventListener('error', ({ detail }) => toast(detail, 'err'));
    PHONE_EVENTS.addEventListener('hangup', () => toast('Call closed', 'info'));
    PHONE_EVENTS.addEventListener('connected', ({ detail }) =>
      toast(`Line open to extension ${detail.extension}`, 'ok'));
  }

  let durationTimer;

  function addBubble(role, text) {
    const feed = $('transcript-feed');
    const empty = feed.querySelector('.empty');
    if (empty) empty.remove();
    const bubble = document.createElement('div');
    bubble.className = `bubble bubble-${role}`;
    bubble.innerHTML =
      `<span class="bubble-role">${role === 'caller' ? 'Caller' : 'VOX'}</span>` +
      `<p></p>`;
    bubble.querySelector('p').textContent = text;
    feed.appendChild(bubble);
    feed.scrollTop = feed.scrollHeight;
  }

  function pushLatencyBar({ stt_ms, llm_ms, tts_ms, turn }) {
    const wrap = $('latency-bars');
    wrap.querySelector('.empty')?.remove();
    const total = Math.max(stt_ms + llm_ms + tts_ms, 1);
    const row = document.createElement('div');
    row.className = 'lat-row';
    row.title = `Turn ${turn} · total ${(total / 1000).toFixed(2)}s`;
    row.innerHTML = `
      <span class="lat-n mono">#${turn}</span>
      <div class="lat-track">
        <i style="flex-grow:${stt_ms};background:var(--cyan)"></i>
        <i style="flex-grow:${llm_ms};background:var(--amber)"></i>
        <i style="flex-grow:${tts_ms};background:var(--green)"></i>
      </div>
      <span class="lat-total mono">${(total / 1000).toFixed(2)}s</span>`;
    wrap.prepend(row);
    while (wrap.children.length > 12) wrap.lastChild.remove();
  }

  // ── history ──────────────────────────────────────────────────────
  const histFmt = new Intl.DateTimeFormat('en-GB', {
    day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit',
  });

  function fmtDuration(s) {
    if (s == null) return '–';
    const m = Math.floor(s / 60), r = Math.round(s % 60);
    return m ? `${m}m ${r}s` : `${r}s`;
  }

  async function loadHistory() {
    const q = $('hist-search').value.trim();
    const channel = $('hist-channel').value;
    const url = `/api/history?limit=150&channel=${encodeURIComponent(channel)}` +
                (q ? `&q=${encodeURIComponent(q)}` : '');
    let rows;
    try {
      rows = await (await fetch(url)).json();
    } catch { return; }
    const wrap = $('history-list');
    wrap.textContent = '';

    if (!rows.length) {
      wrap.innerHTML =
        '<p class="empty">Abhi koi record nahi — pehla call/chat yahan dikhega.</p>';
      return;
    }

    for (const r of rows) {
      const card = document.createElement('article');
      card.className = 'hist-row';
      const who = r.name ? `${r.peer} · ${r.name}` : r.peer;
      const when = histFmt.format(new Date(r.started_at * 1000));
      card.innerHTML = `
        <div class="hist-summary" role="button" tabindex="0"
             aria-label="Show transcript for ${who}">
          <span class="chan-badge" data-chan="${r.channel}">${r.channel}</span>
          <span class="hist-peer mono">${who}</span>
          <span class="hist-meta">
            <span>${when}</span>
            <span>⏱ ${fmtDuration(r.duration_s)}</span>
            <span>${r.turn_count} turns</span>
            ${r.open ? '<span style="color:var(--amber)">● live</span>' : ''}
          </span>
        </div>
        <p class="empty" style="margin:0;padding:0 14px 10px;font-size:12px">
          ${r.last_text ? `last: “${r.last_text}”` : '(no speech captured)'}</p>
        <div class="hist-detail" hidden></div>`;

      const summary = card.querySelector('.hist-summary');
      const detail = card.querySelector('.hist-detail');
      const toggle = async () => {
        detail.hidden = !detail.hidden;
        if (!detail.hidden && !detail.dataset.loaded) {
          detail.innerHTML = '<p class="empty">Loading…</p>';
          try {
            const full = await (await fetch(`/api/history/${r.id}`)).json();
            detail.textContent = '';
            for (const t of full.turns || []) {
              const b = document.createElement('div');
              b.className = `bubble bubble-${t.role === 'caller' ? 'caller' : 'agent'}`;
              const time = new Intl.DateTimeFormat('en-GB', {
                hour: '2-digit', minute: '2-digit', second: '2-digit',
              }).format(new Date((t.ts || 0) * 1000));
              b.innerHTML =
                `<span class="bubble-role">${t.role === 'caller' ? 'Caller' : 'VOX'} · ` +
                `${time}${t.provider ? ` · ${t.provider}` : ''}</span><p></p>`;
              b.querySelector('p').textContent = t.text;
              detail.appendChild(b);
            }
            if (!(full.turns || []).length) {
              detail.innerHTML = '<p class="empty">Is call me speech capture nahi hui.</p>';
            }
            detail.dataset.loaded = '1';
          } catch (err) {
            detail.innerHTML = `<p class="empty">Load failed: ${err.message}</p>`;
          }
        }
      };
      summary.addEventListener('click', toggle);
      summary.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); toggle(); }
      });

      wrap.appendChild(card);
    }
  }

  let histTimer;
  function scheduleHistReload() {
    clearTimeout(histTimer);
    histTimer = setTimeout(loadHistory, 250);
  }
  $('hist-search').addEventListener('input', scheduleHistReload);
  $('hist-channel').addEventListener('change', loadHistory);

  // ── whatsapp channel ─────────────────────────────────────────────
  const WA_STATES = {
    connected: 'Connected', qr_pending: 'Waiting for scan…',
    disconnected: 'Disconnected', offline: 'Sidecar Offline',
    starting: 'Starting…',
  };

  async function waRefresh() {
    let s;
    try {
      s = await (await fetch('/api/whatsapp/status')).json();
    } catch {
      s = { connected: false, qr_pending: false, bridge: 'offline' };
    }
    const state = s.connected ? 'connected'
                : s.qr_pending ? 'qr_pending'
                : s.bridge === 'offline' ? 'offline'
                : s.booting ? 'starting' : 'disconnected';

    $('wa-dot').dataset.state = state;
    $('wa-state-label').textContent = WA_STATES[state];
    $('wa-user').textContent = s.user ? s.user.split(':')[0] : '';

    const showQr = state === 'qr_pending';
    $('wa-qr-box').hidden = !showQr;
    if (showQr) {
      try {
        const { dataurl } = await (await fetch('/api/whatsapp/qr')).json();
        if (dataurl) $('wa-qr-img').src = dataurl;
      } catch { /* next tick */ }
    }

    // pairing UI visible when not connected
    const showPair = !s.connected && !showQr;
    $('wa-pair-area').hidden = !showPair;

    renderWaChats();
  }

  function renderWaChats() {
    fetch('/api/whatsapp/chats').then((r) => r.json()).then((chats) => {
      const feed = $('wa-chat-feed');
      feed.textContent = '';
      if (!chats.length) {
        feed.innerHTML = '<p class="empty">Koi chat nahi — message aane yahan dikhega.</p>';
        return;
      }
      for (const chat of chats.slice(0, 6)) {
        const block = document.createElement('details');
        block.className = 'wa-chat';
        const last = chat.messages.at(-1);
        block.innerHTML =
          `<summary>
             <b>${chat.name}</b>
             <span class="empty mono" style="font-size:11px;margin:0">
               ${last ? `${last.role}: ${String(last.text).slice(0, 40)}…` : ''}
             </span>
           </summary>`;
        for (const m of chat.messages) {
          const line = document.createElement('div');
          line.className = `bubble bubble-${m.role === 'caller' ? 'caller' : 'agent'}`;
          line.innerHTML = `<span class="bubble-role">${m.role === 'caller'
            ? 'Caller' : 'VOX'}</span><p></p>`;
          line.querySelector('p').textContent = m.text;
          block.appendChild(line);
        }
        feed.appendChild(block);
      }
    }).catch(() => {});
  }

  async function waPair() {
    const phone = $('wa-pair-phone').value.replace(/\D/g, '');
    if (phone.length < 8) { toast('Country code ke saath number daalo — jaise 9198…', 'err'); return; }
    const btn = $('btn-wa-pair');
    btn.disabled = true; btn.textContent = '…';
    try {
      const res = await fetch('/api/whatsapp/pair', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ phone }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || 'Pairing failed');
      $('wa-pair-code').textContent = data.code;
      $('wa-pair-code').style.display = 'block';
      $('wa-pair-hint').style.display = 'block';
      toast(`Pairing code: ${data.code}`, 'ok');
    } catch (err) {
      toast(err.message, 'err');
    } finally {
      btn.disabled = false; btn.textContent = 'Pair';
    }
  }

  async function waTest(mode) {
    const out = $('wa-test-result');
    out.style.display = 'block';
    out.textContent = mode === 'voice' ? 'Running roundtrip…\n(TTS → ffmpeg → Whisper → LLM → TTS)' : 'Running…';
    try {
      const res = await fetch('/api/whatsapp/test-inbound', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ mode, text: $('wa-test-text').value }),
      });
      const data = await res.json();
      out.textContent = JSON.stringify(data, null, 2);
    } catch (err) {
      out.textContent = `Failed: ${err.message}`;
    }
  }

  $('btn-wa-refresh').addEventListener('click', waRefresh);
  $('btn-wa-pair').addEventListener('click', waPair);
  $('btn-wa-logout').addEventListener('click', async () => {
    if (!confirm('Unlink WhatsApp session?')) return;
    await fetch('/api/whatsapp/logout', { method: 'POST' });
    toast('WhatsApp unlinked', 'info');
    waRefresh();
  });
  $('btn-wa-test-text').addEventListener('click', () => waTest('text'));
  $('btn-wa-test-voice').addEventListener('click', () => waTest('voice'));
  setInterval(waRefresh, 4000);
  waRefresh();

  // ── VU meter + waveform ──────────────────────────────────────────
  const vuCtx = $('vu-meter').getContext('2d');
  const waveCanvas = $('waveform');
  const waveCtx = waveCanvas.getContext('2d');
  const history = new Array(96).fill(0);
  const reducedMotion = matchMedia('(prefers-reduced-motion: reduce)').matches;

  function drawMeters() {
    const level = phone.level();
    // VU arc
    vuCtx.clearRect(0, 0, 120, 64);
    vuCtx.strokeStyle = '#223042';
    vuCtx.lineWidth = 8;
    vuCtx.beginPath(); vuCtx.arc(60, 60, 46, Math.PI, 2 * Math.PI); vuCtx.stroke();
    vuCtx.strokeStyle = level > 0.75 ? '#FF5C5C' : level > 0.4 ? '#FFB224' : '#43D9A3';
    vuCtx.beginPath();
    vuCtx.arc(60, 60, 46, Math.PI, Math.PI * (1 + Math.max(level, 0.02)), false);
    vuCtx.stroke();

    // waveform strip
    history.push(level); history.shift();
    waveCtx.clearRect(0, 0, waveCanvas.width, waveCanvas.height);
    waveCtx.fillStyle = '#3DD6F5';
    const mid = waveCanvas.height / 2;
    history.forEach((v, i) => {
      const h = Math.max(2, v * (waveCanvas.height - 6));
      waveCtx.fillRect(i * 4, mid - h / 2, 2.5, h);
    });
    requestAnimationFrame(drawMeters);
  }
  if (!reducedMotion) requestAnimationFrame(drawMeters);

  // ── dial actions ─────────────────────────────────────────────────
  function dial(number) {
    const target = number || $('dial-input').value.trim();
    if (!target) { toast('Enter an extension to dial.', 'err'); return; }
    $('transcript-feed').innerHTML =
      '<p class="empty">Conversation appears here once the line opens…</p>';
    $('latency-bars').textContent = '';
    phone.setVoice($('dial-voice').value);
    phone.setProvider($('dial-provider').value);
    phone.call(target).then(loadRecentCalls);
  }

  $('btn-call').addEventListener('click', () => dial());
  $('btn-hangup').addEventListener('click', () => phone.hangup());
  $('dial-input').addEventListener('keydown', (e) => {
    if (e.key === 'Enter') dial();
  });
  document.querySelectorAll('.key').forEach((k) =>
    k.addEventListener('click', () => {
      $('dial-input').value += k.dataset.k;
    }));
  $('dial-clear').addEventListener('click', () => { $('dial-input').value = ''; });
  $('dial-backspace').addEventListener('click', () => {
    $('dial-input').value = $('dial-input').value.slice(0, -1);
  });

  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' &&
        ['listening', 'thinking', 'speaking', 'dialing'].includes(phone.state)) {
      phone.hangup();
    }
  });

  // ── misc controls ────────────────────────────────────────────────
  // ── model hub ────────────────────────────────────────────────────
  let providerCache = [];

  async function loadHub() {
    try {
      providerCache = await (await fetch('/api/providers')).json();
      renderProviders(providerCache);
      populateProviderSelects(providerCache);
      await loadSettings();                       // refresh primary display
    } catch { /* transient */ }
  }

  function populateProviderSelects(list) {
    const usable = list.filter((p) => p.id !== 'custom' || p.saved_base_url);
    for (const selId of ['set-provider', 'dial-provider']) {
      const sel = $(selId);
      if (!sel) continue;
      const current = sel.value;
      sel.innerHTML =
        '<option value="auto">Auto (fallback chain)</option>' +
        usable.map((p) =>
          `<option value="${p.id}">${p.name} · ${p.tier_label}</option>`).join('');
      if ([...sel.options].some((o) => o.value === current)) sel.value = current;
    }
  }

  function tierBadge(tier, label) {
    return `<span class="tier-badge" data-tier="${tier}">${label}</span>`;
  }

  function renderProviders(list) {
    const grid = $('provider-grid');
    grid.textContent = '';
    for (const p of list) {
      const card = document.createElement('article');
      card.className = 'card';
      const dot = p.reachable ? 'connected' : p.has_key ? 'qr_pending' : 'disconnected';
      const keyState = p.key_masked
        ? `<span class="mono empty" style="font-size:11px;margin:0">key: ${p.key_masked}</span>`
        : '<span class="empty" style="font-size:11px;margin:0">no key saved</span>';

      card.innerHTML = `
        <div class="prov-head">
          <span class="ext-dot" data-busy="${p.reachable}" style="${p.reachable ? '' : 'background:var(--faint);box-shadow:none'}"></span>
          <span class="prov-name">${p.name}</span>
          ${tierBadge(p.tier, p.tier_label)}
          <span class="chip-label mono" style="margin-left:auto;font-size:10px;color:var(--faint)">${p.kind}</span>
        </div>
        <p class="prov-note">${p.note}</p>
        <div class="prov-row">
          <input type="password" data-field="key" placeholder="${p.key_env || 'no key needed'}"
                 aria-label="API key for ${p.name}" autocomplete="off" spellcheck="false">
        </div>
        ${p.needs_base_url ? `
        <div class="prov-row">
          <input data-field="base_url" value="${p.saved_base_url || ''}"
                 placeholder="http://localhost:20128/v1…" spellcheck="false"
                 aria-label="Base URL for ${p.name}">
        </div>` : ''}
        <div class="prov-row">
          <select data-field="model" aria-label="Model for ${p.name}">
            <option value="">${p.default_model || 'default model'}</option>
            ${(p.models || []).map((m) =>
              `<option value="${m}" ${m === p.saved_model ? 'selected' : ''}>${m}</option>`).join('')}
          </select>
          <button class="btn-ghost btn-prov-test">Test</button>
        </div>
        <div class="prov-row" style="margin-bottom:8px">
          <button class="btn-ghost btn-models" style="flex:none">
            <span class="model-count">…</span> models ▾
          </button>
          <button class="btn-ghost btn-refresh-models" aria-label="Refresh model list for ${p.name}"
                  title="Re-fetch live model catalogue">↻</button>
        </div>
        <div class="model-browser" hidden>
          <input data-field="model-search" placeholder="Search models…" spellcheck="false"
                 autocomplete="off" aria-label="Filter models of ${p.name}">
          <ul class="model-list" role="listbox" aria-label="All models of ${p.name}"></ul>
        </div>
        <div class="prov-row" style="justify-content:space-between;align-items:center;margin-bottom:0">
          <div style="display:flex;gap:8px;align-items:center">
            <button class="btn-primary btn btn-save-key" style="padding:7px 16px;font-size:12px;border-radius:8px">Save</button>
            <button class="btn-danger-ghost btn-del-key">Remove key</button>
            ${keyState}
          </div>
          ${p.signup_url ? `<a href="${p.signup_url}" target="_blank" rel="noopener"
             style="font-size:11px;color:var(--cyan)">Get key ↗</a>` : ''}
        </div>
        <pre class="prov-test" hidden></pre>`;

      const inputs = {
        key: card.querySelector('[data-field="key"]'),
        base_url: card.querySelector('[data-field="base_url"]'),
        model: card.querySelector('[data-field="model"]'),
      };
      const resultBox = card.querySelector('.prov-test');

      // ── model browser wiring ──────────────────────────────────────
      let allModels = null;
      const countBtn = card.querySelector('.btn-models');
      const refreshBtn = card.querySelector('.btn-refresh-models');
      const browser = card.querySelector('.model-browser');
      const searchInput = card.querySelector('[data-field="model-search"]');
      const listEl = card.querySelector('.model-list');
      const modelSelect = inputs.model;

      function renderModelRows(filter) {
        if (!allModels) return;
        listEl.textContent = '';
        const q = (filter || '').toLowerCase();
        const rows = allModels.filter((m) => !q || m.id.toLowerCase().includes(q));
        const cap = Math.min(rows.length, 400);
        for (let i = 0; i < cap; i++) {
          const m = rows[i];
          const li = document.createElement('li');
          li.className = 'model-row';
          li.innerHTML = `<span class="mono">${m.id}</span>` +
            (m.tier === 'free' ? '<span class="tier-badge" data-tier="free">FREE</span>' : '');
          li.setAttribute('role', 'option');
          li.addEventListener('click', () => {
            if (modelSelect) {
              const opt = document.createElement('option');
              opt.value = m.id; opt.textContent = m.id;
              modelSelect.appendChild(opt);
              modelSelect.value = m.id;
            }
            browser.hidden = true;
          });
          listEl.appendChild(li);
        }
        if (rows.length > cap) {
          const li = document.createElement('li');
          li.className = 'empty';
          li.textContent = `+${rows.length - cap} more — type to narrow…`;
          listEl.appendChild(li);
        }
        if (!rows.length) {
          const li = document.createElement('li');
          li.className = 'empty';
          li.textContent = 'No match.';
          listEl.appendChild(li);
        }
      }

      async function loadModels(force = false) {
        try {
          const url = `/api/providers/${p.id}/models${force ? '?force=1' : ''}`;
          const data = await (await fetch(url)).json();
          allModels = data.models || [];
          card.querySelector('.model-count').textContent =
            `${data.count} (${data.source})`;
          renderModelRows(searchInput.value);
          // top-up the quick select with first 30 cached ids
          if (modelSelect && allModels.length) {
            const current = modelSelect.value;
            for (const m of allModels.slice(0, 30)) {
              if (![...modelSelect.options].some((o) => o.value === m.id)) {
                const opt = document.createElement('option');
                opt.value = m.id; opt.textContent = m.id;
                modelSelect.appendChild(opt);
              }
            }
            if ([...modelSelect.options].some((o) => o.value === current)) {
              modelSelect.value = current;
            }
          }
        } catch {
          card.querySelector('.model-count').textContent = '–';
        }
      }

      countBtn.addEventListener('click', () => {
        browser.hidden = !browser.hidden;
        if (!browser.hidden) { renderModelRows(''); searchInput.focus(); }
      });
      refreshBtn.addEventListener('click', async () => {
        refreshBtn.disabled = true;
        card.querySelector('.model-count').textContent = 'refreshing…';
        await fetch(`/api/providers/${p.id}/models/refresh`, { method: 'POST' })
          .catch(() => {});
        await loadModels(true);
        refreshBtn.disabled = false;
      });
      searchInput.addEventListener('input', () => renderModelRows(searchInput.value));

      // ── key / test handlers ───────────────────────────────────────

      card.querySelector('.btn-save-key').addEventListener('click', async () => {
        const apiKey = inputs.key.value.trim();
        const baseUrl = inputs.base_url?.value.trim();
        if (!apiKey && !baseUrl) { toast('Key ya Base URL daalo pehle.', 'err'); return; }
        const body = {};
        if (apiKey) body.api_key = apiKey;
        if (baseUrl) body.base_url = baseUrl;
        if (inputs.model?.value) body.model = inputs.model.value;
        const res = await fetch(`/api/providers/${p.id}/key`, {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(body),
        });
        if (!res.ok) { toast('Save failed', 'err'); return; }
        toast(`${p.name} configured`, 'ok');
        loadHub();
      });

      card.querySelector('.btn-del-key').addEventListener('click', async () => {
        await fetch(`/api/providers/${p.id}/key`, { method: 'DELETE' });
        toast(`${p.name} key removed`, 'info');
        loadHub();
      });

      card.querySelector('.btn-prov-test').addEventListener('click', async (e) => {
        e.target.disabled = true;
        resultBox.hidden = false;
        resultBox.textContent = 'Testing…';
        try {
          const res = await fetch(`/api/providers/${p.id}/test`, {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ model: inputs.model?.value || null }),
          });
          const data = await res.json();
          resultBox.textContent = res.ok
            ? `✓ ${data.provider}/${data.model} · ${data.latency_ms}ms\n"${(data.text || '').slice(0, 120)}"`
            : `✗ ${data.detail || 'failed'}`;
        } catch (err) {
          resultBox.textContent = `✗ ${err.message}`;
        } finally {
          e.target.disabled = false;
        }
      });

      grid.appendChild(card);
      loadModels();                     // cached — instant; fills count + select
    }
  }

  $('btn-save').addEventListener('click', saveSettings);
  $('ext-form').addEventListener('submit', (e) => { e.preventDefault(); addExt(); });
  $('btn-clear-log').addEventListener('click', () => terminal.clear());
  $('autoscroll-toggle').addEventListener('change', (e) =>
    terminal.autoScroll = e.target.checked);
  document.querySelectorAll('.filter-btn').forEach((b) =>
    b.addEventListener('click', () => {
      document.querySelectorAll('.filter-btn').forEach((x) =>
        x.setAttribute('aria-pressed', 'false'));
      b.setAttribute('aria-pressed', 'true');
      terminal.setFilter(b.dataset.filter);
    }));

  // restore persisted softphone prefs into controls
  $('dial-voice').value = phone.voice;
  $('dial-provider').value = phone.provider;
  $('dial-voice').addEventListener('change', (e) => phone.setVoice(e.target.value));
  $('dial-provider').addEventListener('change', (e) => phone.setProvider(e.target.value));

  // ── boot ────────────────────────────────────────────────────────
  activateTab(location.hash.slice(1));
  terminal.connect();
  refreshHealth(); loadSetup(); loadSettings(); loadHub(); loadExtensions();
  loadRecentCalls(); loadHistory();
  setInterval(refreshHealth, 3000);
  setInterval(loadSetup, 20000);
  setInterval(loadExtensions, 15000);
  setInterval(loadRecentCalls, 8000);
  setInterval(loadHub, 30000);
  setInterval(loadHistory, 12000);

  // pehli baar: setup adhoora ho to seedha Setup tab khol do
  const unwatchSetup = setInterval(() => {
    if (setupComplete === false && !location.hash) {
      activateTab('setup');
      clearInterval(unwatchSetup);
    }
    if (setupComplete !== null) clearInterval(unwatchSetup);
  }, 800);
})();
