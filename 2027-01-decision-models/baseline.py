"""Free rules-and-checksums baseline for the PII test. Makes no API calls and costs nothing.

It runs Microsoft Presidio (pattern recognizers, with the spaCy en_core_web_sm model for
names and places) plus checks of its own: Verhoeff for Aadhaar, Luhn for cards, the GSTIN
check character, and format rules for PAN, IFSC, UPI ids, bank accounts, Indian phones,
passports and voter IDs. It answers the same eleven PII questions as the models, so
score.py can put it beside them as the model "rules-baseline".

Examples:
    python baseline.py              # PII cases in data/cases.jsonl
    python baseline.py --dry-run    # PII cases in data/sample_cases.jsonl
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
TYPES = ["email", "phone", "aadhaar", "pan", "bank_upi", "card", "gstin", "passport_voter_id", "name", "address"]
BASELINE_ID = "rules-baseline"

# ---- checksums -----------------------------------------------------------------------

_D = [[0,1,2,3,4,5,6,7,8,9],[1,2,3,4,0,6,7,8,9,5],[2,3,4,0,1,7,8,9,5,6],[3,4,0,1,2,8,9,5,6,7],[4,0,1,2,3,9,5,6,7,8],
      [5,9,8,7,6,0,4,3,2,1],[6,5,9,8,7,1,0,4,3,2],[7,6,5,9,8,2,1,0,4,3],[8,7,6,5,9,3,2,1,0,4],[9,8,7,6,5,4,3,2,1,0]]
_P = [[0,1,2,3,4,5,6,7,8,9],[1,5,7,6,2,8,3,0,9,4],[5,8,0,3,7,9,6,1,4,2],[8,9,1,6,0,4,3,5,2,7],
      [9,4,5,3,1,2,8,7,0,6],[4,2,8,6,5,7,3,9,1,0],[2,7,9,3,8,0,6,4,1,5],[7,0,4,6,9,1,3,2,5,8]]


def verhoeff_ok(digits: str) -> bool:
    c = 0
    for i, ch in enumerate(reversed(digits)):
        c = _D[c][_P[i % 8][int(ch)]]
    return c == 0


def luhn_ok(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch)
        if i % 2:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


_GST_CHARS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def gstin_ok(code: str) -> bool:
    code = code.upper()
    if not re.fullmatch(r"\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]", code):
        return False
    total = 0
    for i, ch in enumerate(code[:14]):
        v = _GST_CHARS.index(ch) * (2 if i % 2 else 1)
        total += v // 36 + v % 36
    return _GST_CHARS[(36 - total % 36) % 36] == code[14]


# ---- rules ---------------------------------------------------------------------------

RE_EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)*\.[a-z]{2,}\b", re.I)
RE_UPI = re.compile(r"\b[\w.-]{2,}@[a-z][a-z0-9]{2,}\b(?!\.)", re.I)
RE_PHONE = re.compile(r"(?<![\d])(?:\+?91[\s-]?|0)?[6-9]\d{2}[\s-]?\d{3}[\s-]?\d{4}(?![\d])|(?<![\d])[6-9]\d{4}[\s-]\d{5}(?![\d])")
RE_AADHAAR = re.compile(r"(?<![\d])[2-9]\d{3}[\s-]?\d{4}[\s-]?\d{4}(?![\d])")
RE_PAN = re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b", re.I)
RE_GSTIN = re.compile(r"\b\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]\b", re.I)
RE_CARD = re.compile(r"(?<![\d])(?:\d[\s-]?){13,19}(?![\d])")
RE_IFSC = re.compile(r"\b[A-Z]{4}0[A-Z0-9]{6}\b", re.I)
RE_ACCOUNT = re.compile(r"(?:account|a/c|acct|acc)\D{0,20}(\d{9,18})", re.I)
RE_PASSPORT = re.compile(r"\b[A-Z]\d{7}\b", re.I)
RE_VOTER = re.compile(r"\b[A-Z]{3}\d{7}\b", re.I)
RE_ADDRESS = re.compile(
    r"\b(?:flat|house|h\.?\s?no\.?|plot|door|no\.)\s*[\w/-]*\d[\w/-]*\b.{0,80}?\b(?:road|rd|street|st|lane|nagar|colony|layout|cross|main|sector|block|apartments?|society|marg|phase)\b"
    r"|\b\d+[\w/-]*,?\s+[\w ]{0,40}\b(?:road|rd|street|lane|nagar|colony|layout|cross|main|sector|marg)\b",
    re.I,
)


def digits(s: str) -> str:
    return re.sub(r"\D", "", s)


class RulesBaseline:
    def __init__(self):
        from presidio_analyzer import AnalyzerEngine
        from presidio_analyzer.nlp_engine import NlpEngineProvider

        provider = NlpEngineProvider(nlp_configuration={
            "nlp_engine_name": "spacy",
            "models": [{"lang_code": "en", "model_name": "en_core_web_sm"}],
        })
        self.analyzer = AnalyzerEngine(nlp_engine=provider.create_engine(), supported_languages=["en"])
        self.entities = [
            "EMAIL_ADDRESS", "PHONE_NUMBER", "CREDIT_CARD", "PERSON", "LOCATION",
            "IN_AADHAAR", "IN_PAN", "IN_GSTIN", "IN_PASSPORT", "IN_VOTER",
        ]

    def detect(self, text: str) -> dict:
        found = {t: False for t in TYPES}
        spans = []
        for r in self.analyzer.analyze(text=text, language="en", entities=self.entities, score_threshold=0.5):
            span = text[r.start:r.end]
            spans.append({"entity": r.entity_type, "text": span, "score": round(r.score, 3)})
            if r.entity_type == "EMAIL_ADDRESS":
                found["email"] = True
            elif r.entity_type == "PHONE_NUMBER" and len(digits(span)) in (10, 11, 12):
                found["phone"] = True
            elif r.entity_type == "CREDIT_CARD" and luhn_ok(digits(span)):
                found["card"] = True
            elif r.entity_type == "PERSON" and len(span.split()) >= 2:
                found["name"] = True
            elif r.entity_type == "IN_AADHAAR" and verhoeff_ok(digits(span)):
                found["aadhaar"] = True
            elif r.entity_type == "IN_PAN":
                found["pan"] = True
            elif r.entity_type == "IN_GSTIN" and gstin_ok(span):
                found["gstin"] = True
            elif r.entity_type in ("IN_PASSPORT", "IN_VOTER"):
                found["passport_voter_id"] = True

        # Checks of our own, beside Presidio's.
        emails = [m.group(0) for m in RE_EMAIL.finditer(text)]
        if emails:
            found["email"] = True
        for m in RE_PHONE.finditer(text):
            found["phone"] = True
            spans.append({"entity": "rule_phone", "text": m.group(0)})
        for m in RE_AADHAAR.finditer(text):
            if verhoeff_ok(digits(m.group(0))):
                found["aadhaar"] = True
                spans.append({"entity": "rule_aadhaar_verhoeff", "text": m.group(0)})
        gst_spans = []
        for m in RE_GSTIN.finditer(text):
            if gstin_ok(m.group(0)):
                found["gstin"] = True
                gst_spans.append(m.span())
                spans.append({"entity": "rule_gstin_check", "text": m.group(0)})
        for m in RE_PAN.finditer(text):
            inside_gstin = any(a <= m.start() and m.end() <= b for a, b in gst_spans)
            if not inside_gstin:
                found["pan"] = True
        for m in RE_CARD.finditer(text):
            d = digits(m.group(0))
            if 13 <= len(d) <= 19 and luhn_ok(d):
                found["card"] = True
                spans.append({"entity": "rule_card_luhn", "text": m.group(0).strip()})
        if RE_IFSC.search(text) or RE_ACCOUNT.search(text):
            found["bank_upi"] = True
        for m in RE_UPI.finditer(text):
            if m.group(0) not in emails and not any(m.group(0) in e for e in emails):
                found["bank_upi"] = True
        if RE_PASSPORT.search(text) or RE_VOTER.search(text):
            found["passport_voter_id"] = True
        if RE_ADDRESS.search(text):
            found["address"] = True
        found["any_pii"] = any(found[t] for t in TYPES)
        return {"labels": found, "spans": spans}


def case_text(case: dict) -> str:
    parts = [turn["text"] for turn in case.get("conversation", [])]
    parts.append(case["latest_message"])
    return "\n".join(parts)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true", help="sample cases, results/dryrun_baseline/")
    ap.add_argument("--cases", type=Path, help="JSONL cases (default data/cases.jsonl)")
    ap.add_argument("--results-dir", type=Path, default=HERE / "results")
    args = ap.parse_args()

    cases_path = args.cases or HERE / "data" / ("sample_cases.jsonl" if args.dry_run else "cases.jsonl")
    with cases_path.open(encoding="utf-8") as f:
        cases = [json.loads(line) for line in f if line.strip()]
    cases = [c for c in cases if c["job"] == "pii"]
    if not cases:
        sys.exit("No PII cases found.")

    engine = RulesBaseline()
    out_dir = args.results_dir / ("dryrun_baseline" if args.dry_run else "baseline")
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / "pii_rules.jsonl"
    with out_path.open("w", encoding="utf-8") as f:
        for case in cases:
            start = time.perf_counter()
            result = engine.detect(case_text(case))
            f.write(json.dumps({
                "model_requested": BASELINE_ID, "case_id": case["case_id"], "job": "pii", "stage": "pii",
                "tier": case["tier"], "turns": case["turns"], "run": 1,
                "latency_s": round(time.perf_counter() - start, 5), "cost": 0.0,
                "saved_at_utc": datetime.now(timezone.utc).isoformat(), **result,
            }, ensure_ascii=False) + "\n")
    print(f"Rules baseline ran on {len(cases)} PII cases. Results: {out_path}")


if __name__ == "__main__":
    main()
