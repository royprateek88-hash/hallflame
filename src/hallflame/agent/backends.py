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

from hallflame import logsafe
from hallflame.agent.tools import PLANNER_DECLARATIONS, PLANNER_PROMPT

log = logging.getLogger(__name__)

REQUEST_TIMEOUT = 10  # seconds per model call; then fall back (normal think times are 1-6 s)
OTHER_TIMEOUT = 15    # the same for other providers (Claude, OpenAI, Groq…)
HEDGE_AFTER = 6       # a call this slow is probably stuck: start the next model alongside, take the first answer
TOTAL_TIMEOUT = 25    # cap on one next_actions call, retries included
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
    def __init__(self, api_key: str, model: str, fallbacks: tuple[str, ...] = (), thinking: str = "low",
                 prompt: str = PLANNER_PROMPT, tools: list[dict] = PLANNER_DECLARATIONS):
        from google import genai
        from google.genai import types

        self.name = f"gemini:{model}"
        self.types = types
        self.models = [model, *[m for m in fallbacks if m and m != model]]
        self._cooldown: dict[str, float] = {}
        self._slow: dict[str, float] = {}  # models that lost a hedge → until when they are asked last
        # SDK-level retries hide long waits; we retry/fall back ourselves.
        self.client = genai.Client(api_key=api_key, http_options=types.HttpOptions(
            retry_options=types.HttpRetryOptions(attempts=1)))
        self.config = types.GenerateContentConfig(
            system_instruction=prompt,
            tools=[types.Tool(function_declarations=tools)],
            tool_config=types.ToolConfig(function_calling_config=types.FunctionCallingConfig(mode="ANY")),
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
            temperature=0.2,
            # "low" thinking made gemini-3.5-flash-lite plan whole sequences in one reply (~1.2 s) instead of
            # one action per reply — fewer round trips is the biggest speed win.
            thinking_config=types.ThinkingConfig(thinking_level=thinking) if thinking else None,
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
        """Ask the planner, falling back through the models. When every model is briefly overloaded (503/500/
        504/timeouts, which Google says are usually temporary spikes), wait and go round again instead of failing
        the task; quota errors (429) are not retried. The whole call is capped at TOTAL_TIMEOUT."""
        contents = self._contents(history)
        deadline = time.monotonic() + TOTAL_TIMEOUT
        for wait in (*BUSY_RETRY_WAITS, None):
            try:
                return await self._round(contents, deadline)
            except _AllBusy as exc:
                if wait is None or not exc.transient or time.monotonic() + wait >= deadline:
                    raise RuntimeError(f"all planner models are busy right now ({exc.last})") from None
                log.warning("all planner models busy; retrying in %.1fs", wait)
                await asyncio.sleep(wait)
                now = time.monotonic()  # transient cooldowns are pointless now: try every model again
                for m, until in list(self._cooldown.items()):
                    if until - now <= COOLDOWN:
                        self._cooldown.pop(m)
        raise AssertionError("unreachable")

    async def _round(self, contents, deadline: float) -> Turn:
        """One pass over the ready models. A model that hasn't answered after HEDGE_AFTER gets company: the next
        model starts in parallel and the first good answer wins (the other call is cancelled)."""
        from google.genai import errors

        last: Exception | None = None
        fatal: Exception | None = None  # e.g. a 400: not worth a retry, but another call may still answer
        transient = False
        now = time.monotonic()
        candidates = [m for m in self.models if self._cooldown.get(m, 0) <= now] or self.models[-1:]
        candidates.sort(key=lambda m: self._slow.get(m, 0) > now)  # slow ones last (but still there if needed)
        last_resort = next((m for m in reversed(candidates) if self._slow.get(m, 0) <= now), candidates[-1])
        queue = list(candidates)  # models not started yet
        retried: set[str] = set()
        running: dict[asyncio.Task, str] = {}

        def launch() -> None:
            model = queue.pop(0)
            timeout = max(0.1, min(REQUEST_TIMEOUT, deadline - time.monotonic()))
            running[asyncio.ensure_future(asyncio.wait_for(self.client.aio.models.generate_content(
                model=model, contents=contents, config=self.config), timeout=timeout))] = model

        launch()
        try:
            while running:
                done, _ = await asyncio.wait(running, timeout=HEDGE_AFTER if queue else None,
                                             return_when=asyncio.FIRST_COMPLETED)
                if not done:  # slow, not failed: hedge with the next model
                    log.warning("planner %s is slow; asking %s too", ", ".join(running.values()), queue[0])
                    launch()
                    continue
                for task in done:
                    model = running.pop(task)
                    try:
                        resp = task.result()
                    except asyncio.TimeoutError as exc:
                        # no second try for a model that just hung: that's another full timeout
                        last, transient = exc, True
                        self._cooldown[model] = time.monotonic() + COOLDOWN
                        log.warning("planner %s timed out", model)
                        continue
                    except errors.APIError as exc:
                        last = exc
                        if exc.code == 404:
                            log.warning("planner model %s unavailable, skipping", model)
                            self._cooldown[model] = time.monotonic() + 24 * 3600
                            continue
                        if exc.code not in (429, 500, 503, 504):
                            if not running:
                                raise
                            fatal = exc
                            log.warning("planner %s failed (%s); still waiting for %s", model, exc.code,
                                        ", ".join(running.values()))
                            continue
                        # 429 = quota used up: that won't fix itself in seconds, so skip the model for longer
                        transient = transient or exc.code != 429
                        self._cooldown[model] = time.monotonic() + (QUOTA_COOLDOWN if exc.code == 429 else COOLDOWN)
                        log.warning("planner %s busy (%s)", model, exc.code)
                        if model == last_resort and model not in retried:  # the last resort gets a second go
                            retried.add(model)
                            queue.insert(0, model)
                        continue
                    except Exception as exc:  # noqa: BLE001 - network trouble
                        if not running:
                            raise
                        fatal = exc
                        log.warning("planner %s failed (%s); still waiting", model, type(exc).__name__)
                        continue
                    if model != self.models[0]:
                        log.info("planner used fallback model %s", model)
                    for slow in running.values():  # it lost by HEDGE_AFTER or more: don't wait for it every step
                        if candidates.index(slow) < candidates.index(model):
                            self._slow[slow] = time.monotonic() + COOLDOWN
                    self._slow.pop(model, None)
                    return self._turn(resp)
                if not running and queue:
                    launch()
        finally:
            for task in running:
                task.cancel()
        if fatal is not None:
            raise fatal
        raise _AllBusy(last, transient)

    def _turn(self, resp) -> Turn:
        cand = resp.candidates[0] if resp.candidates else None
        if cand is None or cand.content is None:
            return Turn(role="model", raw=self.types.Content(role="model", parts=[self.types.Part(text="")]))
        calls = [ToolCall(p.function_call.id or uuid.uuid4().hex, p.function_call.name,
                          dict(p.function_call.args or {}))
                 for p in cand.content.parts or [] if p.function_call]
        return Turn(role="model", tool_calls=calls, raw=cand.content)


class _AllBusy(Exception):
    def __init__(self, last: Exception | None, transient: bool):
        super().__init__(str(last))
        self.last, self.transient = last, transient


BUSY_RETRY_WAITS = (1.5, 4.0)  # seconds between full rounds when every model is overloaded


# ---------------------------------------------------------------- Claude

class ClaudeBackend:
    def __init__(self, model: str = "claude-opus-5-5", api_key: str | None = None, effort: str = "low",
                 prompt: str = PLANNER_PROMPT, tools: list[dict] = PLANNER_DECLARATIONS):
        import anthropic

        self.name = f"claude:{model}"
        self.model = model
        self.effort = effort
        self.prompt = prompt
        self.client = anthropic.AsyncAnthropic(api_key=api_key) if api_key else anthropic.AsyncAnthropic()
        self.tools = [{"name": d["name"], "description": d["description"],
                       "input_schema": json_schema(d["parameters"])} for d in tools]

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
            system=self.prompt + "\nAlways respond with exactly one tool call.",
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
    def __init__(self, model: str, api_key: str | None = None, base_url: str | None = None,
                 provider: str = "openai", vision: bool = True,
                 prompt: str = PLANNER_PROMPT, tools: list[dict] = PLANNER_DECLARATIONS):
        import openai

        self.name = f"{provider}:{model}"
        self.model = model
        self.prompt = prompt
        self.vision = vision  # text-only models get the accessibility tree without screenshots
        # no SDK retries: on a rate limit we'd rather fall back to another provider immediately
        # (a model on this PC is slower: loading it alone can take most of a minute)
        local = any(h in (base_url or "") for h in ("localhost", "127.0.0.1", "[::1]"))
        self.timeout = 60 if local else OTHER_TIMEOUT
        self.client = openai.AsyncOpenAI(api_key=api_key or "ollama", base_url=base_url, max_retries=0,
                                         timeout=self.timeout)
        self.tools = [{"type": "function", "function": {
            "name": d["name"], "description": d["description"], "parameters": json_schema(d["parameters"])}}
            for d in tools]

    def _messages(self, history: list[Turn]) -> list[dict]:
        msgs: list[dict] = [{"role": "system", "content": self.prompt}]
        for turn in history:
            if turn.role == "model":
                msgs.append(turn.raw)
                continue
            for c, r in turn.tool_results:
                msgs.append({"role": "tool", "tool_call_id": c.id, "content": r})
            if not self.vision:
                note = "\n(You can't see screenshots: rely on the element list; don't use click_at or point_at.)"
                msgs.append({"role": "user", "content": (turn.text or "(continue)") + note})
                continue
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


GROQ_URL = "https://api.groq.com/openai/v1"
NVIDIA_URL = "https://integrate.api.nvidia.com/v1"
OPENROUTER_URL = "https://openrouter.ai/api/v1"


class ChainBackend:
    """Try providers in order. When one fails (rate limit / daily cap / outage / timeout), skip it for a while
    and continue with the next — mid-task too. A new provider can't read another's raw turns, so it gets a
    fresh conversation: the latest screen state, which already includes the task and the progress log."""

    def __init__(self, backends: list):
        self.backends = backends
        self._cooldown: dict[str, float] = {}
        self._current: str | None = None
        self._conversation = 0   # id() of the planner's history list for the current task
        self._start = 0          # index where the current provider's part of that history begins
        self.name = " → ".join(b.name for b in backends)

    def _view(self, history: list[Turn], backend_name: str) -> list[Turn]:
        """The part of the history this provider can read."""
        if id(history) != self._conversation:      # a new task
            self._conversation, self._start, self._current = id(history), 0, backend_name
        if backend_name != self._current:          # switching provider mid-task
            self._start = len(history) - 1
            return _fresh(history)
        if self._start == 0:
            return history
        return _fresh(history[: self._start + 1]) + history[self._start + 1:]

    async def next_actions(self, history: list[Turn]) -> Turn:
        last: Exception | None = None
        now = time.monotonic()
        ready = [b for b in self.backends if self._cooldown.get(b.name, 0) <= now] or self.backends[-1:]
        for b in ready:
            previous = (self._conversation, self._start, self._current)
            hist = self._view(history, b.name)
            try:
                # Gemini: room for one hedged call (HEDGE_AFTER + REQUEST_TIMEOUT) before the next provider
                limit = (REQUEST_TIMEOUT + HEDGE_AFTER if isinstance(b, GeminiBackend)
                         else getattr(b, "timeout", OTHER_TIMEOUT) + 5)
                turn = await asyncio.wait_for(b.next_actions(hist), timeout=limit)
            except Exception as exc:  # noqa: BLE001 - any provider failure → try the next one
                last = exc
                self._conversation, self._start, self._current = previous
                code = getattr(exc, "status_code", None) or getattr(exc, "code", None)
                wait = QUOTA_COOLDOWN if code == 429 else COOLDOWN
                self._cooldown[b.name] = time.monotonic() + wait
                log.warning("planner %s failed (%s); trying the next one", b.name, logsafe.error(exc))
                continue
            if self._current != b.name:
                log.info("planner now using %s", b.name)
            self._current = b.name
            return turn
        raise RuntimeError(f"all planner providers failed ({last})")


def _fresh(history: list[Turn]) -> list[Turn]:
    last_user = next((t for t in reversed(history) if t.role == "user"), None)
    return [Turn("user", text=last_user.text, image=last_user.image)] if last_user else []


def make_backend(settings, prompt: str = PLANNER_PROMPT, tools: list[dict] = PLANNER_DECLARATIONS) -> Backend:
    """`prompt` and `tools`: another job than driving the PC, for the same providers (agent/research.py)."""
    brain = {"prompt": prompt, "tools": tools}
    gemini = GeminiBackend(settings.api_key, settings.planner_model, settings.planner_fallbacks,
                           settings.planner_thinking, **brain)
    provider = settings.planner_provider
    chosen = None
    if provider == "claude":
        chosen = ClaudeBackend(settings.claude_model, settings.anthropic_api_key or None, **brain)
    if provider in ("openai", "ollama"):
        base = settings.openai_base_url or ("http://localhost:11434/v1" if provider == "ollama" else None)
        chosen = OpenAIBackend(settings.openai_model, settings.openai_api_key or None, base, provider, **brain)
    extras = {}
    if settings.nvidia_api_key:
        extras["nvidia"] = OpenAIBackend(settings.nvidia_model, settings.nvidia_api_key, NVIDIA_URL, "nvidia",
                                         vision=settings.nvidia_vision, **brain)
    if settings.openrouter_api_key:  # free models are shared and often busy: a last resort
        extras["openrouter"] = OpenAIBackend(settings.openrouter_model, settings.openrouter_api_key,
                                             OPENROUTER_URL, "openrouter", **brain)
    if settings.groq_api_key:
        # Groq's free plan is very fast but tiny (100 requests/day, 8,000 tokens/minute ≈ 1-2 planner steps a
        # minute), so it goes last unless chosen explicitly.
        extras["groq"] = OpenAIBackend(settings.groq_model, settings.groq_api_key, GROQ_URL, "groq", **brain)
    if provider in ("groq", "nvidia", "openrouter"):
        if provider not in extras:
            raise SystemExit(f"HALLFLAME_PLANNER={provider} needs {provider.upper()}_API_KEY in .env")
        first = extras.pop(provider)
        return ChainBackend([first, gemini, *extras.values()])
    if chosen is not None:  # your provider first; Gemini (and other saved keys) step in if it fails
        return ChainBackend([chosen, gemini, *extras.values()])
    if provider == "auto" and extras:
        return ChainBackend([gemini, *extras.values()])  # Gemini first; others take over when its quota runs out
    return gemini
