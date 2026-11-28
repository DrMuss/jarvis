# 
#Silvatree

## 1. System & Runtime Dependencies (Homebrew)
* **Primary:** ollama (LLM & embedding server), ffmpeg(audio processing for voice), uv (fast Python environment manager)
* **Second Option:** lm-studio (GUI model runner instead of Ollama), portaudio + pip (standard Python audio/package stack)

⠀
## bash
# Install primary system tools
brew install ollama ffmpeg uv

# Optional: install PortAudio if sounddevice needs system bindings
brew install portaudio
Use code with caution.


## 2. Local Models (Ollama)
* **Primary:** gemma4:27b (upgraded brain that fits easily in your 48GB RAM) + bge-m3 (8K-context semantic & keyword embeddings)
* **Second Option:** gemma4:12b (faster response speed) + nomic-embed-text (lighter embedding model)

⠀
## bash
# Start Ollama and keep models pinned in unified memory
export OLLAMA_KEEP_ALIVE=-1
ollama serve &

# Primary models
ollama pull gemma4:27b
ollama pull bge-m3

# Second options (faster / lighter)
ollama pull gemma4:12b
ollama pull nomic-embed-text
Use code with caution.


## 3. Python Environment & Audio Stack (Ears & Voice)
* **Primary STT (Ears):** parakeet-mlx (mlx-community/parakeet-tdt-0.6b-v2 — fastest English transcription on M4)
* **Second Option STT:** mlx-whisper (mlx-community/whisper-large-v3-turbo — better multilingual & heavy jargon support)
* **Primary TTS (Voice):** mlx-audio running **Kokoro-82M** (sub-100ms local speech)
* **Second Option TTS:** piper-tts (ultra-lightweight CPU neural TTS fallback)

⠀
## bash
# Create isolated Python 3.12 project
mkdir ~/jarvis && cd ~/jarvis
uv venv --python 3.12
source .venv/bin/activate

# Primary audio packages + mic capture
uv pip install parakeet-mlx mlx-audio sounddevice numpy scipy

# Second option audio packages
uv pip install mlx-whisper piper-tts
Use code with caution.


## 4. Vault, Frontmatter & Web Tools
* **Primary Vault Index:** lancedb + python-frontmatter + pydantic (local vector DB + strict YAML validation/repair)
* **Second Option Vault Index:** chromadb + pyyaml (alternative local vector DB + raw YAML parser)
* **Primary Web Search & Fetch:** ddgs (DuckDuckGo search with zero Docker setup) + trafilatura (clean HTML-to-Markdown extractor)
* **Second Option Web Search & Fetch:** **SearXNG** (self-hosted Docker meta-search) + crawl4ai (headless browser scraper for JS-heavy sites)

⠀
## bash
# Primary vault, agent, and web packages
uv pip install lancedb python-frontmatter pydantic pydantic-ai ddgs trafilatura httpx

# Second option vault and web packages
uv pip install chromadb pyyaml crawl4ai
Use code with caution.


## 5. Visual UI & Vault Editor
* **Primary:** **Obsidian** + **Local REST API** community plugin (lets Jarvis open created/retrieved notes on screen)
* **Second Option:** **VS Code** with **Foam** or **Markdown Notes** extension (if you prefer a developer editor over Obsidian)

⠀
## bash
# Install primary desktop UI
brew install --cask obsidian

# Second option desktop UI
brew install --cask visual-studio-code
Use code with caution.

## Quick Memory Check (All Primary Models Active Simultaneously)
* gemma4:27b (~18 GB) + bge-m3 (~1.2 GB) + parakeet-mlx (~1.2 GB) + Kokoro-82M (~0.4 GB) + LanceDB (~0.2 GB) = **~21 GB total**, leaving **~25 GB free** on your 48GB Mac M4.

⠀
If you tell me your **exact YAML frontmatter fields** (for example: title, tags, date, related, status), I can write the starter Python script that indexes your 2,700 Markdown files into LanceDB and repairs broken frontmatter automatically.









