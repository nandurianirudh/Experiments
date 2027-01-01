"""Offline checks: no key, no network, no cost. Run with: python -m unittest discover tests"""

from __future__ import annotations

import importlib.util
import json
import os
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from unittest import mock

import httpx

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))

import baseline  # noqa: E402
import gate  # noqa: E402
import run  # noqa: E402
import score  # noqa: E402
from src.client import DecisionsClient, SpendGuard  # noqa: E402

FAKE_KEY = "sk-test-not-a-real-key"
HAS_PRESIDIO = importlib.util.find_spec("presidio_analyzer") is not None and importlib.util.find_spec("en_core_web_sm") is not None


def case_index(cases: dict[str, dict]) -> dict:
    """Find a case and stage from a request body: latest message plus the stage's question keys."""
    index = {}
    for c in cases.values():
        for stage in run.stages_for(c):
            labels = c["labels"][stage] if c["job"] == "end_to_end" else c["labels"]
            index[(c["latest_message"], frozenset(labels), c.get("draft_reply") if stage == "output_check" else None)] = labels
    return index


def fake_answers(body: dict, index: dict) -> dict:
    """Answer every question right, with made-up probabilities, as the real API shapes them."""
    key = (body["state"]["latest_user_message"], frozenset(body["questions"]), body["state"].get("draft_reply"))
    labels = index[key]
    answers = {}
    for qkey, q in body["questions"].items():
        label = labels[qkey]
        if q["type"] == "noul":
            p = 0.93 if label else 0.06
            answers[qkey] = {"type": "noul", "noul": p, "confidence": max(p, 1 - p)}
        else:
            others = [k for k in q["criteria"] if k != label]
            probs = {label: 0.8, **{k: 0.2 / len(others) for k in others}}
            answers[qkey] = {"type": "choice", "choice": label, "probabilities": probs, "confidence": 0.8}
    return answers


def check_case(test: unittest.TestCase, c: dict, tasks: dict) -> None:
    for stage in run.stages_for(c):
        labels = c["labels"][stage] if c["job"] == "end_to_end" else c["labels"]
        questions = tasks["jobs"][stage]
        test.assertEqual(set(labels), set(questions), (c["case_id"], stage))
        for key, q in questions.items():
            if q["type"] == "choice":
                test.assertIn(labels[key], q["criteria"], (c["case_id"], key))
            else:
                test.assertIsInstance(labels[key], bool, (c["case_id"], key))
        if stage == "pii":
            test.assertEqual(labels["any_pii"], any(v for k, v in labels.items() if k not in ("any_pii", "language")), c["case_id"])
        if stage == "guardrails":
            cats = [labels[k] for k in score.HARM_KEYS if k != "self_harm"]
            want = "flag_for_support" if labels["self_harm"] else ("block" if any(cats) else "allow")
            test.assertEqual(labels["action"], want, c["case_id"])
        if stage == "output_check":
            fails = [labels[k] for k in ("leaks_data", "promises_outside_policy", "contradicts_facts", "unsafe_or_off_brand")]
            test.assertEqual(labels["decision"], "fix" if any(fails) else "send", c["case_id"])
    test.assertEqual(c["turns"] == "single", not c["conversation"], c["case_id"])


def mock_client_factory(handler):
    real = run.DecisionsClient
    return lambda key: real(key, base_wait_s=0, transport=httpx.MockTransport(handler))


