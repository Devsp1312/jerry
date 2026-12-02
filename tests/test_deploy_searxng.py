from __future__ import annotations

from pathlib import Path

import pytest
import yaml

DEPLOY = Path(__file__).resolve().parent.parent / "deploy" / "searxng"


@pytest.fixture(scope="module")
def settings_yml():
    return yaml.safe_load((DEPLOY / "settings.yml").read_text())


@pytest.fixture(scope="module")
def compose():
    return yaml.safe_load((DEPLOY / "docker-compose.yml").read_text())


def test_port_is_published_on_loopback_only(compose):
    ports = compose["services"]["searxng"]["ports"]
    assert ports and all(str(p).startswith("127.0.0.1:") for p in ports)


def test_settings_bind_loopback_enable_json_and_disable_limiter(settings_yml):
    assert settings_yml["server"]["bind_address"] == "127.0.0.1"
    assert "json" in settings_yml["search"]["formats"]
    assert settings_yml["server"]["limiter"] is False
    assert settings_yml["server"]["public_instance"] is False


def test_telemetry_and_third_party_calls_are_off(settings_yml):
    assert settings_yml["general"]["enable_metrics"] is False
    assert not settings_yml["general"]["open_metrics"]
    assert settings_yml["search"]["autocomplete"] == ""
    assert settings_yml["search"]["favicon_resolver"] == ""
    assert settings_yml["server"]["image_proxy"] is False


def test_compose_requires_a_secret_and_mounts_settings(compose):
    service = compose["services"]["searxng"]
    assert service["environment"]["SEARXNG_SECRET"].startswith("${SEARXNG_SECRET:?")
    assert any(v.startswith("./settings.yml:/etc/searxng/settings.yml") for v in service["volumes"])
    assert service["environment"]["SEARXNG_LIMITER"] == "false"


def test_engines_that_cannot_start_are_removed(settings_yml):
    removed = set(settings_yml["use_default_settings"]["engines"]["remove"])
    assert {"wikipedia", "wikidata", "openstreetmap", "ahmia", "torch"} <= removed
