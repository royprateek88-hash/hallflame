# 🔥 hallflame

Talk to your Windows PC and watch it work. hallflame is an open-source voice agent that sees your screen, clicks, types and moves between apps in real time — and you can take over at any moment.

## How it works

Two brains:

- **Voice — Gemini Live.** Listens and talks (brief by default). Simple one-step commands — *open Notepad, close Chrome, switch to Excel, type …, press Enter, open youtube.com, open Chrome as Work* — run **instantly** from the voice model. Anything that needs to look at the screen goes to the task brain, which can start before you finish talking; add details mid-task and they're passed along.
- **Task brain — the planner.** A vision model that works like a careful person: *look → act (batching steps when sure) → check it worked → repeat*. It sees the app's accessibility tree (buttons, fields, values, which field has focus) plus a screenshot, keeps a progress log, notices when it's stuck, and asks you when unsure. Default `gemini-3.5-flash-lite` (best speed + accuracy in `scripts/bench_planner.py`), with automatic fallback; Claude, OpenAI or a local Ollama model also work.

## On screen

A small flame at the **top-center** of the screen — no running commentary. It shows state at a glance: dim when idle, pulsing with your voice, bright while speaking, a spinning ring while working, amber when it needs your OK. While hallflame is in control, the screen edges glow, the real cursor glides smoothly to each target, and a ripple shows where it clicked. Text only appears for an approval, a question or an error. Hover the flame for mute / type; drag it anywhere; right-click to quit.

**You're always in charge:** move the mouse and hallflame pauses, then carries on ~1.5 s after you let go. **Esc** once (or click the flame, or just talk over it) stops it talking; **Esc twice** within a second cancels the task. **Ctrl+Alt+Space** toggles the microphone from anywhere.

**It sees what you see:** like Skydive, the voice model watches the active window (frames + a numbered list of what's clickable), so simple and short multi-step requests are done directly in a few seconds. Long or complex tasks go to the task brain. See [docs/SKYDIVE_RESEARCH.md](docs/SKYDIVE_RESEARCH.md).

## Features

**Doing things**
- Click, type (exact text, any language, emoji — pasted, then read back to verify; your clipboard is restored), hotkeys, scroll (knows when it hits the end), open apps, switch/close windows
- Documents (Notepad, Word…): text goes in at the cursor; it never wipes what's there
- Chrome: opens the profile you name directly
- Web pages read through the browser's accessibility tree, with screenshots for anything visual

**Showing you (guide mode)** — "show me how to…": hallflame highlights where to click with an on-screen box/arrow and a label, waits for *you* to do it, checks, then shows the next step. In normal mode it also briefly highlights whatever it's about to click.

**Routines (teach once, replay)** — after a task, say "save that as *morning setup*"; later "run morning setup" replays it instantly without the AI. If the screen changed, the planner takes over and finishes.

**Safety**
- You always win: move the mouse or press **Esc twice** and the current task stops
- Asks before sending, deleting, buying, typing into password fields, or opening/typing into a command shell
- Stays inside the task; won't improvise workarounds — asks instead
- Echo guard: the mic is muted while hallflame speaks, so it doesn't hear itself

## Download / build the app

`powershell -File packaging/build_exe.ps1` builds `dist/hallflame/hallflame.exe` (and a zip). On first start it asks for your free Gemini key and remembers it in `%APPDATA%\hallflame`; logs go to `%APPDATA%\hallflame\logs`.

## Quick start (from source)

Windows 10/11, Python 3.11+, [uv](https://docs.astral.sh/uv/).

```powershell
uv sync --extra dev
copy .env.example .env   # add your GEMINI_API_KEY (free: https://aistudio.google.com/apikey)
uv run hallflame
```

Then talk, or type in the bar at the top of the screen. Try: *"open Notepad and type 'hello world'"*, *"show me how to change my wallpaper"*, *"open Chrome as Work"*.

## Settings (`.env`)

| Setting | Default | |
|---|---|---|
| `HALLFLAME_VOICE` | `Puck` | Gemini Live voices: Puck, Aoede, Kore, Charon, Fenrir… |
| `HALLFLAME_TALK` | `silent` | `silent` (only questions + failures), `brief`, `chatty` |
| `HALLFLAME_ECHO_GUARD` | `on` | turn off with headphones if you want to interrupt by voice |
| `HALLFLAME_PLANNER` | `gemini` | `gemini`, `claude`, `openai`, `ollama` |
| `HALLFLAME_PLANNER_MODEL` | `gemini-3.5-flash-lite` | fallbacks in `HALLFLAME_PLANNER_FALLBACKS` |
| `HALLFLAME_SPEED` | `fast` | `careful` = screenshot + check every step |

## Tests

```powershell
uv run pytest                 # unit tests (no desktop, no network)
uv run pytest -m desktop      # drives a throwaway test window on your desktop
uv run pytest -m live -s      # end-to-end with real Gemini models (uses your key)
uv run pytest -m ""           # everything
```

Desktop and live tests only ever touch their own temporary test form.

## Layout

```
src/hallflame/
  voice/live.py         Gemini Live session (mic, speaker, captions)
  voice/echo.py         echo guard
  agent/assistant.py    voice tools: do_task, add_to_task, stop, routines
  agent/planner.py      look → act → verify loop, progress log, stuck detection
  agent/backends.py     Gemini / Claude / OpenAI-compatible (Ollama) adapters
  agent/core.py         runs actions safely; guide mode; speed modes; highlights
  agent/workflows.py    record, save, replay routines
  agent/tools.py        prompts + tool schemas
  perception/uia.py     app → numbered elements with values, states, focus
  perception/screen.py  window screenshots, DPI handling
  executor/actions.py   click / type / scroll / windows / Chrome
  executor/win32.py     SendInput (exact Unicode typing), window control
  safety/gate.py        what needs approval
  safety/takeover.py    mouse takeover + double-Esc
  overlay/window.py     status bar
  overlay/drawings.py   on-screen highlights, arrows, labels
```

## License

MIT
