"""Teach once, replay instantly (v0.3).

Every successful task is recorded as a list of steps. Steps that target an element store the
element's kind + name (not its id, which changes), so a replay can find it again on a fresh
screen. The user can save the last task under a name ("save that as morning setup") and
replay it later ("run morning setup") without the planner — falling back to the planner if a
step can't be matched.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

ELEMENT_TOOLS = {"click", "type_into", "scroll"}
SKIP_TOOLS = {"highlight", "point_at", "clear_drawings", "wait_for_user"}


@dataclass
class Step:
    tool: str
    args: dict
    element: dict | None = None  # {"kind": "ButtonControl", "name": "Save"}


@dataclass
class Workflow:
    name: str
    task: str
    steps: list[Step] = field(default_factory=list)
    created: float = field(default_factory=time.time)

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False, indent=2)

    @classmethod
    def from_json(cls, text: str) -> "Workflow":
        d = json.loads(text)
        return cls(d["name"], d["task"], [Step(**s) for s in d.get("steps", [])], d.get("created", 0))


def slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return s or "workflow"


class Store:
    def __init__(self, folder: Path):
        self.folder = Path(folder)

    def save(self, wf: Workflow) -> Path:
        self.folder.mkdir(parents=True, exist_ok=True)
        path = self.folder / f"{slug(wf.name)}.json"
        path.write_text(wf.to_json(), encoding="utf-8")
        return path

    def load(self, name: str) -> Workflow | None:
        path = self.folder / f"{slug(name)}.json"
        if path.exists():
            return Workflow.from_json(path.read_text(encoding="utf-8"))
        # loose match: "morning" finds "morning-setup"
        for p in sorted(self.folder.glob("*.json")) if self.folder.exists() else []:
            if slug(name) in p.stem:
                return Workflow.from_json(p.read_text(encoding="utf-8"))
        return None

    def names(self) -> list[str]:
        if not self.folder.exists():
            return []
        return [Workflow.from_json(p.read_text(encoding="utf-8")).name for p in sorted(self.folder.glob("*.json"))]


class Recorder:
    """Plugged into the Planner; keeps the steps of the current and last successful task."""

    def __init__(self, agent):
        self.agent = agent
        self._task = ""
        self._steps: list[Step] = []
        self.last_success: Workflow | None = None

    def start(self, task: str) -> None:
        self._task, self._steps = task, []

    def record(self, tool: str, args: dict, result: str) -> None:
        if tool in SKIP_TOOLS or result.startswith(("error", "denied", "cancelled", "stopped", "paused")):
            return
        element = None
        if tool in ELEMENT_TOOLS and args.get("element_id") is not None:
            snap = self.agent.last_snapshot
            el = snap.elements.get(int(args["element_id"])) if snap else None
            if el is None:
                return
            element = {"kind": el.kind, "name": el.name}
        if tool == "click_at":
            return  # screen coordinates don't replay reliably
        self._steps.append(Step(tool, {k: v for k, v in args.items() if k != "element_id"}, element))

    def finish(self, success: bool) -> None:
        if success and self._steps:
            self.last_success = Workflow(name=self._task[:60], task=self._task, steps=list(self._steps))


def resolve(snapshot, element: dict) -> int | None:
    """Find the element id on the current screen matching a recorded kind + name."""
    if snapshot is None:
        return None
    exact = [e for e in snapshot.elements.values() if e.kind == element["kind"] and e.name == element["name"]]
    if exact:
        return exact[0].id
    loose = [e for e in snapshot.elements.values()
             if e.kind == element["kind"] and element["name"] and element["name"].lower() in e.name.lower()]
    return loose[0].id if loose else None


async def replay(agent, wf: Workflow, settle: float = 0.6) -> tuple[bool, str]:
    """Run a workflow step by step. Returns (ok, report)."""
    import asyncio

    agent.cancel.clear()
    agent.task_running = True
    try:
        for i, step in enumerate(wf.steps, 1):
            if (b := agent.blocked()):
                return False, b
            args = dict(step.args)
            if step.element:
                found = None
                for _ in range(6):  # the UI may still be loading
                    await agent.observe(with_screenshot=False)
                    found = resolve(agent.last_snapshot, step.element)
                    if found is not None:
                        break
                    await asyncio.sleep(0.5)
                if found is None:  # maybe it's just scrolled out of sight: bring it into view and look again
                    from hallflame.executor import actions

                    if await agent._run(actions.scroll_into_view, step.element["kind"], step.element["name"]):
                        await asyncio.sleep(0.3)
                        await agent.observe(with_screenshot=False)
                        found = resolve(agent.last_snapshot, step.element)
                if found is None:
                    return False, (f"step {i}/{len(wf.steps)}: couldn't find {step.element['kind']} "
                                   f"\"{step.element['name']}\" on screen")
                args["element_id"] = found
            agent.status(f"Replaying {wf.name}: step {i}/{len(wf.steps)}")
            result = await agent.call(step.tool, args)
            if result.startswith(("error", "denied", "cancelled", "stopped")):
                return False, f"step {i}/{len(wf.steps)} ({step.tool}) failed: {result}"
            await asyncio.sleep(settle)
        return True, f"replayed \"{wf.name}\" ({len(wf.steps)} steps)"
    finally:
        agent.task_running = False
