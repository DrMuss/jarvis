# Jarvis: a local voice assistant for ~/silvatree

A Python voice assistant that searches and answers questions from the files in `~/silvatree`. Everything runs on this Mac: Ollama for the model, local speech-to-text, and local text-to-speech. Nothing leaves the machine.

> Sources: `Run-Jarvis-Fully-Local-Prompt-Pack.pdf` (the "PDF") and `tools.md`. Where they disagree, or where neither fits this folder, the reasoning for the choice is under **Decisions**.

---

## 1. What we are working with

### The machine
| Item | Value | Why it matters |
|---|---|---|
| Chip / RAM | Apple M4 **Max**, 48 GB | M4 Max memory bandwidth is roughly 2× a base M4 Pro, so the PDF's "laptops are slow" warning applies less here. A 26B-class model is realistic. |
| Ollama | 0.40.19, models: `gemma4:12b`, `qwen3.5:9b` | Already installed. |
| System Python | 3.15.1 | **Too new** for MLX, onnxruntime and audio wheels. We pin **3.12** with `uv`. |
| uv, ffmpeg, Homebrew | installed | Nothing else is needed at the system level. |

### The folder
**This is the biggest finding, and it changes the plan.** Both source documents assume a folder of Markdown notes (`tools.md` says "2,700 Markdown files"; the PDF says "a folder of markdown notes"). `~/silvatree` is something else: a 3.4 GB business archive with about 52,700 files.

| Type | Count (excl. `node_modules`) | Plan |
|---|---|---|
| `.docx` | 561 | **Index** (board notes, legal, plans) |
| `.pdf` | 391 | **Index** (with OCR later for scans) |
| `.md` | 472 (mostly `silvatree-docs/`, `PlanningExercise/`) | **Index** |
| `.xlsx` / `.csv` | 58 / 21 | **Index**, one sheet at a time, as tables |
| `.pptx` | 32 | **Index** |
| `.html` / `.txt` | 166 / 13 | **Index** |
| `.png .jpg .ai .eps .svg` | ~3,400 | **Filename and path only** (searchable by name, no content) |
| `.js .ts .json .map` in `node_modules` | ~40,000 | **Exclude** (it is library code) |

So the file-search core matters much more than anything else. The PDF's "keyword overlap over 700-character excerpts of `.md` files" would miss about 70% of the useful content.

### ⚠️ Access model: everything in the folder is fair game
**Decision:** Jarvis searches **everything** under the root folder. To keep a file away from Jarvis, move it out of the folder.

**Action for you:** `~/silvatree/_SECURITY-DO-NOT-SHARE/` (credentials, `.pem` keys, 2FA codes, password files) is currently *inside* the folder. Under this rule it would be indexed, so **move it out of `~/silvatree` before the first index run.**

**Safety net (kept anyway):** a small built-in deny-list for credential-shaped files (`*.pem`, `*.key`, `*.p12`, `.env*`, names containing `password`/`pwds`/`credentials`/`2fa`). This is not an access policy; it only stops a stray secret from ever being spoken aloud. Each run prints what it skipped, so nothing is hidden silently. Preflight fails if the `_SECURITY-DO-NOT-SHARE` folder is found under the root.

The archive also holds personal and financial data (`BankStatements/`, `MemberAndCustomerData/`, `ShareholderAgreements/`). It will be indexed locally. This is the main reason the **cloud brain switch is off by default** (section 7, Phase 7).

### ⚠️ Versions and duplicates: the second big finding
Many documents exist in several versions and copies:
- **Conflicting versions.** The v7.1 fee schedule (`knowledgebase/.../fee_schedule_v7.1.md`) says the platform fee is **£30/month** and the Headroom floor is **SILVA 1,200**. The **v7.3 corrected** draft (`_source/company/legal/fees/…v7.3…CORRECTED.docx`, 3 July 2026) says **£20** and **SILVA 600**.
- **Duplicate copies.** `PlanningExercise/Silvatree Planning Exercise/Knowledgebase/` is a near-copy of `silvatree-docs/knowledgebase/`, and the T&Cs exist as Word files in three places.
- **Reference documents about other organisations.** The BBX and Bartercard rules sit next to Silvatree's own rules, and their frontmatter says *never apply these to Silvatree*.

A plain search engine would blend these into a confident, wrong answer. Section 6a covers how the plan handles it.

---

## 2. Decisions: PDF vs tools.md vs recommendation

| Area | PDF says | tools.md says | **Recommendation** | Why |
|---|---|---|---|---|
| **App shape** | Browser app: `server.py` + 3D galaxy viewer + browser mic | (none) | **Python-native core** (`jarvis` CLI + voice loop in the terminal). An optional small web page comes later. | You asked for Python. Native mic and speaker access in Python is simpler and more reliable than browser WAV encoding. A 3D galaxy of 50k mixed files is decoration, not search. |
| **Python** | "Python 3", stdlib only | 3.12 via `uv` | **3.12 via `uv`** in `~/projects/jarvis` | 3.15 has no MLX or onnx wheels. Stdlib-only rules out real document parsing. |
| **File parsing** | `.md` only | `python-frontmatter` | **`markitdown`** (docx, pptx, xlsx, pdf, html → Markdown) **plus `python-frontmatter`** for the knowledgebase `.md` files. Add **`ocrmac`** (Apple Vision OCR) later for scanned PDFs. | The folder is mostly Office files and PDFs. tools.md was right about frontmatter, though: the knowledgebase notes carry `authority`, `era`, `applies_to`, `precedence` and `last_reviewed`, which are exactly what Jarvis needs to rank and label sources (section 6a). |
| **Search** | Keyword overlap, top 6 | LanceDB + bge-m3 vectors | **Hybrid search in LanceDB**: vector (bge-m3) + full-text BM25, merged with reciprocal-rank fusion. Optional reranker later. | Business questions mix exact terms ("Zignuts invoice", "VAT Q2") with fuzzy ones ("what did we agree with investors about dilution"). Hybrid search handles both. Note: bge-m3 *through Ollama* returns only dense vectors. The "keyword" half comes from LanceDB's full-text index, not from the embedding model as tools.md implies. |
| **Vector DB** | (none) | LanceDB (alt: Chroma) | **LanceDB** | Embedded, no server, built-in full-text and hybrid search, handles 100k+ chunks easily. |
| **Embeddings** | (none) | bge-m3 (alt: nomic-embed-text) | **`bge-m3`** via Ollama | 8K context, strong on mixed business text. If retrieval quality disappoints, benchmark `qwen3-embedding` as an option. |
| **Brain (LLM)** | `qwen3.5:9b` (16 GB tier) | `gemma4:27b` | **`gemma4:26b`** (mixture-of-experts, about 4B active parameters) as primary. Keep `gemma4:12b` as fallback and `qwen3.5:9b` for speed. | **`gemma4:27b` does not exist on Ollama**; the real tags are 12b / 26b / 31b. The 26B MoE gives near-26B answers at near-4B speed, which suits voice. About 18 GB, which fits next to everything else. Confirm the tag at ollama.com/library/gemma4/tags before pulling. |
| **Thinking off** | `reasoning_effort: "none"` on `/v1` | (none) | Use the native `ollama` Python client with **`think=False`**. Keep a thin adapter so an OpenAI-style endpoint can be swapped in. | Same lesson as the PDF ("a local brain can think itself to death"), applied through the native API. |
| **Ears (STT)** | `mlx-whisper` large-v3-turbo + whisper-small for wake word | **`parakeet-mlx`** (alt: mlx-whisper) | **`parakeet-mlx`** (parakeet-tdt-0.6b-v2) for commands. Keep `mlx-whisper` turbo as a config fallback. | Parakeet is faster and very accurate for English. Fall back to Whisper if names and jargon (e.g. "Silvatree", "Zignuts") transcribe badly. A **custom vocabulary / hotword prompt** test is part of Phase 4. |
| **Wake word** | Run whisper-small on *every* utterance and check for "Jarvis" | (none) | **`openWakeWord`** with its pre-trained **`hey_jarvis`** model, plus push-to-talk | Transcribing every sound you make wastes compute and is fragile. openWakeWord is a tiny always-on detector built for exactly this, and it ships a "hey jarvis" model. |
| **End-of-speech detection** | Loudness threshold, `SILENCE_MS=700`, `FINISH_MS=900` | (none) | **Silero VAD** (onnx) for speech detection. **Keep the PDF's two constants** for end-of-speech and the finish window. | A real voice detector is far more robust than a loudness threshold. The PDF's finish-window idea is good and stays. |
| **Voice (TTS)** | VoiceStudio app (port 3900) + CSM-1B cloned voice | **`mlx-audio` + Kokoro-82M** (alt: piper) | **Kokoro-82M via `mlx-audio`, in-process.** Voice cloning is an optional later phase (mlx-audio can also run CSM). | No extra desktop app or port, about 0.4 GB, fast, Apache-licensed. Cloning is nice but not needed to search files. |
| **Speech playback law** | ~170-char sentence-packed chunks, prefetch the next chunk while one plays | (none) | **Keep exactly** | Good, hard-won advice: fluency beats first-word speed. |
| **UI / show the source** | 3D galaxy flies to the note | Obsidian + Local REST API | **Terminal (`rich`)** shows answer + cited files. "Open it" runs macOS `open` / `open -R` (reveal in Finder). Optional local web page in Phase 7. | Obsidian only opens Markdown, and most of these files are docx and pdf. `open` launches Word or Preview for the actual file. |
| **Web search** | Cloud only | `ddgs` + `trafilatura` | **Out of scope** | Not needed to search your files, and it breaks the fully-local promise. Can be added later as an explicit, spoken "search the web" route. |
| **Agent framework** | (none) | `pydantic-ai` | **None.** Plain functions plus a small route table. | The flow is a fixed pipeline (hear → retrieve → answer → speak). A framework adds weight without adding value. `pydantic` stays for config and record schemas. |
| **Cloud brain switch** | Prompt 06, "switch to Claude" | (none) | **Optional, Phase 7, off by default** | Retrieved chunks from bank statements or contracts would be sent to the cloud. If added, it needs an explicit spoken confirmation each session and must never send deny-listed content. |
| **Preflight / receipts / mute** | Prompts 07 & 08 | (none) | **Keep** (adapted to the Python app) | Best part of the PDF: real end-to-end checks, a latency budget, a network drill, and "never claim an action without a receipt". |

