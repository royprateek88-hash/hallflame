"""Planner: when every Gemini model is briefly overloaded (503), retry instead of failing the task."""

import asyncio
from types import SimpleNamespace

import pytest
from google.genai import errors, types

from hallflame.agent import backends


def _backend(responses):
    b = backends.GeminiBackend.__new__(backends.GeminiBackend)
    b.types, b.models, b._cooldown, b.config, b.name = types, ["a", "b"], {}, None, "gemini:a"
    b._slow = {}
    calls = []

    async def generate_content(model, contents, config):
        calls.append(model)
        r = responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    b.client = SimpleNamespace(aio=SimpleNamespace(models=SimpleNamespace(generate_content=generate_content)))
    return b, calls


def _busy(code=503):
    return errors.APIError(code, {"error": {"code": code, "message": "busy", "status": "UNAVAILABLE"}})


def _ok():
    part = types.Part(function_call=types.FunctionCall(name="done", args={"summary": "ok"}))
    return SimpleNamespace(candidates=[SimpleNamespace(content=types.Content(role="model", parts=[part]))])


def test_all_models_overloaded_then_recover(monkeypatch):
    monkeypatch.setattr(backends, "BUSY_RETRY_WAITS", (0, 0))
    b, calls = _backend([_busy(), _busy(), _busy(), _ok()])
    turn = asyncio.run(b.next_actions([]))
    assert turn.tool_calls[0].name == "done"
    assert calls == ["a", "b", "b", "a"]  # round 1: a, b (b twice, last model) → round 2 starts again at a


def test_quota_errors_are_not_retried(monkeypatch):
    monkeypatch.setattr(backends, "BUSY_RETRY_WAITS", (0, 0))
    b, calls = _backend([_busy(429), _busy(429), _busy(429), _ok()])
    with pytest.raises(RuntimeError, match="busy"):
        asyncio.run(b.next_actions([]))
    assert len(calls) == 3


def test_gives_up_after_the_retry_rounds(monkeypatch):
    monkeypatch.setattr(backends, "BUSY_RETRY_WAITS", (0, 0))
    b, calls = _backend([_busy()] * 9)
    with pytest.raises(RuntimeError, match="busy"):
        asyncio.run(b.next_actions([]))
    assert len(calls) == 9  # 3 rounds × (a + b twice)
