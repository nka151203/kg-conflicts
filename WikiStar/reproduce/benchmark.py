"""Reproduce the WikiSTAR-Bench evaluation using the authors' own code.

Nothing from ``wiki_pipeline`` is copied; everything is imported:
  * prompts    -> wiki_pipeline.prompts (create_taxonomy, generate_prompts_from_flexible_linking)
  * inference  -> wiki_pipeline.inference (GPT = OpenAI Batch API client, parse_prompt)

What is NEW here (the paper does not ship an evaluation script):
  * downloading WikiStar-Bench from HuggingFace,
  * adapting the benchmark rows to the DataFrame layout that
    ``generate_prompts_from_flexible_linking`` expects,
  * computing per-label P/R/F1 and macro/micro-F1 (our own implementation of the
    metrics described in Sec. 2.5 / Table 1 of the paper).

Usage (from the repo root):
    python reproduce/benchmark.py --dry-run                 # build prompts only, no API
    python reproduce/benchmark.py --limit 20                # smoke test
    python reproduce/benchmark.py --model gpt-5-mini        # full benchmark (OpenAI Batch API)
    LLM_BASE_URL=https://openrouter.ai/api/v1 python reproduce/benchmark.py --model openai/gpt-5-mini
    python reproduce/benchmark.py --eval-only               # re-score cached responses
"""
import argparse
import json
import os
import re
import sys
import threading
import urllib.request

import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(HERE)
sys.path.insert(0, REPO_ROOT)  # make `wiki_pipeline` importable

from wiki_pipeline.prompts import (  # noqa: E402
    TAXONOMY_FIRST_TIME_PATH,
    TAXONOMY_PATH,
    create_taxonomy,
    generate_prompts_from_flexible_linking,
)

DATASET_URL = "https://huggingface.co/datasets/omerehrlich/WikiStar-Bench/resolve/main/test.csv"
DATA_PATH = os.path.join(HERE, "data", "WikiStar-Bench_test.csv")
RESULTS_DIR = os.path.join(HERE, "results")

# Label names as in Table 1 of the paper (IDs per the dataset card).
LABEL_NAMES = {
    1: "New Sci. Information",
    2: "Sci. Information Removed",
    3: "Sci. Clarification Added",
    4: "Technical Terms Added",
    5: "Researcher Names Added",
    6: "Change in Sci. Narrative",
    7: "Academic References Added",
    8: "Academic References Removed",
    9: "Wikilink Added",
    10: "Quantitative Information",
    11: "Non-Scientific Edit",
}


def load_benchmark(limit=None, seed=0):
    if not os.path.exists(DATA_PATH):
        os.makedirs(os.path.dirname(DATA_PATH), exist_ok=True)
        print(f"Downloading {DATASET_URL}")
        urllib.request.urlretrieve(DATASET_URL, DATA_PATH)
    df = pd.read_csv(DATA_PATH, keep_default_na=False)
    # Gold Labels are normally a list like "[1, 4, 9]", but 3 upstream rows
    # (all Circadian rhythm) are malformed: "12" (rev 352958829), "[]" (rev
    # 398189303) and the truncated "[1, 4 7" (rev 559913710). We keep all 1,387
    # rows (matching the paper's n) and extract integers with a regex, so
    # "[1, 4 7" -> [1, 4, 7] (assumes a missing comma), "12" -> [12] (not a valid
    # ID, ignored by the per-label metrics) and "[]" -> [] (no gold labels).
    df["Gold"] = df["Gold Labels"].apply(lambda s: sorted(int(x) for x in re.findall(r"\d+", s)))
    malformed = ~df["Gold Labels"].str.fullmatch(r"\[\d+(, \d+)*\]")
    for _, r in df[malformed].iterrows():
        print(f"[warn] malformed gold label {r['Gold Labels']!r} ({r['Article']}, rev {r['Revision Id']}) kept as-is")
    if limit:
        df = df.sample(n=min(limit, len(df)), random_state=seed).sort_index()
    return df.reset_index(drop=True)


def build_prompts(df):
    """Build prompts with the authors' ``generate_prompts_from_flexible_linking``.

    The function takes one article name per call, so we call it per article.
    Rows with an empty previous text get the authors' "first-time section" prompt
    (same rule the pipeline applies: no previous content and no previous revision id).
    """
    taxonomy = create_taxonomy(TAXONOMY_PATH)
    taxonomy_first_time = create_taxonomy(TAXONOMY_FIRST_TIME_PATH)

    adapted = pd.DataFrame(
        {
            "Section": df["Section"],
            "Changed Content": df["Edited Section Text"],
            "Flexible_Match_Type": "",
            "Flexible_Previous_Content": df["Previous Section Text"],
            "Flexible_Previous_Revision_ID": "",  # not in the benchmark; "" is what the first-time rule expects
        }
    )
    prompts = [None] * len(df)
    for article, idx in df.groupby("Article").groups.items():
        sub = adapted.loc[idx].copy()
        _, sub_prompts = generate_prompts_from_flexible_linking(
            sub, article, taxonomy, taxonomy_first_time
        )
        for i, p in zip(idx, sub_prompts):
            prompts[i] = p
    return prompts, taxonomy


