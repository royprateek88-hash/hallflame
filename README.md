# 🔥 hallflame

Talk to your Windows PC and watch it work. hallflame is an open-source voice agent that sees your screen, clicks, types and moves between apps in real time — and you can take over at any moment.

> Status: **v0.1 in development.** See [docs/CONCEPT.md](docs/CONCEPT.md) for the plan.

## Features (v0.1)

- **Voice in, voice out** via the Gemini Live API, plus a text box fallback
- **Reads apps directly** through Windows UI Automation (fast, no screenshots needed)
- **Acts for real:** click, type, hotkeys, scroll, open apps
- **You always win:** move your mouse and it pauses; press **Esc twice** to stop
- **Asks first** before sending, deleting, buying, or typing into password fields
- **Fast / Careful** speed modes

## Quick start

Requires Windows 10/11 and Python 3.11+. Use headphones so it doesn't hear itself.

```powershell
uv sync --extra dev
copy .env.example .env   # then add your GEMINI_API_KEY
uv run hallflame
```

Get a free key at <https://aistudio.google.com/apikey>.

## Layout

```
src/hallflame/
  voice/live.py        Gemini Live session (mic, speaker, tool calls)
  agent/core.py        runs tools safely on a UI Automation thread
  agent/tools.py       tool schema + system prompt
  perception/uia.py    foreground window → numbered element list
  executor/actions.py  click / type / hotkey / scroll / open_app
  safety/gate.py       which actions need approval
  safety/takeover.py   mouse takeover + double-Esc
  overlay/window.py    always-on-top status pill
```

## License

MIT
