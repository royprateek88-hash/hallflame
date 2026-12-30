<p align="center">
  <img src="assets/header.png" alt="hallflame — talk to your Windows PC and watch it work" width="100%">
</p>

<p align="center">
  <a href="LICENSE"><img alt="MIT license" src="https://img.shields.io/badge/license-MIT-orange"></a>
  <img alt="Windows 10/11" src="https://img.shields.io/badge/platform-Windows%2010%20%7C%2011-blue">
  <img alt="Python 3.11+" src="https://img.shields.io/badge/python-3.11%2B-3776ab">
  <img alt="Voice: Gemini Live" src="https://img.shields.io/badge/voice-Gemini%20Live-4285f4">
</p>

**hallflame** is an open-source voice agent for Windows. Say what you want — *"open Notepad and type hello world"*, *"minimize Chrome"*, *"click Save"*, *"show me how to change my wallpaper"*, *"what's the dollar rate?"*, *"remind me at 5 to call the bank"* — and it sees your screen, moves the real cursor, clicks, types and switches apps while you watch. Move the mouse and it pauses; press Esc twice and it stops.

Created by [Roy](https://github.com/royprateek88-hash). It's inspired by OpenAI's Skydive (a voice agent that drives your Mac) and built for Windows, free to run, and model-agnostic. *Not affiliated with OpenAI or Google.*

▶️ **[Watch the 15-second promo](media/promo/hallflame-promo-16x9.mp4)**

---

## Highlights

> Everything marked **(new)** is in the [v0.3.0 beta](https://github.com/royprateek88-hash/hallflame/releases/tag/v0.3.0-beta); the stable v0.2.1 download doesn't have it.

- 🎙️ **Just talk.** Gemini Live hears you and replies in real time. It starts acting as soon as it understands, and you can interrupt it at any moment: talk over it, press **Esc**, or click the flame.
- 👀 **It sees what you see.** The active window streams to the voice model as frames, along with a numbered list of clickable elements. Simple and short multi-step requests are done directly, in a few seconds, with no separate planning step.
- 🖱️ **Real cursor, real input.** The mouse flies visibly to each target in a gentle arc, with a comet tail while it flies and a ripple where it clicks. While hallflame drives, your mouse pointer itself turns into its glowing crystal shard, with one word beside it (Opening, Typing, Clicking… then Done). It turns back into your own pointer when the job is done, or the moment you move the mouse. Text is pasted exactly, in any language and including emoji, then read back to verify; your clipboard is restored afterwards.
- 🧠 **A task brain for harder jobs.** Forms, searches and multi-step workflows go to a vision planner that works like a careful person: *look → act (several steps at once when it can) → check → repeat*. It keeps a progress log and asks when unsure.
- 🧭 **Guide mode.** Say *"show me how to…"* and it highlights where to click, waits for you to do it, checks, then shows the next step.
- 🔁 **Routines.** Say *"save that as morning setup"* after a task, then later *"run morning setup"* to replay it instantly. If the screen has changed, the planner finishes the job.
- 🛡️ **Does only what you asked.**
  - It never saves, closes, sends, deletes or buys unless you said so; *"don't save"* always wins.
  - It asks before typing into password fields, opening command shells, or locking the PC or putting it to sleep.
  - A new request replaces the running one instead of queueing behind it.
- 🙈 **You decide what it sees.**
  - Muting the mic pauses the live screen feed too. The eye button on the pill turns the feed off on its own; hallflame then looks only while doing a task you gave it.
  - Apps on the *never looks at* list are never read, captured, clicked or typed in. Password managers are on it from the start; add any app from the right-click menu.
- ✨ **Stays out of the way, but you always know what it's doing.** The UI is a small frosted-glass pill at the top of the screen: a flame, a small moving sign and one word. It's visible to you but left out of screenshots, screen recordings and screen sharing. Sentences appear only for approvals, questions and errors.
- 🎓 **Learns how you do things (new).** *"Learn this: when I say invoice, open Chrome with my Work profile and go to the last row of the Invoices sheet."* It remembers after a restart, a correction changes the skill, and "forget it" removes it. Each skill is a small text file you can edit (right-click → **Skills…**).
- 🧠 **Remembers (new).** *"Remember that my manager is Asha"*, *"always use my Work profile"*, *"kal maine kya karwaya tha?"* See or delete everything with right-click → **Memory…**. Passwords and the details of tasks that needed your OK are not saved.
- 🔎 **Looks things up, with sources (new).** *"What's the dollar rate right now?"*, *"museum kab tak khula hai?"* It searches in your own browser while you watch, reads the pages, and answers with where it came from. While researching it can only search, open links and read: no forms, no buying, no signing in.
- ⏰ **Reminds you (new).** *"Remind me at 5 to call the bank"*, *"every Monday at 9…"*, *"when I open Excel…"* A small card appears with Snooze and Dismiss, and **Do it** if the reminder carries a task. It waits during full-screen apps and Do Not Disturb, and shows what you missed at the next start. Suggestions from your habits are off unless you turn them on.
- 🎭 **Your kind of assistant (new).** Its name, tone and how much it talks live in one file (right-click → **Personality…**). Safety rules stay in code.
- 🗣️ **Tells you what went wrong.** If a click doesn't work, a field won't take text or it needs your OK, the word beside the pointer says so and hallflame explains the reason in one short spoken sentence, while it keeps trying. Problems it solves right away stay quiet, and so does success, unless you asked for an answer ("send it and tell me the reference number").

<p align="center">
  <img src="assets/states.png" alt="The pill in every state (Listening, Hearing you, Thinking, Working, Speaking, Mic off, Screen off, Offline) and the mouse pointer as hallflame's shard (Clicking, Typing, Opening, Your OK?, Done, Didn't work, Stopped)" width="100%">
</p>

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

Then just talk. You can also hover the pill and click ⌨ to type a command. Some things to try:

| Say… | What happens |
|---|---|
| "Open Notepad and type *hello world*" | Switches to Notepad (or opens it) and types the exact text |
| "Minimize this" / "maximize Chrome" | Window controls; minimizing never closes anything |
| "Click Save" / "type *cats* in the search box" | Finds the control by name and clicks or types into it |
| "Volume 40" / "next song" / "open Bluetooth settings" / "take a screenshot" | Done directly through Windows, with no clicking around |
| "Notepad band karo" | Hinglish works too: closes Notepad (and *"save mat karo"* means don't save) |
| "Open Chrome as Work" | Opens Chrome directly in the named profile |
| "Search Google for *best biryani in Patna*" | Opens the search in the browser you're using |
| "Show me how to change my wallpaper" | Guide mode: highlights each step for you to do |
| "Save that as *morning setup*" → "run morning setup" | Records the last task and replays it later |

## Controls

| | |
|---|---|
| **Talk over it**, press **Esc** once, or **click the flame** | Stop it talking |
| **Move the mouse** | Pause; it resumes about 1.5 s after you stop |
| **Esc twice** within 1 s, or the ■ button | Cancel the current task |
| **Ctrl + Alt + Space** | Mute or unmute the microphone from anywhere |
| **👁** on the pill (hover it) | Turn the live screen feed on or off |
| Drag the flame / right-click it | Move it / menu: screen sharing, apps it never looks at, API keys and model, quit |

**Reading the pill**

| You see | It means |
|---|---|
| Small green dots, no word | Resting: mic is on and it's listening |
| Tall green bars, "Hearing you" | It hears your voice |
| "Thinking" | It got your words and is working out what to do |
| "Working", soft orange edge, your pointer is the shard | It's doing it |
| Pink bars, "Speaking" | hallflame is talking (no sound? check your speakers) |
| Grey flame, "Mic off" | It can't hear you (Ctrl + Alt + Space) |
| Crossed-out eye | The live screen feed is off |
| Amber edge with Allow / Deny | Waiting for your approval |
| "Paused" | You have the mouse; it goes on when you let go |
| Red pulses, "Error" | Something failed; the reason shows in text |
| Amber signal bars | Slow network |
| Grey flame, "Connecting" or "Offline" | No connection yet, or it's reconnecting: it can't hear you |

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
| `HALLFLAME_SCREEN_FEED` | `on` | Let the voice model watch the active window (the 👁 button) |
| `HALLFLAME_PRIVATE_APPS` | password managers | Apps hallflame never looks at, comma-separated: app names, `something.exe`, or words in a window title |
| `HALLFLAME_ECHO_GUARD` | `on` | Mute the mic while it speaks (turn off with headphones) |
| `HALLFLAME_PLANNER` | `auto` | `auto`, `gemini`, `groq`, `nvidia`, `openrouter`, `claude`, `openai`, `ollama` |
| `HALLFLAME_PLANNER_MODEL` | `gemini-3.5-flash-lite` | Backup models are set in `HALLFLAME_PLANNER_FALLBACKS` |
| `HALLFLAME_SPEED` | `fast` | `careful` takes a screenshot and checks after every step |
| `HALLFLAME_NUDGES` | `off` | Suggest things you usually do at this time (at most 3 a day; it only asks) |
| `HALLFLAME_START_MUTED` | `off` | Start with the mic off |
| `HALLFLAME_SHARD_CURSOR` | `on` | Turn your mouse pointer into the shard while hallflame drives (`off`: always your own pointer). If you ever end every hallflame process by force and the shard stays, start hallflame once: it puts your pointer back |

Optional backup keys: `NVIDIA_API_KEY`, `OPENROUTER_API_KEY`, `GROQ_API_KEY`, `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`.

## Build the app

```powershell
powershell -File packaging/build_exe.ps1
```

To check a build without starting it, run `hallflame.exe --selftest result.txt` (it only reads: volume, app list, screen).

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
  agent/       assistant.py (voice tools) · planner.py · backends.py · core.py · workflows.py · soul.py (personality) · skills.py (what you teach it) · memory.py · research.py (web answers with sources) · reminders.py · exact.py · tools.py
  perception/  uia.py (UI Automation) · screen.py (screenshots, DPI) · page.py (web page text) · private.py (apps it never looks at)
  executor/    actions.py · win32.py (SendInput, clipboard, windows) · syscursor.py (the shard pointer, and always putting yours back) · chrome.py
  safety/      gate.py (approvals) · intent.py (no unrequested save/close) · takeover.py (pause, Esc, hotkey)
  overlay/     window.py (glass pill) · presence.py (which state to show) · drawings.py (glow, ripple, guide marks) · cursor.py (the shard and its word) · card.py (reminders and answers) · memory.py (the Memory… window) · flight.py · flame.py · setup.py
  logsafe.py   what may be written to the log
scripts/       benchmarks, previews, icon/header generators
packaging/     PyInstaller build
```

## Status & roadmap

**v0.2.1** is the stable release ([download](https://github.com/royprateek88-hash/hallflame/releases/latest)); **v0.3.0 beta** has the new features ([download](https://github.com/royprateek88-hash/hallflame/releases/tag/v0.3.0-beta)). hallflame is young and moving fast; expect rough edges.

**[v2 milestone](docs/V2_MILESTONE.md)** (full spec in the doc):
- ✅ **Alive notch.** Always shows its state: bars that follow your voice or hallflame's, one word, a grey flame when it can't hear you.
- ✅ **Acknowledgement glow.** Orange sweep on a received request, soft glow while working, red on errors, amber for approvals.
- ✅ **Network indicator.** Amber when slow, red when offline or reconnecting.
- ✅ **Softer glass.** hallflame's own frosted glass: warm white, rounder (16 px) corners, a smaller notch. The pill is hidden from screenshots, recordings and screen sharing.
- ✅ **Soul and Skills.** Personality in one file, and tasks you teach by voice.
- ✅ **Memory.** Facts, preferences and what it did for you, stored only on your PC; view and delete it any time. Past conversations aren't kept.
- ✅ **Live research through the browser.** Current facts and comparisons from pages it opens in your browser, with sources and the time on every answer.
- ✅ **Reminders.** By time, repeating, or when an app opens, with warnings before a deadline and opt-in suggestions. A suggestion only asks; it never acts on its own.

Later: acting mid-sentence, an action-speed setting, full multi-monitor video, a review countdown before sending.

Issues and PRs are welcome. If hallflame misbehaves, the logs (no typed text, no window titles, nothing you said) in `%APPDATA%\hallflame\logs` (`hallflame.log`, and `crash.log` if it ever crashes) show what happened. **In v0.2.1 and older the log does contain what you said and typed**, so read it before you share it.

## Author

Created by **Roy** — [@royprateek88-hash](https://github.com/royprateek88-hash).

## License

[MIT](LICENSE) © 2026 Roy (@royprateek88-hash)
