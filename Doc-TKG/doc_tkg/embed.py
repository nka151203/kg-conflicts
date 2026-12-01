"""Embedding client (OpenAI-compatible, EMBEDDING_* in .env) with an on-disk cache.

Priority: (1) remote model if EMBEDDING_* is set; (2) LOCAL all-MiniLM-L6-v2 via fastembed (ONNX, no torch; default);
(3) char n-gram hashing if fastembed is missing (spelling variants only, no synonyms).
"""
from __future__ import annotations

import hashlib
import json
import os
import threading

import numpy as np

from .llm import RESULTS_DIR, load_env


class Embedder:
    def __init__(self, cache_name: str = "embed_cache.jsonl", force_local: bool = False):
        load_env()
        self.model = os.environ.get("EMBEDDING_MODEL_NAME") or None
        key = os.environ.get("EMBEDDING_API_KEY") or None
        base = os.environ.get("EMBEDDING_BASE_URL") or None
        self.remote = bool(self.model and key and not force_local)
        self.local_model = None
        self.default_threshold = 0.85 if self.remote else 0.75
        self.name = self.model if self.remote else "local-char-ngram"
        self.lock = threading.Lock()
        self.cache: dict[str, list] = {}
        if self.remote:
            import openai
            self.client = openai.OpenAI(base_url=base, api_key=key)
            os.makedirs(RESULTS_DIR, exist_ok=True)
            self.path = os.path.join(RESULTS_DIR, cache_name)
            if os.path.exists(self.path):
                with open(self.path, encoding="utf-8") as f:
                    for line in f:
                        d = json.loads(line)
                        self.cache[d["k"]] = d["v"]
        else:
            try:
                from fastembed import TextEmbedding
                self.local_model = TextEmbedding("sentence-transformers/all-MiniLM-L6-v2")
                self.name = "local all-MiniLM-L6-v2"
                return
            except Exception:
                pass
            from sklearn.feature_extraction.text import HashingVectorizer
            self.hv = HashingVectorizer(analyzer="char_wb", ngram_range=(2, 4), n_features=2 ** 12, norm="l2", alternate_sign=False)

    def _k(self, t: str) -> str:
        return hashlib.sha256(f"{self.model}\0{t}".encode()).hexdigest()

    def __call__(self, texts: list[str]) -> list[list[float]]:
        if self.local_model is not None:
            return [v.tolist() for v in self.local_model.embed(texts)]
        if not self.remote:
            return self.hv.transform(texts).toarray().tolist()
        miss = [t for t in dict.fromkeys(texts) if self._k(t) not in self.cache]
        for i in range(0, len(miss), 64):
            part = miss[i:i + 64]
            r = self.client.embeddings.create(model=self.model, input=part)
            with self.lock, open(self.path, "a", encoding="utf-8") as f:
                for t, d in zip(part, r.data):
                    self.cache[self._k(t)] = d.embedding
                    f.write(json.dumps({"k": self._k(t), "v": d.embedding}) + "\n")
        return [self.cache[self._k(t)] for t in texts]


def cosine(a, b) -> float:
    a, b = np.asarray(a, float), np.asarray(b, float)
    d = np.linalg.norm(a) * np.linalg.norm(b)
    return float(a @ b / d) if d else 0.0
