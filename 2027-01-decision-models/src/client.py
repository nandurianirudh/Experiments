"""Thin client for OpenRouter's Decisions API.

Calls POST /api/v1/decisions with httpx, retries rate limits and server errors,
times every attempt, and returns everything the API sent back so nothing is lost.
The API key is never written anywhere: the saved request headers have it removed.
"""

from __future__ import annotations

import threading
import time
from datetime import datetime, timezone
from typing import Any

import httpx

API_URL = "https://openrouter.ai/api/v1/decisions"
RETRY_STATUS = {408, 429}
# Key, credit or account problems: not the model's answer, so the call counts as failed and is
# tried again on the next pass instead of being scored as a wrong answer.
ACCOUNT_STATUS = {401, 402, 403}
DROP_HEADERS = {"set-cookie", "cf-ray"}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class SpendGuard:
    """Adds up the exact cost each response reports and trips once the limit is passed."""

    def __init__(self, limit_usd: float, already_spent: float = 0.0):
        self.limit_usd = limit_usd
        self.spent = already_spent
        self._lock = threading.Lock()

    def add(self, cost: float | None) -> None:
        if cost:
            with self._lock:
                self.spent += float(cost)

    @property
    def tripped(self) -> bool:
        with self._lock:
            return self.spent >= self.limit_usd


class DecisionsClient:
    def __init__(
        self,
        api_key: str,
        timeout_s: float = 30.0,
        max_retries: int = 3,
        base_wait_s: float = 2.0,
        transport: httpx.BaseTransport | None = None,
    ):
        if not api_key:
            raise ValueError("OPENROUTER_API_KEY is empty. Put it in your local .env file.")
        self._headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        self.max_retries = max_retries
        self.base_wait_s = base_wait_s
        self._http = httpx.Client(timeout=timeout_s, transport=transport)

    @property
    def saved_request_headers(self) -> dict[str, str]:
        return {"Content-Type": "application/json", "Authorization": "[removed]"}

    def close(self) -> None:
        self._http.close()

    def _wait_for(self, attempt: int, response: httpx.Response | None) -> float:
        if response is not None:
            retry_after = response.headers.get("retry-after")
            if retry_after:
                try:
                    return min(float(retry_after), 60.0)
                except ValueError:
                    pass
        return self.base_wait_s * (2 ** (attempt - 1))

    def decide(self, body: dict[str, Any]) -> dict[str, Any]:
        """Send one request. Returns a record of every attempt and the final response."""
        attempts: list[dict[str, Any]] = []
        final: dict[str, Any] = {}

        for attempt in range(1, self.max_retries + 2):
            info: dict[str, Any] = {"attempt": attempt, "send_time_utc": utc_now()}
            response: httpx.Response | None = None
            start = time.perf_counter()
            try:
                with self._http.stream("POST", API_URL, json=body, headers=self._headers) as response:
                    info["ttfb_s"] = round(time.perf_counter() - start, 4)
                    raw = response.read()
                info["total_s"] = round(time.perf_counter() - start, 4)
                info["status"] = response.status_code
                info["headers"] = {k: v for k, v in response.headers.items() if k.lower() not in DROP_HEADERS}
                text = raw.decode("utf-8", errors="replace")
                try:
                    info["json"] = response.json()
                except ValueError:
                    info["text"] = text
            except httpx.TimeoutException as exc:
                info["total_s"] = round(time.perf_counter() - start, 4)
                info["error"] = f"timeout: {type(exc).__name__}"
            except httpx.TransportError as exc:
                info["total_s"] = round(time.perf_counter() - start, 4)
                info["error"] = f"transport: {type(exc).__name__}: {exc}"

            retryable = "error" in info or info.get("status") in RETRY_STATUS or (info.get("status") or 0) >= 500
            if retryable and attempt <= self.max_retries:
                wait = self._wait_for(attempt, response if "status" in info else None)
                info["retry_wait_s"] = wait
                attempts.append(info)
                time.sleep(wait)
                continue

            attempts.append(info)
            final = info
            break

        status = final.get("status")
        if status == 200 and isinstance(final.get("json"), dict):
            outcome = "ok"
        elif status is not None and 400 <= status < 500 and status not in RETRY_STATUS | ACCOUNT_STATUS:
            outcome = "client_error"
        else:
            outcome = "failed"

        response_json = final.get("json")
        usage = response_json.get("usage", {}) if isinstance(response_json, dict) else {}
        return {
            "outcome": outcome,
            "http_status": status,
            "response_headers": final.get("headers"),
            "response_json": response_json,
            "response_text": final.get("text"),
            "error": final.get("error"),
            "ttfb_s": final.get("ttfb_s"),
            "latency_s": final.get("total_s"),
            "retries": len(attempts) - 1,
            "attempts": [
                {k: v for k, v in a.items() if k not in ("json", "text")}
                | ({"body": a.get("json") or a.get("text")} if a is not final else {})
                for a in attempts
            ],
            "cost": usage.get("cost") if isinstance(usage, dict) else None,
        }
