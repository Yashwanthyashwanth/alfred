"""Make a model with Blender: the safety check, the retry, the files it leaves, and (if Blender is installed) the real thing."""

import json
import struct
from pathlib import Path

import pytest

from alfred.interface.blender_gen import BlenderGenerator, check_script, extract_code, find_blender, glb_info, short_name

GOOD = """import bpy, math
bpy.ops.mesh.primitive_cube_add(size=2, location=(0, 0, 1))
bpy.context.object.name = "body"
bpy.context.object.data.materials.append(mat("red", (0.8, 0.1, 0.1)))
for i in range(4):
    bpy.ops.mesh.primitive_cylinder_add(radius=0.2, depth=1, location=(math.cos(i), math.sin(i), 0))
"""


def tiny_glb(path: Path, meshes: int = 2, tris: int = 12) -> None:
    doc = {"asset": {"version": "2.0"}, "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "indices": 1}]}] * meshes,
           "nodes": [{"mesh": 0}] * meshes, "accessors": [{"count": 24}, {"count": tris * 3}]}
    js = json.dumps(doc).encode()
    js += b" " * (-len(js) % 4)
    path.write_bytes(struct.pack("<4sII", b"glTF", 2, 12 + 8 + len(js)) + struct.pack("<I4s", len(js), b"JSON") + js)


def test_the_script_check_allows_normal_modelling_code():
    assert check_script(GOOD) is None
    assert check_script("import bpy, bmesh\nfrom math import pi\nimport mathutils, random\nbm = bmesh.new()\nbm.free()\n") is None


@pytest.mark.parametrize("code, why", [
    ("import os\nos.system('dir')", "'os'"),
    ("import subprocess", "'subprocess'"),
    ("from os import path", "'os'"),
    ("import bpy\nopen('x.txt', 'w')", "'open'"),
    ("exec('print(1)')", "'exec'"),
    ("eval('1')", "'eval'"),
    ("__import__('os')", "'__import__'"),
    ("import bpy\nbpy.ops.wm.quit_blender()", "'wm'"),
    ("import bpy\nbpy.ops.export_scene.fbx(filepath='x')", "'export_scene'"),
    ("import bpy\nbpy.data.images.load('c:/secret.png')", "'load'"),
    ("import bpy\nbpy.ops.wm.save_as_mainfile(filepath='x')", "'save_as_mainfile'"),
    ("import bpy\nbpy.app.binary_path", "'app'"),
    ("import bpy\nx = ().__class__.__bases__", "'__bases__'"),
    ("getattr(bpy, 'ops')", "'getattr'"),
    ("from bpy import app", "'app'"),
    ("def broken(:\n  pass", "syntax error"),
])
def test_the_script_check_refuses_anything_that_reaches_outside_the_model(code, why):
    out = check_script(code)
    assert out is not None and why in out


def test_code_is_taken_from_the_fenced_block():
    assert extract_code("Sure!\n```python\nimport bpy\nx = 1\n```\nHope it helps") == "import bpy\nx = 1"
    assert extract_code("import bpy") == "import bpy"


def test_short_names():
    assert short_name("a toy robot with a box body, round head") == "toy-robot-with-box"
    assert short_name("!!!") == "model"


def test_glb_info_counts_parts_and_triangles(tmp_path):
    tiny_glb(tmp_path / "a.glb", meshes=3, tris=40)
    assert glb_info(tmp_path / "a.glb") == {"meshes": 3, "nodes": 3, "triangles": 120}      # 40 in each of the 3 parts
    (tmp_path / "bad.glb").write_bytes(b"nope")
    with pytest.raises(ValueError):
        glb_info(tmp_path / "bad.glb")


def runner(results):
    """A fake Blender: pops (ok, error) per call and writes a small .glb when ok."""
    calls = []

    def run(script, out, work):
        calls.append(script.read_text(encoding="utf-8"))
        ok, err = results.pop(0)
        if ok:
            tiny_glb(out)
        return ok, err
    return run, calls


