"""109B3b. Real sample commands over two private core pipes. Synthetic media only."""
from base64 import b64decode, b64encode
from contextlib import ExitStack
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / p) for p in ("src/core", "components")]
import rl_files
import rl_media


if (not __debug__ or not sys.flags.isolated or not sys.flags.utf8_mode
        or not sys.flags.dont_write_bytecode or sys.warnoptions != ["error"]
        or sys.version_info != (3, 12, 14, "final", 0) or sys.maxsize != 2**63 - 1):
    raise SystemExit("requires Python 3.12.14 x64 -I -B -X utf8 -W error")

if __name__ == "__main__" and len(sys.argv) == 3 and sys.argv[1] == "worker":
    from main import main as serve
    rl_media._BIN = Path(sys.argv[2])
    sys.argv = sys.argv[:1]
    sys.exit(serve())

sys.path[:0] = [str(ROOT / p) for p in ("tests/imports", "tests/inspection", "tests/sample", "tools")]
from bundle_check import unique, verify_bundle
from fixtures import probe
from media_cases import _encode, make_vfr
from roundtrip import Pipe, key, sha
from test_m0 import sources

AREA = ROOT / ".local/121-wire"
BLOCK = 262144


def inputs():
    paths = [Path(__file__), *(ROOT / name for name in (
        "build-support/production_inputs.py", "tools/bundle_check.py", "tools/test_m0.py",
        "tests/imports/roundtrip.py",
        "tests/inspection/media_cases.py", "tests/sample/fixtures.py",
        "components/rl_sample.py", "components/rl_capture.py"))]
    for folder in ("src/core", "components/rl_timeline", "components/rl_session", "components/rl_preview",
                   "components/rl_clip", "components/rl_audio"):
        paths.extend(sorted((ROOT / folder).rglob("*.py")))
    return {p.relative_to(ROOT).as_posix(): sha(p) for p in paths}


def snapshot(work):
    return {p.relative_to(work): sha(p) for p in work.rglob("*")
            if p.is_file() and p != work / "archive/writer.lock"}


def exact(actual, expected):
    # Reject Booleans or floats masquerading as integer echo fields. Never log payloads.
    assert json.dumps(actual, sort_keys=True) == json.dumps(expected, sort_keys=True)


class Client(Pipe):
    def __init__(self, command, work, report):
        super().__init__(command, work, report["imports"])
        self.report = report

    def exchange(self, op, body, *, malformed=False, duplicate=False, **changes):
        req = dict(v=1, id=key(), archive=self.archive, rev=self.rev, op=op, body=body) | changes
        wire = json.dumps(req, separators=(",", ":")).encode("ascii")
        if duplicate:
            wire = b'{"v":1,' + wire[1:]
        self.proc.stdin.write(wire + b"\n")
        self.proc.stdin.flush()
        raw = self.proc.stdout.readline(1048578)
        assert raw.endswith(b"\n") and len(raw) <= 1048577
        reply = json.loads(raw, object_pairs_hook=unique)
        assert reply["id"] == (None if malformed else req["id"])
        assert type(reply["ok"]) is bool
        if reply["ok"]:
            assert set(reply) == {"ok", "id", "result", "rev"}
            assert type(reply["rev"]) is int and reply["rev"] == req["rev"]
        else:
            assert set(reply) == {"ok", "id", "error", "hint", "retry"}
        return reply

    def failure(self, reply, error):
        code, hint = error
        exact(reply, dict(id=reply["id"], ok=False, error=code, hint=hint,
                          retry=code in ("BUSY", "MISSING", "UNAVAILABLE", "STALE")))
        rejected = self.report["rejections"]
        rejected[hint] = rejected.get(hint, 0) + 1

    def reject(self, op, body, code="DENIED", **options):
        self.failure(self.exchange(op, body, **options), (code, code.lower()))

    def begin(self, fp, position=0):
        self.request = dict(fingerprint=fp, positionMs=position)
        self.operation = key()
        self.started = time.monotonic()
        response = self.exchange("sample.open", self.request, id=self.operation)
        exact(response["result"], dict(state="running", operation=self.operation))

    def send(self, action, **body):
        return self.exchange("sample." + action, dict(operation=self.operation, **body))

    def wait(self, state="ready", *, error=None):
        deadline = time.monotonic() + 40
        while time.monotonic() < deadline:
            reply = self.send("poll")
            if not reply["ok"]:
                assert error
                self.failure(reply, error)
                return
            result = reply["result"]
            if result["state"] == state:
                assert not error
                return result
            expected = "closing" if state == "closed" else "running"
            exact(result, dict(state=expected, operation=self.operation))
            time.sleep(.015)
        raise TimeoutError("sample state")

    def finish(self):
        result = self.send("close")["result"]
        assert result["state"] in ("closing", "closed")
        exact(result, dict(state=result["state"], operation=self.operation))
        exact(self.wait("closed"), dict(state="closed", operation=self.operation))
        self.failure(self.send("read", offset=0, count=1), ("DENIED", "expired"))

    def read(self, offset, count):
        result = self.send("read", offset=offset, count=count)["result"]
        encoded = result["data"]
        assert len(encoded) <= 349528
        block = b64decode(encoded, validate=True)
        assert len(block) == count
        exact(result, dict(state="block", operation=self.operation, offset=offset, count=count,
                           data=b64encode(block).decode("ascii")))
        return block


