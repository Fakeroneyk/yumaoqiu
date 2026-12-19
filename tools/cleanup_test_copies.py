"""Retire only duplicate FFmpeg tools in completed, disposable Windows test copies."""
from contextlib import ExitStack, contextmanager
from ctypes import wintypes as w
import ctypes
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import time
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src/core"))
sys.path.insert(0, str(ROOT / "tools"))
from bundle_check import unique, verify_bundle
import rl_files as fs
from rl_wire import decode

LOCAL = ROOT / ".local"
SOURCE = ROOT / "out/app/3899847a1add/core/media"
PINS = {
    "ffmpeg.exe": (224073216, "0458a1c186b23ba7adc9bcfca30d9e681f1ea6d81bd9f7ea957dd7bc9b0e3a0c"),
    "ffprobe.exe": (223869440, "758afd32f3c739f1e3d8befaf3af5bc26d375631504d56d8d230e17e9ac2b0fb"),
}
RUNS = {"launch": r"首次 启动-[a-z0-9_]{8}", "offline": r"tmp[a-z0-9_]{8}",
        "109a-control": r"window-[a-z0-9_]{8}"}
BUILD = r"[0-9a-f]{12}"
AGE = 3600
STREAMS = fs._bind("GetFileInformationByHandleEx", w.BOOL, w.HANDLE, ctypes.c_int, w.LPVOID, w.DWORD)
DISPOSITION = fs._bind("SetFileInformationByHandle", w.BOOL, w.HANDLE, ctypes.c_int, w.LPVOID, w.DWORD)


class Skip(Exception):
    pass


def check(ok):
    if not ok:
        raise Skip


def pin(stack, path):
    stack.enter_context(fs.pin(path))
    return path


def marked(run):
    return ".keep" in {name.lower() for name in os.listdir(run)}


def marker(stack, path):
    stream = stack.enter_context(fs._file(path))
    data = stream.read((1 << 20) + 1)
    check(len(data) <= 1 << 20)
    return data


def label(stack, run, category):
    """Return a category and pinned copy root; never use report paths."""
    check(not marked(run))
    if category == "launch":
        temp = pin(stack, run / "temp")
        diag = pin(stack, temp / "RallyLens-Diagnostic")
        status = decode(marker(stack, diag / "status.json"))
        check(status.get("code") == "OK" and type(status.get("recordings")) is int and status["recordings"] == 0)
        if "client" in os.listdir(run):
            client = pin(stack, run / "client")
            stack.enter_context(fs._file(client / "PrivacyWindow.exe"))
            return "privacy", client
        home = pin(stack, run / "羽迹 离线")
        names = os.listdir(home)
        check(len(names) == 1 and re.fullmatch(BUILD, names[0]))
        client = pin(stack, home / names[0])
        check(decode(marker(stack, client / "bundle.json"))["build"] == names[0])
        return "desktop", client

    client = pin(stack, run / "client")
    if category == "offline":
        # Measurement reports include fractional milliseconds. Keep them distinct from integer status fields.
        report = json.loads(marker(stack, run / "report.json").decode("utf8"),
                            object_pairs_hook=unique, parse_float=str, parse_constant=str)
        check(report["status"] == "sampled" and
              [a["phase"] for a in report["runs"]] == ["first", "reopen", "privacy", "restore"] and
              [a["exit"] for a in report["runs"]] == [[0], [0], [0, 0], [0]] and
              all(type(a["residual"]) is int and a["residual"] == 0 and
                  all(type(code) is int for code in a["exit"]) for a in report["runs"]))
        group = "offline"
    else:
        report = decode(marker(stack, run / "result.json"))
        check(report["status"] == "pass" and
              [a["action"] for a in report["runs"]] == ["import", "reopen"] and
              all(a["passed"] is True and type(a["code"]) is int and a["code"] == 0 for a in report["runs"]))
        group = "window"
    check(re.fullmatch(BUILD, report["build"]) and re.fullmatch(r"[a-f0-9]{64}", report["manifest"]))
    app = pin(stack, pin(stack, pin(stack, ROOT / "out") / "app") / report["build"])
    check(hashlib.sha256(marker(stack, app / "bundle.json")).hexdigest() == report["manifest"])
    return group, client


@contextmanager
def candidate(category, name):
    check(category in RUNS and re.fullmatch(RUNS[category], name))
    with ExitStack() as stack:
        parent = pin(stack, LOCAL / category)
        run = pin(stack, parent / name)
        group, client = label(stack, run, category)
        media = pin(stack, pin(stack, client / "core") / "media")
        check(set(os.listdir(media)) == PINS.keys())
        stamps = []
        for path in (run, client, media, *(media / key for key in PINS)):
            info = path.lstat()
            check(not info.st_file_attributes & (stat.FILE_ATTRIBUTE_REPARSE_POINT | stat.FILE_ATTRIBUTE_OFFLINE))
            stamps.extend((info.st_birthtime_ns, info.st_mtime_ns))
        yield group, max(stamps), media


