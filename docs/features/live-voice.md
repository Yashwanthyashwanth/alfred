# Live voice

Talk to Alfred in real time (English or Kannada); it answers in its own voice, sees through the
webcam or a shared screen, and uses tools while you talk. Powered by the Gemini Live API.

| Action | Voice | App |
| --- | --- | --- |
| Start | "Alfred" (wake word) | Talk tab → **Start Live voice** |
| Stop | "That's all", "go to sleep", "stop yourself" | **Stop Live voice** |
| Camera off / on (only when you ask: the live model's unprompted or contradictory on/off pairs are ignored) | "Turn off the camera" / "camera on" | Camera card → **On** switch (the only camera control) |
| Mute mic | — | **Mute mic** |
| Interrupt Alfred | Just speak (with headphones) | **Headphones on** switch |
| Type instead | — | Message box (goes to Live while it runs) |

What it can do in a session: search memory, save facts and corrections, record diary events, name
people it sees, take photos and videos, show things in the display window, work with shared folders,
control a shared screen, change volume and brightness. Each action is logged as a memory.

How it works: mic audio (16 kHz PCM) and one frame per second go up a WebSocket; 24 kHz audio comes
back. Alfred only speaks when spoken to: a reply more than 15 s after you last spoke, with no tool call in
between (music or TV through the speakers), is not played; an answer after a slow tool call still plays. If it claims it noted or saved something without saving it, it is made to save it silently ([memory](memory.md)). Context-window compression and session resumption keep long sessions alive; dropped
connections reconnect (gives up after 5 quick failures). On laptop speakers the mic is ignored while
Alfred talks (`live.half_duplex`). A wake-word session closes after 30 s of quiet and saves a
one-line summary of the conversation.

Settings: `[live]` in [configuration](../configuration.md). Limits: free tier; 65,000 tokens/minute
for `gemini-4-live`. Privacy: audio and frames go to Google; free-tier data may be used to improve
Google's products ([privacy](../privacy.md)).

Manual check: start by wake word, ask "where is my passport?", interrupt with headphones on, say
"go to sleep".
