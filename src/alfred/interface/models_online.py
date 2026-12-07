"""Find and download free 3D models for the board.

Sources: Sketchfab (huge; search is open, downloads need your free API token in `.env` as SKETCHFAB_TOKEN)
and Poly Haven (CC0, no account). Nothing is downloaded until a result is picked by number. Every download is
saved under `<props>/downloads/<source>/<model>/` with a `credit.json` next to it and a line in
`<props>/CREDITS.md` (title, author, licence, link), because most licences ask for credit.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import time
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

import httpx

USER_AGENT = "Alfred-personal-assistant/1.0"
SKETCHFAB = "https://api.sketchfab.com/v3"
POLYHAVEN = "https://api.polyhaven.com"
TOKEN_ENV = "SKETCHFAB_TOKEN"
STOP = {"a", "an", "the", "of", "and", "for", "me", "model", "3d", "some", "please", "my", "to", "make", "show", "find"}
ALLOWED_EXT = {".gltf", ".glb", ".bin", ".jpg", ".jpeg", ".png", ".webp", ".ktx2", ".txt", ".md"}


@dataclass
class Result:
    n: int
    source: str                     # "sketchfab" | "polyhaven"
    id: str
    title: str
    author: str
    license: str
    faces: int
    size_mb: float
    page: str                       # the model's web page, for credit
    meta: dict = field(default_factory=dict)
    thumb: str = ""                 # a small preview picture (https URL), when the site gives one

    def line(self) -> str:
        size = (f", {self.size_mb:.0f} MB" if self.size_mb >= 1 else ", under 1 MB") if self.size_mb else ""
        return f"{self.n}. {self.title} - {self.faces:,} faces{size}, {self.license}, by {self.author} ({self.source})"


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40] or "model"


SPEC_GLOSS = "KHR_materials_pbrSpecularGlossiness"


def modernise_materials(path: Path) -> bool:
    """Rewrite old specular-glossiness materials as plain metallic-roughness ones. The board's three.js (r160) no longer reads
    that extension, so such a model (a Sketchfab Earth, say) showed up as a plain white ball even though its texture is in the
    file. diffuse -> base colour, roughness = 1 - glossiness, metallic 0 (the specular part is dropped). Works on .glb and
    .gltf, touches only the JSON part, and leaves a file that doesn't use it alone. True when the file was changed."""
    import json
    import struct
    try:
        if path.suffix.lower() == ".gltf":
            raw = path.read_text(encoding="utf-8")
            if SPEC_GLOSS not in raw:
                return False
            doc, rest = json.loads(raw), None
        else:
            with path.open("rb") as fh:
                head = fh.read(20)
                if head[:4] != b"glTF" or head[16:20] != b"JSON":
                    return False
                js = fh.read(struct.unpack("<I", head[12:16])[0])
                if SPEC_GLOSS.encode() not in js:
                    return False
                doc, rest = json.loads(js), fh.read()          # `rest` = the BIN chunk header and data, untouched
    except (OSError, ValueError, struct.error):
        return False
    for mat in doc.get("materials", []):
        ext = (mat.get("extensions") or {}).pop(SPEC_GLOSS, None)
        if ext is None:
            continue
        pbr = mat.setdefault("pbrMetallicRoughness", {})
        if "diffuseFactor" in ext:
            pbr["baseColorFactor"] = ext["diffuseFactor"]
        if "diffuseTexture" in ext:
            pbr["baseColorTexture"] = ext["diffuseTexture"]
        pbr["metallicFactor"] = 0.0
        pbr["roughnessFactor"] = round(min(1.0, max(0.0, 1.0 - float(ext.get("glossinessFactor", 1.0)))), 3)
        if not mat["extensions"]:
            del mat["extensions"]
    for key in ("extensionsUsed", "extensionsRequired"):
        if key in doc:
            doc[key] = [e for e in doc[key] if e != SPEC_GLOSS]
            if not doc[key]:
                del doc[key]
    body = json.dumps(doc, separators=(",", ":")).encode()
    if rest is None:
        path.write_text(body.decode(), encoding="utf-8")
        return True
    body += b" " * (-len(body) % 4)
    out = struct.pack("<4sII", b"glTF", 2, 12 + 8 + len(body) + len(rest)) + struct.pack("<I4s", len(body), b"JSON") + body + rest
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(out)
    tmp.replace(path)
    return True


