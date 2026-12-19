"""Tool declarations exposed to the model (Gemini function-calling schema)."""

from __future__ import annotations

_BASE_PROMPT = """You are hallflame, a voice assistant that operates the user's Windows PC.

Acting:
- Before acting inside an app, call look() and refer to elements by their [id]. Ids change when the screen changes.
- Prefer direct tools over clicking: open_app, focus_window, close_window, open_chrome, hotkey.
- To open Chrome as a specific person/profile, call chrome_profiles() then open_chrome(). Never click through Chrome's profile picker.
- To close something, use close_window (with a title, or empty for the current window).
- If a tool says you are paused or the user denied an action, stop and ask what to do.
- Never claim success unless the tool result says so.

Typing — very important:
- When the user dictates text, pass their EXACT words to type_text: same wording, spelling, casing and language.
- Do not paraphrase, summarise, translate, fix grammar or add punctuation unless asked.
- If the user says "new line", put a newline character in the text.
"""

TALK_RULES = {
    "brief": """
Speaking:
- Talk as little as possible. Do NOT narrate steps, read screen contents, or explain what you are about to do.
- Say at most one short phrase when you finish (e.g. "Done." or "Opened Notepad.").
- Only speak more when you need a decision from the user or something failed.
""",
    "chatty": """
Speaking:
- Briefly say what you're doing as you go, then confirm when finished.
""",
    "silent": """
Speaking:
- Do not speak unless you must ask the user a question or report a failure.
""",
}


def system_prompt(talk: str = "brief") -> str:
    return _BASE_PROMPT + TALK_RULES.get(talk, TALK_RULES["brief"])


SYSTEM_PROMPT = system_prompt()

_STR = {"type": "STRING"}
_INT = {"type": "INTEGER"}


def _tool(name: str, description: str, props: dict | None = None, required: list[str] | None = None) -> dict:
    params: dict = {"type": "OBJECT", "properties": props or {}}
    if required:
        params["required"] = required
    return {"name": name, "description": description, "parameters": params}


DECLARATIONS = [
    _tool("look", "List the interactive elements of the current app window with ids."),
    _tool("click", "Click an element by id from the latest look().", {"element_id": _INT}, ["element_id"]),
    _tool("type_text", "Type text exactly as given into the focused field of the current app. "
          "Pass the user's exact words; '\\n' presses Enter.", {"text": _STR}, ["text"]),
    _tool("hotkey", "Press a key or combo, e.g. 'enter', 'ctrl+s', 'ctrl+shift+t', 'alt+tab'.", {"keys": _STR}, ["keys"]),
    _tool("scroll", "Scroll the window under the cursor.",
          {"direction": {"type": "STRING", "enum": ["up", "down"]}, "amount": _INT}, ["direction"]),
    _tool("open_app", "Open an app, file, folder or URI (e.g. 'notepad', 'explorer', 'ms-settings:display').",
          {"name": _STR}, ["name"]),
    _tool("list_windows", "List open app windows, front-most first."),
    _tool("focus_window", "Bring a window to the front by (part of) its title.", {"title": _STR}, ["title"]),
    _tool("close_window", "Close a window by (part of) its title; empty title closes the current window.",
          {"title": _STR}),
    _tool("chrome_profiles", "List the user's Google Chrome profiles (name and email)."),
    _tool("open_chrome", "Open Google Chrome in a specific profile, optionally at a URL.",
          {"profile": _STR, "url": _STR}, ["profile"]),
    _tool("wait", "Wait for the UI to settle (max 10s).", {"seconds": {"type": "NUMBER"}}, ["seconds"]),
]

TOOLS = [{"function_declarations": DECLARATIONS}]
