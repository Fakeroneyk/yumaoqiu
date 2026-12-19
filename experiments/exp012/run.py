"""EXP-012. Windows seekable preview output with no media paths in the child."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager, suppress
import ctypes as c
from ctypes import wintypes as w
import hashlib
import json
import msvcrt
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import tempfile
import threading

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests/timeline"))
import check as fixture
import rl_files as files
import rl_media as media
from rl_timeline import reader
from test_reader import BASE, locked, never, sequential


MANIFEST = "614cf24f83f9a0384efb3bbe0f9663f3b82b054ae9ee11987050581ed1e8eaec"
WINDOWS = {"a": (17, 137, 137137), "vfr": (0, 105, 300300), "hevc": (60, 180, 180180)}
_LOCAL = ROOT / ".local"
_AREA = _LOCAL / "exp012"
_CREATE_NEW = 1
_DELETE = 0x10000
_DELETE_ON_CLOSE = 0x04000000
_FILE_GENERIC_READ = 0x120089
_duplicate = files._bind("DuplicateHandle", w.BOOL, w.HANDLE, w.HANDLE, w.HANDLE,
                        c.POINTER(w.HANDLE), w.DWORD, w.BOOL, w.DWORD)
_self = files._bind("GetCurrentProcess", w.HANDLE)


@contextmanager
def stream(handle, mode):
    access = os.O_RDONLY if mode == "rb" else os.O_RDWR
    try:
        fd = msvcrt.open_osfhandle(handle, os.O_BINARY | os.O_NOINHERIT | access)
    except BaseException:
        files._close(handle)
        raise
    # Own the descriptor ourselves even if FileIO fails during construction.
    try:
        with os.fdopen(fd, mode, buffering=0, closefd=False) as file:
            yield file
    except BaseException:
        with suppress(OSError):
            os.close(fd)
        raise
    else:
        os.close(fd)


@contextmanager
def temporary(folder):
    # No sharing, no replacement, no follow-up lookup by name. A crash also
    # releases the file when the final process holding it exits.
    target = folder / ("clip-" + secrets.token_hex(16) + ".tmp")
    handle = files._open(str(files.native(target)), files._GENERIC_READ | files._GENERIC_WRITE |
                         _DELETE, 0, None, _CREATE_NEW, _DELETE_ON_CLOSE, None)
    if handle == files._INVALID:
        raise c.WinError(c.get_last_error())
    with stream(handle, "r+b") as dest:
        yield dest


@contextmanager
def readonly(output):
    proc = _self()
    result = w.HANDLE()
    if not _duplicate(proc, msvcrt.get_osfhandle(output.fileno()), proc, c.byref(result),
                      _FILE_GENERIC_READ, False, 0):
        raise c.WinError(c.get_last_error())
    with stream(result.value, "rb") as duplicate:
        yield duplicate


@contextmanager
def workspace():
    files.require_local(_AREA)
    with ExitStack() as stack:
        for folder in (*reversed(_AREA.parents), _AREA):
            if folder == Path(_AREA.anchor):
                continue
            if folder == _AREA:
                folder.mkdir(exist_ok=True)
            stack.enter_context(files.pin(folder))
        target = Path(tempfile.mkdtemp(dir=_AREA))
        stack.enter_context(files.pin(target))
        print(target.name, flush=True)
        yield target


def fixtures(stack):
    stack.enter_context(files.pin(BASE))
    for path in sorted(BASE.iterdir()):
        if re.fullmatch(r"EXP-011-[a-z0-9_]{8}", path.name):
            with files.pin(path):
                try:
                    data = files.read(path / "verified.json", 65536)
                except FileNotFoundError:
                    continue
                if hashlib.sha256(data).hexdigest() == MANIFEST:
                    stack.enter_context(files.pin(path))
                    return path, json.loads(data)["cases"]
    raise ValueError("synthetic inputs unavailable")


def arguments(start, end, mode):
    pacing = ["-re"] if mode == "interrupt" else []
    output = ["pipe:1"] if mode == "pipe" else ["-fd", "1", "fd:"]
    return ["-v", "error", "-xerror", "-nostdin", "-nostats", "-copyts", "-noautorotate",
            *pacing, *media._INPUT, "-map", "0:V:0", "-map_metadata", "-1", "-map_metadata:s", "-1",
            "-map_chapters", "-1", "-an", "-sn", "-dn", "-vf",
            f"trim=start_pts={start}:end_pts={end},setpts=PTS-STARTPTS,format=yuv420p",
            "-c:v", "libx264", "-threads:v", "1", "-preset", "veryfast", "-g", "30", "-bf", "0",
            "-enc_time_base:v", "1/60000", "-fps_mode:v", "passthrough",
            "-movie_timescale", "240000", "-video_track_timescale", "120000",
            "-stats_enc_pre:v", "pipe:2", "-stats_enc_pre_fmt:v", "{n} {pts} {ptsi} {tb} {tbi}",
            "-f", "mp4", *output]


def encode(source, dest, start, end, mode):
    source.seek(0)
    with media._tool("ffmpeg.exe", never) as exe, subprocess.Popen(
            [exe, *arguments(start, end, mode)], stdin=source, stdout=dest, stderr=subprocess.PIPE,
            env={"SystemRoot": os.environ["SystemRoot"]}, cwd=media._BIN, close_fds=True,
            creationflags=subprocess.CREATE_NO_WINDOW) as child:
        first = threading.Event()

        def collect():
            lines = []
            for _ in range(200):
                line = child.stderr.readline(257)
                if line == b"":
                    return b"".join(lines)
                if not line or len(line) > 256:
                    raise ValueError("invalid log line")
                lines.append(line)
                first.set()
            raise ValueError("oversize log")

        # Only the reader can observe EOF. Wait for its result so a late pipe
        # fault never turns an apparent complete prefix into success.
        with ThreadPoolExecutor(max_workers=1) as workers:
            try:
                log = workers.submit(collect)
                if mode == "interrupt":
                    assert first.wait(10) and child.poll() is None
                    child.kill()
                child.wait(20)
            finally:
                if child.poll() is None:
                    child.kill()
                child.wait()
            return child.returncode, log.result()


def expected_log(pts):
    return b"".join(f"{i} {p - pts[0]} {p} 1/60000 1/60000\n".encode() for i, p in enumerate(pts))


def accepted(exit_code, size, log, pts):
    return exit_code == 0 and size > 0 and log == expected_log(pts)


def digest(handle):
    handle.seek(0)
    return hashlib.file_digest(handle, "sha256").hexdigest()


def verify(preview, pts, end):
    assert not preview.writable()
    fingerprint = digest(preview)
    try:
        with reader.open_video(preview, "0" * 64, never):
            raise AssertionError("unexpected source")
    except media.IngestError as exc:
        assert exc.code == "CONFLICT"
    picks = [0, len(pts) // 2, len(pts) - 1]
    rgb = sequential(preview, picks, 320 * 180 * 3)
    with reader.open_video(preview, fingerprint, never) as clip:
        index = clip.index
        assert index.stream == 0 and index.time_base * 120000 == 1
        assert index.duration * 60000 == end - pts[0] and len(index) == len(pts)
        assert [index.key_at(i).pts for i in range(len(index))] == [2 * (p - pts[0]) for p in pts]
        for i in reversed(picks):
            assert clip.read(index.key_at(i)).rgb24 == rgb[i]
    assert digest(preview) == fingerprint
    return dict(preview=fingerprint, checked=picks, rgb=hashlib.sha256(b"".join(rgb.values())).hexdigest())


def attempt(source, folder, pts, end, mode):
    with ExitStack() as stack:
        with temporary(folder) as dest:
            code, log = encode(source, dest, pts[0], end, mode)
            size = dest.seek(0, 2)
            result = dict(mode=mode, exit=code, bytes=size, lines=len(log.splitlines()))
            if mode == "pipe":
                assert code and not size and b"non seekable output" in log
            elif mode == "interrupt":
                assert code and log.startswith(expected_log(pts).splitlines(keepends=True)[0])
            if mode != "fd":
                assert not accepted(code, size, log, pts)
                return result
            assert accepted(code, size, log, pts)
            for bad in (log + b"error\n", log.split(b"\n", 1)[1], log[:-1]):
                assert not accepted(0, size, bad, pts)
            assert not accepted(0, 0, log, pts) and not accepted(1, size, log, pts)
            result.update(stats=hashlib.sha256(log).hexdigest(), frames=len(pts))
            preview = stack.enter_context(readonly(dest))
        result.update(verify(preview, pts, end))
        return result


def main():
    if not __debug__ or media._SHA != fixture.PINS:
        raise RuntimeError("verification disabled")
    package = fixture.checked_bundle(fixture.current())
    media._BIN = package / "core/media"
    inputs = fixture.inputs() | {"experiments/exp012/run.py": fixture.digest(Path(__file__)),
                                 "experiments/exp012/test_handles.py": fixture.digest(Path(__file__).with_name("test_handles.py")),
                                 "tools/bundle_check.py": fixture.digest(ROOT / "tools/bundle_check.py")}
    report = dict(build=package.name, manifest=fixture.digest(package / "bundle.json"),
                  inputs=inputs, tools=fixture.PINS, synthetic=MANIFEST, cases=[], passed=False)
    with workspace() as folder, ExitStack() as stack:
        try:
            base, rows = fixtures(stack)
            for name, (first, stop, end) in WINDOWS.items():
                row = rows[name]
                pts = row["pts"][first:stop]
                with locked(base / row["path"]) as source:
                    assert digest(source) == row["sha256"]
                    for mode in (("pipe", "interrupt", "fd") if name == "a" else ("fd",)):
                        data = attempt(source, folder, pts, end, mode)
                        assert not list(folder.iterdir())
                        report["cases"].append(dict(data, name=name, cleaned=True, source=row["sha256"]))
                        print(name, mode, data["exit"], data["lines"], flush=True)
                    assert digest(source) == row["sha256"]
            assert fixture.checked_bundle(fixture.current()) == package
            assert fixture.digest(package / "bundle.json") == report["manifest"]
            assert all(fixture.digest(ROOT / p) == sha for p, sha in inputs.items())
            report["passed"] = True
        finally:
            report["residue"] = len(list(folder.iterdir()))
            output = folder / "result.json"
            with output.open("x", encoding="ascii", newline="\n") as f:
                f.write(json.dumps(report, indent=2, sort_keys=True) + "\n")
            print("result", fixture.digest(output), flush=True)


if __name__ == "__main__":
    main()
