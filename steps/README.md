# Jarvis setup steps

Scripts that give any team member the same Jarvis setup as the development machine. Each phase folder has the scripts for that phase of `plan.md`. Run them in order. Every script is safe to re-run: it checks first and skips what's already done.

## What you need
- A Mac with Apple Silicon (M1 or later). 24 GB of memory or more is recommended; 36 GB+ gets the larger brain.
- About 40 GB of free disk space (mostly the AI models).
- [Homebrew](https://brew.sh) installed.
- The Silvatree company folder on your Mac, by default at `~/silvatree`.

## Phase 0: install the engines

```bash
cd ~/projects/jarvis           # wherever you cloned this repo
bash steps/phase-0/install.sh
```

What it does:
1. Checks your Mac, and picks the brain model that fits your memory (`gemma4:26b` for 36 GB+, `gemma4:12b` for 24 GB+, otherwise `qwen3.5:9b`).
2. Installs `uv` and `ffmpeg` with Homebrew if missing.
3. Installs and starts Ollama if missing.
4. Downloads the models: `bge-m3` (search) and the brain model.
5. Creates the Python 3.12 environment with the exact package versions in `uv.lock`.
6. Runs `verify.py`, which downloads the speech models (about 2 GB, first run only) and proves each engine works.

The last lines should read `SUMMARY: N pass, 0 fail`. If anything shows ✘, the line says what to do.

Options:
```bash
JARVIS_ROOT=~/Dropbox/silvatree bash steps/phase-0/install.sh   # company folder somewhere else
JARVIS_BRAIN_MODEL=gemma4:12b   bash steps/phase-0/install.sh   # choose the brain yourself
```
Your choices are saved in `.jarvis-machine.env` (per machine, not shared). Edit it any time.

Re-check later without reinstalling:
```bash
uv run python steps/phase-0/verify.py
```

## Using Jarvis (after Phase 0)

```bash
uv run jarvis index                      # build/update the search index (first run: a few minutes)
uv run jarvis preflight                  # check everything works; ends with your Mac's latency budget
uv run jarvis ask "What is the monthly platform fee?"
uv run jarvis chat                       # spoken conversation; 'open 2', 'show 1 in finder', 'quiet', 'quit'; Ctrl+C stops speech
uv run jarvis search "cooling-off"       # raw search results, no answer
uv run jarvis voicecheck                 # hear the voice; reports time to first audio and any gaps (--mute: silent)
uv run jarvis listen                     # hands-free: "Hey Jarvis" or Enter, then ask; "stop" interrupts (headphones best)
uv run jarvis serve --listen --open      # companion page with the galaxy on http://127.0.0.1:4700 (this Mac only)
uv run jarvis drill                      # prove a conversation never leaves this Mac (see steps/phase-6/wifi-off-drill.md)
uv run jarvis versions scan              # propose current vs superseded documents (read-only)
uv run jarvis eval --answers --repeat 3  # check answer quality against eval/golden.yaml
```

The version decisions (`_jarvis/versions/registry.yaml`) live in the company folder, so everyone's Jarvis treats the same documents as current. The search index lives on each Mac.

## Privacy
Everything runs on your Mac. The internet is needed only for the one-time downloads above. After that, Jarvis works with Wi-Fi off.

## Notes for maintainers
- Model names are pinned in two places that must match: `install.sh` and `verify.py` (constants at the top).
- `lxml` is pinned to 6.1.0 because 6.2.0 breaks Word-document conversion (see the comment in `pyproject.toml`).
- When you change dependencies, commit both `pyproject.toml` and `uv.lock`. Teammates install with `uv sync --frozen`.
