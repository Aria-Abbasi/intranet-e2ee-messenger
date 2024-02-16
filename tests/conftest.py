"""Shared fixtures for the messenger backend suite."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from server.app import create_app


class FakeClock:
    def __init__(self, start: float = 1_700_000_000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def app(tmp_path: Path, clock: FakeClock):
    application = create_app(tmp_path / "messenger.db", tmp_path / "uploads", clock=clock)
    yield application


@pytest.fixture
def client(app):
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def conversation(client):
    payload = {
        "title": "ops room",
        "members": [
            {"username": "ada", "public_key": "A" * 44},
            {"username": "grace", "public_key": "B" * 44},
        ],
    }
    response = client.post("/api/conversations", json=payload)
    assert response.status_code == 201
    return response.json()
