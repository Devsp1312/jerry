from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from jerry.config import ConfigError, Settings
from jerry.llm import LLMError, LLMUnavailable, MockLLMClient, OllamaClient


def test_defaults_match_plan():
    s = Settings.from_env({})
    assert s.host == "127.0.0.1" and s.port == 8787
    assert s.ollama_model == "qwen3.5:9b"
    assert s.ollama_num_ctx == 8192 and s.ollama_keep_alive == "10m"
    assert s.web_lookup_enabled is False
    assert s.imap_folder == "Receipts"
    assert s.timezone == "America/New_York"


def test_env_overrides():
    s = Settings.from_env(
        {
            "JERRY_DB_PATH": "/tmp/x.db",
            "JERRY_PORT": "9000",
            "JERRY_API_TOKEN": "tok",
            "JERRY_TIMEZONE": "America/Chicago",
            "JERRY_WEB_LOOKUP_ENABLED": "true",
            "JERRY_IMAP_HOST": "imap.example.com",
            "JERRY_IMAP_PASSWORD": "pw",
            "JERRY_OLLAMA_MODEL": "qwen2.5:7b-instruct",
        }
    )
    assert s.db_path == Path("/tmp/x.db") and s.port == 9000 and s.api_token == "tok"
    assert s.timezone == "America/Chicago" and s.web_lookup_enabled
    assert s.imap_host == "imap.example.com" and s.imap_password == "pw"
    assert s.ollama_model == "qwen2.5:7b-instruct"


@pytest.mark.parametrize(
    "env",
    [
        {"JERRY_HOST": "0.0.0.0"},
        {"JERRY_OLLAMA_URL": "https://api.example.com"},
        {"JERRY_TIMEZONE": "Mars/Base"},
        {"JERRY_PORT": "abc"},
        {"JERRY_CONFIDENCE_THRESHOLD": "2"},
    ],
)
def test_unsafe_or_invalid_config_is_rejected(env):
    with pytest.raises(ConfigError):
        Settings.from_env(env)


def test_nonlocal_ollama_requires_explicit_opt_in():
    env = {"JERRY_OLLAMA_URL": "http://minipc.tailnet.ts.net:11434", "JERRY_OLLAMA_ALLOW_NONLOCAL": "1"}
    assert Settings.from_env(env).ollama_url.endswith(":11434")


def ollama_client(handler):
    settings = Settings.from_env({})
    return OllamaClient(settings, httpx.Client(transport=httpx.MockTransport(handler)))


def test_ollama_client_request_shape_and_json_parsing():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"message": {"content": '{"merchant": "Wawa"}'}})

    result = ollama_client(handler).complete_json("sys", "usr")
    assert result == {"merchant": "Wawa"}
    assert seen["url"] == "http://127.0.0.1:11434/api/chat"
    body = seen["body"]
    assert body["model"] == "qwen3.5:9b" and body["format"] == "json" and body["stream"] is False
    assert body["keep_alive"] == "10m" and body["options"]["num_ctx"] == 8192
    assert [m["role"] for m in body["messages"]] == ["system", "user"]


def test_ollama_text_mode_has_no_json_format():
    def handler(request):
        assert "format" not in json.loads(request.content)
        return httpx.Response(200, json={"message": {"content": " hi \n"}})

    assert ollama_client(handler).complete_text("s", "u") == "hi"


def test_ollama_errors_map_to_llm_errors():
    def down(request):
        raise httpx.ConnectError("refused")

    with pytest.raises(LLMUnavailable):
        ollama_client(down).complete_json("s", "u")
    with pytest.raises(LLMUnavailable):
        ollama_client(lambda r: httpx.Response(500)).complete_text("s", "u")
    with pytest.raises(LLMError):
        ollama_client(lambda r: httpx.Response(200, json={"message": {"content": "no json"}})).complete_json("s", "u")


def test_mock_client_scripts_and_records_calls():
    llm = MockLLMClient(json_responses=[{"a": 1}, lambda s, u: {"echo": u}], text_responses=["x"])
    assert llm.complete_json("s", "u1") == {"a": 1}
    assert llm.complete_json("s", "u2") == {"echo": "u2"}
    assert llm.complete_text("s", "u3") == "x"
    assert [c[0] for c in llm.calls] == ["json", "json", "text"]
    with pytest.raises(LLMError):
        llm.complete_json("s", "u")
