"""Thin OpenAI-compatible LLM client: .env config, on-disk cache, token accounting, parallel calls.

Config comes from Doc-TKG/.env (see .env.example): LLM_BASE_URL, LLM_MODEL_NAME, LLM_API_KEY.
Every response is cached in results/llm_cache.jsonl keyed by (model, prompt), so re-running
an experiment (or resuming after a crash) never pays for the same call twice.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RESULTS_DIR = os.path.join(ROOT, "results")


def load_env() -> dict:
    from dotenv import load_dotenv

    load_dotenv(os.path.join(ROOT, ".env"), override=False)
    return {
        "base_url": os.environ.get("LLM_BASE_URL") or None,
        "model": os.environ.get("LLM_MODEL_NAME") or None,
        "api_key": os.environ.get("LLM_API_KEY") or os.environ.get("OPENAI_API_KEY") or None,
    }


def extract_json(text: str):
    """Pull the first JSON object out of a model response (handles ``` fences / chatter)."""
    if not text:
        return None
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S)
    cand = m.group(1) if m else None
    if cand is None:
        i, j = text.find("{"), text.rfind("}")
        if i < 0 or j <= i:
            return None
        cand = text[i : j + 1]
    try:
        return json.loads(cand)
    except Exception:
        return None


class LLM:
    def __init__(self, model: str | None = None, workers: int = 8, retries: int = 4, cache_name="llm_cache.jsonl"):
        cfg = load_env()
        self.model = model or cfg["model"]
        if not (self.model and cfg["api_key"]):
            raise SystemExit("LLM_MODEL_NAME / LLM_API_KEY are not set (fill Doc-TKG/.env, see .env.example).")
        import openai

        self.client = openai.OpenAI(base_url=cfg["base_url"], api_key=cfg["api_key"])
        self.workers, self.retries = workers, retries
        os.makedirs(RESULTS_DIR, exist_ok=True)
        self.cache_path = os.path.join(RESULTS_DIR, cache_name)
        self.cache: dict[str, str] = {}
        if os.path.exists(self.cache_path):
            with open(self.cache_path, encoding="utf-8") as f:
                for line in f:
                    d = json.loads(line)
                    self.cache[d["k"]] = d["r"]
        self.lock = threading.Lock()
        self.usage = {"calls": 0, "cache_hits": 0, "prompt_tokens": 0, "completion_tokens": 0}

    def _key(self, prompt: str) -> str:
        return hashlib.sha256(f"{self.model}\0{prompt}".encode()).hexdigest()

    def complete(self, prompt: str) -> str:
        k = self._key(prompt)
        with self.lock:
            if k in self.cache:
                self.usage["cache_hits"] += 1
                return self.cache[k]
        err = None
        for attempt in range(self.retries):
            try:
                r = self.client.chat.completions.create(
                    model=self.model, messages=[{"role": "user", "content": prompt}]
                )
                text = r.choices[0].message.content or ""
                with self.lock:
                    self.cache[k] = text
                    self.usage["calls"] += 1
                    u = r.usage
                    self.usage["prompt_tokens"] += getattr(u, "prompt_tokens", 0) or 0
                    self.usage["completion_tokens"] += getattr(u, "completion_tokens", 0) or 0
                    with open(self.cache_path, "a", encoding="utf-8") as f:
                        f.write(json.dumps({"k": k, "r": text}, ensure_ascii=False) + "\n")
                return text
            except Exception as e:  # rate limit / timeout / 5xx
                err = e
                time.sleep(2**attempt)
        print(f"[llm] giving up after {self.retries} tries: {err!r}")
        return ""

    def map(self, prompts: list[str]) -> list[str]:
        with ThreadPoolExecutor(max_workers=self.workers) as ex:
            return list(ex.map(self.complete, prompts))

    def report(self) -> str:
        u = self.usage
        return (f"LLM usage [{self.model}]: calls={u['calls']} cache_hits={u['cache_hits']} "
                f"input_tokens={u['prompt_tokens']:,} output_tokens={u['completion_tokens']:,}")
