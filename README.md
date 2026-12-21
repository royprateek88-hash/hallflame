<p align="center">
  <img src="assets/header.png" alt="hallflame — talk to your Windows PC and watch it work" width="100%">
</p>

<p align="center">
  <a href="LICENSE"><img alt="MIT license" src="https://img.shields.io/badge/license-MIT-orange"></a>
  <img alt="Windows 10/11" src="https://img.shields.io/badge/platform-Windows%2010%20%7C%2011-blue">
  <img alt="Python 3.11+" src="https://img.shields.io/badge/python-3.11%2B-3776ab">
  <img alt="Voice: Gemini Live" src="https://img.shields.io/badge/voice-Gemini%20Live-4285f4">
</p>

**hallflame** is an open-source voice agent for Windows. Say what you want — *"open Notepad and type hello world"*, *"minimize Chrome"*, *"click Save"*, *"show me how to change my wallpaper"* — and it sees your screen, moves the real cursor, clicks, types and switches apps while you watch. Move the mouse and it pauses; press Esc twice and it stops.

Created by [Roy](https://github.com/royprateek88-hash). It's inspired by OpenAI's Skydive (a voice agent that drives your Mac) and built for Windows, free to run, and model-agnostic. *Not affiliated with OpenAI or Google.*

---

## Highlights

- 🎙️ **Just talk.** Gemini Live hears you and replies in real time. It starts acting as soon as it understands, and you can interrupt it at any moment: talk over it, press **Esc**, or click the flame.
- 👀 **It sees what you see.** The active window streams to the voice model as frames, along with a numbered list of clickable elements. Simple and short multi-step requests are done directly, in a few seconds, with no separate planning step.
- 🖱️ **Real cursor, real input.** The mouse flies visibly to each target in a gentle arc, with a little faceted shard riding its tip, sparks trailing while it flies, a state pill while it works (Working / Waiting for you / Done), and a ripple where it clicks. Text is pasted exactly, in any language and including emoji, then read back to verify; your clipboard is restored afterwards.
- 🧠 **A task brain for harder jobs.** Forms, searches and multi-step workflows go to a vision planner that works like a careful person: *look → act (several steps at once when it can) → check → repeat*. It keeps a progress log and asks when unsure.
- 🧭 **Guide mode.** Say *"show me how to…"* and it highlights where to click, waits for you to do it, checks, then shows the next step.
- 🔁 **Routines.** Say *"save that as morning setup"* after a task, then later *"run morning setup"* to replay it instantly. If the screen has changed, the planner finishes the job.
- 🛡️ **Does only what you asked.**
  - It never saves, closes, sends, deletes or buys unless you said so; *"don't save"* always wins.
  - It asks before typing into password fields or command shells.
  - A new request replaces the running one instead of queueing behind it.
- ✨ **Stays out of the way.** The UI is a small frosted-glass flame at the top of the screen with no running commentary. Text appears only for approvals, questions and errors.

## Try it

**Download:** grab `hallflame-windows.zip` from the [latest release](https://github.com/royprateek88-hash/hallflame/releases/latest), unzip it anywhere and run `hallflame.exe`. On first start it asks for a free [Gemini API key](https://aistudio.google.com/apikey) (the voice runs on Gemini Live). For the task brain you can keep Gemini or pick another provider (Groq, NVIDIA, OpenRouter, OpenAI, Anthropic Claude, local Ollama, or any OpenAI-compatible API) and paste its key. Change keys and model later with right-click → **API keys and model…**.

> Windows SmartScreen may warn because the app isn't code-signed: click *More info → Run anyway*.

**From source:** Windows 10/11, Python 3.11+, [uv](https://docs.astral.sh/uv/):

```powershell
git clone https://github.com/royprateek88-hash/hallflame
cd hallflame
uv sync --extra dev
copy .env.example .env      # add your GEMINI_API_KEY (free)
uv run hallflame
```

Then just talk. You can also hover the flame and click ⌨ to type a command. Some things to try:

| Say… | What happens |
|---|---|
| "Open Notepad and type *hello world*" | Switches to Notepad (or opens it) and types the exact text |
| "Minimize this" / "maximize Chrome" | Window controls; minimizing never closes anything |
| "Click Save" / "type *cats* in the search box" | Finds the control by name and clicks or types into it |
| "Open Chrome as Work" | Opens Chrome directly in the named profile |
| "Search Google for *best biryani in Patna*" | Opens the search in your browser |
| "Show me how to change my wallpaper" | Guide mode: highlights each step for you to do |
| "Save that as *morning setup*" → "run morning setup" | Records the last task and replays it later |

## Controls

| | |
|---|---|
| **Talk over it**, press **Esc** once, or **click the flame** | Stop it talking |
| **Move the mouse** | Pause; it resumes about 1.5 s after you stop |
| **Esc twice** within 1 s, or the ■ button | Cancel the current task |
| **Ctrl + Alt + Space** | Mute or unmute the microphone from anywhere |
| Drag the flame / right-click it | Move it / menu: API keys and model, quit |

## How it works

```
 you ──voice──▶ Gemini Live ──── instant commands ─────────────▶ actions (real mouse & keyboard)
                   ▲   │                                             │
   screen feed ────┘   └── do_task (complex jobs) ──▶ task brain ────┘
   (frames + clickable list)                       look → act → check
                                                   (Gemini, with fallbacks)
```

- **Voice:** Gemini Live (native audio) with an echo guard and barge-in. Long tasks run as non-blocking tools so it keeps listening. It reconnects automatically if the connection drops.
- **Perception:** Windows UI Automation (names, values, focus, states) plus window screenshots, and page text for Chromium browsers.
- **Actions:** `SendInput` with smooth cursor glides, clipboard paste for exact text, the real mouse wheel for scrolling, and window management that reuses an already-open app instead of launching another.
- **Task brain:** `gemini-3.5-flash-lite` by default (best speed and accuracy in [`scripts/bench_planner.py`](scripts/bench_planner.py)). It falls back automatically to other Gemini models, then NVIDIA Nemotron, OpenRouter and Groq, when you've added those keys. Claude, OpenAI and local Ollama models also work.

The design notes and the research behind them are in [docs/SKYDIVE_RESEARCH.md](docs/SKYDIVE_RESEARCH.md) and [docs/CONCEPT.md](docs/CONCEPT.md).

## Settings

Put these in `.env` (from source) or `%APPDATA%\hallflame\.env` (the app). The full list is in [`.env.example`](.env.example).

| Setting | Default | |
|---|---|---|
| `GEMINI_API_KEY` | (required) | Free at aistudio.google.com |
| `HALLFLAME_VOICE` | `Puck` | Any Gemini Live voice |
| `HALLFLAME_TALK` | `silent` | `silent` (questions and failures only), `brief`, `chatty` |
| `HALLFLAME_SCREEN_FEED` | `on` | Let the voice model watch the active window |
| `HALLFLAME_ECHO_GUARD` | `on` | Mute the mic while it speaks (turn off with headphones) |
| `HALLFLAME_PLANNER` | `auto` | `auto`, `gemini`, `groq`, `nvidia`, `openrouter`, `claude`, `openai`, `ollama` |
| `HALLFLAME_PLANNER_MODEL` | `gemini-3.5-flash-lite` | Backup models are set in `HALLFLAME_PLANNER_FALLBACKS` |
| `HALLFLAME_SPEED` | `fast` | `careful` takes a screenshot and checks after every step |
| `HALLFLAME_START_MUTED` | `off` | Start with the mic off |

Optional backup keys: `NVIDIA_API_KEY`, `OPENROUTER_API_KEY`, `GROQ_API_KEY`, `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`.

## Build the app

```powershell
powershell -File packaging/build_exe.ps1
```

This produces `dist/hallflame/hallflame.exe` (a folder build, for fast startup) and `dist/hallflame-windows.zip`. Logs go to `%APPDATA%\hallflame\logs`.

## Tests

```powershell
uv run pytest                 # unit tests: no desktop, no network
uv run pytest -m desktop      # drives a throwaway test window (and Notepad, on its own temp file)
uv run pytest -m live -s      # end-to-end with real Gemini models (uses your key)
uv run pytest -m ""           # everything
```

The desktop and live tests only use their own temporary windows and files.

## Project layout

```
src/hallflame/
  voice/       live.py (Gemini Live, reconnects, barge-in) · screenfeed.py · echo.py
  agent/       assistant.py (voice tools) · planner.py · backends.py · core.py · workflows.py · exact.py · tools.py
  perception/  uia.py (UI Automation) · screen.py (screenshots, DPI)
  executor/    actions.py · win32.py (SendInput, clipboard, windows) · chrome.py
  safety/      gate.py (approvals) · intent.py (no unrequested save/close) · takeover.py (pause, Esc, hotkey)
  overlay/     window.py (glass flame) · drawings.py (glow, companion cursor, ripple, guide marks) · cursor.py · flight.py · flame.py · setup.py
scripts/       benchmarks, previews, icon/header generators
packaging/     PyInstaller build
```

## Status & roadmap

**v0.1** (current, [download](https://github.com/royprateek88-hash/hallflame/releases/latest)) is young and moving fast; expect rough edges.

**[v2 milestone](docs/V2_MILESTONE.md)** (planned; full spec in the doc):
- **Alive notch.** Small ripples / heat wave on the flame while it hears you, so you can tell the mic is live without hovering, and you can tell a connection problem from an audio problem.
- **Acknowledgement glow.** Like a smart speaker ring: an outline lights up when a command is received and glows red when something failed or wasn't understood.
- **Network indicator.** Its own icon for a bad connection or slow network, so "hallflame is stuck" and "the network is slow" look different.
- **Softer glass.** A little less opaque, a frosted white instead of pure white, and rounder corners.
- **Soul.** One place for hallflame's emotion and personality spec (tone, temperament, how it reacts).
- **Skills.** Teach hallflame how *you* do a task ("when I say invoice, open this sheet and…") and it reuses that.
- **Memory.** Remembers your preferences, past tasks, everything you teach it, past conversations, and anything you ask it to remember. Stored locally, and you can view and delete it.
- **Reminders and proactive notifications.** Time-, repeat- and app-triggered reminders, deadline warnings, and opt-in nudges based on your habits. A nudge always asks; it never acts on its own.
- **Live research through the browser.** Current facts (hours, prices, locations, availability) and multi-step research in your real Chrome, with sources and an "as of" time on every answer.

Later: acting mid-sentence, an action-speed setting, full multi-monitor video, a review countdown before sending.

Issues and PRs are welcome.

## Author

Created by **Roy** — [@royprateek88-hash](https://github.com/royprateek88-hash).

## License

[MIT](LICENSE) © 2026 Roy (@royprateek88-hash)