def inventory():
    groups = {}
    for category in RUNS:
        try:
            with fs.pin(LOCAL / category):
                names = os.listdir(LOCAL / category)
        except FileNotFoundError:
            continue
        for name in sorted(names):
            try:
                with candidate(category, name) as (group, stamp, media):
                    groups.setdefault(group, []).append((stamp, name, category, media))
            except (Skip, OSError, fs.UnsafePath, TypeError, KeyError, ValueError, AttributeError):
                continue
    cutoff = time.time_ns() - AGE * 1_000_000_000
    for group, items in groups.items():
        latest = max(item[0] for item in items)
        for stamp, name, category, path in items:
            if stamp < min(cutoff, latest):
                yield group, stamp, name, category, path


def locked_copy(stack, path, apply):
    size, digest = PINS[path.name]
    access = fs._GENERIC_READ | (0x10000 if apply else 0)  # DELETE
    handle = fs._open(str(fs.native(path)), access, 0, None, fs._OPEN_EXISTING, fs._OPEN_REPARSE_POINT, None)
    if handle == fs._INVALID:
        raise ctypes.WinError(ctypes.get_last_error())
    stream = stack.enter_context(fs._stream(handle))
    info = fs._Info()
    check(fs._info(handle, ctypes.byref(info)) and info.links == 1 and
          info.flags & ~0xa0 == 0 and ((info.high << 32) | info.low) == size)
    streams = ctypes.create_string_buffer(4096)
    check(STREAMS(handle, 7, streams, len(streams)) and streams.raw[:8] == bytes(4) + (14).to_bytes(4, "little")
          and streams.raw[24:38] == "::$DATA".encode("utf-16-le"))
    check(hashlib.file_digest(stream, "sha256").hexdigest() == digest)
    return handle


def record(log, **item):
    log.write(json.dumps(item, ensure_ascii=False) + "\n")
    log.flush()
    os.fsync(log.fileno())


def retire(item, log):
    group, stamp, name, category, expected = item
    with candidate(category, name) as (kind, current, media), ExitStack() as stack:
        check((kind, current, media) == (group, stamp, expected))
        if group == "desktop":
            client = media.parent.parent
            app = pin(stack, pin(stack, pin(stack, ROOT / "out") / "app") / client.name)
            verify_bundle(client, decode(marker(stack, app / "bundle.json")))
        handles = {k: locked_copy(stack, media / k, log is not None) for k in PINS}
        check(not marked(LOCAL / category / name))
        if log is None:
            return
        relative = media.relative_to(LOCAL).as_posix()
        record(log, verified=relative, group=group)
        for key, handle in handles.items():
            delete = ctypes.c_ubyte(1)
            if not DISPOSITION(handle, 4, ctypes.byref(delete), ctypes.sizeof(delete)):
                raise ctypes.WinError(ctypes.get_last_error())
    record(log, retired=relative)


def main(apply):
    if Path.cwd() != ROOT or not sys.flags.isolated or not sys.dont_write_bytecode:
        raise SystemExit("Run from the project root with python -I -B -X utf8.")
    fs.require_local(ROOT)
    with ExitStack() as stack:
        for path in (*reversed(ROOT.parents), ROOT, LOCAL):
            if path != Path(ROOT.anchor):
                pin(stack, path)
        items = list(inventory())
        print("apply" if apply else "preview", "older sets", len(items), flush=True)
        if not items:
            return
        for path in (ROOT / "out", ROOT / "out/app", SOURCE.parent.parent, SOURCE.parent, SOURCE):
            pin(stack, path)
        for key, (size, digest) in PINS.items():
            stream = stack.enter_context(fs._file(SOURCE / key))
            check(os.fstat(stream.fileno()).st_size == size and hashlib.file_digest(stream, "sha256").hexdigest() == digest)
        log = None
        if apply:
            logs = LOCAL / "maintenance"
            logs.mkdir(exist_ok=True)
            pin(stack, logs)
            path = logs / (uuid4().hex + ".jsonl")
            log = stack.enter_context(path.open("x", encoding="utf8", newline="\n"))
            record(log, source=SOURCE.relative_to(ROOT).as_posix(), pins=PINS, started=time.time_ns())
            print("receipt", path.name, flush=True)
        counts = {}
        free = shutil.disk_usage(ROOT).free
        skipped = 0
        for item in items:
            try:
                retire(item, log)
            except (Skip, OSError, fs.UnsafePath, TypeError, KeyError, ValueError, AttributeError) as exc:
                skipped += 1
                if log:
                    record(log, skipped=item[1:4], reason=type(exc).__name__)
                continue
            group = item[0]
            counts[group] = counts.get(group, 0) + 1
        summary = dict(sets=counts, skipped=skipped, bytes=sum(counts.values()) * sum(v[0] for v in PINS.values()),
                       free_delta=shutil.disk_usage(ROOT).free - free)
        if log:
            record(log, finished=time.time_ns(), **summary)
        print(json.dumps(summary))


if __name__ == "__main__":
    if sys.argv[1:] not in ([], ["--apply"]):
        raise SystemExit("Optional argument: --apply")
    main(bool(sys.argv[1:]))
