# Configuration

Settings live in `config.toml` (copied from `config.example.toml`; missing keys fall back to the
example's defaults). Secrets live only in `.env`. Settings changed in the app are written back to
`config.toml` with comments kept. `ALFRED_DATA_DIR` (environment variable) overrides
`general.data_dir`, for tests.

Every key in `config.example.toml` must appear in this file (CI checks it).

| Key | Default | Meaning |
| --- | --- | --- |
| `general.data_dir` | `data` | Where memory.db and media live |
| `general.timezone` | `""` | Empty = system time zone |
| `general.user_name` | `Yashwanth` | How Alfred addresses you |
| `brain.default` | `ollama` | Chat model provider: ollama, gemini, openai, groq, claude, chatgpt-plan, echo |
| `brain.fallback` | `[]` | Providers tried if the active one fails |
| `brain.kannada_policy` | `english` | Kannada with a small local model: answer in English, or `cloud` |
| `brain.history_turns` | `8` | Past turns sent with each chat request |
| `brain.openai.model` / `base_url` / `api_key_env` | `gpt-6-luna` … | OpenAI chat |
| `brain.ollama.model` / `base_url` | `qwen3:4b`, `http://localhost:11434/v1` | Local chat |
| `brain.groq.model` / `base_url` / `api_key_env` | `llama-3.3-70b-versatile` … | Groq chat |
| `brain.gemini.model` / `base_url` / `api_key_env` | `gemini-3.5-flash-lite` … | Gemini chat (typed chat with tools) |
| `brain.gemini.fallback_models` | `[gemini-3.5-flash-lite, gemini-3.5-flash]` | Tried when a Gemini model is busy (not in the example) |
| `brain.claude.enabled` / `model` / `api_key_env` | `false`, `claude-haiku-5-5` … | Claude chat (off: paid) |
| `brain.chatgpt-plan.command` | `codex` | Codex CLI with a ChatGPT plan |
| `memory.embeddings` | `false` | Legacy single-model embeddings (superseded by the semantic index) |
| `memory.embedding_model` | `intfloat/multilingual-e5-small` | Legacy embedder name |
| `memory.use_gemini_embeddings` | `true` | Use Gemini Embedding 2 for text memories |
| `memory.gemini_embedding_model` | `gemini-embedding-2` | Gemini embedding model |
| `memory.gemini_embedding_dim` | `768` | Its output size (128–3072) |
| `memory.top_k` | `8` | Memories returned per search |
| `memory.instruction_budget_tokens` | `1500` | Room for standing instructions in Live's prompt; warns at 75%, refuses new ones past it |
| `voice.mode` | `wake` | `alfred voice`: answer always, or only after "Alfred" |
| `voice.wake_words` | `alfred`, ಆಲ್ಫ್ರೆಡ್ | Words for `alfred voice` |
| `voice.stt_model` / `stt_device` / `stt_compute_type` | `large-v3-turbo`, `auto`, `auto` | Whisper for local voice |
| `voice.languages` | `[kn, en]` | Languages speech recognition allows |
| `voice.kannada_stt_model` | `BuzzASR/kannada` | Kannada recogniser; `""` = off |
| `voice.english_min_prob` | `0.6` | Below this English confidence, speech goes to the Kannada model |
| `voice.input_device` / `output_device` | `""` | Mic/speaker name or index; empty = Windows default |
| `voice.vad_aggressiveness` / `silence_ms` / `save_audio` | `2`, `600`, `true` | Local voice segmentation |
| `live.model` | `gemini-4-live` | Live model |
| `live.voice` | `Charon` | Gemini voice |
| `live.language_code` | `""` | Empty = follow the speaker |
| `live.record_events` | `true` | Live keeps the event diary |
| `live.half_duplex` | `true` | Ignore the mic while Alfred talks (laptop speakers) |
| `live.api_key_env` | `GEMINI_API_KEY` | Key name in `.env` |
| `workspace.enabled` / `folders` | `false`, `[]` | Files & programs: on, and which folders |
| `workspace.allow_edit` / `allow_run` | `false` | Allow edits / running programs |
| `workspace.ask_before_edit` / `ask_before_run` | `true` | Approval pop-up before each |
| `screen.blocked_titles` | `[api key, password]` | Window titles never shared |
| `history.change_threshold` | `0.06` | How different a settled scene must be to keep a frame |
| `history.heartbeat_s` | `600` | Keep one frame this often when nothing changes |
| `media.screen_fps` | `15` | Frames a second for screen recordings |
| `media.screen_audio` | `true` | Sound in screen recordings: your mic, plus what the laptop plays |
| `media.screen_system_audio` | `true` | Include what the laptop plays (Alfred's voice, YouTube); false = mic only |
| `media.screen_max_minutes` | `60` | A screen recording stops by itself after this long |
| `media.photos_dir` / `videos_dir` | `""` | Empty = Pictures\alfred-photos, Videos\alfred-video-recording |
| `wake.enabled` | `true` | Listen for "Alfred" while the app runs |
| `analysis.enabled` / `faces` | `true` | Scene analysis; face recognition |
| `analysis.objects` / `tags` | built-in lists | Object and activity vocabularies (not in the example) |
| `events.model` | `gemini:gemini-3.5-flash-lite` | Standalone diary judge (`ollama:<model>` to stay local) |
| `backup.keep_days` | `7` | Automatic daily snapshots kept |
| `backup.max_total_gb` | `5` | Size cap for automatic snapshots |
| `backup.max_free_fraction` | `0.10` | Never more than this share of free disk |
| `interface.port` | `8794` | Port of the local hand-controlled board (barehands) |
| `interface.ref` | `eb23bed` | barehands commit downloaded on first use; empty = latest |
| `interface.max_faces` | `150000` | Online model search skips models with more faces than this |
| `interface.max_download_mb` | `120` | Online model downloads bigger than this are refused |
| `interface.generate_model` | `gemini-3.5-flash-lite` | Gemini model that writes the Blender script for "make me a ..." |
| `interface.blender_path` | empty | Blender to run; empty = find it (Store app, normal install, PATH) |
| `interface.props_dir` | empty | Folder of your 3D props and pictures; empty = Pictures\alfred-props |
| `plans.<provider>.tier` / `monthly_budget_usd` | `free` (gemini) | Usage tab plan and budget (not in the example) |
| `pricing.<model>.*` | built-in table | Price overrides, USD per 1M tokens (not in the example) |
| `tts.english` / `kokoro_model` / `kokoro_voices` / `kokoro_voice` | `kokoro` … | English voice for local voice |
| `tts.kannada` / `kannada_speaker` | `indic-parler`, `Suresh` | Kannada voice for local voice |
| `vision.camera_index` / `fps` / `width` / `height` | `0`, `2`, `1280`, `720` | Webcam |
| `vision.keyframe_threshold` / `max_gap_s` / `image_format` | `0.08`, `30`, `avif` | `alfred capture` keyframes |
| `vision.caption_model` | `qwen3-vl:4b-instruct` | `alfred caption` model (Ollama) |
