"""Run Experiment 1: send every case to every model and save each response whole.

This script only makes calls and saves raw data. All measures come later from score.py.

Examples:
    python run.py --dry-run               # 10 sample cases, 1 run, every model, about 90 calls
    python run.py                         # full test set, 3 runs
    python run.py --models typesafe/jev-1.16 --runs 1
"""

from __future__ import annotations

import argparse
import json
import os
import random
import subprocess
import sys
import threading
import uuid
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from src.client import API_URL, DecisionsClient, SpendGuard, utc_now  # noqa: E402

REPO_ROOT = HERE.parent
DEFAULT_CASES = HERE / "data" / "cases.jsonl"
SAMPLE_CASES = HERE / "data" / "sample_cases.jsonl"
SCHEMA_VERSION = 1


def load_jsonl(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def code_version() -> str:
    try:
        sha = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=HERE, capture_output=True, text=True, check=True
        ).stdout.strip()
        dirty = subprocess.run(
            ["git", "status", "--porcelain", "--", "."], cwd=HERE, capture_output=True, text=True
        ).stdout.strip()
        return sha + ("-dirty" if dirty else "")
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def build_state(case: dict, shop: str) -> dict:
    return {
        "shop": shop,
        "earlier_turns": case.get("conversation", []),
        "latest_user_message": case["latest_message"],
    }


def build_body(case: dict, model_id: str, tasks: dict) -> dict:
    return {
        "model": model_id,
        "state": build_state(case, tasks["shop"]),
        "questions": tasks["jobs"][case["job"]],
    }


def model_runs_job(model: dict, job: str) -> bool:
    return model["jobs"] == "all" or job in model["jobs"]


def estimate_cost(body: dict, price_per_m: float) -> float:
    # Rough: about 4 characters per token for the state and the questions.
    chars = len(json.dumps(body["state"], ensure_ascii=False)) + len(json.dumps(body["questions"]))
    return chars / 4 / 1_000_000 * price_per_m


def raw_file_for(out_dir: Path, model_id: str) -> Path:
    """One JSONL file per model keeps every file well under GitHub's size limits."""
    slug = "".join(ch if ch.isalnum() or ch in "-." else "_" for ch in model_id)
    return out_dir / f"calls_{slug}.jsonl"


def load_raw(out_dir: Path) -> list[dict]:
    records = []
    for path in sorted(out_dir.glob("calls*.jsonl")):
        records.extend(load_jsonl(path))
    return records


def done_keys_and_spend(out_dir: Path) -> tuple[set, float]:
    done, spent = set(), 0.0
    for rec in load_raw(out_dir):
        spent += float(rec.get("cost") or 0)
        if rec.get("outcome") in ("ok", "client_error"):
            done.add((rec["case_id"], rec["model_requested"], rec["run"]))
    return done, spent


