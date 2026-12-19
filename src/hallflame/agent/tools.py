"""Tool declarations exposed to the model (Gemini function-calling schema)."""

from __future__ import annotations

SYSTEM_PROMPT = """You are hallflame, a voice assistant that operates the user's Windows PC.
- Speak briefly and naturally. Say what you're doing in a few words, then do it.
- Before acting in an app, call look() to see its elements; refer to elements by their [id].
- Ids change after the screen changes; call look() again when unsure.
- Prefer keyboard shortcuts and open_app when they are faster than clicking.
- If a tool says you are paused or the user denied an action, stop and ask the user what to do.
- Never invent results; if something fails, say so and try another way once.
"""

_STR = {"type": "STRING"}
_INT = {"type": "INTEGER"}

DECLARATIONS = [
    {"name": "look", "description": "List the interactive elements of the foreground window with ids.",
     "parameters": {"type": "OBJECT", "properties": {}}},
    {"name": "click", "description": "Click an element by id from the latest look().",
     "parameters": {"type": "OBJECT", "properties": {"element_id": _INT}, "required": ["element_id"]}},
    {"name": "type_text", "description": "Type text into the focused field.",
     "parameters": {"type": "OBJECT", "properties": {"text": _STR}, "required": ["text"]}},
    {"name": "hotkey", "description": "Press a key combo, e.g. 'ctrl+s', 'enter', 'alt+tab'.",
     "parameters": {"type": "OBJECT", "properties": {"keys": _STR}, "required": ["keys"]}},
    {"name": "scroll", "description": "Scroll the window under the cursor.",
     "parameters": {"type": "OBJECT", "properties": {
         "direction": {"type": "STRING", "enum": ["up", "down"]}, "amount": _INT},
         "required": ["direction"]}},
    {"name": "open_app", "description": "Open an app, file, folder or URI (e.g. 'notepad', 'explorer', 'ms-settings:display').",
     "parameters": {"type": "OBJECT", "properties": {"name": _STR}, "required": ["name"]}},
    {"name": "wait", "description": "Wait for the UI to settle (max 10s).",
     "parameters": {"type": "OBJECT", "properties": {"seconds": {"type": "NUMBER"}}, "required": ["seconds"]}},
]

TOOLS = [{"function_declarations": DECLARATIONS}]
