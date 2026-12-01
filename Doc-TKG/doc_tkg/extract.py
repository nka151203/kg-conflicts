"""Rule-based claim facts (no LLM): infobox slots, event year (tau_event), mutability cues.
Semantic facts come from the triple layer (triples.py), not from a separate per-sentence LLM extraction."""
from __future__ import annotations

import re

from .schema import Fact
from .wikitext import extract_years

VOLATILE = re.compile(r"\b(currently|current|as of|incumbent|serves? as|serving as|is the (?:current )?(?:head|president|ceo|chairman|coach|manager|leader|owner)|"
                      r"population|ranked|ranking|champion|record|latest|so far|to date|largest|tallest|head coach|manager)\b", re.I)
STATIC = re.compile(r"\b(born|died|founded|established|discovered|invented|was (?:built|written|published|released)|first (?:described|observed)|in \d{4},)\b", re.I)


def norm_text(s: str) -> str:
    return re.sub(r"[^\w]+", " ", s.casefold()).strip()


VOLATILE_ATTR = re.compile(r"(coach|manager|president|ceo|chair|leader|owner|champion|population|rank|record|current|incumbent|mayor|governor|captain|director|headquarters|members|employees|revenue|price)", re.I)


def guess_mutability(text: str, attribute: str | None = None) -> str:
    if attribute and VOLATILE_ATTR.search(attribute):
        return "volatile"
    if VOLATILE.search(text):
        return "volatile"
    if STATIC.search(text):
        return "static"
    return "slow"


def event_year(text: str) -> int | None:
    ys = extract_years(text)
    return max(ys) if ys else None


class RuleExtractor:
    """Deterministic: infobox rows give (article, attribute, value); sentences give time + mutability cues."""

    def extract(self, doc: str, section: str, claims, hint: str = "") -> list[Fact]:
        out = []
        for c in claims:
            if c.kind == "reference":   # bibliography item: its year is a publication year, not an event time
                out.append(Fact(mutability="static"))
                continue
            f = Fact(event_year=event_year(c.text), mutability=guess_mutability(c.text, c.attribute))
            if c.kind == "infobox":
                f.subject, f.attribute, f.obj = doc, c.attribute, c.value
            out.append(f)
        return out
