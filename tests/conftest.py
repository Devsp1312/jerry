from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from jerry.api import create_app
from jerry.config import Settings
from jerry.db import connect, init_db
from jerry.llm import MockLLMClient

TOKEN = "test-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}

# Tuesday 2026-12-01 21:52 in New York == 2026-12-02 02:52 UTC.
SUBMITTED_AT = datetime(2026, 12, 2, 2, 52, tzinfo=timezone.utc)


@pytest.fixture
def settings(tmp_path) -> Settings:
    return replace(Settings(), db_path=tmp_path / "jerry.db", api_token=TOKEN)


@pytest.fixture
def conn(settings):
    init_db(settings.db_path)
    connection = connect(settings.db_path)
    yield connection
    connection.close()


@pytest.fixture
def llm() -> MockLLMClient:
    return MockLLMClient()


@pytest.fixture
def client(settings, llm):
    return TestClient(create_app(settings, llm))


def oil_change_json(**overrides):
    data = {
        "merchant": "Jiffy Lube",
        "category": "automotive",
        "occurred_date": None,
        "occurred_date_text": "yesterday",
        "total": "$89.00",
        "items": [{"name": "Oil change"}],
        "confidence": 0.9,
    }
    data.update(overrides)
    return data
