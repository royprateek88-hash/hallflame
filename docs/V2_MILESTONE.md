# hallflame v2 milestone (plan, not built yet)

Seven work items. Each one has the goal, the behaviour, where it lives in the code, and how we'll know it's done.
Order: **UI feedback first** (1 → 4, they share the flame and the glass), then **Soul → Skills → Memory** (each
builds on the one before).

| # | Item | Area | Source |
|---|------|------|--------|
| 1 | Alive notch: ripples / heat wave while it hears you | UI | Roy + user feedback |
| 2 | Acknowledgement glow: outline on command, red on error | UI | user feedback |
| 3 | Network indicator: bad connection / slow network | UI + voice | Roy |
| 4 | Softer glass: less opacity, frosted white, rounder corners | UI | Roy |
| 5 | Soul: emotion and personality spec | brain | Roy |
| 6 | Skills: teach hallflame how to do a task | brain | Roy |
| 7 | Memory: remembers what you teach, conversations, things to remember | brain | Roy |

---

## 1. Alive notch (mic is live and it's hearing you)

**Why:** today you have to hover to know the mic is on, and when nothing happens you can't tell whether
hallflame didn't hear you, is offline, or has an audio-output problem.

**Behaviour**
- *Mic live, connected, silence:* a slow, faint breathing ring around the flame (about 4 s period).
- *Hearing speech:* small concentric ripples / a heat-wave shimmer coming off the flame, driven by the
  mic level (`on_level` already feeds `Overlay.level_changed`), so it visibly reacts to *your* voice.
- *hallflame speaking:* a different, outward-moving wave tied to the **playback** level, so "it's talking but I
  hear nothing" reads as a speaker or volume problem, not a hallflame problem.
- *Mic muted:* no ripples; the flame dims and a small slashed-mic dot shows.
- No ripples at all when disconnected (see item 3), so ripples always mean "connected and listening".

**Where:** `overlay/window.py` `FlameOrb.paintEvent` (states `idle / listening / speaking / working /
approval`) and `overlay/flame.py`; add a playback-level callback in `voice/live.py` (player) next to `on_level`.

**Done when:** with the pill in view, a person can tell muted / listening / hearing me / speaking apart without
hovering, at 60 fps, with under 2% CPU while idle.

## 2. Acknowledgement glow (like a smart-speaker ring)

**Behaviour**
- *Command received* (end of your turn, or the model starts a tool call): the pill outline sweeps once around
  the edge in flame orange, about 600 ms.
- *Working:* a soft steady outline (it already shows a ring while `working`; merge it into this).
- *Done:* a quick fade-out; no sound, no "done" speech (keeps the silent default).
- *Error / didn't understand / failed:* the outline pulses **red** twice and the status line shows the short
  reason (it already surfaces `error / failed / couldn't…` statuses).
- *Needs approval:* amber outline (existing approval colour).

**Where:** `Overlay.paintEvent` (draws the pill) plus a new `ack_changed` signal emitted from
`agent/assistant.py` / `voice/live.py` at turn-complete, tool-call, task-done and task-failed.

**Done when:** each of received / working / failed / approval shows a distinct outline in a screen recording,
and the red pulse appears for a deliberately impossible command.

## 3. Network indicator

**Why:** separate "hallflame is broken" from "the network is slow".

**Behaviour**
- Measure round-trip health from the Live session: time from end-of-speech to first server message, plus
  reconnects (`go_away`, 1008/1011, `ConnectionResetError` in `voice/live.py` `run()`).
- States: **good** (nothing shown), **slow** (first response over 3 s twice in a row, or audio chunks arriving
  late: a small amber signal-bars icon on the pill), **offline / reconnecting** (red bars with a crossed dot,
  status "Reconnecting… network"). Hover shows the last latency in ms.
- Planner (task brain) timeouts and 429s count separately as "model busy", not as network.

**Where:** new `voice/health.py` (rolling latency window, state machine), `LiveVoice` calls it, and
`Overlay` gets a `network_changed` signal and a small `NetIcon` widget.

**Done when:** pulling the network cable shows red within 3 s, throttling (for example `clumsy` with a 1500 ms
delay) shows amber, and normal use shows nothing.

