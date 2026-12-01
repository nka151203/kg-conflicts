"""Offline tests (no LLM / no network). Run: python -m tests.test_kg  (or pytest)."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from doc_tkg.entities import EntityLinker
from doc_tkg.kg import DocTKG
from doc_tkg.ripple import ripple
from doc_tkg.schema import Revision, Sem
from doc_tkg.wikitext import parse_revision_text

R1 = """{{Infobox club
| coach = [[Alice Smith]]
}}
[[Alice Smith]] is the current head coach of [[FC Foo]]. The club won 12 titles by 2015.
Under [[Alice Smith]], FC Foo reached the final in 2019. The stadium opened in 1950."""
R2 = R1.replace("| coach = [[Alice Smith]]", "| coach = [[Bob Jones]]").replace("[[Alice Smith]] is the current", "[[Bob Jones]] is the current")
R3 = R2.replace("12 titles by 2015.", "12 titles by 2015.<ref>{{cite journal|doi=10.1/abc|title=T}}</ref>").replace("12 titles by 2015", "14 titles by 2015")
R4 = R1


def build():
    kg = DocTKG()
    for i, (t, c) in enumerate([(R1, ""), (R2, "new coach"), (R3, ""), (R4, "rv vandalism")], 1):
        kg.add_revision("FC Foo", Revision(f"r{i}", f"202{i}-01-01", f"u{i}", t, c))
    return kg


def sems(kg, rev):
    return {kg.claims[t.new].text: t.edge for t in kg.transitions if t.rev_to == rev and t.sem}


def test_state_update_on_volatile_slot():
    s = sems(build(), "r2")
    assert s["coach: Bob Jones"] == "UPDATES" and s["Bob Jones is the current head coach of FC Foo."] == "UPDATES"


def test_source_backed_correction():
    assert sems(build(), "r3")["The club won 14 titles by 2015."] == "CORRECTS"


def test_revert_detected():
    s = sems(build(), "r4")
    assert s["The club won 12 titles by 2015."] == "REVERTS" and s["coach: Alice Smith"] == "REVERTS"


def test_contradiction_without_citation_or_time():
    kg = DocTKG()
    kg.add_revision("X", Revision("a", "1", text="The tower is 300 m tall and was built in Paris."))
    kg.add_revision("X", Revision("b", "2", text="The tower is 330 m tall and was built in Paris."))
    assert [t.sem for t in kg.transitions if t.kind == "REVISES"] == [Sem.CONTRADICTION]


def test_event_time_makes_state_update():
    kg = DocTKG()
    kg.add_revision("X", Revision("a", "1", text="The population was 100 in 2010."))
    kg.add_revision("X", Revision("b", "2", text="The population was 120 in 2020."))
    t = [t for t in kg.transitions if t.kind == "REVISES"][0]
    assert t.sem == Sem.STATE_UPDATE and t.features["event_new"] == 2020


def test_refinement_has_no_semantic_edge():
    kg = DocTKG()
    kg.add_revision("X", Revision("a", "1", text="Bacillus forms spores."))
    kg.add_revision("X", Revision("b", "2", text="Bacillus forms resistant spores under stress."))
    t = [t for t in kg.transitions if t.kind == "REVISES"][0]
    assert t.sem is None


def test_ripple_flags_stale_dependent_claim():
    kg = DocTKG()
    kg.add_revision("FC Foo", Revision("r1", "1", text=R1))
    kg.add_revision("FC Foo", Revision("r2", "2", text=R2))
    al = ripple(kg, "FC Foo")
    assert any("Under Alice Smith" in a.text and a.risk == 1.0 for a in al)
    assert not any(a.text.startswith("Bob Jones is the current") for a in al)


def test_provenance_trace():
    kg = build()
    t = next(t for t in kg.transitions if t.edge == "CORRECTS")
    e = kg.explain(t)
    assert e["new"]["citations"] == ["doi:10.1/abc"] and e["new"]["revision"] == "r3" and e["old"]["revision"] == "r2"


def test_entity_disambiguation():
    L = EntityLinker()
    L.link_target("Mercury (planet)", "Mercury")
    assert L.resolve("Mercury")[0] == "mercury (planet)"
    assert L.resolve("Mercury (element)")[0] == "mercury (element)"
    assert L.resolve("Homo antecessor")[0] == "homo antecessor"


def test_infobox_and_table_nodes():
    parts = parse_revision_text("{{Infobox x\n| a = 1\n}}\n{| class=wikitable\n! Y !! C\n|-\n| 2019 || [[A]]\n|}\nText here.")
    kinds = {c.kind for _, cs in parts for c in cs}
    assert kinds == {"infobox", "table", "sentence"}


def test_graph_schema_edges():
    kg = build()
    kg.add_revision("FC Foo", Revision("r5", "2025", text="The stadium opened in 1950."))   # drops claims -> removed_in
    rels = {d["rel"] for _, _, d in kg.g.edges(data=True)}
    assert {"has_revision", "has_section", "contains_claim", "grounded_in", "mentions_entity", "supported_by",
            "UPDATES", "CORRECTS", "REVERTS", "REVISES", "SAME", "introduced_in", "removed_in"} <= rels


class FakeLLM:
    """Deterministic stand-in: one triple per 'population of Foo City was N in YEAR' sentence in the prompt TEXT."""
    def __init__(self): self.calls = 0
    def complete(self, prompt):
        import json, re
        self.calls += 1
        text = prompt.split("TEXT:\n", 1)[1]
        tr = [{"subject": "Foo City", "predicate": "population", "object": n, "quote": f"population of Foo City was {n} in {y}",
               "year": int(y), "mutability": "volatile", "single_valued": True}
              for n, y in re.findall(r"population of Foo City was ([\d,]+) in (\d{4})", text)]
        return json.dumps({"triples": tr})
    def map(self, ps): return [self.complete(p) for p in ps]


def test_chunk_overlap_token_windows():
    from doc_tkg.chunk import chunk_by_tokens, TOKEN_RE
    txt = " ".join(f"w{i}" for i in range(100))
    ch = chunk_by_tokens(txt, max_tokens=40, overlap=10)
    assert len(ch) == 3 and all(c["n_tokens"] <= 40 for c in ch)
    a, b = TOKEN_RE.findall(ch[0]["text"]), TOKEN_RE.findall(ch[1]["text"])
    assert a[-10:] == b[:10]                       # consecutive windows share exactly `overlap` tokens
    assert txt[ch[1]["start"]:ch[1]["end"]] == ch[1]["text"]
    assert len(chunk_by_tokens("short text", 40, 10)) == 1


def test_triple_layer_update_and_dedup():
    from doc_tkg.triples import TripleExtractor
    kg = DocTKG(triples=TripleExtractor(FakeLLM(), None, max_tokens=40, overlap=12))
    kg.add_revision("Foo City", Revision("a", "2020", "u", "The population of Foo City was 1,000 in 2010. " + "Filler words here. " * 30))
    kg.add_revision("Foo City", Revision("b", "2021", "u", "The population of Foo City was 2,000 in 2020. " + "Filler words here. " * 30))
    trips = [n for n, d in kg.g.nodes(data=True) if d["type"] == "Triple"]
    assert len(trips) == 2
    preds = {d["name"] for n, d in kg.g.nodes(data=True) if d["type"] == "Predicate"}; assert preds == {"population"}
    ch = [t for t in kg.triple_transitions if t.kind == "CHANGED"]
    assert len(ch) == 1 and ch[0].sem == Sem.STATE_UPDATE and ch[0].old != ch[0].new
    d = kg.revision_diff("Foo City", "a", "b")
    assert "STATE_UPDATE" not in d.render() and "UPDATES" in d.render()


def test_entity_merging_surface_and_cosine():
    from doc_tkg.entities import EntityLinker
    L = EntityLinker()
    a, _ = L.link_target("T-cell"); b, _ = L.link_target("T cell"); c, _ = L.link_target("t_cell")
    assert a == b == c and len(L.entities) == 1                 # case / punctuation / underscore variants collapse
    vecs = {"stem cell": [1, 0, 0], "stem cells": [0.9999, 0.0141, 0], "stem cell niche": [0.8, 0.6, 0]}
    L2 = EntityLinker(embed_fn=lambda xs: [vecs.get(x, [0, 0, 1]) for x in xs], embed_threshold=0.99)
    k1, _ = L2.link_target("Stem cell"); k2, _ = L2.link_target("Stem cells"); k3, _ = L2.link_target("Stem cell niche")
    assert k1 == k2 and k3 != k1                                # cosine > 0.99 merges, 0.8 does not
    assert L2.canon("stem cells") == "stem cell"


def test_entity_nodes_merged_in_graph():
    kg = DocTKG()
    kg.add_revision("P", Revision("a", "", "", "[[T-cell]] is studied. [[T cell]] helps."))
    ents = [n for n, d in kg.g.nodes(data=True) if d["type"] == "Entity"]
    assert len(ents) == 1


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for f in fns:
        f(); print("ok ", f.__name__)
    print(f"{len(fns)} passed")
