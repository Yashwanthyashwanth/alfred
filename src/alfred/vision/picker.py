"""Look-and-reason picture search, the way a person would do it.

1. The local image index narrows everything Alfred may see to the ~24 most likely pictures.
2. Those are laid out as one numbered contact sheet (like a folder in thumbnail view).
3. One Gemini Flash-Lite call looks at the sheet, with the request and any relevant facts, and
   says which number(s) match and how sure it is ("older man next to Yashwanth: likely father").

One small vision call per search. If it isn't sure, the caller shows the top 4 and says so.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

import numpy as np

CELL = 240
COLS = 6

PICK_PROMPT = """You are helping {user} find a picture on their laptop. Request: "{query}".
{facts}The contact sheet shows numbered thumbnails (number in the top-left corner). {user} is the \
laptop's owner and appears in many of them. Reason from what you see (people, ages, poses, objects, \
place). Never decide who a private person is from looks alone: a personal name (friend, relative) only \
matches a picture its facts or labels point to. If the request names such a person and nothing confirms \
which picture, set unknown_person to that name. Return JSON: {{"best": [numbers, best first, at most 4], \
"confident": true/false, "unknown_person": "" or name, "reason": "one short sentence"}}. \
confident=true only if one picture clearly matches."""

SCHEMA = {"type": "object", "properties": {
    "best": {"type": "array", "items": {"type": "integer"}},
    "confident": {"type": "boolean"},
    "unknown_person": {"type": "string"},
    "reason": {"type": "string"}}, "required": ["best", "confident", "reason"]}


def contact_sheet(paths: list[Path]) -> bytes:
    """Numbered grid of thumbnails as one JPEG."""
    import cv2

    from .history import load_frame
    rows = (len(paths) + COLS - 1) // COLS
    sheet = np.full((rows * CELL, COLS * CELL, 3), 20, np.uint8)
    for i, p in enumerate(paths):
        try:
            img = load_frame(p)
        except Exception:
            continue
        h, w = img.shape[:2]
        s = (CELL - 8) / max(h, w)
        img = cv2.resize(img, (int(w * s), int(h * s)), interpolation=cv2.INTER_AREA)
        r, c = divmod(i, COLS)
        y = r * CELL + (CELL - img.shape[0]) // 2
        x = c * CELL + (CELL - img.shape[1]) // 2
        sheet[y:y + img.shape[0], x:x + img.shape[1]] = img
        cv2.rectangle(sheet, (c * CELL + 4, r * CELL + 4), (c * CELL + 48, r * CELL + 36), (0, 0, 0), -1)
        cv2.putText(sheet, str(i + 1), (c * CELL + 8, r * CELL + 30), cv2.FONT_HERSHEY_SIMPLEX, 0.9,
                    (255, 255, 255), 2)
    return cv2.imencode(".jpg", sheet, [cv2.IMWRITE_JPEG_QUALITY, 85])[1].tobytes()


class Picker:
    def __init__(self, index, facts=None, usage=None, model: str = "gemini-3.5-flash-lite",
                 user: str = "Yashwanth"):
        self.index = index
        self.facts = facts
        self.usage = usage
        self.model = model
        self.user = user
        self._client = None

    def _gemini(self):
        if self._client is None:
            from google import genai
            self._client = genai.Client(api_key=os.environ["GEMINI_API_KEY"],
                                        http_options={"timeout": 30_000, "retry_options": {"attempts": 1}})
        return self._client

    def pick(self, query: str, folder: str | None = None, n_candidates: int = 24,
             exclude: set[str] | None = None) -> dict:
        """{'chosen': [Path], 'confident': bool, 'reason': str}; `exclude` = paths already shown."""
        if folder:
            self.index.update(limit=500, only=Path(folder))
        cands = self.index.search(query, k=n_candidates + len(exclude or ()), within=Path(folder) if folder else None)
        cands = [c for c in cands if c["path"] not in (exclude or set())][:n_candidates]
        if not cands:
            return {"chosen": [], "confident": False, "reason": "no pictures in the folders I can see"}
        paths = [Path(c["path"]) for c in cands]
        if ImageIndexLike.confident(cands):           # labelled / named face: no need to look
            return {"chosen": paths[:1], "confident": True, "reason": cands[0]["why"]}
        facts = ""
        if self.facts is not None:
            rel = self.facts.matching(query, limit=5)
            if rel:
                facts = "Known facts: " + " ".join(f["text"] for f in rel) + "\n"
        from google.genai import types
        t0 = time.perf_counter()
        r = self._gemini().models.generate_content(
            model=self.model,
            contents=[types.Part.from_bytes(data=contact_sheet(paths), mime_type="image/jpeg"),
                      PICK_PROMPT.format(user=self.user, query=query, facts=facts)],
            config=types.GenerateContentConfig(response_mime_type="application/json",
                                               response_json_schema=SCHEMA, temperature=0.1))
        out = json.loads(r.text)
        if self.usage is not None:
            from ..usage import tokens_from_gemini
            self.usage.record("gemini", self.model, "image_pick", tokens_from_gemini(r.usage_metadata),
                              duration_ms=(time.perf_counter() - t0) * 1000, request=query,
                              response=json.dumps(out)[:500])
        who = (out.get("unknown_person") or "").strip()
        if who:   # e.g. "Chetan" with no face or label to go on: say so, don't show a lookalike
            return {"chosen": [], "confident": False,
                    "reason": f"I don't know what {who} looks like yet. Show me {who} on camera to introduce them, "
                              "or tell me which picture it is"}
        best = [paths[i - 1] for i in out.get("best", []) if 1 <= i <= len(paths)]
        if not best:
            best = paths[:4]
        return {"chosen": best[:4], "confident": bool(out.get("confident")) and len(best) >= 1,
                "reason": out.get("reason", "")}


class ImageIndexLike:
    @staticmethod
    def confident(results: list[dict]) -> bool:
        from .image_index import ImageIndex
        return ImageIndex.confident(results)