---

## 3. Architecture

```
            ┌───────────────────── voice loop (jarvis listen) ─────────────────────┐
 mic ──► sounddevice 16 kHz ──► openWakeWord "hey jarvis" ──► Silero VAD (SILENCE_MS / FINISH_MS)
                                     │  (or push-to-talk key)                 │
                                     ▼                                        ▼
                               "Yes?" chime                         parakeet-mlx ──► text
                                                                              │
                     ┌────────────────────────────────────────────────────────┘
                     ▼
               router  ── voice routes ("stop", "open it", "remember that…", "reindex") ─► handlers
                     │
                     ▼
     retrieval: LanceDB hybrid (bge-m3 vectors + BM25 FTS) → RRF → top-k chunks (+ filters)
                     │
                     ▼
     brain: Ollama gemma4:26b, think=False, stable system prompt FIRST, chunks + question LAST, streamed
                     │
                     ▼
     sentence chunker (~170 chars) ─► Kokoro (mlx-audio) ─► prefetch next chunk ─► speakers
                     │
                     └──► terminal: answer + numbered sources [1] path · page/sheet

 indexer (jarvis index): walk ~/silvatree → deny-list → markitdown/ocr → chunk → embed → LanceDB
                         incremental by (path, mtime, size, sha256); optional watchdog for live updates
```

---

## 4. Project layout

```
~/projects/jarvis/
├── plan.md
├── pyproject.toml          # uv-managed, python = "==3.12.*", deps pinned
├── config.toml             # all tunables (models, paths, thresholds); never served anywhere
├── jarvis/
│   ├── __main__.py         # CLI: index | ask | search | listen | preflight | drill
│   ├── config.py           # pydantic settings loaded from config.toml
│   ├── ingest/
│   │   ├── walker.py       # walk + include/exclude rules + deny-list
│   │   ├── parsers.py      # markitdown wrapper, per-type handling, OCR hook
│   │   └── chunker.py      # heading/page/sheet-aware chunking with overlap
│   ├── index/
│   │   ├── store.py        # LanceDB schema, upsert/delete, FTS index
│   │   └── embed.py        # Ollama bge-m3 batching
│   ├── search/
│   │   └── retrieve.py     # hybrid search + RRF + filters (folder, type, date)
│   ├── brain/
│   │   ├── llm.py          # adapter: ollama (think=False) | openai-style | (optional) anthropic
│   │   └── persona.py      # ONE stable system-prompt block (< 300 words)
│   ├── voice/
│   │   ├── audio_io.py     # sounddevice in/out, the ONE play() function (mute check lives here)
│   │   ├── wake.py         # openWakeWord hey_jarvis
│   │   ├── vad.py          # Silero VAD + SILENCE_MS / FINISH_MS logic
│   │   ├── stt.py          # parakeet-mlx (fallback mlx-whisper), loaded + warmed once
│   │   └── tts.py          # Kokoro via mlx-audio, chunker, prefetch, disk cache
│   ├── routes.py           # voice/text routes checked BEFORE the brain
│   └── actions.py          # open file, reveal in Finder, remember-that captures (return receipts)
├── scripts/
│   ├── preflight.py
│   └── drill.py
├── eval/
│   └── golden.yaml         # 15 golden questions + 1 control (run with `jarvis eval`)
└── tests/                  # unit tests for walker, chunker, retrieve ranking, chunk splitter
# Index, TTS cache and logs live in ~/Library/Application Support/jarvis/<root-id>/ (section 6b)
```

---

## 5. Configuration (`config.toml`, initial values)

```toml
[paths]
root = "~/silvatree"                 # any folder works; run `jarvis --root <folder>` for another
# Derived per root (see section 6b), not set by hand:
#   captures  = <root>/_jarvis/captures/        (travels with the folder)
#   index     = ~/Library/Application Support/jarvis/<root-id>/   (local to this machine)

[index]
include_ext = [".md",".txt",".docx",".pdf",".pptx",".xlsx",".csv",".html"]
name_only_ext = [".png",".jpg",".jpeg",".svg",".ai",".eps"]
chunk_tokens = 800
chunk_overlap = 120
max_file_mb = 50

[brain]
provider = "ollama"
model = "gemma4:26b"          # fallback: gemma4:12b, fast: qwen3.5:9b
think = false
num_ctx = 16384
keep_alive = "-1"            # keep pinned in memory
max_tokens = 600

[embed]
model = "bge-m3"

[search]
top_k = 8
hybrid = true

[hearing]
stt = "parakeet"              # or "whisper"
parakeet_model = "mlx-community/parakeet-tdt-0.6b-v2"
whisper_model = "mlx-community/whisper-large-v3-turbo"
wake_model = "hey_jarvis"
wake_threshold = 0.5
silence_ms = 700
finish_ms = 900
min_utterance_ms = 300

[voice]
engine = "kokoro"
model = "mlx-community/Kokoro-82M-bf16"
voice = "bm_george"           # a British male Kokoro voice, to suit the butler persona
chunk_chars = 170
mute = false
```

