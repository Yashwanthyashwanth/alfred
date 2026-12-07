"""Make a 3D model from a description with Blender: Gemini writes a Blender Python script, Alfred checks it,
runs it in headless Blender (no window) and exports a `.glb` into the props folder.

Why scripts: a language model can't draw a mesh directly, but it writes good modelling code. The result is
made of separate named parts (so "explode" has something to part) at a sensible size, sitting on the ground.
Good for objects built from simple shapes (furniture, vehicles, robots, tools); not for organic detail.

Safety: the script is model-written code, so it is checked first (only bpy/bmesh/mathutils/math/random, nothing
that touches files, the network, processes or Blender's own settings) and runs in a separate Blender process
with a time limit and only its own work folder. The check is a filter, not a sandbox: it stops mistakes and the
obvious tricks, which is the risk with a script written for your own request.
"""

from __future__ import annotations

import ast
import json
import os
import re
import shutil
import struct
import subprocess
import tempfile
import time
from pathlib import Path

ALLOWED_IMPORTS = {"bpy", "bmesh", "mathutils", "math", "random"}
BLOCKED_NAMES = {"open", "exec", "eval", "compile", "__import__", "input", "breakpoint", "globals", "locals", "vars",
                 "getattr", "setattr", "delattr", "dir", "memoryview"}
BLOCKED_ATTRS = {"wm", "script", "preferences", "app", "utils", "path", "libraries", "load", "save", "write", "read",
                 "save_as_mainfile", "write_file", "import_scene", "export_scene", "import_mesh", "export_mesh",
                 "import_curve", "export_curve", "import_image", "import_anim", "export_anim", "filepath", "environ"}
MAX_TRIANGLES = 400_000

PROMPT = """Write a Blender 5 Python script (bpy) that builds: "{description}".
Rules:
- Only `import bpy, bmesh, math, random, mathutils`. No files, saving, rendering, cameras or lights.
- Build it from primitives (bpy.ops.mesh.primitive_*_add) and bmesh, as several SEPARATE named objects (parts) \
so it can be pulled apart. Name each (obj.name = "wheel_front_left"). Give it recognisable shape and proportions.
- A helper already exists: mat(name, (r, g, b), metallic=0.0, roughness=0.5) returns a material; use \
obj.data.materials.append(mat(...)). Use varied, realistic colours.
- Real-world proportions; size does not matter (it is rescaled to about 1 m and put on the ground).
- At most about 150 lines, no functions you do not use. Reply with ONLY the code in one ```python block."""
FIX_PROMPT = """That script failed:
{error}
Fix it. Reply with ONLY the complete corrected script in one ```python block."""

# Runs inside Blender: our helper + the model's script + normalise (about 1 m, standing on the ground) + export.
WRAPPER = r'''
import bpy, bmesh, math, random, mathutils, json, sys, traceback
CODE, OUT, RESULT = sys.argv[sys.argv.index("--") + 1:][:3]

def mat(name, color, metallic=0.0, roughness=0.5):
    m = bpy.data.materials.new(name)
    try:
        m.use_nodes = True
    except Exception:
        pass
    node = next((n for n in m.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if node is not None:
        node.inputs["Base Color"].default_value = (*color[:3], 1.0)
        node.inputs["Metallic"].default_value = metallic
        node.inputs["Roughness"].default_value = roughness
    m.diffuse_color = (*color[:3], 1.0)
    return m

result = {"ok": False, "error": "no result"}
try:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    src = open(CODE, encoding="utf-8").read()
    exec(compile(src, "model.py", "exec"), {"bpy": bpy, "bmesh": bmesh, "math": math, "random": random,
                                           "mathutils": mathutils, "mat": mat, "__name__": "__main__"})
    bpy.context.view_layer.update()
    meshes = [o for o in bpy.context.scene.objects if o.type == "MESH"]
    if not meshes:
        raise RuntimeError("the script made no mesh objects")
    pts = [o.matrix_world @ mathutils.Vector(c) for o in meshes for c in o.bound_box]
    lo = mathutils.Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)))
    hi = mathutils.Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)))
    size = max(hi.x - lo.x, hi.y - lo.y, hi.z - lo.z)
    if size < 1e-6:
        raise RuntimeError("the model has no size")
    k = 1.0 / size
    move = mathutils.Vector((-(lo.x + hi.x) / 2, -(lo.y + hi.y) / 2, -lo.z))
    for o in meshes:                       # bake the scale and position into each part, then flatten the hierarchy
        o.data = o.data.copy()
        t = mathutils.Matrix.Scale(k, 4) @ mathutils.Matrix.Translation(move) @ o.matrix_world
        o.data.transform(t)
        o.parent = None
        o.matrix_world = mathutils.Matrix.Identity(4)
    for o in [o for o in bpy.context.scene.objects if o.type != "MESH"]:
        bpy.data.objects.remove(o, do_unlink=True)
    bpy.ops.export_scene.gltf(filepath=OUT, export_format="GLB", export_apply=True, use_selection=False)
    result = {"ok": True, "parts": len(meshes), "source_size": round(size, 4)}
except BaseException:
    result = {"ok": False, "error": traceback.format_exc()[-1800:]}
open(RESULT, "w", encoding="utf-8").write(json.dumps(result))
'''


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40] or "model"


