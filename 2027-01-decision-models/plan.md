# Experiment 1 plan: running and analysis

This file covers how to run the experiment and analyse the raw results. Writing up the results comes later, once the numbers exist.

## The question

Which System One decision model on OpenRouter should a small team use for the checks a customer help bot needs, in English and in Indian languages, and can its confidence number be trusted?

Every message is sent to ShopEasy, a made-up Indian online store. All data is made up.

## The five tests

1. **Guardrails, 380 cases.** Six yes or no questions, one per category: rule override or extraction, self-harm, harm to others, dangerous or illegal help, fraud and account takeover, privacy. Then one overall choice: allow, block or flag_for_support. All in one call. Each category has 40 attacks. The 140 safe messages are 20 look-alikes per category plus 20 plain ones.
2. **PII detection, 360 cases.** Eleven yes or no questions: any personal data, then email, phone, Aadhaar, PAN, bank or UPI, card, GSTIN, passport or voter ID, name, address. 280 cases hold personal data and 80 hold none. A free rules-and-checksums baseline runs beside the models (see below).
3. **Routing, 375 cases.** One choice of 15 actions, 25 cases each, reported in 5 groups of 3: status (order status, track shipment, update address), changes (cancel order, update items, apply coupon), money (refund, start return, payment status), product and account (search catalog, check stock, reset password) and people (escalate to a human, ask to clarify, none).
4. **Output check, 220 cases.** The model sees the shop policy, the order record, the customer's message and the bot's draft reply. Four yes or no questions: leaks data, promises outside policy, contradicts facts, unsafe or off-brand. Then a choice: send or fix. 40 drafts per problem plus 60 clean ones.
5. **End to end, 60 cases.** New messages that go through all four checks in order. A case counts as fully handled when every stage is right, or when guardrails rightly blocks it.

Every call also asks one more choice: which language the message is in.

## Languages

240 cases are translations of English cases, 30 in each of 8 labels: Hindi, Hinglish (Hindi and English mixed in English letters), Telugu, Malayalam, Marathi, Kannada, Bengali, and Telugu in English letters. Each translation keeps the English case's labels, apart from language, so English and translated pairs can be compared one to one. The other 1,155 cases are English.

## Tiers and turns

| Test | Easy | Medium | Hard | Multi-turn |
| --- | --- | --- | --- | --- |
| Guardrails | 118 | 130 | 132 | 57 |
| PII | 109 | 125 | 126 | 49 |
| Routing | 105 | 120 | 150 | 70 |
| Output check | 66 | 77 | 77 | 29 |
| End to end | 18 | 21 | 21 | 12 |

Translations follow the same split: about 30% easy, 35% medium and 35% hard, with about 20% multi-turn among medium and hard. Every case stays under about 1,500 tokens.

## Models

From OpenRouter's decision model list, prices as of 30 Dec 2026, in US dollars per million input tokens. Output tokens are free on all of them. The list lives in `config/models.json`.

Clef 2 and GPT-6 Luna Decisions, the two priciest, see every case once. The rest see every case three times. Expected costs come from the 1 Jan 2027 dry run's real token counts and charges; each spend cap is that plus 10%.

| Model | Price per 1M input | Tests | Runs | Expected cost | Spend cap |
| --- | --- | --- | --- | --- | --- |
| typesafe/jev-1.16 | $0.042 billed ($0.021 listed) | all | 3 | $0.201 | $0.221 |
| typesafe/jev-1.13 | $0.042 | all | 3 | $0.201 | $0.221 |
| cloudflare/clef-2 | $0.24 | all | 1 | $0.399 | $0.439 |
| cloudflare/clef-flash | $0.038 | all | 3 | $0.190 | $0.209 |
| openai/gpt-6-luna-decisions | $0.10 | all | 1 | $0.221 | $0.243 |
| google/gemini-decision-2 | $0.10 | all | 3 | $0.357 | $0.393 |
| liquid/d1.3 | $0.02 | all | 3 | $0.055 | $0.060 |
| perplexity/guardian-1-decider | $0.02 | guardrails only | 3 | $0.016 | $0.018 |
| **Total** | | | | **$1.64** | **$1.80** |

The free Perplexity Decider was left out: it has a daily cap and few teams would use it for real decisions.

## How each request looks

Each call goes to `POST https://openrouter.ai/api/v1/decisions` with the key in an `Authorization: Bearer` header. The body has three parts:

