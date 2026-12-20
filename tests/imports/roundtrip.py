"""Task 109A. Real process, media tools, disposable source and persistent NTFS archive."""
import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from uuid import uuid4


ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT/".local/media-tests"
TEMP = ROOT/".local/109a-control"
PIN = "614cf24f83f9a0384efb3bbe0f9663f3b82b054ae9ee11987050581ed1e8eaec"


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def fixture():
    for info in sorted(FIXTURES.glob("EXP-011-*/verified.json")):
        if sha(info) == PIN:
            rows = json.loads(info.read_bytes())["cases"]
            files = {name:info.parent/row["path"] for name, row in rows.items()}
            assert all(sha(file) == rows[name]["sha256"] for name, file in files.items())
            return files
    raise ValueError("run EXP-011 first")


def key():
    return uuid4().hex


def decode_reply(raw):
    def unique(fields):
        result = dict(fields)
        if len(result) != len(fields):
            raise ValueError("duplicate reply field")
        return result

    def invalid(_):
        raise ValueError("non-integral reply value")

    return json.loads(raw.decode("utf-8"), object_pairs_hook=unique,
                      parse_float=invalid, parse_constant=invalid)


class Pipe:
    def __init__(self, command, directory, evidence):
        env = {k:os.environ[k] for k in ("WINDIR","SystemRoot")}
        env.update(TEMP=str(directory), TMP=str(directory), PATH=str(Path(env["WINDIR"])/"System32"))
        self.proc = subprocess.Popen(command, cwd=directory, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE, env=env, creationflags=subprocess.CREATE_NO_WINDOW)
        self.timer = threading.Timer(150, self.proc.kill)
        self.timer.start()
        self.archive = None
        self.rev = 0
        self.evidence = evidence

    def __enter__(self):
        return self

    def __exit__(self, kind, value, trace):
        try:
            out, err = self.proc.communicate(timeout=8)
            if kind is None:
                assert not err and not out and self.proc.returncode == 0
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.communicate(timeout=5)
            raise
        finally:
            self.timer.cancel()

    def call(self, op, body, tag=None, revision=None):
        opening = op == "archive.status"
        command = dict(v=1, op=op, id=tag or key(), archive=None if opening else self.archive,
                       rev=None if opening else self.rev if revision is None else revision, body=body)
        self.proc.stdin.write(json.dumps(command, separators=(",",":")).encode("ascii")+b"\n")
        self.proc.stdin.flush()
        raw = self.proc.stdout.readline(1048578)
        assert raw.endswith(b"\n") and len(raw) <= 1048577 and b"private" not in raw
        reply = decode_reply(raw)
        assert reply["id"] == command["id"]
        if opening:
            self.archive = reply["result"]["archive"]
            self.rev = reply["rev"]
        return reply

    def add(self, path, mode, expect, *, cancel=False):
        pick, op = key(), key()
        raw = base64.b64encode(str(path).encode()).decode()
        start = time.monotonic()
        sel = self.call("library.prepare", {"path":raw}, pick)
        assert sel["ok"] and sel["result"]["size"] == path.stat().st_size, sel.get("hint")
        assert base64.b64decode(sel["result"]["name"]).decode() == path.name
        body = dict(mode=mode, selection=pick, player=None)
        rev = self.rev
        outcome = self.call("library.import", body, op)
        phases = []
        while outcome["ok"] and outcome["result"]["state"] == "running":
            r = outcome["result"]
            if not phases or phases[-1] != r["phase"]:
                phases.append(r["phase"])
            assert 0 <= r["done"] <= r["total"]
            time.sleep(.08)
            outcome = self.call("library.cancel" if cancel else "library.progress", {"operation":op})
            cancel = False
        state = outcome["result"]["state"] if outcome["ok"] else outcome["hint"]
        self.evidence.append(dict(state=state, mode=mode, phases=phases,
                                  seconds=round(time.monotonic()-start,3)))
        print(self.evidence[-1],flush=True)
        assert state == expect and phases, outcome.get("error")
        if expect in ("added","duplicate"):
            assert outcome["result"]["fingerprint"] == sha(path)
            self.rev = outcome["rev"]
            replay = self.call("library.import", body, op, revision=rev)
            assert replay["result"] == outcome["result"] and replay["rev"] == self.rev
            conflict = self.call("library.import", dict(body,selection=key()), op, revision=rev)
            assert conflict["error"] == "CONFLICT"
        else:
            assert self.call("archive.status", {})["rev"] == rev


def check(command, base, report):
    files = fixture()
    output, source = base/"work", base/"private"
    output.mkdir()
    source.mkdir()
    first = source/"本机 选片.mp4"
    alias = source/"改名件.mp4"
    shutil.copy2(files["a"], first)
    shutil.copy2(files["c"], alias)
    with Pipe(command, output, report) as app:
        assert app.call("archive.status", {})["result"]["recordings"] == 0
        app.add(first,"managed","cancelled",cancel=True)
        app.add(first,"managed","added")
        assert sha(first) == sha(files["a"])
        app.add(alias,"reference","duplicate")
        assert first.stat().st_size == files["b"].stat().st_size
        # Replace only the test's own disposable file, never the fixed fixture.
        shutil.copy2(files["b"], first)
        app.add(first,"reference","added")
        assert sha(first) == sha(files["b"])
        page = app.call("library.query",dict(offset=0))["result"]
        assert page["recordings"] == len(page["rows"]) == 2
        identities = {r["fingerprint"]:r["mode"] for r in page["rows"]}
        assert identities == {sha(alias):"managed",sha(first):"reference"}
        assert sha(output/"archive/videos"/sha(alias)/"source.mp4") == sha(alias)
        assert not (output/"archive/videos"/sha(first)/"source.mp4").exists()
    with Pipe(command, output, report) as app:
        assert app.call("archive.status", {})["result"]["recordings"] == 2
        assert app.call("library.query",dict(offset=0))["result"] == page
    for file in (output/"archive").rglob("*.json"):
        assert b"private" not in file.read_bytes()


