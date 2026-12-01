"""Token-window chunking with overlap (MiniRAG-style `chunking_by_token_size`), applied INSIDE one section.

The section is the smallest unit of the graph; a chunk is only a technical window so that long sections fit the
extractor and no fact is lost at a window boundary (consecutive chunks share `overlap` tokens).
Tokens = words and punctuation marks (regex, offline, deterministic). Chunk text is the exact substring of the
section text, so character offsets stay valid for evidence / citation attribution.
"""
from __future__ import annotations

import re

TOKEN_RE = re.compile(r"\w+|[^\w\s]")


def n_tokens(text: str) -> int:
    return len(TOKEN_RE.findall(text))


def chunk_by_tokens(text: str, max_tokens: int = 400, overlap: int = 60) -> list[dict]:
    """-> [{order, start, end, text, n_tokens}]; window = max_tokens, stride = max_tokens - overlap."""
    assert 0 <= overlap < max_tokens
    spans = [(m.start(), m.end()) for m in TOKEN_RE.finditer(text)]
    if not spans:
        return []
    if len(spans) <= max_tokens:
        return [{"order": 0, "start": spans[0][0], "end": spans[-1][1], "text": text[spans[0][0]:spans[-1][1]], "n_tokens": len(spans)}]
    out, step = [], max_tokens - overlap
    for s in range(0, len(spans), step):
        e = min(s + max_tokens, len(spans))
        a, b = spans[s][0], spans[e - 1][1]
        out.append({"order": len(out), "start": a, "end": b, "text": text[a:b], "n_tokens": e - s})
        if e == len(spans):
            break
    return out