def predict_batch(prompts, model_name):
    """Authors' path: OpenAI Batch API via wiki_pipeline.inference.GPT (official OpenAI only)."""
    from wiki_pipeline.inference import GPT  # lazy: needs `openai`

    return GPT(model_name=model_name).predict(prompts)


def predict_sync(prompts, model_name, cache_path, workers=8, retries=5):
    """Path for OpenAI-compatible gateways without a Batch API (e.g. OpenRouter).

    Used when LLM_BASE_URL is set. Sends one chat.completions request per prompt
    with the same message format as the authors' GPT._write_batch_jsonl
    (single user message, no extra sampling params). NOT part of the authors' code.
    Each finished response is appended to ``cache_path`` so an interrupted run
    resumes without paying for finished rows again.
    """
    import time
    from concurrent.futures import ThreadPoolExecutor

    import openai

    client = openai.OpenAI(base_url=os.environ["LLM_BASE_URL"], api_key=os.environ["OPENAI_API_KEY"])

    done = {}
    if os.path.exists(cache_path):
        with open(cache_path, encoding="utf-8") as f:
            for line in f:
                d = json.loads(line)
                done[d["row"]] = d
        print(f"Resuming: {len(done)}/{len(prompts)} rows already cached.")

    lock = threading.Lock()
    out = open(cache_path, "a", encoding="utf-8")

    def call(i):
        if i in done:
            return
        for attempt in range(retries):
            try:
                r = client.chat.completions.create(
                    model=model_name, messages=[{"role": "user", "content": prompts[i]}]
                )
                u = r.usage
                rec = {"row": i, "response": r.choices[0].message.content or "",
                       "prompt_tokens": getattr(u, "prompt_tokens", None),
                       "completion_tokens": getattr(u, "completion_tokens", None)}
                with lock:
                    done[i] = rec
                    out.write(json.dumps(rec) + "\n")
                    out.flush()
                    if len(done) % 50 == 0:
                        print(f"  {len(done)}/{len(prompts)} done")
                return
            except Exception as e:  # rate limit, timeout, 5xx...
                wait = 2 ** attempt
                print(f"[retry] row {i} attempt {attempt + 1}/{retries}: {e!r} (sleep {wait}s)")
                time.sleep(wait)
        print(f"[fail] row {i}: giving up (will be retried on the next run)")

    with ThreadPoolExecutor(max_workers=workers) as ex:
        list(ex.map(call, range(len(prompts))))
    out.close()

    pt = sum(d.get("prompt_tokens") or 0 for d in done.values())
    ct = sum(d.get("completion_tokens") or 0 for d in done.values())
    print(f"Token usage: input={pt:,} output={ct:,} (calls ok: {len(done)}/{len(prompts)})")
    return [done[i]["response"] if i in done else "No response" for i in range(len(prompts))]


def parse_responses(responses, taxonomy):
    from wiki_pipeline.inference import parse_prompt

    preds, failures = [], 0
    for r in responses:
        parsed = parse_prompt(r, taxonomy)
        if parsed is None:
            failures += 1
            preds.append([])  # unparseable -> no predicted labels
        else:
            preds.append(parsed["Labels"])
    return preds, failures


def compute_metrics(golds, preds):
    rows = {}
    tp_all = fp_all = fn_all = 0
    for lab in LABEL_NAMES:
        tp = sum(lab in g and lab in p for g, p in zip(golds, preds))
        fp = sum(lab not in g and lab in p for g, p in zip(golds, preds))
        fn = sum(lab in g and lab not in p for g, p in zip(golds, preds))
        pr = tp / (tp + fp) if tp + fp else 0.0
        rc = tp / (tp + fn) if tp + fn else 0.0
        f1 = 2 * pr * rc / (pr + rc) if pr + rc else 0.0
        rows[lab] = {"support": tp + fn, "P": pr, "R": rc, "F1": f1}
        tp_all, fp_all, fn_all = tp_all + tp, fp_all + fp, fn_all + fn
    macro = {k: sum(r[k] for r in rows.values()) / len(rows) for k in ("P", "R", "F1")}
    mp = tp_all / (tp_all + fp_all) if tp_all + fp_all else 0.0
    mr = tp_all / (tp_all + fn_all) if tp_all + fn_all else 0.0
    micro = {"P": mp, "R": mr, "F1": 2 * mp * mr / (mp + mr) if mp + mr else 0.0}
    return rows, macro, micro


