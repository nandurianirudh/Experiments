"""Helpers for raw call records. No network and no third-party packages."""

from __future__ import annotations


def call_key(rec: dict) -> tuple:
    return (rec["model_requested"], rec["run"], rec["case_id"], rec.get("stage") or rec["job"])


def latest_records(records: list[dict]) -> list[dict]:
    """One record per call. A resumed run appends a new line for a call that failed before,
    so keep an ok or client_error line over a failed one, and the later line otherwise.
    Every line's cost is added to the kept one, because failed attempts may still be charged."""
    kept: dict[tuple, dict] = {}
    cost: dict[tuple, float] = {}
    for rec in records:
        key = call_key(rec)
        cost[key] = cost.get(key, 0.0) + float(rec.get("cost") or 0)
        old = kept.get(key)
        if old is None or old.get("outcome") == "failed" or rec.get("outcome") != "failed":
            kept[key] = rec
    out = []
    for key, rec in kept.items():
        rec = dict(rec)
        rec["cost"] = cost[key]
        out.append(rec)
    return out
