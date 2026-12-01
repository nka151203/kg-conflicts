"""WikiSTAR-Bench adapter (11-label section-revision classification) - thin layer over the Doc-TKG KG.

The KG (doc_tkg.kg) builds the two-revision graph of a row and exposes the structural diff; this module only
(1) maps the diff to taxonomy labels (rules), (2) builds the benchmark prompts, (3) scores.
Methods:  rules (no LLM) | baseline (authors' flat prompt) | doctkg (same prompt + KG evidence; graph-detected 7/8/9 are ADDED to the LLM labels).
Benchmark prompts live HERE (they are benchmark-specific); the KG's own prompts are in doc_tkg/prompts.py.
"""
from __future__ import annotations

import contextlib
import io
import os
import re
import sys

import pandas as pd

from .kg import DocTKG
from .metrics import multilabel_prf
from .schema import Revision

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WIKISTAR = os.path.join(os.path.dirname(ROOT), "WikiStar")
DATA = os.path.join(WIKISTAR, "reproduce", "data", "WikiStar-Bench_test.csv")
LABEL_NAMES = {1: "New Sci. Information", 2: "Sci. Information Removed", 3: "Sci. Clarification Added",
               4: "Technical Terms Added", 5: "Researcher Names Added", 6: "Change in Sci. Narrative",
               7: "Academic References Added", 8: "Academic References Removed", 9: "Wikilink Added",
               10: "Quantitative Information", 11: "Non-Scientific Edit"}
STRUCTURAL = [5, 7, 8, 9, 10, 11]
TRIPLE_LABELS = [1, 2, 3, 4, 6, 10, 11]


def load(limit=None, seed=0):
    if not os.path.exists(DATA):
        sys.exit(f"Missing {DATA} (run WikiStar/reproduce/benchmark.py --dry-run once to download it).")
    df = pd.read_csv(DATA, keep_default_na=False)
    df["Gold"] = df["Gold Labels"].apply(lambda s: sorted(int(x) for x in re.findall(r"\d+", s)))
    if limit:
        df = df.sample(n=min(limit, len(df)), random_state=seed).sort_index()
    return df.reset_index(drop=True)


class RowKG:
    """Doc-TKG of one benchmark row: Revision('prev') -> Revision(cur)."""

    def __init__(self, row, triples=None):
        self.kg = DocTKG(triples=triples)
        a, sec = row["Article"], row["Section"]
        self.kg.add_revision(a, Revision("prev", "", "", row["Previous Section Text"]), default_section=sec)
        cur = str(row["Revision Id"])
        self.kg.add_revision(a, Revision(cur, str(row["Timestamp"]), str(row["Author"]), row["Edited Section Text"]), default_section=sec)
        self.diff = self.kg.revision_diff(a, "prev", cur)
        self.delta = None
        if triples:
            from .triple_diff import align_triples
            self.delta = align_triples(self.kg, a, 0, 1)

    def stats(self):
        return self.kg.stats()


def build_graphs(df, triples=None):
    """triples: optional TripleExtractor -> every row graph also gets the triple layer (chunks, Triple/Predicate/Value nodes)."""
    if triples:   # one parallel LLM pass over all chunks first; RowKG then reads the cache
        from .wikitext import parse_revision_text
        jobs = []
        for _, r in df.iterrows():
            for txt in (r["Previous Section Text"], r["Edited Section Text"]):
                for path, claims in parse_revision_text(txt, r["Section"]):
                    jobs.append((r["Article"], path, [c for c in claims if c.kind == "sentence"]))
        triples.warm([j for j in jobs if j[2]])
    return [RowKG(r, triples) for _, r in df.iterrows()]


def _authors():
    sys.path.insert(0, WIKISTAR)
    from wiki_pipeline.inference import parse_prompt
    from wiki_pipeline.prompts import (TAXONOMY_FIRST_TIME_PATH, TAXONOMY_PATH, create_prompt,
                                       create_prompt_for_first_time_section, create_taxonomy)
    return parse_prompt, create_prompt, create_prompt_for_first_time_section, \
        create_taxonomy(TAXONOMY_PATH), create_taxonomy(TAXONOMY_FIRST_TIME_PATH)


def build_prompts(df, graphs):
    _, create_prompt, create_first, tax, tax_first = _authors()
    base, dtkg = [], []
    for (_, r), g in zip(df.iterrows(), graphs):
        if r["Previous Section Text"] == "":
            p = create_first(r["Section"], r["Article"], r["Edited Section Text"], tax_first)
        else:
            p = create_prompt(r["Section"], r["Article"], r["Previous Section Text"], r["Edited Section Text"], tax)
        base.append(p)
        block = ("Doc-TKG structural analysis (computed deterministically from a document knowledge graph of both revisions: "
                 "claims, canonical entity and citation nodes, claim-alignment transitions; treat the citation, wikilink and "
                 "quantity facts below as reliable):\n" + g.diff.render() + "\n\n")
        marker = "\nInstructions:"
        dtkg.append(p.replace(marker, "\n" + block + "Instructions:", 1) if marker in p else p + "\n" + block)
    return base, dtkg, tax


def parse(responses, tax):
    parse_prompt, *_ = _authors()
    preds, fails = [], 0
    for r in responses:
        with contextlib.redirect_stdout(io.StringIO()):
            p = parse_prompt(r, tax)
        if p is None:
            fails += 1
            preds.append([])
        else:
            preds.append(p["Labels"])
    return preds, fails


def apply_graph_overrides(llm_labels, graph):
    """Doc-TKG final decision = LLM labels UNION graph-detected 7/8/9 (the graph only ADDS, never deletes an LLM label).
    Replacing LLM labels by the rule was tried first and hurt: the rule has recall < 1 for label 7 (n=50: macro-F1 0.777 vs 0.802)."""
    L = set(llm_labels) | (graph.diff.rule_labels() & {7, 8, 9})
    if len(L) > 1:
        L.discard(11)   # 11 is only valid alone
    return sorted(L or {11})


def evaluate(golds, preds, title, labels=None):
    rows, macro, micro = multilabel_prf(golds, preds, labels or list(LABEL_NAMES))
    print(f"\n=== {title} | n={len(golds)} ===")
    print(f"{'Label':<30}{'n':>5}{'P':>7}{'R':>7}{'F1':>7}")
    for lab, r in rows.items():
        print(f"{lab:>2}. {LABEL_NAMES[lab]:<26}{r['support']:>5}{r['P']:>7.2f}{r['R']:>7.2f}{r['F1']:>7.2f}")
    print(f"{'Macro (labels w/ support)':<30}{'':>5}{macro['P']:>7.2f}{macro['R']:>7.2f}{macro['F1']:>7.2f}")
    print(f"{'Micro':<30}{'':>5}{micro['P']:>7.2f}{micro['R']:>7.2f}{micro['F1']:>7.2f}")
    return {"title": title, "n": len(golds), "per_label": {LABEL_NAMES[k]: v for k, v in rows.items()},
            "macro": macro, "micro": micro}