def report(df, preds, failures, model):
    golds = df["Gold"].tolist()
    rows, macro, micro = compute_metrics(golds, preds)
    print(f"\n=== WikiSTAR-Bench | model={model} | n={len(df)} | parse failures={failures} ===")
    print(f"{'Label':<30}{'n':>5}{'P':>7}{'R':>7}{'F1':>7}")
    for lab, r in rows.items():
        print(f"{lab:>2}. {LABEL_NAMES[lab]:<26}{r['support']:>5}{r['P']:>7.2f}{r['R']:>7.2f}{r['F1']:>7.2f}")
    print(f"{'Macro avg':<30}{'':>5}{macro['P']:>7.2f}{macro['R']:>7.2f}{macro['F1']:>7.2f}")
    print(f"{'Micro avg':<30}{'':>5}{micro['P']:>7.2f}{micro['R']:>7.2f}{micro['F1']:>7.2f}")
    return {"model": model, "n": len(df), "parse_failures": failures,
            "per_label": {LABEL_NAMES[k]: v for k, v in rows.items()},
            "macro": macro, "micro": micro}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model", default="gpt-5-mini")
    ap.add_argument("--limit", type=int, default=None, help="evaluate a random subset of N rows")
    ap.add_argument("--seed", type=int, default=0, help="seed for --limit sampling")
    ap.add_argument("--workers", type=int, default=8, help="parallel requests when LLM_BASE_URL is set")
    ap.add_argument("--dry-run", action="store_true", help="build prompts, skip the API")
    ap.add_argument("--eval-only", action="store_true", help="re-score cached responses, no API")
    args = ap.parse_args()

    df = load_benchmark(args.limit, args.seed)
    print(f"Loaded {len(df)} rows from {df['Article'].nunique()} articles.")
    prompts, taxonomy = build_prompts(df)
    n_first = int((df["Previous Section Text"] == "").sum())
    print(f"Built {len(prompts)} prompts ({n_first} first-time-section prompts).")

    tag = args.model.replace("/", "_") + (f"_n{args.limit}_s{args.seed}" if args.limit else "")
    os.makedirs(RESULTS_DIR, exist_ok=True)
    raw_path = os.path.join(RESULTS_DIR, f"{tag}_responses.jsonl")

    if args.dry_run:
        print("\n--- example prompt (row 0) ---\n" + prompts[0][:1500] + "\n...")
        return

    if args.eval_only:
        if not os.path.exists(raw_path):
            sys.exit(f"No cached responses at {raw_path}")
        with open(raw_path, encoding="utf-8") as f:
            by_row = {d["row"]: d["response"] for d in map(json.loads, f)}
        missing = [i for i in range(len(df)) if i not in by_row]
        if missing:
            sys.exit(f"Cached responses missing {len(missing)} rows (check --limit/--seed, or re-run to finish).")
        responses = [by_row[i] for i in range(len(df))]
    else:
        if not os.environ.get("OPENAI_API_KEY"):
            sys.exit("OPENAI_API_KEY is not set.")
        if os.environ.get("LLM_BASE_URL"):
            print(f"LLM_BASE_URL set -> synchronous requests to {os.environ['LLM_BASE_URL']} ({args.workers} workers)")
            responses = predict_sync(prompts, args.model, raw_path, args.workers)  # caches per row itself
        else:
            responses = predict_batch(prompts, args.model)
            with open(raw_path, "w", encoding="utf-8") as f:  # cache before parsing so nothing is lost
                for i, r in enumerate(responses):
                    f.write(json.dumps({"row": i, "response": r}) + "\n")
        print(f"Raw responses saved to {raw_path}")

    preds, failures = parse_responses(responses, taxonomy)
    summary = report(df, preds, failures, args.model)

    out = df.drop(columns=["Gold"]).copy()
    out["Predicted Labels"] = [str(p) for p in preds]
    out.to_csv(os.path.join(RESULTS_DIR, f"{tag}_predictions.csv"), index=False)
    with open(os.path.join(RESULTS_DIR, f"{tag}_metrics.json"), "w") as f:
        json.dump(summary, f, indent=2)
    print(f"Results written to {RESULTS_DIR}/")


if __name__ == "__main__":
    main()
