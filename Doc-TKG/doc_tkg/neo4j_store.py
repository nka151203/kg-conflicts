"""Persist / query a DocTKG in Neo4j.

Mapping: node type -> Neo4j label (Document, Revision, Section, Claim, Span, Entity, Citation);
networkx edge `rel` -> relationship type, upper-cased (HAS_REVISION, CONTAINS_CLAIM, MENTIONS_ENTITY, SUPPORTED_BY,
GROUNDED_IN, CITES, ENTITY_RELATION, INTRODUCED_IN, REMOVED_IN, SAME, REVISES, UPDATES, CONTRADICTS, CORRECTS, REVERTS).
Every node/relationship carries `kg` (namespace) so several KGs can live in one database; `uid` = "<kg>|<id>".

  from doc_tkg.neo4j_store import export; export(kg, name="fc_foo", ripple_alerts=ripple(kg, "FC Foo"))
  python -m doc_tkg.neo4j_store demo --name demo --clear          # load the demo KG
  python -m doc_tkg.neo4j_store demo --cypher out.cypher          # no server: write a Cypher script instead
  python -m doc_tkg.neo4j_store queries --name demo                # run the canned queries below
Connection: NEO4J_URI (bolt://localhost:7687), NEO4J_USER (neo4j), NEO4J_PASSWORD - env or Doc-TKG/.env.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys

LABELS = {"Document", "Revision", "Section", "Claim", "Span", "Entity", "Citation"}
_PRIM = (str, int, float, bool)

QUERIES = {
    # ---- transitions (kg_idea §2: the 4 semantic classes) ----
    "1. Semantic transitions: UPDATES / CONTRADICTS / CORRECTS / REVERTS":
        "MATCH (a:Claim {kg:$kg})-[r:UPDATES|CONTRADICTS|CORRECTS|REVERTS]->(b:Claim) "
        "RETURN type(r) AS edge, a.rev_id AS from_rev, b.rev_id AS to_rev, a.text AS old, b.text AS new, r.confidence AS conf "
        "ORDER BY to_rev, edge",
    "2. How many transitions of each kind?":
        "MATCH (:Claim {kg:$kg})-[r:SAME|REVISES|UPDATES|CONTRADICTS|CORRECTS|REVERTS]->(:Claim) "
        "RETURN type(r) AS edge, count(*) AS n ORDER BY n DESC",
    "3. Claims added / removed per revision":
        "MATCH (c:Claim {kg:$kg})-[r:INTRODUCED_IN|REMOVED_IN]->(rv:Revision) "
        "RETURN rv.rev_id AS revision, type(r) AS event, count(c) AS claims ORDER BY revision, event",
    # ---- provenance (kg_idea RQ3) ----
    "4. Source-backed corrections with their citations":
        "MATCH (a:Claim {kg:$kg})-[:CORRECTS]->(b:Claim)-[:SUPPORTED_BY]->(c:Citation) "
        "RETURN b.rev_id AS rev, a.text AS old, b.text AS new, c.key AS citation, c.academic AS academic",
    "5. Who reverted what, and with which edit summary?":
        "MATCH (a:Claim {kg:$kg})-[:REVERTS]->(b:Claim) MATCH (rv:Revision {kg:$kg, rev_id:b.rev_id}) "
        "RETURN rv.rev_id AS revision, rv.author AS author, rv.comment AS summary, a.text AS removed, b.text AS restored",
    "6. Evidence trail of one claim (claim -> span -> citation -> revision metadata)":
        "MATCH (c:Claim {kg:$kg})-[:GROUNDED_IN]->(s:Span) WHERE c.text CONTAINS 'titles' "
        "OPTIONAL MATCH (c)-[:SUPPORTED_BY]->(ci:Citation) MATCH (rv:Revision {kg:$kg, rev_id:c.rev_id}) "
        "RETURN c.rev_id AS rev, rv.tau_rev AS revision_time, rv.author AS author, c.text AS claim, s.raw AS wikitext_span, ci.key AS citation",
    "7. Editor activity by transition type":
        "MATCH (:Claim {kg:$kg})-[r:UPDATES|CONTRADICTS|CORRECTS|REVERTS]->(b:Claim) MATCH (rv:Revision {kg:$kg, rev_id:b.rev_id}) "
        "RETURN rv.author AS author, type(r) AS edge, count(*) AS n ORDER BY author, edge",
    # ---- entities / structure / time ----
    "8. Claims per entity (shared Entity nodes link versions)":
        "MATCH (e:Entity {kg:$kg})<-[:MENTIONS_ENTITY]-(c:Claim) "
        "RETURN e.name AS entity, count(c) AS claims, collect(DISTINCT c.rev_id) AS revisions ORDER BY claims DESC LIMIT 10",
    "9. Timeline of one entity across revisions":
        "MATCH (e:Entity {kg:$kg, name:'Alice Smith'})<-[:MENTIONS_ENTITY]-(c:Claim) "
        "RETURN c.rev_id AS rev, c.section AS section, c.text AS claim ORDER BY rev, claim",
    "10. Infobox slot history (attribute -> value per revision)":
        "MATCH (c:Claim {kg:$kg, kind:'infobox'}) RETURN c.attribute AS attribute, c.rev_id AS rev, c.object AS value, c.mutability AS mutability "
        "ORDER BY attribute, rev",
    "11. Mutable facts and their event time (tau_event) vs revision time (tau_rev)":
        "MATCH (c:Claim {kg:$kg}) WHERE c.mutability IN ['volatile'] "
        "RETURN c.rev_id AS rev, c.tau_rev AS tau_rev, c.tau_event AS tau_event, c.text AS claim ORDER BY rev",
    "12. Entity relations extracted from facts / infobox":
        "MATCH (a:Entity {kg:$kg})-[r:ENTITY_RELATION]->(b:Entity) RETURN a.name AS subject, r.attribute AS relation, b.name AS object, r.claim AS from_claim",
    "13. Lineage of each claim across revisions (REVISES/SAME backbone)":
        "MATCH p=(a:Claim {kg:$kg})-[:REVISES|SAME*1..6]->(b:Claim) "
        "WHERE NOT ()-[:REVISES|SAME]->(a) AND NOT (b)-[:REVISES|SAME]->() "
        "RETURN a.text AS first_text, [n IN nodes(p) | n.rev_id] AS revisions, b.text AS latest_text ORDER BY length(p) DESC LIMIT 10",
    # ---- ripple (kg_idea §4) ----
    "14. Ripple alerts: claims that may be stale after a state change (needs export with ripple_alerts)":
        "MATCH (c:Claim {kg:$kg}) WHERE c.ripple_risk IS NOT NULL "
        "RETURN c.ripple_risk AS risk, c.ripple_hop AS hop, c.text AS claim, c.ripple_reason AS reason ORDER BY risk DESC",
}


# Queries meant for the Neo4j Browser *graph* view (each returns paths). Load VISUAL_STYLE first (see grass()).
# $kg = namespace of the KG; $kg_ripple = namespace exported with ripple_alerts (see export(..., ripple_alerts=...)).
VISUAL = {
    "V1. Overview: every node except Spans, SAME edges hidden":
        "MATCH p=(a {kg:$kg})-[r]->(b {kg:$kg}) WHERE NOT a:Span AND NOT b:Span AND NOT type(r) = 'SAME' RETURN p",
    "V2. Claim evolution: all transition edges between claim versions (blue UPDATES, red CONTRADICTS, green CORRECTS, grey dashed-style REVERTS)":
        "MATCH p=(:Claim {kg:$kg})-[:REVISES|UPDATES|CONTRADICTS|CORRECTS|REVERTS]->(:Claim) RETURN p",
    "V3. Only the semantic transitions (kg_idea's 4 classes)":
        "MATCH p=(:Claim {kg:$kg})-[:UPDATES|CONTRADICTS|CORRECTS|REVERTS]->(:Claim) RETURN p",
    "V4. Lineage of one slot across revisions (infobox 'coach')":
        "MATCH p=(a:Claim {kg:$kg, kind:'infobox', attribute:'coach'})-[:REVISES|SAME|UPDATES|CONTRADICTS|CORRECTS|REVERTS*1..6]->(b:Claim) "
        "WHERE NOT ()-[:REVISES|SAME]->(a) RETURN p",
    "V5. Provenance of a correction: old claim -> new claim -> citation / span / entities, plus the revision that made it":
        "MATCH p=(a:Claim {kg:$kg})-[:CORRECTS]->(b:Claim)-[:SUPPORTED_BY|GROUNDED_IN|MENTIONS_ENTITY]->(x) "
        "MATCH (rv:Revision {kg:$kg, rev_id:b.rev_id}) RETURN p, rv",
    "V6. Entity hub: every claim mentioning one entity (shared Entity node links versions)":
        "MATCH p=(:Entity {kg:$kg, name:'Alice Smith'})<-[:MENTIONS_ENTITY]-(:Claim) RETURN p",
    "V7. Entity neighbourhood: claims of an entity and the other entities they mention":
        "MATCH p=(:Entity {kg:$kg, name:'Alice Smith'})<-[:MENTIONS_ENTITY]-(:Claim)-[:MENTIONS_ENTITY]->(:Entity) RETURN p",
    "V8. One revision snapshot (change 'r2' to any revision id)":
        "MATCH p=(:Section {kg:$kg, rev_id:'r2'})-[:CONTAINS_CLAIM]->(c:Claim)-[:MENTIONS_ENTITY|SUPPORTED_BY]->() RETURN p",
    "V9. Document skeleton: Document -> Revision / Section -> Claim":
        "MATCH p=(:Document {kg:$kg})-[:HAS_REVISION|HAS_SECTION|CONTAINS_CLAIM*1..3]->() RETURN p LIMIT 150",
    "V10. Ripple: old claim -UPDATES-> new claim, and via the OLD shared entity the claims flagged as possibly stale (uses $kg_ripple)":
        "MATCH (a:Claim {kg:$kg_ripple})-[u:UPDATES|CORRECTS]->(ch:Claim) "
        "MATCH p=(a)-[:MENTIONS_ENTITY]->(:Entity)<-[:MENTIONS_ENTITY]-(al:Claim) WHERE al.ripple_risk IS NOT NULL RETURN p, u, ch",
}


def visual_script(name: str, ripple_kg: str = "ripple_demo") -> str:
    return "\n\n".join(f"// {t}\n{q.replace('$kg_ripple', repr(ripple_kg)).replace('$kg', repr(name))};" for t, q in VISUAL.items()) + "\n"


def grass() -> str:
    """Neo4j Browser style sheet: colour/caption by label and by transition type."""
    node = {"Document": ("#6B7280", 70, "{title}"), "Revision": ("#9CA3AF", 60, "{rev_id}"), "Section": ("#0891B2", 60, "{title}"),
            "Claim": ("#2563EB", 100, "{text}"), "Span": ("#CBD5E1", 50, "{raw}"), "Entity": ("#EA580C", 70, "{name}"),
            "Citation": ("#16A34A", 70, "{key}")}
    rel = {"UPDATES": ("#2563EB", 5), "CONTRADICTS": ("#DC2626", 5), "CORRECTS": ("#16A34A", 5), "REVERTS": ("#6B7280", 5),
           "REVISES": ("#94A3B8", 2), "SAME": ("#E2E8F0", 1), "MENTIONS_ENTITY": ("#FDBA74", 1), "SUPPORTED_BY": ("#86EFAC", 2),
           "ENTITY_RELATION": ("#C2410C", 3)}
    out = ["node {\n  diameter: 50px;\n  color: #A5ABB6;\n  border-color: #9AA1AC;\n  border-width: 2px;\n  text-color-internal: #FFFFFF;\n  font-size: 10px;\n}",
           "relationship {\n  color: #A5ABB6;\n  shaft-width: 1px;\n  font-size: 8px;\n  padding: 3px;\n  text-color-external: #000000;\n  text-color-internal: #FFFFFF;\n  caption: \"<type>\";\n}"]
    for l, (c, d, cap) in node.items():
        txt = "#1F2937" if l in ("Span",) else "#FFFFFF"
        out.append(f"node.{l} {{\n  color: {c};\n  border-color: {c};\n  diameter: {d}px;\n  text-color-internal: {txt};\n  caption: \"{cap}\";\n  font-size: 9px;\n}}")
    for r, (c, w) in rel.items():
        out.append(f"relationship.{r} {{\n  color: {c};\n  shaft-width: {w}px;\n}}")
    return "\n\n".join(out) + "\n"


def run_visual(name: str, ripple_kg: str = "ripple_demo", uri=None, user=None, password=None):
    """Execute every VISUAL query and report how many nodes / relationships the graph view would draw."""
    drv = _driver(uri, user, password)
    with drv.session() as s:
        for t, q in VISUAL.items():
            g = s.run(q, kg=name, kg_ripple=ripple_kg).graph()
            print(f"  {len(g.nodes):>3} nodes {len(g.relationships):>3} rels  {t[:95]}")
    drv.close()


def _clean(v):
    if v is None:
        return None
    if isinstance(v, _PRIM):
        return v
    if isinstance(v, (list, tuple, set)):
        v = list(v)
        return v if all(isinstance(x, _PRIM) for x in v) and (not v or len({type(x) for x in v}) == 1) else json.dumps(v, default=str)
    return json.dumps(v, default=str, ensure_ascii=False)


def _props(d: dict) -> dict:
    out = {}
    for k, v in d.items():
        if k in ("type", "rel"):
            continue
        c = _clean(v)
        if c is not None:
            out[re.sub(r"\W", "_", k)] = c
    return out


def graph_rows(kg, name: str, ripple_alerts=None):
    rip = {a.claim: a for a in (ripple_alerts or [])}
    nodes, rels = [], {}
    for n, d in kg.g.nodes(data=True):
        label = d.get("type", "Node")
        if label not in LABELS:
            continue
        p = _props(d)
        p.update(id=n, kg=name)
        if n in rip:
            a = rip[n]
            p.update(ripple_risk=a.risk, ripple_hop=a.hop, ripple_reason=a.reason)
        nodes.append({"uid": f"{name}|{n}", "label": label, "props": p})
    for u, v, d in kg.g.edges(data=True):
        rt = re.sub(r"\W", "_", str(d.get("rel", "RELATED"))).upper()
        p = _props(d)
        p["kg"] = name
        rels.setdefault(rt, []).append({"s": f"{name}|{u}", "t": f"{name}|{v}", "props": p})
    return nodes, rels


# ------------------------------------------------------------------ offline Cypher script
def _lit(v):
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, list):
        return "[" + ", ".join(_lit(x) for x in v) + "]"
    return json.dumps(str(v), ensure_ascii=False)


def _map(p: dict) -> str:
    return "{" + ", ".join(f"`{k}`: {_lit(v)}" for k, v in p.items()) + "}"


def to_cypher(kg, name: str = "kg", ripple_alerts=None) -> str:
    nodes, rels = graph_rows(kg, name, ripple_alerts)
    L = [f"// Doc-TKG '{name}': {len(nodes)} nodes, {sum(map(len, rels.values()))} relationships"]
    L += [f"CREATE CONSTRAINT {l.lower()}_uid IF NOT EXISTS FOR (n:{l}) REQUIRE n.uid IS UNIQUE;" for l in sorted(LABELS)]
    for n in nodes:
        L.append(f"MERGE (n:{n['label']} {{uid: {_lit(n['uid'])}}}) SET n += {_map(n['props'])};")
    for rt, rows in rels.items():
        for r in rows:
            L.append(f"MATCH (a {{uid: {_lit(r['s'])}}}), (b {{uid: {_lit(r['t'])}}}) MERGE (a)-[r:{rt}]->(b) SET r += {_map(r['props'])};")
    return "\n".join(L) + "\n"


# ------------------------------------------------------------------ driver
def _driver(uri=None, user=None, password=None):
    import logging
    from neo4j import GraphDatabase
    logging.getLogger("neo4j.notifications").setLevel(logging.ERROR)   # "relationship type does not exist" noise
    from .llm import load_env
    load_env()
    uri = uri or os.environ.get("NEO4J_URI", "bolt://localhost:7687")
    user = user or os.environ.get("NEO4J_USER", "neo4j")
    password = password or os.environ.get("NEO4J_PASSWORD")
    if not password:
        sys.exit("NEO4J_PASSWORD is not set (env or Doc-TKG/.env). For docker-compose the default is 'doctkg-dev-pass'.")
    d = GraphDatabase.driver(uri, auth=(user, password))
    d.verify_connectivity()
    return d


def export(kg, name: str = "kg", uri=None, user=None, password=None, database=None, clear=False,
           ripple_alerts=None, batch: int = 500) -> dict:
    nodes, rels = graph_rows(kg, name, ripple_alerts)
    drv = _driver(uri, user, password)
    with drv.session(database=database) as s:
        for l in sorted(LABELS):
            s.run(f"CREATE CONSTRAINT {l.lower()}_uid IF NOT EXISTS FOR (n:{l}) REQUIRE n.uid IS UNIQUE").consume()
        if clear:
            s.run("MATCH (n {kg:$kg}) DETACH DELETE n", kg=name).consume()
        by_label = {}
        for n in nodes:
            by_label.setdefault(n["label"], []).append({"uid": n["uid"], "props": n["props"]})
        for label, rows in by_label.items():   # label is whitelisted (LABELS), so f-string is safe
            for i in range(0, len(rows), batch):
                s.run(f"UNWIND $rows AS r MERGE (n:{label} {{uid: r.uid}}) SET n += r.props", rows=rows[i:i + batch]).consume()
        for rt, rows in rels.items():          # rt is [A-Z0-9_]+ after sanitising
            for i in range(0, len(rows), batch):
                s.run(f"UNWIND $rows AS r MATCH (a {{uid: r.s}}), (b {{uid: r.t}}) MERGE (a)-[x:{rt}]->(b) SET x += r.props",
                      rows=rows[i:i + batch]).consume()
    drv.close()
    return {"kg": name, "nodes": len(nodes), "relationships": sum(map(len, rels.values())), "rel_types": {k: len(v) for k, v in rels.items()}}


def browser_script(name: str) -> str:
    """Queries with $kg replaced by a literal: paste straight into Neo4j Browser."""
    return "\n\n".join(f"// {t}\n{q.replace('$kg', repr(name))};" for t, q in QUERIES.items()) + "\n"


def run_queries(name: str, uri=None, user=None, password=None, database=None):
    drv = _driver(uri, user, password)
    with drv.session(database=database) as s:
        for title, q in QUERIES.items():
            print(f"\n## {title}")
            rows = [r.data() for r in s.run(q, kg=name)]
            if title.startswith("[graph]"):
                print(f"   {len(rows)} path(s) - run it in Neo4j Browser (Graph view)")
                continue
            if not rows:
                print("   (no rows)")
            for r in rows:
                print("  ", {k: (v if not isinstance(v, str) else v[:70]) for k, v in r.items()})
    drv.close()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("what", choices=["demo", "wikistar", "queries", "visual", "style"])
    ap.add_argument("--name", default=None, help="kg namespace inside Neo4j (default: demo / wikistar_row<N>)")
    ap.add_argument("--row", type=int, default=0)
    ap.add_argument("--clear", action="store_true", help="delete this namespace first")
    ap.add_argument("--cypher", default=None, help="write a Cypher script to this file instead of connecting")
    ap.add_argument("--print", dest="print_q", action="store_true", help="queries: print Browser-ready Cypher instead of running")
    ap.add_argument("--run", action="store_true", help="visual: execute the queries and print node/relationship counts")
    ap.add_argument("--ripple-kg", default="ripple_demo", help="visual: namespace that was exported with ripple alerts")
    a = ap.parse_args()
    if a.what == "style":
        return print(grass())
    if a.what == "visual":
        return run_visual(a.name or "demo", a.ripple_kg) if a.run else print(visual_script(a.name or "demo", a.ripple_kg))
    if a.what == "queries":
        return print(browser_script(a.name or "demo")) if a.print_q else run_queries(a.name or "demo")
    from .ripple import ripple
    from .viz import demo_kg, wikistar_kg
    kg = demo_kg() if a.what == "demo" else wikistar_kg(a.row)
    name = a.name or ("demo" if a.what == "demo" else f"wikistar_row{a.row}")
    doc = next(iter(kg.chain))
    alerts = ripple(kg, doc)
    if a.cypher:
        open(a.cypher, "w", encoding="utf-8").write(to_cypher(kg, name, alerts))
        print(f"wrote {a.cypher}")
    else:
        print(export(kg, name, clear=a.clear, ripple_alerts=alerts))


if __name__ == "__main__":
    main()