def malformed_requests(client, fp):
    valid = dict(fingerprint=fp, positionMs=0)
    for fields in (dict(id="F" * 32), dict(archive=None), dict(v=True), dict(rev=False),
                   dict(rev=10**12), dict(extra=1), dict(duplicate=True)):
        client.reject("sample.open", valid, "INVALID", malformed=True, **fields)
    for value in (True, 1.0, -1, 2**53, "", "END", None):
        client.reject("sample.open", dict(valid, positionMs=value), "INVALID", malformed=True)
    for body in (dict(valid, path="private"), dict(valid, fingerprint="A" * 64), dict(fingerprint=fp)):
        client.reject("sample.open", body, "INVALID", malformed=True)
    for op, body in (("poll", dict(operation="x")), ("close", dict(operation=key(), stream=1)),
                     ("read", dict(operation=key(), offset=2**63, count=1)),
                     ("read", dict(operation=key(), offset=1, count=BLOCK + 1)),
                     ("read", dict(operation=key(), offset=1, count=True)),
                     ("frame", dict(operation=key(), ticks=1200001))):
        client.reject("sample." + op, body, "INVALID", malformed=True)


def verify_output(client, ffprobe, *, stream, pts, start, stop, audio=False):
    result = client.wait()
    ready = time.monotonic()
    size = result["size"]
    fp = client.request["fingerprint"]
    assert type(size) is int and 0 < size <= 64 * 1024**2
    exact(result, dict(state="ready", operation=client.operation, fingerprint=fp, size=size,
                       frames=len(pts), stream=stream, startTicks=str(start), stopTicks=str(stop),
                       firstPts=str(pts[0])))
    row = dict(position=client.request["positionMs"], source=fp, size=size, start=start, stop=stop,
               stream=stream, ready_ms=round((ready - client.started) * 1000))
    client.report["samples"].append(row)
    blocks = []
    for offset in range(0, size, BLOCK):
        blocks.append(client.read(offset, min(BLOCK, size - offset)))
        if not offset:
            row["first_block_ms"] = round((time.monotonic() - client.started) * 1000)
    data = b"".join(blocks)
    assert len(data) == size
    for offset, count in ((size, 1), (size - 1, 2), (2**63 - 1, 1)):
        client.failure(client.send("read", offset=offset, count=count), ("INVALID", "invalid"))
    duration = 2 * (stop - start)
    if duration < 1200000:
        client.failure(client.send("frame", ticks=duration + 1), ("INVALID", "invalid"))
    assert client.read(0, 1) == data[:1] and client.read(size - 1, 1) == data[-1:]
    if size > BLOCK:
        assert client.read(BLOCK - 1, 2) == data[BLOCK - 1:BLOCK + 1]
    row.update(blocks=len(blocks), output=sha256(data).hexdigest())
    with tempfile.TemporaryFile(dir=AREA) as out:
        out.write(data)
        out.flush()
        decoded = probe(ffprobe, out)
    video, *sound = decoded["streams"]
    assert (video["index"], video["codec_name"], video["time_base"], video["start_pts"],
            video["duration_ts"], video["disposition"]["attached_pic"]) == (0, "h264", "1/120000", 0, duration, 0)
    assert len(sound) == int(audio)
    if audio:
        assert (sound[0]["codec_name"], sound[0]["time_base"], sound[0]["duration_ts"]) == ("aac", "1/48000", 480000)
    times = [2 * (p - pts[0]) for p in pts] + [duration]
    frames = [(f["pts"], f["duration"]) for f in decoded["frames"] if f["stream_index"] == 0]
    assert frames == [(a, b - a) for a, b in zip(times, times[1:])]
    targets = list(zip(times, [*pts, pts[-1]], strict=True))
    # Query one half-source-tick before each sparse transition, including the end.
    if len(pts) <= 3:
        targets += [(end - 1, p) for end, p in zip(times[1:], pts, strict=True)]
    for ticks, source in targets:
        exact(client.send("frame", ticks=ticks)["result"],
              dict(state="frame", operation=client.operation, fingerprint=fp, stream=stream,
                   ticks=ticks, pts=str(source)))
    row.update(frames=len(frames), lookups=len(targets), first_pts=pts[0], last_pts=pts[-1], audio=audio)
    return row


