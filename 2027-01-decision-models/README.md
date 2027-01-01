# Experiment 1: decision models compared

**Question:** which System One decision model on OpenRouter works best for guardrails, PII detection and routing a message to the right intent and tool, and can its confidence be trusted?

- **Models:** 9 decision models, 8 on every job plus one security model on guardrails only (`config/models.json`).
- **Cases:** 600 made-up cases for ShopEasy, a made-up online store, in easy, medium and hard tiers, with single-turn and multi-turn conversations. The full set is `data/cases.jsonl`; the 10 sample cases for the dry run are in `data/sample_cases.jsonl`.
- **Runs:** every case 3 times per model, about 15,000 calls, expected to cost about $0.40 (up to about $0.65), with a hard stop at $1.50.
- **Status:** ready to run. No results yet.

## Files

| Path | What it does |
| --- | --- |
| `plan.md` | How to run the experiment and analyse it, step by step |
| `config/models.json` | Model ids, prices and which jobs each runs |
| `config/tasks.json` | The exact questions sent for each job |
| `data/` | `cases.jsonl` (600), `sample_cases.jsonl` (10), `LABELS.md` with the label rules, `REVIEW.md` with cases for a human check |
| `src/client.py` | Calls the Decisions API with httpx, retries, times every attempt, tracks spend |
| `run.py` | Sends every case to every model and saves each response whole. No scoring |
| `score.py` | Works out every measure from the saved responses. No API calls |
| `tests/` | Offline checks that need no key and cost nothing |

## Quick start

From your phone: Actions, then **Run experiment**, mode `dry-run` first, approve the `experiments` environment, then open the results pull request from the link in the run summary. Full steps are in `plan.md`.

On a laptop:

```
pip install -r requirements.txt
python -m unittest discover tests
python run.py --dry-run
python score.py --dry-run
```

Copy `.env.example` from the repo root to `.env` and add your OpenRouter key first. See `plan.md` for the full steps.
