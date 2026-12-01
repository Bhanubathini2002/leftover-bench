from __future__ import annotations

from collections.abc import Callable, Iterator

import pytest
from fastapi.testclient import TestClient

from leftover_bench.coordinator import CoordinatorSettings, Store, create_app

MakeClient = Callable[..., TestClient]


@pytest.fixture
def make_client() -> Iterator[MakeClient]:
    clients: list[TestClient] = []

    def _make(**overrides) -> TestClient:
        settings = CoordinatorSettings(
            db_path=":memory:", seed=1234, canary_rate=0.0, min_payout_usd=0.0, rate_limit_per_minute=1000
        )
        for k, v in overrides.items():
            setattr(settings, k, v)
        client = TestClient(create_app(settings, store=Store(settings.db_path)))
        clients.append(client)
        return client

    yield _make
    for c in clients:
        c.close()


@pytest.fixture
def client(make_client: MakeClient) -> TestClient:
    return make_client()


def register(client: TestClient, name: str = "alice") -> dict[str, str]:
    r = client.post("/api/v1/contributors/register", json={"name": name})
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['api_key']}"}
