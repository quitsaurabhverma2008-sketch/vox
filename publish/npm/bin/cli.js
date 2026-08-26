#!/usr/bin/env node
/**
 * vox-agent — one-command launcher for the VOX AI Calling Agent.
 *
 *   npm install -g vox-agent
 *   vox-agent            ← first run: bootstraps venv + deps (~2 min)
 *                          then starts server → http://localhost:8000
 *
 * The npm tarball ships the full Python source under app/, so no git
 * clone is needed. Bootstrap happens once and is cached by version.
 */
'use strict';

const { execSync, spawn } = require('child_process');
const fs = require('fs');
const path = require('path');
const os = require('os');

const APP_SRC = path.join(__dirname, '..', 'app');
const TARGET = path.join(os.homedir(), '.vox-agent');
const MARKER = path.join(TARGET, '.installed');

function log(msg) { console.log(`\x1b[1;36m▸\x1b[0m ${msg}`); }
function ok(msg) { console.log(`\x1b[1;32m✔\x1b[0m ${msg}`); }
function die(msg) { console.error(`\x1b[1;31m✗ ${msg}\x1b[0m`); process.exit(1); }

function sh(cmd, opts = {}) {
  return execSync(cmd, { stdio: 'inherit', ...opts });
}

function findPython() {
  const candidates = [
    '/usr/bin/python3.13', '/usr/bin/python3.12', '/usr/bin/python3.11',
    '/usr/bin/python3.10', '/usr/bin/python3', 'python3.13', 'python3.12',
    'python3.11', 'python3.10', 'python3', 'python',
  ];
  for (const c of candidates) {
    let p = '';
    try { p = execSync(`command -v ${c} || true`, { shell: '/bin/bash' }).toString().trim(); } catch {}
    if (!p) continue;
    if (p.includes('com.termux')) continue;          // Termux leak guard
    try {
      const v = execSync(`${c} --version`).toString();
      const m = v.match(/Python (\d+)\.(\d+)/);
      if (m && +m[1] >= 3 && +m[2] >= 10) return c;
    } catch { /* next */ }
  }
  die('Python ≥3.10 not found — https://python.org se install karo.');
}

function main() {
  console.log('\x1b[1;35m╔══════════════════════════════════════╗' +
              '\n║  VOX · AI Calling Agent  v' +
              require('../package.json').version.padEnd(11) + '║' +
              '\n╚══════════════════════════════════════╝\x1b[0m');

  // 1 ── python
  const py = findPython();
  ok(`python: ${execSync(`${py} --version`).toString().trim()}`);

  // 2 ── copy/update app source
  if (!fs.existsSync(APP_SRC)) {
    die('package corrupt: app/ missing. Reinstall: npm i -g vox-agent');
  }
  fs.mkdirSync(TARGET, { recursive: true });
  log(`syncing source → ${TARGET}`);
  fs.cpSync(APP_SRC, TARGET, { recursive: true, force: true });

  // 3 ── venv + deps (skip if already installed & requirements unchanged)
  const reqHash = require('crypto')
    .createHash('sha1')
    .update(fs.readFileSync(path.join(TARGET, 'requirements.txt')))
    .digest('hex').slice(0, 8);

  const venvBin = process.platform === 'win32'
    ? path.join(TARGET, 'venv', 'Scripts') : path.join(TARGET, 'venv', 'bin');
  const pip = path.join(venvBin, process.platform === 'win32' ? 'pip.exe' : 'pip');

  if (!fs.existsSync(pip)) {
    log('creating virtual environment…');
    sh(`${py} -m venv "${path.join(TARGET, 'venv')}"`);
  }
  if (fs.readFileSync(MARKER || '/nonexistent', 'utf8').trim() !== reqHash
      || !fs.existsSync(MARKER)) {
    console.log('\x1b[1;33m  ⏳ Download live chal raha hai — % aur speed niche…\x1b[0m');
    sh(`"${pip}" install --upgrade pip -q`);
    sh(`"${pip}" install --only-binary=:all: --prefer-binary -r "${path.join(TARGET, 'requirements.txt')}" --progress-bar on`);
    fs.writeFileSync(MARKER, reqHash);
    ok('dependencies ready');
  } else {
    ok('dependencies cached');
  }

  // 4 ── whatsapp sidecar (optional)
  const sidecarModules = path.join(TARGET, 'whatsapp', 'sidecar', 'node_modules');
  if (process.platform !== 'win32') {
    try { execSync('node --version', { stdio: 'ignore' });
      if (!fs.existsSync(sidecar_modules)) {
        log('whatsapp sidecar deps (npm)…');
        sh('npm install --no-audit --no-fund --allow-git=all',
           { cwd: path.join(TARGET, 'whatsapp', 'sidecar') });
      }
      ok('sidecar ready');
    } catch {
      console.log('\x1b[1;33m▲ Node missing — WhatsApp channel off (baaki sab chalega)\x1b[0m');
    }
  }

  // 5 ── launch
  const pyExe = path.join(venvBin, process.platform === 'win32' ? 'python.exe' : 'python');
  ok('starting VOX → http://localhost:8000\n');
  const child = spawn(pyExe, ['main.py'], {
    cwd: TARGET, stdio: 'inherit',
    env: { ...process.env },
  });
  child.on('exit', (c) => process.exit(c ?? 0));
}

main();
