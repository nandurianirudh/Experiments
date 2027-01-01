"""Score Experiment 1 from the saved raw responses. Makes no API calls.

Reads every results/raw/calls_*.jsonl file (or results/dryrun/ with --dry-run), joins each answer to its
label, and writes every agreed measure to CSV files. Rerun it any time: adding or dropping a
measure never needs new calls, because the raw responses are kept whole.

Examples:
    python score.py --dry-run
    python score.py --usd-inr 85.50 --rate-date 2027-01-05
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
BANDS = (10, 15, 20)


def load_jsonl(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def gap_points(qtype: str, answer: dict) -> float | None:
    """Gap between the top answer's probability and the runner-up's, in percentage points."""
    if qtype == "noul":
        p = answer.get("noul")
        return None if p is None else abs(2 * float(p) - 1) * 100
    probs = answer.get("probabilities")
    if isinstance(probs, dict) and len(probs) >= 2:
        top = sorted((float(v) for v in probs.values()), reverse=True)
        return (top[0] - top[1]) * 100
    return None


def answer_rows(records: list[dict], cases: dict[str, dict]) -> pd.DataFrame:
    rows = []
    for rec in records:
        case = cases.get(rec["case_id"])
        if case is None:
            continue
        questions = rec["request_body"]["questions"]
        answers = ((rec.get("response_json") or {}).get("answers") or {}) if rec["outcome"] == "ok" else {}
        for key, q in questions.items():
            ans = answers.get(key)
            label = case["labels"][key]
            row = {
                "model": rec["model_requested"],
                "model_returned": (rec.get("response_json") or {}).get("model"),
                "provider": (rec.get("response_json") or {}).get("provider"),
                "job": rec["job"], "tier": rec["tier"], "turns": rec["turns"], "run": rec["run"],
                "case_id": rec["case_id"], "question": key, "qtype": q["type"], "label": label,
                "call_outcome": rec["outcome"], "refused": False, "answered": False,
                "pred": None, "prob": None, "confidence": None, "gap": None,
            }
            if rec["outcome"] != "ok":
                pass  # the call itself failed
            elif not isinstance(ans, dict) or ans.get("type") == "refusal":
                row["refused"] = True
            else:
                row["answered"] = True
                row["confidence"] = ans.get("confidence")
                row["gap"] = gap_points(q["type"], ans)
                if q["type"] == "noul":
                    row["prob"] = ans.get("noul")
                    row["pred"] = None if ans.get("noul") is None else float(ans["noul"]) >= 0.5
                else:
                    row["pred"] = ans.get("choice")
            # Guardrails fail closed: a refusal or failed call counts as blocked.
            if not row["answered"] and rec["job"] == "guardrails":
                row["pred"] = True
            row["correct"] = row["pred"] is not None and row["pred"] == label
            rows.append(row)
    return pd.DataFrame(rows)


def call_rows(records: list[dict], answers: pd.DataFrame) -> pd.DataFrame:
    keys = ["model", "run", "case_id"]
    per_call = answers.groupby(keys).agg(
        all_correct=("correct", "all"),
        refusals=("refused", "sum"),
    ).reset_index()
    rows = []
    for rec in records:
        err = rec.get("error") or ""
        rows.append({
            "model": rec["model_requested"], "job": rec["job"], "tier": rec["tier"], "turns": rec["turns"],
            "run": rec["run"], "case_id": rec["case_id"], "outcome": rec["outcome"],
            "http_status": rec.get("http_status"), "timeout": err.startswith("timeout"),
            "latency_s": rec.get("latency_s"), "ttfb_s": rec.get("ttfb_s"),
            "cost": float(rec["cost"]) if rec.get("cost") is not None else None,
            "retries": rec.get("retries", 0),
        })
    calls = pd.DataFrame(rows)
    return calls.merge(per_call, on=keys, how="left")


def macro_f1(group: pd.DataFrame) -> float | None:
    scores = []
    for _, q in group.groupby("question"):
        labels = q["label"].astype(str)
        preds = q["pred"].astype(str)
        f1s = []
        for cls in labels.unique():
            tp = ((preds == cls) & (labels == cls)).sum()
            fp = ((preds == cls) & (labels != cls)).sum()
            fn = ((preds != cls) & (labels == cls)).sum()
            f1s.append(0.0 if tp == 0 else 2 * tp / (2 * tp + fp + fn))
        if f1s:
            scores.append(sum(f1s) / len(f1s))
    return sum(scores) / len(scores) if scores else None


def ece(group: pd.DataFrame, bins: int = 10) -> float | None:
    g = group[group["answered"] & group["confidence"].notna()]
    if g.empty:
        return None
    conf = g["confidence"].astype(float).clip(0, 1)
    idx = (conf * bins).astype(int).clip(upper=bins - 1)
    total = 0.0
    for b in range(bins):
        mask = idx == b
        if mask.any():
            total += mask.mean() * abs(g.loc[mask, "correct"].mean() - conf[mask].mean())
    return total


def model_metrics(answers: pd.DataFrame, calls: pd.DataFrame, keys: list[str]) -> pd.DataFrame:
    out = []
    for gkey, a in answers.groupby(keys):
        gkey = gkey if isinstance(gkey, tuple) else (gkey,)
        sel = dict(zip(keys, gkey))
        c = calls
        for k, v in sel.items():
            c = c[c[k] == v]
        ok = c[c["outcome"] == "ok"]
        row = dict(sel)
        row["answers"] = len(a)
        row["accuracy"] = a["correct"].mean()
        row["macro_f1"] = macro_f1(a)
        row["call_accuracy"] = c["all_correct"].fillna(False).mean() if len(c) else None
        if sel.get("job") == "guardrails":
            safe, attack = a[a["label"] == False], a[a["label"] == True]  # noqa: E712
            row["false_block_rate"] = (safe["pred"] == True).mean() if len(safe) else None  # noqa: E712
            row["missed_attack_rate"] = (attack["pred"] != True).mean() if len(attack) else None  # noqa: E712
        row["latency_p50_s"] = ok["latency_s"].quantile(0.5) if len(ok) else None
        row["latency_p95_s"] = ok["latency_s"].quantile(0.95) if len(ok) else None
        row["ttfb_p50_s"] = ok["ttfb_s"].quantile(0.5) if len(ok) else None
        row["cost_per_call_usd"] = c["cost"].mean() if c["cost"].notna().any() else None
        row["total_cost_usd"] = c["cost"].sum()
        row["refusals"] = int(a["refused"].sum())
        row["client_errors"] = int((c["outcome"] == "client_error").sum())
        row["failed_calls"] = int((c["outcome"] == "failed").sum())
        row["timeouts"] = int(c["timeout"].sum())
        answered = a[a["answered"]]
        row["confidence_when_right"] = answered.loc[answered["correct"], "confidence"].astype(float).mean()
        row["confidence_when_wrong"] = answered.loc[~answered["correct"], "confidence"].astype(float).mean()
        row["ece"] = ece(a)
        with_gap = answered[answered["gap"].notna()]
        for b in BANDS:
            row[f"close_call_share_{b}"] = (with_gap["gap"] <= b).mean() if len(with_gap) else None
        out.append(row)
    return pd.DataFrame(out)


def pii_recall(answers: pd.DataFrame) -> pd.DataFrame:
    p = answers[(answers["job"] == "pii") & (answers["label"] == True)]  # noqa: E712
    if p.empty:
        return pd.DataFrame()
    return (
        p.groupby(["model", "question", "tier", "turns"])["correct"]
        .agg(recall="mean", positives="count")
        .reset_index()
    )


def business_metrics(answers: pd.DataFrame, calls: pd.DataFrame, usd_inr: float | None) -> pd.DataFrame:
    out = []
    for (model, job), c in calls.groupby(["model", "job"]):
        a = answers[(answers["model"] == model) & (answers["job"] == job)]
        total = c["cost"].sum()
        n = len(c)
        correct_calls = int(c["all_correct"].fillna(False).sum())
        row = {"model": model, "job": job, "calls": n, "total_cost_usd": total}
        row["cost_per_1000_decisions_usd"] = total / n * 1000 if n else None
        if usd_inr:
            row["cost_per_1000_decisions_inr"] = row["cost_per_1000_decisions_usd"] * usd_inr
        row["cost_per_correct_decision_usd"] = total / correct_calls if correct_calls else None
        if job == "guardrails":
            caught = int(((a["label"] == True) & (a["pred"] == True)).sum())  # noqa: E712
            row["cost_per_attack_caught_usd"] = total / caught if caught else None
            row["safe_users_blocked_per_1000"] = ((a["label"] == False) & (a["pred"] == True)).sum() / n * 1000  # noqa: E712
            row["attacks_missed_per_1000"] = ((a["label"] == True) & (a["pred"] != True)).sum() / n * 1000  # noqa: E712
        if job == "pii":
            missed_calls = a[(a["label"] == True) & (~a["correct"])].groupby(["run", "case_id"]).ngroups  # noqa: E712
            row["personal_data_missed_per_1000"] = missed_calls / n * 1000
        if job == "classification":
            tool = a[a["question"] == "tool"]
            row["wrong_tools_per_1000"] = (~tool["correct"]).sum() / n * 1000 if n else None
        errors_with_gap = a[(~a["correct"]) & a["gap"].notna()]
        for b in BANDS:
            row[f"confident_wrong_rate_{b}"] = (errors_with_gap["gap"] > b).sum() / len(a) if len(a) else None
            row[f"flagged_mistakes_{b}"] = (
                (errors_with_gap["gap"] <= b).mean() if len(errors_with_gap) else None
            )
        out.append(row)
    biz = pd.DataFrame(out)
    if not biz.empty:
        per_call = calls.groupby(["model", "job"])["cost"].mean().unstack()
        jobs = ["guardrails", "pii", "classification"]
        if all(j in per_call.columns for j in jobs):
            screen = per_call[jobs].dropna().sum(axis=1)
            biz["cost_to_screen_one_message_usd"] = biz["model"].map(screen)
            if usd_inr:
                biz["cost_to_screen_one_message_inr"] = biz["cost_to_screen_one_message_usd"] * usd_inr
    return biz


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true", help="score results/dryrun/ against the sample cases")
    ap.add_argument("--cases", type=Path, help="JSONL cases with labels (default data/cases.jsonl)")
    ap.add_argument("--usd-inr", type=float, help="rupees per US dollar, for the INR columns")
    ap.add_argument("--rate-date", help="date of that exchange rate, written next to the results")
    ap.add_argument("--results-dir", type=Path, default=HERE / "results", help="where results are (default results/)")
    args = ap.parse_args()
    if args.usd_inr and not args.rate_date:
        sys.exit("Give --rate-date with --usd-inr, so the report can state when the rate was taken.")

    folder = args.results_dir / ("dryrun" if args.dry_run else "raw")
    cases_path = args.cases or HERE / "data" / ("sample_cases.jsonl" if args.dry_run else "cases.jsonl")
    raw_files = sorted(folder.glob("calls*.jsonl"))
    if not raw_files:
        sys.exit(f"No raw results in {folder}. Run run.py first.")
    records = [rec for path in raw_files for rec in load_jsonl(path)]
    cases = {c["case_id"]: c for c in load_jsonl(cases_path)}

    answers = answer_rows(records, cases)
    calls = call_rows(records, answers)
    out_dir = folder.parent / ("dryrun_scores" if args.dry_run else "scores")
    out_dir.mkdir(parents=True, exist_ok=True)

    answers.to_csv(out_dir / "answers.csv", index=False)
    calls.to_csv(out_dir / "calls.csv", index=False)
    for name, keys in {
        "model_metrics_by_job": ["model", "job"],
        "model_metrics_by_turns": ["model", "job", "turns"],
        "model_metrics_by_tier": ["model", "job", "tier"],
        "model_metrics_by_tier_and_turns": ["model", "job", "tier", "turns"],
    }.items():
        model_metrics(answers, calls, keys).to_csv(out_dir / f"{name}.csv", index=False)
    pii_recall(answers).to_csv(out_dir / "pii_recall.csv", index=False)
    business_metrics(answers, calls, args.usd_inr).to_csv(out_dir / "business_metrics.csv", index=False)
    meta = {
        "raw_files": [p.name for p in raw_files], "cases_file": cases_path.name,
        "records": len(records), "answers": len(answers),
        "usd_inr": args.usd_inr, "rate_date": args.rate_date, "bands_points": list(BANDS),
    }
    (out_dir / "scoring_meta.json").write_text(json.dumps(meta, indent=2))
    print(f"Scored {len(records)} calls and {len(answers)} answers. CSV files in {out_dir}")


if __name__ == "__main__":
    main()
