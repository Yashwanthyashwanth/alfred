# 0001: Gemini Live for voice, local models for everything else

Date: 2026-12-05 · Status: accepted

Context: the local pipeline (Whisper + Qwen3 4B + Kokoro) was too slow on 16 GB RAM / 8 GB VRAM and
Whisper barely understood Kannada. Yashwanth asked for Gemini for speech and video "just for the POC".

Decision: Gemini Live (`gemini-4-live`, free tier) handles listening, thinking and speaking in one
stream, with camera/screen frames. Wake word, scene analysis, faces, history and memory indexing stay
local so they cost no quota and work offline.

Consequences: audio/frames go to Google during Live; free-tier data may train Google's models
(accepted). No daily cap on Live; 65K tokens/min. `alfred voice` remains as a fully local fallback.