def control(reader, writer, reference, work):
    fp = sha(reference)
    opening = dict(fingerprint=fp, positionMs=0)
    reader.reject("sample.open", opening, "INVALID", archive=writer.archive, rev=writer.rev, malformed=True)
    status = reader.call("archive.status", {})
    assert status["rev"] == 2 and status["result"]["readOnly"] and reader.archive == writer.archive
    malformed_requests(reader, fp)
    selected = writer.call("library.prepare", dict(path=b64encode(str(reference).encode()).decode()))
    assert selected["ok"]
    writer.reject("sample.open", opening, "BUSY")
    assert writer.call("library.cancel", dict(operation=selected["id"]))["result"]["state"] == "cancelled"
    for fields, media, expected in ((dict(archive=key()), fp, ("DENIED", "denied")),
                                    (dict(rev=1), fp, ("STALE", "stale")),
                                    ({}, "a" * 64, ("MISSING", "missing"))):
        actual = reader.archive, reader.rev
        reader.archive, reader.rev = fields.get("archive", reader.archive), fields.get("rev", reader.rev)
        reader.begin(media)
        reader.wait(error=expected)
        reader.finish()
        reader.archive, reader.rev = actual

    # A sample request must not recover the missing last receipt.
    last = work / "archive/receipts/000000000002.json"
    moved = last.rename(work.parent / "receipt.json")
    try:
        before = snapshot(work)
        reader.begin(fp)
        reader.wait(error=("UNAVAILABLE", "archive"))
        reader.finish()
        assert not last.exists() and snapshot(work) == before
    finally:
        moved.rename(last)

    reader.begin(fp)
    old = reader.operation
    exact(reader.send("poll")["result"], dict(state="running", operation=old))
    reader.finish()
    reader.reject("sample.open", opening, id=old)
    reader.begin(fp)
    reader.reject("sample.poll", dict(operation=old))
    reader.reject("sample.read", dict(operation=old, offset=0, count=1))
    current = dict(operation=reader.operation)
    reader.reject("sample.close", current, rev=1)
    reader.reject("sample.close", current, archive=key())
    writer.reject("sample.poll", current)


def stale(reader, writer, fp, version, action, **fields):
    labels = dict(session=b64encode(action.encode()).decode(), opponent="", goal="")
    body = dict(fingerprint=fp, version=version, labels=labels)
    saved = writer.call("library.annotate", body)
    assert saved["rev"] == writer.rev + 1
    writer.rev = saved["rev"]
    reader.failure(reader.send(action, **fields), ("STALE", "stale"))
    reader.finish()
    assert reader.call("archive.status", {})["rev"] == writer.rev
    result = reader.call("library.query", dict(offset=0, filters=labels))["result"]
    only, = result["rows"]
    assert only["version"] == writer.rev and only["fingerprint"] == fp and only["labels"] == labels
    return writer.rev