def short_name(description: str) -> str:
    """A folder name from the first few meaningful words: "a toy robot with a box body..." -> "toy-robot-with-box"."""
    words = [w for w in re.findall(r"[a-z0-9]+", description.lower()) if w not in {"a", "an", "the", "some", "small", "big", "simple"}]
    return slug("-".join(words[:4]))


def extract_code(reply: str) -> str:
    m = re.search(r"```(?:python)?\s*\n(.*?)```", reply, re.S)
    return (m.group(1) if m else reply).strip()


def check_script(code: str) -> str | None:
    """None if the script looks safe to run, otherwise why not."""
    try:
        tree = ast.parse(code)
    except SyntaxError as e:
        return f"syntax error: {e}"
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name.split(".")[0] not in ALLOWED_IMPORTS:
                    return f"import of {a.name!r} is not allowed (only {', '.join(sorted(ALLOWED_IMPORTS))})"
        elif isinstance(node, ast.ImportFrom):
            if (node.module or "").split(".")[0] not in ALLOWED_IMPORTS:
                return f"import from {node.module!r} is not allowed"
            for a in node.names:
                if a.name in BLOCKED_ATTRS:
                    return f"importing {a.name!r} is not allowed"
        elif isinstance(node, ast.Name) and node.id in BLOCKED_NAMES:
            return f"{node.id!r} is not allowed"
        elif isinstance(node, ast.Attribute):
            if node.attr.startswith("__") or node.attr in BLOCKED_ATTRS:
                return f"the attribute {node.attr!r} is not allowed"
    return None


def glb_info(path: Path) -> dict:
    """Parts and triangle count of a .glb, read from its JSON chunk."""
    data = path.read_bytes()
    if data[:4] != b"glTF":
        raise ValueError("not a glb file")
    n = struct.unpack("<I", data[12:16])[0]
    doc = json.loads(data[20:20 + n])
    tris = 0
    for mesh in doc.get("meshes", []):
        for prim in mesh.get("primitives", []):
            if "indices" in prim:
                tris += doc["accessors"][prim["indices"]]["count"] // 3
    return {"meshes": len(doc.get("meshes", [])), "nodes": len(doc.get("nodes", [])), "triangles": tris}


def find_blender(configured: str = "") -> str | None:
    """Blender's command: the configured path, the Microsoft Store alias, a normal install, or PATH."""
    if configured and Path(configured).is_file():
        return configured
    local = os.environ.get("LOCALAPPDATA")
    if local and (Path(local) / "Microsoft" / "WindowsApps" / "blender-launcher.exe").is_file():
        return str(Path(local) / "Microsoft" / "WindowsApps" / "blender-launcher.exe")
    for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)")):
        if base:
            found = sorted(Path(base).glob("Blender Foundation/Blender*/blender.exe"), reverse=True)
            if found:
                return str(found[0])
    return shutil.which("blender")


class BusyError(RuntimeError):
    """Gemini is overloaded or rate limited (503/429), not a problem with the model or with Blender."""


