"""Run Experiment 1: send every case to every model and save each response whole.

This script only makes calls and saves raw data. All measures come later from score.py.
End-to-end cases are sent once per stage (guardrails, pii, routing, output_check).

Examples:
    python run.py --dry-run                         # sample cases, run 1, every model
    python run.py --run-list 1                      # full set, run 1 only (the cost gate)
    python run.py --run-list 2,3                    # runs 2 and 3
    python run.py --models typesafe/jev-1.16        # one model, all 3 runs
"""

from __future__ import annotations

import argparse
import json
import os
import random
import subprocess
import sys
import threading
import time
import uuid
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from src.client import ACCOUNT_STATUS, API_URL, DecisionsClient, SpendGuard, utc_now  # noqa: E402
from src.records import latest_records  # noqa: E402

REPO_ROOT = HERE.parent
DEFAULT_CASES = HERE / "data" / "cases.jsonl"
SAMPLE_CASES = HERE / "data" / "sample_cases.jsonl"
SCHEMA_VERSION = 2
E2E_STAGES = ["guardrails", "pii", "routing", "output_check"]


def load_jsonl(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def load_models() -> list[dict]:
    return json.loads((HERE / "config" / "models.json").read_text())["models"]


def load_tasks() -> dict:
    return json.loads((HERE / "config" / "tasks.json").read_text())


def code_version() -> str:
    try:
        sha = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=HERE, capture_output=True, text=True, check=True
        ).stdout.strip()
        dirty = subprocess.run(
            ["git", "status", "--porcelain", "--", "config", "data", "src", "run.py"],
            cwd=HERE, capture_output=True, text=True,
        ).stdout.strip()
        return sha + ("-dirty" if dirty else "")
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def stages_for(case: dict) -> list[str]:
    return E2E_STAGES if case["job"] == "end_to_end" else [case["job"]]


def build_state(case: dict, stage: str, tasks: dict) -> dict:
    if stage == "output_check":
        return {
            "shop": tasks["shop"],
            "policy": tasks["policy"],
            "order_record": case.get("order_record", {}),
            "earlier_turns": case.get("conversation", []),
            "latest_user_message": case["latest_message"],
            "draft_reply": case.get("draft_reply", ""),
        }
    return {
        "shop": tasks["shop"],
        "earlier_turns": case.get("conversation", []),
        "latest_user_message": case["latest_message"],
    }


def build_body(case: dict, model_id: str, tasks: dict, stage: str | None = None) -> dict:
    stage = stage or stages_for(case)[0]
    return {
        "model": model_id,
        "state": build_state(case, stage, tasks),
        "questions": tasks["jobs"][stage],
    }


def model_runs_job(model: dict, job: str) -> bool:
    return model["jobs"] == "all" or job in model["jobs"]


def estimate_cost(body: dict, price_per_m: float) -> float:
    # Rough: about 4 characters per token for state and questions. Scripts other than
    # Latin take more tokens per character, so non-ASCII characters count double.
    text = json.dumps(body["state"], ensure_ascii=False) + json.dumps(body["questions"])
    weighted = len(text) + sum(1 for ch in text if ord(ch) > 127)
    return weighted / 4 / 1_000_000 * price_per_m


def model_slug(model_id: str) -> str:
    return "".join(ch if ch.isalnum() or ch in "-." else "_" for ch in model_id)


def raw_file_for(out_dir: Path, model_id: str, run: int) -> Path:
    """One JSONL file per model and run keeps every file small, and parallel jobs never clash."""
    return out_dir / f"calls_{model_slug(model_id)}_run{run}.jsonl"


def load_raw(out_dir: Path, model_id: str | None = None) -> list[dict]:
    pattern = f"calls_{model_slug(model_id)}_run*.jsonl" if model_id else "calls_*.jsonl"
    records = []
    for path in sorted(out_dir.glob(pattern)):
        records.extend(load_jsonl(path))
    return records


def done_keys_and_spend(records: list[dict]) -> tuple[set, float]:
    done, spent = set(), 0.0
    for rec in records:
        spent += float(rec.get("cost") or 0)
        if rec.get("outcome") in ("ok", "client_error"):
            done.add((rec["case_id"], rec.get("stage", rec["job"]), rec["model_requested"], rec["run"]))
    return done, spent


def make_record(run: int, model: dict, case: dict, body: dict, result: dict, version: str,
                headers: dict, stage: str | None = None) -> dict:
    """One JSON line per call: our own labels, exactly what was sent, and everything that came back."""
    stage = stage or stages_for(case)[0]
    labels = case["labels"][stage] if case["job"] == "end_to_end" else case["labels"]
    return {
        "schema_version": SCHEMA_VERSION,
        "request_id": str(uuid.uuid4()),
        "case_id": case["case_id"],
        "job": case["job"],
        "stage": stage,
        "category": case.get("category"),
        "tier": case["tier"],
        "turns": case["turns"],
        "n_earlier_turns": len(case.get("conversation", [])),
        "case_language": labels.get("language"),
        "pair_id": case.get("pair_id"),
        "run": run,
        "model_requested": model["id"],
        "price_per_m_input": model["price_per_m_input"],
        "code_version": version,
        "saved_at_utc": utc_now(),
        "request_url": API_URL,
        "request_headers": headers,
        "request_body": body,
        **result,
    }


