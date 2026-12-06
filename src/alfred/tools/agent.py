"""Typed chat with tools: Gemini (text) + memory search + file/program tools.

Used by the app when you type to Alfred while Live voice is off and the chat brain is Gemini.
Loops until the model stops calling tools (max 12 steps), logging each model call.
"""

from __future__ import annotations

import os
import time

from ..assistant import PERSONA
from ..memory import format_evidence
from ..usage import tokens_from_gemini
from .workspace import TOOL_PROMPT, TOOLS, call_tool

MAX_STEPS = 12


def _declarations(types):
    decls = [types.FunctionDeclaration(
        name="memory_search",
        description="Search Alfred's long-term memory of past conversations and camera events.",
        parameters=types.Schema(type="OBJECT", properties={
            "query": types.Schema(type="STRING", description="what to look for")},
            required=["query"]))]
    from ..display.client import DISPLAY_TOOLS
    from ..interface.board import INTERFACE_TOOLS
    from ..memory.facts import FACT_TOOLS
    from ..vision.control import MEDIA_TOOLS
    for name, desc, props, req in TOOLS + MEDIA_TOOLS + DISPLAY_TOOLS + INTERFACE_TOOLS + FACT_TOOLS:
        decls.append(types.FunctionDeclaration(
            name=name, description=desc,
            parameters=types.Schema(type="OBJECT", properties={
                k: types.Schema(type=typ, description=d) for k, (typ, d) in props.items()},
                required=req)))
    return [types.Tool(function_declarations=decls)]


