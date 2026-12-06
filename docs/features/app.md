# The Alfred app

`alfred` opens a desktop window (NiceGUI in a native pywebview window; `alfred app --browser` serves
it on http://127.0.0.1:8765 instead).

| Card / tab | What it's for |
| --- | --- |
| Camera | Live preview, mirror, **Take photo**, **Record video**, camera-history stats |
| Event diary | Timeline of recorded moments; a standalone watcher when Live is off |
| What Alfred notices | Scene analysis on/off, face recognition on/off, people list (name, merge, forget) |
| Facts & corrections | Facts and standing instructions Alfred must follow (with the instruction budget meter); memory index per embedding model (re-embed, delete) |
| Screen handover | Share a window or the screen; let Alfred control mouse and keyboard |
| Files & programs | Shared folders and permissions; approval pop-ups for edits and commands |
| Laptop | CPU, RAM, GPU, VRAM, temperature, battery, Alfred and Ollama memory |
| Network & model latency | Pings, voice and chat reply times, speed test |
| Talk tab | Live voice controls, transcript (copy buttons), typed chat, wake word, start at login |
| Models tab | Model per activity, saved to `config.toml` |
| Usage & cost tab | Plan, burn, projection and budget per provider; latest model calls |

Every action available by voice also has a control here, and vice versa where it makes sense.
Settings changed in the app are written to `config.toml` (comments preserved).
