"""Core data model of Doc-TKG (kg_idea.md §2-3): revisions, claims, facts, transitions."""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class Sem(str, Enum):
    """The four semantic transitions of kg_idea.md §2 (Output 2)."""
    STATE_UPDATE = "STATE_UPDATE"                    # valid change over time (event_time_new > event_time_old)
    CONTRADICTION = "CONTRADICTION"                  # incompatible values, same validity period
    SOURCE_BACKED_CORRECTION = "SOURCE_BACKED_CORRECTION"  # fix backed by a (new) citation
    EDITORIAL_REVERT_NOISE = "EDITORIAL_REVERT_NOISE"      # revert / vandalism / formatting-only


# kg_idea.md §3 "Temporal Transition Edges": UPDATES / CONTRADICTS / CORRECTS / REVERTS
SEM_EDGE = {Sem.STATE_UPDATE: "UPDATES", Sem.CONTRADICTION: "CONTRADICTS",
            Sem.SOURCE_BACKED_CORRECTION: "CORRECTS", Sem.EDITORIAL_REVERT_NOISE: "REVERTS"}


@dataclass
class Revision:
    rev_id: str
    timestamp: str = ""   # revision_time (tau_rev), ISO-8601
    author: str = ""
    text: str = ""        # wikitext
    comment: str = ""     # edit summary


@dataclass
class Fact:
    """Atomic claim (S, attribute, O) + event time + fact mutability."""
    subject: str | None = None
    subject_desc: str | None = None
    attribute: str | None = None
    obj: str | None = None
    event_year: int | None = None      # tau_event (year granularity)
    mutability: str = "slow"           # static | slow | volatile


@dataclass
class CR:
    """Claim record = the python-side view of a Claim node."""
    id: str
    doc: str
    rev_id: str
    rev_index: int
    section: str
    kind: str                           # sentence | infobox | table
    text: str
    norm: str
    entity_keys: list = field(default_factory=list)
    citations: dict = field(default_factory=dict)   # citation key -> academic flag
    quantities: list = field(default_factory=list)
    years: list = field(default_factory=list)
    fact: Fact = field(default_factory=Fact)
    tau_rev: str = ""
    tau_event: int | None = None
    subject_key: str | None = None
    object_key: str | None = None
    link_conf: float = 1.0


@dataclass
class Transition:
    kind: str                           # SAME | REVISES | MOVED | ADDED | REMOVED
    old: str | None = None
    new: str | None = None
    sem: Sem | None = None              # None = refinement / no value change
    confidence: float = 1.0
    features: dict = field(default_factory=dict)
    rev_from: str | None = None
    rev_to: str | None = None

    @property
    def edge(self) -> str | None:
        return SEM_EDGE.get(self.sem) if self.sem else None


@dataclass
class TripleTransition:
    """Change of one (subject, predicate) slot between two revisions, at triple level."""
    kind: str                           # ADDED | REMOVED | CHANGED
    old: str | None = None              # Triple node id
    new: str | None = None
    sem: Sem | None = None
    confidence: float = 0.8
    features: dict = field(default_factory=dict)
    rev_from: str | None = None
    rev_to: str | None = None

    @property
    def edge(self) -> str | None:
        return SEM_EDGE.get(self.sem) if self.sem else None
