# hallflame v2 milestone (built, except the conversation log)

Nine work items. Each one has the goal, the behaviour, where it lives in the code, and how we'll know it's done.
Order: **UI feedback first** (1 → 4, they share the flame and the glass), then **Soul → Skills → Memory** (each
builds on the one before), then **Research → Reminders** (both lean on Memory). Items 7–9 together make
hallflame a *proactive* assistant; see [Integration](#integration-the-proactive-assistant).

| # | Item | Area | Source |
|---|------|------|--------|
| 1 | ✅ Alive notch: ripples / heat wave while it hears you (built) | UI | Roy + user feedback |
| 2 | ✅ Acknowledgement glow: outline on command, red on error (built) | UI | user feedback |
| 3 | ✅ Network indicator: bad connection / slow network (built) | UI + voice | Roy |
| 4 | ✅ Softer glass: less opacity, frosted white, 16 px corners (built) | UI | Roy |
| 5 | ✅ Soul: emotion and personality spec (built) | brain | Roy |
| 6 | ✅ Skills: teach hallflame how to do a task (built) | brain | Roy |
| 7 | ✅ Memory: preferences, past task history, what you teach (built; conversations aren't kept) | brain | Roy |
| 8 | ✅ Reminders and proactive notifications (built) | brain + UI | Roy |
| 9 | ✅ Live information and research through the browser (built) | brain + actions | Roy |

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
- Corner radius up: **done, 16 px.** Windows' own blur is fixed at 8 px corners, so hallflame now draws its own
  frosted glass: a background thread copies the small screen area behind the pill about 8 times a second
  (~1 ms CPU each), blurs it, and paints it inside a properly rounded pill with a warm white veil. This uses
  `WDA_EXCLUDEFROMCAPTURE`, so the pill is **left out of screenshots, screen recordings and screen sharing**
  (it stays visible on your screen); that's also what keeps it out of hallflame's own screen feed. On
  Windows versions without that flag it falls back to Windows' acrylic blur with 8 px corners.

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

## 7. Memory (preferences and past task history) ✅ built

> **As built** (`agent/memory.py`, `overlay/memory.py`): facts, preferences (`preferences.jsonl`) and task history,
> the tools `remember` / `recall` / `forget_memory`, and right-click → **Memory…**. Different from the plan below:
> - **The conversation log isn't built.** It would write down everything the microphone picks up, so it needs its own
>   on/off choice first.
> - No embeddings: facts and preferences go into the prompts directly, and `recall` is a keyword search that shows the
>   model what there is when nothing matches (this also covers Hinglish).
> - Learned preferences: only the Chrome profile (picked three times in a row → asked once).
> - Instant commands in the history: opening apps, pages and Chrome, and closing windows. Not every click or key.
> - Tasks that typed a password, needed your OK or name a private app are kept as "(something private)".

**Goal:** remember everything you teach, what you've asked before, how you like things done, and anything you
say to remember, so context carries across sessions and support gets personal.

**Layers**
- **Facts** ("remember my manager is Asha", "my notes folder is D:\notes"): `memory/facts.jsonl`, each with a
  source, time and an id.
- **Preferences:** explicit ("always use the Work Chrome profile", "I prefer Google Docs over Word") and
  learned, when the same choice comes up three or more times. Learned ones are confirmed once by voice
  before they're saved. Stored in `memory/preferences.json` and applied by the planner before it asks you.
- **Task history:** every task hallflame ran, with the request, the app, the steps taken, the outcome
  (done / failed / cancelled), the time taken and any correction you gave. Stored in
  `memory/tasks.jsonl`. It powers "do what you did yesterday for the report", avoids repeating a step that
  failed last time, and feeds Skills (item 6) and Reminders (item 8).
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
removes it, a stated preference changes the planner's choice without being asked again, "what did I ask you to
do yesterday" is answered from task history, and nothing from password fields ever reaches the memory files (a
test covers it).

## 8. Reminders and proactive notifications ✅ built

> **As built** (`agent/reminders.py`, `overlay/card.py`), different from the plan below:
> - Deadlines come only from what you tell it. No calendar or to-do sources yet.
> - The app trigger checks the open windows from the one-second scheduler instead of a window hook.
> - No Windows toast: the card is the only sign on screen.
> - Suggestions come from the task history only (the same task on the same weekday in three weeks), at most 3 a day.
> - Reminders keep working when the voice connection doesn't (a rejected key, no network).

**Goal:** hallflame keeps an eye on your tasks and deadlines and speaks up on its own, at the right moment,
without being asked each time.

**Behaviour**
- *Explicit reminders:* "remind me at 5 to call the bank", "every Monday at 9 open the sales sheet",
  "remind me when I open Excel to update the totals". Time-, repeat- and app-triggered.
- *Deadlines:* tasks and due dates from what you tell it ("the report is due Friday") and, opt-in only, from
  sources you connect later (Outlook / Google Calendar, a to-do file). It warns ahead (for example a day
  before and an hour before).
- *Proactive, context-aware nudges* (opt-in, rate-limited to at most a few a day): built from Memory (item 7),
  such as "you usually send the timesheet on Friday afternoons; want me to open it?" or "the download you
  asked about finished". A nudge always *asks*; it never acts on its own. Anything that sends, deletes or
  buys still goes through the approval gate.
- *How it shows up:* the flame glows and a small card appears under the pill with the reminder and
  **Do it / Snooze / Dismiss**, plus a Windows toast if the pill is hidden. It speaks only if you set
  `talk` to brief or chatty, or the reminder is marked urgent. It's quiet during full-screen apps, games
  and presentations, and when Focus Assist / Do Not Disturb is on.
- *Manage by voice:* "what are my reminders", "snooze that an hour", "stop reminding me about X".

**Where:** new `agent/reminders.py` (store in `%APPDATA%\hallflame\reminders.json`, scheduler on the asyncio
loop, app-open trigger from the foreground-window hook), voice tools `set_reminder / list_reminders /
cancel_reminder`, and a notification card in `overlay/`. A reminder that fires while hallflame is closed is
shown at the next start ("missed while you were away"); a background service is out of scope for v2.

**Done when:** a timed reminder fires within 5 s of its time after a restart in between, an app-triggered one
fires when the app opens, snooze and dismiss work by voice and by click, proactive nudges are off by
default and capped when on, and nothing fires during a full-screen app.

## 9. Live information and research through the browser ✅ built

> **As built** (`agent/research.py`, `perception/page.py`), different from the plan below:
> - The research brain can only search, open a link it was shown, and finish. It can't click, type or invent an address,
>   so there is nothing to approve: forms, purchases and sign-ins aren't possible while researching.
> - The code checks that every cited page was really read and that the numbers in the answer are on those pages.
> - Every page opens in a new tab and stays open.
> - Answers go to a card with links (and are spoken). No table card.
> - No text-only fast path.
> - Checked on real pages: exchange rate 8 s, museum hours 14 s, a phone price 18 s, an address 11 s, the newest Python
>   version 15 s, and a comparison of two shops 24 s.

**Goal:** answer questions that need current facts (opening hours, prices, store locations, availability,
news, exchange rates) and do multi-step research, using the real browser so you can watch it.

**Behaviour**
- *Quick lookups:* "what time does the nearest electronics store close today?" → search, open the best source, read the
  answer back in one line and leave the page open.
- *Research tasks:* "find the three cheapest 27-inch 4K monitors in stock near me" or "compare plans on these
  two sites". A research loop runs search → open results → extract → cross-check two sources →
  summarise, with a visible plan and progress in the pill. Results go into a short table card or a
  Notepad / Docs note if you ask.
- *Sources always shown:* every answer names where it came from; conflicting sources are reported, not hidden.
  Each answer says how current it is (the "as of" time).
- *Uses your Chrome* (`executor/chrome.py`) in a separate tab, never closing your tabs. Logged-in pages are
  read only when the request needs them. Forms, purchases and sign-ins stop for approval (existing gate).
- *Fast path:* a text-only fetch for simple pages when you don't need to watch, if it's allowed in settings.

**Where:** new `agent/research.py` (research loop + citation tracking) on top of the planner; page text already
comes from Chromium UIA (`perception/uia.py`). Voice tool `research(question, depth=quick|deep)`.

**Done when:** five benchmark questions with known current answers (hours, price, address, rate, a news fact)
are answered correctly with a source each, a deep research run finishes in under 2 minutes with at least 2
sources per claim, and no purchase or form submit happens without approval.

---

## Integration: the proactive assistant

Memory, Research and Reminders are one loop, not three features:

```
 you / your screen ─▶ Memory (preferences, task history, facts) ─▶ Reminders & nudges ─▶ you decide
         ▲                         ▲                                     │
         └──── Research (live web) ┴──────── results saved as history ◀──┘
```

- **Memory → Reminders:** deadlines and habits in memory are what reminders and nudges are built from.
- **Research → Memory:** what it found (with sources and dates) is saved, so a follow-up ("is it still that
  price?") re-checks instead of starting over, and stale facts are refreshed, not trusted.
- **Reminders → Research:** a reminder can carry a task ("at 6, check if the order shipped"), run when you
  accept it.
- **Soul (item 5)** decides tone and how chatty nudges are; **Skills (item 6)** say *how* to do a task a
  reminder offers.
- **Guardrails stay in code:** proactive never means autonomous for risky actions. Sending, deleting, buying
  and anything with a password always ask, whatever memory or a skill says. Everything is stored locally, and
  you can view and delete it.

---

## Out of scope for v2
Acting mid-sentence, the action-speed setting, full multi-monitor video and the review countdown before
sending stay on the later list.
