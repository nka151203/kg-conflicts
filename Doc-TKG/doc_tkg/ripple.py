"""Multi-hop ripple reasoning (kg_idea.md §4 'Hiệu ứng lan truyền').

When a claim's state changes (UPDATES / CORRECTS), claims that depend on it - reachable through shared
Entity nodes or entity_relation edges - in the *latest* revision are flagged for re-verification.
Risk decays with hop distance and is higher when the dependent claim still mentions the OLD value/entity.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import networkx as nx

from .extract import norm_text
from .schema import Sem


@dataclass
class RippleAlert:
    claim: str
    text: str
    hop: int
    risk: float
    via: list = field(default_factory=list)   # entity path
    cause: str = ""                            # id of the changed claim
    reason: str = ""


def ripple(kg, doc: str, sems=(Sem.STATE_UPDATE, Sem.SOURCE_BACKED_CORRECTION), max_hops: int = 2, decay: float = 0.5):
    latest = set(kg.latest(doc).claim_ids)
    # entity <-> claim adjacency restricted to the latest revision, plus entity_relation edges
    adj = nx.Graph()
    for cid in latest:
        for _, e, d in kg.g.out_edges(cid, data=True):
            if d.get("rel") == "mentions_entity":
                adj.add_edge(cid, e)
    for u, v, d in kg.g.edges(data=True):
        if d.get("rel") == "entity_relation" and d.get("claim") in latest:
            adj.add_edge(u, v)
    changed = {t.new for t in kg.transitions if t.sem in sems and t.new}
    alerts: dict[str, RippleAlert] = {}
    for t in kg.transitions:
        if t.sem not in sems or not t.new or kg.claims[t.new].doc != doc:
            continue
        old, new = kg.claims[t.old], kg.claims[t.new]
        if new.id not in latest:
            continue
        old_only = (set(old.entity_keys) - set(new.entity_keys))
        old_vals = {q for q in old.quantities if q not in new.quantities} | {str(y) for y in old.years if y not in new.years}
        seeds = [f"ent:{k}" for k in set(new.entity_keys) | old_only if f"ent:{k}" in adj]
        for s in seeds:
            lengths = nx.single_source_shortest_path_length(adj, s, cutoff=2 * max_hops)
            for node, dist in lengths.items():
                if not node.startswith("claim:") or node in changed or node not in latest:
                    continue
                hop = (dist + 1) // 2
                if hop < 1 or hop > max_hops:
                    continue
                c = kg.claims[node]
                stale = any(v in norm_text(c.text).split() or v in c.text for v in old_vals) or any(
                    kg.linker.entities.get(k, {}).get("name", k).casefold() in c.text.casefold() for k in old_only)
                risk = (decay ** (hop - 1)) * (1.0 if stale else 0.5)
                a = alerts.get(node)
                if a is None or risk > a.risk:
                    path = nx.shortest_path(adj, s, node)
                    alerts[node] = RippleAlert(node, c.text, hop, round(risk, 3), [p for p in path if p.startswith("ent:")],
                                               new.id, "mentions old value/entity" if stale else "shares entity with changed claim")
    return sorted(alerts.values(), key=lambda a: (-a.risk, a.hop))
