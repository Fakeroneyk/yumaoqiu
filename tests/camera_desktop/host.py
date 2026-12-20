"""Compile the real C#5 protocol, pipe owner and isolated source bridge."""
from contextlib import ExitStack
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT/p) for p in ("src/core", "tests/camera_host", "tests/camera_history_compat")]
import rl_files as files

CSC = Path(os.environ["WINDIR"])/"Microsoft.NET/Framework64/v4.0.30319/csc.exe"
AREA = ROOT/".local/220-desktop"
SOURCES = [ROOT/"src/desktop"/(name+".cs") for name in (
    "DesktopProtocol", "HistoryProtocol", "ImportProtocol", "CoreClient",
    "CameraPage", "CameraProtocol", "CameraClient")]


def require(ok, label):
    if not ok:
        raise AssertionError(label)


def sha(file):
    return sha256(file.read_bytes()).hexdigest()


def fresh(stack):
    for p in (ROOT, AREA.parent, AREA):
        if p == AREA:
            p.mkdir(exist_ok=True)
        stack.enter_context(files.pin(p))
    run = Path(tempfile.mkdtemp(dir=AREA))
    stack.enter_context(files.pin(run))
    print("batch", run.name, flush=True)
    return run


def execute(run, name, cmd, data=b"", timeout=60):
    try:
        result = subprocess.run(cmd, input=data, cwd=run, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                timeout=timeout, creationflags=subprocess.CREATE_NO_WINDOW)
    except subprocess.TimeoutExpired as exc:
        with (run/(name+".log")).open("xb") as log:
            log.write((exc.stdout or b"")+(exc.stderr or b"")+b"timeout")
        raise
    with (run/(name+".log")).open("xb") as log:
        log.write(result.stdout+result.stderr)
    require(not result.returncode and not result.stderr, name)
    return result.stdout.decode("ascii").splitlines()


def build(run, name, sources, subdir=None):
    target = (run/subdir if subdir else run)/(name+".exe")
    execute(run, name+"-compile", [CSC, "/nologo", "/platform:x64", "/langversion:5", "/utf8output",
                                  "/codepage:65001", "/warnaserror", "/out:"+str(target), *sources])
    return target


def bridge(run):
    src = run/"Runtime.cs"
    with src.open("x", encoding="utf8") as out:
        out.write('static class Runtime { internal const string Python = @"+PY+", MainPath = @"+SRC+"; }'
                  .replace("+PY+", sys.executable).replace("+SRC+", str(ROOT/"src/core/main.py")))
    (run/"core").mkdir()
    return build(run, "RallyCore", [HERE/"SourceLauncher.cs", src], "core")


def entry():
    require(Path.cwd() == ROOT and sys.flags.isolated and sys.flags.dont_write_bytecode
            and sys.flags.utf8_mode and sys.warnoptions == ["error"] and __debug__, "launcher")


if __name__ == "__main__":
    entry()
    with ExitStack() as pins:
        work = fresh(pins)
        probe = build(work, "Probe", [*SOURCES, HERE/"Probe.cs"])
        launcher = bridge(work)
        print(json.dumps({"compiler": sha(CSC), "probe": sha(probe), "launcher": sha(launcher)}))
