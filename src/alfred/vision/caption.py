"""Structured captions for keyframes with a local vision model in Ollama (Qwen3-VL 4B).

Each frame gets a one-line caption plus fixed slots (clothing, drink, holding, ...), which
become observation rows. Slots are what answer "what was I wearing 5 days ago"; a free
caption alone can't. Runs in batches (`alfred caption`) so it never competes with a live
conversation for the GPU.
"""

from __future__ import annotations

import base64
import json
from pathlib import Path

import httpx

SLOTS = ["clothing.top", "clothing.bottom", "clothing.accessories", "holding", "drink",
         "location", "activity"]

SCHEMA = {
    "type": "object",
    "properties": {
        "caption": {"type": "string"},
        "person_present": {"type": "boolean"},
        **{s.replace(".", "_"): {"type": "string"} for s in SLOTS},
    },
    "required": ["caption", "person_present", *[s.replace(".", "_") for s in SLOTS]],
}

PROMPT = """This is a frame from the owner's laptop webcam. Describe it for a memory log.
Return JSON with:
- caption: one factual sentence about the person and scene
- person_present: is a person visible
- clothing_top, clothing_bottom, clothing_accessories: colour + garment, e.g. "navy hoodie over white t-shirt"
- holding: object in hand
- drink: drink visible near the person (e.g. "coffee mug", "glass of water")
- location: kind of place, e.g. "desk in bedroom"
- activity: what the person is doing
Use "none" for anything not visible. Do not guess."""


def _image_b64(path: Path) -> str:
    data = path.read_bytes()
    if path.suffix.lower() == ".avif":
        # Ollama's image decoder may not take AVIF; send JPEG instead
        import io

        from PIL import Image
        buf = io.BytesIO()
        Image.open(path).convert("RGB").save(buf, "JPEG", quality=90)
        data = buf.getvalue()
    return base64.b64encode(data).decode()


class OllamaCaptioner:
    def __init__(self, model: str = "qwen3-vl:4b-instruct", host: str = "http://localhost:11434"):
        self.model = model
        self.host = host.rsplit("/v1", 1)[0]

    def caption(self, image_path: Path) -> dict:
        r = httpx.post(f"{self.host}/api/chat", timeout=120, json={
            "model": self.model,
            "stream": False,
            "format": SCHEMA,
            "options": {"temperature": 0},
            "messages": [{"role": "user", "content": PROMPT, "images": [_image_b64(image_path)]}],
        })
        r.raise_for_status()
        return json.loads(r.json()["message"]["content"])


def caption_pending(store, data_dir: Path, captioner: OllamaCaptioner, limit: int = 50,
                    log=print) -> int:
    done = 0
    for row in store.uncaptioned_frames(limit):
        path = Path(row["image_ref"])
        path = path if path.is_absolute() else Path(data_dir) / path
        if not path.exists():
            store.set_caption(row["id"], "(image missing)", None)
            continue
        try:
            out = captioner.caption(path)
        except Exception as e:
            log(f"  frame {row['id']}: {e}")
            break
        obs = {s: out.get(s.replace(".", "_"), "") for s in SLOTS}
        store.set_caption(row["id"], out.get("caption", ""), out.get("person_present"), obs)
        log(f"  frame {row['id']}: {out.get('caption', '')}")
        done += 1
    return done
