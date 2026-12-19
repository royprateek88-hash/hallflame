"""Planner model adapters. One neutral conversation format, several providers.

- gemini:  Google Gemini (default; retries + falls back across models when busy)
- claude:  Anthropic Claude (Messages API, custom tools)
- openai:  OpenAI or any OpenAI-compatible server, e.g. Ollama (base_url http://localhost:11434/v1)
"""

from __future__ import annotations

import asyncio
import base64
import copy
import json
import logging
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Protocol

from hallflame.agent.tools import PLANNER_DECLARATIONS, PLANNER_PROMPT

log = logging.getLogger(__name__)

REQUEST_TIMEOUT = 15  # seconds per model call; then fall back
COOLDOWN = 120        # skip a busy/slow model for this long
QUOTA_COOLDOWN = 900  # ...and a model whose quota is used up (429) for this long


@dataclass
class ToolCall:
    id: str
    name: str
    args: dict


@dataclass
class Turn:
    role: str                                   # "user" | "model"
    text: str = ""
    image: bytes | None = None                  # JPEG screenshot (user turns)
    tool_results: list[tuple[ToolCall, str]] = field(default_factory=list)  # answers to the previous model turn
    tool_calls: list[ToolCall] = field(default_factory=list)                # model turns
    raw: Any = None                             # provider-native model turn (keeps thinking signatures)


class Backend(Protocol):
    name: str

    async def next_actions(self, history: list[Turn]) -> Turn: ...


def json_schema(gemini_schema: dict) -> dict:
    """Gemini-style schema ("OBJECT", "STRING") → standard JSON Schema."""
    s = copy.deepcopy(gemini_schema)

    def fix(node):
        if isinstance(node, dict):
            if isinstance(node.get("type"), str):
                node["type"] = node["type"].lower()
            for v in node.values():
                fix(v)
        elif isinstance(node, list):
            for v in node:
                fix(v)

    fix(s)
    return s


# ---------------------------------------------------------------- Gemini

class GeminiBackend:
    def __init__(self, api_key: str, model: str, fallbacks: tuple[str, ...] = ()):
        from google import genai
        from google.genai import types

        self.name = f"gemini:{model}"
        self.types = types
        self.models = [model, *[m for m in fallbacks if m and m != model]]
        self._cooldown: dict[str, float] = {}
        # SDK-level retries hide long waits; we retry/fall back ourselves.
        self.client = genai.Client(api_key=api_key, http_options=types.HttpOptions(
            retry_options=types.HttpRetryOptions(attempts=1)))
        self.config = types.GenerateContentConfig(
            system_instruction=PLANNER_PROMPT,
            tools=[types.Tool(function_declarations=PLANNER_DECLARATIONS)],
            tool_config=types.ToolConfig(function_calling_config=types.FunctionCallingConfig(mode="ANY")),
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
            temperature=0.2,
        )

    def _contents(self, history: list[Turn]):
        t = self.types
        out = []
        for turn in history:
            if turn.role == "model":
                out.append(turn.raw)
                continue
            parts = [t.Part.from_function_response(name=c.name, response={"result": r})
                     for c, r in turn.tool_results]
            if turn.text:
                parts.append(t.Part(text=turn.text))
            if turn.image:
                parts.append(t.Part.from_bytes(data=turn.image, mime_type="image/jpeg"))
            out.append(t.Content(role="user", parts=parts))
        return out

    async def next_actions(self, history: list[Turn]) -> Turn:
        from google.genai import errors

        contents = self._contents(history)
        last: Exception | None = None
        now = time.monotonic()
        candidates = [m for m in self.models if self._cooldown.get(m, 0) <= now] or self.models[-1:]
        for model in candidates:
            for attempt in range(2 if model == candidates[-1] else 1):
                try:
                    resp = await asyncio.wait_for(self.client.aio.models.generate_content(
                        model=model, contents=contents, config=self.config), timeout=REQUEST_TIMEOUT)
                except asyncio.TimeoutError as exc:
                    last = exc
                    self._cooldown[model] = time.monotonic() + COOLDOWN
                    log.warning("planner %s timed out", model)
                    continue
                except errors.APIError as exc:
                    last = exc
                    if exc.code == 404:
                        log.warning("planner model %s unavailable, skipping", model)
                        self._cooldown[model] = time.monotonic() + 24 * 3600
                        break
                    if exc.code not in (429, 500, 503, 504):
                        raise
                    # 429 = quota used up: that won't fix itself in seconds, so skip the model for longer
                    self._cooldown[model] = time.monotonic() + (QUOTA_COOLDOWN if exc.code == 429 else COOLDOWN)
                    log.warning("planner %s busy (%s)", model, exc.code)
                    continue
                if model != self.models[0]:
                    log.info("planner used fallback model %s", model)
                cand = resp.candidates[0] if resp.candidates else None
                if cand is None or cand.content is None:
                    return Turn(role="model", raw=self.types.Content(role="model", parts=[self.types.Part(text="")]))
                calls = [ToolCall(p.function_call.id or uuid.uuid4().hex, p.function_call.name,
                                  dict(p.function_call.args or {}))
                         for p in cand.content.parts or [] if p.function_call]
                return Turn(role="model", tool_calls=calls, raw=cand.content)
        raise RuntimeError(f"all planner models are busy right now ({last})")


