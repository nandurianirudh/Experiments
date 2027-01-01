# Experiment 1: decision models compared

**Question:** which System One decision model on OpenRouter works best for guardrails, PII detection and routing a message to the right intent and tool, and can its confidence be trusted?

- **Models:** 9 decision models, 8 on every job plus one security model on guardrails only (`config/models.json`).
- **Cases:** 600 made-up cases for ShopEasy, a made-up online store, in easy, medium and hard tiers, with single-turn and multi-turn conversations. The 10 sample cases are in `data/sample_cases.jsonl`, and the full set arrives in the next pull request.
- **Runs:** every case 3 times per model, about 15,000 calls, expected to cost about $0.65 with a hard stop at $1.50.
- **Status:** code ready for a dry run. No results yet.

## Files

| Path | What it does |
| --- | --- |
| `plan.md` | How to run the experiment and analyse it, step by step |
| `config/models.json` | Model ids, prices and which jobs each runs |
| `config/tasks.json` | The exact questions sent for each job |
| `data/` | Cases with labels, and `LABELS.md` with the label rules |
| `src/client.py` | Calls the Decisions API with httpx, retries, times every attempt, tracks spend |
| `run.py` | Sends every case to every model and saves each response whole. No scoring |
| `score.py` | Works out every measure from the saved responses. No API calls |
| `tests/` | Offline checks that need no key and cost nothing |

## Quick start

```
pip install -r requirements.txt
python -m unittest discover tests
python run.py --dry-run
python score.py --dry-run
```

Copy `.env.example` from the repo root to `.env` and add your OpenRouter key first. See `plan.md` for the full steps.
