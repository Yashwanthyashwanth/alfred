"""Picture to 3D model (TripoSR): setup, the job around the GPU, the files it leaves. No GPU and no download here."""

import json
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from alfred.interface import triposr_gen
from alfred.interface.board import Board, call_interface_tool
from alfred.interface.triposr_gen import PhotoTo3D, slug


def installed(root: Path) -> None:
    (root / "triposr" / "tsr").mkdir(parents=True)
    (root / "triposr-weights").mkdir(parents=True)
    (root / "triposr-weights" / "config.yaml").write_text("model: {}\n", encoding="utf-8")        # tiny, like the real one
    (root / "triposr-weights" / "model.ckpt").write_bytes(b"0" * 2000)
    triposr_gen.MIN_CKPT_BYTES = 1000                                                          # the real checkpoint is 1.6 GB


def runner(ok=True, faces=250_000):
    calls = []

    def run(picture, out, result):
        calls.append(Path(picture).name)
        if ok:
            out.write_bytes(b"glTF" + b"0" * 40)
            return True, {"ok": True, "faces": faces, "total_s": 14.0}
        return False, {"error": "Traceback...\nRuntimeError: CUDA out of memory"}
    return run, calls


def photo(tmp_path, run=None, **kw):
    installed(tmp_path / "interface")
    picture = tmp_path / "mug.jpg"
    picture.write_bytes(b"\xff\xd8jpeg")
    events = []
    gen = PhotoTo3D(tmp_path / "interface", tmp_path / "props", find_picture=lambda n: picture if "mug" in n else None,
                    pause_gpu=lambda: events.append("pause"), resume_gpu=lambda: events.append("resume"), run=run or runner()[0], **kw)
    return gen, events


def test_a_named_picture_becomes_a_model_with_credit_and_the_gpu_is_paused_around_it(tmp_path):
    run, calls = runner()
    gen, events = photo(tmp_path, run)
    rel, msg = gen.make("my mug picture", "mug")
    assert rel == "generated/mug/mug.glb" and "250,000 faces" in msg and "can't be pulled apart" in msg
    assert events == ["pause", "resume"] and calls == ["mug.jpg"]
    assert (tmp_path / "props" / rel).is_file() and (tmp_path / "props" / "generated" / "mug" / "input.jpg").is_file()
    credit = json.loads((tmp_path / "props" / "generated" / "mug" / "credit.json").read_text(encoding="utf-8"))
    assert credit["source"] == "triposr" and credit["input"] == "input.jpg" and "MIT" in credit["license"]
    assert "TripoSR (MIT)" in (tmp_path / "props" / "CREDITS.md").read_text(encoding="utf-8")
    assert not list(Path(tmp_path).glob("alfred-triposr-*"))
    rel2, _ = gen.make("mug", "mug")
    assert rel2 == "generated/mug-2/mug-2.glb"                                      # never overwrites an earlier model


def test_a_failed_run_still_gives_the_gpu_back_and_says_why(tmp_path):
    gen, events = photo(tmp_path, runner(ok=False)[0])
    rel, msg = gen.make("mug")
    assert rel == "" and "couldn't build a model" in msg and "CUDA out of memory" in msg
    assert events == ["pause", "resume"] and not (tmp_path / "props" / "generated").exists()


def test_an_unknown_picture_is_reported_without_touching_the_gpu(tmp_path):
    gen, events = photo(tmp_path)
    rel, msg = gen.make("a unicorn")
    assert rel == "" and "couldn't find a picture called 'a unicorn'" in msg and events == []


def test_a_camera_snapshot_is_used_when_there_is_one(tmp_path):
    frames = {"f": np.full((30, 40, 3), 120, np.uint8)}
    run, calls = runner()
    gen, events = photo(tmp_path, run, camera_frame=lambda: frames["f"])
    rel, _ = gen.make("camera", "my thing")
    assert rel == "generated/my-thing/my-thing.glb" and calls == ["camera.jpg"]
    frames["f"] = None
    rel, msg = gen.make("camera")
    assert rel == "" and "no camera picture right now" in msg and "board has it" in msg


def test_first_use_starts_the_one_time_setup_in_the_background_and_tells_you_when_done(tmp_path, monkeypatch):
    notices, done = [], []
    gen = PhotoTo3D(tmp_path / "interface", tmp_path / "props", on_notice=notices.append, run=runner()[0])
    assert not gen.ready()
    monkeypatch.setattr(gen, "setup", lambda: done.append(1) or installed(tmp_path / "interface"))
    rel, msg = gen.make("mug")
    assert rel == "" and "one-time download" in msg and "1.6 GB" in msg
    for _ in range(50):
        if notices:
            break
        time.sleep(0.05)
    assert done == [1] and "ready" in notices[0] and gen.ready()


def test_setup_failure_is_reported_and_can_be_retried(tmp_path, monkeypatch):
    notices = []
    gen = PhotoTo3D(tmp_path / "interface", tmp_path / "props", on_notice=notices.append)

    def boom():
        raise OSError("no internet")
    monkeypatch.setattr(gen, "setup", boom)
    gen.make("mug")
    for _ in range(50):
        if notices:
            break
        time.sleep(0.05)
    assert "failed" in notices[0] and "no internet" in notices[0]
    assert gen._setting_up.acquire(blocking=False)                                    # the lock was released


