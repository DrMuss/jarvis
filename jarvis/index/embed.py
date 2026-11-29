"""Embeddings through the local Ollama server (bge-m3, 1024 dimensions)."""

from __future__ import annotations

import numpy as np
import ollama

BATCH = 32
MAX_CHARS = 6000  # bge-m3 handles 8K tokens; chunks are ~3.2K chars plus a short header


def embed_texts(texts: list[str], model: str) -> np.ndarray:
    vectors: list[list[float]] = []
    for start in range(0, len(texts), BATCH):
        batch = [t[:MAX_CHARS] for t in texts[start:start + BATCH]]
        response = ollama.embed(model=model, input=batch, truncate=True, keep_alive=-1)  # stay loaded: a reload costs 1-2 s on the first question after a break
        vectors.extend(response.embeddings)
    array = np.asarray(vectors, dtype=np.float32)
    norms = np.linalg.norm(array, axis=1, keepdims=True)
    return array / np.clip(norms, 1e-12, None)


def embed_query(text: str, model: str) -> np.ndarray:
    return embed_texts([text], model)[0]
