"""TEST-222. Actual StudioWindow and current-source core, isolated synthetic archives only."""
from contextlib import ExitStack, chdir, closing
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from uuid import uuid4
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent/"camera_desktop"))
from host import ROOT, CSC, bridge, build, entry, files, require, sha
from compile_host import SDK, SDK_SHA
from seed import seed, detached, fixtures
from legacy_check import snapshot
from rl_archive import Archive
from rl_library import digest, encode, read_json, write_new

AREA = ROOT/".local/222-window"
MANIFEST = ROOT/"src/launcher/app.manifest"
WEB = [ROOT/"src/ui"/name for name in ("index.html", "app.css", "app.js")]
INTERRUPTS = ("shutdown", "disconnect")


def desktop():
    return sorted((ROOT/"src/desktop").glob("*.cs")) + sorted((ROOT/"src/launcher").glob("*.cs"))


def inputs():
    paths = [*desktop(), *WEB, MANIFEST, Path(__file__), HERE/"WindowTests.cs",
             *(ROOT/"tests"/name for name in (
                 "camera_desktop/SourceLauncher.cs", "camera_desktop/host.py", "camera_desktop/compile_host.py",
                 "camera_host/seed.py", "camera_archive/fixtures.py", "camera_history_compat/legacy_check.py",
                 "camera_history/test_journal.py"))]
    for name in ("src/core", "components/rl_camera", "components/rl_camera_history",
                 "components/rl_camera_store", "components/rl_timeline"):
        paths.extend((ROOT/name).glob("*.py"))
    return {p.relative_to(ROOT).as_posix(): sha(p) for p in paths}


def compile_window(run):
    raw = SDK.read_bytes()
    require(sha256(raw).hexdigest() == SDK_SHA, "WebView2 SDK")
    refs = ["System.Drawing.dll", "System.Windows.Forms.dll"]
    with ZipFile(BytesIO(raw)) as sdk:
        for name in ("Microsoft.Web.WebView2.Core.dll", "Microsoft.Web.WebView2.WinForms.dll"):
            with (run/name).open("xb") as lib:
                lib.write(sdk.read("lib/net462/"+name))
            refs.append(name)
        with (run/"WebView2Loader.dll").open("xb") as loader:
            loader.write(sdk.read("runtimes/win-x64/native/WebView2Loader.dll"))
    return build(run, "WindowTests", ["/main:WindowTests", "/win32manifest:"+str(MANIFEST),
                 *("/r:"+name for name in refs), *("/resource:"+str(f)+","+f.name for f in WEB),
                 *desktop(), HERE/"WindowTests.cs"])


# Only the two interruption cases use this launcher. Let the real service
# dispatch the real request first. At its running reply wait for input EOF,
# not a guessed delay. Never output the held bytes, a fake reply or an ID.
GATE = '''
import json
from pathlib import Path
import sys
from main import main, serve

work = Path.cwd()
if work.parent != Path(__file__).parent.parent or work.name not in ("shutdown", "disconnect"):
    raise RuntimeError("wrong isolated archive")
held = work.parent/(work.name+".held")
eof = work.parent/(work.name+".eof")
if held.exists():
    if not eof.exists():
        raise RuntimeError("prior connection still active")
    sys.exit(main())


class Request:
    def readline(self, size):
        line = sys.stdin.buffer.readline(size)
        self.message = json.loads(line) if line else None
        return line


class Reply:
    def write(self, data):
        req = source.message
        if req["op"] != "camera.history":
            return sys.stdout.buffer.write(data)
        answer = json.loads(bytes(data))
        if (req["rev"] != 16 or req["body"] != dict(fingerprint=first, view="events",
                event=None, offset=0, limit=4) or answer["id"] != req["id"] or not answer["ok"]
                or answer["result"] != dict(state="running", phase="waiting", done=0, total=0)):
            raise RuntimeError("not the expected real query")
        with held.open("xb") as proof:
            proof.write(b"running")
        if sys.stdin.buffer.read(1):
            raise RuntimeError("second command before EOF")
        with eof.open("xb") as proof:
            proof.write(b"closed")
        raise BrokenPipeError

    def flush(self):
        sys.stdout.buffer.flush()


source = Request()
try:
    serve(source, Reply())
except BrokenPipeError:
    if not eof.exists():
        raise
'''