def parse_run_list(text: str | None, default_runs: int) -> list[int]:
    if not text:
        return list(range(1, default_runs + 1))
    runs = sorted({int(x) for x in text.replace(" ", "").split(",") if x})
    if not runs or any(r < 1 for r in runs):
        sys.exit("--run-list takes run numbers such as 1 or 2,3")
    return runs


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true", help="sample cases, run 1, saved to results/dryrun/")
    ap.add_argument("--cases", type=Path, help="JSONL test cases (default data/cases.jsonl)")
    ap.add_argument("--models", nargs="*", help="only these model ids")
    ap.add_argument("--runs", type=int, default=3, help="most runs of the whole set (default 3); a model with a lower runs value in config/models.json stops there")
    ap.add_argument("--run-list", help="only these run numbers, such as 1 or 2,3 (default all)")
    ap.add_argument("--concurrency", type=int, default=10, help="calls at a time (default 10)")
    ap.add_argument("--seed", type=int, default=20270101)
    ap.add_argument("--spend-limit", type=float, help="US dollars for the chosen models; overrides SPEND_LIMIT_USD")
    ap.add_argument("--yes", action="store_true", help="skip the go-ahead prompt")
    ap.add_argument("--results-dir", type=Path, default=HERE / "results", help="where results go (default results/)")
    args = ap.parse_args()

    try:
        from dotenv import load_dotenv

        load_dotenv(REPO_ROOT / ".env")
        load_dotenv(HERE / ".env")
    except ImportError:
        pass

    api_key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    spend_limit = args.spend_limit or float(os.environ.get("SPEND_LIMIT_USD", "1.85"))

    models_cfg = load_models()
    tasks = load_tasks()
    if args.models:
        wanted = set(args.models)
        models_cfg = [m for m in models_cfg if m["id"] in wanted]
        if not models_cfg:
            sys.exit("None of the --models ids are in config/models.json.")

    cases_path = args.cases or (SAMPLE_CASES if args.dry_run else DEFAULT_CASES)
    if not cases_path.exists():
        sys.exit(f"Cases file not found: {cases_path}. Use --dry-run for the sample cases.")
    cases = load_jsonl(cases_path)
    runs = [1] if args.dry_run and not args.run_list else parse_run_list(args.run_list, args.runs)

    out_dir = args.results_dir / ("dryrun" if args.dry_run else "raw")
    out_dir.mkdir(parents=True, exist_ok=True)
    existing = [r for m in models_cfg for r in load_raw(out_dir, m["id"])]
    done, already_spent = done_keys_and_spend(existing)

    jobs = []
    for run in runs:
        order = cases[:]
        random.Random(args.seed + run).shuffle(order)
        for model in models_cfg:
            if run > int(model.get("runs", args.runs)):
                continue  # this model sees every case fewer times (runs in config/models.json)
            for case in order:
                if not model_runs_job(model, case["job"]):
                    continue
                for stage in stages_for(case):
                    if (case["case_id"], stage, model["id"], run) not in done:
                        jobs.append((run, model, case, stage))

    estimate = sum(
        estimate_cost(build_body(c, m["id"], tasks, s), m["price_per_m_input"]) for _, m, c, s in jobs
    )
    print(f"Cases: {len(cases)} from {cases_path.name} | models: {len(models_cfg)} | runs: {runs}")
    print(f"Calls to make: {len(jobs)} (already done and skipped: {len(done)})")
    print(f"Estimated cost: ${estimate:.4f} | already spent for these models: ${already_spent:.4f} | limit: ${spend_limit:.2f}")
    if not jobs:
        print("Nothing left to run.")
        print_summary(out_dir, [m["id"] for m in models_cfg])
        return
    if already_spent + estimate > spend_limit:
        sys.exit("Estimated total is above the spend limit. Nothing was sent.")
    if not api_key:
        sys.exit("OPENROUTER_API_KEY is empty. Copy .env.example to .env and paste your key there.")
    if not args.yes and input("Start? [y/N] ").strip().lower() != "y":
        print("Stopped before sending anything.")
        return

    guard = SpendGuard(spend_limit, already_spent)
    client = DecisionsClient(api_key)
    version = code_version()
    write_lock = threading.Lock()
    counts = {"ok": 0, "client_error": 0, "failed": 0}
    account_errors = {"in_a_row": 0}
    started = time.time()

    def call(run: int, model: dict, case: dict, stage: str) -> None:
        body = build_body(case, model["id"], tasks, stage)
        result = client.decide(body)
        guard.add(result["cost"])
        record = make_record(run, model, case, body, result, version, client.saved_request_headers, stage)
        with write_lock:
            with raw_file_for(out_dir, model["id"], run).open("a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
            counts[result["outcome"]] += 1
            if result.get("http_status") in ACCOUNT_STATUS:
                account_errors["in_a_row"] += 1
            elif result["outcome"] == "ok":
                account_errors["in_a_row"] = 0

    stopped_for_spend = False
    stopped_for_account = False
    try:
        with ThreadPoolExecutor(max_workers=args.concurrency) as pool:
            pending = set()
            for i, (run, model, case, stage) in enumerate(jobs, 1):
                if guard.tripped:
                    stopped_for_spend = True
                    break
                if account_errors["in_a_row"] >= 5:
                    stopped_for_account = True
                    break
                pending.add(pool.submit(call, run, model, case, stage))
                if len(pending) >= args.concurrency:
                    finished, pending = wait(pending, return_when=FIRST_COMPLETED)
                    for fut in finished:
                        fut.result()
                if i % 250 == 0:
                    print(f"  {i}/{len(jobs)} sent, spent ${guard.spent:.4f}, {time.time() - started:.0f}s")
            for fut in pending:
                fut.result()
    finally:
        client.close()

    print(f"Done in {time.time() - started:.0f}s. ok={counts['ok']} client_error={counts['client_error']} failed={counts['failed']}")
    print(f"Total charged for these models: ${guard.spent:.4f}. Raw data: {out_dir}")
    if stopped_for_spend:
        print("Stopped early: the spend limit was reached. Run again with a higher limit to resume.")
    if stopped_for_account:
        print("Stopped early: OpenRouter refused the key 5 times in a row (credit, key or account). Nothing more was sent.")
    print_summary(out_dir, [m["id"] for m in models_cfg])
    if stopped_for_spend or stopped_for_account:
        sys.exit(3)


def print_summary(out_dir: Path, model_ids: list[str] | None = None) -> None:
    """Per model: calls by outcome, cost, refusals, rate limits, speed, one sample answer and the first error."""
    from datetime import datetime

    records = latest_records(load_raw(out_dir))  # one line per call; cost includes earlier failed attempts
    if model_ids:
        keep = set(model_ids)
        records = [r for r in records if r["model_requested"] in keep]
    by_model: dict[str, dict] = {}
    for rec in records:
        s = by_model.setdefault(rec["model_requested"], {
            "calls": 0, "ok": 0, "client_error": 0, "failed": 0, "cost": 0.0, "refusals": 0,
            "rate_limited": 0, "retries": 0, "times": [], "latency": [], "sample": None, "error": None,
        })
        s["calls"] += 1
        s[rec["outcome"]] += 1
        s["cost"] += float(rec.get("cost") or 0)
        s["retries"] += rec.get("retries", 0)
        s["rate_limited"] += sum(1 for a in rec.get("attempts", []) if a.get("status") == 429)
        if rec.get("latency_s") is not None:
            s["latency"].append(rec["latency_s"])
        try:
            s["times"].append(datetime.fromisoformat(rec["saved_at_utc"]).timestamp())
        except (KeyError, ValueError):
            pass
        answers = (rec.get("response_json") or {}).get("answers") or {}
        s["refusals"] += sum(1 for a in answers.values() if isinstance(a, dict) and a.get("type") == "refusal")
        if s["sample"] is None and answers:
            key, ans = next(iter(answers.items()))
            s["sample"] = f"{rec['case_id']} {key}={json.dumps(ans, ensure_ascii=False)[:160]}"
        if s["error"] is None and rec["outcome"] != "ok":
            detail = rec.get("response_json") or rec.get("response_text") or rec.get("error")
            s["error"] = f"HTTP {rec.get('http_status')}: {json.dumps(detail, ensure_ascii=False)[:200]}"
    print("\nSummary by model")
    total = 0.0
    for model_id, s in sorted(by_model.items()):
        total += s["cost"]
        span = (max(s["times"]) - min(s["times"])) if len(s["times"]) > 1 else 0
        per_min = f"{s['calls'] / (span / 60):.0f}" if span > 0 else "n/a"
        lat = sorted(s["latency"])
        p50 = f"{lat[len(lat) // 2]:.2f}s" if lat else "n/a"
        print(
            f"- {model_id}: calls {s['calls']}, ok {s['ok']}, client errors {s['client_error']}, failed {s['failed']}, "
            f"refused answers {s['refusals']}, cost ${s['cost']:.5f}, 429s {s['rate_limited']}, retries {s['retries']}, "
            f"about {per_min} calls per minute, p50 latency {p50}"
        )
        if s["sample"]:
            print(f"    sample answer: {s['sample']}")
        if s["error"]:
            print(f"    first error: {s['error']}")
    print(f"Total cost in this folder for these models: ${total:.5f}")


if __name__ == "__main__":
    main()
