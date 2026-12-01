"""Section -> token-window chunks (with overlap) -> LLM (subject, predicate, object) triples -> canonical triples.

Follows MiniRAG's pipeline (chunk with overlap, per-chunk LLM extraction, merge duplicates by canonical key, keep source
ids) but emits real triples with an explicit predicate and qualifiers (year, mutability, single-valued), because
conflict detection needs the predicate (MiniRAG's relation = unordered entity pair + free-text description).

PredicateNormalizer : open predicate vocabulary; a new surface form joins the nearest canonical predicate when the
                      embedding cosine >= threshold, else it becomes a new canonical predicate.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .chunk import chunk_by_tokens
from .embed import cosine
from .extract import norm_text
from .llm import extract_json
from .prompts import Prompts


def lex_norm(p: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", p.casefold().replace("_", " "))).strip()


NEG = re.compile(r"\b(not|no|never|cannot|without|non|lack|lacks|fail|fails)\b|n t\b")


def _neg(p: str) -> bool:
    return bool(NEG.search(p))


class PredicateNormalizer:
    def __init__(self, embedder=None, threshold: float | None = None):
        self.embedder = embedder
        self.threshold = threshold if threshold is not None else (embedder.default_threshold if embedder else 1.0)
        self.canon: list[str] = []
        self.vec: dict[str, list] = {}
        self.aliases: dict[str, set] = {}

    def __call__(self, raw: str) -> tuple[str, float]:
        p = lex_norm(raw)
        if not p:
            return "", 0.0
        if p in self.aliases:
            return p, 1.0
        for c, al in self.aliases.items():
            if p in al:
                return c, 1.0
        if self.embedder and self.canon:
            v = self.embedder([p] + [c for c in self.canon if c not in self.vec])
            self.vec[p] = v[0]
            for c, x in zip([c for c in self.canon if c not in self.vec], v[1:]):
                self.vec[c] = x
            # a negated predicate is never merged with its affirmative form ("respond to" vs "do not respond to")
            cands = [c for c in self.canon if _neg(c) == _neg(p)]
            best = max(((c, cosine(self.vec[p], self.vec[c])) for c in cands), key=lambda t: t[1], default=(None, 0.0))
            if best[0] and best[1] >= self.threshold:
                self.aliases[best[0]].add(p)
                return best[0], best[1]
        self.canon.append(p)
        self.aliases[p] = {p}
        if self.embedder and p not in self.vec:
            self.vec[p] = self.embedder([p])[0]
        return p, 1.0


@dataclass
class RawTriple:
    subject: str
    predicate: str
    obj: str
    quote: str = ""
    year: int | None = None
    mutability: str = "slow"
    single_valued: bool = False
    chunk: int = 0
    cites: dict = field(default_factory=dict)      # citation key -> academic flag


def _int(x):
    try:
        return int(x) if x not in (None, "", "null") else None
    except Exception:
        return None


class TripleExtractor:
    def __init__(self, llm, embedder=None, prompts: Prompts | None = None, max_tokens: int = 400, overlap: int = 60):
        self.llm, self.embedder, self.prompts = llm, embedder, prompts or Prompts()
        self.max_tokens, self.overlap = max_tokens, overlap

    def section_text(self, sentences):
        """sentences: parsed sentence claims -> (joined plain text, [(start, end, claim)])."""
        text, spans = "", []
        for c in sentences:
            if text:
                text += " "
            spans.append((len(text), len(text) + len(c.text), c))
            text += c.text
        return text, spans

    def prompt(self, doc, section, chunk_text):
        return self.prompts.render("extract_triples", doc=doc, section=section, text=chunk_text)

    def plan(self, doc, section, sentences):
        text, spans = self.section_text(sentences)
        chunks = chunk_by_tokens(text, self.max_tokens, self.overlap)
        return text, spans, chunks

    def warm(self, jobs):
        """jobs: [(doc, section, sentences)] -> fills the LLM cache in parallel (one call per chunk)."""
        prompts = []
        for d, s, sents in jobs:
            _, _, chunks = self.plan(d, s, sents)
            prompts += [self.prompt(d, s, c["text"]) for c in chunks]
        self.llm.map(list(dict.fromkeys(prompts)))

    def extract(self, doc, section, sentences):
        """-> (chunks, [RawTriple]); citations attributed through the sentences overlapped by each triple's quote."""
        text, spans, chunks = self.plan(doc, section, sentences)
        low, out = text.casefold(), []
        for ch in chunks:
            j = extract_json(self.llm.complete(self.prompt(doc, section, ch["text"]))) or {}
            for t in j.get("triples") or []:
                if not isinstance(t, dict):
                    continue
                s, p, o = (str(t.get(k) or "").strip() for k in ("subject", "predicate", "object"))
                if not (s and p and o):
                    continue
                q = str(t.get("quote") or "").strip()
                at = low.find(q.casefold(), ch["start"]) if q else -1
                lo, hi = (at, at + len(q)) if at >= 0 else (ch["start"], ch["end"])
                cites = {}
                for a, b, c in spans:
                    if a < hi and b > lo:
                        cites.update({x.key: x.academic for x in c.citations})
                mut = str(t.get("mutability") or "").lower()
                out.append(RawTriple(s, p, o, q, _int(t.get("year")), mut if mut in ("static", "slow", "volatile") else "slow",
                                     bool(t.get("single_valued")) and str(t.get("single_valued")).lower() != "false",
                                     ch["order"], cites))
        return chunks, out


def object_norm(o: str) -> str:
    return norm_text(o)