def interruption_bridge(folder, first):
    bootstrap = folder/"Gated.py"
    prefix = "import sys\nsys.path.insert(0,"+repr(str(ROOT/"src/core"))+")\nfirst="+repr(first)+"\n"
    write_new(bootstrap, (prefix+GATE).encode())
    runtime = folder/"Runtime.cs"
    code = ('static class Runtime { internal const string Python = @"'+sys.executable+
            '", MainPath = @"'+str(bootstrap)+'"; }')
    write_new(runtime, code.encode())
    (folder/"core").mkdir()
    return build(folder, "RallyCore", [HERE.parent/"camera_desktop/SourceLauncher.cs", runtime], "core")


def single(work, source, fp, managed):
    # Old reference vs. a new camera-capable archive with a managed copy.
    item = dict(fingerprint=fp, name=source.name, source=str(source), size=source.stat().st_size,
                mode="reference", staged=None)
    if managed:
        part = work/"staging"/fp/"source.part"
        part.parent.mkdir(parents=True)
        payload = files.read(source, 1048576)
        require(digest(payload) == fp, "managed input")
        write_new(part, payload)
        item.update(mode="managed", staged=str(part))
    with chdir(work), closing(Archive(create_camera=managed)) as db:
        rev, status = db.status()
        require(rev == 0 and not status["readOnly"], "single seed")
        op = uuid4().hex
        rev, result = db.library_commit(status["archive"], rev, op, digest(op.encode()), item, lambda: False)
        require(rev == 1 and result["fingerprint"] == fp and result["mode"] == item["mode"], "single row")


def corrupt_copy(work, fp):
    folder = work/"archive"/"videos"/fp/"camera"
    axis, = [name for name in os.listdir(files.native(folder)) if name.endswith(".axis")]
    path = folder/axis
    with files.native(path).open("r+b") as stream:
        require(stream.read(8) == b"RLAXIS01", "synthetic axis")
        stream.seek(0)
        stream.write(b"S")


def privacy(work):
    archive = read_json(work/"archive/manifest.json")[0]["archive"]
    data = ("RLP1"+archive).encode("ascii") + bytes([1])+bytes(32)
    name = "privacy/"+archive+".rlp"
    return {name: digest(data+sha256(data).digest()), name+".initialized": digest(b"")}


def check_files(work, mode, before, after, second):
    # Only the writer's first privacy initialization is expected. One stale
    # case makes exactly one intentional, independent B annotation.
    expected = before | privacy(work)
    if mode == "advance":
        item = digest(encode(dict(fingerprint=second, version=0, labels=dict(session="a", opponent="", goal=""))))
        name = f"archive/videos/{second}/items/{item}.json"
        require(after.get(name) == item and after.keys()-expected.keys() == {
            name, "archive/commits/000000000017.json", "archive/receipts/000000000017.json"
        } and expected.items() <= after.items(), "only one B annotation")
    else:
        require(expected == after, "unexpected file change")
    # A new writer must obtain the real lease. Replay must not repair any bytes.
    with chdir(work), closing(Archive()) as db:
        rev, info = db.status()
        count = 1 if mode in ("unsupported", "empty") else 2
        require(not info["readOnly"] and info["recordings"] == count and
                rev == (1 if count == 1 else 17 if mode == "advance" else 16), "reopened archive")
    require(snapshot(work) == after, "replay changed archive")