def test_setup_downloads_code_pinned_and_both_weight_files(tmp_path, monkeypatch):
    runs, fetched = [], []
    tsr = tmp_path / "interface" / "triposr" / "tsr"
    monkeypatch.setattr(triposr_gen.subprocess, "run", lambda cmd, **kw: runs.append(cmd) or tsr.mkdir(parents=True, exist_ok=True))
    import huggingface_hub
    monkeypatch.setattr(huggingface_hub, "hf_hub_download", lambda repo, name, local_dir: fetched.append((repo, name)))
    PhotoTo3D(tmp_path / "interface", tmp_path / "props").setup()
    assert runs[0][1] == "clone" and triposr_gen.REPO_URL in runs[0] and runs[1][-1] == triposr_gen.REF
    assert fetched == [("stabilityai/TripoSR", "config.yaml"), ("stabilityai/TripoSR", "model.ckpt")]


def test_the_marching_cubes_stand_in_exists_and_slug_is_safe(tmp_path):
    assert "scikit-image" in triposr_gen.SHIM and "def marching_cubes(vol, thresh)" in triposr_gen.SHIM
    assert slug("My Mug!! (blue)") == "my-mug-blue" and slug("!!!") == "model"


def test_the_board_shows_the_new_model_and_the_tool_is_declared(tmp_path, monkeypatch):
    gen, _ = photo(tmp_path)
    b = Board(tmp_path / "interface", tmp_path / "props", photo=gen)
    cmds = []
    monkeypatch.setattr(b, "_post", lambda cmd: cmds.append(cmd) or True)
    monkeypatch.setattr(b, "props", lambda: ["generated/mug/mug.glb"])
    assert "Open the interface to see it" in call_interface_tool(b, "photo_to_model", {"picture": "mug", "name": "mug"})
    b.is_open = True
    assert "Showing generated/mug-2/mug-2.glb" in b.photo_to_model("mug", "mug") or cmds
    from alfred.interface import board as board_mod
    assert board_mod.PHOTO_TO_MODEL and "photo_to_model" in {t[0] for t in board_mod.INTERFACE_TOOLS}
    assert "photo_to_model" in board_mod.INTERFACE_PROMPT                            # Alfred is told it exists


def test_the_mesh_is_stood_upright_flipped_if_inside_out_and_scaled_to_one_metre():
    trimesh = pytest.importorskip("trimesh")
    from alfred.interface.triposr_run import stand_upright_and_scale
    box = trimesh.creation.box(extents=(2.0, 6.0, 1.0))
    box.apply_translation([5, 5, 5])
    box.invert()                                                                       # inside out, off to one side
    out = stand_upright_and_scale(box)
    lo, hi = out.bounds
    assert out.volume > 0 and abs(float(np.max(hi - lo)) - 1.0) < 1e-6                 # right way round, 1 m
    assert abs(lo[1]) < 1e-9 and abs(lo[0] + hi[0]) < 1e-9 and abs(lo[2] + hi[2]) < 1e-9   # on the ground, centred


def test_a_real_run_namespace_is_used_for_the_process_command(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(triposr_gen.subprocess, "run", lambda cmd, **kw: seen.append(cmd) or SimpleNamespace(returncode=0))
    gen = PhotoTo3D(tmp_path / "interface", tmp_path / "props")
    ok, info = gen._process(tmp_path / "a.jpg", tmp_path / "o.glb", tmp_path / "r.json")
    assert not ok and "without a result" in info["error"]                                  # nothing wrote result.json
    assert seen[0][1:3] == ["-m", "alfred.interface.triposr_run"] and (tmp_path / "interface" / "shims" / "torchmcubes.py").is_file()


def test_ready_needs_the_whole_checkpoint_not_a_partial_download(tmp_path, monkeypatch):
    monkeypatch.setattr(triposr_gen, "MIN_CKPT_BYTES", 1_000_000_000)
    root = tmp_path / "interface"
    (root / "triposr" / "tsr").mkdir(parents=True)
    (root / "triposr-weights").mkdir()
    gen = PhotoTo3D(root, tmp_path / "props")
    (root / "triposr-weights" / "config.yaml").write_text("model: {}\n", encoding="utf-8")
    assert not gen.ready()                                                                     # no checkpoint yet
    (root / "triposr-weights" / "model.ckpt").write_bytes(b"0" * 5000)
    assert not gen.ready()                                                                     # a download that stopped half way
    monkeypatch.setattr(triposr_gen, "MIN_CKPT_BYTES", 1000)
    assert gen.ready()


def test_the_marching_cubes_stand_in_returns_axes_the_way_torchmcubes_does():
    """TripoSR reverses torchmcubes' (z, y, x) itself, so the stand-in must hand over (z, y, x): a blob at index (12, 4, 8)
    must come back near (8, 4, 12), or every model is mirrored (this was a real bug)."""
    torch = pytest.importorskip("torch")
    pytest.importorskip("skimage")
    scope: dict = {}
    exec(triposr_gen.SHIM, scope)
    ii, jj, kk = torch.meshgrid(torch.arange(24.0), torch.arange(24.0), torch.arange(24.0), indexing="ij")
    vol = 1.0 - torch.sqrt((ii - 12) ** 2 + (jj - 4) ** 2 + (kk - 8) ** 2) / 3.0
    verts, faces = scope["marching_cubes"](vol, 0.0)
    centre = verts.mean(0)
    assert [round(float(v)) for v in centre] == [8, 4, 12] and faces.dtype == torch.int64


def test_floating_background_fragments_are_dropped():
    trimesh = pytest.importorskip("trimesh")
    pytest.importorskip("scipy")
    from alfred.interface.triposr_run import stand_upright_and_scale
    big = trimesh.creation.box(extents=(2.0, 3.0, 2.0))
    speck = trimesh.creation.box(extents=(0.3, 0.3, 0.3))
    speck.apply_translation([6, 6, 6])
    out = stand_upright_and_scale(trimesh.util.concatenate([big, speck]))
    assert len(out.faces) == 12 and abs(float(max(out.bounds[1] - out.bounds[0])) - 1.0) < 1e-6       # only the big box is left