class BlenderGenerator:
    TIMEOUT_S = 120
    FALLBACK_MODEL = "gemini-3.5-flash"
    RETRY_WAIT_S = (2.0, 5.0)

    def __init__(self, props_dir: Path, model: str = "gemini-3.5-flash-lite", blender_path: str = "", api_key_env: str = "GEMINI_API_KEY",
                 usage=None, ask=None, run=None):
        self.props_dir = Path(props_dir)
        self.model = model
        self.blender_path = blender_path
        self.api_key_env = api_key_env
        self.usage = usage
        self._client = None
        self._ask = ask or self._gemini
        self._run = run or self._blender

    # ---- the two outside calls (replaced in tests) ------------------------------------------------

    def _gemini(self, prompt: str) -> str:
        from google import genai
        from google.genai import types
        key = os.environ.get(self.api_key_env, "")
        if not key:
            raise PermissionError(f"I need a Gemini key ({self.api_key_env} in Alfred's .env) to write the model.")
        if self._client is None:                       # keep it referenced: a temporary client is closed before it sends
            self._client = genai.Client(api_key=key, http_options={"timeout": 60_000})
        from google.genai import errors
        r, last = None, None
        for model in dict.fromkeys([self.model, self.FALLBACK_MODEL]):        # own model first, then the fallback
            for wait in (0.0, *self.RETRY_WAIT_S):
                time.sleep(wait)
                t0 = time.perf_counter()
                try:
                    r = self._client.models.generate_content(model=model, contents=prompt,
                                                             config=types.GenerateContentConfig(temperature=0.5))
                    break
                except (errors.ServerError, errors.ClientError) as e:
                    if getattr(e, "code", None) not in (429, 500, 503, 504):
                        raise
                    last = e
            if r is not None:
                break
        if r is None:
            raise BusyError(f"Gemini is too busy right now (error {getattr(last, 'code', '?')})")
        if self.usage is not None:
            from ..usage import tokens_from_gemini
            self.usage.record("gemini", model, "blender_script", tokens_from_gemini(r.usage_metadata),
                              duration_ms=(time.perf_counter() - t0) * 1000, request=prompt[:200], response=(r.text or "")[:300])
        return r.text or ""

    def _blender(self, code_path: Path, out: Path, work: Path) -> tuple[bool, str]:
        exe = find_blender(self.blender_path)
        if not exe:
            raise FileNotFoundError("Blender isn't installed (set interface.blender_path if it is somewhere unusual).")
        wrapper, result = work / "wrapper.py", work / "result.json"
        wrapper.write_text(WRAPPER, encoding="utf-8")
        try:
            subprocess.run([exe, "--background", "--factory-startup", "--python", str(wrapper), "--", str(code_path), str(out), str(result)],
                           cwd=str(work), timeout=self.TIMEOUT_S, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except subprocess.TimeoutExpired:
            return False, f"Blender took longer than {self.TIMEOUT_S} s (the model is probably too complex)."
        if not result.is_file():
            return False, "Blender stopped without a result."
        r = json.loads(result.read_text(encoding="utf-8"))
        return bool(r.get("ok")) and out.is_file(), r.get("error", "") or ("" if out.is_file() else "no file was exported")

    # ---- the job -------------------------------------------------------------------------------------

    def make(self, description: str, name: str = "") -> tuple[str, str]:
        """Returns (path relative to the props folder or '', message for the user)."""
        description = " ".join((description or "").split())[:300]
        if not description:
            return "", "What should I make?"
        base = slug(name) if name else short_name(description)
        folder = self.props_dir / "generated" / base
        n = 2
        while folder.exists():
            folder = self.props_dir / "generated" / f"{base}-{n}"
            n += 1
        work = Path(tempfile.mkdtemp(prefix="alfred-blender-"))
        try:
            prompt, error, code = PROMPT.format(description=description), "", ""
            for attempt in (1, 2):
                if attempt == 2:
                    ask_with = f"{prompt}\n\nYour script:\n```python\n{code}\n```\n" + FIX_PROMPT.format(error=error[-900:])
                else:
                    ask_with = prompt
                try:
                    code = extract_code(self._ask(ask_with))
                except PermissionError as e:
                    return "", str(e)
                except BusyError as e:
                    return "", (f"{e}, so no Blender script was written; Blender itself is fine. I retried and tried a second model. "
                                "Ask me again in a minute.")
                except Exception as e:
                    return "", f"I couldn't get the script written: {e}"
                error = check_script(code) or ""
                out = work / f"out{attempt}.glb"
                if not error:
                    script = work / f"model{attempt}.py"
                    script.write_text(code, encoding="utf-8")
                    try:
                        ok, error = self._run(script, out, work)
                    except FileNotFoundError as e:
                        return "", str(e)
                    if ok:
                        info = glb_info(out)
                        if info["triangles"] > MAX_TRIANGLES:
                            ok, error = False, f"the model has {info['triangles']:,} triangles, far too many; use simpler shapes"
                        elif info["meshes"] < 1:
                            ok, error = False, "the export has no meshes"
                    if ok:
                        folder.mkdir(parents=True, exist_ok=True)
                        final = folder / f"{folder.name}.glb"
                        shutil.copyfile(out, final)
                        shutil.copyfile(script, folder / "model.py")
                        return self._finish(final, folder, description, info, attempt)
            last = error.strip().splitlines()[-1][:200] if error.strip() else "unknown error"
            return "", f"I couldn't build that: {last}. Try describing it more simply."
        finally:
            shutil.rmtree(work, ignore_errors=True)

    def _finish(self, final: Path, folder: Path, description: str, info: dict, attempt: int) -> tuple[str, str]:
        rel = final.relative_to(self.props_dir).as_posix()
        meta = {"title": description, "author": "Alfred", "license": "made for you (no third-party licence)", "source": "blender-script",
                "script": "model.py", "file": rel, "made": time.strftime("%Y-%m-%d"), "triangles": info["triangles"], "parts": info["meshes"]}
        (folder / "credit.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
        with (self.props_dir / "CREDITS.md").open("a", encoding="utf-8") as fh:
            fh.write(f"- {description}: made by Alfred with Blender from a script, {meta['made']}, {rel}\n")
        note = " (fixed one mistake in the script on the second try)" if attempt == 2 else ""
        return rel, (f"Made {description!r}: {info['meshes']} parts, {info['triangles']:,} triangles, saved to {rel}{note}. "
                     "It is built from simple shapes, so say if you want it changed.")
