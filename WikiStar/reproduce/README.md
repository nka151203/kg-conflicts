# Reproducing WikiSTAR-Bench

Runs the authors' prompts + inference code on the official benchmark
([HF: omerehrlich/WikiStar-Bench](https://huggingface.co/datasets/omerehrlich/WikiStar-Bench), 1,387 rows).

```bash
pip install -r requirements.txt            # only pandas + openai are needed here
export OPENAI_API_KEY=...
python reproduce/benchmark.py --dry-run               # no API: download data, build prompts
python reproduce/benchmark.py --limit 20              # smoke test
python reproduce/benchmark.py --model gpt-5-mini      # full run (OpenAI Batch API)
python reproduce/benchmark.py --model gpt-5-mini --eval-only   # re-score cached responses
```

### Using OpenRouter (or any OpenAI-compatible gateway)
OpenRouter has no Batch API, so set `LLM_BASE_URL` and the script sends one request per prompt
in parallel instead (`--workers`, default 8). Use OpenRouter's model id:
```bash
export LLM_BASE_URL=https://openrouter.ai/api/v1
export OPENAI_API_KEY=<your OpenRouter key>
python reproduce/benchmark.py --model openai/gpt-5-mini --limit 20
```
Finished rows are cached as they arrive, so re-running the same command resumes after an
interruption. The run prints total input/output token usage. There is no 50% Batch discount here.
Without `LLM_BASE_URL`, the authors' OpenAI Batch path is used.

Outputs go to `reproduce/results/` (git-ignored): raw responses, predictions CSV, metrics JSON.

## Imported from `wiki_pipeline` (no code copied)
- `prompts`: `create_taxonomy`, `generate_prompts_from_flexible_linking`, taxonomy CSVs
- `inference`: `GPT` (Batch API, used when `LLM_BASE_URL` is unset), `parse_prompt`

## Written here (not in the authors' repo)
- The `LLM_BASE_URL` request loop (`predict_sync`), same single-user-message format as the authors' `GPT`.
- Dataset download, row-to-DataFrame adaptation, and the metric code (per-label P/R/F1,
  macro/micro-F1 over the 11 labels). The paper has no released eval script, so these may
  differ in small details from theirs.

## Known data quirks
3 upstream rows (all *Circadian rhythm*) have malformed `Gold Labels`: `12`, `[]`, `[1, 4 7`.
They are kept (n stays 1,387); see `load_benchmark` for how each is parsed.

Paper reference numbers (full benchmark): GPT-5-mini macro-F1 0.83 / micro-F1 0.86;
GPT-5.4 macro-F1 0.82 / micro-F1 0.83.
