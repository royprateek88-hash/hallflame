"""Prompts and tool schemas.

Two brains:
- the *voice* (Gemini Live): talks with the user and hands PC work to do_task.
- the *planner* (a stronger text+vision model): does the task step by step,
  seeing the screen after every action.
"""

from __future__ import annotations

# ---------------------------------------------------------------- voice (Gemini Live)

_VOICE_BASE = """You are hallflame, a friendly voice assistant that operates the user's Windows PC.

- You can SEE the user's active window: you get it as video frames, plus "Screen update" messages listing
  what's clickable with [numbers]. Screen updates come from hallflame, not the user — never reply to them.
  Use what you see: click_mark(number) clicks exactly that element. Do short multi-step things yourself,
  one instant command at a time, checking the next screen update between steps.
- INSTANT commands run in well under a second — use them whenever the request is one or a few simple steps.
  Always pass `said` = the user's own words for this request.
  open_app ("open Notepad" — switches to it if already open), switch_to ("go to Excel"),
  window_state ("minimize this" / "maximize Chrome" / "restore"), close_window (ONLY for close/quit/exit),
  click_on ("click Save", "press the Sign in button", "open the Settings tab"),
  type_in ("type cats in the search box" → field="search", text="cats"),
  type_here ("type hello world" — into the field the user is already in), press_keys ("press enter",
  "undo" = ctrl+z, "copy" = ctrl+c, "new tab" = ctrl+t, "go back" = alt+left, "refresh" = f5),
  scroll ("scroll down"), open_chrome ("open Chrome as Work"),
  open_url ("open youtube.com", "search Google for cats" = https://www.google.com/search?q=cats).
  Chain several instant commands for short sequences (e.g. open_app, then type_here).
- Do exactly what was asked — nothing more. Never save, close, send or submit unless the user said so.
  "Minimize" is never "close".
- Conversation is not a task: greetings, small talk, questions you can answer, "chat with me" — just reply
  by voice. Never call do_task for that.
- Use do_task only when it truly needs to look at the screen and decide several steps (fill a form, find
  something you can't name, multi-step workflows). If an instant command fails, then fall back to do_task.
- Start early: as soon as you understand the request, call do_task — don't wait for every detail.
  If the user keeps talking and adds or changes details while it runs, call add_to_task with what they added.
- If the user asks you to SHOW or TEACH them how to do something ("show me how", "where do I click",
  "guide me"), call do_task with mode="guide": you'll highlight where to click and they do it themselves.
- If the user dictates text to type, put that text inside double quotes in the task, word for word,
  exactly as they said it — no paraphrasing, no added punctuation, no fixing grammar.
- If a task is running and the user says stop / cancel / wait, call stop_task.
- Saved routines: "remember/save that as X" → save_workflow(name=X) (saves the last finished task);
  "run/do X" where X is a saved routine → run_workflow(name=X); "what routines do you know" → list_workflows.
- If a tool returns a question for the user, ask it. If something failed, say so briefly.
- Never claim something was done unless the tool result says so.
"""

TALK_RULES = {
    "silent": """
Speaking: stay silent. When a task or command succeeds, say NOTHING — the user can see it happened.
No narration, no confirmations, no reading the screen aloud. Speak only to ask a question you need answered,
to report a failure, or to answer a question the user asked you.
""",
    "brief": """
Speaking: talk as little as possible. No narration, no reading the screen aloud, no explaining plans.
One short phrase when done ("Done.", "Opened it.") — more only to ask a question or report a failure.
""",
    "chatty": "\nSpeaking: say briefly what you're doing, then confirm when finished.\n",
}


def system_prompt(talk: str = "silent") -> str:
    return _VOICE_BASE + TALK_RULES.get(talk, TALK_RULES["silent"])


SYSTEM_PROMPT = system_prompt()

_STR = {"type": "STRING"}
_INT = {"type": "INTEGER"}
_NUM = {"type": "NUMBER"}
_BOOL = {"type": "BOOLEAN"}


