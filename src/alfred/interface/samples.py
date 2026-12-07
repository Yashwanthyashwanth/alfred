"""Three small sample props for the board, generated here (no download, no licence): a two-cylinder
engine and a rocket (solid, multi-part so "explode" has parts to part) and a tower for the hologram
folder. Written only into an empty props folder, and never over anything of yours."""

from __future__ import annotations

import json
import math
import struct
from pathlib import Path

import numpy as np

STEEL, ORANGE, DARK = (0.62, 0.65, 0.7), (0.95, 0.5, 0.1), (0.18, 0.2, 0.24)
RED, WHITE, BLUE = (0.85, 0.15, 0.12), (0.92, 0.93, 0.95), (0.2, 0.55, 0.95)
Q_X = (0.0, 0.0, math.sqrt(0.5), math.sqrt(0.5))        # turns a Y-axis cylinder to lie along X


def _quat_y(deg: float) -> tuple[float, float, float, float]:
    h = math.radians(deg) / 2
    return (0.0, math.sin(h), 0.0, math.cos(h))


def box(sx: float, sy: float, sz: float):
    """(positions, normals, triangles) of an axis-aligned box centred on the origin."""
    p, n, t = [], [], []
    for axis in range(3):
        for sign in (-1, 1):
            u, v = [a for a in range(3) if a != axis]
            base = len(p)
            for du, dv in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
                c = [0.0, 0.0, 0.0]
                c[axis], c[u], c[v] = sign * (sx, sy, sz)[axis] / 2, du * (sx, sy, sz)[u] / 2, dv * (sx, sy, sz)[v] / 2
                p.append(c)
                nn = [0.0, 0.0, 0.0]
                nn[axis] = float(sign)
                n.append(nn)
            order = (0, 1, 2, 0, 2, 3) if sign * ((-1) ** axis) > 0 else (0, 2, 1, 0, 3, 2)
            t += [base + i for i in order]
    return p, n, t


def cylinder(r: float, h: float, seg: int = 28, r_top: float | None = None):
    """A cylinder (or cone when r_top is 0) standing on the Y axis, centred on the origin."""
    rt = r if r_top is None else r_top
    p, n, t = [], [], []
    slope = (r - rt) / h
    for i in range(seg + 1):
        a = 2 * math.pi * i / seg
        c, s = math.cos(a), math.sin(a)
        nl = math.hypot(1.0, slope)
        p += [[r * c, -h / 2, r * s], [rt * c, h / 2, rt * s]]
        n += [[c / nl, slope / nl, s / nl]] * 2
    for i in range(seg):
        a, b = 2 * i, 2 * i + 1
        t += [a, a + 2, b, b, a + 2, b + 2]
    for y, rad, up in ((-h / 2, r, False), (h / 2, rt, True)):
        if rad <= 0:
            continue
        base = len(p)
        p.append([0.0, y, 0.0])
        n.append([0.0, 1.0 if up else -1.0, 0.0])
        for i in range(seg + 1):
            a = 2 * math.pi * i / seg
            p.append([rad * math.cos(a), y, rad * math.sin(a)])
            n.append([0.0, 1.0 if up else -1.0, 0.0])
        for i in range(seg):
            t += [base, base + 1 + i, base + 2 + i] if up else [base, base + 2 + i, base + 1 + i]
    return p, n, t


def build_glb(parts: list[dict]) -> bytes:
    """parts: {mesh: (pos, normal, tris), at: (x, y, z), rot: quaternion, color: rgb, metal: 0-1}."""
    blob = bytearray()
    views, accessors, meshes, nodes, materials = [], [], [], [], []

    def add(data: bytes, target: int) -> int:
        while len(blob) % 4:
            blob.append(0)
        views.append({"buffer": 0, "byteOffset": len(blob), "byteLength": len(data), "target": target})
        blob.extend(data)
        return len(views) - 1

    for i, part in enumerate(parts):
        pos, nor, tri = (np.array(part["mesh"][0], np.float32), np.array(part["mesh"][1], np.float32),
                         np.array(part["mesh"][2], np.uint16))
        flat = tri.reshape(-1, 3)                     # make every triangle face the way its normals point
        facing = np.einsum("ij,ij->i", np.cross(pos[flat[:, 1]] - pos[flat[:, 0]], pos[flat[:, 2]] - pos[flat[:, 0]]), nor[flat[:, 0]])
        flat[facing < 0] = flat[facing < 0][:, [0, 2, 1]]
        tri = flat.reshape(-1)
        a_pos = len(accessors)
        accessors.append({"bufferView": add(pos.tobytes(), 34962), "componentType": 5126, "count": len(pos), "type": "VEC3",
                          "min": pos.min(axis=0).tolist(), "max": pos.max(axis=0).tolist()})
        accessors.append({"bufferView": add(nor.tobytes(), 34962), "componentType": 5126, "count": len(nor), "type": "VEC3"})
        accessors.append({"bufferView": add(tri.tobytes(), 34963), "componentType": 5123, "count": len(tri), "type": "SCALAR"})
        materials.append({"pbrMetallicRoughness": {"baseColorFactor": [*part["color"], 1.0],
                                                    "metallicFactor": part.get("metal", 0.3), "roughnessFactor": 0.5}})
        meshes.append({"primitives": [{"attributes": {"POSITION": a_pos, "NORMAL": a_pos + 1}, "indices": a_pos + 2,
                                       "material": i}]})
        node = {"mesh": i, "translation": list(part["at"]), "name": part.get("name", f"part{i}")}
        if "rot" in part:
            node["rotation"] = list(part["rot"])
        nodes.append(node)
    doc = {"asset": {"version": "2.0", "generator": "alfred sample props"}, "scene": 0,
           "scenes": [{"nodes": list(range(len(nodes)))}], "nodes": nodes, "meshes": meshes, "materials": materials,
           "accessors": accessors, "bufferViews": views, "buffers": [{"byteLength": len(blob)}]}
    js = json.dumps(doc, separators=(",", ":")).encode()
    js += b" " * (-len(js) % 4)
    blob.extend(b"\0" * (-len(blob) % 4))
    return (struct.pack("<4sII", b"glTF", 2, 12 + 8 + len(js) + 8 + len(blob)) + struct.pack("<I4s", len(js), b"JSON") + js
            + struct.pack("<I4s", len(blob), b"BIN\0") + bytes(blob))