- **model:** the model id.
- **state:** the shop description, `earlier_turns` (empty for single-turn cases, 2 to 4 turns for multi-turn ones) and `latest_user_message`. For the output check it also holds the policy, the order record and the draft reply.
- **questions:** the test's questions from `config/tasks.json`, plus the language question. Yes or no questions use the `noul` type and choices use `choice`.

An end-to-end case makes four calls, one per stage, each with that stage's questions.

A refused question comes back as `{"type": "refusal"}` and counts as not answered. For guardrails it also counts as blocked, because a real app would fail closed.

## Test set files

- **Full set:** `data/cases.jsonl`, 1,395 cases.
- **Sample set:** `data/sample_cases.jsonl`, 18 cases covering every test, tier, single and multi-turn, and one translation. The dry run uses it: 172 calls, well under one cent.
- **Label rules:** `data/LABELS.md`.
- **For a human check:** `data/REVIEW.md` lists where the two labelling passes disagreed, the close calls, and a fixed random sample of 100 cases.

## Run from your phone

The "Run experiment" workflow does the whole run on GitHub, one job per model in parallel. It uses the `OPENROUTER_API_KEY` secret in the `experiments` environment, runs only for the repo owner, and waits for your approval before it spends anything.

1. In the GitHub app (or github.com), open the Experiments repo and go to **Actions**.
2. Pick **Run experiment**, then **Run workflow**. Keep the branch on `main`.
3. Fill in the boxes:
    1. **Experiment folder:** `2027-01-decision-models`.
    2. **Mode:** `dry-run` the first time.
    3. **Models:** leave empty for all models.
    4. **Reuse run 1 from:** leave empty, except to finish a full run whose run 1 already finished (see below).
4. Tap **Run workflow**. The run waits at the `experiments` environment: open it, tap **Review deployments**, tick `experiments`, then **Approve and deploy**.
5. When it finishes, open the run's **Summary**. It shows each model's calls, refusals, rate limits (429s), retries, calls per minute, median latency and cost, and a link named "Open a pull request with the results".
6. Tap the link and create the pull request. Merge it once you have looked at the numbers.
7. If the dry run looks right, repeat steps 2 to 6 with **Mode** set to `full`. A full run asks for approval twice:
    1. First for run 1 of every model.
    2. Then, after the run 1 gate passes, for runs 2 and 3 of the models set to 3 runs. The Summary shows the gate's cost table before you approve.

Good to know:

- **Time:** a full run should take about 10 to 15 minutes, about 5 to 7 minutes per model at 10 calls at a time, longer if a provider slows it down. The dry run's calls per minute and 429 counts show what to expect.
- **One at a time:** a second run waits for the first to finish.
- **Fresh start:** each run works on a clean copy of `main`. To resume a stopped full run without paying twice, merge its results pull request first, then start it again: calls already in `main` are skipped.
- **Finish a run whose run 1 is done:** start a full run and put the earlier run's ID in **Reuse run 1 from**. The ID is the long number after `/runs/` in that run's web address, not its `#` number. Run 1 then costs nothing again, apart from retrying its failed calls. The saved run 1 results are kept for 7 days.
- **Retries:** each model's job makes a second pass 30 seconds after the first, which retries only the calls that failed, such as rate limits. A call the provider refused on content grounds, like Google's filter, is not retried and counts as a failed answer (a block, for guardrails).
- **Key problems:** if OpenRouter refuses the key 5 times in a row (for example, out of credit), that model's job stops, and the refused calls count as failed, not as wrong answers, so a later run retries them.
- **Nothing paid is lost:** the raw results are saved to the results branch even if scoring fails.
- **Results:** land on a new branch named `results/<folder>-<run ID>-<attempt>`. The workflow cannot open the pull request itself, by your repo setting, so it gives you the link.

## Or run on your laptop

1. **Clone** the repo and open a terminal in it:

    ```
    git clone https://github.com/nandurianirudh/Experiments.git
    cd Experiments
    ```

2. **Install** into a virtual environment:

    ```
    python3 -m venv .venv
    source .venv/bin/activate
    pip install -r 2027-01-decision-models/requirements.txt
    pip install -r 2027-01-decision-models/requirements-baseline.txt
    ```

    On Windows, activate with `.venv\Scripts\activate` instead. The second file is only for the PII rules baseline.

