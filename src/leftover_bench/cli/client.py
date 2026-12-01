"""Tiny typed client for the coordinator REST API."""

from __future__ import annotations

from typing import Any

import httpx

from leftover_bench import __version__


class CoordinatorError(RuntimeError):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(f"coordinator HTTP {status}: {detail}")
        self.status = status
        self.detail = detail


def make_http_client(base_url: str) -> httpx.Client:
    """Factory (monkeypatched in tests to an in-process FastAPI TestClient)."""
    return httpx.Client(base_url=base_url, timeout=30.0)


class CoordinatorClient:
    def __init__(self, base_url: str, api_key: str | None = None, http: httpx.Client | None = None) -> None:
        self.http = http or make_http_client(base_url.rstrip("/"))
        self.api_key = api_key

    def _req(self, method: str, path: str, **kw: Any) -> Any:
        headers = kw.pop("headers", {})
        headers["User-Agent"] = f"leftover-bench/{__version__}"
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        resp = self.http.request(method, path, headers=headers, **kw)
        if resp.status_code >= 400:
            try:
                detail = resp.json().get("detail", resp.text)
            except ValueError:
                detail = resp.text
            raise CoordinatorError(resp.status_code, str(detail))
        return resp.json()

    def health(self) -> dict[str, Any]:
        return self._req("GET", "/health")

    def register(self, name: str, email: str | None = None) -> dict[str, Any]:
        data = self._req("POST", "/api/v1/contributors/register", json={"name": name, "email": email})
        self.api_key = data["api_key"]
        return data

    def me(self) -> dict[str, Any]:
        return self._req("GET", "/api/v1/contributors/me")

    def benchmarks(self) -> dict[str, Any]:
        return self._req("GET", "/api/v1/benchmarks")

    def leaderboard(self) -> dict[str, Any]:
        return self._req("GET", "/api/v1/leaderboard")

    def claim(
        self,
        provider: str,
        model: str,
        max_tokens: int,
        suites: list[str] | None = None,
        idempotency_key: str | None = None,
    ) -> dict[str, Any] | None:
        data = self._req(
            "POST",
            "/api/v1/tasks/claim",
            json={
                "provider": provider,
                "model": model,
                "max_tokens": max_tokens,
                "suites": suites,
                "idempotency_key": idempotency_key,
                "client_version": __version__,
            },
        )
        return data.get("lease")

    def submit(self, lease_id: str, **payload: Any) -> dict[str, Any]:
        return self._req("POST", f"/api/v1/tasks/{lease_id}/submit", json=payload)

    def payouts(self) -> dict[str, Any]:
        return self._req("GET", "/api/v1/payouts")

    def request_payout(self, amount_usd: float | None, method: str, destination: str | None) -> dict[str, Any]:
        return self._req(
            "POST",
            "/api/v1/payouts/request",
            json={"amount_usd": amount_usd, "method": method, "destination": destination},
        )
