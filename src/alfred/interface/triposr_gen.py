"""Turn a picture into a 3D model on your GPU with TripoSR (MIT licence; Stability AI and Tripo AI).

One picture in (a file you name, or a snapshot from the camera), one `.glb` out in `<props>/generated/<name>/`. It runs
in its own process (`triposr_run.py`) so the GPU memory comes back when it is done, and Alfred's face and object
tracking is paused meanwhile. Quality: a good-looking single object with vertex colours (a mug, a toy, a shoe); it is
one solid mesh, so it cannot be pulled apart with "explode" (the Blender models can). Measured on the RTX 5050: peak
2.5 GB of GPU memory, about 15 s once the model is loaded (10 s to load).

TripoSR's code (small) and weights (1.6 GB) are downloaded once into `interface\\` (git-ignored) and never copied into
Alfred's own code. Its `torchmcubes` needs a compiler on Windows, so a stand-in built on scikit-image is used.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

REPO_URL = "https://github.com/VAST-AI-Research/TripoSR"
REF = "107cefd"
WEIGHTS_REPO = "stabilityai/TripoSR"
WEIGHT_FILES = ("config.yaml", "model.ckpt")
TIMEOUT_S = 600
MIN_CKPT_BYTES = 1_000_000_000

SHIM = '''"""Stand-in for torchmcubes (no Windows wheel): the same function on top of scikit-image."""
import numpy as np
import torch
from skimage import measure


def marching_cubes(vol, thresh):
    verts, faces, _normals, _values = measure.marching_cubes(vol.detach().cpu().numpy(), level=float(thresh))
    # torchmcubes returns the axes as (z, y, x) and TripoSR flips them to (x, y, z) itself; scikit-image gives (x, y, z)
    # already, so hand it over reversed (without this every model came out mirrored, with x and z swapped)
    return torch.from_numpy(np.ascontiguousarray(verts[:, ::-1])).float(), torch.from_numpy(faces.astype(np.int64))
'''


def slug(text: str) -> str:
    import re
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40] or "model"


class PhotoTo3D:
    def __init__(self, root: Path, props_dir: Path, find_picture=None, camera_frame=None, pause_gpu=None, resume_gpu=None,
                 on_notice=None, run=None):
        self.root = Path(root)
        self.code, self.weights, self.shims = self.root / "triposr", self.root / "triposr-weights", self.root / "shims"
        self.props_dir = Path(props_dir)
        self.find_picture = find_picture or (lambda name: None)          # name -> Path | None
        self.camera_frame = camera_frame or (lambda: None)               # -> BGR frame | None
        self.pause_gpu = pause_gpu or (lambda: None)
        self.resume_gpu = resume_gpu or (lambda: None)
        self.on_notice = on_notice or (lambda text: None)
        self._run = run or self._process
        self._setting_up = threading.Lock()

    # ---- one-time setup ---------------------------------------------------------------------------------

    def ready(self) -> bool:
        def size(name: str) -> int:
            p = self.weights / name
            return p.stat().st_size if p.is_file() else 0
        # the config is a few hundred bytes; the checkpoint is 1.6 GB (a half-finished download is much smaller)
        return (self.code / "tsr").is_dir() and size("config.yaml") > 0 and size("model.ckpt") > MIN_CKPT_BYTES

    def setup(self) -> None:
        """Download TripoSR's code and weights (about 1.6 GB, once)."""
        self.root.mkdir(parents=True, exist_ok=True)
        if not (self.code / "tsr").is_dir():
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            subprocess.run(["git", "clone", "--quiet", REPO_URL, str(self.code)], check=True, timeout=300, creationflags=flags)
            subprocess.run(["git", "-C", str(self.code), "checkout", "--quiet", REF], check=True, timeout=60, creationflags=flags)
        from huggingface_hub import hf_hub_download
        for name in WEIGHT_FILES:
            hf_hub_download(WEIGHTS_REPO, name, local_dir=str(self.weights))

    def _setup_in_background(self) -> str:
        if not self._setting_up.acquire(blocking=False):
            return "I'm still setting up photo-to-3D (a one-time 1.6 GB download); I'll tell you when it's ready."

        def job():
            try:
                self.setup()
                self.on_notice("Photo-to-3D is set up and ready. Tell the user, and ask again for their picture.")
            except Exception as e:
                self.on_notice(f"Setting up photo-to-3D failed: {e}. Tell the user.")
            finally:
                self._setting_up.release()
        threading.Thread(target=job, daemon=True, name="triposr-setup").start()
        return ("Photo-to-3D needs a one-time download (TripoSR's model, 1.6 GB, free licence). I've started it; "
                "I'll tell you when it's ready, then ask me again.")

    # ---- the job ----------------------------------------------------------------------------------------

    def _picture(self, picture: str, work: Path) -> tuple[Path | None, str]:
        """The picture to use: a named file, or a camera snapshot. Returns (path, problem)."""
        p = (picture or "").strip()
        if p.lower() in ("camera", "snapshot", "the camera", "now", "this", "what you see", "what i am holding", "what i'm holding"):
            frame = self.camera_frame()
            if frame is None:
                return None, ("I have no camera picture right now: the camera is off (or the board has it). Turn the camera on "
                              "and hold the object up, or give me the name of a picture.")
            import cv2
            out = work / "camera.jpg"
            cv2.imwrite(str(out), frame, [cv2.IMWRITE_JPEG_QUALITY, 95])
            return out, ""
        found = Path(p) if p and Path(p).is_file() else self.find_picture(p)
        if not found:
            return None, f"I couldn't find a picture called {picture!r}. Give me its name, or say \"camera\" to use a snapshot."
        return Path(found), ""

    def make(self, picture: str, name: str = "") -> tuple[str, str]:
        """Returns (path relative to the props folder or '', message for the user)."""
        if not self.ready():
            return "", self._setup_in_background()
        work = Path(tempfile.mkdtemp(prefix="alfred-triposr-"))
        try:
            src, problem = self._picture(picture, work)
            if src is None:
                return "", problem
            title = name or Path(src).stem
            base = slug(title)
            folder = self.props_dir / "generated" / base
            n = 2
            while folder.exists():
                folder = self.props_dir / "generated" / f"{base}-{n}"
                n += 1
            out, result = work / "out.glb", work / "result.json"
            self.pause_gpu()
            try:
                ok, info = self._run(src, out, result)
            finally:
                self.resume_gpu()
            if not ok:
                last = (info.get("error") or "unknown error").strip().splitlines()[-1][:200]
                return "", f"I couldn't build a model from that picture: {last}"
            folder.mkdir(parents=True, exist_ok=True)
            final = folder / f"{folder.name}.glb"
            shutil.copyfile(out, final)
            shutil.copyfile(src, folder / f"input{Path(src).suffix.lower() or '.jpg'}")
            return self._finish(final, folder, title, info)
        finally:
            shutil.rmtree(work, ignore_errors=True)

    def _process(self, picture: Path, out: Path, result: Path) -> tuple[bool, dict]:
        self.shims.mkdir(parents=True, exist_ok=True)
        (self.shims / "torchmcubes.py").write_text(SHIM, encoding="utf-8")
        cmd = [sys.executable, "-m", "alfred.interface.triposr_run", str(self.code), str(self.weights), str(self.shims),
               str(picture), str(out), str(result)]
        try:
            subprocess.run(cmd, timeout=TIMEOUT_S, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except subprocess.TimeoutExpired:
            return False, {"error": f"TripoSR took longer than {TIMEOUT_S // 60} minutes"}
        if not result.is_file():
            return False, {"error": "TripoSR stopped without a result"}
        info = json.loads(result.read_text(encoding="utf-8"))
        return bool(info.get("ok")) and out.is_file(), info

    def _finish(self, final: Path, folder: Path, title: str, info: dict) -> tuple[str, str]:
        rel = final.relative_to(self.props_dir).as_posix()
        meta = {"title": title, "author": "Alfred", "license": "made for you; TripoSR (MIT) did the 3D step", "source": "triposr",
                "input": "input" + next(p.suffix for p in folder.iterdir() if p.name.startswith("input")), "file": rel,
                "made": time.strftime("%Y-%m-%d"), "faces": info.get("faces"), "seconds": info.get("total_s"),
                "peak_vram_gb": info.get("peak_vram_gb")}
        (folder / "credit.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
        with (self.props_dir / "CREDITS.md").open("a", encoding="utf-8") as fh:
            fh.write(f"- {title}: made by Alfred from a picture with TripoSR (MIT), {meta['made']}, {rel}\n")
        return rel, (f"Made a 3D model from the picture ({info.get('faces', 0):,} faces, {info.get('total_s', 0):.0f} s), saved to {rel}. "
                     "It is one solid piece with colours baked in, so it can't be pulled apart; say if the shape looks wrong.")