# ---------------------------------------------------------------- Claude

class ClaudeBackend:
    def __init__(self, model: str = "claude-opus-5-5", api_key: str | None = None, effort: str = "low"):
        import anthropic

        self.name = f"claude:{model}"
        self.model = model
        self.effort = effort
        self.client = anthropic.AsyncAnthropic(api_key=api_key) if api_key else anthropic.AsyncAnthropic()
        self.tools = [{"name": d["name"], "description": d["description"],
                       "input_schema": json_schema(d["parameters"])} for d in PLANNER_DECLARATIONS]

    def _messages(self, history: list[Turn]) -> list[dict]:
        msgs: list[dict] = []
        for turn in history:
            if turn.role == "model":
                msgs.append({"role": "assistant", "content": turn.raw})
                continue
            content: list[dict] = [{"type": "tool_result", "tool_use_id": c.id, "content": r}
                                   for c, r in turn.tool_results]
            if turn.image:
                content.append({"type": "image", "source": {
                    "type": "base64", "media_type": "image/jpeg",
                    "data": base64.b64encode(turn.image).decode()}})
            if turn.text:
                content.append({"type": "text", "text": turn.text})
            msgs.append({"role": "user", "content": content})
        return msgs

    async def next_actions(self, history: list[Turn]) -> Turn:
        resp = await self.client.beta.messages.create(
            model=self.model,
            max_tokens=16000,
            system=PLANNER_PROMPT + "\nAlways respond with exactly one tool call.",
            tools=self.tools,
            messages=self._messages(history),
            output_config={"effort": self.effort},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )
        if resp.stop_reason == "refusal":
            return Turn(role="model", raw=resp.content,
                        tool_calls=[ToolCall(uuid.uuid4().hex, "done",
                                             {"summary": "The model declined this task.", "success": False})])
        calls = [ToolCall(b.id, b.name, dict(b.input)) for b in resp.content if b.type == "tool_use"]
        return Turn(role="model", tool_calls=calls, raw=resp.content)


# ---------------------------------------------------------------- OpenAI-compatible (OpenAI, Ollama, LM Studio…)

class OpenAIBackend:
    def __init__(self, model: str, api_key: str | None = None, base_url: str | None = None):
        import openai

        self.name = f"openai:{model}"
        self.model = model
        self.client = openai.AsyncOpenAI(api_key=api_key or "ollama", base_url=base_url)
        self.tools = [{"type": "function", "function": {
            "name": d["name"], "description": d["description"], "parameters": json_schema(d["parameters"])}}
            for d in PLANNER_DECLARATIONS]

    def _messages(self, history: list[Turn]) -> list[dict]:
        msgs: list[dict] = [{"role": "system", "content": PLANNER_PROMPT}]
        for turn in history:
            if turn.role == "model":
                msgs.append(turn.raw)
                continue
            for c, r in turn.tool_results:
                msgs.append({"role": "tool", "tool_call_id": c.id, "content": r})
            content: list[dict] = [{"type": "text", "text": turn.text or "(continue)"}]
            if turn.image:
                b64 = base64.b64encode(turn.image).decode()
                content.append({"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}})
            msgs.append({"role": "user", "content": content})
        return msgs

    async def next_actions(self, history: list[Turn]) -> Turn:
        resp = await self.client.chat.completions.create(
            model=self.model, messages=self._messages(history), tools=self.tools, tool_choice="required")
        msg = resp.choices[0].message
        calls = []
        for tc in msg.tool_calls or []:
            try:
                args = json.loads(tc.function.arguments or "{}")
            except json.JSONDecodeError:
                args = {}
            calls.append(ToolCall(tc.id, tc.function.name, args))
        raw = {"role": "assistant", "content": msg.content or "",
               "tool_calls": [tc.model_dump() for tc in msg.tool_calls or []]}
        return Turn(role="model", tool_calls=calls, raw=raw)


def make_backend(settings) -> Backend:
    provider = settings.planner_provider
    if provider == "claude":
        return ClaudeBackend(settings.claude_model, settings.anthropic_api_key or None)
    if provider in ("openai", "ollama"):
        base = settings.openai_base_url or ("http://localhost:11434/v1" if provider == "ollama" else None)
        return OpenAIBackend(settings.openai_model, settings.openai_api_key or None, base)
    return GeminiBackend(settings.api_key, settings.planner_model, settings.planner_fallbacks)
