"""Pack the offline viewer. Only --fetch can download the pinned dependencies."""
import argparse
import base64
import hashlib
import json
from pathlib import Path
import tarfile
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "components/rl_live"
DEPS = ROOT / ".local/deps/live"
FILES = {
    "hash-wasm.tgz": (
        "https://registry.npmjs.org/hash-wasm/-/hash-wasm-4.12.0.tgz",
        "1db32a125fb46177932ec8ac438d3cd8214ebdfaccb5d6611b657d88eb586f92", 530236),
    "vision.tgz": (
        "https://registry.npmjs.org/@mediapipe/tasks-vision/-/tasks-vision-0.10.21.tgz",
        "343736570f433c0100ffc360dbe70f09cc502a5fc573f5cd95954692edc9cfde", 6164925),
    "pose.task": (
        "https://storage.googleapis.com/mediapipe-models/pose_landmarker/pose_landmarker_lite/float16/1/pose_landmarker_lite.task",
        "59929e1d1ee95287735ddd833b19cf4ac46d29bc7afddbbf6753c459690d574a", 5777746),
}


def b64(data):
    return base64.b64encode(data).decode("ascii")


def check_path(path):
    if path.resolve() != path or path.is_symlink() or path.is_junction():
        raise ValueError("unexpected linked path")


def dependency(name, fetch):
    path = DEPS / name
    check_path(path)
    url, sha, size = FILES[name]
    missing = not path.exists()
    if missing:
        if not fetch:
            raise FileNotFoundError("Run tools/build_live.py --fetch first")
        with urllib.request.urlopen(url, timeout=90) as response:
            data = response.read(size + 1)
    else:
        with path.open("rb") as src:
            data = src.read(size + 1)
    if len(data) != size or hashlib.sha256(data).hexdigest() != sha:
        raise ValueError("dependency differs: " + name)
    if missing:
        DEPS.mkdir(exist_ok=True, parents=True)
        with path.open("xb") as out:
            out.write(data)
    return data


def assets(fetch=False):
    import io
    payload = {"model": b64(dependency("pose.task", fetch))}
    with tarfile.open(fileobj=io.BytesIO(dependency("hash-wasm.tgz", fetch)), mode="r:gz") as pkg:
        # Only the streaming SHA-256 implementation, with its MIT notice.
        notice = pkg.extractfile("package/LICENSE").read()
        library = pkg.extractfile("package/dist/sha256.umd.min.js").read()
        payload["digest"] = b64(b"/*\n" + notice + b"\n*/\n" + library +
                                b"\n;" + text("digest.js").encode())
    with tarfile.open(fileobj=io.BytesIO(dependency("vision.tgz", fetch)), mode="r:gz") as pkg:
        for key, item in [("vision", "vision_bundle.cjs"), ("loader", "wasm/vision_wasm_internal.js"),
                          ("wasm", "wasm/vision_wasm_internal.wasm")]:
            payload[key] = b64(pkg.extractfile("package/" + item).read())
    return payload


def text(name):
    return (SRC / name).read_text(encoding="utf8")


def pack(fetch=False):
    data = assets(fetch)
    data["worker"] = b64((text("focus.js") + "\n;" + text("worker.js")).encode())
    data["shuttle"] = b64(text("shuttle.js").encode())
    data["timeline"] = b64(text("frame-index.js").encode())
    script = "'use strict';\nconst offline=" + json.dumps(data, separators=(",", ":")) + ";\n"
    script += "\n;\n".join(text(name + ".js") for name in ["form", "focus", "notes", "correct", "compare", "pair", "step", "app"])
    if "</script" in script.lower():
        raise ValueError("script end")
    page = text("index.html").replace("__STYLES__", text("live.css"))
    page = page.replace("__SCRIPT_HASH__", b64(hashlib.sha256(script.encode()).digest()))
    page = page.replace("__APP__", script)
    return page.encode("utf8")


def build(fetch=False):
    data = pack(fetch)
    version = hashlib.sha256(data).hexdigest()
    folder = ROOT / "out/live" / version[:12]
    check_path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / "RallyLens.html"
    check_path(target)
    if not target.exists():
        with target.open("xb") as f:
            f.write(data)
    if target.read_bytes() != data:
        raise ValueError("output differs")
    print(target.relative_to(ROOT).as_posix())


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--fetch", action="store_true")
    build(parser.parse_args().fetch)