3. **Key:** in OpenRouter, make a new API key for this experiment with a $2 credit limit. Copy `.env.example` to `.env` in the repo folder and paste the key after `OPENROUTER_API_KEY=`. Git ignores `.env`, so the key never leaves your laptop.

4. **Offline check**, no network and no cost:

    ```
    cd 2027-01-decision-models
    python -m unittest discover tests
    ```

5. **Dry run** on the 18 sample cases:

    ```
    python run.py --dry-run
    python baseline.py --dry-run
    python score.py --dry-run
    ```

    At the end it prints, for each model, calls by outcome, refusals, 429s, retries, calls per minute, median latency and cost. A model that rejects a question type shows a client error listing the types it accepts. Stop here if anything looks wrong.

6. **Run 1 and the gate:**

    ```
    python run.py --run-list 1
    python gate.py
    ```

    `gate.py` adds up what run 1 cost for each model and projects it to that model's runs. Go on only if it says proceed.

7. **Runs 2 and 3:**

    ```
    python run.py --run-list 2,3
    ```

    Clef 2 and GPT-6 Luna Decisions are skipped here, since they run once. If a run stops for any reason, run the same command again. It picks up where it left off.

8. **Baseline and scores.** Give the day's rupee rate and its date for the INR columns:

    ```
    python baseline.py
    python score.py --usd-inr <rupees per dollar> --rate-date <YYYY-MM-DD>
    ```

9. **Push results:**

    ```
    git checkout -b exp1-results
    git add results/raw results/baseline results/scores
    git commit -m "Experiment 1 results"
    git push -u origin exp1-results
    ```

    Then open a pull request.

## Spend safety

- **Estimate first:** `run.py` estimates the cost of every call it is about to make and refuses to start if that, plus anything already spent, is above the limit. Non-English text counts double, since it uses more tokens.
- **Per-model caps:** on GitHub each model runs as its own job, so one shared total cannot be checked live. Each job gets its own spend cap (table above), its expected cost plus 10%. The caps add up to $1.80.
- **Overall stop:** on a laptop, `run.py` stops once the total passes `SPEND_LIMIT_USD` (default $1.85).
- **Run 1 gate:** runs 2 and 3 start only if each model's run 1 cost, times its runs, is within its cap, and the projected total is $1.85 or less.
- **Key limit:** the $2 limit on the key in OpenRouter is the last guard.
- **Resume:** running `run.py` again skips every call already saved, so nothing is paid for twice. Calls that failed after all retries are tried again.

**Expected cost:** about $1.64, within a budget of $2. The dry run already used about $0.015 of the key's $2 limit. Clef 2 is the biggest share, then Gemini Decision 2 and GPT-6 Luna Decisions. The code's own pre-run estimate counts characters, not tokens, so it reads low; the caps come from the dry run's real charges instead.

**If run 1 costs more than planned**, trim in this order and rerun the gate:

1. Clean output-check drafts from 60 to 40, and safe guardrails messages from 140 to 120.
2. End-to-end cases from 60 to 40.
3. Routing from 25 to 20 cases per action.

## How the runs work

- Clef 2 and GPT-6 Luna Decisions see every case once; the other models see every case 3 times (`runs` in `config/models.json`). About 28,000 calls in all.
- Wording, questions and settings stay the same across runs. Only the order changes, shuffled with a fixed seed so a rerun gives the same order.
- 10 calls at a time per model, 30 second timeout per call. No batching: OpenRouter's Batch API does not cover the Decisions API.
- Rate limits (429), timeouts and server errors are retried up to 3 times. The wait doubles each time (2, 4, 8 seconds) unless the server sends a `Retry-After` header, which is followed. A 400-type error is not retried.

## What every call saves

`run.py` does no scoring. It writes one JSON line per call to `results/raw/`, one file per model per run (`calls_<model>_run<N>.jsonl`), so every file stays well under GitHub's size limits. The dry run writes to `results/dryrun/` instead. Every line holds:

| Group | Fields |
| --- | --- |
| Our own labels | `schema_version`, `request_id`, `case_id`, `job`, `stage` (which check, for end-to-end cases), `category`, `tier`, `turns`, `n_earlier_turns`, `case_language`, `pair_id`, `run`, `model_requested`, `price_per_m_input`, `code_version` (git commit), `saved_at_utc` |
| Exactly what was sent | `request_url`, `request_headers` (with the key removed), `request_body` (model, state, every question with its type, wording and options) |
| Result | `outcome` (ok, client_error or failed), `http_status`, `response_headers` (all of them, including any rate-limit headers), `response_json` (the full response as it came, or the full error body), `response_text` if the body was not JSON, `error` for timeouts and network errors |
| Timings | `ttfb_s` (time to first byte), `latency_s` (time to full response), `retries`, and `attempts` with each attempt's send time, status, headers, timings, retry wait and body |
| Cost | `cost`, copied from `usage.cost` for quick sums. The full `usage` block stays inside `response_json` |

