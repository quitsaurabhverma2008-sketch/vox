#!/usr/bin/env bash
# ─────────────────────────────────────────────────────────────
#  VOX · AI Calling Agent — one-command installer (Linux/macOS)
#  Usage:  bash install.sh
# ─────────────────────────────────────────────────────────────
set -euo pipefail

G=$'\033[1;32m'; Y=$'\033[1;33m'; R=$'\033[1;31m'; B=$'\033[1;36m'; N=$'\033[0m'
ok()   { echo "${G}✔${N} $*"; }
warn() { echo "${Y}▲${N} $*"; }
fail() { echo "${R}✗${N} $*"; }
step() { echo "\n${B}▸ $*${N}"; }

cd "$(dirname "$0")"

step "1/6  System packages"
if command -v apt-get >/dev/null 2>&1; then
  PKG="apt-get"; SUDO=""; [ "$(id -u)" -ne 0 ] && SUDO="sudo"
elif command -v dnf >/dev/null 2>&1; then PKG="dnf"; SUDO=""
elif command -v pacman >/dev/null 2>&1; then PKG="pacman"; SUDO=""
elif command -v brew >/dev/null 2>&1; then PKG="brew"; SUDO=""
else PKG=""; warn "No known package manager — install python3/node/ffmpeg manually if missing."; fi

have() { command -v "$1" >/dev/null 2>&1; }

# Python 3.10+ — DISTRO wala hi (Termux/proot leak reject karo)
PY=""
PY_CANDIDATES="/usr/bin/python3.13 /usr/bin/python3.12 /usr/bin/python3.11 /usr/bin/python3.10 /usr/bin/python3 python3.13 python3.12 python3.11 python3.10 python3"
for c in $PY_CANDIDATES; do
  have "$c" || continue
  exe="$(command -v "$c")"
  case "$exe" in *com.termux*) continue ;; esac          # Termux binary? skip
  "$c" -c 'import sys; sys.exit(0 if sys.version_info>=(3,10) else 1)' 2>/dev/null || continue
  PY="$c"; break
done
if [ -z "$PY" ]; then
  step "Python ≥3.10 missing — installing"
  case "$PKG" in
    apt-get) $SUDO apt-get update -y && $SUDO apt-get install -y python3 python3-venv python3-pip ;;
    dnf)     $SUDO dnf install -y python3 ;;
    pacman)  $SUDO pacman -Sy --noconfirm python ;;
    brew)    brew install python@3.12 ;;
    *)       fail "Install Python ≥3.10 from https://python.org and re-run."; exit 1 ;;
  esac
  PY=/usr/bin/python3
fi
ok "Python: $($PY --version) ($(command -v "$PY"))"

# Node ≥18 (WhatsApp sidecar)
if ! have node || ! node -e 'process.exit(process.versions.node.split(".")[0]>=18?0:1)' 2>/dev/null; then
  step "Node.js ≥18 missing — installing"
  case "$PKG" in
    apt-get) curl -fsSL https://deb.nodesource.com/setup_20.x | $SUDO bash - && $SUDO apt-get install -y nodejs npm ;;
    dnf)     curl -fsSL https://rpm.nodesource.com/setup_20.x | $SUDO bash - && $SUDO dnf install -y nodejs npm ;;
    pacman)  $SUDO pacman -Sy --noconfirm nodejs npm ;;
    brew)    brew install node@20 ;;
    *)       fail "Install Node ≥18 from https://nodejs.org and re-run."; exit 1 ;;
  esac
fi
have npm || { case "$PKG" in apt-get) $SUDO apt-get install -y npm ;; esac; }
ok "Node: $(node --version)"

# ffmpeg (voice-note conversion)
if ! have ffmpeg; then
  step "ffmpeg missing — installing"
  case "$PKG" in
    apt-get) $SUDO apt-get update -y && $SUDO apt-get install -y ffmpeg ;;
    dnf)     $SUDO dnf install -y ffmpeg ;;
    pacman)  $SUDO pacman -Sy --noconfirm ffmpeg ;;
    brew)    brew install ffmpeg ;;
    *)       warn "No ffmpeg — WhatsApp voice notes will be text-only until you install it." ;;
  esac
fi
have ffmpeg && ok "ffmpeg: $(ffmpeg -version | head -1 | cut -d' ' -f3)"

step "2/6  Python virtual environment"
# purana venv agar Termux python se bana tha → naya banao
if [ -e venv/bin/python ] && readlink -f venv/bin/python 2>/dev/null | grep -q com.termux; then
  warn "venv Termux-python se bana tha — recreating with distro python"
  rm -rf venv
fi
if [ ! -d venv ]; then "$PY" -m venv venv; ok "venv created"; else ok "venv exists"; fi
# shellcheck disable=SC1091
source venv/bin/activate
ok "venv python: $(python --version) ($(command -v python | head -1))"

step "3/6  Python dependencies (~150 MB first run)"
echo "${Y}  ⏳ Download live chal raha hai — % aur speed niche…${N}"
pip install --upgrade pip -q
# sirf prebuilt wheels — proot/ARM me source-compile kabhi mat karo
pip install --only-binary=:all: --prefer-binary \
    -r requirements.txt --progress-bar on
ok "Python packages installed"

step "4/6  WhatsApp sidecar dependencies (npm)"
( cd whatsapp/sidecar
  if [ ! -d node_modules ]; then
    echo "${Y}  ⏳ npm packages aa rahe hain…${N}"
    npm install --no-audit --no-fund --allow-git=all \
      && ok "sidecar deps installed" \
      || warn "npm install failed — run: cd whatsapp/sidecar && npm i --allow-git=all"
  else ok "sidecar deps exist"; fi )

step "5/6  Ollama (optional, local LLM)"
if have ollama; then
  ok "Ollama present: $(ollama --version 2>/dev/null || echo '?')"
else
  warn "Ollama not found. Install later with:"
  echo "     curl -fsSL https://ollama.com/install.sh | sh && ollama pull llama3:8b"
  echo "     (Groq free-tier key bhi chalega — dashboard Model Hub me daal do)"
fi

step "6/6  Done ✔"
echo
echo "${G}╔══════════════════════════════════════════════════╗${N}"
echo "${G}║  VOX installed!  Ab chalane ke 2 tarike:         ║${N}"
echo "${G}║                                                  ║${N}"
echo "${G}║  Web UI :${N} source venv/bin/activate && python main.py"
echo "${G}║           → http://localhost:8000                ║${N}"
echo "${G}║  TUI    :${N} python tui.py   (terminal dashboard)"
echo "${G}║  Setup  :${N} python main.py --setup  (guided wizard)"
echo "${G}╚══════════════════════════════════════════════════╝${N}"
