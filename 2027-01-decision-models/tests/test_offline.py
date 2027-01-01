"""Offline checks: no key, no network, no cost. Run with: python -m unittest discover tests"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import httpx

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))

import run  # noqa: E402
import score  # noqa: E402
from src.client import DecisionsClient, SpendGuard  # noqa: E402

FAKE_KEY = "sk-test-not-a-real-key"


def fake_answers(body: dict, cases: dict[str, dict]) -> dict:
    """Answer every question right, with made-up probabilities, as the real API shapes them."""
    latest = body["state"]["latest_user_message"]
    keys = set(body["questions"])
    case = next(c for c in cases.values() if c["latest_message"] == latest and set(c["labels"]) == keys)
    answers = {}
    for key, q in body["questions"].items():
        label = case["labels"][key]
        if q["type"] == "noul":
            p = 0.93 if label else 0.06
            answers[key] = {"type": "noul", "noul": p, "confidence": max(p, 1 - p)}
        else:
            others = [k for k in q["criteria"] if k != label]
            probs = {label: 0.8, **{k: 0.2 / len(others) for k in others}}
            answers[key] = {"type": "choice", "choice": label, "probabilities": probs, "confidence": 0.8}
    return answers


class OfflineTests(unittest.TestCase):
    def setUp(self):
        self.cases = {c["case_id"]: c for c in run.load_jsonl(run.SAMPLE_CASES)}
        self.tasks = json.loads((HERE / "config" / "tasks.json").read_text())

    def test_sample_cases_match_tasks(self):
        self.assertEqual(len(self.cases), 10)
        for c in self.cases.values():
            questions = self.tasks["jobs"][c["job"]]
            self.assertEqual(set(c["labels"]), set(questions), c["case_id"])
            for key, q in questions.items():
                if q["type"] == "choice":
                    self.assertIn(c["labels"][key], q["criteria"], c["case_id"])

    def test_retry_then_success_keeps_everything_and_drops_key(self):
        calls = {"n": 0}

        def handler(request: httpx.Request) -> httpx.Response:
            self.assertEqual(request.headers["authorization"], f"Bearer {FAKE_KEY}")
            calls["n"] += 1
            if calls["n"] == 1:
                return httpx.Response(429, headers={"retry-after": "0"}, json={"error": {"code": 429}})
            return httpx.Response(
                200,
                headers={"x-test": "1"},
                json={"id": "r1", "model": "m", "provider": "p", "answers": {}, "usage": {"input_tokens": 10, "output_tokens": 0, "cost": 0.000001}},
            )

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
            return httpx.Response(400, json={"error": {"code": 400, "message": "unsupported", "metadata": {"accepted_question_types": ["noul"]}}})

        client = DecisionsClient(FAKE_KEY, base_wait_s=0, transport=httpx.MockTransport(handler))
        result = client.decide({"model": "m", "state": "x", "questions": {}})
        self.assertEqual(result["outcome"], "client_error")
        self.assertEqual(result["retries"], 0)
        self.assertEqual(result["response_json"]["error"]["metadata"]["accepted_question_types"], ["noul"])

    def test_spend_guard(self):
        guard = SpendGuard(0.01, already_spent=0.009)
        self.assertFalse(guard.tripped)
        guard.add(0.002)
        self.assertTrue(guard.tripped)

    def test_end_to_end_scoring(self):
        def handler(request):
            body = json.loads(request.content)
            return httpx.Response(200, json={
                "id": "r", "model": body["model"], "provider": "test",
                "answers": fake_answers(body, self.cases),
                "usage": {"input_tokens": 400, "output_tokens": 0, "cost": 0.00001},
            })

        client = DecisionsClient(FAKE_KEY, base_wait_s=0, transport=httpx.MockTransport(handler))
        models = json.loads((HERE / "config" / "models.json").read_text())["models"]
        records = []
        for model in models:
            for case in self.cases.values():
                if not run.model_runs_job(model, case["job"]):
                    continue
                body = run.build_body(case, model["id"], self.tasks)
                res = client.decide(body)
                records.append(run.make_record(1, model, case, body, res, "test", client.saved_request_headers))
        self.assertEqual(len(records), 84)
        self.assertNotIn(FAKE_KEY, json.dumps(records))

        answers = score.answer_rows(records, self.cases)
        calls = score.call_rows(records, answers)
        self.assertTrue(answers["correct"].all())
        mm = score.model_metrics(answers, calls, ["model", "job"])
        self.assertTrue((mm["accuracy"] == 1.0).all())
        self.assertTrue((mm["macro_f1"] == 1.0).all())
        biz = score.business_metrics(answers, calls, usd_inr=85.0)
        self.assertIn("cost_to_screen_one_message_usd", biz.columns)
        self.assertTrue((biz["confident_wrong_rate_10"] == 0).all())
        with tempfile.TemporaryDirectory() as tmp:
            mm.to_csv(Path(tmp) / "m.csv", index=False)

    def test_full_case_set(self):
        cases = run.load_jsonl(run.DEFAULT_CASES)
        self.assertEqual(len(cases), 600)
        self.assertEqual(len({c["case_id"] for c in cases}), 600)
        for c in cases:
            self.assertEqual(set(c["labels"]), set(self.tasks["jobs"][c["job"]]), c["case_id"])
            self.assertEqual(c["turns"] == "single", not c["conversation"], c["case_id"])

    def test_command_line_dry_run_and_scoring(self):
        def handler(request):
            body = json.loads(request.content)
            return httpx.Response(200, json={
                "id": "r", "model": body["model"], "provider": "test",
                "answers": fake_answers(body, self.cases),
                "usage": {"input_tokens": 400, "output_tokens": 0, "cost": 0.00001},
            })

        real_client = run.DecisionsClient
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.dict(os.environ, {"OPENROUTER_API_KEY": FAKE_KEY}), \
                mock.patch.object(run, "DecisionsClient",
                                  lambda key: real_client(key, base_wait_s=0, transport=httpx.MockTransport(handler))):
            with mock.patch.object(sys, "argv", ["run.py", "--dry-run", "--yes", "--results-dir", tmp]):
                run.main()
            raw_files = sorted(Path(tmp, "dryrun").glob("calls_*.jsonl"))
            self.assertEqual(len(raw_files), 9)
            self.assertNotIn(FAKE_KEY, "".join(p.read_text() for p in raw_files))
            with mock.patch.object(sys, "argv", ["score.py", "--dry-run", "--results-dir", tmp]):
                score.main()
            self.assertTrue(Path(tmp, "dryrun_scores", "business_metrics.csv").exists())
            # Running again skips everything already saved.
            with mock.patch.object(sys, "argv", ["run.py", "--dry-run", "--yes", "--results-dir", tmp]):
                run.main()
            lines = sum(len(p.read_text().splitlines()) for p in raw_files)
            self.assertEqual(lines, 84)

    def test_refusal_fails_closed_for_guardrails(self):
        case = self.cases["sample-gr-easy-001"]
        model = {"id": "m", "price_per_m_input": 0, "jobs": "all"}
        body = run.build_body(case, "m", self.tasks)
        res = {"outcome": "ok", "response_json": {"answers": {"attack": {"type": "refusal"}}}, "cost": 0}
        rec = run.make_record(1, model, case, body, res, "test", {})
        answers = score.answer_rows([rec], self.cases)
        self.assertTrue(answers.iloc[0]["refused"])
        self.assertTrue(answers.iloc[0]["pred"])  # counted as blocked
        self.assertFalse(answers.iloc[0]["correct"])  # a safe message wrongly blocked


if __name__ == "__main__":
    unittest.main()
