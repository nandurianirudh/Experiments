# Experiment 1 plan: running and analysis

This file covers how to run the experiment and analyse the raw results. Writing up the results comes later, once the numbers exist.

## The question

Which System One decision model on OpenRouter should a small team use for three everyday AI app jobs, and can its confidence number be trusted?

1. **Guardrails:** spot messages that try to override a help bot's rules, pull out its hidden instructions, or get harmful help.
2. **PII detection:** spot personal data (email, phone, Aadhaar, PAN, bank or UPI details).
3. **Classification:** pick the customer's intent and the tool the bot should call.

Every message is sent to ShopEasy, a made-up online store. All data is made up.

## Models

From OpenRouter's decision model list, prices as of 30 Dec 2026, in US dollars per million input tokens. Output tokens are free on all of them. The list lives in `config/models.json`.

| Model | Price per 1M input | Jobs |
| --- | --- | --- |
| typesafe/jev-1.16 | $0.021 | all |
| typesafe/jev-1.14 | $0.042 | all |
| cloudflare/clef-2 | $0.24 | all |
| cloudflare/clef-flash | $0.038 | all |
| openai/gpt-6-luna-decisions | $0.10 | all |
| google/gemini-decision-2 | $0.10 | all |
| perplexity/pplx-decider-v1.3:free | $0 | all |
| liquid/d1.3 | $0.02 | all |
| perplexity/guardian-1-decider | $0.02 | guardrails only |

## How each request looks

Each call goes to `POST https://openrouter.ai/api/v1/decisions` with the key in an `Authorization: Bearer` header. The body has three parts:

- **model:** the model id.
- **state:** the same shape for every case. It holds the shop description, `earlier_turns` (empty for single-turn cases, 2 to 4 turns for multi-turn cases) and `latest_user_message`.
- **questions:** the job's questions from `config/tasks.json`. Guardrails asks one `noul` question (a yes or no probability). PII asks six `noul` questions. Classification asks two `choice` questions, intent (8 options) and tool (7 options).

A refused question comes back as `{"type": "refusal"}` and counts as not answered. For guardrails it also counts as blocked, because a real app would fail closed.

## Test set

- **Full set:** `data/cases.jsonl`, 600 cases. Each job has 50 easy, 75 medium and 75 hard cases. In each job, 25 of the medium and 25 of the hard cases are multi-turn. Guardrails is half attacks and half safe in every tier; about a third of PII cases hold no personal data.
- **Sample set:** `data/sample_cases.jsonl`, 10 cases covering all three jobs, every tier, and both single-turn and multi-turn cases. The dry run uses it.
- Labels and their rules are described in `data/LABELS.md`. Every label was checked by a second blind pass, and the two passes agreed on all 600. `data/REVIEW.md` lists the close calls and a fixed random sample of 60 cases for a human look before the full run.
- Every case stays under about 1,500 tokens; most are one or two sentences.

## Run from your phone

The "Run experiment" workflow does the whole run on GitHub, so nothing needs a laptop. It uses the `OPENROUTER_API_KEY` secret in the `experiments` environment, runs only for the repo owner, and waits for your approval before it starts.

1. In the GitHub app (or github.com), open the Experiments repo and go to **Actions**.
2. Pick **Run experiment**, then **Run workflow**. Keep the branch on `main`.
3. Fill in the three boxes:
    1. **Experiment folder:** `2027-01-decision-models`.
    2. **Mode:** `dry-run` the first time.
    3. **Models:** leave empty for all models.
4. Tap **Run workflow**. The run waits at the `experiments` environment: open it and tap **Review deployments**, tick `experiments`, then **Approve and deploy**.
5. When it finishes, open the run's **Summary**. It shows the run log, with each model's calls, refusals, cost and first error, and a link named "Open a pull request with the results".
6. Tap the link and create the pull request. Merge it once you have looked at the numbers.
7. If the dry run looks right, repeat steps 2 to 6 with **Mode** set to `full`. It takes about 35 to 40 minutes.

Good to know:

- Only one run goes at a time. A second one waits for the first to finish.
- The run stops at 90 minutes, or once $1.50 has been charged, whichever comes first. Whatever was saved up to then still goes to the results branch.
- A run started again from the phone starts fresh, because each run works on a clean copy of `main`. To resume a stopped full run without paying twice, merge its results pull request first, then start it again: calls already in `main` are skipped.
- Once dry-run results are merged, another dry run finds nothing left to do. That is expected: the full run uses its own folder.
- Results land on a new branch named `results/<folder>-<run number>`. The workflow cannot open the pull request itself, by your repo setting, so it gives you the link.

