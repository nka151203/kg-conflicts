"""Entity linking / disambiguation (kg_idea.md §3 'Entity Nodes').

Canonical entity id = normalized Wikipedia title. Resolution order:
 1. wikilink target (explicit, confidence 1.0) - also records label -> target aliases;
 2. exact / alias match;
 3. qualifier-aware base-name match  ("Mercury (planet)" != "Mercury (element)", but
    "Homo antecessor" == "Homo antecessor (species)");
 4. optional embedding nearest-neighbour (embed_fn: list[str] -> list[vector]); DocTKG uses cosine > 0.99 so that only
    (near-)identical names merge. Surface normalisation (case, '_', punctuation, accents) already merges "T-cell"/"T cell";
 5. otherwise a new (unlinked) entity.
No Wikidata QID lookup is performed (would need network); the Wikipedia title is the id.
"""
from __future__ import annotations

import math
import re

from .wikitext import norm_entity

_QUAL = re.compile(r"^(.*?)\s*\(([^)]*)\)\s*$")


def split_qualifier(n: str):
    m = _QUAL.match(n)
    return (m.group(1).strip(), m.group(2).strip()) if m else (n.strip(), "")


def qualifiers_compatible(q1: str, q2: str) -> bool:
    return not q1 or not q2 or q1 == q2 or q1 in q2 or q2 in q1


class EntityLinker:
    def __init__(self, embed_fn=None, embed_threshold: float = 0.99):
        self.entities: dict[str, dict] = {}     # key -> {name, linked, aliases}
        self.alias: dict[str, str] = {}
        self.embed_fn, self.embed_threshold = embed_fn, embed_threshold
        self._vec: dict[str, list] = {}

    def _register(self, key, name, linked):
        e = self.entities.setdefault(key, {"name": name, "linked": linked, "aliases": set()})
        e["linked"] = e["linked"] or linked
        return key

    def link_target(self, target: str, label: str | None = None) -> tuple[str, float]:
        key = norm_entity(target)
        if key not in self.entities and key not in self.alias and self.embed_fn and self.entities:
            hit = self._nearest(key)
            if hit:
                key = hit[0]
        key = self.canon(key)
        self._register(key, target.strip(), True)
        if label:
            lab = norm_entity(label)
            if lab != key:
                if self.canon(lab) != key and lab not in self.entities:
                    self.alias.setdefault(lab, key)
                self.entities[key]["aliases"].add(lab)
        return key, 1.0

    def canon(self, k: str) -> str:
        seen = set()
        while k in self.alias and k not in seen and self.alias[k] != k:
            seen.add(k); k = self.alias[k]
        return k

    def lookup(self, surface: str) -> str | None:
        n = norm_entity(surface)
        if n in self.entities:
            return n
        if n in self.alias:
            return self.canon(n)
        if self.embed_fn and self.entities:
            hit = self._nearest(n)
            return hit[0] if hit else None
        return None

    def resolve(self, surface: str, desc: str | None = None) -> tuple[str, float]:
        n = norm_entity(surface)
        if n in self.entities:
            return n, 1.0
        if n in self.alias:
            return self.alias[n], 0.95
        base, q = split_qualifier(n)
        if desc and not q:
            q = norm_entity(desc)
        cands = []
        for k in self.entities:
            kb, kq = split_qualifier(k)
            if kb == base and qualifiers_compatible(q, kq):
                cands.append(k)
        if len(cands) == 1:
            self.alias.setdefault(n, cands[0])
            return cands[0], 0.8
        if len(cands) > 1:   # ambiguous surface: keep it apart rather than guess
            return self._register(n, surface.strip(), False), 0.5
        if self.embed_fn and self.entities:
            hit = self._nearest(n)
            if hit:
                return hit
        return self._register(n, surface.strip(), False), 1.0

    def _vecs(self, names):
        miss = [x for x in names if x not in self._vec]
        if miss:
            for x, v in zip(miss, self.embed_fn(miss)):
                self._vec[x] = v
        return [self._vec[x] for x in names]

    def _nearest(self, n):
        keys = list(self.entities)
        qv, *kv = self._vecs([n] + keys)
        import numpy as np
        M = np.asarray(kv, float); q = np.asarray(qv, float)
        sims = (M @ q) / ((np.linalg.norm(M, axis=1) * np.linalg.norm(q)) + 1e-12)
        i = int(sims.argmax())
        best = (keys[i], float(sims[i]))
        if best[1] >= self.embed_threshold:
            if n != best[0]:
                self.alias.setdefault(n, best[0])
            return best[0], float(best[1])
        return None