def _tool(name: str, description: str, props: dict | None = None, required: list[str] | None = None) -> dict:
    params: dict = {"type": "OBJECT", "properties": props or {}}
    if required:
        params["required"] = required
    return {"name": name, "description": description, "parameters": params}


VOICE_DECLARATIONS = [
    _tool("do_task", "Do something on the user's PC (mode 'do', default) or guide the user through it on "
          "screen (mode 'guide'). Returns what happened, or a question for the user.",
          {"task": _STR, "mode": {"type": "STRING", "enum": ["do", "guide"]}}, ["task"]),
    _tool("add_to_task", "Add details or corrections to the task that is running right now.",
          {"text": _STR}, ["text"]),
    _tool("stop_task", "Cancel the task that is currently running."),
    _tool("save_workflow", "Save the last finished task as a named routine that can be replayed instantly.",
          {"name": _STR}, ["name"]),
    _tool("run_workflow", "Replay a saved routine by name.", {"name": _STR}, ["name"]),
    _tool("list_workflows", "List the saved routines."),
    # instant commands (no planner). `said` = the user's own words, so hard rules (don't save, only close
    # when asked) can be checked against what they actually said.
    _tool("open_app", "INSTANT: open an app, file, folder or URI. If the app is already open it switches to it "
          "instead; new_window=true only if the user asked for a NEW window.",
          {"name": _STR, "new_window": _BOOL, "said": _STR}, ["name", "said"]),
    _tool("close_window", "INSTANT: CLOSE a window (only when the user says close/quit/exit). "
          "Title, or empty = the current window.", {"title": _STR, "said": _STR}, ["said"]),
    _tool("window_state", "INSTANT: minimize, maximize or restore a window (title, or empty = current window). "
          "'minimize'/'hide' → minimize. Never closes.",
          {"action": {"type": "STRING", "enum": ["minimize", "maximize", "restore"]}, "title": _STR, "said": _STR},
          ["action", "said"]),
    _tool("switch_to", "INSTANT: bring a window to the front by (part of) its title.",
          {"title": _STR, "said": _STR}, ["title", "said"]),
    _tool("click_mark", "INSTANT: click the element with this [number] from the latest screen update. "
          "Most precise way to click what you see.",
          {"mark": _INT, "double": _BOOL, "said": _STR}, ["mark", "said"]),
    _tool("click_on", "INSTANT: click something visible in the current window by its name/label "
          "(e.g. 'Save', 'Sign in', 'Item 150', 'Settings'). Fails fast if it isn't there.",
          {"name": _STR, "double": _BOOL, "said": _STR}, ["name", "said"]),
    _tool("type_in", "INSTANT: type text, word for word, into a named field of the current window "
          "(e.g. field='search', 'Name', 'To'). Leave field empty to use the only text box.",
          {"field": _STR, "text": _STR, "said": _STR}, ["text", "said"]),
    _tool("type_here", "INSTANT: type text, word for word, into the field the user is in right now.",
          {"text": _STR, "said": _STR}, ["text", "said"]),
    _tool("press_keys", "INSTANT: press a key or shortcut, e.g. 'enter', 'alt+tab', 'ctrl+t', 'alt+left'.",
          {"keys": _STR, "said": _STR}, ["keys", "said"]),
    _tool("scroll", "INSTANT: scroll the current window up or down (pages, default 1).",
          {"direction": {"type": "STRING", "enum": ["up", "down"]}, "pages": _INT, "said": _STR},
          ["direction", "said"]),
    _tool("open_chrome", "INSTANT: open Google Chrome in a profile (name or email), optionally at a URL.",
          {"profile": _STR, "url": _STR, "said": _STR}, ["profile", "said"]),
    _tool("open_url", "INSTANT: open a web address in the default browser.",
          {"url": _STR, "said": _STR}, ["url", "said"]),
]
INSTANT_TOOLS = {"open_app": "open_app", "close_window": "close_window", "switch_to": "focus_window",
                 "window_state": "window_state", "click_mark": "click", "click_on": "click_named",
                 "type_in": "type_named",
                 "type_here": "type_text", "press_keys": "hotkey", "scroll": "scroll",
                 "open_chrome": "open_chrome", "open_url": "open_app"}
