"""TEST-222A. Real WebView2 over the sole pinned 218A generated clock."""
from contextlib import ExitStack
from hashlib import file_digest
import json
import os
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from check import ROOT, files, require, sha, build, entry, run_folder
sys.path.insert(0, str(HERE.parent / "camera_window"))
from window import compile_window, inputs
from rl_library import digest, encode, write_new

FIXTURE = ROOT / ".local/218-archive/tmpxrxd5yw0/max"
FP = digest(b"TEST-218A synthetic timeline only")


def clock(pins):
    for d in (FIXTURE.parent.parent, FIXTURE.parent, FIXTURE):
        pins.enter_context(files.pin(d))
    archive = FIXTURE / "archive"
    proof = json.loads((ROOT / "docs/06-测试与验收/M1-机位历史分页.json").read_bytes())["maximum"]
    hashes = {}

    def protect(folder):
        pins.enter_context(files.pin(folder))
        for name in os.listdir(files.native(folder)):
            p = folder / name
            if files.native(p).is_dir():
                protect(p)
            elif p != archive / "writer.lock":
                handle = pins.enter_context(files._file(p))
                hashes[p.relative_to(archive).as_posix()] = file_digest(handle, "sha256").hexdigest()

    protect(archive)
    require(len(hashes) == 10 and hashes["commits/000000000002.json"] == proof["head"]
            and hashes["videos/" + FP + "/camera/" + proof["axis"] + ".axis"] == proof["axis"], "clock")
    for n in range(3):
        name = f"{n:012}.json"
        receipt = json.loads(files.read(archive / "receipts" / name, 1024))
        require(receipt["sha256"] == hashes["commits/" + name], "receipt")
    return hashes


def bridge(run):
    # Only the Python service uses the fixed archive as its working directory.
    # The profile and policy files must go to a fresh test folder.
    bootstrap = run / "Start.py"
    core = ROOT / "src/core"
    code = ("import os,sys\nos.chdir(" + repr(str(FIXTURE)) + ")\n"
            "sys.path.insert(0," + repr(str(core)) + ")\nfrom main import main\nsys.exit(main())\n")
    write_new(bootstrap, code.encode())
    runtime = run / "Runtime.cs"
    code = ('static class Runtime { internal const string Python = @"' + sys.executable +
            '", MainPath = @"' + str(bootstrap) + '"; }')
    write_new(runtime, code.encode())
    (run / "core").mkdir()
    return build(run, "RallyCore", [HERE.parent / "camera_desktop/SourceLauncher.cs", runtime], "core")


def main():
    entry()
    require(len(sys.argv) == 1, "arguments")
    with ExitStack() as pins:
        run = run_folder(pins, ROOT / ".local/222-clock")
        before = clock(pins)
        for name in ("max", "profile"):
            (run / name).mkdir()
            pins.enter_context(files.pin(run / name))
        sources = inputs()
        launcher = bridge(run)
        exe = compile_window(run)
        env = {k: os.environ[k] for k in ("SystemRoot", "WINDIR")}
        env.update(TEMP=str(run), TMP=str(run), PATH=str(Path(env["WINDIR"]) / "System32"))
        log = run / "clock.log"
        try:
            with log.open("xb") as output:
                result = subprocess.run([exe, "max", FP, FP], cwd=run, env=env,
                                        stdout=output, stderr=subprocess.STDOUT,
                                        stdin=subprocess.DEVNULL, timeout=185,
                                        creationflags=subprocess.CREATE_NO_WINDOW)
        finally:
            require(before == clock(pins), "clock changed")
        lines = log.read_text(encoding="ascii").splitlines()
        print(*lines[-4:], sep="\n")
        require(not result.returncode and lines[-1] == "PASS max", "window")
        row, = [s for s in lines if s.startswith("max cancel/cold/child/back_ms ")]
        values = [int(v) for v in row.split()[2:]]
        require(len(values) == 4 and min(values) >= 0 and inputs() == sources, "timings and inputs")
        record = dict(clock=digest(encode(before)), inputs=sources, launcher=sha(launcher), exe=sha(exe),
                      script=sha(Path(__file__)), milliseconds=values, log=sha(log))
        write_new(run / "passed.json", encode(record))
        print("OK", sha(run / "passed.json"))


if __name__ == "__main__":
    main()
