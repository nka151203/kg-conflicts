"""Section-level change detection from the TRIPLES of two revisions (WikiSTAR use).

Step 1 - align_triples(): exact-signature matches are unchanged; the remaining old/new triples are aligned one-to-one by
embedding cosine of "subject predicate object" (>= thr). A matched pair is classified by how the OBJECT changed:
    reworded   same value, other wording                 (not a change)
    clarified  new object strictly contains the old one  (more detail)
    numeric    numbers inside the object differ          (quantity changed)
    negflip    predicate negation flipped                (meaning reversed)
    changed    any other different value                 (narrative change)
Unmatched old triples = truly removed, unmatched new = truly added (LLM paraphrase noise no longer counts as add+remove).
Step 2 - triple_labels(): WikiSTAR labels 1,2,3,4,6,10,11 read off the alignment (a-priori thresholds, not tuned).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

import numpy as np

from .triples import _neg, object_norm

NUM = re.compile(r"\d+(?:[.,]\d+)?")


@dataclass
class TDelta:
    same: list = field(default_factory=list)
    reworded: list = field(default_factory=list)      # (old, new, cos)
    clarified: list = field(default_factory=list)
    numeric: list = field(default_factory=list)
    negflip: list = field(default_factory=list)
    changed: list = field(default_factory=list)
    added: list = field(default_factory=list)
    removed: list = field(default_factory=list)
    new_entities: list = field(default_factory=list)
    new_predicates: list = field(default_factory=list)

    def counts(self) -> dict:
        return {k: len(getattr(self, k)) for k in ("same", "reworded", "clarified", "numeric", "negflip", "changed", "added", "removed")}


def _text(g, t):
    n = g.nodes[t]
    return f"{n['subject']} {n['predicate']} {n['object']}"


def _relation(kg, o, n) -> str:
    g = kg.g
    po, pn = g.nodes[o], g.nodes[n]
    if _neg(po["predicate"]) != _neg(pn["predicate"]):
        return "negflip"
    to, tn = set(object_norm(po["object"]).split()), set(object_norm(pn["object"]).split())
    if kg._similar(o, n):
        return "reworded"
    no, nn = NUM.findall(po["object"]), NUM.findall(pn["object"])
    if (no or nn) and no != nn:
        return "numeric"
    if to and to < tn:
        return "clarified"
    return "changed"


def align_triples(kg, doc: str, idx_a: int, idx_b: int, thr: float = 0.85) -> TDelta:
    """idx_*: revision indexes in kg.chain[doc]; idx_a may be -1 for 'empty previous revision'."""
    g = kg.g
    A = kg.trip_rev.get((doc, idx_a), {}) if idx_a >= 0 else {}
    B = kg.trip_rev.get((doc, idx_b), {})
    d = TDelta()
    sa = {kg._sig(t): t for t in A}
    sb = {kg._sig(t): t for t in B}
    d.same = [(sa[s], sb[s]) for s in sa if s in sb]
    O = [t for s, t in sa.items() if s not in sb]
    N = [t for s, t in sb.items() if s not in sa]
    pairs = []
    if O and N:
        emb = getattr(kg.triples, "embedder", None)
        if emb:
            V = np.asarray(emb([_text(g, t) for t in O + N]), float)
            V /= (np.linalg.norm(V, axis=1, keepdims=True) + 1e-12)
            S = V[:len(O)] @ V[len(O):].T
        else:   # lexical fallback
            tok = lambda t: set(re.findall(r"\w+", _text(g, t).casefold()))  # noqa: E731
            S = np.array([[len(tok(o) & tok(n)) / max(1, len(tok(o) | tok(n))) for n in N] for o in O])
        used_o, used_n = set(), set()
        for i, j in sorted(np.ndindex(S.shape), key=lambda ij: -S[ij]):
            if S[i, j] < thr:
                break
            if i in used_o or j in used_n:
                continue
            used_o.add(i); used_n.add(j); pairs.append((O[i], N[j], float(S[i, j])))
        O = [t for i, t in enumerate(O) if i not in used_o]
        N = [t for j, t in enumerate(N) if j not in used_n]
    for o, n, c in pairs:
        getattr(d, {"reworded": "reworded", "clarified": "clarified", "numeric": "numeric",
                    "negflip": "negflip", "changed": "changed"}[_relation(kg, o, n)]).append((o, n, c))
    d.removed, d.added = O, N
    old_ents = {kg._canon(g.nodes[t]["subject_key"]) for t in A} | {kg.linker.lookup(g.nodes[t]["object"]) or object_norm(g.nodes[t]["object"]) for t in A}
    old_preds = {g.nodes[t]["predicate"] for t in A}
    new_e, new_p = set(), set()
    for t in N + [n for _, n, _ in d.clarified + d.numeric + d.changed + d.negflip]:
        k = kg._canon(g.nodes[t]["subject_key"])
        ok = kg.linker.lookup(g.nodes[t]["object"])
        new_e |= {x for x in (k, ok) if x and x not in old_ents}
        if g.nodes[t]["predicate"] not in old_preds:
            new_p.add(g.nodes[t]["predicate"])
    d.new_entities, d.new_predicates = sorted(new_e), sorted(new_p)
    return d


def triple_labels(d: TDelta, kg=None) -> set[int]:
    """A-priori mapping (no tuning): WikiSTAR labels derivable from triples."""
    L = set()
    g = kg.g if kg else None
    if d.added:
        L.add(1)
    if d.removed:
        L.add(2)
    if d.clarified:
        L.add(3)
    if d.negflip or d.changed:
        L.add(6)
    if d.new_entities:
        L.add(4)
    num_new = bool(d.numeric)
    if g is not None:
        num_new = num_new or any(NUM.search(g.nodes[t]["object"]) for t in d.added)
    if num_new:
        L.add(10)
    if not (d.added or d.removed or d.clarified or d.numeric or d.negflip or d.changed):
        L.add(11)
    return L