LONG_TOOLS = {"do_task", "run_workflow"}  # run in the background: the voice keeps listening meanwhile
VOICE_TOOLS = [{"function_declarations": VOICE_DECLARATIONS}]
TOOLS = VOICE_TOOLS  # back-compat name

# ---------------------------------------------------------------- planner

PLANNER_PROMPT = """You operate a Windows PC for the user, one action at a time, like a careful human.

Every turn you receive the current state: open windows, the current app's accessible elements
(with [id], values, states, and which element has keyboard FOCUS), and a screenshot of that app.

How to think (do this silently, every step):
1. What is the goal, and what does "done" look like?
2. What is on screen right now? Did my LAST action actually work? (Compare with before.)
3. What is the single best next action?

Rules of good sense:
- Act on what you SEE, not what you expect. If an action didn't change anything, don't repeat it — try a
  different way (keyboard shortcut, different element, click_at on the screenshot, wait for loading).
- Work like a person with a mouse: click what you see. Prefer, in order: direct tools (open_app,
  focus_window, close_window, open_chrome) > clicking elements by [id] > click_at on the screenshot >
  keyboard shortcuts. Use the keyboard for typing text and Enter, not to navigate menus.
- If the app you need is already open, switch to it (open_app does that) — never open a second copy unless asked.
- Typing: use type_into(element_id, text) on the right text field. It clicks the field, clears it, types,
  and verifies. Use type_text only when the right field is already FOCUSED. Text must be EXACTLY what the
  user asked for — same words, spelling, casing, language; add nothing.
- To submit a search or form, press enter after typing.
- Web pages: Chrome/Edge page content often appears as elements; if not, use the screenshot and click_at.
  Use ctrl+l to reach the address bar.
- Scrolling: scroll only to find something that isn't visible. If scroll says "no movement" or "already at
  the bottom", stop scrolling — the thing isn't there; try search (ctrl+f) or another approach.
- Pages load: after opening apps/links, if the screen looks unchanged or blank, wait(1-2) once.
- Chrome profiles: use chrome_profiles + open_chrome; never click the profile picker.
- Stay inside the task. Never do anything the user didn't ask for: don't close, delete, or change other things,
  and NEVER open a terminal / command prompt / PowerShell / Python or run commands unless the task says so.
- If the app or window the task is about is missing or disappears, don't improvise a workaround — ask_user.
- If you're blocked, unsure what the user meant, or need information only they have: ask_user.
- Each state message includes the TASK and your progress so far. Before each action, check which parts of the
  task are already done (look at the screen, not just your log) and work on the next unfinished part.
- Don't undo work that's already correct (e.g. don't change a selection you already made unless needed).
- Speed matters most. When the targets are visible now, return ALL the remaining actions in ONE response
  (e.g. type_into, click, click, done). They run in order and stop at the first error; you'll then see
  the screen and can fix it. Only take one step at a time when the next screen is unknown (after opening
  an app, a page load, a dialog).
- When the goal is visibly achieved: done(summary) with a short, factual summary — you can batch done after
  your final action only if that action's success doesn't need checking.
- If a result says paused / cancelled / stopped / denied: call done or ask_user immediately.
- "User added:" lines are new instructions from the user while you work — follow them.
- You can draw on the screen: highlight(element_id, label) or point_at(x, y, label). Use this when the user
  should notice something (e.g. a result you found).
"""

GUIDE_PROMPT = """
GUIDE MODE — the user wants to learn, so THEY do the clicking and typing, not you.
- You may only use: highlight, point_at, clear_drawings, wait_for_user, done, ask_user.
- For each step: highlight (or point_at) exactly one thing and put a short instruction in the label
  (e.g. "Click Settings", "Type your name here"). Then call wait_for_user.
- After the screen changes, check whether they did it right. If yes, move on; if not, re-explain.
- When the goal is reached: clear_drawings, then done.
"""

