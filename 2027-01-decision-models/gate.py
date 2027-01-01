"""Run 1 cost gate. Makes no API calls.

After run 1 of every model, this adds up what run 1 really cost and projects each
model's full cost (run 1 cost times that model's runs in config/models.json). Runs 2
and 3 go ahead only if every model's projection is at or under its spend cap and the
total is at or under overall_stop_usd.

Examples:
    python gate.py                      # reads results/raw/calls_*_run1.jsonl
    python gate.py --github-output "$GITHUB_OUTPUT"
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from run import load_jsonl, load_models, model_slug  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--results-dir", type=Path, default=HERE / "results")
    ap.add_argument("--github-output", type=Path, help="file to write proceed=true or false to")
    args = ap.parse_args()

    cfg = json.loads((HERE / "config" / "models.json").read_text())
    stop = float(cfg.get("overall_stop_usd", 1.85))
    raw = args.results_dir / "raw"
    projected = 0.0
    missing, over, lines = [], [], []
    for model in load_models():
        path = raw / f"calls_{model_slug(model['id'])}_run1.jsonl"
        if not path.exists():
            missing.append(model["id"])
            continue
        recs = load_jsonl(path)
        cost = sum(float(r.get("cost") or 0) for r in recs)
        failed = sum(1 for r in recs if r.get("outcome") != "ok")
        runs = int(model.get("runs", 3))
        cap = float(model.get("spend_cap_usd", stop))
        proj = cost * runs
        projected += proj
        if proj > cap:
            over.append(model["id"])
        lines.append(
            f"| {model['id']} | {runs} | {len(recs)} | {failed} | ${cost:.4f} | ${proj:.4f} | ${cap:.4f} |"
        )
    proceed = not missing and not over and projected <= stop
    print("| Model | Runs | Run 1 calls | Not ok | Run 1 cost | Projected all runs | Cap |")
    print("| --- | --- | --- | --- | --- | --- | --- |")
    print("\n".join(lines))
    print()
    print(f"Projected total for all runs: ${projected:.4f}. Overall stop: ${stop:.2f}.")
    if missing:
        print(f"Run 1 results are missing for: {', '.join(missing)}. Runs 2 and 3 will not start.")
    elif over:
        print(f"Projected above its cap: {', '.join(over)}. Runs 2 and 3 will not start.")
    elif proceed:
        print("Within every cap and the overall stop: runs 2 and 3 can go ahead.")
    else:
        print("Above the overall stop: runs 2 and 3 will not start.")
    if args.github_output:
        with args.github_output.open("a") as f:
            f.write(f"proceed={'true' if proceed else 'false'}\n")
            f.write(f"projected={projected:.4f}\n")


if __name__ == "__main__":
    main()
