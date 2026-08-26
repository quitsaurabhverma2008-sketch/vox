#!/usr/bin/env bash
# ─────────────────────────────────────────────────────────────────────
#  VOX · Remote bootstrap — ek line me install (curl | bash safe)
#
#  curl -fsSL https://raw.githubusercontent.com/quitsaurabhverma2008-sketch/vox-ai-calling-agent/main/remote-install.sh | bash
#
#  Repo ko ~/vox-ai-calling-agent me clone karke full installer chalata hai.
# ─────────────────────────────────────────────────────────────────────
set -euo pipefail

G=$'\033[1;32m'; B=$'\033[1;36m'; R=$'\033[1;31m'; N=$'\033[0m'
REPO="https://github.com/quitsaurabhverma2008-sketch/vox-ai-calling-agent.git"
DIR="${HOME:-~}/vox-ai-calling-agent"

echo "${B}VOX · AI Calling Agent — bootstrap${N}"

# git hona zaroori
if ! command -v git >/dev/null 2>&1; then
  echo "${R}git missing.${N} Pehle ye chalao:"
  echo "  apt update && apt install -y git   # (Ubuntu/Debian/Termux-proot)"
  exit 1
fi

if [ -d "$DIR/.git" ]; then
  echo "${G}✔${N} existing repo mila — updating…"
  git -C "$DIR" pull --ff-only 2>/dev/null || true
else
  echo "${B}▸ cloning${N} $REPO"
  git clone --depth 1 "$REPO" "$DIR"
fi

cd "$DIR"
echo "${B}▸ running full installer${N}"
bash install.sh

cat <<EOF

${G}═══════════════════════════════════════════════════════
 ✔ VOX installed at: $DIR

 Ab start karo:
   cd $DIR
   source venv/bin/activate
   python main.py            # web → http://localhost:8000
   python tui.py             # terminal dashboard
   python main.py --setup    # wizard
═══════════════════════════════════════════════════════${N}
