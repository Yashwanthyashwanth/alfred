"""Old specular-glossiness materials (a Sketchfab Earth showed up as a plain white ball in the board's three.js r160)."""

import json
import struct
from pathlib import Path

from alfred.interface.models_online import SPEC_GLOSS, modernise_materials

BIN = b"\x01\x02\x03\x04" * 16


def glb(path: Path, doc: dict) -> bytes:
    js = json.dumps(doc, separators=(",", ":")).encode()
    js += b" " * (-len(js) % 4)
    data = (struct.pack("<4sII", b"glTF", 2, 12 + 8 + len(js) + 8 + len(BIN)) + struct.pack("<I4s", len(js), b"JSON") + js
            + struct.pack("<I4s", len(BIN), b"BIN\0") + BIN)
    path.write_bytes(data)
    return data


def read(path: Path) -> dict:
    data = path.read_bytes()
    assert data[:4] == b"glTF" and struct.unpack("<I", data[8:12])[0] == len(data)             # the header length is right
    n = struct.unpack("<I", data[12:16])[0]
    assert data[-len(BIN):] == BIN                                                             # the BIN chunk is untouched
    return json.loads(data[20:20 + n])


OLD = {"asset": {"version": "2.0"}, "extensionsUsed": [SPEC_GLOSS], "extensionsRequired": [SPEC_GLOSS],
       "materials": [{"name": "earth", "doubleSided": True, "extensions": {SPEC_GLOSS: {
           "diffuseFactor": [0.9, 0.8, 0.7, 1.0], "diffuseTexture": {"index": 0}, "glossinessFactor": 0.25, "specularFactor": [0, 0, 0]}}},
           {"name": "plain", "pbrMetallicRoughness": {"baseColorFactor": [1, 0, 0, 1]}}],
       "textures": [{"source": 0}], "images": [{"mimeType": "image/jpeg", "bufferView": 0}]}


def test_a_specular_glossiness_material_becomes_metallic_roughness_with_its_texture(tmp_path):
    p = tmp_path / "earth.glb"
    glb(p, json.loads(json.dumps(OLD)))
    assert modernise_materials(p) is True
    doc = read(p)
    mat = doc["materials"][0]
    assert mat["pbrMetallicRoughness"] == {"baseColorFactor": [0.9, 0.8, 0.7, 1.0], "baseColorTexture": {"index": 0},
                                           "metallicFactor": 0.0, "roughnessFactor": 0.75}      # roughness = 1 - glossiness
    assert "extensions" not in mat and "extensionsUsed" not in doc and "extensionsRequired" not in doc
    assert doc["materials"][1] == OLD["materials"][1] and doc["images"] == OLD["images"]       # other materials and images untouched
    assert modernise_materials(p) is False                                                     # nothing left to do


def test_other_extensions_are_kept_and_a_file_without_the_old_one_is_not_even_rewritten(tmp_path):
    doc = json.loads(json.dumps(OLD))
    doc["extensionsUsed"] = [SPEC_GLOSS, "KHR_texture_transform"]
    p = tmp_path / "a.glb"
    glb(p, doc)
    modernise_materials(p)
    assert read(p)["extensionsUsed"] == ["KHR_texture_transform"]
    clean = tmp_path / "clean.glb"
    before = glb(clean, {"asset": {"version": "2.0"}, "materials": [{"pbrMetallicRoughness": {}}]})
    mtime = clean.stat().st_mtime_ns
    assert modernise_materials(clean) is False and clean.read_bytes() == before and clean.stat().st_mtime_ns == mtime


def test_a_gltf_json_file_is_converted_too_and_junk_is_ignored(tmp_path):
    p = tmp_path / "m.gltf"
    p.write_text(json.dumps(OLD), encoding="utf-8")
    assert modernise_materials(p) is True
    doc = json.loads(p.read_text(encoding="utf-8"))
    assert doc["materials"][0]["pbrMetallicRoughness"]["baseColorTexture"] == {"index": 0} and "extensionsUsed" not in doc
    junk = tmp_path / "junk.glb"
    junk.write_bytes(b"not a glb at all")
    assert modernise_materials(junk) is False
    assert modernise_materials(tmp_path / "missing.glb") is False


def test_downloads_are_converted_when_downloaded_and_old_ones_when_the_board_opens(tmp_path):
    from alfred.interface.board import Board
    old = tmp_path / "props" / "downloads" / "sketchfab" / "earth-41fc" / "earth.glb"
    old.parent.mkdir(parents=True)
    glb(old, json.loads(json.dumps(OLD)))
    notes = []
    (tmp_path / "interface" / "barehands").mkdir(parents=True)
    (tmp_path / "interface" / "barehands" / "server.py").write_text("#", encoding="utf-8")
    b = Board(tmp_path / "interface", tmp_path / "props", on_action=notes.append)
    b.write_config()                                                                           # what opening the board does
    assert "extensionsUsed" not in read(old) and any("fixed the materials of earth.glb" in n for n in notes)
    b.write_config()
    assert len([n for n in notes if "fixed the materials" in n]) == 1                          # only once