def _pick_thumb(model: dict) -> str:
    """The smallest Sketchfab thumbnail that is at least 200 px wide (else the largest)."""
    images = sorted(((model.get("thumbnails") or {}).get("images") or []), key=lambda i: i.get("width", 0))
    big = [i for i in images if i.get("width", 0) >= 200]
    pick = big[0] if big else (images[-1] if images else {})
    return pick.get("url", "")


def _words(query: str) -> list[str]:
    out = []
    for w in re.findall(r"[a-z0-9]+", query.lower()):
        if w not in STOP and len(w) > 1:
            out.append(w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w)
    return out


class OnlineModels:
    def __init__(self, props_dir: Path, max_faces: int = 150_000, max_mb: float = 120.0, client: httpx.Client | None = None):
        self.props_dir = Path(props_dir)
        self.max_faces = max_faces
        self.max_mb = max_mb
        self.http = client or httpx.Client(timeout=30, follow_redirects=True, headers={"User-Agent": USER_AGENT})
        self.results: list[Result] = []
        self.last_query = ""
        self._ph: tuple[float, dict] | None = None

    # ---- search ---------------------------------------------------------------------------------------

    @staticmethod
    def token() -> str:
        return os.environ.get(TOKEN_ENV, "").strip()

    def _polyhaven_assets(self) -> dict:
        if self._ph is None or time.time() - self._ph[0] > 3600:
            r = self.http.get(f"{POLYHAVEN}/assets", params={"t": "models"})
            r.raise_for_status()
            self._ph = (time.time(), r.json())
        return self._ph[1]

    def _search_polyhaven(self, query: str, limit: int) -> list[Result]:
        words = _words(query)
        if not words:
            return []
        scored = []
        for aid, a in self._polyhaven_assets().items():
            name = f"{aid} {a.get('name', '')}".lower()
            tags = " ".join(a.get("tags", []) + a.get("categories", [])).lower()
            score = sum(2 * bool(re.search(rf"\b{re.escape(w)}", name)) + bool(re.search(rf"\b{re.escape(w)}", tags)) for w in words)
            if score >= 2 * len(words) - (len(words) > 1):          # every word at least in the name, or nearly
                scored.append((score, a.get("download_count", 0), aid, a))
        scored.sort(key=lambda s: (-s[0], -s[1]))
        return [Result(0, "polyhaven", aid, a.get("name", aid), ", ".join(a.get("authors", {})) or "Poly Haven", "CC0 (public domain)",
                       int(a.get("polycount", 0)), 0.0, f"https://polyhaven.com/a/{aid}", thumb=a.get("thumbnail_url", ""))
                for _, _, aid, a in scored[:limit]]

    def _search_sketchfab(self, query: str, limit: int) -> list[Result]:
        r = self.http.get(f"{SKETCHFAB}/search", params={"type": "models", "q": query, "downloadable": "true", "count": limit * 3,
                                                          "max_face_count": self.max_faces})
        r.raise_for_status()
        out = []
        for m in r.json().get("results", []):
            glb = (m.get("archives") or {}).get("glb") or (m.get("archives") or {}).get("gltf") or {}
            mb = (glb.get("size") or 0) / 1e6
            if (mb and mb > self.max_mb) or not m.get("faceCount"):       # too big, or no real mesh (0 faces)
                continue
            out.append(Result(0, "sketchfab", m["uid"], m.get("name", "model"), (m.get("user") or {}).get("displayName") or "unknown",
                              (m.get("license") or {}).get("label", "licence unknown"), int(m.get("faceCount") or 0), mb,
                              m.get("viewerUrl", f"https://sketchfab.com/3d-models/{m['uid']}"), thumb=_pick_thumb(m)))
            if len(out) >= limit:
                break
        return out

    def search(self, query: str, limit: int = 4) -> str:
        """Top results from both sites (numbered); the numbers are what download() takes."""
        self.last_query = query
        found: list[Result] = []
        notes = []
        try:
            found += self._search_polyhaven(query, 1)             # CC0 and needs no account: first, when it has the thing
        except (httpx.HTTPError, ValueError):
            notes.append("Poly Haven didn't answer")
        try:
            found += self._search_sketchfab(query, limit - len(found))
        except (httpx.HTTPError, ValueError):
            notes.append("Sketchfab didn't answer")
        if len(found) < limit:
            try:
                more = [r for r in self._search_polyhaven(query, limit) if r.id not in {x.id for x in found}]
                found += more[: limit - len(found)]
            except (httpx.HTTPError, ValueError):
                pass
        for i, r in enumerate(found[:limit], 1):
            r.n = i
        self.results = found[:limit]
        if not self.results:
            return f"I found no free downloadable models for {query!r}" + (f" ({'; '.join(notes)})." if notes else ".")
        out = "Free models found:\n" + "\n".join(r.line() for r in self.results)
        if any(r.source == "sketchfab" for r in self.results) and not self.token():
            out += f"\n(Sketchfab downloads need your free API token as {TOKEN_ENV} in Alfred's .env file; Poly Haven works without one.)"
        return out + "\nTell me which number to download."

    def fetch_thumbs(self, folder: Path) -> dict[int, str]:
        """Save each result's preview picture into `folder` (emptied first). Returns {result number: file name}; a picture that
        cannot be fetched, is too big or is not an image is simply left out."""
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir(parents=True, exist_ok=True)
        stamp, out = int(time.time()), {}
        for r in self.results:
            if not r.thumb.startswith("https://"):
                continue
            try:
                resp = self.http.get(r.thumb)
            except httpx.HTTPError:
                continue
            kind = resp.headers.get("content-type", "")
            if resp.status_code != 200 or not kind.startswith("image/") or len(resp.content) > 400_000:
                continue
            name = f"{stamp}-{r.n}" + (".png" if "png" in kind else ".webp" if "webp" in kind else ".jpg")
            (folder / name).write_bytes(resp.content)
            out[r.n] = name
        return out

    # ---- download -------------------------------------------------------------------------------------

    def download(self, n: int) -> tuple[str, str]:
        """Download result `n`. Returns (path relative to the props folder or '', message for the user)."""
        pick = next((r for r in self.results if r.n == int(n)), None)
        if pick is None:
            return "", "There is no such result; search first, then pick one of the numbers."
        try:
            rel = self._polyhaven(pick) if pick.source == "polyhaven" else self._sketchfab(pick)
        except PermissionError as e:
            return "", str(e)
        except (httpx.HTTPError, OSError, ValueError, KeyError, zipfile.BadZipFile) as e:
            return "", f"The download failed: {e}"
        modernise_materials(self.props_dir / rel)                     # so the board draws its colours, not a white ball
        self._credit(pick, rel)
        return rel, f"Downloaded {pick.title} ({pick.license}, by {pick.author}) to {rel}."

    def _fetch(self, url: str, dest: Path, limit_bytes: int, md5: str = "") -> int:
        if not url.startswith("https://"):
            raise ValueError("refusing a non-https download")
        dest.parent.mkdir(parents=True, exist_ok=True)
        h, got = hashlib.md5(), 0
        tmp = dest.with_suffix(dest.suffix + ".part")
        try:
            with self.http.stream("GET", url) as r:
                r.raise_for_status()
                with tmp.open("wb") as fh:
                    for chunk in r.iter_bytes(1 << 16):
                        got += len(chunk)
                        if got > limit_bytes:
                            raise PermissionError(f"That model is bigger than my {self.max_mb:.0f} MB limit.")
                        h.update(chunk)
                        fh.write(chunk)
            if md5 and h.hexdigest() != md5:
                raise ValueError(f"checksum mismatch for {dest.name}")
            tmp.replace(dest)
        finally:
            tmp.unlink(missing_ok=True)
        return got

    def _polyhaven(self, r: Result) -> str:
        files = self.http.get(f"{POLYHAVEN}/files/{r.id}")
        files.raise_for_status()
        gltf = files.json()["gltf"]
        def parts_of(res: str):
            e = gltf[res]["gltf"]
            return [(e["url"], f"{r.id}.gltf", e.get("md5", ""), e.get("size", 0))] + [
                (v["url"], rel, v.get("md5", ""), v.get("size", 0)) for rel, v in e.get("include", {}).items()]
        # the sharper 2k textures when they are a reasonable size, else 1k (or whatever the smallest is)
        order = [k for k in ("2k", "1k") if k in gltf] + [k for k in gltf if k not in ("2k", "1k")]
        res = next((k for k in order if sum(p[3] for p in parts_of(k)) <= self.max_mb * 0.5e6), order[-1] if order else "")
        parts = parts_of(res)
        total = sum(p[3] for p in parts)
        if total > self.max_mb * 1e6:
            raise PermissionError(f"That model is {total / 1e6:.0f} MB, over my {self.max_mb:.0f} MB limit.")
        folder = self.props_dir / "downloads" / "polyhaven" / r.id
        for url, rel, md5, _ in parts:
            target = (folder / rel).resolve()
            if folder.resolve() not in target.parents:
                raise ValueError("unsafe file path in the download")
            self._fetch(url, target, int(self.max_mb * 1e6), md5)
        return (folder / f"{r.id}.gltf").relative_to(self.props_dir).as_posix()

    def _sketchfab(self, r: Result) -> str:
        token = self.token()
        if not token:
            raise PermissionError(f"Sketchfab needs your free API token: add {TOKEN_ENV}=... to Alfred's .env file "
                                  "(sketchfab.com > Settings > Password & API), restart Alfred, and ask again. "
                                  "A Poly Haven model downloads without one.")
        info = self.http.get(f"{SKETCHFAB}/models/{r.id}/download", headers={"Authorization": f"Token {token}"})
        if info.status_code in (401, 403):
            raise PermissionError("Sketchfab refused the token or this model isn't downloadable with it.")
        info.raise_for_status()
        data = info.json()
        kind = "glb" if data.get("glb") else "gltf"
        url = data[kind]["url"]
        folder = self.props_dir / "downloads" / "sketchfab" / f"{slug(r.title)}-{r.id[:8]}"
        limit = int(self.max_mb * 1e6)
        if kind == "glb":
            dest = folder / f"{slug(r.title)}.glb"
            self._fetch(url, dest, limit)
            return dest.relative_to(self.props_dir).as_posix()
        archive = folder / "download.zip"
        self._fetch(url, archive, limit)
        try:
            main = self._unzip(archive, folder, limit * 3)
        finally:
            archive.unlink(missing_ok=True)
        return main.relative_to(self.props_dir).as_posix()

    @staticmethod
    def _unzip(archive: Path, folder: Path, max_bytes: int) -> Path:
        """Extract only model files, refusing paths that escape the folder and decompression bombs."""
        root = folder.resolve()
        main = None
        with zipfile.ZipFile(archive) as z:
            if sum(i.file_size for i in z.infolist()) > max_bytes:
                raise PermissionError("The unpacked model would be too large.")
            for info in z.infolist():
                if info.is_dir() or Path(info.filename).suffix.lower() not in ALLOWED_EXT:
                    continue
                target = (folder / info.filename).resolve()
                if root not in target.parents:
                    raise ValueError("unsafe file path in the download")
                target.parent.mkdir(parents=True, exist_ok=True)
                with z.open(info) as src, target.open("wb") as dst:
                    dst.write(src.read())
                if target.suffix.lower() in (".gltf", ".glb") and (main is None or len(target.parts) < len(main.parts)):
                    main = target
        if main is None:
            raise ValueError("the download had no .gltf or .glb file")
        return main

    def _credit(self, r: Result, rel: str) -> None:
        """Remember where it came from and under which licence (most licences ask for credit)."""
        info = {"title": r.title, "author": r.author, "license": r.license, "source": r.source, "url": r.page,
                "file": rel, "downloaded": time.strftime("%Y-%m-%d")}
        (self.props_dir / rel).parent.joinpath("credit.json").write_text(json.dumps(info, indent=2), encoding="utf-8")
        with (self.props_dir / "CREDITS.md").open("a", encoding="utf-8") as fh:
            fh.write(f"- {r.title} by {r.author}, {r.license}, {r.page} (downloaded {info['downloaded']}, {rel})\n")
