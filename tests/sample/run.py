"""109B3b d08.1–6. Serial, synthetic component integration on Windows."""
from contextlib import ExitStack
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests/sample"))
from session_group import BUILD, MANIFEST, checked_bundle, files, fixture

AREA = ROOT / ".local/109b3b-runs"
FLAGS = ["-I", "-B", "-X", "utf8", "-W", "error"]
# name, script + optional module, expected tests, local subreport area
GROUPS = (
    ("span", "sample/test_span.py", 6, None),
    ("route", "sample/test_route.py", 5, None),
    ("mapping", "sample/test_mapping.py", 9, None),
    ("audio", "sample/test_audio.py", 13, None),
    ("capture", "sample/test_capture.py", 14, None),
    ("render", "sample/test_render.py", 10, "109b3b-render"),
    ("live", "sample/test_live.py", 3, None),
    ("old-audio", "audio/test_window.py", 13, None),
    ("old-map", "preview/run.py", 9, "preview-tests"),
    ("old-sound", "clip/test_sound.py", 6, "017h-sound"),
    ("old-writer", "clip/test_writer.py", 12, "017h-writer"),
    ("old-clip", "clip/test_clip.py", 8, "clip-tests"),
    ("old-session", "sample/session_group.py test_session", 11, "109b3b-session"),
    ("old-media", "sample/session_group.py test_media", 4, "109b3b-session"),
    ("old-tools", "sample/session_group.py test_tools", 15, "109b3b-session"),
)


def inputs():
    paths = [ROOT / name for name in (
        "tools/bundle_check.py", "components/rl_sample.py", "components/rl_capture.py",
        "tests/inspection/media_cases.py", "tests/relink/test_relink.py", "tests/audio/test_window.py",
        "docs/06-测试与验收/M1-受控预览集成.json", "docs/07-算法实验/EXP-014.json",
        "experiments/exp012/run.py", "experiments/exp013/run.py",
        "experiments/exp014/run.py", "experiments/exp014/sound.py", "experiments/exp014/sources.py")]
    for folder in ("src/core", "components/rl_audio", "components/rl_clip", "components/rl_preview",
                   "components/rl_session", "components/rl_timeline", "tests/sample", "tests/session",
                   "tests/clip", "tests/timeline", "tests/preview"):
        paths.extend(sorted((ROOT / folder).glob("*.py")))
    return {p.relative_to(ROOT).as_posix(): fixture.digest(p) for p in paths}


def check_report(group, area, count, output, before):
    name = output.splitlines()[0]
    if not re.fullmatch(r"tmp[a-z0-9_]{8}", name):
        raise ValueError("output directory")
    folder = ROOT / ".local" / area / name
    report = folder / "result.json"
    sha = fixture.digest(report)
    body = json.loads(report.read_bytes())
    expected = {"result.json"}
    if group == "old-map":
        # 017D deliberately retains three encoded MP4s and their encoder logs.
        if set(body["synthetic"]) != {"a", "vfr", "hevc"}:
            raise ValueError("preview fixtures")
        for stem, row in body["synthetic"].items():
            for ext, key in ((".mp4", "preview"), (".stats", "stats_sha256")):
                output_name = stem + ext
                if fixture.digest(folder / output_name) != row[key]:
                    raise ValueError("preview fixture changed")
                expected.add(output_name)
    if ({p.name for p in folder.iterdir()} != expected or body["tests"] != count or body["stable"] is not True
            or body["tools"] != fixture.PINS or not body["inputs"]
            or any(before[k] != v for k, v in body["inputs"].items())):
        raise ValueError("subreport inputs or residue")
    if group == "render":
        clips = body["cases"]
        if (body["synthetic"] is not True or any(body[k] for k in ("errors", "failures", "skips"))
                or len(clips) != 13 or sum(c["frames"] for c in clips) != 1074
                or sum(len(c["decoded"]) for c in clips) != 35
                or sum(c["zero_origin_error"] is not None for c in clips) != 1):
            raise ValueError("sample evidence")
    elif (output.splitlines()[-1] != "result " + sha or body["passed"] is not True
          or body["manifest"] != MANIFEST or body["build"] != BUILD
          or body["failed"] or body["skipped"] or body.get("residue", 0)):
        raise ValueError("regression report")
    return dict(folder=name, area=area, sha256=sha)


def run_group(folder, before, group, command, count, area):
    path = folder / (group + ".log")
    start = time.perf_counter()
    with path.open("xb") as stream:
        result = subprocess.run([sys.executable, *FLAGS, *("tests/" + command).split()], cwd=ROOT,
                                stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.STDOUT,
                                timeout=360, creationflags=subprocess.CREATE_NO_WINDOW)
    log = path.read_text(encoding="utf8")
    elapsed = round(time.perf_counter() - start, 3)
    item = dict(name=group, tests=count, exit=result.returncode, seconds=elapsed,
                log=fixture.digest(path), passed=False)
    if (result.returncode != 0 or re.findall(r"^Ran (\d+) tests? in [0-9.]+s$", log, re.M) != [str(count)]
            or len(re.findall(r"^OK$", log, re.M)) != 1 or inputs() != before):
        return item
    if area:
        item["report"] = check_report(group, area, count, log, before)
    if group == "live":
        outputs = [json.loads(line) for line in log.splitlines() if line.startswith("{")]
        if (len(outputs) != 4 or outputs[2] != outputs[3] or outputs[1]["blocks"] < 2
                or [o["frames"] for o in outputs] != [12, 300, 3, 3]):
            raise ValueError("archive evidence")
        item["outputs"] = outputs
    item["passed"] = True
    return item


def integrate(folder):
    package = checked_bundle()
    before = inputs()
    results = []
    report = dict(build=BUILD, manifest=MANIFEST, tools=fixture.PINS, inputs=before, groups=results,
                  component_only=True, synthetic=True, stable=False, passed=False)
    try:
        for spec in GROUPS:
            print(spec[0], flush=True)
            row = run_group(folder, before, *spec)
            results.append(row)
            if not row["passed"]:
                break
        report["stable"] = checked_bundle() == package and inputs() == before
        report["tests_passed"] = sum(row["tests"] for row in results if row["passed"])
        report["passed"] = (report["stable"] and len(results) == len(GROUPS)
                            and all(row["passed"] for row in results))
    finally:
        receipt = folder / "result.json"
        with receipt.open("x", encoding="ascii", newline="\n") as out:
            out.write(json.dumps(report, sort_keys=True, indent=2) + "\n")
        print("result", fixture.digest(receipt), flush=True)
    return 0 if report["passed"] else 1


def main():
    if (len(sys.argv) != 1 or not __debug__ or not sys.flags.isolated or not sys.flags.utf8_mode
            or not sys.flags.dont_write_bytecode or sys.warnoptions != ["error"]
            or sys.version_info != (3, 12, 14, "final", 0) or sys.maxsize != 2**63 - 1):
        raise SystemExit("requires Python 3.12.14 x64 -I -B -X utf8 -W error")
    files.require_local(AREA)
    with ExitStack() as stack:
        for path in (*reversed(AREA.parents), AREA):
            if path == Path(AREA.anchor):
                continue
            if path in (AREA.parent, AREA):
                path.mkdir(exist_ok=True)
            stack.enter_context(files.pin(path))
        folder = Path(tempfile.mkdtemp(dir=AREA))
        stack.enter_context(files.pin(folder))
        print(folder.name, flush=True)
        return integrate(folder)


if __name__ == "__main__":
    sys.exit(main())
