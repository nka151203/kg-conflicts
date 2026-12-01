"""Doc-TKG: Document-Grounded Temporal Knowledge Graph (kg_idea.md §2-3).

Nodes : Document, Revision, Section, Claim, Span, Entity, Citation          (+ Table claims as kind=table/infobox)
Edges : has_revision, has_section, contains_claim, grounded_in, mentions_entity, supported_by,
        entity_relation (subject -> object entity, labelled by attribute),
        SAME / MOVED / REVISES (+ UPDATES | CONTRADICTS | CORRECTS | REVERTS) between claim versions,
        introduced_in / removed_in (claim lifecycle -> revision)
Two time axes per claim: tau_rev (revision time) and tau_event (event/valid time).
A single DocTKG can hold many documents (used by the WIKICOLLIDE adapter as a small corpus graph).
"""
from __future__ import annotations

import hashlib
import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field

import networkx as nx

from .entities import EntityLinker
from .extract import RuleExtractor, norm_text
from .llm import extract_json
from .prompts import Prompts
from .schema import CR, SEM_EDGE, Fact, Revision, Sem, Transition, TripleTransition
from .transitions import align, classify
from .triples import PredicateNormalizer, object_norm
from .wikitext import parse_revision_text, researcher_mentions


GENERIC_PRED = {"is", "is a", "are", "has", "have", "was", "include", "includes", "is an", "consists of", "contains"}


@dataclass
class _RevState:
    rev: Revision
    index: int
    claim_ids: list = field(default_factory=list)


