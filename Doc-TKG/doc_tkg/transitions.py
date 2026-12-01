"""Claim alignment across revisions + semantic transition classification (kg_idea.md §2 Output 1-2).

align()    : entity-aware, slot-aware one-to-one alignment (same section first, then cross-section moves).
classify() : maps an aligned (old, new) pair to UPDATES / CONTRADICTS / CORRECTS / REVERTS, or to a plain
             REVISES (refinement) when no value changed. Rules only; ambiguous cases are flagged so the
             KG can optionally send them to the LLM adjudicator.
"""
from __future__ import annotations

import difflib
import re

from .extract import norm_text
from .schema import CR, Sem, Transition

_tok = lambda s: re.findall(r"\w+", s.casefold())  # noqa: E731
REVERT_WORDS = re.compile(r"\b(revert|reverted|rv|rvv|undo|undid|vandal|vandalism|rollback)\b", re.I)


def text_sim(a: str, b: str) -> float:
    ta, tb = _tok(a), _tok(b)
    if not ta or not tb:
        return 0.0
    if len(set(ta) & set(tb)) / len(set(ta) | set(tb)) < 0.25:
        return 0.0
    return difflib.SequenceMatcher(None, ta, tb, autojunk=False).ratio()


def same_slot(a: CR, b: CR) -> bool:
    if a.kind == "infobox" and b.kind == "infobox":
        return a.fact.attribute == b.fact.attribute
    if a.fact.attribute and a.fact.attribute == b.fact.attribute:
        return a.subject_key is not None and a.subject_key == b.subject_key
    return False


def pair_score(a: CR, b: CR) -> float:
    ts, slot = text_sim(a.text, b.text), same_slot(a, b)
    if not slot and ts < 0.45:
        return 0.0
    sa, sb = set(a.entity_keys), set(b.entity_keys)
    ej = 1.0 if not sa and not sb else len(sa & sb) / max(1, len(sa | sb))
    if slot:   # same (subject, attribute) slot: a strong identity signal regardless of the value text
        return 0.6 + 0.2 * ts + 0.1 * ej + (0.05 if a.section == b.section else 0.0)
    return 0.55 * ts + 0.25 * ej + (0.05 if a.section == b.section else 0.0)


def align(prev: list[CR], cur: list[CR], thr: float = 0.4):
    """Greedy one-to-one alignment. Returns [(i_prev, j_cur, score, moved)]."""
    out, up, uc = [], set(), set()
    for same_section in (True, False):
        cand = []
        for i, a in enumerate(prev):
            if i in up:
                continue
            for j, b in enumerate(cur):
                if j in uc or (a.section == b.section) != same_section:
                    continue
                s = pair_score(a, b)
                if s >= (thr if same_section else 0.7):   # moving across sections needs strong evidence
                    cand.append((s, i, j))
        for s, i, j in sorted(cand, reverse=True):
            if i in up or j in uc:
                continue
            up.add(i); uc.add(j); out.append((i, j, s, not same_section))
    return out


_NAME = re.compile(r"[A-Z][\w'\-]+(?:\s+(?:of|de|van|von|the|and)?\s*[A-Z][\w'\-]+)*")


def proper_names(text: str) -> set:
    """Capitalised name sequences (pseudo-entities for text without wikilinks); lone sentence-initial words dropped."""
    out = set()
    for m in _NAME.finditer(text):
        if m.start() == 0 and " " not in m.group(0):
            continue
        out.add(m.group(0).casefold())
    return out


def _replaced(a, b) -> bool:
    sa, sb = set(a), set(b)
    return bool(sa - sb) and bool(sb - sa)


def value_changed(old: CR, new: CR) -> bool:
    if same_slot(old, new) and old.fact.obj is not None and new.fact.obj is not None:
        return norm_text(old.fact.obj) != norm_text(new.fact.obj)
    return (_replaced(old.quantities, new.quantities) or _replaced(old.years, new.years)
            or _replaced(old.entity_keys, new.entity_keys) or _replaced(proper_names(old.text), proper_names(new.text)))


def classify(old: CR, new: CR, *, rev_comment: str = "", history: dict | None = None,
             moved: bool = False, score: float = 1.0) -> Transition:
    """history: {(doc, text) -> [CR ids in revisions older than the previous one]} for revert detection."""
    f = {"score": round(score, 3)}
    if old.text == new.text:
        return Transition("MOVED" if moved else "SAME", old.id, new.id, None, 1.0, f, old.rev_id, new.rev_id)
    kind = "REVISES"
    cites_add = sorted(set(new.citations) - set(old.citations))
    cites_del = sorted(set(old.citations) - set(new.citations))
    changed = value_changed(old, new)
    later = (old.tau_event is not None and new.tau_event is not None and new.tau_event > old.tau_event)
    revert_of = (history or {}).get((new.doc, new.text))
    formatting = norm_text(old.text) == norm_text(new.text)
    comment_flag = bool(REVERT_WORDS.search(rev_comment or ""))
    f.update(value_changed=changed, cites_added=cites_add, cites_removed=cites_del,
             event_old=old.tau_event, event_new=new.tau_event, mutability=new.fact.mutability,
             revert_of=revert_of[0] if revert_of else None, formatting_only=formatting, comment_flag=comment_flag)
    sem, conf, ambiguous = None, 0.8, False
    if formatting:
        sem, conf = Sem.EDITORIAL_REVERT_NOISE, 0.9
    elif revert_of:
        sem, conf = Sem.EDITORIAL_REVERT_NOISE, 0.9
    elif comment_flag and changed:
        sem, conf = Sem.EDITORIAL_REVERT_NOISE, 0.6
    elif changed:
        mut = new.fact.mutability
        if later and mut != "static":
            sem, conf = Sem.STATE_UPDATE, 0.85
        elif cites_add:
            sem, conf = Sem.SOURCE_BACKED_CORRECTION, 0.75
        elif mut == "volatile" and old.tau_event is None and new.tau_event is None:
            sem, conf, ambiguous = Sem.STATE_UPDATE, 0.5, True   # volatile fact, no time evidence, no citation
        else:
            sem, conf = Sem.CONTRADICTION, 0.7
    f["ambiguous"] = ambiguous
    return Transition(kind, old.id, new.id, sem, conf, f, old.rev_id, new.rev_id)
