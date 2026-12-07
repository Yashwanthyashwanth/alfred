"""Runs TripoSR (MIT, Stability AI + Tripo AI) on one picture and writes a .glb. Started as its own process by
`triposr_gen.PhotoTo3D`, so its GPU memory is given back when it ends and Alfred's own torch is never touched.

    python -m alfred.interface.triposr_run <code dir> <weights dir> <shims dir> <picture> <out.glb> <result.json>

The result file holds {"ok": true, ...} or {"ok": false, "error": "..."}; stdout/stderr are only noise.
"""

from __future__ import annotations

import json
import sys
import time
import traceback
from pathlib import Path


def main(argv: list[str]) -> None:
    code, weights, shims, picture, out, result = (Path(a) for a in argv)
    info: dict = {"ok": False, "error": "no result"}
    try:
        sys.path.insert(0, str(shims))                  # the marching-cubes stand-in (torchmcubes has no Windows wheel)
        sys.path.insert(0, str(code))
        import numpy as np
        import torch
        from PIL import Image
        t0 = time.time()
        from tsr.system import TSR
        from tsr.utils import remove_background, resize_foreground
        device = "cuda" if torch.cuda.is_available() else "cpu"
        model = TSR.from_pretrained(str(weights), config_name="config.yaml", weight_name="model.ckpt")
        model.renderer.set_chunk_size(8192)
        model.to(device)
        t_load = time.time() - t0
        image = Image.open(picture)
        if image.mode == "RGBA" and np.array(image)[..., 3].min() < 250:      # already cut out
            fg = image
        else:
            import rembg
            fg = remove_background(image.convert("RGB"), rembg.new_session("silueta"))
        fg = resize_foreground(fg, 0.85)
        arr = np.array(fg).astype(np.float32) / 255.0
        arr = arr[:, :, :3] * arr[:, :, 3:4] + (1 - arr[:, :, 3:4]) * 0.5       # grey background, as the model was trained
        prepared = Image.fromarray((arr * 255.0).astype(np.uint8))
        with torch.no_grad():
            codes = model([prepared], device=device)
            mesh = model.extract_mesh(codes, True, resolution=256)[0]
        peak = torch.cuda.max_memory_allocated() / 1e9 if device == "cuda" else 0.0
        mesh = stand_upright_and_scale(mesh)
        mesh.export(str(out))
        info = {"ok": True, "vertices": int(len(mesh.vertices)), "faces": int(len(mesh.faces)), "peak_vram_gb": round(peak, 2),
                "load_s": round(t_load, 1), "total_s": round(time.time() - t0, 1)}
    except BaseException:
        info = {"ok": False, "error": traceback.format_exc()[-1800:]}
    Path(result).write_text(json.dumps(info), encoding="utf-8")


def stand_upright_and_scale(mesh):
    """About 1 m across, centred, standing on the ground (glTF is Y-up); inside-out meshes are flipped and floating
    fragments (bits of background the cut-out missed) are dropped, keeping the biggest piece."""
    import numpy as np
    pieces = mesh.split(only_watertight=False)
    if len(pieces) > 1:
        mesh = max(pieces, key=lambda m: len(m.faces))
    if mesh.volume < 0:
        mesh.invert()
    mesh.apply_transform(UPRIGHT)
    lo, hi = mesh.bounds
    size = float(np.max(hi - lo)) or 1.0
    mesh.apply_translation([-(lo[0] + hi[0]) / 2, -lo[1], -(lo[2] + hi[2]) / 2])
    mesh.apply_scale(1.0 / size)
    return mesh


# TripoSR's output is Z-up; glTF is Y-up: (x, y, z) -> (x, z, -y), a quarter turn about the X axis.
UPRIGHT = [[1, 0, 0, 0], [0, 0, 1, 0], [0, -1, 0, 0], [0, 0, 0, 1]]


if __name__ == "__main__":
    main(sys.argv[1:])
