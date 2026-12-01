"""Cross-document conflict detection on the KG (kg_idea.md RQ2: conflict vs. update discrimination).

For a claim, candidate counter-claims are claims of OTHER documents whose subject is linked to the same
Entity node. Slot + value comparison is deterministic where possible (numbers, normalised strings);
undecidable pairs go to one batched LLM verdict call (prompt: prompts.PAIR_VERDICT). Time then decides
STATE_UPDATE (different valid times of a mutable fact) vs CONTRADICTION (same validity period).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .extract import norm_text
from .llm import extract_json
from .schema import CR, Sem

_NUM = re.compile(r"\d[\d,]*\.?\d*")


def _nums(s: str) -> set:
    out = set()
    for m in _NUM.findall(s or ""):
        try:
            out.add(float(m.replace(",", "")))
        except ValueError:
            pass
    return out


def values_compatible(a: str | None, b: str | None):
    """True / False / None(unknown)."""
    if a is None or b is None:
        return None
    na, nb = _nums(a), _nums(b)
    if na and nb:
        return bool(na & nb)
    x, y = norm_text(a), norm_text(b)
    if not x or not y:
        return None
    if x == y or x in y or y in x:
        return True
    tx, ty = set(x.split()), set(y.split())
    return True if len(tx & ty) / len(tx | ty) >= 0.6 else None


def attr_match(a: str | None, b: str | None) -> bool:
    if not a or not b:
        return False
    if a == b:
        return True
    ta, tb = set(a.split("_")), set(b.split("_"))
    return len(ta & tb) / len(ta | tb) >= 0.5


@dataclass
class Conflict:
    claim: str
    other: str
    verdict: str            # SUPPORTS | CONTRADICTION | STATE_UPDATE | UNRELATED | UNKNOWN
    weight: float = 0.0
    sem: Sem | None = None
    features: dict = field(default_factory=dict)


def find_conflicts(kg, claim_id: str, adjudicate: bool = True) -> list[Conflict]:
    a: CR = kg.claims[claim_id]
    if not a.subject_key:
        return []
    out, undecided = [], []
    for b in kg.claims.values():
        if b.doc == a.doc or b.subject_key != a.subject_key or b.rev_index != len(kg.chain[b.doc]) - 1:
            continue
        link = min(a.link_conf, b.link_conf)
        if attr_match(a.fact.attribute, b.fact.attribute):
            comp = values_compatible(a.fact.obj, b.fact.obj)
            if comp is not None:
                out.append(_decide(a, b, comp, link, 1.0))
                continue
        undecided.append((b, link))
    if undecided and adjudicate and kg.llm:
        lines = "\n".join(f"{i+1}. A: [{a.fact.subject} | {a.fact.attribute} | {a.fact.obj}] \"{a.text}\"\n   B: [{b.fact.subject} | "
                          f"{b.fact.attribute} | {b.fact.obj}] \"{b.text}\"" for i, (b, _) in enumerate(undecided))
        j = extract_json(kg.llm.complete(kg.prompts.render("pair_verdict", pairs=lines))) or {}
        by_i = {int(v["i"]): v for v in (j.get("verdicts") or []) if isinstance(v, dict) and str(v.get("i", "")).isdigit()}
        for i, (b, link) in enumerate(undecided):
            v = by_i.get(i + 1, {})
            verdict, conf = str(v.get("verdict", "")), _f(v.get("confidence"))
            if verdict == "same_slot_equal":
                out.append(Conflict(a.id, b.id, "SUPPORTS", link * conf, None, {"via": "llm_pair"}))
            elif verdict == "same_slot_different":
                out.append(_decide(a, b, False, link, conf, via="llm_pair"))
            else:
                out.append(Conflict(a.id, b.id, "UNRELATED"))
    else:
        out += [Conflict(a.id, b.id, "UNKNOWN") for b, _ in undecided]
    return out


def _f(x, d=0.5):
    try:
        return min(1.0, max(0.0, float(x)))
    except Exception:
        return d


def _decide(a: CR, b: CR, compatible: bool, link: float, slot_conf: float, via: str = "rule") -> Conflict:
    if compatible:
        return Conflict(a.id, b.id, "SUPPORTS", link * slot_conf, None, {"via": via})
    f = {"via": via, "event_claim": a.tau_event, "event_other": b.tau_event, "link_conf": link}
    mutable = (a.fact.mutability != "static") and (b.fact.mutability != "static")
    if a.tau_event and b.tau_event and a.tau_event != b.tau_event and mutable:
        return Conflict(a.id, b.id, "STATE_UPDATE", 0.0, Sem.STATE_UPDATE, f)      # different valid times => not a conflict
    return Conflict(a.id, b.id, "CONTRADICTION", link * slot_conf, Sem.CONTRADICTION, f)
