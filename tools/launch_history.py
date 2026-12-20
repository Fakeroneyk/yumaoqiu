"""Read-only recognition of completed launch checks in local Windows test trees."""
from collections import Counter
from contextlib import ExitStack
from dataclasses import dataclass
import hashlib
import json
import os
import re
import stat

from bundle_check import unique, verify_bundle
import rl_files as fs
from rl_wire import decode


BUILD = r"[0-9a-f]{12}"
NAMES = r"(?:首次 启动|故障副本)-[a-z0-9_]{8}"
CASES = (
    "01_bundle", "01_reject_extra_before_start", "02_isolated_core", "03_desktop",
    "04_incomplete_distribution", "05_against_live_writer_and_corrupt_archive",
    "06_extra_components_and_environment_overrides", "07_runtime_notices_and_asset_names",
    "08_bad_privacy_record_preserves_archive", "09_native_confirmation_and_second_window",
)
NOTICE = "licenses/WebView2-NOTICE.txt"
CORE = "core/RallyCore.exe"


class Skip(Exception):
    pass


REJECT = (Skip, OSError, fs.UnsafePath, TypeError, KeyError, ValueError, AttributeError, RecursionError)


def check(ok):
    if not ok:
        raise Skip


def pin(stack, path):
    stack.enter_context(fs.pin(path))
    return path


def marker(stack, path):
    stream = stack.enter_context(fs._file(path))
    data = stream.read((1 << 20) + 1)
    check(len(data) <= 1 << 20)
    return data


def digest(data):
    return hashlib.sha256(data).hexdigest()


@dataclass(frozen=True)
class Proof:
    folder: str
    name: str
    build: str
    start: int
    end: int
    log_hash: str
    manifest: str | None


def read_proof(stack, local, folder, name):
    desktop = folder == "m0-runs"
    check(folder in ("m0-runs", "builds") and re.fullmatch(r"tmp[a-z0-9_]{8}" if desktop else BUILD, name))
    parent = pin(stack, pin(stack, local / folder) / name)
    path = parent / ("launch.log" if desktop else "preflight.log")
    data = marker(stack, path)
    lines = data.decode("utf8").splitlines()
    check(len(lines) == 15 and lines[10:12] == ["", "-" * 70] and
          re.fullmatch(r"Ran 10 tests in [0-9]+\.[0-9]+s", lines[12]) and
          lines[13:] == ["", "OK" if desktop else "OK (skipped=7)"])
    for i, case in enumerate(CASES):
        result = "ok" if desktop or i < 3 else "skipped 'explicit Windows desktop test required'"
        check(lines[i] == f"test_{case} (__main__.Bundle.test_{case}) ... {result}")
    build, manifest = name, None
    if desktop:
        report = json.loads(marker(stack, parent / "result.json").decode("utf8"),
                            object_pairs_hook=unique, parse_float=str)
        build, manifest = report["build"], report["manifest"]
        check(re.fullmatch(BUILD, build) and re.fullmatch(r"[a-f0-9]{64}", manifest))
        check(report["desktop"] is True and report["status"] in ("pass", "failed") and
              type(report["failed"]) is list and "launch" not in report["failed"])
        launch, = [item for item in report["checks"] if item["test"] == "launch"]
        check(type(launch["exit"]) is int and launch["exit"] == 0 and launch["sha256"] == digest(data))
    info = path.lstat()
    return Proof(folder, name, build, info.st_birthtime_ns, info.st_mtime_ns, digest(data), manifest)


def proofs(stack, local):
    for folder in ("builds", "m0-runs"):
        try:
            names = os.listdir(pin(stack, local / folder))
        except FileNotFoundError:
            continue
        for name in names:
            try:
                yield read_proof(stack, local, folder, name)
            except REJECT:
                continue


def stamp(path):
    info = path.lstat()
    check(not info.st_file_attributes & (stat.FILE_ATTRIBUTE_REPARSE_POINT | stat.FILE_ATTRIBUTE_OFFLINE | 0x440000))
    return max(info.st_birthtime_ns, info.st_mtime_ns)