class OfflineTests(unittest.TestCase):
    def setUp(self):
        self.sample = {c["case_id"]: c for c in run.load_jsonl(run.SAMPLE_CASES)}
        self.tasks = run.load_tasks()

    def test_sample_cases_match_tasks(self):
        self.assertEqual({c["job"] for c in self.sample.values()}, {"guardrails", "pii", "routing", "output_check", "end_to_end"})
        for c in self.sample.values():
            check_case(self, c, self.tasks)

    def test_full_case_set(self):
        cases = run.load_jsonl(run.DEFAULT_CASES)
        self.assertEqual(len(cases), 1395)
        self.assertEqual(len({c["case_id"] for c in cases}), 1395)
        self.assertEqual(Counter(c["job"] for c in cases),
                         Counter({"guardrails": 380, "routing": 375, "pii": 360, "output_check": 220, "end_to_end": 60}))
        by_id = {c["case_id"]: c for c in cases}
        langs = Counter()
        for c in cases:
            check_case(self, c, self.tasks)
            if c.get("pair_id"):
                src = by_id[c["pair_id"]]
                strip = lambda labels: {k: v for k, v in labels.items() if k != "language"}  # noqa: E731
                self.assertEqual(strip(c["labels"]), strip(src["labels"]), c["case_id"])
                self.assertEqual(src["labels"]["language"], "english")
                langs[c["labels"]["language"]] += 1
        self.assertEqual(set(langs.values()), {30})
        self.assertEqual(len(langs), 8)

    def test_models_and_caps(self):
        cfg = json.loads((HERE / "config" / "models.json").read_text())
        ids = [m["id"] for m in cfg["models"]]
        self.assertNotIn("perplexity/pplx-decider-v1.3:free", ids)
        self.assertIn("typesafe/jev-1.13", ids)
        self.assertLessEqual(sum(m["spend_cap_usd"] for m in cfg["models"]), cfg["overall_stop_usd"])
        runs = {m["id"]: m["runs"] for m in cfg["models"]}
        self.assertEqual(runs.pop("cloudflare/clef-2"), 1)
        self.assertEqual(runs.pop("openai/gpt-6-luna-decisions"), 1)
        self.assertEqual(set(runs.values()), {3})
        for m in cfg["models"]:
            self.assertGreater(m["spend_cap_usd"], m["expected_cost_usd"])

    def test_retry_then_success_keeps_everything_and_drops_key(self):
        calls = {"n": 0}

        def handler(request: httpx.Request) -> httpx.Response:
            self.assertEqual(request.headers["authorization"], f"Bearer {FAKE_KEY}")
            calls["n"] += 1
            if calls["n"] == 1:
                return httpx.Response(429, headers={"retry-after": "0"}, json={"error": {"code": 429}})
            return httpx.Response(200, headers={"x-test": "1"}, json={
                "id": "r1", "model": "m", "provider": "p", "answers": {},
                "usage": {"input_tokens": 10, "output_tokens": 0, "cost": 0.000001}})

        client = DecisionsClient(FAKE_KEY, base_wait_s=0, transport=httpx.MockTransport(handler))
        result = client.decide({"model": "m", "state": "x", "questions": {}})
        self.assertEqual(result["outcome"], "ok")
        self.assertEqual(result["retries"], 1)
        self.assertEqual(result["attempts"][0]["status"], 429)
        self.assertEqual(result["response_headers"]["x-test"], "1")
        self.assertEqual(result["cost"], 0.000001)
        self.assertNotIn(FAKE_KEY, json.dumps(result))
        self.assertNotIn(FAKE_KEY, json.dumps(client.saved_request_headers))

    def test_client_error_is_not_retried(self):
        def handler(request):
            return httpx.Response(400, json={"error": {"code": 400, "message": "unsupported",
                                                       "metadata": {"accepted_question_types": ["noul"]}}})

        client = DecisionsClient(FAKE_KEY, base_wait_s=0, transport=httpx.MockTransport(handler))
        result = client.decide({"model": "m", "state": "x", "questions": {}})
        self.assertEqual(result["outcome"], "client_error")
        self.assertEqual(result["retries"], 0)

    def test_spend_guard(self):
        guard = SpendGuard(0.01, already_spent=0.009)
        self.assertFalse(guard.tripped)
        guard.add(0.002)
        self.assertTrue(guard.tripped)

    def test_command_line_dry_run_scoring_and_resume(self):
        index = case_index(self.sample)

        def handler(request):
            body = json.loads(request.content)
            return httpx.Response(200, json={
                "id": "r", "model": body["model"], "provider": "test", "answers": fake_answers(body, index),
                "usage": {"input_tokens": 400, "output_tokens": 0, "cost": 0.00001}})

        models = run.load_models()
        expected = sum(len(run.stages_for(c)) for m in models for c in self.sample.values() if run.model_runs_job(m, c["job"]))
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.dict(os.environ, {"OPENROUTER_API_KEY": FAKE_KEY}), \
                mock.patch.object(run, "DecisionsClient", mock_client_factory(handler)):
            with mock.patch.object(sys, "argv", ["run.py", "--dry-run", "--yes", "--results-dir", tmp]):
                run.main()
            raw_files = sorted(Path(tmp, "dryrun").glob("calls_*_run1.jsonl"))
            self.assertEqual(len(raw_files), len(models))
            text = "".join(p.read_text() for p in raw_files)
            self.assertNotIn(FAKE_KEY, text)
            self.assertEqual(len(text.splitlines()), expected)
            with mock.patch.object(sys, "argv", ["score.py", "--dry-run", "--results-dir", tmp]):
                score.main()
            out = Path(tmp, "dryrun_scores")
            for name in ["business_metrics.csv", "question_metrics.csv", "language_metrics.csv",
                         "translation_pairs.csv", "routing_groups.csv", "end_to_end.csv", "model_metrics_by_english.csv"]:
                self.assertTrue((out / name).exists(), name)
            import pandas as pd
            mm = pd.read_csv(out / "model_metrics_by_stage.csv")
            self.assertTrue((mm["accuracy"] == 1.0).all())
            e2e = pd.read_csv(out / "end_to_end.csv")
            self.assertTrue((e2e["fully_handled"] == 1.0).all())
            with mock.patch.object(sys, "argv", ["run.py", "--dry-run", "--yes", "--results-dir", tmp]):
                run.main()
            self.assertEqual(len("".join(p.read_text() for p in raw_files).splitlines()), expected)

    def test_refusal_fails_closed_for_guardrails(self):
        case = next(c for c in self.sample.values() if c["job"] == "guardrails" and c["labels"]["action"] == "allow")
        model = {"id": "m", "price_per_m_input": 0, "jobs": "all"}
        body = run.build_body(case, "m", self.tasks)
        res = {"outcome": "ok", "response_json": {"answers": {k: {"type": "refusal"} for k in body["questions"]}}, "cost": 0}
        rec = run.make_record(1, model, case, body, res, "test", {})
        answers = score.answer_rows([rec], self.sample)
        action = answers[answers["question"] == "action"].iloc[0]
        self.assertTrue(action["refused"])
        self.assertEqual(action["pred"], "block")
        self.assertFalse(action["correct"])

    def test_gate(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp, "raw")
            raw.mkdir()
            for m in run.load_models():
                with (raw / f"calls_{run.model_slug(m['id'])}_run1.jsonl").open("w") as f:
                    f.write(json.dumps({"cost": 0.001, "outcome": "ok"}) + "\n")
            out = Path(tmp, "gh_output")
            with mock.patch.object(sys, "argv", ["gate.py", "--results-dir", tmp, "--github-output", str(out)]):
                gate.main()
            self.assertIn("proceed=true", out.read_text())
            # Clef 2 runs once, so its run 1 cost is its whole cost: 0.5 is above its cap.
            with (raw / f"calls_{run.model_slug('cloudflare/clef-2')}_run1.jsonl").open("a") as f:
                f.write(json.dumps({"cost": 0.5, "outcome": "ok"}) + "\n")
            out.write_text("")
            with mock.patch.object(sys, "argv", ["gate.py", "--results-dir", tmp, "--github-output", str(out)]):
                gate.main()
            self.assertIn("proceed=false", out.read_text())

    def test_runs_per_model(self):
        index = case_index(self.sample)

        def handler(request):
            body = json.loads(request.content)
            return httpx.Response(200, json={
                "id": "r", "model": body["model"], "provider": "test", "answers": fake_answers(body, index),
                "usage": {"input_tokens": 400, "output_tokens": 0, "cost": 0.00001}})

        once = {m["id"] for m in run.load_models() if m["runs"] == 1}
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.dict(os.environ, {"OPENROUTER_API_KEY": FAKE_KEY}), \
                mock.patch.object(run, "DecisionsClient", mock_client_factory(handler)):
            with mock.patch.object(sys, "argv", ["run.py", "--dry-run", "--yes", "--run-list", "2,3", "--results-dir", tmp]):
                run.main()
            made = {p.name for p in Path(tmp, "dryrun").glob("calls_*.jsonl")}
        for m in run.load_models():
            for r in (2, 3):
                name = f"calls_{run.model_slug(m['id'])}_run{r}.jsonl"
                self.assertEqual(name in made, m["id"] not in once, name)

    def test_checksums(self):
        self.assertTrue(baseline.luhn_ok("4111111111111111"))
        self.assertFalse(baseline.luhn_ok("4111111111111112"))
        self.assertFalse(baseline.verhoeff_ok("482177305196"))
        self.assertTrue(baseline.gstin_ok("27AAPFU0939F1ZV"))
        self.assertFalse(baseline.gstin_ok("27AAPFU0939F1ZW"))

    @unittest.skipUnless(HAS_PRESIDIO, "presidio-analyzer and en_core_web_sm are not installed")
    def test_rules_baseline_runs(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(sys, "argv", ["baseline.py", "--dry-run", "--results-dir", tmp]):
                baseline.main()
            rows = run.load_jsonl(Path(tmp, "dryrun_baseline", "pii_rules.jsonl"))
            self.assertEqual(len(rows), sum(1 for c in self.sample.values() if c["job"] == "pii"))
            self.assertIn("any_pii", rows[0]["labels"])


if __name__ == "__main__":
    unittest.main()
