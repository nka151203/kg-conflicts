"""WIKICOLLIDE adapter (claim-vs-corpus inconsistency detection; positive = inconsistent) - thin layer over Doc-TKG.

Evidence = passages CLAIRE's agent retrieved (agent_trace: search_wikipedia_outside_claim_article + clarify_entity ONLY;
report_inconsistency / explain / give_up leak the label and are never read). Both methods see identical evidence.

  baseline : flat LLM verifier -> p_inconsistent (benchmark prompt below).
  doctkg   : the claim and the evidence passages become documents of one DocTKG (atomic facts, linked entities,
             tau_rev from last_edit_date, tau_event from the text); conflicts come from doc_tkg.conflict.find_conflicts
             (CONTRADICTION vs STATE_UPDATE vs SUPPORTS edges). The KG's own prompts are in doc_tkg/prompts.py.
"""
from __future__ import annotations

import ast
import json
import os
import re
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from .conflict import find_conflicts
from .extract import norm_text
from .kg import DocTKG
from .llm import extract_json
from .schema import Revision
from .wikitext import parse_section

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(os.path.dirname(ROOT), "WIKICOLLIDE ", "wikicollide_dataset")
_STOP = set("the a an of in on at to for and or is are was were be been by with as from that this it its their his her which who".split())


def load(split="test", n=None, seed=0):
    items = json.load(open(os.path.join(DATA_DIR, f"{split}.json"), encoding="utf-8"))
    if n:
        rng = np.random.RandomState(seed)
        inc = [i for i, x in enumerate(items) if x["label"] == "inconsistent"]
        con = [i for i, x in enumerate(items) if x["label"] != "inconsistent"]
        k = (n + 1) // 2
        pick = list(rng.choice(inc, min(k, len(inc)), replace=False)) + list(rng.choice(con, min(n - k, len(con)), replace=False))
        items = [items[i] for i in sorted(pick)]
    return items


def evidence(item, max_passages=6, max_chars=600):
    passages, ents, seen = [], [], set()
    for t in item["agent_trace"]:
        if t["action_name"] == "search_wikipedia_outside_claim_article":
            res = t["action_output"]
            if isinstance(res, str):
                try:
                    res = ast.literal_eval(res)
                except Exception:
                    continue
            for p in res if isinstance(res, list) else []:
                key = (p.get("document_title"), (p.get("content") or "")[:80])
                if key in seen:
                    continue
                seen.add(key)
                passages.append({"title": p.get("document_title", ""), "section": p.get("section_title", ""),
                                 "date": str(p.get("last_edit_date", ""))[:10], "text": (p.get("content") or "")[:max_chars]})
        elif t["action_name"] == "clarify_entity":
            ents.append((t["action_argument"], str(t["action_output"])[:300]))
    return passages[:max_passages], ents[:5]


# --------------------------------------------------------------------------- baseline (benchmark prompt)
def _ctx(item, passages, ents):
    c = item["claim"]["claim_context_block"]
    ev = "\n".join(f"[E{i+1}] ({p['title']} > {p['section']}, edited {p['date']}) {p['text']}" for i, p in enumerate(passages)) or "(none)"
    en = "\n".join(f"- {a}: {b}" for a, b in ents) or "(none)"
    return (f"CLAIM: {item['claim']['claim_text']}\n"
            f"SOURCE ARTICLE: {c.get('document_title')} > {c.get('section_title')} (last edit {c.get('last_edit_date')})\n"
            f"SOURCE PASSAGE: {c.get('content', '')[:1200]}\n\nENTITY DESCRIPTIONS:\n{en}\n\nRETRIEVED EVIDENCE FROM OTHER WIKIPEDIA ARTICLES:\n{ev}\n")


def baseline_prompt(item, passages, ents):
    return (_ctx(item, passages, ents) +
            "\nTask: Decide whether the CLAIM is inconsistent with the retrieved evidence (a factual contradiction that "
            "cannot be explained by different entities, different time periods or different definitions).\n"
            'Answer ONLY with JSON: {"reasoning": "<=2 sentences", "p_inconsistent": <float 0-1>}')


def _clip(x, d=0.5):
    try:
        return float(min(1.0, max(0.0, float(x))))
    except Exception:
        return d


def score_baseline(response):
    j = extract_json(response)
    return _clip(j.get("p_inconsistent"), 0.5) if j else 0.5


# --------------------------------------------------------------------------- Doc-TKG
def _select(claim_text, text, k=3):
    """Claim-focused evidence selection: the k passage sentences with highest token overlap."""
    ct = {w for w in re.findall(r"\w+", claim_text.casefold()) if w not in _STOP}
    sents = [c.text for c in parse_section(text)] or [text]
    sc = sorted(((len(ct & set(re.findall(r"\w+", s.casefold()))), i) for i, s in enumerate(sents)), reverse=True)
    return [sents[i] for s, i in sorted(sc[:k], key=lambda t: t[1]) if s > 0]


def build_kg(item, passages, llm):
    """One DocTKG per claim: doc[claim] + doc[E1..En]. Entity linking is shared across all documents."""
    c = item["claim"]
    ctx = c["claim_context_block"]
    raise NotImplementedError("WIKICOLLIDE adapter is paused: it relied on the removed per-sentence LLMExtractor; port it to the triple layer first.")
    kg = DocTKG(llm=llm)
    cdoc = f"{ctx.get('document_title')} [claim]"
    docs = [(cdoc, ctx.get("section_title") or "(Top)", str(ctx.get("last_edit_date", ""))[:10], c["claim_text"], "claim")]
    for i, p in enumerate(passages):
        sel = _select(c["claim_text"], p["text"])
        if sel:
            docs.append((f"{p['title']} [E{i+1}]", p["section"] or "(Top)", p["date"], "\n".join(sel), f"E{i+1}"))
    for d, s, date, txt, rid in docs:
        kg.add_revision(d, Revision(rid, date, "", txt), default_section=s)
    return kg, cdoc


def score_kg(kg, cdoc):
    """Graph reasoning: noisy-OR over CONTRADICTION edges, damped by SUPPORTS edges, weak prior if nothing verifiable."""
    confs = []
    for cid in kg.latest(cdoc).claim_ids:
        confs += find_conflicts(kg, cid)
    contra = [c.weight for c in confs if c.verdict == "CONTRADICTION"]
    sup = [c.weight for c in confs if c.verdict == "SUPPORTS"]
    counts = {k: sum(1 for c in confs if c.verdict == k) for k in ("CONTRADICTION", "STATE_UPDATE", "SUPPORTS", "UNRELATED", "UNKNOWN")}
    if not contra and not sup:
        return 0.2, counts, confs
    p = (1.0 - float(np.prod([1 - w for w in contra])) if contra else 0.0) * (1 - 0.5 * (max(sup) if sup else 0.0))
    return float(p), counts, confs


def run_doctkg(items, ev, llm, workers=4):
    def one(args):
        item, (passages, _ents) = args
        kg, cdoc = build_kg(item, passages, llm)
        return score_kg(kg, cdoc)[:2]
    with ThreadPoolExecutor(max_workers=workers) as ex:
        res = list(ex.map(one, zip(items, ev)))
    tot = {}
    for _, c in res:
        for k, v in c.items():
            tot[k] = tot.get(k, 0) + v
    return [s for s, _ in res], tot
