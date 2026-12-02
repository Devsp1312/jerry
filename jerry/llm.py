"""LLM client interface with a local Ollama implementation and a scriptable mock."""

from __future__ import annotations

import json
import re
from typing import Any, Callable, Protocol

import httpx

from .config import Settings


class LLMError(RuntimeError):
    """The local model could not be reached or returned an unusable response."""


class LLMUnavailable(LLMError):
    """The local model server could not be reached."""


class LLMTimeout(LLMUnavailable):
    """The local model did not answer within the time it was given."""


class LLMClient(Protocol):
    def complete_json(
        self, system: str, user: str, timeout: float | None = None
    ) -> dict[str, Any]:
        """Return a JSON object produced by the model, waiting at most `timeout` seconds."""

    def complete_text(self, system: str, user: str) -> str:
        """Return free-form text produced by the model."""


def parse_json_object(raw: str) -> dict[str, Any]:
    """Parse a JSON object, tolerating code fences and surrounding prose."""
    text = raw.strip()
    fenced = re.search(r"```(?:json)?\s*(.*?)```", text, re.DOTALL)
    if fenced:
        text = fenced.group(1).strip()
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        if start == -1 or end <= start:
            raise LLMError("model did not return a JSON object") from None
        try:
            value = json.loads(text[start : end + 1])
        except json.JSONDecodeError as exc:
            raise LLMError("model returned malformed JSON") from exc
    if not isinstance(value, dict):
        raise LLMError("model JSON was not an object")
    return value


class OllamaClient:
    """Talks to a local Ollama server through /api/chat (never to a hosted model)."""

    def __init__(self, settings: Settings, client: httpx.Client | None = None) -> None:
        self._settings = settings
        self._client = client or httpx.Client(timeout=settings.ollama_timeout_s)

    def _chat(
        self, system: str, user: str, json_mode: bool, timeout: float | None = None
    ) -> str:
        s = self._settings
        payload: dict[str, Any] = {
            "model": s.ollama_model,
            "stream": False,
            "think": False,
            "keep_alive": s.ollama_keep_alive,
            "options": {"temperature": 0, "num_ctx": s.ollama_num_ctx},
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }
        if json_mode:
            payload["format"] = "json"
        try:
            wait = s.ollama_timeout_s if timeout is None else min(timeout, s.ollama_timeout_s)
            response = self._client.post(f"{s.ollama_url}/api/chat", json=payload, timeout=wait)
            response.raise_for_status()
            content = response.json()["message"]["content"]
        except httpx.TimeoutException as exc:
            raise LLMTimeout("Ollama request timed out") from exc
        except (httpx.HTTPError, KeyError, ValueError) as exc:
            raise LLMUnavailable(f"Ollama request failed: {exc.__class__.__name__}") from exc
        if not isinstance(content, str):
            raise LLMError("Ollama returned non-text content")
        return content

    def complete_json(
        self, system: str, user: str, timeout: float | None = None
    ) -> dict[str, Any]:
        return parse_json_object(self._chat(system, user, json_mode=True, timeout=timeout))

    def complete_text(self, system: str, user: str) -> str:
        return self._chat(system, user, json_mode=False).strip()


Responder = Callable[[str, str], Any]


class MockLLMClient:
    """Scriptable stand-in for tests and offline development.

    `json_responses` / `text_responses` are consumed in order; a callable entry is invoked
    with (system, user). Every call is recorded in `calls`.
    """

    def __init__(
        self,
        json_responses: list[Any] | None = None,
        text_responses: list[Any] | None = None,
    ) -> None:
        self.json_responses = list(json_responses or [])
        self.text_responses = list(text_responses or [])
        self.calls: list[tuple[str, str, str]] = []
        self.timeouts: list[float | None] = []

    @staticmethod
    def _next(queue: list[Any], system: str, user: str) -> Any:
        if not queue:
            raise LLMError("MockLLMClient has no scripted response left")
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item(system, user) if callable(item) else item

    def complete_json(
        self, system: str, user: str, timeout: float | None = None
    ) -> dict[str, Any]:
        self.calls.append(("json", system, user))
        self.timeouts.append(timeout)
        value = self._next(self.json_responses, system, user)
        return parse_json_object(value) if isinstance(value, str) else value

    def complete_text(self, system: str, user: str) -> str:
        self.calls.append(("text", system, user))
        return str(self._next(self.text_responses, system, user))