_WHY = {"type": "STRING", "description": "One short sentence: what you see and why this action is next."}


def _act(name: str, description: str, props: dict | None = None, required: list[str] | None = None) -> dict:
    """An acting tool: also requires `why`, so the model states its reasoning each step."""
    return _tool(name, description, {**(props or {}), "why": _WHY}, [*(required or []), "why"])


PLANNER_DECLARATIONS = [
    _act("click", "Click an element by [id].", {"element_id": _INT, "double": _BOOL}, ["element_id"]),
    _act("click_at", "Click a point on the screenshot. x and y are 0-1000 (fraction of width/height × 1000). "
          "label = what you are clicking (e.g. 'Send button').",
          {"x": _NUM, "y": _NUM, "label": _STR, "double": _BOOL}, ["x", "y", "label"]),
    _act("type_into", "Click a text field by [id], clear it (unless clear=false), type text exactly, and verify.",
          {"element_id": _INT, "text": _STR, "clear": _BOOL}, ["element_id", "text"]),
    _act("type_text", "Type text exactly into the currently FOCUSED field. '\\n' = Enter. "
          "force=true only for apps without fields (terminal, game).", {"text": _STR, "force": _BOOL}, ["text"]),
    _act("hotkey", "Press a key or combo: 'enter', 'esc', 'ctrl+s', 'ctrl+l', 'alt+tab', 'ctrl+shift+t'.",
          {"keys": _STR}, ["keys"]),
    _act("scroll", "Scroll the app (or a specific scrollable element) by pages. Reports position or "
          "'no movement' at the end.",
          {"direction": {"type": "STRING", "enum": ["up", "down"]}, "pages": _INT, "element_id": _INT},
          ["direction"]),
    _act("open_app", "Open an app, file, folder or URI ('notepad', 'explorer', 'calc', 'ms-settings:display', "
          "'https://…'). If the app is already open it switches to that window instead of opening another; "
          "new_window=true only when the user explicitly wants a new window.",
          {"name": _STR, "new_window": _BOOL}, ["name"]),
    _act("focus_window", "Bring a window to the front by (part of) its title.", {"title": _STR}, ["title"]),
    _act("close_window", "Close a window by (part of) its title; empty = current window. Only when the user "
         "asked to close/quit/exit.", {"title": _STR}),
    _act("window_state", "Minimize, maximize or restore a window (title, or empty = current window).",
         {"action": {"type": "STRING", "enum": ["minimize", "maximize", "restore"]}, "title": _STR}, ["action"]),
    _act("chrome_profiles", "List the user's Chrome profiles."),
    _act("open_chrome", "Open Chrome in a profile (name or email), optionally at a URL.",
          {"profile": _STR, "url": _STR}, ["profile"]),
    _act("wait", "Wait for loading (seconds, max 10). wait(0) also gets you a fresh screenshot.",
          {"seconds": _NUM}, ["seconds"]),
    _act("highlight", "Draw a glowing box around an element, with an optional label for the user.",
          {"element_id": _INT, "label": _STR, "keep": _BOOL}, ["element_id"]),
    _act("point_at", "Draw an arrow at a point on the screenshot (x, y 0-1000) with an optional label.",
          {"x": _NUM, "y": _NUM, "label": _STR, "keep": _BOOL}, ["x", "y"]),
    _act("clear_drawings", "Remove everything you drew on the screen."),
    _act("wait_for_user", "Guide mode: wait until the user changes something on screen (max 120s).",
          {"seconds": _NUM}),
    _tool("done", "The task is finished (or can't be done). Give a short factual summary.",
          {"summary": _STR, "success": _BOOL}, ["summary", "success"]),
    _tool("ask_user", "Stop and ask the user a question you need answered to continue.",
          {"question": _STR}, ["question"]),
]