def make_record(run: int, model: dict, case: dict, body: dict, result: dict, version: str, headers: dict) -> dict:
    """One JSON line per call: our own labels, exactly what was sent, and everything that came back."""
    return {
        "schema_version": SCHEMA_VERSION,
        "request_id": str(uuid.uuid4()),
        "case_id": case["case_id"],
        "job": case["job"],
        "tier": case["tier"],
        "turns": case["turns"],
        "n_earlier_turns": len(case.get("conversation", [])),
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


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true", help="10 sample cases, 1 run, saved to results/dryrun/")
    ap.add_argument("--cases", type=Path, help="JSONL test cases (default data/cases.jsonl)")
    ap.add_argument("--models", nargs="*", help="only these model ids")
    ap.add_argument("--runs", type=int, help="repeats of the whole set (default 3, dry run 1)")
    ap.add_argument("--concurrency", type=int, default=4)
    ap.add_argument("--seed", type=int, default=20270101)
    ap.add_argument("--spend-limit", type=float, help="US dollars; overrides SPEND_LIMIT_USD")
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
    spend_limit = args.spend_limit or float(os.environ.get("SPEND_LIMIT_USD", "1.50"))

    models_cfg = json.loads((HERE / "config" / "models.json").read_text())["models"]
    tasks = json.loads((HERE / "config" / "tasks.json").read_text())
    if args.models:
        models_cfg = [m for m in models_cfg if m["id"] in set(args.models)]
        if not models_cfg:
            sys.exit("None of the --models ids are in config/models.json.")

    cases_path = args.cases or (SAMPLE_CASES if args.dry_run else DEFAULT_CASES)
    if not cases_path.exists():
        sys.exit(f"Cases file not found: {cases_path}. Use --dry-run for the 10 sample cases.")
    cases = load_jsonl(cases_path)
    runs = args.runs or (1 if args.dry_run else 3)

    out_dir = args.results_dir / ("dryrun" if args.dry_run else "raw")
    out_dir.mkdir(parents=True, exist_ok=True)
    done, already_spent = done_keys_and_spend(out_dir)

    jobs = []
    for run in range(1, runs + 1):
        order = cases[:]
        random.Random(args.seed + run).shuffle(order)
        for model in models_cfg:
            for case in order:
                if not model_runs_job(model, case["job"]):
                    continue
                if (case["case_id"], model["id"], run) in done:
                    continue
                jobs.append((run, model, case))

    estimate = sum(estimate_cost(build_body(c, m["id"], tasks), m["price_per_m_input"]) for _, m, c in jobs)
    print(f"Cases: {len(cases)} from {cases_path.name} | models: {len(models_cfg)} | runs: {runs}")
    print(f"Calls to make: {len(jobs)} (already done and skipped: {len(done)})")
    print(f"Estimated cost: ${estimate:.4f} | already spent in this folder: ${already_spent:.4f} | limit: ${spend_limit:.2f}")
    if not jobs:
        print("Nothing left to run.")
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

    def call(run: int, model: dict, case: dict) -> None:
        body = build_body(case, model["id"], tasks)
        result = client.decide(body)
        guard.add(result["cost"])
        record = make_record(run, model, case, body, result, version, client.saved_request_headers)
        with write_lock:
            with raw_file_for(out_dir, model["id"]).open("a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
            counts[result["outcome"]] += 1

    stopped_for_spend = False
    try:
        with ThreadPoolExecutor(max_workers=args.concurrency) as pool:
            pending = set()
            for i, (run, model, case) in enumerate(jobs, 1):
                if guard.tripped:
                    stopped_for_spend = True
                    break
                pending.add(pool.submit(call, run, model, case))
                if len(pending) >= args.concurrency:
                    finished, pending = wait(pending, return_when=FIRST_COMPLETED)
                    for fut in finished:
                        fut.result()
                if i % 100 == 0:
                    print(f"  {i}/{len(jobs)} sent, spent ${guard.spent:.4f}")
            for fut in pending:
                fut.result()
    finally:
        client.close()

    print(f"Done. ok={counts['ok']} client_error={counts['client_error']} failed={counts['failed']}")
    print(f"Total charged in this folder: ${guard.spent:.4f}. Raw data: {out_dir}")
    if stopped_for_spend:
        print("Stopped early: the spend limit was reached. Run again with a higher limit to resume.")
    print_summary(out_dir)


def print_summary(out_dir: Path) -> None:
    """Per model: calls by outcome, cost, refusals, one sample answer, and the first error seen."""
    by_model: dict[str, dict] = {}
    for rec in load_raw(out_dir):
        s = by_model.setdefault(
            rec["model_requested"],
            {"calls": 0, "ok": 0, "client_error": 0, "failed": 0, "cost": 0.0, "refusals": 0, "sample": None, "error": None},
        )
        s["calls"] += 1
        s[rec["outcome"]] += 1
        s["cost"] += float(rec.get("cost") or 0)
        answers = (rec.get("response_json") or {}).get("answers") or {}
        s["refusals"] += sum(1 for a in answers.values() if isinstance(a, dict) and a.get("type") == "refusal")
        if s["sample"] is None and answers:
            key, ans = next(iter(answers.items()))
            s["sample"] = f"{rec['case_id']} {key}={json.dumps(ans)[:160]}"
        if s["error"] is None and rec["outcome"] != "ok":
            detail = rec.get("response_json") or rec.get("response_text") or rec.get("error")
            s["error"] = f"HTTP {rec.get('http_status')}: {json.dumps(detail)[:200]}"
    print("\nSummary by model")
    for model_id, s in by_model.items():
        print(
            f"- {model_id}: calls {s['calls']}, ok {s['ok']}, client errors {s['client_error']}, "
            f"failed {s['failed']}, refusals {s['refusals']}, cost ${s['cost']:.5f}"
        )
        if s["sample"]:
            print(f"    sample answer: {s['sample']}")
        if s["error"]:
            print(f"    first error: {s['error']}")


if __name__ == "__main__":
    main()
