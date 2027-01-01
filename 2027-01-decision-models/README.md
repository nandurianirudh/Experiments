# Experiment 1: decision models compared

**Question:** which System One decision model on OpenRouter should a small team use for the checks a customer help bot needs, in English and in Indian languages, and can its confidence be trusted?

- **Tests:** guardrails (380 cases), PII detection (360), routing to one of 15 actions (375), checking the bot's draft reply (220), and end to end through all four (60). Every call also names the message's language.
- **Languages:** 240 of the 1,395 cases are translations, 30 each in Hindi, Hinglish, Telugu, Malayalam, Marathi, Kannada, Bengali and Telugu in English letters.
- **Models:** 7 decision models on every test, plus one security model on guardrails only (`config/models.json`). A free rules-and-checksums baseline runs beside them on PII.
- **Runs:** Clef 2 and GPT-6 Luna Decisions see every case once, the other models three times, about 28,000 calls. Expected cost about $1.64, with per-model caps adding up to $1.80, an overall stop at $1.85 and a gate after run 1.
- **Data:** all made up, for ShopEasy, a made-up Indian online store.
- **Status:** ready to run. No results yet.

## Files

| Path | What it does |
| --- | --- |
| `plan.md` | How to run the experiment and analyse it, step by step |
| `config/models.json` | Model ids, prices, tests, runs and spend caps |
| `config/tasks.json` | The shop text, policy and exact questions for each test |
| `config/routing_groups.json` | The 15 routing actions in 5 groups |
| `data/` | `cases.jsonl` (1,395), `sample_cases.jsonl` (18), `LABELS.md` with the label rules, `REVIEW.md` with cases for a human check |
| `src/client.py` | Calls the Decisions API with httpx, retries, times every attempt, tracks spend |
| `run.py` | Sends every case to every model and saves each response whole. No scoring |
| `gate.py` | Projects each model's full cost from run 1 and says whether to go on |
| `baseline.py` | The free PII rules baseline: Presidio, checksums and format rules |
| `score.py` | Works out every measure from the saved responses. No API calls |
| `tests/` | Offline checks that need no key and cost nothing |

## Quick start

From your phone: Actions, then **Run experiment**, mode `dry-run` first, approve the `experiments` environment, then open the results pull request from the link in the run summary. Full steps are in `plan.md`.

On a laptop, after copying `.env.example` from the repo root to `.env` and adding your OpenRouter key:

```
pip install -r requirements.txt -r requirements-baseline.txt
python -m unittest discover tests
python run.py --dry-run
python baseline.py --dry-run
python score.py --dry-run
```

See `plan.md` for the full run.