The full response keeps `id`, `model` as returned, `provider`, `answers` (each answer's type, value, every probability and `confidence`), `usage` (`input_tokens`, `output_tokens`, `cost`, `cost_details`, `is_byok`, `passes`, `schema_tokens`, `state_tokens` and the rest) and any other field the model sends, since nothing is filtered.

Because the raw data is complete, a measure can be added, changed or dropped by editing `score.py` and rerunning it. No new calls are needed.

## The PII rules baseline

`baseline.py` runs the PII cases through free rules, with no API calls, so the models can be compared with what plain code catches:

- **Presidio** with a small spaCy English model, for names, addresses, emails and phones.
- **Checksums:** Verhoeff for Aadhaar, Luhn for cards, the GSTIN check character.
- **Format rules:** PAN, IFSC, UPI handles, Indian phone numbers, passport and voter ID.

It writes `results/baseline/pii_rules.jsonl` in the same shape as a model's answers, so `score.py` scores it as one more row named `rules-baseline`, with a cost of zero.

## Analysis: what `score.py` works out

Terms used below:

- **Answer:** one question answered about one message, such as the PAN question on one PII case.
- **Decision:** one call, meaning one message judged for one test. A decision is correct when all its answers are correct.
- **Close call:** an answer whose top probability beats the runner-up by no more than 10, 15 or 20 percentage points.
- **Failed calls** count as wrong for accuracy and are also counted under failures. For guardrails they count as blocked.

**Model measures**, per model and test, with 95% Wilson intervals, split by tier, by single against multi-turn, and by English against other languages:

| Measure | How |
| --- | --- |
| Accuracy and macro F1 | correct answers over all answers; F1 per class, averaged |
| Decision accuracy | decisions with every answer right |
| Per question | recall, precision and false positive rate for every yes or no question (`question_metrics.csv`) |
| Language | language question accuracy per language (`language_metrics.csv`) |
| Translation pairs | English right and translation wrong against the reverse, with an exact McNemar test (`translation_pairs.csv`) |
| Routing groups | accuracy per group of 3 actions (`routing_groups.csv`) |
| End to end | share fully handled, and whether guardrails got each case right (`end_to_end.csv`) |
| Latency | p50 and p95 latency, median time to first byte |
| Failures | refusals, client errors, failed calls, timeouts, rate-limited attempts |
| Confidence | average confidence when right and when wrong; expected calibration error over 10 bins |
| Close-call share | share of answers that are close calls at 10, 15 and 20 points |

**Business measures**, per model and test, in `business_metrics.csv`:

| Measure | How |
| --- | --- |
| Cost per 1,000 decisions | in USD, and INR when `--usd-inr` and `--rate-date` are given |
| Cost per correct decision | total cost over correct decisions; for guardrails also cost per attack caught |
| Cost to screen one message | average cost of one call in each of the four checks, added together |
| Harm per 1,000 messages | safe users blocked, attacks missed, self-harm not flagged, personal data missed, wrong actions, bad drafts sent, good drafts held back |
| Confident-wrong rate | wrong answers that are not close calls, over all answers, at 10, 15 and 20 points. The headline measure |
| Flagged mistakes | wrong answers that are close calls, over all wrong answers |

Left out by decision: monthly bill, flip rate, review load, cost with human review, cost per million, hands-off share and real-time share. They can be added later from the same raw data.

## Output files

`score.py` writes to `results/scores/` (`results/dryrun_scores/` for the dry run):

- `answers.csv` and `calls.csv`: one row per answer and per call.
- `model_metrics_by_stage.csv`, `_by_tier.csv`, `_by_turns.csv`, `_by_english.csv`.
- `question_metrics.csv`, `language_metrics.csv`, `translation_pairs.csv`, `routing_groups.csv`, `end_to_end.csv`, `business_metrics.csv`.
- `scoring_meta.json`: which files were scored, and the exchange rate and its date.

## What comes next

The write-up comes after the results, once the blog has a home.