def identify(stack, local, name, pins):
    """Use only actual child names and fixed test layouts to locate the pair."""
    check(re.fullmatch(NAMES, name))
    run = pin(stack, pin(stack, local / "launch") / name)
    layout = set(os.listdir(run))
    if name.startswith("故障副本-"):
        check(layout == {"羽迹 离线"})
        kind = "restored"
    else:
        temp = pin(stack, run / "temp")
        if "羽迹 离线" not in layout:
            check(not os.listdir(temp) and len(layout) == 2 and "temp" in layout)
            kind = "01"
        else:
            check(os.listdir(temp) == ["RallyLens-Diagnostic"])
            diag = pin(stack, temp / "RallyLens-Diagnostic")
            check(decode(marker(stack, diag / "status.json")) == {"code": "RESOURCE"})
            other = layout - {"temp", "羽迹 离线"}
            contents = set(os.listdir(diag))
            if contents == {"status.json", "work", "browser"}:
                check(other in (set(), {"%SystemDrive%"}))
                for folder in (diag / "work", diag / "browser", *(run / key for key in other)):
                    pin(stack, folder)
                kind = "06"
            else:
                check(contents == {"status.json"})
                if other:
                    check(other == {"@app.js", "unlisted.txt", "extra-dir", "WebView2-NOTICE.txt"})
                    check(not os.listdir(pin(stack, run / "extra-dir")))
                    for key in ("@app.js", "unlisted.txt"):
                        check(marker(stack, run / key) == b"not part of the build")
                kind = "07" if other else "04"
    home = run if kind == "01" else pin(stack, run / "羽迹 离线")
    build, = (layout - {"temp"}) if home == run else os.listdir(home)
    check(re.fullmatch(BUILD, build))
    client = pin(stack, home / build)
    media = pin(stack, pin(stack, client / "core") / "media")
    check(set(os.listdir(media)) == pins.keys())
    data = marker(stack, client / "bundle.json")
    check(decode(data)["build"] == build)
    modified = max(stamp(p) for p in (run, home, client, media, *(media / key for key in pins)))
    return "history-" + kind, modified, media, run.lstat().st_birthtime_ns, digest(data)


def match(identity, logs):
    group, modified, media, born, manifest = identity
    proof, = [p for p in logs if p.build == media.parent.parent.name and p.start <= born <= p.end]
    check(modified <= proof.end and (proof.manifest == manifest if proof.folder == "m0-runs"
                                    else group in ("history-restored", "history-01")))
    return proof


def inventory(local, pins):
    found = []
    with ExitStack() as stack:
        try:
            names = sorted(os.listdir(pin(stack, local / "launch")))
        except FileNotFoundError:
            return
        logs = list(proofs(stack, local))
        for name in names:
            try:
                with ExitStack() as files:
                    identity = identify(files, local, name, pins)
                    proof = match(identity, logs)
                    group, modified, media = identity[:3]
                    found.append((group, modified, name, "launch", media, proof))
            except REJECT:
                continue
    counts = Counter((item[0], item[5]) for item in found)
    for item in found:
        if counts[item[0], item[5]] == 1:
            yield item


def walk(stack, base, tools, end=None):
    """Pin the entire tree. Leave candidate tools for the exclusive handle check."""
    todo = [base]
    files, folders = {}, set()
    while todo:
        for path in todo.pop().iterdir():
            key = path.relative_to(base).as_posix()
            modified = stamp(path)
            check(end is None or modified <= end)
            if stat.S_ISDIR(path.lstat().st_mode):
                check(len(path.relative_to(base).parts) <= 12 and len(folders) < 256)
                folders.add(key)
                todo.append(pin(stack, path))
            else:
                check(len(files) < 512)
                files[key] = None if key in tools else stack.enter_context(fs._file(path))
    return files, folders


def verify(stack, root, local, pins, item):
    group, modified, name, category, expected, proof = item
    check(category == "launch")
    identity = identify(stack, local, name, pins)
    check(identity[:3] == (group, modified, expected))
    check(match(identity, proofs(stack, local)) == proof)
    media = identity[2]
    client = media.parent.parent
    app = pin(stack, pin(stack, pin(stack, root / "out") / "app") / client.name)
    _, dirs = walk(stack, app, set())
    meta = verify_bundle(app)
    check(digest(marker(stack, app / "bundle.json")) == identity[4])
    original = meta["files"]
    tools = {"core/media/" + key for key in pins}
    check(all(original["core/media/" + key] == value[1] for key, value in pins.items()))
    required = dict(original)
    required["bundle.json"] = identity[4]
    if group == "history-01":
        check("core/unlisted.txt" not in required)
        required["core/unlisted.txt"] = digest(b"extra")
    if group == "history-06":
        check("core/extra.dll" not in required)
        required["core/extra.dll"] = digest(b"unexpected")
    if group == "history-07":
        check(digest(marker(stack, client.parents[1] / "WebView2-NOTICE.txt")) == original[NOTICE])
        required[NOTICE] = digest(b"damaged")
    files, actual = walk(stack, client, tools, proof.end)
    check(actual == dirs and files.keys() == required.keys())
    for key, stream in files.items():
        if key in tools:
            continue
        if key == CORE and group == "history-04":
            data = stream.read(32 << 20)
            check(not stream.read(1) and data.endswith(b"altered") and digest(data[:-7]) == original[key])
        else:
            check(hashlib.file_digest(stream, "sha256").hexdigest() == required[key])
    return media, dict(build=client.name, manifest=identity[4], evidence=proof.log_hash,
                       run=f"{proof.folder}/{proof.name}")
