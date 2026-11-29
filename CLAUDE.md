# Jarvis: working notes for Claude Code

Local voice assistant over a company folder (default `~/silvatree`). Plan, decisions and per-phase build notes: `plan.md`.

## Definition of done
A change is done only when **`uv run jarvis preflight` passes** (`SUMMARY: N pass, 0 fail`). Paste its last two lines (LATENCY BUDGET and SUMMARY) when reporting. For answer-quality changes, also run `uv run jarvis eval --answers --repeat 3` and report the per-round numbers. A single run is noise.

## Rules
- **Nothing leaves the machine:** no new runtime network calls. Anything that needs the internet belongs in `steps/` (install time) and must show up in `jarvis drill`'s list. `jarvis drill` must stay `PASS`.
- **Test quietly:** use `--mute` for anything that speaks. Never play audio through the user's speakers, and never open the microphone, unless asked.
- **Never edit the user's company files.** `_jarvis/` inside the folder is Jarvis's own (cards, versions, captures); everything else is read-only. File moves go through `jarvis versions apply` (dry-run first, manifest + undo). Never move files inside a git repo (e.g. `silvatree-docs`).
- **Measure, don't assume:** when changing retrieval, prompts, chunking or voice timing, compare before and after on the golden set or `voicecheck`. Remove changes that make things worse (see "Tried and removed" in `plan.md`).
- **Golden set changes need a reason:** if Jarvis was right and `eval/golden.yaml` was stale, correct the question and note why in the file's header.
- `~/projects/silvatree` is a separate codebase: not indexed, not touched.

## Commands
`uv run jarvis index | summarize | ask | chat | listen | serve | search | versions scan/accept/apply/undo | eval | voicecheck | preflight | drill` · tests: `uv run pytest -q`