Pin every model and package version once things work (the PDF's "latest is how Jarvis breaks on a Tuesday" rule).

---

## 6. Indexing rules

**Credential safety net (never indexed, listed in the run report):**
- Files matching `*.pem`, `*.key`, `*.p12`, `*credentials*`, `*password*`, `*pwds*`, `*2fa*`, `.env*`, `*.backup`

**Not content (always skipped):** `node_modules/`, `.git/`, `__MACOSX/`, `.DS_Store`, `*.map`, `*.lock`, and `_jarvis/` internals other than `captures/`.

**Backups and archives (skipped):** `silvatree-backups/`, `_tidy-archive-*/`, `*.zip` (archives are not unpacked). Their content should already exist in the live files. Configurable if that turns out to be wrong.

**Per chunk we store:** `path`, `rel_path`, top folder, file type, `mtime`, page/slide/sheet number, heading trail, text, vector, file hash.

**Incremental:** re-parse only files whose `(mtime, size)` changed and whose hash differs. Delete chunks for files that disappeared. `jarvis index --watch` (watchdog) keeps the index live.

### 6a. Versions, duplicates and authority
1. **Exact duplicates** (same content hash) are stored once, with every path recorded. Answers cite one path and mention "also in N other places" when you ask.
2. **Per-chunk metadata** comes from frontmatter where it exists (`authority`, `era`, `applies_to`, `precedence`, `last_reviewed`). Otherwise it is inferred: version numbers in filenames (`v7.1`, `v7.3`, `_CORRECTED`, `(2)`), file modified date, and folder (`_archive_original/` = archived).
3. **Labelled context.** Every chunk the model sees is prefixed with a label such as `[Silvatree · T&Cs v7.1 · reviewed 2026-05-27]` or `[BBX · reference only · not Silvatree]`. This is how a small model avoids applying BBX rules to Silvatree.
4. **Conflict rule in the persona:** when sources disagree, say so, give both, and name the newer one. Never average or blend figures.
5. **Ranking:** newer and canonical versions get a modest boost. Archived ones are demoted, not hidden, so "what did the old version say?" still works.

### 6b. Where things live: one folder, many folders, many people
**Decision (yours, and I agree):** "remember that" notes are saved **inside the folder being searched**, under `<root>/_jarvis/captures/`. Each folder carries its own memory. Point Jarvis at another folder and it has its own captures, and if the folder moves or is shared, the notes go with it.

**The one change I'd make:** the **search index does not live inside the folder.** It goes in `~/Library/Application Support/jarvis/<root-id>/`. The index is a rebuildable cache, it is large and binary, and if the folder is ever synced (Dropbox, OneDrive, Google Drive, SharePoint) the sync tool would fight with LanceDB's files and corrupt them.

```
~/silvatree/                        ← shared knowledge (may be synced)
└── _jarvis/
    ├── jarvis.toml                 ← folder settings: exclusions, persona name, captures on/off
    ├── SOURCE-OF-TRUTH.md          ← generated: canonical doc per subject (6d)
    ├── library/                    ← one Markdown card per document (6d)
    ├── versions/                   ← proposal, registry, manifests (6c)
    └── captures/
        └── 2026-11-28-1432-adam-finish-window-900ms.md
~/Library/Application Support/jarvis/<root-id>/   ← this machine only
    ├── lancedb/                    ← index (rebuildable)
    ├── personal-notes/             ← "note to self" captures (never shared)
    └── logs/
```

**Does a team change the decision?** It confirms it, and adds four rules:

| Concern in a team | Rule |
|---|---|
| Two people capture at the same moment | **One file per note**, and the name includes timestamp + author (`2026-11-28-1432-adam-…md`). Nobody ever appends to a shared file, so sync never has to merge. |
| "Who said that?" | Frontmatter on every capture: `author`, `created`, `machine`, `source: voice`. Jarvis answers "Adam noted on 28 Nov that…" rather than stating it as fact. |
| Personal vs team memory | **"Remember that…"** → shared `captures/`. **"Note to self…"** → `personal-notes/` on this machine only. Both are searchable by you; only the first is seen by teammates. |
| Everyone's index stays current | Each person's Jarvis builds its **own local index** from its own synced copy. The file watcher picks up teammates' captures when sync delivers them. No shared server, so nothing leaves anyone's machine. |
| Settings drift | Folder-level `_jarvis/jarvis.toml` (exclusions, persona) travels with the folder, so the team shares one behaviour. Machine-level config (models, voice, mic) stays personal, because laptops differ. |
| Editing or deleting others' notes | Jarvis never edits or deletes a capture it did not create on this machine. "Forget that" only removes your own. |

What a team would *not* get from this design is a single shared index or a central server. That is deliberate: it would break the "nothing leaves my machine" promise, and with ~1,700 documents each laptop can index the folder in minutes anyway.

### 6c. Version curation: one canonical source of truth, history kept
**Goal:** for every document that exists in several versions, decide the **canonical latest**, keep every older version (nothing is deleted), and record **what changed** between versions, so "what did the old terms say?" still has an answer.

**What the first scan found** (read-only, 28 Nov 2026, 1,715 documents):
- **313 groups of byte-identical copies**, i.e. **423 redundant files**.
- **About 310 filename families** sharing a name once version tokens are stripped (`v7.1`, `(2)`, `_CORRECTED`, `Smooth`, dates). Filename matching alone is noisy: invoices and template files group together falsely, so detection must also compare **content**.
- The T&Cs show every kind of relationship that needs telling apart:

| Relationship | Example | Treatment |
|---|---|---|
| **Exact copy** | `Legal-and-Terms/TermsUK.docx` ≡ `IanJonesACE/Terms/TermsUK.docx` | Keep one canonical; the others become copies |
| **Format pair** (same doc, two formats) | `_source/…/terms-and-conditions.docx` → `company/…/terms-and-conditions.md` | Not a version. Link them; the `.md` is derived from the `.docx` |
| **Snapshot of a whole tree** | `PlanningExercise/…/Knowledgebase/` vs `silvatree-docs/knowledgebase/` | One canonical tree; the other is marked as a dated snapshot |
| **True version chain** | Fee Schedule v7.1 → v7.3 draft → v7.3 CORRECTED (+ Corrections Log) | Latest = canonical; earlier versions are superseded, with change summaries |
| **Variant, not version** | `TermsUK` / `TermsCanada` / `TermsAustralia`; T&Cs vs **Network Edition** | **Never** supersede one another. Each is canonical for its own jurisdiction or edition |
| **Reference from another organisation** | BBX / Bartercard rules | Never part of a Silvatree chain |

**Detection pipeline** (`jarvis versions scan`, read-only), reusing the Phase 1 index:
1. **Exact duplicates:** content hash (already done at index time).
2. **Candidate families:** normalised filename **and** content similarity (MinHash over the text plus document-level embedding similarity above a threshold). Content must agree, so invoices with similar names do not get grouped.
3. **Variant guard:** jurisdiction or edition tokens (`UK`, `CA`, `Canada`, `Australia`, `Network Edition`, `Standby`) and different organisation (`era`/`applies_to` frontmatter) split a family into separate variants.
4. **Ordering inside a chain:** explicit version number → `CORRECTED`/`final` markers → document date inside the text → `.docx` core properties (modified, revision) → file modified time. Each signal is recorded, so the choice can be explained.
5. **What changed:** for each adjacent pair in a chain, a text diff is summarised by the local model into a short **change note** (e.g. "Platform fee £30 → £20; Volume Rebate removed; Headroom floor 1,200 → 600"). Where a corrections log already exists (as for v7.3), it is linked and preferred over the model's summary.
6. **Confidence:** each family gets `high` / `medium` / `low`. Low-confidence families are never acted on automatically.

**Output: a proposal for you to review, not changes.** `<root>/_jarvis/versions/proposal.md` (easy to read) plus `proposal.yaml` (editable). Per family: members, proposed canonical, why, confidence, change notes, and an `action: accept | override:<path> | variant | skip` line for you to edit.

**Two levels of applying it. I recommend doing them in this order:**
1. **Registry only (zero risk, done first).** Accepted decisions are written to `<root>/_jarvis/versions/registry.yaml` (canonical, superseded-by, variant-of, copy-of, change notes). **No file moves.** Jarvis immediately ranks canonical files first and labels the rest `[superseded by X on date]`. Old versions stay searchable for history questions. This alone fixes the answer-quality problem.
2. **Physical restructure (optional, opt-in per family).** `jarvis versions apply --dry-run` shows every move first. On confirm:
   - Superseded files move into a `_superseded/` folder **next to the canonical file** (so they keep their context), with a `HISTORY.md` there listing each version, its date and its change note.
   - Exact copies outside the canonical location are moved to `_superseded/` as well. They are **not deleted**.
   - The canonical file keeps its **existing name and location**, so links, shortcuts and habits don't break.
   - Every run writes a manifest (`_jarvis/versions/manifests/<timestamp>.json`), and `jarvis versions undo <timestamp>` reverses it exactly.
   - Pre-checks: a recent Time Machine backup exists (warn if not), and no file is open in Word.

**Rules that protect your files:**
- **Never delete.** Move only, always with a manifest and undo.
- **`silvatree-docs/` is a git repository** with its own source-of-truth convention (`00_source_of_truth/`, `_archive_original/`, `_source/`). Jarvis respects it: inside a git repo it only *proposes*. Moves are done as `git mv` on a new branch for you to review, never on the working copy directly.
- **Low confidence → no action.** Variants are never superseded. BBX/Bartercard material is never merged into Silvatree chains.
- **Team folders:** curation is run by **one person** and the result syncs to everyone. The registry lives in the folder, so every teammate's Jarvis picks up the same canonical choices. File moves are detected by content hash, so teammates' indexes update without re-embedding.

**How it feeds the rest of the plan:** the registry outranks the filename and date heuristics in 6a. The persona's conflict rule becomes: "lead with the canonical version; mention the older one only when asked or when the difference matters to the question." The golden questions gain checks that the canonical answer leads and that history questions still find old versions.

### 6d. The library: one Markdown "card" per document
**Decision:** every document gets a Markdown card in `<root>/_jarvis/library/`, mirroring the folder structure (`Legal-and-Terms/TermsUK.docx` → `_jarvis/library/Legal-and-Terms/TermsUK.docx.md`). Jarvis searches the cards; the original file is what it cites and opens.

**Why, honestly:** the speed gain is smaller than it looks. Even without cards, a Word file or PDF is parsed **once** at index time, never at question time, and the model only ever reads the top few chunks, never whole files. What the cards really buy:
1. **Re-indexing becomes cheap.** Changing the embedding model, chunk size or search settings re-reads the cards, without re-parsing 1,700 Office files or re-running OCR (hours become minutes).
2. **Better search.** Each card carries a model-written **summary and keywords**. Jarvis searches summaries first to find the right *documents*, then chunks within them. This is the biggest accuracy win, especially for spoken questions that don't use the document's exact wording.
3. **You can see and fix what Jarvis "knows".** If an answer is wrong you can open the card and check whether the conversion garbled a table, then correct the frontmatter.
4. **Team reuse.** The cards live in the folder, so one person generates them overnight and every teammate's Jarvis reuses them instead of re-summarising.
5. **Other tools get them for free.** Open `_jarvis/library/` in Obsidian and the `related` wikilinks produce a graph of your documents (the PDF's "galaxy", with no extra code), and `grep` or Claude can read them too.

**A card:**
```markdown
---
jarvis_card: 1
source: Legal-and-Terms/TermsUK.docx          # the real file: cited and opened
source_sha256: 9f2c…                          # card is regenerated when this changes
source_type: docx
title: Silvatree Terms and Conditions (UK)
doc_date: 2024-03-11                          # from text or file properties
organisation: silvatree                       # silvatree | bbx | bartercard | hmrc | other
status: superseded                            # canonical | superseded | variant | copy | reference
superseded_by: "[[silvatree-docs/_source/company/legal/terms-and-conditions/terms-and-conditions.docx]]"
variant_of: null
copies: ["[[IanJonesACE/Terms/TermsUK.docx]]"]
related:                                      # top matches by content + explicit references
  - "[[silvatree-docs/knowledgebase/00_source_of_truth/silvatree/terms_and_conditions_v7.1.md]]"
  - "[[Legal-and-Terms/Trade Rules and Regulations.docx]]"
summary: >
  Earlier UK member terms: fees, trading rules, termination. Superseded by the v7.x T&Cs.
keywords: [terms, UK, membership, termination, fees]
generated: {at: 2026-11-29T02:14:00Z, parser: markitdown 0.x, model: gemma4:26b}
---
<!-- GENERATED BY JARVIS. Do not edit below; edit the source document instead. -->
# Silvatree Terms and Conditions (UK)
…full converted text, with <!-- page 3 --> / <!-- sheet: Fees --> markers…
```

**Rules:**
- **Source files are never changed.** Cards are derived and always regenerable. Frontmatter fields you edit by hand (`status`, `related`, `summary`) are preserved across regenerations. The body is overwritten.
- **Existing Markdown is not duplicated: it *is* the card.** `silvatree-docs/` already follows this approach (see 6e). When a document already has a Markdown twin, Jarvis searches the twin, reads its own frontmatter, and treats the Word/PDF as the linked original. Jarvis-only fields (`related`, `copies`, `status`) are kept in the registry, not written into your files. Jarvis never edits your own `.md` files directly (they sit in a git repo); it proposes changes on a branch.
- **One frontmatter vocabulary.** Cards use the same fields `silvatree-docs` already uses (`title`, `description`, `tags`, `source_doc`, `authority`, `era`, `applies_to`, `last_reviewed`, `precedence`, `notes`) plus Jarvis's additions (`source_sha256`, `status`, `superseded_by`, `variant_of`, `copies`, `related`). That way a card can later be promoted into `silvatree-docs` unchanged.
- **Exact copies share one card**, listed under `copies`.
- **Images and design files** (`.png`, `.ai`, `.eps`) are searchable by name and folder ("find the Belle logo") but get **no card**, to keep about 3,400 near-empty files out of the library. Image description by a local vision model is a later option.
- **Stale cards are detected** by hash. `jarvis index` regenerates only what changed and removes cards whose source has gone.
- **Cost:** conversion is fast (minutes). Summaries need one local-model call per document, about 1,700 calls, so the first run is an **overnight job**, incremental after that. Summaries can be switched off for a quick first run.

**Making the source of truth obvious**, in three places:
1. **On disk:** the current file stays where it is, under its own name. Older versions sit in a `_superseded/` folder **next to it**, with a `HISTORY.md` saying what each one said and what changed. In any folder, the file that is *not* in `_superseded/` is the current one.
2. **In the library:** each card's `status` and `superseded_by` fields.
3. **One index page:** a generated `<root>/_jarvis/SOURCE-OF-TRUTH.md` listing the canonical document for each subject (Terms & Conditions, Fee Schedule, Standby Terms, Introducer Agreement…), with its version, date and a link to its history. Jarvis regenerates it after every curation run, and it is a page you or a teammate can open to see "what is current" at a glance.

### 6e. What already exists: `silvatree-docs` is the model to follow
`~/silvatree/silvatree-docs/` (a git repo) already implements most of this for the core legal and company documents:
- **Markdown is the source of truth**, with rich frontmatter. The Word/PDF "blobs" sit in `_source/` at the mirrored path. Version history lives in git and `CHANGELOG.md`, not in filenames.
- **23 of 32** current `_source/*.docx` files already have their Markdown twin. Example: `company/legal/fees/fee-schedule.md` is **already v7.3**, with `authority: silvatree_canonical`, `precedence: 1` and a note saying it supersedes v7.1. (It has uncommitted edits.)

**What this means for the plan:**
1. **Inside `silvatree-docs`**, Jarvis follows the repo's own convention rather than layering on a second one. The `.md` is the card, the `_source/` blob is the original, and git history provides the "what did older versions say" answers (Jarvis can read `git log` and earlier revisions).
2. **The library cards (6d) are for everything *outside* the repo**: about 1,400 documents in `Legal-and-Terms/`, `IanJonesACE/`, `Memoranda/`, `Investors/` and elsewhere, which have no Markdown yet.
3. **Gaps the scan will report as proposals** (as a branch in the repo for you to review, never direct edits):
   - **9 blobs with no Markdown twin**, e.g. the Capacity Consultant Introducer Agreement (Final / MARKED_UP / Commercial Agents Review) and the v7.3 corrections log.
   - **Stale knowledgebase notes:** `knowledgebase/00_source_of_truth/silvatree/fee_schedule_v7.1.md` and several `canonical_facts/*.md` still quote v7.1 figures (£30, SILVA 1,200), while `company/legal/fees/fee-schedule.md` is v7.3.
   - **Filenames with versions in them** (`…v7.3_Smooth_CORRECTED.docx`), against the repo's own "no versions in filenames" rule.
4. **Copies outside the repo** (e.g. `Legal-and-Terms/Terms And Conditions.docx`, `IanJonesACE/Terms/`, `PlanningExercise/…`) are checked against the repo. If they match an older revision, they are marked `superseded` and point to the repo document as canonical.
5. **Longer term (your call):** important documents found outside the repo could be **promoted into `silvatree-docs`** (Markdown + `_source/` blob), making the repo the single source of truth for everything that matters. The library cards are already in the right format for that.

**Expected first-run cost:** about 1,700 documents → roughly 30–60k chunks. Embedding with bge-m3 on an M4 Max should take tens of minutes. We will measure the real time in Phase 1 rather than guess.

---

## 7. Build phases

Each phase ends with a check you can run yourself. A phase is not done until its check passes. From Phase 5 on, "done" means `preflight` passes.

### Phase 0: Environment and models
- `uv init`, pin Python 3.12, and add the deps: `markitdown[all]`, `lancedb`, `pyarrow`, `ollama`, `pydantic`, `rich`, `typer`, `watchdog`, `sounddevice`, `numpy`, `openwakeword`, `onnxruntime`, `parakeet-mlx`, `mlx-whisper`, `mlx-audio`.
- `ollama pull bge-m3`, then `ollama pull gemma4:26b` (verify the tag first).
- **Check:** a script prints each model's version, then: one Ollama chat reply with `think=False` (non-empty), one embedding of length 1024, Parakeet transcribing a test WAV, and Kokoro writing a test WAV.

### Phase 1: Library and index (`jarvis index`)
- Walker with deny-list → markitdown conversion → **library cards** in `_jarvis/library/` (6d) → chunker → bge-m3 embeddings → LanceDB (chunk table + document-summary table) → FTS index. Incremental by source hash.
- Two passes: `jarvis index` (convert + embed, fast) and `jarvis index --enrich` (summaries, keywords, related links; overnight first time).
- A report at the end: files seen, indexed, skipped (by reason), failed (with path), chunks, and time taken.
- **Check:** `jarvis index` completes. A second run finishes in seconds with no changes. Zero credential-pattern files in the index. Duplicate groups are reported (the PlanningExercise/knowledgebase copy should show up). Frontmatter metadata is present on knowledgebase chunks.

**Phase 1 build notes (28 Nov 2026):**
- `uv run jarvis index [--subdir X]`, `jarvis status` and `jarvis search "…"` are implemented. The index lives in `~/Library/Application Support/jarvis/<root-id>/` (SQLite state + LanceDB chunks with a full-text index); cards go in `<root>/_jarvis/library/`.
- **Parsers:** markitdown (docx/pptx/xlsx/html/csv), pdfminer per page (`<!-- page N -->` markers, so answers can cite pages), macOS `textutil` for legacy `.doc`/`.rtf`, and python-frontmatter for `.md`. Scanned PDFs are flagged `needs_ocr`.
- **Titles** come from frontmatter for Markdown and from the **filename** for everything else (first headings proved misleading, e.g. "1. How the fees work").
- **Markdown twins** (`silvatree-docs/_source/*.docx` ↔ `*.md`): the `.md` is indexed and the blob is recorded as its original, with no duplicate chunks.
- **Credential net, narrowed after false positives:** "credential"/"secret"/"token" in a name count only for data-style files (`.csv`/`.json`/`.txt`/`.env`…), so `ian_jones/credentials.md` and a "secret reserve" blog are indexed. Tested against `_SECURITY-DO-NOT-SHARE`, it blocks 7 of 13 files. `rootkey.csv` is now caught, but `awsclicmd`, `GooglePlayAccount` and others are not. **The folder must be moved; the net is not a substitute.**
- **Re-processing** is triggered by a content-hash change, a primary-path change or a `PARSER_VERSION` bump. Unchanged runs take under a second.
- **Baseline retrieval** (raw hybrid search, no tuning): 11/15 golden questions hit@5 within `silvatree-docs`; searches take about 0.03 s. Misses are clause-level look-ups in long T&Cs and cross-organisation comparisons, which is Phase 2 territory.

**Full index of ~/silvatree (29 Nov 2026, after `_SECURITY-DO-NOT-SHARE` was moved out):** 4,972 files → 1,709 text documents + 2,889 name-only. 580 exact-duplicate groups (848 redundant copies). 14,746 chunks. 996 library cards (15 MB in the folder); index 231 MB on this Mac. 1 failure (`Data/SilvatreePayments.xlsx`: a workbook with no sheet names). 13 scanned PDFs need OCR (incorporation certificates, HMRC letters, accounts). The credential net caught two `.env` files.
Golden retrieval over the whole folder: **10/16 hit@5** (11/15 within `silvatree-docs` alone). Noise from older copies (e.g. `Silvatree_TCs_v6.7_FINAL.docx`, `faq_v7.1 (3).md`) now competes with canonical sources, which is the problem Phase 1b solves. Two "misses" are equivalent sources (the Introducer Agreement PDF instead of its .docx; the headroom rules found in the T&Cs rather than the canonical note), so the eval should accept same-document-other-format matches.

### Phase 1b: Version curation (section 6c)
- `jarvis versions scan` → `proposal.md` / `proposal.yaml`. You review and edit the actions.
- `jarvis versions accept` → writes `registry.yaml` (no file moves). Retrieval starts using it.
- Optional, later, per family: `jarvis versions apply --dry-run`, then apply, with a manifest and `undo`.
- **Check:** the scan reports exact-copy groups and version chains. The fee schedule chain is ordered v7.1 → v7.3 draft → v7.3 CORRECTED, linked to its corrections log. `TermsUK`/`TermsCanada`/`TermsAustralia` are classed as **variants**, not versions. A dry run on one family followed by apply and undo leaves the folder byte-identical to where it started.

**Phase 1b build notes (29 Nov 2026):**
- Commands: `jarvis versions scan [--notes|--all-notes]`, `jarvis versions accept`, `jarvis versions apply <family> [--yes]`, `jarvis versions undo <manifest>`, and `jarvis eval`.
- **First scan:** 88 families (42 version chains, 46 near-copy groups); confidence 51 high, 35 medium, 2 low. The scan takes about 5 s; change notes for the 14 key-document version pairs take about 30 s and are cached.
- **Rules learned from the real folder:**
  - Invoices, statements and receipts, and names that differ only in month or number, are a **series, not versions** (AWS bills, bank statements and generated invoices were being chained).
  - Generic names (`README`, `CHANGELOG`) never pair.
  - `silvatree-docs` Markdown is the source of truth even without `authority` frontmatter, per the repo's own README.
  - Authority markers choose the canonical, but older versions are ordered by **version and date only** (a stale "canonical" v7.1 copy had outranked the newer v7.3 draft).
  - A lower explicit version number is always superseded, even when the text is near-identical.
  - The `_source` blob behind a canonical Markdown file is its **original**, not superseded.
  - **Identical copies of the canonical are copies, never moved**, so snapshot trees like `PlanningExercise/` stay intact.
- **Change notes** are checked against the files. The fee schedule v7.1 → v7.3 notes correctly list £30 → £20 and Band A £1,200 → £600, plus "Lifetime Status" and the TAE renaming. Pairs with little shared wording are labelled "Largely rewritten" rather than "no changes".
- **Where `_superseded/` goes (refinement of 6c):** next to the canonical file, **unless the canonical is inside a git repo** (most key documents live in `silvatree-docs`). Then older files outside the repo get a `_superseded/` folder next to themselves, with a `HISTORY.md` pointing to the canonical. Files inside a git repo are never moved; Jarvis prints `git mv` suggestions.
- **Retrieval uses the registry:** canonical ×1.3, superseded ×0.55, near-copy ×0.45, at most 3 results per family. Golden retrieval went from **10/16 → 14/16** hit@5, with equivalent sources (same document in another format, a copy, or the current version) counted as hits. Remaining misses: *cooling-off* (question wording vs clause wording) and the *Bartercard credit line* comparison, both for Phase 2.
- **Status:** the 51 high-confidence families are accepted into the registry (ranking only). 37 medium/low families await your review in `~/silvatree/_jarvis/versions/proposal.md`. **No files have been moved.**

### Phase 2: Search and answer by text (`jarvis search`, `jarvis ask`)
- `search` shows the ranked chunks (to judge retrieval on its own). `ask` returns a short answer with numbered citations.
- Persona block: under 300 words, stable, placed first. Retrieved chunks and the question go last (so the KV cache can reuse the prefix). If the files do not cover the question, Jarvis says so plainly and never invents a source.
- Filters you can say: "in the legal folder", "from 2025", "spreadsheets only".
- Follow-ups use a short conversation history. "Open it" or "open number two" runs `open <path>` and returns a receipt.
- **Check:** `jarvis eval` runs **`eval/golden.yaml`** (15 questions on SPRs, fees, T&Cs, BBX, Bartercard and the Introducer Agreement, plus one control question that must be refused). It scores retrieval (expected file in the top 5) and answers (required facts present, forbidden ones absent). Targets: retrieval at least 13/15, answers at least 12/15, the control question refused, and **platform-fee-current must pass**. Also print seconds per answer. Re-run after every retrieval or prompt change.

**Phase 2 build notes (29 Nov 2026):**
- `uv run jarvis ask "…"` and `uv run jarvis chat` (follow-ups; `open 2`, `open it`, `show 1 in finder`, each with a receipt). Typical answer: plan 0.4 s + search 0.2 s + think 2–3 s ≈ **3 s** to a complete text answer, streamed as it is written.
- **Pipeline:** rule-based filters ("in the Legal-and-Terms folder", "spreadsheets only") → the local brain plans 1–3 searches in document vocabulary (and resolves follow-ups) → hybrid search per query, fused on real scores → version-aware labels → short notes read whole, clause references followed ("Clause 50.4") → persona (245 words, stable first) + sources + question.
- **Source labels the brain sees:** `OFFICIAL source of truth`, `LATEST VERSION of this document`, `SUPERSEDED by …`, `WRITTEN FROM AN OUT-OF-DATE SOURCE` (frontmatter `source:` names a superseded document), `REFERENCE: BBX rules, not Silvatree's`, plus version and date.
- **Safety:** credential-shaped values are redacted before the brain sees any source. Two SilvaPay setup documents contain a sandbox API key and a sandbox login; they are redacted in answers and left untouched on disk.
- **Bugs found on the way, each with a test or an eval that now catches it:** frontmatter with wiki-links silently dropped (33 notes lost their metadata); headings invisible to keyword search; sources cut at 1,800 characters (Bartercard rule 22.1 sat past the cut); multi-query fusion discarding relevance scores (one rank step separated "top in both lists" from "found once"); ranking boosts worth ~9 positions; `keep_alive="-1"` rejected by Ollama; a rescan wiping reviewed decisions.
- **Tried and removed** because the golden set got worse: reordering sources official-first, and forcing one official source into every result set (blended-cash and bbx-guarantee fell from 3/3 to 0/3).
- **Evaluation:** `jarvis eval` (retrieval) and `jarvis eval --answers --repeat 3` (a local judge that quotes evidence; core facts must all be present, details are scored separately).
  - Retrieval: **15/16** hit@5.
  - Answers: **14/17 core-correct in each of 3 rounds** (always right 14, sometimes 0, never 3). Includes the control question (refuses, no leak) and the current platform fee (£20, v7.3) every time.
  - The golden set was corrected twice where Jarvis was right and the expectation was stale (v7.3 SPR mechanism, the current equity-based Introducer Agreement). Each change is noted in its header.
- **Known weaknesses (honest list):**
  1. **Stale knowledgebase notes win on their own topic.** `canonical_facts/spr_mechanism.md` (v7.1, three-stage) beats `fee-schedule.md` (v7.3, two-stage). **Fix: update the 8 notes written from `fee_schedule_v7.1.md` to v7.3.** Jarvis can draft these as a branch in `silvatree-docs`; this belongs with the planned knowledgebase reconciliation.
  2. **Comparison follow-ups about fees** ("…compared to BBX?") can ground on sales or partner documents with older or partner-specific figures. Direct questions are reliable.
  3. **The Bartercard credit-line rule** is retrieved for the Bartercard half of the question but not reliably used. The answer says the documents don't state it; at least it doesn't invent it.
  4. **Two different introducer agreements:** Jarvis names the one it uses (Capacity Consultant) but doesn't reliably mention the other (the equity-based Introducing Partner agreement).

### Phase 3: Voice out
- Kokoro in-process, loaded and warmed at start. Sentence-packed ~170-character chunks with the next one prefetched (no mid-sentence gaps). Disk cache for repeated lines. A single `play()` function enforces `mute`.
- Streaming: start TTS on the first full sentence chunk while the LLM keeps generating.
- **Check:** speak a 10-word and an 80-word answer, print time to first audio, and confirm no gap between chunks.

**Phase 3 build notes (29 Nov 2026):**
- `jarvis ask` and `jarvis chat` speak by default (`--no-voice` to turn it off; `--mute` synthesises and times everything but plays nothing, for testing). In chat, "quiet" / "speak up" toggle the voice and **Ctrl+C stops Jarvis mid-sentence** (until Phase 4 gives him ears). `jarvis voicecheck` runs the Phase 3 check.
- **Pipeline:** streamed tokens → `StreamPacker` (complete citations stripped, sentences cut as they finish, never split) → `Speaker.say` → synth thread (Kokoro `bm_george`, British English, disk cache) running ahead of playback → the one `play()`, which enforces mute.
- **Speech text:** SILVA → "Silva", v7.3 → "version 7 point 3", T&Cs → "terms and conditions", emails read as "at … dot …", citations and markdown removed. £ amounts, percentages, clause numbers and acronyms (TAE, SPR, BBX, HMRC) were already right in Kokoro.
- **First chunk: deviation from the PDF, measured.** The PDF says to wait for a full ~170-character chunk. Measured on 4 real questions: full chunk first → first audio **3.76 s** median; first whole sentence (≥40 chars) → **1.06 s**; **0 gaps either way**, because the brain finishes writing long before the first sentence has been spoken. Default: first whole sentence. Sentences are still never split, and the gap counter stays in every `voicecheck`, so a slower Mac that develops gaps will show it.
- **Voice check (muted, real timings):** 10-word line → first audio 0.6 s (0.05 s cached); 80-word line → 4 chunks, 31 s of speech, **no gaps**; real question → speaking about 1 s after asking.
- **Not built (from the PDF), on purpose:** the keep-warm timer (Kokoro lives in-process and stays loaded); VoiceStudio/voice cloning (Phase 7); the browser-voice fallback (there is no browser).

### Phase 4: Voice in (`jarvis listen`)
- Always-on `hey_jarvis` wake word. Push-to-talk key as backup. Silero VAD with `SILENCE_MS` / `FINISH_MS` finish window. Parakeet transcription.
- Status line: `listening → heard: "…" → searching → thinking → speaking`.
- Barge-in: saying the wake word or "stop" during speech cuts playback immediately. Raise the detection threshold while speaking. Headphones are recommended; this is documented if the speakers trigger it.
- Audio without the wake word is discarded and never logged.
- Jargon test: say "Silvatree", "Zignuts", "Dins", "EWOR". If Parakeet misses them, switch the config to Whisper with an initial prompt and compare.
- **Check:** a spoken test script: a mid-sentence pause (finish window), one sentence with no wake word (must be ignored), and measured seconds from end of speech to transcript.

**Phase 4 build notes (29 Nov 2026):**
- `uv run jarvis listen`: say **"Hey Jarvis"** then your question, or press **Enter** (push-to-talk). While he speaks, **"stop"/"wait"/"hold on"**, "Hey Jarvis" or Enter interrupt him. After each answer there's a **6 s follow-up window** with no wake word needed. Voice commands: "quiet", "speak up", "open number two", "show it in Finder", "never mind". `--file x.wav` feeds a recording instead of the microphone (how it is tested); `JARVIS_DEBUG_EARS=1` traces every ears event.
- **Ears pipeline:** 80 ms frames → openWakeWord `hey_jarvis` + Silero VAD (both bundled, CPU, tiny) → capture with 240 ms pre-roll → `SILENCE_MS`=700 then `FINISH_MS`=900 (PDF values, named constants at the top of `voice/ears.py`) → Whisper starts transcribing at the 700 ms pause and is used only if no more speech follows.
- **STT: changed from Parakeet to Whisper large-v3-turbo + a vocabulary hint, measured.** On 20 synthetic questions full of company terms, Parakeet heard "Silvertree" every time and missed Zignuts, Bartercard, T&Cs and SEIS. Whisper with the hint got nearly all of them, at 0.25 s vs 0.08 s. A small correction list fixes the rest ("silver purchase request" → "Silva …"), and a leading "Hey Jarvis" is stripped from transcripts.
- **Tested without a human:** Kokoro voices other than Jarvis's stand in for the user (openWakeWord scores 0.99–1.00 on "Hey Jarvis" for every voice tried, 0.00 without it). Covered:
  - wake word + question (2 voices)
  - no wake word → **no events, nothing transcribed**
  - mid-sentence pause → one question (2 voices)
  - "Hey Jarvis" alone → "Yes, sir?" → question
  - "stop" while speaking → barge-in; his own long sentences → no barge-in
  - follow-up inside the window → heard; after it closes → ignored
  - a full 68 s conversation through `jarvis listen --file` (question, stop, follow-up, ignored sentence)
- **Bugs found by those tests:**
  - The wake word fires before "…vis" ends, so its tail was captured as a question. Now a burst under 600 ms right after waking is ignored, while continuous speech is kept (an earlier 300 ms blanket guard cut off "What is…").
  - Errors in background work were silent; they are now always printed.
  - SQLite refused use from the worker thread; the connection is now shared for reads.
- **Measured (muted, real time):** transcript **1.68 s** after you stop talking (1.6 s of that is the deliberate finish window); first spoken word **2.6–4.2 s** after you stop; **0 gaps**.
- **Speakers vs headphones:** designed for speakers. While he speaks, the wake threshold rises (0.85), "Hey Jarvis" in his own sentence is ignored, and only short utterances are checked for "stop". Headphones remove the problem entirely; `listen` prints this tip when the output is the built-in speakers.
- **Privacy note on the follow-up window:** for 6 s after each answer, speech is accepted without the wake word, so a remark to a colleague in that window will be taken as a question. Set `FOLLOW_UP_MS = 0` in `voice/listen.py` to require the wake word every time.
- **To tune after a day of real use (PDF advice), separately:** `SILENCE_MS` (how you pause) and `FINISH_MS` (how you think). Lowering `FINISH_MS` to ~500 would cut ~0.4 s from every turn if you rarely pause mid-sentence.
- **Not yet tested:** the live microphone. macOS will ask for microphone permission the first time `jarvis listen` runs.

### Phase 5: Preflight and latency budget (`jarvis preflight`)
Adapted from PDF Prompt 07. Real calls only, no mocks:
- Ollama is up, configured models are present (print the pull command if not).
- Index exists with more than 0 chunks, and the **deny-list audit finds 0 forbidden paths**.
- `ask` returns an answer with at least one citation, and the time is recorded.
- TTS returns real audio. **Loop test:** TTS a known sentence, transcribe it, and expect matching words.
- Mute really is silent.
- Final lines: `LATENCY BUDGET: hear X s · retrieve Y s · think Z s · first audio W s · total` and `N pass, N fail, N warn`. Exit non-zero on any failure.

**Phase 5 build notes (29 Nov 2026):**
- `uv run jarvis preflight` (or `--quick` for brain, index and safety only): **18 checks**, real calls, exit 1 on any FAIL; the report is saved to `last-preflight.json`.
  - **Brain and index:** Ollama and models present (prints the `ollama pull` command if not); index exists and **is current** (walks the folder and reports new or changed files); search finds the T&Cs; a real answer is cited and states the current £20 fee, never £30 as current; the persona is within budget.
  - **Safety:** no forbidden folder inside the root; no credential-pattern files indexed; **every passage mentioning passwords or keys is redacted** before the brain sees it (22 of 22); registry paths still exist and every family has a canonical; the brain endpoint is localhost.
  - **Voice and ears:** real audio rendered; **mute law** (a muted speaker never opens the device); **the loop** (Jarvis's voice → Whisper → the same words, 100%); wake word fires on "Hey Jarvis" (1.00) and not on a plain sentence (0.00); the answer streams into the voice with first-word time and gap count; mic and speakers present; voice and ears models cached for offline use; disk space.
- **Result on this Mac:** `LATENCY BUDGET: wait for you to finish 1.6s · hear 0.23s (during the wait; adds 0.00s) · plan+search+first sentence+voice 1.01s · = first word 2.6s after you stop talking` · `SUMMARY: 18 pass, 0 fail, 0 warn` (identical on two consecutive runs).
- **The budget is honest about overlap:** transcription starts at the 700 ms pause, so it runs inside the 900 ms finish window and adds nothing. The first transcription after loading takes ~1.2 s (one-off compile), so preflight measures a warm pass. The biggest remaining cost is the deliberate 1.6 s wait for you to finish; `FINISH_MS` is the lever.
- **It fails when it should** (`tests/test_preflight.py`): empty index → FAIL with exit 1; a `_SECURITY-DO-NOT-SHARE` folder inside the root → FAIL; brain pointed at a remote host → FAIL.
- **"Done means preflight passed"** is written into `CLAUDE.md` for future sessions, together with test-quietly, never-edit-company-files and measure-don't-assume.

### Phase 5b: Companion page with the galaxy (added 29 Nov 2026, at your request)
- `uv run jarvis serve` → **http://127.0.0.1:4700** (`--listen` also runs the voice loop and the page shows it live; `--open` opens the browser; `--mute` keeps everything silent). Standard library only: no web framework.
- **Galaxy** (PDF Prompt 01, adapted): one star per unique document (1,257), coloured by top-level folder (`silvatree-docs` split by section), superseded versions dimmed, links to the 3 nearest documents in meaning (≥0.80) and gold links between versions. Black space, CSS starfield, slow idle rotation. Clicking a star flies the camera to it, lights its neighbours and opens a panel (title, path, version status, excerpt, related, the current version if superseded, **Open** / **Show in Finder** with receipts). "Find a document…" and a folder legend highlight clusters.
- **Question bar:** typed questions stream the answer with numbered, labelled sources. **The answer proves itself:** the camera flies to the top cited source, or lights the cluster when it drew on four or more. With `--listen`, spoken turns appear too (status pill: say "Hey Jarvis" / thinking / speaking / follow-up), sharing one history with typed questions.
- **Versions page** (`/versions`): every family with members, versions, dates, confidence and change notes, plus a decision menu (accept / override / skip / review). It saves to `proposal.yaml` and rebuilds the registry immediately; no files are moved.
- **Speech stays in Python:** the page never plays audio. "speak" sends typed answers to Jarvis's voice; `?mute=1` disables it for that tab.
- **Security:** bound to 127.0.0.1; foreign `Host` → 403 (DNS-rebinding guard); POSTs must carry the page's own `Origin` → otherwise 403; static files only from `jarvis/web/static` (traversal → 404); never the company folder or config; **Open only accepts paths in the index**; strict Content-Security-Policy (`'self'` only, no inline scripts); every filename and excerpt is HTML-escaped; excerpts redacted like answers. Covered by `tests/test_server.py`.
- **Offline:** 3d-force-graph **1.80.1** (bundles three.js) is vendored in `jarvis/web/static/vendor/` with source URL and sha256 in `VERSIONS.txt`. A browser check confirmed every resource the page loaded came from `127.0.0.1:4701`. Preflight gained "Companion page loads nothing from the internet" (**19 checks**).
- **Fixes found while looking at it in Chrome:** Markdown files without a frontmatter `title:` now take their title from the filename (first headings were "SILVATREE EXCHANGE LTD", "Definitions and Interpretations"); excerpts skip provenance comments and use the first passages with real text (0 of 1,257 empty).
- Answer eval re-run after the title change: **15/17 core-correct in each of 3 rounds** (up from 14; always right 15, never 2).

### Phase 6: Proof that nothing leaves the machine (`jarvis drill`)
Adapted from PDF Prompt 08: run a full turn (STT → search → LLM → TTS) while recording every outbound socket (wrap `socket.create_connection` and check `lsof -i -p <pid>`). The drill passes only if every host is local. It also prints the honest list of features that would need the internet (currently: none; model downloads happen only at install time; set `HF_HUB_OFFLINE=1` at runtime).
- **Check:** run it with Wi-Fi off; it must still answer.

**Phase 6 build notes (29 Nov 2026):**
- **Offline by default:** `jarvis/__init__.py` sets `HF_HUB_OFFLINE=1` / `TRANSFORMERS_OFFLINE=1` and turns telemetry off for every `jarvis` command. Install and verify don't import the package, so they can still download; `JARVIS_ALLOW_DOWNLOADS=1` is the escape hatch. Preflight passes 19/19 with this on.
- **The watcher (`jarvis/netwatch.py`)** has two layers: Python's socket connect and DNS calls are wrapped (logging host, port and the line of code), and `lsof` is sampled every 0.2 s for Jarvis's process **and the Ollama server** (a separate app), so connections made outside Python are seen too.
- **`uv run jarvis drill`** watches one spoken turn (synthetic voice → wake word → finish window → Whisper → plan → search → brain → muted voice) and one typed turn through the page server. Result: **40 s watched, 343 connection observations (python 5, lsof:jarvis 95, lsof:ollama 243), every one to 127.0.0.1. DRILL: PASS · outside hosts: 0.**
- **Self-test instead of "go cloud":** there is no cloud brain to switch on, so the drill proves the watcher can see an outside connection by attempting 192.0.2.1:9 (TEST-NET-1, reserved, never routed; no data can leave). Both layers caught it. If the self-test ever misses, the drill fails.
- **The honest list, read from the code:** URLs plus commands that use the internet without a URL in the code (`brew install`, `ollama pull`, `uv sync`, `from_pretrained`, `JARVIS_ALLOW_DOWNLOADS`). Every item is install-time (`steps/phase-0`) or the escape hatch. At runtime: nothing. The page's Content-Security-Policy allows only `'self'`.
- **Preflight gained** "A watched answer stays on this machine" (a light drill around one answer, checking offline mode): **20 checks**.
- **Wi-Fi-off script:** `steps/phase-6/wifi-off-drill.md` (four steps, and what you should see and hear).
- **Outside Jarvis's control:** the Ollama app checks for its own updates. No connection was observed during the drill, but its auto-update setting lives in the Ollama menu-bar app.

### Phase 6b: Jarvis panel on the page (added 29 Nov 2026, at your request)
- Click **Jarvis** (top left) to open the panel. The header **badge** shows the live brain and voice, and flashes only when one actually changes (PDF Prompt 06).
- **Brain shelf:** every local Ollama chat model (embedding models excluded) with parameters, size, context, quantisation and whether it's in memory. **Use** switches immediately: the new brain is pre-loaded (status "one moment…"), the old one is freed from memory, and you get a receipt with the load time. It lasts until restart unless "make it this Mac's default" is ticked (writes `.jarvis-machine.env`). Answers in progress are never interrupted by a swap.
  - Measured: → `qwen3.5:9b` loaded in 1.9 s and answered correctly (£20, noting older £30 sources) in plainer English; → back to `gemma4:26b` in 3.8 s; only one brain in memory at a time.
- **Voice:** 27 English Kokoro voices (British/American, female/male), each speaking its own accent; **Preview** speaks through the Python voice (refused when started with `--mute`); optional default (`JARVIS_VOICE`).
- **Ears and memory:** Whisper model, wake word, whether the voice loop is on, search model, index size.
- **Health:** the last preflight (counts and latency budget) and the last Wi-Fi drill (PASS/FAIL).
- **Spoken:** in `jarvis listen` (and `serve --listen`), "which brain are you using?" and "switch to the fast / big / gemma 12 brain" (says "One moment, sir." while loading, then the receipt).
- **No cloud brain** on the shelf, deliberately: everything stays on this Mac. Adding one is Phase 7 item 6, behind explicit confirmation.
- **Latency note:** first word measured 0.74–0.87 s when run alone, 2.6–3.0 s straight after another heavy job (contention). The search model now stays loaded like the brain (`keep_alive=-1`), removing a 1–2 s reload on the first question after 30 idle minutes.
- Drill re-run after these changes: PASS (315 observations, all 127.0.0.1). Preflight 20/20. Tests 42.

### Character update (29 Nov 2026, at your request): dry wit, "sir" only at the start
- **Design: a separate aside + plain facts.** Jarvis's opening line is written by a separate small request (`ASIDE_PROMPT`, `make_aside()`). It sees **only the question, never the sources**, starts in parallel with the search, and is discarded if it contains digits, £, %, a citation or a stock opener. The facts then come from the best-scoring persona, told to answer plainly with no joke and no "sir".
- **"Sir":** in the spoken greeting when `jarvis listen` starts (`greeting()`, time of day, five dry variants) and at most once in the first answer of a conversation (a `[FIRST TURN]` marker after the cached persona prefix). Never afterwards.
- **History** keeps only the facts of earlier answers (`for_history()`), so Jarvis doesn't copy his own previous openers.
- **Measured (17 golden questions, 3 rounds each, alternating, same conditions):**
  - Wit written into the main persona: accuracy dropped to 13–14 (from 14–16), and 25–36 of 51 answers opened "One…". Banning "One" made it **more** frequent. Removed.
  - **Aside + plain facts: 14, 16, 15 core-correct (previous persona 13, 13, 14 in the same run), 0 of 51 opening "One", "sir" once in 12-turn conversations.** First word unchanged (~1.06 s warm): the aside is written while Jarvis searches.
  - Example asides: "The Trading Headroom limit, a boundary drawn with all the permanence of a chalk line in a thunderstorm." · "Late fees: the only part of the contract that seems to grow with genuine enthusiasm."
  - Known limit: the aside can misread the subject (one called the SILVA wind-down "a retirement fund"). It carries no facts, so the answer stays correct.
- **Preflight fix:** the £30 check is now sentence-aware (it fails only if £30 is stated as current, not when it's mentioned as the old figure); a false alarm was spotted by the other session.

### Phase 7: Optional extras (pick later)
1. **"Remember that…"** writes one `.md` per note to `<root>/_jarvis/captures/` (timestamp + author in the name, frontmatter as in 6b) and indexes it immediately, so the next question can find it. **"Note to self…"** writes to the local `personal-notes/`. Both confirm with a receipt and never fail silently. (Could be promoted earlier if you want it sooner.)
2. **OCR** for scanned PDFs via `ocrmac` (Apple Vision, local).
3. **Reranker** (e.g. `bge-reranker-v2-m3`) if Phase 2 accuracy falls short.
4. **Local web page** (FastAPI on 127.0.0.1) showing the answer, the sources and a file preview. The PDF's galaxy could live here if you want it.
5. **Cloned voice** (CSM via mlx-audio, your own voice only).
6. **Brain shelf**: switch out loud between `gemma4:26b`, `gemma4:31b` and `qwen3.5:9b`. A cloud brain is possible only behind an explicit confirmation, with deny-listed and personal-data folders never sent.
7. **Menu-bar app** (`rumps`) and start at login.

---

## 8. Rules that apply throughout (kept from the PDF)
1. **Receipts, not claims.** Jarvis never says "done" or "opened" unless the code returned proof.
2. **Fluency over first-word speed.** Speech is chunked by sentence and prefetched.
3. **Lean, stable prompt.** Persona under 300 words, placed first. Variable content goes last.
4. **Pin everything.** Model tags and package versions.
5. **One door each:** one `play()` (mute), one `add_document()` (indexing), one LLM adapter.
6. **Honest when it does not know.** It says when your files do not cover a question and never invents a source.

## 9. Latency targets (M4 Max, to be measured in Phase 5)
| Stage | Target |
|---|---|
| Wake word → listening | < 0.3 s |
| End of speech → transcript | < 0.5 s (plus FINISH_MS) |
| Retrieval (hybrid) | < 0.3 s |
| LLM first sentence (gemma4:26b MoE, warm) | < 1.5 s |
| First audio after first sentence | < 0.4 s |
| **End of speech → Jarvis starts talking** | **≈ 2.5–3.5 s** |

## 10. Memory budget (everything loaded at once)
gemma4:26b ≈ 18 GB · bge-m3 ≈ 1.2 GB · Parakeet ≈ 1.2 GB · Kokoro ≈ 0.4 GB · openWakeWord + VAD < 0.1 GB · LanceDB ≈ 0.5 GB ≈ **21–22 GB**, leaving more than 25 GB free.

## 11. Decisions made (28 Nov 2026)
1. **Captures** live inside the searched folder (`<root>/_jarvis/captures/`), so each folder has its own memory. The index lives outside the folder, on each machine. The team rules are in 6b.
2. **Access** covers everything in the folder; removing a file from the folder is how you hide it. A credential-pattern safety net stays. **To do (you):** move `_SECURITY-DO-NOT-SHARE/` out of `~/silvatree`.
3. **Backups and archives** are skipped (their content exists in the live files).
4. **Persona** is the dry British butler (under 300 words, one witty sentence plus the facts, "sir" occasionally). Kokoro voice `bm_george`.
5. **Golden questions** are drafted in `eval/golden.yaml`. Please review the expected answers, especially the v7.1-vs-v7.3 fee items, and add any you would really ask.

6. **Superseded versions** are detected and curated (section 6c, Phase 1b). The registry comes first with no file moves; physical restructuring is optional, needs review, never deletes, and can always be undone.
7. **Fee Schedule v7.3 CORRECTED is current** (£20 platform fee, Volume Rebate removed, Headroom floor SILVA 600). v7.1 is superseded and kept for history.
8. **Superseded files go in a `_superseded/` folder next to the current file**, with a `HISTORY.md`. A generated `SOURCE-OF-TRUTH.md` lists the current document per subject.
9. **Markdown library cards** for every document, with frontmatter (status, version links, related files, summary) in `_jarvis/library/`. Search runs over the cards; the originals are cited and opened.

## 12. Still open
- Nothing blocking. Next step: Phase 0 (environment and models).
- ~~Commit `fee-schedule.md`~~ Done 28 Nov 2026: `silvatree-docs` committed and pushed (`056c329`), a clean baseline for Phase 1b.
- **Two Silvatree locations, kept separate:** `~/silvatree` is the **company information** and the folder Jarvis searches. `~/projects/silvatree` is the **codebase** (a separate repo), which has its own knowledgebase. Jarvis does not index the codebase. **Later phase:** reconcile the codebase knowledgebase against `~/silvatree/silvatree-docs/knowledgebase`. Jarvis can produce the difference report (same doc-matching machinery as 6c).
- Do you want important documents outside the repo promoted into `silvatree-docs` over time (6e, point 5)? Not needed to start.