def trial(run, exe, mode, work, first, second, evidence):
    before = snapshot(work)
    if mode in ("offline", "broken", "advance", "reopen", *INTERRUPTS):
        require(sum(k.startswith("archive/") for k in before) == 54 and
                not (work/"origins").exists(), "detached inventory")
    env = {k: os.environ[k] for k in ("SystemRoot", "WINDIR")}
    env.update(TEMP=str(run), TMP=str(run), PATH=str(Path(env["WINDIR"])/"System32"))
    result = dict(case=mode, before=digest(encode(before)), passed=False)
    evidence.append(result)
    with (run/(mode+".log")).open("xb") as log:
        proc = subprocess.run([exe, mode, first, second], cwd=run, env=env, stdin=subprocess.DEVNULL,
                              stdout=log, stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW,
                              timeout=150)
    lines = (run/(mode+".log")).read_text("ascii").splitlines()
    after = snapshot(work)
    result.update(code=proc.returncode, log=sha(run/(mode+".log")), after=digest(encode(after)))
    print(mode, proc.returncode, *lines[-2:], flush=True)
    require(proc.returncode == 0 and lines and lines[-1] == "PASS "+mode, "window "+mode)
    if mode in INTERRUPTS:
        require((run/(mode+".held")).read_bytes() == b"running" and
                (run/(mode+".eof")).read_bytes() == b"closed", "query and EOF")
        event, = [s.split() for s in lines if s.startswith(mode+" held EOF closed ")]
        expected = ("normal",) if mode == "shutdown" else ("CHANNEL", "CORE")
        require(len(event) == 7 and event[4] in expected and event[5] == "exit_ms" and
                event[6].isdecimal(), "exit diagnostic")
        result.update(held=True, eof=True, diagnostic=event[4], exit_ms=int(event[6]))
    check_files(work, mode, before, after, second)
    result.update(passed=True, files=len(after))


def main():
    entry()
    require(len(sys.argv) == 1 and sys.platform == "win32", "Windows, no arguments")
    with ExitStack() as pins:
        for directory in (ROOT, AREA.parent, AREA):
            if directory == AREA:
                directory.mkdir(exist_ok=True)
            pins.enter_context(files.pin(directory))
        run = Path(tempfile.mkdtemp(dir=AREA))
        pins.enter_context(files.pin(run))
        print(run.name, flush=True)

        def folder(name):
            path = run/name
            path.mkdir()
            pins.enter_context(files.pin(path))
            return path

        data = dict(inputs=inputs(), compiler=sha(CSC), sdk=SDK_SHA, trials=[], passed=False)
        try:
            launcher = bridge(run)
            exe = compile_window(run)
            data.update(bridge=sha(launcher), test=sha(exe))
            folder("profile")
            live = folder("live")
            _, rev, first, second = seed(live)
            (source, a), (_, b) = fixtures.sources(pins)
            require((rev, first, second) == (16, a.fingerprint, b.fingerprint), "pinned sources")
            data.update(sources=[first, second])
            baseline = snapshot(live)
            gate = folder("gated")
            relay = interruption_bridge(gate, first)
            gated = compile_window(gate)
            data.update(interruption_bridge=sha(relay), interruption_test=sha(gated),
                        interruption_script=sha(gate/"Gated.py"))
            for mode in ("offline", "reopen", "advance", "broken", "unsupported", "empty", *INTERRUPTS):
                if mode == "reopen":
                    work = run/"offline"
                else:
                    work = folder(mode)
                    if mode in ("unsupported", "empty"):
                        single(work, source, first, mode == "empty")
                    else:
                        detached(live, work)
                        if mode == "broken":
                            corrupt_copy(work, first)
                trial(run, gated if mode in INTERRUPTS else exe, mode, work, first, second, data["trials"])
            require(snapshot(live) == baseline and inputs() == data["inputs"] and
                    sha(launcher) == data["bridge"] and sha(exe) == data["test"] and
                    sha(relay) == data["interruption_bridge"] and sha(gated) == data["interruption_test"] and
                    sha(gate/"Gated.py") == data["interruption_script"], "changed fixture or build")
            data.update(passed=True)
        finally:
            write_new(run/"result.json", encode(data))
            print("result", sha(run/"result.json"), flush=True)


if __name__ == "__main__":
    main()