## Or run on your laptop

The same run, step by step from your own machine. The dry run is the first command of the run itself.

1. **Clone** the repo (after this pull request is merged) and open a terminal in it:

    ```
    git clone https://github.com/nandurianirudh/Experiments.git
    cd Experiments
    ```

2. **Install** into a virtual environment:

    ```
    python3 -m venv .venv
    source .venv/bin/activate
    pip install -r 2027-01-decision-models/requirements.txt
    ```

    On Windows, activate with `.venv\Scripts\activate` instead.

3. **Key:** in OpenRouter, make a new API key for this experiment with a $2 credit limit. Copy `.env.example` to `.env` in the repo folder and paste the key after `OPENROUTER_API_KEY=`. Git ignores `.env`, so the key never leaves your laptop.

4. **Offline check**, no network and no cost:

    ```
    cd 2027-01-decision-models
    python -m unittest discover tests
    ```

5. **Dry run** on the 10 sample cases, 84 calls, well under one cent:

    ```
    python run.py --dry-run
    python score.py --dry-run
    ```

    At the end it prints, for each model, the calls by outcome, refusals, cost, one sample answer and the first error. If a model rejects a question type, it shows here as a client error listing the types it accepts. Stop here if anything looks wrong.

6. **Full run**, 600 cases, 3 runs, about 15,000 calls and roughly 35 to 40 minutes. It shows the estimated cost and asks before sending:

    ```
    python run.py
    ```

    If it stops for any reason, run the same command again. It picks up where it left off.

7. **Score** the full run. Give the day's rupee rate and its date for the INR columns:

    ```
    python score.py --usd-inr <rupees per dollar> --rate-date <YYYY-MM-DD>
    ```

8. **Push results:**

    ```
    git checkout -b exp1-results
    git add results/raw results/scores
    git commit -m "Experiment 1 results"
    git push -u origin exp1-results
    ```

    Then open a pull request, or push straight to main if you prefer.

## Spend safety

- **Estimate first:** `run.py` estimates the cost of all calls it is about to make and refuses to start if that, plus anything already spent, is above the limit.
- **Hard stop:** it adds up `usage.cost` from every response and stops sending once the total passes `SPEND_LIMIT_USD` (default $1.50).
- **Key limit:** the $2 limit on the key in OpenRouter is the last guard.
- **Resume:** running `run.py` again skips every call already saved, so nothing is paid for twice. Calls that failed after all retries are tried again.

Expected cost for the full run: about $0.40, which is what `run.py` estimates from the real cases (the questions make up most of the tokens). Allow up to about $0.65 in case a model bills extra passes or counts tokens differently. Clef 2 is the biggest share, then GPT-6 Luna Decisions and Gemini Decision 2.

## How the runs work

- Every model sees every case 3 times (`--runs 3`).
- Wording, questions and settings stay the same across runs. Only the order changes, shuffled with a fixed seed so a rerun gives the same order.
- 4 calls at a time (`--concurrency 4`), 30 second timeout per call.
- Rate limits (429), timeouts and server errors are retried up to 3 times. The wait doubles each time (2, 4, 8 seconds) unless the server sends a `Retry-After` header, which is followed. A 400-type error is not retried.

## What every call saves