def check(command, ffmpeg, ffprobe, base, report):
    work, private = base / "work", base / "private"
    work.mkdir()
    private.mkdir()
    reference = make_vfr(ffmpeg, private, 602)
    moving = private / "动态画面.mp4"
    _encode(ffmpeg, private, "-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=12",
            "-c:v", "libx264", "-threads", "2", "-bf", "0", "-video_track_timescale", "60000", moving)
    ref, managed = sha(reference), sha(moving)
    vfr = dict(stream=1, pts=[9000, 30000, 608399], start=0, stop=600000, audio=True)
    with Client(command, work, report) as writer:
        status = writer.call("archive.status", {})
        assert status["rev"] == 0 and not status["result"]["readOnly"]
        writer.add(reference, "reference", "added")
        writer.add(moving, "managed", "added")
        moved = moving.rename(private / "moved.mp4")
        before = snapshot(work)
        with Client(command, work, report) as reader:
            control(reader, writer, reference, work)
            first = verify_output(reader, ffprobe, **vfr)
            reader.reject("archive.status", {}, "BUSY", archive=None, rev=None)
            reader.reject("library.query", dict(offset=0), "BUSY")
            reader.reject("sample.open", reader.request, "BUSY")
            reader.finish()
            assert before == snapshot(work)

            writer.begin(managed, 1010)
            row = verify_output(writer, ffprobe, stream=0, pts=list(range(60000, 660000, 2000)),
                                start=60000, stop=660000)
            assert row["blocks"] > 1
            writer.finish()
            assert before == snapshot(work)

            reader.begin(managed, "end")
            verify_output(reader, ffprobe, stream=0, pts=[718000], start=718000, stop=720000)
            version = stale(reader, writer, ref, 0, "read", offset=0, count=1)
            reader.begin(ref)
            assert verify_output(reader, ffprobe, **vfr)["output"] == first["output"]
            stale(reader, writer, ref, version, "poll")
            assert not list(work.glob("clip-*.mp4"))

            # Close stdin while the sample still owns the source. No explicit close command.
            final = snapshot(work)
            reader.begin(ref)
            assert verify_output(reader, ffprobe, **vfr)["output"] == first["output"]
            try:
                reference.rename(private / "unexpected.mp4")
            except OSError as exc:
                assert exc.winerror in (5, 32)
            else:
                raise AssertionError("reference not held")
        assert final == snapshot(work)
        reference.rename(private / "released.mp4").rename(reference)
        assert sha(reference) == ref and sha(moved) == managed
        assert sha(work / "archive/videos" / managed / "source.mp4") == managed
        with Client(command, work, report) as preparing:
            assert preparing.call("archive.status", {})["rev"] == 4
            preparing.begin(managed)
    assert final == snapshot(work)
    report.update(eof=["ready", "preparing"], unchanged=True)


def run(base, report, packaged):
    if packaged:
        apps = ROOT / "out/app"
        build = (apps / "current").read_text(encoding="ascii").strip()
        assert re.fullmatch("[0-9a-f]{12}", build)
        package = apps / build
        bundle = verify_bundle(package)
        report.update(build=build, manifest=sha(package / "bundle.json"))
        required = {k: v for k, v in report["inputs"].items() if k.startswith(("src/core/", "components/"))}
        if bundle["sources"] != sources() or not required.items() <= bundle["sources"].items():
            raise ValueError("stale or incomplete sample bundle")
        command = [package / "core/RallyCore.exe"]
        rl_media._BIN = package / "core/media"
    else:
        rl_media._BIN = Path(shutil.which("ffmpeg.exe")).resolve().parent
        command = [sys.executable, "-I", "-B", "-X", "utf8", "-W", "error",
                   Path(__file__).resolve(), "worker", rl_media._BIN]
    with rl_media._tool("ffmpeg.exe", lambda: False) as ffmpeg, rl_media._tool("ffprobe.exe", lambda: False) as ffprobe:
        check(command, ffmpeg, ffprobe, base, report)
    if packaged:
        verify_bundle(package, bundle)
        assert sources() == bundle["sources"] and sha(package / "bundle.json") == report["manifest"]
        assert (apps / "current").read_text(encoding="ascii").strip() == build
    assert inputs() == report["inputs"]


def main():
    if sys.argv[1:] not in ([], ["--packaged"]):
        raise SystemExit("optional --packaged")
    rl_files.require_local(AREA)
    with ExitStack() as stack:
        for directory in (*reversed(AREA.parents), AREA):
            if directory == Path(AREA.anchor):
                continue
            if directory in (AREA.parent, AREA):
                directory.mkdir(exist_ok=True)
            stack.enter_context(rl_files.pin(directory))
        base = Path(tempfile.mkdtemp(dir=AREA, prefix="wire-"))
        stack.enter_context(rl_files.pin(base))
        print(base.relative_to(ROOT), flush=True)
        report = dict(inputs=inputs(), tools=rl_media._SHA, synthetic=True, packaged=bool(sys.argv[1:]),
                      imports=[], samples=[], rejections={}, passed=False)
        start = time.monotonic()
        try:
            run(base, report, report["packaged"])
            report["passed"] = True
        finally:
            report["seconds"] = round(time.monotonic() - start, 3)
            result = base / "result.json"
            with result.open("x", encoding="ascii", newline="\n") as out:
                out.write(json.dumps(report, indent=2, sort_keys=True) + "\n")
            print(sha(result))


if __name__ == "__main__":
    main()
