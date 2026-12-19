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

- **v0.1** — Gemini Live voice + text; act in Notepad, Explorer, Settings; overlay with status + stop; double-Esc; mouse takeover; approval gate.
- **v0.2** — Guide mode (on-screen drawings), start-early streaming, speed modes, more planner adapters.
- **v0.3** — Teach-once / replay workflows; browser DOM perception.
