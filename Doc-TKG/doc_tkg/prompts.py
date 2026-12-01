"""All LLM prompts used by the Doc-TKG pipeline itself (benchmark adapters have their own).

Edit freely: pass a custom `Prompts()` to DocTKG / TripleExtractor. Templates use $placeholders
(string.Template) so JSON braces never need escaping.
"""
from dataclasses import dataclass
from string import Template

EXTRACT_TRIPLES = """You are building a temporal knowledge graph from one section of a Wikipedia article.
Article: "$doc"    Section: "$section"

Extract EVERY factual (subject, predicate, object) triple that the TEXT below states.
- subject: full entity name (resolve pronouns and phrases like "the species" using the article title).
- predicate: short lowercase relation name, 1-4 words (e.g. "discovered by", "population", "regulates", "located in").
- object: an entity name OR a literal value exactly as written (number with unit, date, short phrase).
- quote: the shortest exact substring of the TEXT that supports the triple (max 25 words).
- year: the year the fact holds / happened (integer) or null.
- mutability: "static" (never changes once true), "slow" or "volatile" (changes often: counts, records, office holders).
- single_valued: true if a subject can have only ONE value of this predicate at a time (population, capital, birth year, current head); false if several values can coexist (regulates, includes, member of, cites).
Skip opinions, section headings and pure navigation text. One sentence may yield several triples.

Return ONLY JSON: {"triples": [{"subject": ..., "predicate": ..., "object": ..., "quote": ..., "year": ..., "mutability": ..., "single_valued": ...}]}

TEXT:
$text
"""

ADJUDICATE_TRANSITION = """Two versions of the same claim from a Wikipedia article history differ in value.
Decide what kind of change this is. Classes:
- STATE_UPDATE: the world changed; both values were valid at different times.
- CONTRADICTION: the two values cannot both be true for the same time period; nothing resolves it.
- SOURCE_BACKED_CORRECTION: the new version fixes the old one and a source supports the fix.
- EDITORIAL_REVERT_NOISE: vandalism, revert, or formatting churn; no real change of knowledge.
- REFINEMENT: same fact reworded or elaborated; values agree.

OLD (revision $old_rev, $old_time): $old
NEW (revision $new_rev, $new_time, author $author, edit summary "$comment"): $new
Citations added: $cites_added | removed: $cites_removed
Rule-based guess: $guess

Return ONLY JSON: {"class": "<one of the classes>", "rationale": "<one sentence>"}
"""

PAIR_VERDICT = """For each numbered pair, decide whether FACT A and FACT B talk about the SAME property of the SAME real-world entity,
and if so whether their values agree.
Verdicts: "same_slot_equal" | "same_slot_different" | "different_slot".
Be strict about entities (same name but different entity => different_slot) and about time (different years => still same_slot_different; time is handled elsewhere).

Return ONLY JSON: {"verdicts": [{"i": <pair number>, "verdict": ..., "confidence": <0-1>}]}

$pairs
"""


@dataclass
class Prompts:
    extract_triples: str = EXTRACT_TRIPLES
    adjudicate_transition: str = ADJUDICATE_TRANSITION
    pair_verdict: str = PAIR_VERDICT

    def render(self, name: str, **kw) -> str:
        return Template(getattr(self, name)).safe_substitute(**kw)