class DocTKG:
    def __init__(self, extractor=None, linker: EntityLinker | None = None, llm=None,
                 prompts: Prompts | None = None, adjudicate: bool = False, triples=None):
        self.g = nx.MultiDiGraph()
        self.extractor = extractor or RuleExtractor()
        emb = getattr(triples, "embedder", None)
        self.linker = linker or EntityLinker(embed_fn=emb, embed_threshold=0.99)   # merge only identical / cosine > 0.99
        self.llm, self.prompts, self.adjudicate = llm, prompts or Prompts(), adjudicate
        self.chain: dict[str, list[_RevState]] = {}
        self.claims: dict[str, CR] = {}
        self.history: dict[tuple, list] = {}      # (doc, exact text) -> [(rev_index, claim_id)]
        self.transitions: list[Transition] = []
        # triple layer (optional): section -> chunks (token overlap) -> LLM triples -> canonical Triple nodes
        self.triples = triples                                    # TripleExtractor or None
        self.pred_norm = PredicateNormalizer(getattr(triples, "embedder", None))
        self.trip_rev: dict[tuple, dict] = {}                     # (doc, rev_index) -> {triple id: info}
        self.triple_transitions: list[TripleTransition] = []
        self.triple_conflicts: dict[tuple, list] = {}             # (doc, rev_index) -> [(slot, [triple ids])]

    # ------------------------------------------------------------------ build
    def add_revision(self, doc: str, rev: Revision, default_section: str = "(Top)") -> list[Transition]:
        g = self.g
        states = self.chain.setdefault(doc, [])
        idx = len(states)
        st = _RevState(rev, idx)
        dn, rn = f"doc:{doc}", f"rev:{doc}:{rev.rev_id}"
        g.add_node(dn, type="Document", title=doc)
        g.add_node(rn, type="Revision", rev_id=rev.rev_id, tau_rev=rev.timestamp, author=rev.author, comment=rev.comment, index=idx)
        g.add_edge(dn, rn, rel="has_revision")
        new_crs: list[CR] = []
        tsecs = []
        for path, claims in parse_revision_text(rev.text, default_section):
            sn = f"sec:{doc}:{rev.rev_id}:{path}"
            g.add_node(sn, type="Section", title=path, rev_id=rev.rev_id)
            g.add_edge(dn, sn, rel="has_section")
            facts = self.extractor.extract(doc, path, claims)
            tsecs.append((path, sn, [c for c in claims if c.kind == "sentence"]))
            for c, fact in zip(claims, facts):
                cid = f"claim:{doc}:{rev.rev_id}:{path}:{c.idx}"
                keys = []
                for tgt, lab in c.links:
                    k, _ = self.linker.link_target(tgt, lab)
                    if k not in keys:
                        keys.append(k)
                cr = CR(id=cid, doc=doc, rev_id=rev.rev_id, rev_index=idx, section=path, kind=c.kind, text=c.text,
                        norm=norm_text(c.text), entity_keys=keys, citations={x.key: x.academic for x in c.citations},
                        quantities=list(c.quantities), years=_years(c.text), fact=fact, tau_rev=rev.timestamp,
                        tau_event=fact.event_year)
                if fact.subject:
                    cr.subject_key, cr.link_conf = self.linker.resolve(fact.subject, fact.subject_desc)
                    if cr.subject_key not in keys:
                        keys.append(cr.subject_key)
                if fact.obj:
                    cr.object_key = self.linker.lookup(fact.obj)
                self._add_claim_nodes(cr, c, sn, rn)
                new_crs.append(cr); st.claim_ids.append(cid)
        states.append(st)
        if self.triples:
            cur_t = self._add_triples(doc, rev, idx, rn, tsecs)
            self.trip_rev[(doc, idx)] = cur_t
            self.triple_transitions += self._link_triples(doc, rev, idx, cur_t)
        self._merge_entity_nodes()
        trs = []
        if idx > 0:
            prev = [self.claims[i] for i in states[idx - 1].claim_ids]
            trs = self._link_versions(prev, new_crs, rev, idx)
        else:
            for cr in new_crs:
                trs.append(self._lifecycle("ADDED", None, cr, rev))
        for cr in new_crs:
            self.history.setdefault((cr.doc, cr.text), []).append((cr.rev_index, cr.id))
        self.transitions += trs
        return trs

    def _add_claim_nodes(self, cr: CR, c, sn: str, rn: str):
        g = self.g
        self.claims[cr.id] = cr
        g.add_node(cr.id, type="Claim", kind=cr.kind, text=cr.text, tau_rev=cr.tau_rev, tau_event=cr.tau_event,
                   mutability=cr.fact.mutability, subject=cr.fact.subject, attribute=cr.fact.attribute,
                   object=cr.fact.obj, rev_id=cr.rev_id, doc=cr.doc, section=cr.section, quantities=cr.quantities)
        g.add_edge(sn, cr.id, rel="contains_claim")
        g.add_node(f"span:{cr.id}", type="Span", raw=c.raw, rev_id=cr.rev_id, section=cr.section)
        g.add_edge(cr.id, f"span:{cr.id}", rel="grounded_in")
        for k in cr.entity_keys:
            e = self.linker.entities.get(k, {})
            g.add_node(f"ent:{k}", type="Entity", name=e.get("name", k), linked=e.get("linked", False))
            g.add_edge(cr.id, f"ent:{k}", rel="mentions_entity", role="subject" if k == cr.subject_key else "mention")
        for ck, ac in cr.citations.items():
            g.add_node(f"cit:{ck}", type="Citation", key=ck, academic=ac)
            g.add_edge(cr.id, f"cit:{ck}", rel="supported_by")
            g.add_edge(f"span:{cr.id}", f"cit:{ck}", rel="cites")
        if cr.subject_key and cr.object_key and cr.fact.attribute:
            g.add_edge(f"ent:{cr.subject_key}", f"ent:{cr.object_key}", rel="entity_relation", attribute=cr.fact.attribute, claim=cr.id)

    def _lifecycle(self, kind, old: CR | None, new: CR | None, rev: Revision, sem=None, feats=None) -> Transition:
        c = new or old
        self.g.add_edge(c.id, f"rev:{c.doc}:{rev.rev_id}", rel="introduced_in" if kind == "ADDED" else "removed_in")
        return Transition(kind, old.id if old else None, new.id if new else None, sem, 1.0, feats or {},
                          old.rev_id if old else None, new.rev_id if new else rev.rev_id)

    def _link_versions(self, prev, cur, rev: Revision, idx: int) -> list[Transition]:
        # claims restored from older revisions (not present in the immediately previous one) are reverts
        prev_texts = {c.text for c in prev}
        hist = {}
        for key, vs in self.history.items():
            older = [cid for ri, cid in vs if ri < idx - 1]
            if older and key[1] not in prev_texts:
                hist[key] = older
        trs, matched_p, matched_c = [], set(), set()
        for i, j, s, moved in align(prev, cur):
            matched_p.add(i); matched_c.add(j)
            t = classify(prev[i], cur[j], rev_comment=rev.comment, history=hist, moved=moved, score=s)
            if t.features.get("ambiguous") and self.adjudicate and self.llm:
                t = self._adjudicate(t, prev[i], cur[j], rev)
            self._emit(t)
            trs.append(t)
        for i, c in enumerate(prev):
            if i not in matched_p:
                trs.append(self._lifecycle("REMOVED", c, None, rev))
        for j, c in enumerate(cur):
            if j in matched_c:
                continue
            rv = hist.get((c.doc, c.text))
            if rv:  # re-introduction of text deleted earlier => editorial revert
                t = Transition("ADDED", rv[0], c.id, Sem.EDITORIAL_REVERT_NOISE, 0.8, {"revert_of": rv[0]}, self.claims[rv[0]].rev_id, c.rev_id)
                self._emit(t)
                self.g.add_edge(c.id, f"rev:{c.doc}:{rev.rev_id}", rel="introduced_in")
                trs.append(t)
            else:
                trs.append(self._lifecycle("ADDED", None, c, rev))
        return trs

    def _emit(self, t: Transition):
        self.g.add_edge(t.old, t.new, rel=t.kind, sem=t.sem.value if t.sem else None, confidence=t.confidence)
        if t.sem:
            self.g.add_edge(t.old, t.new, rel=SEM_EDGE[t.sem], confidence=t.confidence, features=_jsonable(t.features))

    def _adjudicate(self, t: Transition, old: CR, new: CR, rev: Revision) -> Transition:
        f = t.features
        raw = self.llm.complete(self.prompts.render(
            "adjudicate_transition", old_rev=old.rev_id, old_time=old.tau_rev, old=old.text, new_rev=new.rev_id,
            new_time=new.tau_rev, new=new.text, author=rev.author, comment=rev.comment,
            cites_added=f.get("cites_added"), cites_removed=f.get("cites_removed"), guess=t.sem.value if t.sem else "REFINEMENT"))
        j = extract_json(raw) or {}
        cls = str(j.get("class", "")).upper()
        if cls in Sem.__members__:
            t.sem, t.confidence = Sem[cls], 0.8
        elif cls == "REFINEMENT":
            t.sem = None
        f["llm_rationale"] = j.get("rationale")
        f["ambiguous"] = False
        return t


    # ------------------------------------------------------------------ triple layer
    def _ent_node(self, k: str):
        e = self.linker.entities.get(k, {})
        n = f"ent:{k}"
        if not self.g.has_node(n):
            self.g.add_node(n, type="Entity", name=e.get("name", k), linked=e.get("linked", False), aliases=[])
        return n

    def _add_triples(self, doc: str, rev: Revision, idx: int, rn: str, tsecs) -> dict:
        g, cur = self.g, {}
        for path, sn, sents in tsecs:
            if not sents:
                continue
            chunks, raws = self.triples.extract(doc, path, sents)
            cids = {}
            for ch in chunks:
                cid = f"chunk:{doc}:{rev.rev_id}:{path}:{ch['order']}"
                g.add_node(cid, type="Chunk", text=ch["text"], n_tokens=ch["n_tokens"], order=ch["order"], section=path, rev_id=rev.rev_id)
                g.add_edge(sn, cid, key="has_chunk", rel="has_chunk")
                cids[ch["order"]] = cid
            for r in raws:
                sk, _ = self.linker.resolve(r.subject)
                pred, _ = self.pred_norm(r.predicate)
                if not pred:
                    continue
                ok = self.linker.lookup(r.obj)
                onode = self._ent_node(ok) if ok else f"val:{doc}:{object_norm(r.obj)}"
                if not ok:
                    g.add_node(onode, type="Value", text=r.obj)
                tid = f"triple:{doc}:" + hashlib.sha1(f"{sk}|{pred}|{object_norm(r.obj)}".encode()).hexdigest()[:12]
                if not g.has_node(tid):
                    g.add_node(tid, type="Triple", doc=doc, subject=self.linker.entities[sk]["name"], subject_key=sk, predicate=pred,
                               object=r.obj, object_node=onode, single_valued=False, mutability=r.mutability, aliases=[])
                    g.add_edge(tid, self._ent_node(sk), key="has_subject", rel="has_subject")
                    g.add_edge(tid, onode, key="has_object", rel="has_object")
                    g.add_edge(tid, f"pred:{pred}", key="has_predicate", rel="has_predicate")
                n = g.nodes[tid]
                n["single_valued"] = n["single_valued"] or r.single_valued
                if r.predicate not in n["aliases"]:
                    n["aliases"].append(r.predicate)
                g.add_node(f"pred:{pred}", type="Predicate", name=pred, aliases=sorted(self.pred_norm.aliases.get(pred, {pred})))
                g.add_edge(tid, cids[r.chunk], key=f"asserted_in@{cids[r.chunk]}", rel="asserted_in", quote=r.quote)
                for ck, ac in r.cites.items():
                    g.add_node(f"cit:{ck}", type="Citation", key=ck, academic=ac)
                    g.add_edge(tid, f"cit:{ck}", key=f"supported_by@{rev.rev_id}", rel="supported_by")
                g.add_edge(tid, rn, key=f"holds_in@{rev.rev_id}", rel="holds_in")
                info = cur.setdefault(tid, {"section": path, "chunks": [], "cites": {}, "year": None, "mut": r.mutability, "quote": r.quote})
                info["chunks"].append(cids[r.chunk]); info["cites"].update(r.cites)
                info["year"] = info["year"] if info["year"] is not None else r.year
        # intra-revision conflicts: one single-valued slot holding >1 distinct value at the same time
        slots = defaultdict(list)
        for t in cur:
            if g.nodes[t]["single_valued"] and g.nodes[t]["predicate"] not in GENERIC_PRED:
                slots[self._slot(t)].append(t)
        conf = []
        for sl, ts in slots.items():
            ys = {cur[t]["year"] for t in ts}
            ts = [t for t in ts if not any(self._similar(t, u) for u in ts if u < t)]   # overlap windows re-state the same value
            if len(ts) > 1 and len(ys) == 1:
                conf.append((sl, ts))
                for a in ts:
                    for b in ts:
                        if a < b:
                            g.add_edge(a, b, key=f"CONFLICTS_WITH@{rev.rev_id}", rel="CONFLICTS_WITH", rev_id=rev.rev_id)
        self.triple_conflicts[(doc, idx)] = conf
        return cur

    def _link_triples(self, doc: str, rev: Revision, idx: int, cur: dict) -> list[TripleTransition]:
        g, rn, out = self.g, f"rev:{doc}:{rev.rev_id}", []
        prev = self.trip_rev.get((doc, idx - 1), {}) if idx else {}
        older = {self._sig(t) for i in range(idx - 1) for t in self.trip_rev.get((doc, i), {})}
        prev_rev = self.chain[doc][idx - 1].rev.rev_id if idx else None

        def add(kind, o, n, sem=None, feats=None):
            t = TripleTransition(kind, o, n, sem, 0.8, feats or {}, prev_rev, rev.rev_id)
            c = n or o
            if kind == "ADDED":
                g.add_edge(c, rn, key=f"introduced_in@{rev.rev_id}", rel="introduced_in")
            elif kind == "REMOVED":
                g.add_edge(c, rn, key=f"removed_in@{rev.rev_id}", rel="removed_in")
            else:
                g.add_edge(o, n, key=f"CHANGED@{rev.rev_id}", rel="CHANGED")
                if sem:
                    g.add_edge(o, n, key=f"{SEM_EDGE[sem]}@{rev.rev_id}", rel=SEM_EDGE[sem], features=_jsonable(t.features))
            out.append(t)

        if idx == 0:
            for t in cur:
                add("ADDED", None, t)
            return out
        sig = lambda t: self._sig(t)  # noqa: E731
        ps, cs = {sig(t) for t in prev}, {sig(t) for t in cur}
        gone, new = [t for t in prev if sig(t) not in cs], [t for t in cur if sig(t) not in ps]
        so, sn_ = defaultdict(list), defaultdict(list)
        for t in gone:
            so[self._slot(t)].append(t)
        for t in new:
            sn_[self._slot(t)].append(t)
        for sl in set(so) | set(sn_):
            O, N = so.get(sl, []), sn_.get(sl, [])
            single = any(g.nodes[t]["single_valued"] for t in O + N) and sl[1] not in GENERIC_PRED
            k = min(len(O), len(N)) if single else 0
            for o, n in zip(O[:k], N[:k]):
                if self._similar(o, n):     # same value reworded -> refinement, not a semantic change
                    add("CHANGED", o, n, None, {"refinement": True})
                else:
                    add("CHANGED", o, n, *self._classify_triple(o, n, prev[o], cur[n], older, rev))
            for o in O[k:]:
                add("REMOVED", o, None)
            for n in N[k:]:
                if self._sig(n) in older:
                    add("ADDED", None, n, Sem.EDITORIAL_REVERT_NOISE, {"revert_of": "older revision"})
                else:
                    add("ADDED", None, n)
        return out

    def _similar(self, a: str, b: str) -> bool:
        ta, tb = set(object_norm(self.g.nodes[a]["object"]).split()), set(object_norm(self.g.nodes[b]["object"]).split())
        if not ta or not tb:
            return False
        inter = len(ta & tb)
        return inter / len(ta | tb) >= 0.6 or inter / min(len(ta), len(tb)) >= 0.8

    def _canon(self, k: str) -> str:
        return self.linker.canon(k)

    def _merge_entity_nodes(self):
        """Merge-after-the-fact: fold every Entity node whose key became an alias of another key into the canonical node."""
        g = self.g
        for a in [a for a in self.linker.alias if g.has_node(f"ent:{a}")]:
            c = self.linker.canon(a)
            if c == a:
                continue
            an, cn = f"ent:{a}", self._ent_node(c)
            for u, _, k, d in list(g.in_edges(an, keys=True, data=True)):
                g.add_edge(u, cn, **({"key": k} if isinstance(k, str) else {}), **d)
            for _, v, k, d in list(g.out_edges(an, keys=True, data=True)):
                g.add_edge(cn, v, **({"key": k} if isinstance(k, str) else {}), **d)
            al = set(g.nodes[cn].get("aliases", [])) | set(g.nodes[an].get("aliases", [])) | {g.nodes[an].get("name", a), a}
            g.nodes[cn]["aliases"] = sorted(al - {g.nodes[cn].get("name")})
            g.remove_node(an)

    def _slot(self, tid: str):
        n = self.g.nodes[tid]
        return (self._canon(n["subject_key"]), n["predicate"])

    def _sig(self, tid: str):
        n = self.g.nodes[tid]
        return (*self._slot(tid), self.linker.lookup(n["object"]) or object_norm(n["object"]))

    def _classify_triple(self, o, n, io, in_, older, rev):
        yo, yn = io["year"], in_["year"]
        cites_new = sorted(set(in_["cites"]) - set(io["cites"]))
        f = {"year_old": yo, "year_new": yn, "mutability": in_["mut"], "cites_added": cites_new,
             "old_value": self.g.nodes[o]["object"], "new_value": self.g.nodes[n]["object"]}
        if self._sig(n) in older:
            return Sem.EDITORIAL_REVERT_NOISE, {**f, "revert": True}
        if yo is not None and yn is not None and yn > yo and in_["mut"] != "static":
            return Sem.STATE_UPDATE, f
        if cites_new:
            return Sem.SOURCE_BACKED_CORRECTION, f
        if in_["mut"] == "volatile" and yo is None and yn is None:
            return Sem.STATE_UPDATE, {**f, "ambiguous": True}
        return Sem.CONTRADICTION, f

    def fmt_triple(self, tid: str) -> str:
        n = self.g.nodes[tid]
        return f"({n['subject']} | {n['predicate']} | {n['object']})"

    # ------------------------------------------------------------------ query
    def latest(self, doc: str) -> _RevState:
        return self.chain[doc][-1]

    def transitions_between(self, doc: str, rev_from: str, rev_to: str) -> list[Transition]:
        return [t for t in self.transitions if t.rev_to == rev_to and self.claims[t.new or t.old].doc == doc]

    def explain(self, t: Transition) -> dict:
        """Provenance for one transition: evidence spans, citations, revisions, authors."""
        out = {"transition": t.kind, "semantic": t.sem.value if t.sem else None, "edge": t.edge,
               "confidence": t.confidence, "features": _jsonable(t.features)}
        for side, cid in (("old", t.old), ("new", t.new)):
            if not cid:
                continue
            c = self.claims[cid]
            rn = f"rev:{c.doc}:{c.rev_id}"
            out[side] = {"claim": c.id, "text": c.text, "span": self.g.nodes[f"span:{c.id}"]["raw"], "section": c.section,
                         "revision": c.rev_id, "tau_rev": c.tau_rev, "tau_event": c.tau_event,
                         "author": self.g.nodes[rn]["author"], "citations": list(c.citations)}
        return out

    def revision_diff(self, doc: str, rev_a: str, rev_b: str) -> "RevDiff":
        sa = next(s for s in self.chain[doc] if s.rev.rev_id == rev_a)
        sb = next(s for s in self.chain[doc] if s.rev.rev_id == rev_b)
        A, B = [self.claims[i] for i in sa.claim_ids], [self.claims[i] for i in sb.claim_ids]
        d = RevDiff(transitions=self.transitions_between(doc, rev_a, rev_b), kg=self)
        ea, eb = {k for c in A for k in c.entity_keys if c.fact.subject is None or k != c.subject_key}, \
                 {k for c in B for k in c.entity_keys if c.fact.subject is None or k != c.subject_key}
        ca = {k: a for c in A for k, a in c.citations.items()}
        cb = {k: a for c in B for k, a in c.citations.items()}
        d.ents_added, d.ents_removed = sorted(eb - ea), sorted(ea - eb)
        d.cites_added = [(k, cb[k]) for k in sorted(set(cb) - set(ca))]
        d.cites_removed = [(k, ca[k]) for k in sorted(set(ca) - set(cb))]
        qa, qb = Counter(q for c in A for q in c.quantities), Counter(q for c in B for q in c.quantities)
        d.qty_added, d.qty_removed = sorted((qb - qa).elements()), sorted((qa - qb).elements())
        old_names = {m for c in A for m in researcher_mentions(c.text)}
        d.researcher_added = sorted({m for c in B for m in researcher_mentions(c.text)} - old_names)
        if self.triples:
            d.triple_trs = [t for t in self.triple_transitions if t.rev_to == rev_b and self.g.nodes[t.new or t.old]["doc"] == doc]
            ib = next(i for i, x in enumerate(self.chain[doc]) if x.rev.rev_id == rev_b)
            d.conflicts = self.triple_conflicts.get((doc, ib), [])
        return d

    def stats(self) -> dict:
        return {"nodes": self.g.number_of_nodes(), "edges": self.g.number_of_edges()}

    def save(self, path: str):
        with open(path, "w", encoding="utf-8") as f:
            json.dump(nx.node_link_data(self.g), f, ensure_ascii=False, default=_default)