def test_make_saves_the_model_the_script_and_the_credit(tmp_path):
    run, calls = runner([(True, "")])
    gen = BlenderGenerator(tmp_path, ask=lambda p: f"```python\n{GOOD}\n```", run=run)
    rel, msg = gen.make("a red toy truck", "truck")
    assert rel == "generated/truck/truck.glb" and "2 parts" in msg and "simple shapes" in msg
    assert (tmp_path / rel).is_file() and (tmp_path / "generated" / "truck" / "model.py").read_text(encoding="utf-8").startswith("import bpy")
    credit = json.loads((tmp_path / "generated" / "truck" / "credit.json").read_text(encoding="utf-8"))
    assert credit["author"] == "Alfred" and credit["source"] == "blender-script" and credit["title"] == "a red toy truck"
    assert "made by Alfred with Blender" in (tmp_path / "CREDITS.md").read_text(encoding="utf-8")
    rel2, _ = BlenderGenerator(tmp_path, ask=lambda p: GOOD, run=runner([(True, "")])[0]).make("a red toy truck", "truck")
    assert rel2 == "generated/truck-2/truck-2.glb"                    # never overwrites an earlier model
    assert not list(Path(tmp_path).glob("alfred-blender-*"))


def test_a_failing_script_gets_one_retry_with_the_error_and_its_own_code(tmp_path):
    run, calls = runner([(False, "Traceback...\nNameError: name 'foo' is not defined"), (True, "")])
    prompts = []

    def ask(p):
        prompts.append(p)
        return GOOD if len(prompts) == 1 else GOOD + "# fixed\n"
    rel, msg = BlenderGenerator(tmp_path, ask=ask, run=run).make("a stool")
    assert rel and "fixed one mistake" in msg and len(prompts) == 2
    assert "NameError" in prompts[1] and GOOD.splitlines()[0] in prompts[1]      # the fix request carries the error and the script


def test_an_unsafe_script_is_never_run_and_counts_as_a_failed_try(tmp_path):
    run, calls = runner([(True, "")])
    scripts = iter(["import os\nos.remove('x')", GOOD])
    rel, msg = BlenderGenerator(tmp_path, ask=lambda p: next(scripts), run=run).make("a lamp")
    assert rel and len(calls) == 1 and "os" not in calls[0].split()[1]            # only the safe second script reached Blender


def test_gives_up_after_two_tries_with_a_plain_message(tmp_path):
    run, calls = runner([(False, "RuntimeError: the script made no mesh objects"), (False, "RuntimeError: the script made no mesh objects")])
    rel, msg = BlenderGenerator(tmp_path, ask=lambda p: GOOD, run=run).make("a thing")
    assert rel == "" and "couldn't build that" in msg and "no mesh objects" in msg and not (tmp_path / "generated").exists()


def test_too_many_triangles_counts_as_a_failure(tmp_path):
    def run(script, out, work):
        tiny_glb(out, tris=900_000)
        return True, ""
    rel, msg = BlenderGenerator(tmp_path, ask=lambda p: GOOD, run=run).make("a dense thing")
    assert rel == "" and "too many" in msg


def test_missing_blender_or_key_or_description_say_so(tmp_path, monkeypatch):
    def no_blender(script, out, work):
        raise FileNotFoundError("Blender isn't installed")
    assert "Blender isn't installed" in BlenderGenerator(tmp_path, ask=lambda p: GOOD, run=no_blender).make("a chair")[1]
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert "Gemini key" in BlenderGenerator(tmp_path, run=lambda *a: (True, "")).make("a chair")[1]
    assert BlenderGenerator(tmp_path, ask=lambda p: GOOD).make("   ")[1] == "What should I make?"


def test_find_blender_prefers_the_configured_path(tmp_path):
    exe = tmp_path / "blender.exe"
    exe.write_bytes(b"")
    assert find_blender(str(exe)) == str(exe)


@pytest.mark.skipif(find_blender() is None, reason="Blender is not installed here")
def test_real_blender_builds_normalises_and_exports(tmp_path):
    big = "import bpy\nbpy.ops.mesh.primitive_cube_add(size=40, location=(100, 50, 300))\nbpy.context.object.name = 'block'\n"
    rel, msg = BlenderGenerator(tmp_path, ask=lambda p: big).make("a block", "block")
    assert rel == "generated/block/block.glb", msg
    data = (tmp_path / rel).read_bytes()
    doc = json.loads(data[20:20 + struct.unpack("<I", data[12:16])[0]])
    pos = [a for a in doc["accessors"] if a.get("type") == "VEC3" and "min" in a][0]
    # normalised: 1 m across, centred, standing on the ground
    assert [round(v, 3) for v in pos["max"]] == [0.5, 1.0, 0.5] and [round(v, 3) for v in pos["min"]] == [-0.5, 0.0, -0.5]
    assert doc["nodes"][0]["name"] == "block"
