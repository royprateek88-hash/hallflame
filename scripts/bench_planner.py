"""Benchmark planner models on the throwaway test form: accuracy + speed.

    uv run python scripts/bench_planner.py [model ...]
"""

from __future__ import annotations

import asyncio
import logging
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]
for _s in (sys.stdout, sys.stderr):
    _s.reconfigure(encoding="utf-8", errors="replace")

EXACT = "Hello {world} (a+b)^2 नमस्ते"
TASKS = [
    ("type", 'In the "{title}" window, type "' + EXACT + '" into the Name box.',
     lambda s: s.get("name") == EXACT),
    ("scroll+save", 'In the "{title}" window, select "Item 150" in the list (scroll to find it), then click Save.',
     lambda s: s.get("selected") == "Item 150" and s.get("status") == "saved"),
    ("all", 'In the "{title}" window: type "' + EXACT + '" into the Name box, select "Item 150" in the list, '
     "then click Save.",
     lambda s: s == {"name": EXACT, "selected": "Item 150", "status": "saved"}),
]
DEFAULT_MODELS = ["gemini-3.5-flash", "gemini-3.5-flash-lite", "gemini-3.1-flash-lite",
                  "gemini-3.6-flash", "gemini-3.7-flash"]


async def run_one(settings, model: str, prompt: str, check, tmp: Path):
    from conftest import TestForm
    from hallflame.agent.backends import GROQ_URL, NVIDIA_URL, GeminiBackend, OpenAIBackend
    from hallflame.agent.core import Agent
    from hallflame.agent.planner import Planner

    async def approve(_r):
        return True

    agent = Agent(approve, lambda _s: None)
    if model.startswith("groq:"):  # e.g. groq:qwen/qwen3.8-27b
        backend = OpenAIBackend(model.removeprefix("groq:"), settings.groq_api_key, GROQ_URL, "groq")
    elif model.startswith("nvidia:"):  # e.g. nvidia:nvidia/nemotron-3.5-lightning-30b-a3b
        name = model.removeprefix("nvidia:")
        backend = OpenAIBackend(name, settings.nvidia_api_key, NVIDIA_URL, "nvidia", vision="-vl-" in name)
    else:
        backend = GeminiBackend(settings.api_key, model, ())
    planner = Planner(agent, backend)
    form = TestForm(tmp)
    t0 = time.perf_counter()
    try:
        result = await asyncio.wait_for(planner.run(prompt.replace("{title}", form.title)), 240)
    except Exception as exc:  # noqa: BLE001
        result = f"crash: {type(exc).__name__}: {exc}"[:200]
    took = time.perf_counter() - t0
    state = form.close()
    think = [t[1] for t in planner.timings]
    look = [t[0] for t in planner.timings]
    return {"ok": bool(check(state)) and result.startswith("done"), "time": took, "steps": len(planner.timings),
            "think": statistics.mean(think) if think else 0, "look": statistics.mean(look) if look else 0,
            "result": result[:120], "state": state}


async def main(models: list[str]):
    import tempfile

    import uiautomation as auto

    from hallflame.config import Settings
    from hallflame.perception.screen import make_dpi_aware

    logging.basicConfig(level=logging.WARNING)
    make_dpi_aware()
    settings = Settings.load()
    rows = []
    with auto.UIAutomationInitializerInThread(), tempfile.TemporaryDirectory() as d:
        for model in models:
            for i, (name, prompt, check) in enumerate(TASKS):
                safe = "".join(ch if ch.isalnum() or ch in "-." else "_" for ch in model)
                r = await run_one(settings, model, prompt, check, Path(d) / f"{safe}-{i}")
                rows.append((model, name, r))
                print(f"{model:24} {name:12} {'PASS' if r['ok'] else 'FAIL'} {r['time']:6.1f}s "
                      f"steps={r['steps']:2} think={r['think']:4.1f}s look={r['look']:4.1f}s  {r['result']}",
                      flush=True)
    print("\nSUMMARY")
    for model in models:
        mine = [r for m, _n, r in rows if m == model]
        passed = sum(r["ok"] for r in mine)
        print(f"{model:24} {passed}/{len(mine)} passed, avg {statistics.mean(r['time'] for r in mine):5.1f}s/task, "
              f"avg think {statistics.mean(r['think'] for r in mine):4.1f}s/step")


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1:] or DEFAULT_MODELS))
