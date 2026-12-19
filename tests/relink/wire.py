"""109B2 actual anonymous pipes, pinned synthetic MP4s, writer and reader processes."""
from base64 import b64encode
import json
from pathlib import Path
import re
import shutil
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "tests/imports"), str(ROOT / "tools")]
from roundtrip import fixture, Pipe, key, sha
from bundle_check import verify_bundle


def path_body(path):
    return {"path": b64encode(str(path).encode()).decode()}


def poll(client, action, body, report, expect, *, cancel=False):
    op = key()
    revision = client.rev
    result = client.call("library." + action, body, op)
    phases = []
    while result["ok"] and result["result"]["state"] == "running":
        active = result["result"]
        assert result["rev"] == revision and 0 <= active["done"] <= active["total"]
        assert active["phase"] in (("waiting", "hash") if action == "verify" else
                                   ("waiting", "probe", "hash", "commit", "retry"))
        if not phases or phases[-1] != active["phase"]:
            phases.append(active["phase"])
        time.sleep(.035)
        result = client.call("library.cancel" if cancel else "library.progress", {"operation": op})
        cancel = False
    actual = result["result"]["state"] if result["ok"] else result["hint"]
    report.append(dict(op=action, state=actual, phases=phases))
    print(action, actual, flush=True)
    assert actual == expect
    if expect in ("verified", "relinked"):
        assert result["result"] == dict(state=expect, fingerprint=body["fingerprint"],
                                        recordings=1, mode="reference")
        assert result["rev"] == revision + (expect == "relinked")
    else:
        assert client.call("archive.status", {})["rev"] == revision
    if expect == "relinked":
        same = client.call("library.relink", body, op, revision=revision)
        assert same == dict(result, id=op)
        client.rev = same["rev"]
        assert client.call("library.relink", dict(body, selection=key()), op)["error"] == "CONFLICT"
    return op


def locate(client, target, path):
    selection = client.call("library.locate", dict(target, **path_body(path)))
    assert selection["ok"] and selection["result"]["copyBytes"] == 0
    assert selection["result"]["name"] == b64encode(path.name.encode()).decode()
    return dict(target, selection=selection["id"])


def check(command, base, report):
    fixed = fixture()
    assert fixed["a"].stat().st_size == fixed["b"].stat().st_size and sha(fixed["a"]) != sha(fixed["b"])
    work = base / "work"
    work.mkdir()
    external = base / "private"
    external.mkdir()
    initial, moved, wrong = (external / name for name in ("球馆.mp4", "换位置.mp4", "同长度.mp4"))
    shutil.copyfile(fixed["a"], initial)
    shutil.copyfile(fixed["b"], wrong)
    target = dict(fingerprint=sha(initial))
    rows = report["cases"]
    labels = dict(session=b64encode("晚练".encode()).decode(), opponent="", goal="")
    with Pipe(command, work, rows) as writer, Pipe(command, work, rows) as reader:
        assert writer.call("archive.status", {})["result"]["recordings"] == 0
        writer.add(initial, "reference", "added")
        assert writer.call("library.annotate", dict(target, labels=labels, version=0))["rev"] == 2
        assert writer.call("archive.status", {})["rev"] == 2
        assert reader.call("archive.status", {})["result"]["readOnly"]
        poll(reader, "verify", target, rows, "verified")
        initial.rename(moved)
        poll(writer, "verify", target, rows, "missing")
        assert reader.call("library.locate", dict(target, **path_body(moved)))["error"] == "DENIED"
        original = {p: sha(p) for p in work.rglob("*") if p.is_file() and p.name != "writer.lock"}
        poll(writer, "relink", locate(writer, target, wrong), rows, "changed")
        cancelled = locate(writer, target, moved)
        poll(writer, "relink", cancelled, rows, "cancelled", cancel=True)
        assert writer.call("library.relink", cancelled)["error"] == "DENIED"
        # The chosen pathname now contains a different file. Even an identical
        # replacement is not the grant the user just confirmed.
        changed = locate(writer, target, moved)
        moved.rename(initial)
        shutil.copyfile(initial, moved)
        poll(writer, "relink", changed, rows, "changed")
        assert original == {p: sha(p) for p in work.rglob("*") if p.is_file() and p.name != "writer.lock"}
        initial.rename(external / "留存.mp4")
        body = locate(writer, target, moved)
        op = poll(writer, "relink", body, rows, "relinked")
        assert reader.call("library.verify", target)["error"] == "STALE"
        assert reader.call("archive.status", {})["rev"] == 3
        poll(reader, "verify", target, rows, "verified")
    with Pipe(command, work, rows) as reopened:
        assert reopened.call("archive.status", {})["rev"] == 3
        assert reopened.call("library.relink", body, op, revision=2)["result"]["state"] == "relinked"
        page = reopened.call("library.query", dict(offset=0, filters=labels))["result"]
        assert page["matched"] == page["recordings"] == 1
        record, = page["rows"]
        assert record["version"] == 2 and record["labels"] == labels and record["fingerprint"] == sha(moved)
        assert record["name"] == b64encode(moved.name.encode()).decode()
        poll(reopened, "verify", target, rows, "verified")
    assert not list((work / "archive").rglob("source.*"))
    for folder in ("commits", "receipts"):
        assert sorted(f.name for f in (work / "archive" / folder).glob("*.json")) == [f"{i:012}.json" for i in range(4)]
    assert len(list((work / "origins").rglob("*.json"))) == 2
    for p in (work / "archive").rglob("*.json"):
        assert b"private" not in p.read_bytes()
    assert sha(moved) == sha(fixed["a"]) and sha(wrong) == sha(fixed["b"])


def main():
    if not __debug__ or sys.argv[1:] not in ([], ["--packaged"]):
        raise ValueError("assertions required, optional --packaged")
    area = ROOT / ".local/109b2"
    area.mkdir(parents=True, exist_ok=True)
    base = Path(tempfile.mkdtemp(dir=area, prefix="wire-"))
    print(base.relative_to(ROOT), flush=True)
    scripts = [Path(__file__), ROOT / "tests/imports/roundtrip.py", ROOT / "tools/bundle_check.py"]
    report = dict(inputs={p.relative_to(ROOT).as_posix(): sha(p) for p in scripts}, cases=[], passed=False)
    if sys.argv[1:]:
        apps = ROOT / "out/app"
        key = (apps / "current").read_text(encoding="ascii").strip()
        assert re.fullmatch("[0-9a-f]{12}", key)
        package = apps / key
        bundle = verify_bundle(package)
        report.update(build=key, manifest=sha(package / "bundle.json"))
        command = [package / "core/RallyCore.exe"]
    else:
        for p in (ROOT / "src/core").glob("*.py"):
            report["inputs"][p.relative_to(ROOT).as_posix()] = sha(p)
        command = [sys.executable, "-I", "-B", "-X", "utf8", ROOT / "tests/imports/roundtrip.py",
                   "worker", Path(shutil.which("ffprobe.exe")).parent]
    try:
        check(command, base, report)
        if sys.argv[1:]:
            verify_bundle(package, bundle)
        assert all(sha(ROOT / p) == v for p, v in report["inputs"].items())
        report["passed"] = True
    finally:
        path = base / "result.json"
        path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf8", newline="\n")
        print(sha(path))


if __name__ == "__main__":
    main()
