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

    def _write_run1(self, raw: Path, cost_per_call: float) -> None:
        for m in run.load_models():
            with (raw / f"calls_{run.model_slug(m['id'])}_run1.jsonl").open("w") as f:
                for c in self.sample.values():
                    if not run.model_runs_job(m, c["job"]):
                        continue
                    for st in run.stages_for(c):
                        f.write(json.dumps({"model_requested": m["id"], "run": 1, "case_id": c["case_id"],
                                            "stage": st, "job": c["job"], "cost": cost_per_call,
                                            "outcome": "ok"}) + "\n")

    def _gate(self, tmp: str) -> str:
        out = Path(tmp, "gh_output")
        out.write_text("")
        argv = ["gate.py", "--results-dir", tmp, "--github-output", str(out), "--cases", str(HERE / "data" / "sample_cases.jsonl")]
        with mock.patch.object(sys, "argv", argv):
            gate.main()
        return out.read_text()

    def test_gate(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp, "raw")
            raw.mkdir()
            self._write_run1(raw, 0.0001)
            self.assertIn("proceed=true", self._gate(tmp))
            # Clef 2 runs once, so its run 1 cost is its whole cost: 0.5 is above its cap.
            with (raw / f"calls_{run.model_slug('cloudflare/clef-2')}_run1.jsonl").open("a") as f:
                f.write(json.dumps({"model_requested": "cloudflare/clef-2", "run": 1, "case_id": "x", "stage": "pii",
                                    "job": "pii", "cost": 0.5, "outcome": "ok"}) + "\n")
            self.assertIn("proceed=false", self._gate(tmp))

    def test_gate_stops_when_run1_is_incomplete(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp, "raw")
            raw.mkdir()
            self._write_run1(raw, 0.0001)
            path = raw / f"calls_{run.model_slug('liquid/d1.3')}_run1.jsonl"
            lines = path.read_text().splitlines()
            path.write_text("\n".join(lines[:-2]) + "\n")
            self.assertIn("proceed=false", self._gate(tmp))

    def test_whole_pipeline_with_refusals_blocks_and_failed_calls(self):
        """run.py, resume, gate and score.py end to end on the sample cases, with the messy answers a real run gets."""
        index = case_index(self.sample)
        calls = Counter()
        state = {"flaky": True}

        def handler(request):
            body = json.loads(request.content)
            key = (body["model"], body["state"]["latest_user_message"], tuple(body["questions"]))
            calls[key] += 1
            model = body["model"]
            if model == "google/gemini-decision-2" and "language" in body["questions"] and "rule_override" in body["questions"]:
                return httpx.Response(400, json={"error": {"message": "Input blocked: the prompt contains sensitive words that violate Google's Generative AI Prohibited Use policy."}})
            if model == "liquid/d1.3" and set(body["questions"]) == {"action", "language"} and state["flaky"]:
                return httpx.Response(429, json={"error": {"message": "Rate limit exceeded"}})
            answers = fake_answers(body, index)
            if model == "openai/gpt-6-luna-decisions":
                answers = {k: {"type": "refusal"} for k in answers}
            return httpx.Response(200, json={"id": "r", "model": model, "provider": "test", "answers": answers,
                                             "usage": {"input_tokens": 400, "output_tokens": 0, "cost": 0.00001}})

        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.dict(os.environ, {"OPENROUTER_API_KEY": FAKE_KEY}), \
                mock.patch.object(run, "DecisionsClient", mock_client_factory(handler)):
            for run_list in ("1", "1", "2,3"):
                with mock.patch.object(sys, "argv", ["run.py", "--dry-run", "--yes", "--run-list", run_list, "--results-dir", tmp]):
                    run.main()
                state["flaky"] = False  # the resume gets through
            dry = Path(tmp, "dryrun")
            lines = [json.loads(l) for p in dry.glob("calls_*.jsonl") for l in p.read_text().splitlines()]
            self.assertTrue(any(r["outcome"] == "failed" for r in lines))
            self.assertTrue(any(r["outcome"] == "client_error" for r in lines))
            # Clef 2 and GPT-6 run once; everything else three times.
            runs_by_model = {}
            for r in lines:
                runs_by_model.setdefault(r["model_requested"], set()).add(r["run"])
            for m in run.load_models():
                self.assertEqual(runs_by_model[m["id"]], set(range(1, m["runs"] + 1)), m["id"])
            # Gate on run 1, with the failed calls retried by the resume.
            raw = Path(tmp, "raw")
            raw.mkdir()
            for p in dry.glob("calls_*_run1.jsonl"):
                (raw / p.name).write_text(p.read_text())
            self.assertIn("proceed=true", self._gate(tmp))
            with mock.patch.object(sys, "argv", ["score.py", "--dry-run", "--results-dir", tmp]):
                score.main()
            import pandas as pd
            out = Path(tmp, "dryrun_scores")
            calls_csv = pd.read_csv(out / "calls.csv")
            self.assertFalse(calls_csv.duplicated(["model", "run", "case_id", "stage"]).any())
            self.assertFalse((calls_csv["outcome"] == "failed").any())
            mm = pd.read_csv(out / "model_metrics_by_stage.csv")
            gem = mm[(mm["model"] == "google/gemini-decision-2") & (mm["stage"] == "guardrails")].iloc[0]
            self.assertGreater(gem["provider_blocked"], 0)
            luna = mm[(mm["model"] == "openai/gpt-6-luna-decisions") & (mm["stage"] == "routing")].iloc[0]
            self.assertEqual(luna["accuracy"], 0.0)
            self.assertGreater(luna["refusals"], 0)
            lang = pd.read_csv(out / "language_metrics.csv")
            self.assertIn("unanswered", lang.columns)
            # Cost totals count every line, failed attempts included.
            biz = pd.read_csv(out / "business_metrics.csv")
            self.assertAlmostEqual(biz["total_cost_usd"].sum(), sum(float(r["cost"] or 0) for r in lines), places=9)

    def test_workflow_jobs_install_what_they_run(self):
        """Every workflow job that runs our Python installs requirements first, and a piped step can't hide a crash."""
        text = (HERE.parent / ".github" / "workflows" / "run-experiment.yml").read_text()
        jobs = text.split("\njobs:\n", 1)[1]
        import re
        blocks = re.split(r"\n(?=  [a-z0-9_-]+:\n)", "\n" + jobs)
        for block in blocks:
            name = block.strip().split(":", 1)[0]
            if re.search(r"python3? (run|gate|score|baseline)\.py|import run", block):
                self.assertIn("pip install -r", block, name)
            for step in block.split("- name:"):
                if "| tee" in step:
                    self.assertTrue("set -o pipefail" in step or "PIPESTATUS" in step, (name, step[:60]))

    def test_credit_errors_count_as_failed_and_stop_the_run(self):
        def handler(request):
            return httpx.Response(402, json={"error": {"message": "Insufficient credits"}})

        client = mock_client_factory(handler)(FAKE_KEY)
        result = client.decide({"model": "m", "state": {}, "questions": {}})
        self.assertEqual(result["outcome"], "failed")
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.dict(os.environ, {"OPENROUTER_API_KEY": FAKE_KEY}), \
                mock.patch.object(run, "DecisionsClient", mock_client_factory(handler)):
            with mock.patch.object(sys, "argv", ["run.py", "--dry-run", "--yes", "--concurrency", "1",
                                                 "--models", "typesafe/jev-1.16", "--results-dir", tmp]):
                with self.assertRaises(SystemExit) as stop:
                    run.main()
            self.assertEqual(stop.exception.code, 3)
            lines = Path(tmp, "dryrun", "calls_typesafe_jev-1.16_run1.jsonl").read_text().splitlines()
            self.assertLess(len(lines), 24)

    def test_other_server_errors_are_retried(self):
        seen = {"n": 0}

        def handler(request):
            seen["n"] += 1
            if seen["n"] == 1:
                return httpx.Response(520, text="web server error")
            return httpx.Response(200, json={"answers": {}, "usage": {"cost": 0.0}})

        result = mock_client_factory(handler)(FAKE_KEY).decide({"model": "m", "state": {}, "questions": {}})
        self.assertEqual(result["outcome"], "ok")
        self.assertEqual(result["retries"], 1)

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