def engine() -> bytes:
    parts = [dict(name="block", mesh=box(0.8, 0.35, 0.4), at=(0, 0.175, 0), color=DARK, metal=0.6),
             dict(name="head", mesh=box(0.8, 0.1, 0.4), at=(0, 0.75, 0), color=STEEL, metal=0.8),
             dict(name="crankshaft", mesh=cylinder(0.05, 1.1), at=(0, 0.1, 0), rot=Q_X, color=STEEL, metal=0.9),
             dict(name="flywheel", mesh=cylinder(0.2, 0.06), at=(0.6, 0.1, 0), rot=Q_X, color=DARK, metal=0.7)]
    for i, x in enumerate((-0.2, 0.2)):
        parts += [dict(name=f"liner{i}", mesh=cylinder(0.11, 0.35), at=(x, 0.525, 0), color=STEEL, metal=0.8),
                  dict(name=f"piston{i}", mesh=cylinder(0.085, 0.14), at=(x, 0.5, 0), color=ORANGE, metal=0.5),
                  dict(name=f"sparkplug{i}", mesh=cylinder(0.025, 0.14), at=(x, 0.87, 0), color=WHITE, metal=0.1)]
    for i, (x, z) in enumerate(((-0.35, -0.15), (0.35, -0.15), (-0.35, 0.15), (0.35, 0.15))):
        parts.append(dict(name=f"bolt{i}", mesh=cylinder(0.025, 0.05, 8), at=(x, 0.825, z), color=DARK, metal=0.9))
    return build_glb(parts)


def rocket() -> bytes:
    parts = [dict(name="body", mesh=cylinder(0.15, 0.7), at=(0, 0.55, 0), color=WHITE, metal=0.2),
             dict(name="nose", mesh=cylinder(0.15, 0.3, r_top=0.0), at=(0, 1.05, 0), color=RED, metal=0.3),
             dict(name="window", mesh=cylinder(0.05, 0.03, 16), at=(0, 0.75, 0.15), rot=(math.sqrt(0.5), 0, 0, math.sqrt(0.5)),
                  color=BLUE, metal=0.9),
             dict(name="nozzle", mesh=cylinder(0.1, 0.12, r_top=0.06), at=(0, 0.14, 0), color=DARK, metal=0.7)]
    for i in range(3):
        a = math.radians(120 * i)
        parts.append(dict(name=f"fin{i}", mesh=box(0.22, 0.3, 0.025), at=(0.2 * math.sin(a), 0.3, 0.2 * math.cos(a)),
                          rot=_quat_y(math.degrees(a) + 90), color=RED, metal=0.3))
    return build_glb(parts)


def tower() -> bytes:
    parts = [dict(name=f"level{i}", mesh=box(0.9 - 0.2 * i, 0.22, 0.9 - 0.2 * i), at=(0, 0.11 + 0.24 * i, 0), color=BLUE, metal=0.5)
             for i in range(4)]
    parts.append(dict(name="spire", mesh=cylinder(0.12, 0.45, 4, r_top=0.0), at=(0, 1.2, 0), color=BLUE, metal=0.5))
    return build_glb(parts)


def write_samples(props_dir: Path) -> list[Path]:
    """Create the sample props if the folder holds no models or pictures yet. Never overwrites."""
    props_dir = Path(props_dir)
    if props_dir.is_dir() and any(p.suffix.lower() in (".glb", ".gltf", ".png", ".jpg", ".jpeg", ".webp") for p in props_dir.rglob("*")):
        return []
    out = []
    for rel, make in (("models/sample_engine.glb", engine), ("models/sample_rocket.glb", rocket), ("holo/sample_tower.glb", tower)):
        p = props_dir / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(make())
        out.append(p)
    return out
