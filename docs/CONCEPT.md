# hallflame — Concept

An open-source, Windows-first agent you **talk to** that controls your PC in real time while you watch. Inspired by OpenAI's Skydive (Mac-only, part of ChatGPT) — hallflame is free, runs on Windows, and works with any model.

## Decisions (2026-12-19)

| Area | Choice |
|---|---|
| Language | Python |
| Voice | **Gemini Live API** — speech in, spoken replies out, real-time two-way |
| Models | Gemini Live drives the conversation; planner/actor models behind adapters (Gemini, Claude, OpenAI, Ollama) |
| Input | Voice from day one, text as fallback |
| Feature target | Match Skydive's current feature set (below) |

## Feature parity with Skydive

| Skydive feature | hallflame |
|---|---|
| Talk or type; turns words into actions | Gemini Live voice session + text box |
| Starts on step 1 while you're still describing the task | Live API streams partial intent → agent begins early |
| Sees the screen; clicks, types, navigates apps | UI Automation tree first, screenshot/vision fallback; SendInput executor |
| On-screen overlay: circles buttons, highlights menus, pointers, floating text | Transparent click-through overlay layer with `highlight`, `circle`, `arrow`, `label` tools |
| "Show me how" / guide mode (annotate instead of act) | Guide mode: agent draws on screen, you do the clicking |
| You always win: moving your mouse takes control | Input hook detects user mouse/keyboard → agent pauses instantly |
| Stop button; double-Esc to stop | Overlay stop button + global double-Esc kill switch |
| Pauses before sending messages / deleting files | Safety gate: approve send / delete / purchase / password entry |
| Speed modes | Speed setting: Fast (text-only perception) ↔ Careful (verify each step with screenshot) |

## Architecture

```
 mic ──▶ Gemini Live session (voice in/out, streaming) ──tool calls──▶ Agent core
                                                                        │
              ┌──────────────────┬──────────────────┬───────────────────┤
          Perception         Planner adapter      Executor          Overlay (PySide6)
       (UIA tree first,     (Gemini / Claude /   (SendInput:        (status pill, stop,
        screenshot          OpenAI / Ollama)      click, type,       highlights, arrows,
        fallback)                                 hotkey, scroll)    labels; click-through)
              └──────────── Safety gate + user-takeover detector + action log ────────┘
```

- **Gemini Live** handles listening, talking back, and high-level tool calls. Model id is configurable (current: `gemini-2.5-flash-native-audio` line — verify before building).
- **Agent core** runs plan → act → verify with tools `click(id)`, `type(text)`, `hotkey(keys)`, `open_app(name)`, `scroll`, `wait`, `highlight(id)`, `annotate(...)`, `done`.

## Roadmap

- **v0.1 ✅** — Gemini Live voice + text; act in apps; overlay with status + stop; double-Esc; mouse takeover; approval gate.
- **v0.2 ✅** — Two-brain design (voice + vision planner with look → act → verify); guide mode with on-screen
  highlights/arrows/labels; start-early + add details mid-task; fast/careful speed modes; planner adapters
  (Gemini with fallback, Claude, OpenAI-compatible/Ollama); echo guard; female voice.
- **v0.3 ✅** — Teach-once / replay routines (with planner fallback); browser pages read via accessibility tree
  + screenshots.

### Known limits
- Browser *DOM* access (Chrome DevTools Protocol) isn't used: Chrome blocks remote debugging on your normal
  profile, so pages are read through accessibility + screenshots instead.
- Echo guard is half-duplex: while hallflame speaks you can't interrupt by voice (use Stop / double-Esc,
  or turn the guard off with headphones).
- Drawing overlay assumes one DPI scale across monitors.
- Claude/OpenAI/Ollama planners are covered by unit tests only (no keys to run them live).