def selection_check(command, base, report):
    """Exercise both grants across a real process boundary, with no clock assumptions."""
    import ctypes

    sys.path.insert(0, str(ROOT/"src/core"))
    import rl_files as files
    import rl_ingest as ingest

    clips = fixture()
    assert sha(clips["a"]) != sha(clips["b"])
    output, source = base/"work", base/"private"
    output.mkdir()
    source.mkdir()
    path = source/"本机 选片.mp4"
    with Pipe(command, output, report) as app:
        assert app.call("archive.status", {})["result"]["recordings"] == 0
        empty = app.call("library.query", dict(offset=0))
        assert empty["result"]["rows"] == []
        for mode in ("managed", "reference"):
            shutil.copyfile(clips["a"], path)
            initial = ingest._snapshot(path)
            stamp = path.stat()
            assert sha(path) == sha(clips["a"])
            pick, op = key(), key()
            raw = base64.b64encode(str(path).encode()).decode()
            grant = app.call("library.prepare", dict(path=raw), pick)
            assert grant["ok"] and grant["result"]["size"] == stamp.st_size
            assert ingest._snapshot(path) == initial
            # Only this newly-created test file is writable. Neither fixture is touched.
            shutil.copyfile(clips["b"], path)
            os.utime(path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
            handle = files._open(str(path), 0x100, 0, None, files._OPEN_EXISTING, files._OPEN_REPARSE_POINT, None)
            assert handle != files._INVALID
            try:
                basic = ingest._Basic(changed=initial[5])
                assert ingest._set_info(handle, 0, ctypes.byref(basic), ctypes.sizeof(basic))
            finally:
                assert files._close(handle)
            assert ingest._snapshot(path) == initial and sha(path) == sha(clips["b"])
            request = dict(mode=mode, selection=pick, player=None)
            result = app.call("library.import", request, op)
            while result["ok"]:
                assert result["result"]["state"] == "running" and result["result"]["phase"] == "waiting"
                time.sleep(.04)
                result = app.call("library.progress", dict(operation=op))
            assert (result["error"], result["hint"], result["retry"]) == ("CONFLICT", "changed", False)
            assert app.call("library.import", request)["error"] == "DENIED"
            assert app.call("archive.status", {})["rev"] == empty["rev"]
            assert app.call("library.query", dict(offset=0))["result"] == empty["result"]
            assert not (output/"staging").exists()
            report.append(dict(mode=mode, sameMetadata=True, differentContent=True, rejected=result["hint"]))
        app.add(path, "reference", "added")
    with Pipe(command, output, report) as app:
        assert app.call("archive.status", {})["result"]["recordings"] == 1
        row, = app.call("library.query", dict(offset=0))["result"]["rows"]
        assert row["fingerprint"] == sha(clips["b"]) and row["mode"] == "reference"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--packaged",action="store_true")
    parser.add_argument("--selection", action="store_true", help="same metadata after prepare")
    args = parser.parse_args()
    if not __debug__:
        raise ValueError("assertions required")
    TEMP.mkdir(parents=True,exist_ok=True)
    base = Path(tempfile.mkdtemp(dir=TEMP,prefix="wire-"))
    print(base.relative_to(ROOT),flush=True)
    result = dict(script=sha(Path(__file__)), cases=[], status="started")
    if args.packaged:
        sys.path.insert(0,str(ROOT/"tools"))
        from bundle_check import verify_bundle
        apps = ROOT/"out/app"
        folder = apps/(apps/"current").read_text().strip()
        meta = verify_bundle(folder)
        result.update(build=meta["build"],manifest=sha(folder/"bundle.json"))
        command = [folder/"core/RallyCore.exe"]
    else:
        # Test harness only. Production uses the two pinned packaged executables.
        command = [sys.executable,"-I","-B","-X","utf8",Path(__file__).resolve(),"worker",
                   Path(shutil.which("ffprobe.exe")).parent]
    try:
        if args.selection:
            selection_check(command, base, result["cases"])
        else:
            check(command, base, result["cases"])
        if args.packaged:
            verify_bundle(folder,meta)
        result["status"] = "pass"
    finally:
        (base/"result.json").write_text(json.dumps(result,indent=2)+"\n",encoding="utf8",newline="\n")


if __name__ == "__main__":
    if sys.argv[1:2] == ["worker"]:
        sys.path.insert(0,str(ROOT/"src/core"))
        import rl_media
        from main import main as serve
        rl_media._BIN = Path(sys.argv[2])
        sys.argv = sys.argv[:1]
        sys.exit(serve())
    main()
