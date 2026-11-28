#!/usr/bin/env bash
# Jarvis · Phase 0 · install everything Jarvis needs on an Apple Silicon Mac.
#
# Safe to re-run: every step checks first and skips what is already done.
# Run from anywhere:   bash steps/phase-0/install.sh
#
# Options (environment variables):
#   JARVIS_BRAIN_MODEL=gemma4:12b   override the RAM-based model choice
#   JARVIS_ROOT=~/path/to/silvatree  the company folder Jarvis will search (default ~/silvatree)
#   SKIP_VERIFY=1                    don't run verify.py at the end
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
EMBED_MODEL="bge-m3"

bold() { printf '\n\033[1m== %s\033[0m\n' "$*"; }
ok()   { printf '  \033[32m✔\033[0m %s\n' "$*"; }
warn() { printf '  \033[33m!\033[0m %s\n' "$*"; }
die()  { printf '  \033[31m✘ %s\033[0m\n' "$*"; exit 1; }

# ------------------------------------------------------------------ 1. machine
bold "1/6 Checking this Mac"
[[ "$(uname -s)" == "Darwin" && "$(uname -m)" == "arm64" ]] || die "Jarvis needs an Apple Silicon Mac (M1 or later)."
RAM_GB=$(( $(sysctl -n hw.memsize) / 1024 / 1024 / 1024 ))
ok "$(sysctl -n machdep.cpu.brand_string), ${RAM_GB} GB RAM, macOS $(sw_vers -productVersion)"

FREE_GB=$(df -g "$HOME" | awk 'NR==2 {print $4}')
(( FREE_GB >= 40 )) || die "Need about 40 GB free disk for models; only ${FREE_GB} GB free."
ok "${FREE_GB} GB free disk"

# Brain size by memory (plan.md section 2). Override with JARVIS_BRAIN_MODEL.
if [[ -z "${JARVIS_BRAIN_MODEL:-}" ]]; then
  if   (( RAM_GB >= 36 )); then JARVIS_BRAIN_MODEL="gemma4:26b"
  elif (( RAM_GB >= 24 )); then JARVIS_BRAIN_MODEL="gemma4:12b"
  else                          JARVIS_BRAIN_MODEL="qwen3.5:9b"
  fi
fi
ok "Brain model for this machine: ${JARVIS_BRAIN_MODEL}"

# ------------------------------------------------------------------ 2. Homebrew tools
bold "2/6 System tools (Homebrew)"
command -v brew >/dev/null || die "Homebrew is missing. Install it from https://brew.sh, then re-run this script."
for pkg in uv ffmpeg; do
  if command -v "$pkg" >/dev/null; then ok "$pkg already installed"
  else brew install "$pkg" && ok "$pkg installed"; fi
done

# ------------------------------------------------------------------ 3. Ollama
bold "3/6 Ollama (the brain)"
if ! command -v ollama >/dev/null; then
  brew install --cask ollama && ok "Ollama installed"
else
  ok "Ollama already installed ($(ollama --version 2>/dev/null | awk '{print $NF}'))"
fi
if ! curl -s --max-time 2 http://localhost:11434/api/version >/dev/null; then
  open -a Ollama 2>/dev/null || (ollama serve >/dev/null 2>&1 &)
  for _ in $(seq 1 30); do curl -s --max-time 1 http://localhost:11434/api/version >/dev/null && break; sleep 1; done
fi
curl -s --max-time 2 http://localhost:11434/api/version >/dev/null || die "Ollama did not start. Open the Ollama app, then re-run."
ok "Ollama server answering on localhost:11434"

# ------------------------------------------------------------------ 4. models
bold "4/6 Models (one-time download, ~20 GB for the large brain)"
for model in "$EMBED_MODEL" "$JARVIS_BRAIN_MODEL"; do
  if ollama list | awk 'NR>1 {print $1}' | grep -qx -e "$model" -e "${model}:latest"; then
    ok "$model already pulled"
  else
    ollama pull "$model" && ok "$model pulled"
  fi
done

# ------------------------------------------------------------------ 5. Python environment
bold "5/6 Python 3.12 environment (uv)"
cd "$REPO_DIR"
uv python install 3.12 >/dev/null 2>&1 && ok "Python 3.12 available"
uv sync --frozen 2>&1 | tail -1
ok "Dependencies installed exactly as pinned in uv.lock"

# Per-machine settings for Jarvis to read (not committed; machines differ).
cat > "$REPO_DIR/.jarvis-machine.env" <<EOF
# Written by steps/phase-0/install.sh on $(date '+%Y-%m-%d %H:%M'). Safe to edit.
JARVIS_BRAIN_MODEL=${JARVIS_BRAIN_MODEL}
JARVIS_ROOT=${JARVIS_ROOT:-$HOME/silvatree}
EOF
ok "Machine settings written to .jarvis-machine.env"

if [[ ! -d "${JARVIS_ROOT:-$HOME/silvatree}" ]]; then
  warn "Company folder ${JARVIS_ROOT:-$HOME/silvatree} not found. Set JARVIS_ROOT in .jarvis-machine.env."
fi

# ------------------------------------------------------------------ 6. verify (also downloads speech models)
bold "6/6 Verify (first run downloads the speech models, ~2 GB)"
if [[ "${SKIP_VERIFY:-0}" == "1" ]]; then
  warn "Skipped (SKIP_VERIFY=1). Run later: uv run python steps/phase-0/verify.py"
else
  JARVIS_ROOT="${JARVIS_ROOT:-$HOME/silvatree}" uv run python steps/phase-0/verify.py
fi

printf '\n\033[1mPhase 0 complete.\033[0m macOS will ask for microphone access the first time Jarvis listens: allow it for your terminal.\n'