@dataclass
class RevDiff:
    transitions: list = field(default_factory=list)
    kg: DocTKG | None = None
    cites_added: list = field(default_factory=list)
    cites_removed: list = field(default_factory=list)
    ents_added: list = field(default_factory=list)
    ents_removed: list = field(default_factory=list)
    qty_added: list = field(default_factory=list)
    qty_removed: list = field(default_factory=list)
    researcher_added: list = field(default_factory=list)
    triple_trs: list = field(default_factory=list)
    conflicts: list = field(default_factory=list)

    def _by(self, kind):
        return [t for t in self.transitions if t.kind == kind]

    @property
    def n_changed_claims(self):
        return sum(1 for t in self.transitions if t.kind in ("ADDED", "REMOVED", "REVISES"))

    def rule_labels(self) -> set[int]:
        """Structural taxonomy labels read straight off the graph (no LLM)."""
        L = set()
        if any(a for _, a in self.cites_added): L.add(7)
        if any(a for _, a in self.cites_removed): L.add(8)
        if self.ents_added: L.add(9)
        if self.qty_added: L.add(10)
        if self.researcher_added: L.add(5)
        if not L and self.n_changed_claims == 0 and not self.cites_added and not self.cites_removed:
            L.add(11)
        return L

    def render(self, max_items: int = 8, clip: int = 220) -> str:
        c = lambda t: t if len(t) <= clip else t[:clip] + "…"  # noqa: E731
        txt = lambda cid: self.kg.claims[cid].text  # noqa: E731
        L = []
        for kind, sign in (("ADDED", "+"), ("REMOVED", "-")):
            ts = self._by(kind)
            if ts:
                L.append(f"Claims {kind} ({len(ts)}):")
                L += [f"  {sign} {c(txt(t.new or t.old))}" for t in ts[:max_items]]
        rv = self._by("REVISES")
        if rv:
            L.append(f"Claims REVISED ({len(rv)}):")
            for t in rv[:max_items]:
                tag = f" [{t.edge}]" if t.edge else " [refinement]"
                L.append(f"  ~{tag} {c(txt(t.old))}  =>  {c(txt(t.new))}")
        if not (self._by("ADDED") or self._by("REMOVED") or rv):
            L.append("No claim-level change (all aligned claims identical after markup normalisation).")
        L.append(f"Academic citations added: {[k for k, a in self.cites_added if a] or 'none'}; removed: {[k for k, a in self.cites_removed if a] or 'none'}")
        L.append(f"Other citations added/removed: {sum(1 for _, a in self.cites_added if not a)}/{sum(1 for _, a in self.cites_removed if not a)}")
        L.append(f"New wikilink entities: {self.ents_added[:15] or 'none'}; removed: {self.ents_removed[:15] or 'none'}")
        L.append(f"New quantities: {self.qty_added[:15] or 'none'}; removed: {self.qty_removed[:15] or 'none'}")
        L.append(f"New researcher-name mentions in body text: {self.researcher_added or 'none'}")
        if self.kg is not None and self.kg.triples:
            f = self.kg.fmt_triple
            ch = [t for t in self.triple_trs if t.kind == "CHANGED"]
            ad = [t for t in self.triple_trs if t.kind == "ADDED"]
            rm = [t for t in self.triple_trs if t.kind == "REMOVED"]
            L.append(f"Knowledge triples (subject | predicate | object) - added {len(ad)}, removed {len(rm)}, value-changed {len(ch)}:")
            L += [f"  + {c(f(t.new))}" for t in ad[:max_items]] + [f"  - {c(f(t.old))}" for t in rm[:max_items]]
            L += [f"  ~ [{t.edge or 'CHANGED'}] {c(f(t.old))}  =>  {c(f(t.new))}" for t in ch[:max_items]]
            if self.conflicts:
                L.append("Conflicting values for one single-valued slot in the same revision: " +
                         "; ".join(" vs ".join(f(t) for t in ts) for _, ts in self.conflicts[:3]))
        return "\n".join(L)


def _years(text):
    from .wikitext import extract_years
    return extract_years(text)


def _default(o):
    if isinstance(o, (set, tuple)):
        return list(o)
    return str(o)


def _jsonable(d):
    return json.loads(json.dumps(d, default=_default))