## 4. Softer glass

- Opacity down a little: acrylic tint alpha `0x38` → about `0x2C` (`overlay/glass.py` `enable_acrylic`).
- Frosted white instead of pure white: tint `(250, 250, 252)` → a warm frosted white (about `(246, 244, 242)`)
  plus a 1 px inner highlight at about 35% white and a faint noise texture so it reads as frosted, not flat.
- Corner radius up: `GLASS_RADIUS = 8.0` → 14 to 16 (`overlay/window.py`), matched in `clip_to_pill`.

**Done when:** side-by-side screenshots on a light and a dark wallpaper look frosted, with text still at 4.5:1
contrast.

## 5. Soul (emotion and personality spec)

**Goal:** one editable home for *who hallflame is*, instead of personality spread across prompts.

**Shape:** `soul.md` (default bundled; a user copy in `%APPDATA%\hallflame\soul.md` wins) with front-matter:
```yaml
name: hallflame
temperament: calm, quick, a little warm
talk: silent          # silent | brief | chatty (today's HALLFLAME_TALK)
humor: light
emotions:             # how it reacts, not what it says every time
  success: quiet      # no "done!"
  error: honest, short
  user_frustrated: slow down, confirm, apologise once
boundaries: [never save or close unless asked, ask before sending/deleting/buying]
```
The body is free-form prose ("how I speak, what I care about").

**Where:** new `agent/soul.py` loads and validates it; `voice/live.py` `system_prompt(talk)` and the planner
prompt in `agent/tools.py` are built from it. Safety rules in `safety/` stay in code: the soul can't turn
them off.

**Done when:** editing `soul.md` (for example `talk: chatty`, `humor: none`) changes behaviour after a
restart with no code change, and tests cover loading, defaults and a broken file (falls back to the default).

## 6. Skills (teach it how you do things)

**Goal:** "when I say *invoice*, open the Invoices sheet in Chrome profile Work, go to the last row…".

**Today:** `agent/workflows.py` records and replays a finished task as exact steps ("save that as X"). It's
brittle (exact clicks) and can't be taught in words.

**v2**
- A skill is a small markdown file in `%APPDATA%\hallflame\skills\<name>.md`: trigger phrases, plain-language
  steps, optional recorded steps as hints, and preferences ("always use the Work profile").
- Teach by voice: "learn how I …", "next time you do X, do Y instead", or "save what you just did as a skill".
  hallflame writes the file and reads it back in one line to confirm.
- Use: the planner gets the matching skills (trigger or semantic match) in its prompt and follows them,
  adapting to the current screen instead of replaying blind clicks. Recorded workflows become a skill's hints.
- Manage: "what skills do you know", "forget the invoice skill", and right-click → **Skills…** opens the folder.

**Done when:** a skill taught by voice is used on a later run after a restart, and a corrected skill
("no, use the other profile") is updated, not duplicated.

## 7. Memory

**Goal:** remember everything you teach, what you've asked before, and anything you say to remember.

**Layers**
- **Facts** ("remember my manager is Asha", "my notes folder is D:\notes"): `memory/facts.jsonl`, each with a
  source, time and an id.
- **Conversation log:** every session's user turns, tool actions and results, summarised at session end into
  `memory/sessions/<date>.md`. Raw transcripts stay local and are never sent anywhere except to the model
  you chose.
- **Skills** (item 6) count as taught memory.
- **Recall:** at the start of each turn, the top facts and recent session summaries relevant to the request
  (keyword + embedding search through the Gemini embeddings API, with plain keyword search offline) go into
  the planner and the Live context. The model can also call `recall(query)` and `remember(text)` tools.

**Privacy and control:** stored only in `%APPDATA%\hallflame\memory`; "what do you remember about X",
"forget that" and "forget everything" work by voice; a right-click **Memory…** viewer lets you delete entries.
Password fields and approval-gated content are never stored.

**Done when:** a fact told in one session is used correctly in a later session after a restart, "forget it"
removes it, and nothing from password fields ever reaches the memory files (a test covers it).

---

## Out of scope for v2
Acting mid-sentence, the action-speed setting, full multi-monitor video and the review countdown before
sending stay on the later list.
