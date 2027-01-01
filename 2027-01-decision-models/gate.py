"""Run 1 cost gate. Makes no API calls.

After run 1 of every model, this adds up what run 1 really cost and projects the full
3 runs (run 1 cost times 3). Runs 2 and 3 go ahead only if that projection is at or
under the gate in config/models.json (run1_gate_usd, $1.40).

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
    gate = float(cfg.get("run1_gate_usd", 1.40))
    raw = args.results_dir / "raw"
    total = 0.0
    missing = []
    lines = []
    for model in load_models():
        path = raw / f"calls_{model_slug(model['id'])}_run1.jsonl"
        if not path.exists():
            missing.append(model["id"])
            continue
        recs = load_jsonl(path)
        cost = sum(float(r.get("cost") or 0) for r in recs)
        failed = sum(1 for r in recs if r.get("outcome") != "ok")
        total += cost
        lines.append(f"| {model['id']} | {len(recs)} | {failed} | ${cost:.4f} | ${cost * 3:.4f} | ${model.get('spend_cap_usd', 0):.4f} |")
    projected = total * 3
    proceed = not missing and projected <= gate
    print("| Model | Run 1 calls | Not ok | Run 1 cost | Projected 3 runs | Cap |")
    print("| --- | --- | --- | --- | --- | --- |")
    print("\n".join(lines))
    print()
    print(f"Run 1 total: ${total:.4f}. Projected for 3 runs: ${projected:.4f}. Gate: ${gate:.2f}.")
    if missing:
        print(f"Run 1 results are missing for: {', '.join(missing)}. Runs 2 and 3 will not start.")
    elif proceed:
        print("Within the gate: runs 2 and 3 can go ahead.")
    else:
        print("Above the gate: runs 2 and 3 will not start. See 'If run 1 costs more than planned' in plan.md.")
    if args.github_output:
        with args.github_output.open("a") as f:
            f.write(f"proceed={'true' if proceed else 'false'}\n")
            f.write(f"projected={projected:.4f}\n")


if __name__ == "__main__":
    main()