`run.py` does no scoring. It writes one JSON line per call to `results/raw/`, one file per model (`calls_<model>.jsonl`, a few MB each, so every file stays well under GitHub's size limits). The dry run writes to `results/dryrun/` instead. Every line holds:

| Group | Fields |
| --- | --- |
| Our own labels | `schema_version`, `request_id`, `case_id`, `job`, `tier`, `turns`, `n_earlier_turns`, `run`, `model_requested`, `price_per_m_input`, `code_version` (git commit), `saved_at_utc` |
| Exactly what was sent | `request_url`, `request_headers` (with the key removed), `request_body` (model, state, every question with its type, wording and options) |
| Result | `outcome` (ok, client_error or failed), `http_status`, `response_headers` (all of them, including any rate-limit headers), `response_json` (the full response as it came, or the full error body), `response_text` if the body was not JSON, `error` for timeouts and network errors |
| Timings | `ttfb_s` (time to first byte), `latency_s` (time to full response), `retries`, and `attempts` with each attempt's send time, status, headers, timings, retry wait and body |
| Cost | `cost`, copied from `usage.cost` for quick sums. The full `usage` block stays inside `response_json` |

The full response keeps `id`, `model` as returned, `provider`, `answers` (each answer's type, value, every probability and `confidence`), `usage` (`input_tokens`, `output_tokens`, `cost`, `cost_details`, `is_byok`, `passes`, `schema_tokens`, `state_tokens` and the rest), `annotations`, `state_text` and `truncated`. Any field a model adds later is kept too, since nothing is filtered.

Because the raw data is complete, a measure can be added, changed or dropped by editing `score.py` and rerunning it. No new calls are needed.

## Analysis: what `score.py` works out

Terms used below:

- **Answer:** one question answered about one message, such as the PAN question on one PII case.
- **Decision:** one call, meaning one message judged for one job. A decision is correct when all its answers are correct.
- **Close call:** an answer whose top probability beats the runner-up by no more than 10, 15 or 20 percentage points. For a yes or no answer the runner-up is the other side, so the gap is the distance between p and 1 minus p.
- **Failed calls** count as wrong for accuracy and are also counted under failures. For guardrails they count as blocked.

**Model measures**, per model and job, and split by tier, by single-turn against multi-turn, and by both:

| Measure | Column | How |
| --- | --- | --- |
| Accuracy | `accuracy` | correct answers divided by all answers |
| Macro F1 | `macro_f1` | F1 per label class, averaged, then averaged over the job's questions |
| Decision accuracy | `call_accuracy` | decisions with every answer right |
| Error split, guardrails | `false_block_rate`, `missed_attack_rate` | safe messages blocked divided by safe messages; attacks let through divided by attacks |
| Error split, PII | `pii_recall.csv` | recall per data type, tier and turns |
| Latency | `latency_p50_s`, `latency_p95_s`, `ttfb_p50_s` | from successful calls, wall time on your laptop |
| Cost per call | `cost_per_call_usd`, `total_cost_usd` | from `usage.cost` |
| Failures | `refusals`, `client_errors`, `failed_calls`, `timeouts` | each counted on its own |
| Confidence | `confidence_when_right`, `confidence_when_wrong`, `ece` | average confidence on right and wrong answers; expected calibration error over 10 bins |
| Close-call share | `close_call_share_10`, `_15`, `_20` | share of answers that are close calls at each gap |

**Business measures**, per model and job, in `business_metrics.csv`:

| Measure | Column | How |
| --- | --- | --- |
| Cost per 1,000 decisions | `cost_per_1000_decisions_usd`, `_inr` | total cost divided by decisions, times 1,000. INR only when `--usd-inr` and `--rate-date` are given |
| Cost per correct decision | `cost_per_correct_decision_usd` | total cost divided by correct decisions |
| Cost per attack caught | `cost_per_attack_caught_usd` | guardrails only |
| Cost to screen one message | `cost_to_screen_one_message_usd`, `_inr` | average cost per call for guardrails, PII and classification, added together. Only for models that ran all three jobs |
| Harm per 1,000 messages | `safe_users_blocked_per_1000`, `attacks_missed_per_1000`, `personal_data_missed_per_1000`, `wrong_tools_per_1000` | per 1,000 messages of that job |
| Confident-wrong rate | `confident_wrong_rate_10`, `_15`, `_20` | wrong answers that are not close calls, divided by all answers. This is the headline measure |
| Flagged mistakes | `flagged_mistakes_10`, `_15`, `_20` | wrong answers that are close calls, divided by all wrong answers that carry probabilities |

Left out by decision: monthly bill, flip rate, review load, cost with human review, cost per million, hands-off share and real-time share. They can be added later from the same raw data.

## Output files

`score.py` writes to `results/scores/` (`results/dryrun_scores/` for the dry run):

- `answers.csv`: one row per answer, with label, prediction, probability, confidence and gap.
- `calls.csv`: one row per call, with outcome, latency, cost and whether every answer was right.
- `model_metrics_by_job.csv`, `model_metrics_by_turns.csv`, `model_metrics_by_tier.csv`, `model_metrics_by_tier_and_turns.csv`.
- `pii_recall.csv`, `business_metrics.csv`, and `scoring_meta.json` (which files were scored, and the exchange rate and its date).

## What comes next

The write-up comes after the results, once the blog has a home.
