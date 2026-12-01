#!/usr/bin/env python3
"""Run Doc-TKG on WikiSTAR-Bench and WIKICOLLIDE with a small sample (token-cheap smoke test).

  python run_benchmarks.py --dry-run                      # no API: build graphs/prompts, token estimate, free rule metrics
  python run_benchmarks.py --limit 20                     # both benchmarks, 20 samples each
  python run_benchmarks.py --benchmark wikicollide -n 30 --methods baseline,doctkg
  python run_benchmarks.py --benchmark wikistar --limit 0 --methods rules   # FULL benchmark, rules only, zero tokens
  python run_benchmarks.py --limit 0                      # FULL run (only when you are ready to pay)
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from doc_tkg import wikicollide_eval as wc  # noqa: E402
from doc_tkg import wikistar_eval as ws  # noqa: E402
from doc_tkg.llm import RESULTS_DIR  # noqa: E402
from doc_tkg.metrics import binary_metrics  # noqa: E402


def est_tokens(prompts):
    return sum(len(p) for p in prompts) // 4


def build_triple_graphs(df, llm, a):
    from doc_tkg.embed import Embedder
    from doc_tkg.triples import TripleExtractor
    emb = Embedder()
    print(f"[WikiSTAR] triple layer: chunk={a.chunk_tokens} overlap={a.overlap_tokens} tokens; embedder = {emb.name}")
    tg = ws.build_graphs(df, TripleExtractor(llm, emb, max_tokens=a.chunk_tokens, overlap=a.overlap_tokens))
    print(f"[WikiSTAR] triple extraction: {llm.report()}")
    print(f"[WikiSTAR] mean triples/row = {sum(sum(1 for _, d in g.kg.g.nodes(data=True) if d.get('type') == 'Triple') for g in tg)/len(tg):.1f}")
    return tg


def run_wikistar(a, llm_factory):
    df = ws.load(a.limit or None, a.seed)
    graphs = ws.build_graphs(df)
    golds = df["Gold"].tolist()
    print(f"[WikiSTAR] {len(df)} rows, {df['Article'].nunique()} articles; mean graph size "
          f"{sum(g.stats()['nodes'] for g in graphs)/len(graphs):.0f} nodes")
    out = {}
    methods = a.methods.split(",")
    if "rules" in methods:
        preds = [sorted(g.diff.rule_labels()) for g in graphs]
        out["rules"] = ws.evaluate(golds, preds, "Doc-TKG graph rules only (no LLM)", ws.STRUCTURAL)
    graphs_t = None
    if "rules_t" in methods:    # triple-only rules: needs the triple layer (LLM extraction), no classification call
        if a.dry_run:
            print("[WikiSTAR] rules_t skipped in --dry-run (needs the LLM for triple extraction)")
        else:
            graphs_t = build_triple_graphs(df, llm_factory(), a)
            from doc_tkg.triple_diff import triple_labels
            preds = [sorted(triple_labels(g.delta, g.kg)) for g in graphs_t]
            out["rules_t"] = ws.evaluate(golds, preds, "Doc-TKG triple-alignment rules only", ws.TRIPLE_LABELS)
            base_rate = {}
            for lab in ws.TRIPLE_LABELS:     # reference: always predict this label
                p_ = sum(lab in g for g in golds) / len(golds)
                base_rate[lab] = round(2 * p_ / (1 + p_), 2) if p_ else 0
            print("reference F1 if label is predicted for EVERY row:", base_rate)
            import collections
            print("alignment counts (mean per row):", {k: round(sum(g.delta.counts()[k] for g in graphs_t) / len(graphs_t), 1)
                                                       for k in graphs_t[0].delta.counts()})
    llm_methods = [m for m in methods if m in ("baseline", "doctkg", "doctkg_t")]
    if llm_methods:
        base, dtkg, tax = ws.build_prompts(df, graphs)
        plan = {"baseline": base, "doctkg": dtkg}
        if "doctkg_t" in llm_methods and not a.dry_run:     # triple layer: section -> overlapping chunks -> LLM triples
            from doc_tkg.embed import Embedder
            from doc_tkg.triples import TripleExtractor
            graphs_t = graphs_t or build_triple_graphs(df, llm_factory(), a)
            plan["doctkg_t"] = ws.build_prompts(df, graphs_t)[1]
        elif "doctkg_t" in llm_methods:
            llm_methods.remove("doctkg_t")
            print("[WikiSTAR] doctkg_t skipped in --dry-run (needs the LLM for triple extraction)")
        for m in llm_methods:
            print(f"[WikiSTAR] {m}: {len(plan[m])} calls, ~{est_tokens(plan[m]):,} input tokens (estimate)")
        if not a.dry_run:
            llm = llm_factory()
            for m in llm_methods:
                resp = llm.map(plan[m])
                preds, fails = ws.parse(resp, tax)
                if m in ("doctkg", "doctkg_t"):
                    preds = [ws.apply_graph_overrides(p, g) for p, g in zip(preds, graphs_t if m == "doctkg_t" else graphs)]
                r = ws.evaluate(golds, preds, f"WikiSTAR-Bench / {m}  (parse failures={fails})")
                out[m] = r
                df.assign(pred=[str(p) for p in preds], gold=[str(g) for g in golds])[
                    ["Article", "Section", "gold", "pred"]].to_csv(os.path.join(RESULTS_DIR, f"wikistar_{m}_preds.csv"), index=False)
            print(llm.report())
    return out


def run_wikicollide(a, llm_factory):
    items = wc.load(a.split, a.limit or None, a.seed)
    y = [int(x["label"] == "inconsistent") for x in items]
    ev = [wc.evidence(x) for x in items]
    print(f"[WIKICOLLIDE] {len(items)} claims ({sum(y)} inconsistent / {len(y)-sum(y)} consistent), "
          f"avg evidence passages {sum(len(p) for p, _ in ev)/len(ev):.1f}")
    methods = [m for m in a.methods.split(",") if m in ("baseline", "doctkg")]
    if "baseline" in methods:
        print(f"[WIKICOLLIDE] baseline: {len(items)} calls, ~{est_tokens([wc.baseline_prompt(x, p, e) for x, (p, e) in zip(items, ev)]):,} input tokens (estimate)")
    if "doctkg" in methods:
        print(f"[WIKICOLLIDE] doctkg: ~2 calls/claim (1 batched fact extraction + <=1 pair verdict), KG built per claim")
    out = {}
    if a.dry_run or not methods:
        return out
    llm = llm_factory()
    for m in methods:
        if m == "baseline":
            resp = llm.map([wc.baseline_prompt(x, p, e) for x, (p, e) in zip(items, ev)])
            scores = [wc.score_baseline(r) for r in resp]
        else:
            scores, tot = wc.run_doctkg(items, ev, llm, a.workers)
            print(f"  KG conflict edges ({m}): {tot}")
        r = binary_metrics(y, scores)
        out[m] = r
        print(f"=== WIKICOLLIDE / {m} === n={r['n']} AUROC={r['AUROC']:.3f} acc={r['accuracy']:.3f} F1(inconsistent)={r['F1']:.3f}")
        with open(os.path.join(RESULTS_DIR, f"wikicollide_{m}_scores.json"), "w") as f:
            json.dump([{"id": x["claim"]["claim_id"], "label": x["label"], "score": s} for x, s in zip(items, scores)], f, indent=1)
    print(llm.report())
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--benchmark", choices=["wikistar", "wikicollide", "all"], default="wikistar",
                    help="default wikistar; wikicollide is paused (kept for later, not evaluated by default)")
    ap.add_argument("--limit", "-n", type=int, default=20, help="samples per benchmark; 0 = full benchmark")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--split", default="test", help="WIKICOLLIDE split (dev|test)")
    ap.add_argument("--methods", default="rules,baseline,doctkg",
                    help="rules | rules_t (triple-alignment rules) | baseline | doctkg | doctkg_t (doctkg + triple layer)")
    ap.add_argument("--model", default=None, help="override LLM_MODEL_NAME")
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--chunk-tokens", type=int, default=400, help="triple extraction window (tokens)")
    ap.add_argument("--overlap-tokens", type=int, default=60, help="overlap between consecutive windows (tokens)")
    ap.add_argument("--dry-run", action="store_true", help="no API calls")
    a = ap.parse_args()
    os.makedirs(RESULTS_DIR, exist_ok=True)

    from doc_tkg.llm import LLM
    factory = lambda: LLM(a.model, a.workers)  # noqa: E731
    res = {}
    if a.benchmark in ("wikistar", "all"):
        res["wikistar"] = run_wikistar(a, factory)
    if a.benchmark in ("wikicollide", "all"):
        res["wikicollide"] = run_wikicollide(a, factory)
    tag = f"n{a.limit}_s{a.seed}_" + a.methods.replace(",", "+") + ("_dry" if a.dry_run else "")
    with open(os.path.join(RESULTS_DIR, f"metrics_{tag}.json"), "w") as f:
        json.dump(res, f, indent=2, default=float)
    print(f"\nMetrics saved to results/metrics_{tag}.json")


if __name__ == "__main__":
    main()