class ToolChat:
    def __init__(self, alfred, workspace, on_tool=lambda text: None, media=None, display=None,
                 facts=None, board=None):
        from google import genai
        self.alfred = alfred
        self.workspace = workspace
        self.on_tool = on_tool
        self.media = media
        self.display = display
        self.board = board
        self.facts = facts
        cfg = alfred.cfg
        self.model = cfg.get("brain.gemini.model", "gemini-3.5-flash-lite")
        # tried in order when a model is overloaded (503) or rate-limited (429)
        self.fallbacks = list(cfg.get("brain.gemini.fallback_models",
                                      ["gemini-3.5-flash-lite", "gemini-3.5-flash"]))
        key = os.environ.get(cfg.get("brain.gemini.api_key_env", "GEMINI_API_KEY"))
        if not key:
            raise RuntimeError("set GEMINI_API_KEY in .env")
        self.client = genai.Client(api_key=key, http_options={"timeout": 25_000, "retry_options": {"attempts": 1}})
        self._busy_until: dict[str, float] = {}   # model -> skip it until this time
        self.history = []   # google.genai Content objects

    async def _generate(self, config):
        from google.genai import errors
        last = None
        order = [self.model] + [m for m in self.fallbacks if m != self.model]
        ready = [m for m in order if self._busy_until.get(m, 0) < time.time()] or order
        for model in ready:
            try:
                r = await self.client.aio.models.generate_content(
                    model=model, contents=self.history[-40:], config=config)
                return r, model
            except (errors.ServerError, errors.ClientError) as e:
                if getattr(e, "code", None) not in (429, 500, 503, 504):
                    raise
                last = e
                self._busy_until[model] = time.time() + 600   # leave it alone for 10 minutes
                self.alfred.usage.record("gemini", model, "chat_tools", status=f"error {e.code}",
                                         request="(overloaded, trying next model)")
        raise RuntimeError(f"all Gemini models are busy right now: {last}")

    def _relevant_facts(self, text: str) -> str:
        """Saved facts related to this message (by meaning), instead of a fixed list of recent ones."""
        if not self.facts:
            return ""
        try:
            hits = [f for f in self.facts.matching(text, 3) if f["kind"] != "instruction"]
        except Exception:
            return ""
        return ("\n\nRELEVANT SAVED FACTS (true; override anything else):\n" + "\n".join(f"- {f['text']}" for f in hits)) if hits else ""

    async def ask(self, text: str) -> str:
        from google.genai import types
        user = self.alfred.cfg.get("general.user_name", "sir")
        system = (PERSONA.format(user=user, now=time.strftime("%A %d %B %Y, %H:%M"))
                  .replace("Replies are spoken aloud, so keep them short (one to three sentences), "
                           "with no markdown, lists or emoji.", "Replies are shown as text; be concise.")
                  + TOOL_PROMPT.format(user=user)
                  + (self.facts.prompt_block(user) if self.facts else "")
                  + self._relevant_facts(text)
                  + __import__("alfred.display.client", fromlist=["DISPLAY_PROMPT"]).DISPLAY_PROMPT.format(user=user))
        config = types.GenerateContentConfig(system_instruction=system, tools=_declarations(types),
                                             temperature=0.3)
        self.alfred.log(text, "me")
        self.history.append(types.Content(role="user", parts=[types.Part(text=text)]))
        reply = ""
        for _ in range(MAX_STEPS):
            t0 = time.perf_counter()
            r, model = await self._generate(config)
            self.alfred.usage.record("gemini", model, "chat_tools",
                                     tokens_from_gemini(r.usage_metadata),
                                     duration_ms=(time.perf_counter() - t0) * 1000,
                                     request=text, response=(r.text or "")[:500] if not r.function_calls else
                                     "tools: " + ", ".join(fc.name for fc in r.function_calls))
            content = r.candidates[0].content if r.candidates else None
            if content is None:
                break
            self.history.append(content)
            calls = r.function_calls or []
            if not calls:
                reply = (r.text or "").strip()
                break
            parts = []
            for fc in calls:
                args = dict(fc.args or {})
                self.on_tool(f"{fc.name} {args.get('path') or args.get('command') or args.get('query') or ''}")
                from ..display.client import DISPLAY_TOOL_NAMES, call_display_tool
                from ..interface.board import INTERFACE_TOOL_NAMES, call_interface_tool
                from ..memory.facts import FACT_TOOL_NAMES
                from ..vision.control import MEDIA_TOOL_NAMES
                if fc.name in FACT_TOOL_NAMES and self.facts is not None:
                    if fc.name == "remember_fact":
                        self.facts.add(str(args.get("fact", "")), str(args.get("kind", "fact")) or "fact")
                        result = "saved"
                    else:
                        result = f"forgot {self.facts.forget(str(args.get('contains', '')))}"
                elif fc.name in INTERFACE_TOOL_NAMES:
                    import asyncio as _a
                    result = await _a.to_thread(call_interface_tool, self.board, fc.name, args)
                elif fc.name in DISPLAY_TOOL_NAMES:
                    import asyncio as _a
                    result = await _a.to_thread(call_display_tool, self.display, fc.name, args)
                elif fc.name in MEDIA_TOOL_NAMES:
                    import asyncio as _a
                    result = (await _a.to_thread(getattr(self.media, fc.name), **args)
                              if self.media else "The camera isn't available.")
                elif fc.name == "memory_search":
                    evs = self.alfred.retriever.search(args.get("query", ""), top_k=8)
                    result = format_evidence(evs) or "No matching memories."
                else:
                    result = await call_tool(self.workspace, fc.name, args)
                if fc.name not in ("memory_search", "list_folder", "read_file", "search_files",
                                   "display_scroll", "media_control"):
                    brief = ", ".join(f"{k}={str(v)[:60]}" for k, v in args.items())
                    self.alfred.store.add_action(fc.name, f"{fc.name}({brief}) -> {str(result)[:240]} | asked: {text[:160]}")
                parts.append(types.Part.from_function_response(name=fc.name,
                                                               response={"result": result}))
            self.history.append(types.Content(role="user", parts=parts))
        else:
            reply = reply or "I stopped after many steps; tell me if I should continue."
        if reply:
            self.alfred.log(reply, "alfred")
        return reply
