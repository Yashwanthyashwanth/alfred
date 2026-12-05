# Local voice and text chat

Alfred can also run without Gemini Live: `alfred voice` is a fully local voice loop and `alfred chat`
is text only.

- **Speech to text:** faster-whisper `large-v3-turbo` on the GPU (cuBLAS/cuDNN come from the CUDA
  PyTorch build). Phrases where English confidence is below `voice.english_min_prob` go to
  `BuzzASR/kannada`, a Kannada-trained Whisper run through transformers.
- **Text to speech:** Kokoro (`bm_george`) for English on the CPU; Indic Parler-TTS (`Suresh`) for
  Kannada on the GPU (gated model: accept its terms on Hugging Face and run `alfred hf-login`).
- **Brains:** `brain.default` picks the chat model (Ollama `qwen3:4b`, Gemini `gemini-3.5-flash-lite`,
  OpenAI, Groq, Claude, Codex). Say "use gemini" / "use the local brain" to switch. In the app, typed
  chat with the Gemini brain gets tools (memory, files, photos, display, facts) and falls back to
  other Gemini models when one is overloaded.
- **Camera keyframes:** `alfred voice --camera`, `alfred capture`, `alfred caption` (Qwen3-VL in Ollama).

Settings: `[brain.*]`, `[voice]`, `[tts]`.
