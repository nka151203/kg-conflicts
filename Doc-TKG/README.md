# Doc-TKG — Document-Grounded Temporal Knowledge Graph

Implementation of `docs/kg_idea.md`. The KG library is independent of any benchmark; `wikistar_eval.py` and
`wikicollide_eval.py` are thin adapters that call into it.

## KG library (`doc_tkg/`)
| Module | Role (kg_idea.md) |
|---|---|
| `schema.py` | `Revision`, `Fact` (S/attribute/O + event_year + mutability), `CR` (claim record: tau_rev + tau_event), `Transition`, the 4 `Sem` classes → edges UPDATES / CONTRADICTS / CORRECTS / REVERTS |
| `wikitext.py` | revision → sections (hierarchy) → infobox rows, wikitable rows, sentence claims; citations (DOI/PMID-keyed), wikilinks, quantities |
| `entities.py` | `EntityLinker`: canonical id = Wikipedia title; alias table; qualifier-aware disambiguation (`Mercury (planet)` ≠ `Mercury (element)`); optional embedding fallback (`embed_fn`) |
| `extract.py` | `RuleExtractor` (infobox slots, event years, mutability cues) only (no per-sentence LLM fact extraction any more; semantic facts = the triple layer) |
| `transitions.py` | entity-/slot-aware claim alignment across consecutive revisions; classification into STATE_UPDATE / CONTRADICTION / SOURCE_BACKED_CORRECTION / EDITORIAL_REVERT_NOISE (+ plain REVISES = refinement) |
| `kg.py` | `DocTKG`: multi-revision, multi-document graph (Document→Revision/Section→Claim→Span→Citation, Claim→Entity, entity_relation, transition edges, introduced_in/removed_in), `revision_diff`, `explain` (provenance), `save` |
| `ripple.py` | multi-hop ripple reasoning: after a state change, flag dependent claims of the latest revision (risk decays with hops, higher if they still mention the old value/entity) |
| `conflict.py` | cross-document conflict detection: same linked subject + attribute/value comparison → SUPPORTS / CONTRADICTION / STATE_UPDATE |
| `prompts.py` | **all KG prompts** (fact extraction, transition adjudication, pair verdict) — edit here / pass a custom `Prompts()` |

```python
from doc_tkg.kg import DocTKG; from doc_tkg.schema import Revision; from doc_tkg.ripple import ripple
kg = DocTKG()                                   # rule-only, no LLM
for r in revisions: kg.add_revision("Page", Revision(r.id, r.timestamp, r.author, r.wikitext, r.comment))
kg.transitions; kg.explain(kg.transitions[i]); ripple(kg, "Page"); kg.save("kg.json")
# triples (LLM) + adjudication of ambiguous transitions:
kg = DocTKG(triples=TripleExtractor(llm, Embedder()), llm=llm, adjudicate=True)
```
Tests (offline, fake-free): `python -m tests.test_kg`.

## Visualise the KG (`doc_tkg/viz.py`)
```bash
python -m doc_tkg.viz demo results/demo_kg.html                     # synthetic 4-revision example
python -m doc_tkg.viz wikistar results/row3.html --row 3            # one WikiSTAR-Bench row
# in code: from doc_tkg.viz import render; render(kg, "kg.html", ripple_alerts=ripple(kg, "Page"))
```
Self-contained HTML (no CDN). *Timeline*: lane per document, column per revision, claim boxes, transition edges coloured
UPDATES / CONTRADICTS / CORRECTS / REVERTS, ripple alerts outlined in orange; click a claim/edge for provenance, click an entity chip to
highlight its claims. *Graph*: force-directed node/edge view with node-type filters.

## Neo4j (`doc_tkg/neo4j_store.py`)
```bash
uv venv .venv --python 3.12 && uv pip install --python .venv/bin/python -r requirements.txt   # project venv
docker compose up -d                                   # local Neo4j 5, Browser http://localhost:7474 (neo4j / doctkg-dev-pass)
export NEO4J_PASSWORD=doctkg-dev-pass                  # or put NEO4J_URI / NEO4J_USER / NEO4J_PASSWORD in .env
.venv/bin/python -m doc_tkg.neo4j_store demo --name demo --clear      # load a KG under namespace `demo`
.venv/bin/python -m doc_tkg.neo4j_store queries --name demo           # canned Cypher queries (see QUERIES in the module)
.venv/bin/python -m doc_tkg.neo4j_store demo --cypher out.cypher      # no server: write a Cypher script
```
In code: `export(kg, name="page", ripple_alerts=ripple(kg, "Page"), clear=True)`. Node type → label, `rel` → upper-case relationship type
(UPDATES, CONTRADICTS, CORRECTS, REVERTS, REVISES, SAME, MENTIONS_ENTITY, SUPPORTED_BY, …); `kg` property = namespace.
In Neo4j Browser: `MATCH (n {kg:'demo'})-[r]->(m) RETURN n,r,m`.

## Evaluation focus
Doc-TKG is currently evaluated on **WikiSTAR-Bench only**. WIKICOLLIDE (`wikicollide_eval.py`) is paused: it is a cross-article,
single-snapshot task outside the one-entity/multi-revision scope; its code is kept but not run by default. KPR is not used.

## Benchmark adapters
```bash
python run_benchmarks.py --dry-run --limit 20                              # no API
python run_benchmarks.py --limit 10                                        # small real run
python run_benchmarks.py --benchmark wikistar --limit 0 --methods rules    # full WikiSTAR, 0 tokens
```
Fill `.env` (`LLM_BASE_URL`, `LLM_MODEL_NAME`, `LLM_API_KEY`). Outputs in `results/` (git-ignored).

## Not implemented / honest limits
- Entity ids are Wikipedia titles; no Wikidata QID lookup (needs network). Embedding fallback is wired but off by default.
- Event time = year granularity; `tau_event` from text/LLM. Citation "authority" (source reliability) is not modelled.
- `SOURCE_BACKED_CORRECTION` = value change + newly added citation (any citation); it does not verify the source supports the new value.
- Rule thresholds (alignment 0.4, etc.) are untuned. Span provenance stores the raw sentence, not character offsets.
- WIKICOLLIDE adapter evidence = CLAIRE's recorded retrieval (`agent_trace`, label-leaking actions excluded).

## Triple layer (section → overlapping chunks → triples)
Optional (`DocTKG(triples=TripleExtractor(llm, Embedder()))`; benchmark method `doctkg_t`).
- Smallest unit = section. `chunk.py` cuts the section's plain text into token windows (`--chunk-tokens 400`, `--overlap-tokens 60`); consecutive windows share the overlap (MiniRAG-style).
- `triples.py`: one LLM call per chunk → `(subject, predicate, object)` + quote, year, mutability, single_valued. Predicates are an open vocabulary, merged into canonical predicates by embedding cosine (`embed.py`; set `EMBEDDING_*` in `.env`, otherwise local all-MiniLM-L6-v2 (fastembed, ONNX) is used, threshold 0.75).
- Graph: `Section -has_chunk-> Chunk <-asserted_in- Triple -has_subject/has_object/has_predicate-> Entity|Value / Predicate`, `Triple -holds_in-> Revision`, `Triple -supported_by-> Citation`. Duplicate triples (overlap, other revisions) share one node.
- Diff per slot (subject, predicate): ADDED / REMOVED / CHANGED (+ UPDATES / CONTRADICTS / CORRECTS / REVERTS on Triple→Triple edges); `CONFLICTS_WITH` when one single-valued slot holds two values in the same revision.
