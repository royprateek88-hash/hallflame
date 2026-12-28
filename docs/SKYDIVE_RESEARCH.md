# Skydive research → what hallflame does about it

Researched 2026-12-19. Skydive is OpenAI's voice/text agent in the ChatGPT desktop app that operates your computer in real time (Mac on 2026-12-14; OpenAI's update note says Windows on 2026-12-18). Claims below come from the sources listed at the end; anything marked *unverified* comes from secondary coverage only.

## How Skydive works

| Topic | What the sources say | hallflame |
|---|---|---|
| Model | A single realtime model (GPT‑6 family / GPT‑6.1 Terra) that streams audio and video and acts. No separate action model is documented. | Gemini Live is the single realtime model. The planner is only for long or complex tasks. |
| Seeing | A **live video feed of the desktop**, continuously, including while it acts. Use of the accessibility tree is not confirmed. | **Screen feed**: active-window frames about once a second and after each action, sent only when the screen changed, plus a numbered list of clickable elements (from UI Automation) so clicks are exact. |
| Hearing | Audio goes straight into the model, with no separate speech-to-text step. | Same: Gemini Live native audio. |
| Speed | Starts the first step **while you're still talking**. OpenAI rebuilt the client and inference for speed. "Fastest" mode reaches about 300 clicks a minute. OSWorld: about 2 minutes per task versus 11 before. | Instant commands straight from the voice model; non-blocking tasks; planner batching. Direct path tested at about 5.7 s for "type X in Name, click Save". |
| Acting | Its **own cursor**; action speed Deliberate / Balanced / Fast; no app integrations. | The real cursor glides (smoothstep, 240 Hz), as hallflame's shard, with a click ripple. |
| Talking | Mostly **silent**: replies as on-screen text bubbles, arrows and highlights. | Silent by default. Text only for approvals, questions and errors. |
| On screen | A small orb (Listening / Working) at **top-center**, draggable. Annotations: circles, arrows, text. **No glow or sounds documented.** | Flame orb at top-center, draggable. Guide-mode highlights and arrows. The edge glow is hallflame's own addition. |
| You win | Moving the mouse **pauses** it, and it may resume when you stop. **Esc twice within 1 s** stops it. | Same: pause, then resume after 1.5 s of stillness. Esc twice within 1 s cancels; Esc once hushes its voice. |
| Safety | Pauses for review before sending or permanently deleting. Two-tier realtime safety classifiers. | Approval for send, delete, buy, passwords and shells. Hard rules: no save or close unless asked. |
| Limits | Foreground only. Fails on slow apps, overreach, and ignoring what's on screen. | The intent rules target overreach. |

## Gaps to work on next
1. Start acting **mid-sentence**. Gemini Live's voice-activity detection waits for end of turn; try lower `end_of_speech_sensitivity` and the proactive features.
2. Action-speed setting (Deliberate / Balanced / Fast) that maps to glide time and typing method.
3. Full-desktop video (all monitors) when the request spans windows.
4. Review countdown (a few seconds, any key cancels) instead of an Allow/Deny prompt for sending.

## Sources
- OpenAI announcement: https://openai.com/index/meet-skydive/
- Help article: https://help.openai.com/en/articles/20001745-using-skydive-on-mac-and-windows
- System card appendix: https://deploymentsafety.openai.com/gpt-6-1-terra/skydive
- MacStories: https://www.macstories.net/stories/openais-skydive-redefines-computer-use-again/
- TechCrunch: https://techcrunch.com/2026/12/14/openais-skydive-offers-high-speed-voice-controlled-computer-use/
- PCWorld: https://www.pcworld.com/article/3313128
- AY Automate hands-on: https://ayautomate.com/blog/openai-skydive
- Architecture analysis (secondary): https://agentconn.com/blog/openai-skydive-agent-architecture
