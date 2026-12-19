"""TEST-017L l02. Compare bounded synthetic H.264 frame scans, never user files."""
from contextlib import ExitStack, contextmanager
import io
from pathlib import Path
import sys
import tempfile
from time import perf_counter_ns

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests/session"))
import test_media as fixtures
import measure
from experiments.exp015 import run as suite
from experiments.exp015.run import h, require
from rl_session.tools import locked
from rl_timeline import reader


AREA = ROOT / ".local/exp016"
REFERENCE = ROOT / "docs/06-测试与验收/M1-预览会话集成.json"
PIN = "eecc82877bdbb102f4449c34b8256d298d0b202ca37c62e22e5575f64516f29d"
# The EXP-013/014 and clip fixtures and their two archives outside measure.config.
FIXTURES = "a5f66c3b3b462e98e00158b5b4ebf62fc7c0d383d55b0779a757ec2ffd6dbf70"
# Extracted from the signed 017K test_media result. No previous work folder is needed.
MEDIA = "33991d69e0cba1c58ee9fa3dc4f79c5cc825f01e04985ba7af263389974cfcd4"
OPEN_GOP = "6280deb91ec64a1ddaf509829b2b919c500f5dfec6191cfba98bba7c455eda8e"
TAIL = "e4d21d94f6c94ecd65de52cd629299d6f0b91361a45e1629d72436360453e3ad"
INDEX_ROWS = {
    "open_gop": "5992ed2fe46e819ff75fd68e48483286573da932625b1d8c92b0fd69fbde21fc",
    "g05": "c8542b8e14727e3941044bb1c65664b31e84529d6805bf7894d0f96ba1b8b36a",
    "g06": "1c5d386410eaa1f0b480d3690655240815590b68ec065bd7542c85a533ddbc71",
}
# None leaves _SCAN unchanged, including the decoder's own default.
ORDERS = ((None, 4, 8, 12, 16), (16, 12, 8, 4, None), (8, None, 16, 4, 12))
STEPS = {
    "open_gop": (62062, [2002] * 90),
    "g05": (120120, [1001] * 60 + [2002] * 30 + [4004] * 15),
    "g06": (0, [1001] * 180),
}


def config():
    require(suite.digest(REFERENCE) == PIN, "017K reference")
    signed = suite.load(REFERENCE)["report"]
    record, = [item for item in signed["records"] if item["script"] == "tests/session/test_media.py"]
    require(signed["stable"] and record["exit"] == 0 and record["digest"] == MEDIA, "017K media")
    current = measure.config(measure.baseline())
    require(suite.encoded(current) == suite.encoded(signed["config"]), "017K configuration")
    inputs = current["inputs"]
    extra = {k: v for k, v in fixtures.inputs().items() if k not in inputs}
    require(fixtures.sha(suite.encoded(extra)) == FIXTURES, "fixture dependencies")
    inputs.update(extra)
    inputs[REFERENCE.relative_to(ROOT).as_posix()] = PIN
    script = Path(__file__).resolve()
    inputs[script.relative_to(ROOT).as_posix()] = suite.digest(script)
    current.update(task="017L-l02", media_reference=MEDIA, probe=reader._PROBE.copy(), scan=reader._SCAN.copy())
    return current


@contextmanager
def workspace():
    h.files.require_local(AREA)
    with ExitStack() as stack:
        for folder in (*reversed(AREA.parents), AREA):
            if folder == Path(AREA.anchor):
                continue
            if folder in (AREA.parent, AREA):
                folder.mkdir(exist_ok=True)
            stack.enter_context(h.files.pin(folder))
        work = Path(tempfile.mkdtemp(dir=AREA))
        stack.enter_context(h.files.pin(work))
        print(work.name, flush=True)
        yield work


class Capture:
    """Tee the actual readline calls, retaining EOF and per-line progress checks."""

    def __init__(self):
        self.data = bytearray()
        self.eof = False

    def parse(self, pipe, meta, fingerprint):
        self.pipe = pipe
        return reader._timeline(self, meta, fingerprint)

    def readline(self, limit):
        line = self.pipe.readline(limit)
        require(len(self.data) + len(line) <= 180 * 192, "frame report size")
        self.data.extend(line)
        self.eof = not line
        return line


def verify(name, meta, index, capture):
    start, steps = STEPS[name]
    require(capture.eof and len(index) == len(steps), "incomplete scan")
    require(index.time_base == fixtures.TICK and index.duration == sum(steps) * fixtures.TICK,
            "time base or duration")
    anchors = []
    rows = reader._rows(io.BytesIO(capture.data), meta)
    expected = start
    for i, ((pts, key, duration), step) in enumerate(zip(rows, steps, strict=True)):
        frame = index.key_at(i)
        require(pts == expected == frame.pts and duration == step, "display interval")
        if key:
            anchors.append(i)
        anchor, target = index.seek(index.elapsed(frame))
        require(target == frame and index.ordinal(anchor) == anchors[-1], "seek map")
        expected += step
    require(len(anchors) >= 2, "no later keyframe")
    table = fixtures.table(index)
    require(table["rows"] == INDEX_ROWS[name], "017K timestamp and keyframe pairs")
    return dict(index=table, keyframes=anchors, last_duration=steps[-1])


def scan(tool, source, name, meta, fingerprint, row):
    threads = row["threads"]
    args = reader._SCAN if threads is None else ["-threads", str(threads), *reader._SCAN]
    capture = Capture()
    started = perf_counter_ns()
    try:
        index = tool.run("ffprobe.exe", args, source,
                         lambda pipe: capture.parse(pipe, meta, fingerprint), h.never)
    except h.media.IngestError as exc:
        row.update(code=exc.code, hint=exc.hint)
        # A rejected process can terminate before it flushes the final lines.
        # Its diagnostic prefix is not a usable frame table.
        if name != "tail" or (exc.code, exc.hint) != ("INVALID", "format"):
            raise
    else:
        row["code"] = "OK"
    finally:
        elapsed = perf_counter_ns() - started
        row.update(ns=elapsed, bytes=len(capture.data), eof=capture.eof,
                   stdout_sha256=fixtures.sha(capture.data))
    require(elapsed > 0, "clock")
    if row["code"] == "OK":
        require(name != "tail", "damaged final packet accepted")
        row.update(verify(name, meta, index, capture))


def compare(source, name, expected, cases):
    before = fixtures.identity(source)
    require(before[1] == expected and not source.writable(), "source")
    case = cases[name] = dict(source=expected, runs=[])
    is_open = name == "open_gop"
    with locked(h.never) as tool:
        started = perf_counter_ns()
        meta = tool.run("ffprobe.exe", reader._PROBE, source, h.media._probe, h.never)
        case.update(probe_ns=perf_counter_ns() - started, meta=meta)
        require(meta["codec_name"] == "h264" and meta["index"] == int(is_open)
                and (meta["width"], meta["height"]) == ((96, 64) if is_open else (320, 180))
                and meta["time_base"] == "1/60000" and case["probe_ns"] > 0, "source metadata")
        if name == "tail":
            require(meta == cases["g06"]["meta"], "damaged header")
        for turn, order in enumerate(ORDERS, 1):
            for threads in order:
                row = dict(turn=turn, threads=threads)
                case["runs"].append(row)
                scan(tool, source, name, meta, expected, row)
                first = case["runs"][0]
                if name != "tail":
                    for field in ("stdout_sha256", "bytes", "index", "keyframes", "last_duration"):
                        require(row[field] == first[field], "changed " + field)
    require(fixtures.identity(source) == before, "modified source")


def corrupt_last(folder, source, info, cases):
    packets = fixtures.probe(source, "packet=pos,size,pts")["packets"]
    require(len(packets) == 180 and packets[-1]["pts"] == 179179, "last packet")
    position = int(packets[-1]["pos"])
    count = int(packets[-1]["size"])
    source.seek(0)
    original = source.read(info["bytes"] + 1)
    require(len(original) == info["bytes"] and fixtures.sha(original) == info["source"]
            and 0 < position < position + count <= len(original), "packet bounds")
    damaged = original[:position] + bytes(count) + original[position + count:]
    require(count == 839 and damaged != original and len(damaged) == len(original)
            and fixtures.sha(damaged) == TAIL, "017K negative control")
    with h.temporary(folder) as target:
        require(target.write(damaged) == len(original), "short write")
        with h.readonly(target) as bad:
            compare(bad, "tail", TAIL, cases)
    cases["tail"].update(original=info["source"], position=position, damaged_bytes=count)


def run(folder, cases):
    archive = suite.load(fixtures.ARCHIVE)["checks"]["clip-tests"]["cases"]
    # The imported 017K generator uses this location for its delete-on-close file.
    fixtures.OUTPUT = folder
    try:
        with fixtures.generated(offset=False) as source:
            compare(source, "open_gop", OPEN_GOP, cases)
    finally:
        fixtures.OUTPUT = None
    for name in ("g05", "g06"):
        with fixtures.sources.source(folder, fixtures.sources.SPECS[name]) as (source, info):
            require(info["source"] == archive[name]["source"], "017H source")
            compare(source, name, info["source"], cases)
            if name == "g06":
                corrupt_last(folder, source, info, cases)
    require(list(cases) == [*STEPS, "tail"], "case coverage")
    for case in cases.values():
        require([(row["turn"], row["threads"]) for row in case["runs"]]
                == [(i, n) for i, order in enumerate(ORDERS, 1) for n in order], "coverage")
    accepted = sum(row["code"] == "OK" for name in STEPS for row in cases[name]["runs"])
    rejected = sum((row["code"], row["hint"]) == ("INVALID", "format") for row in cases["tail"]["runs"])
    require((accepted, rejected) == (45, 15), "outcome totals")
    return dict(accepted=accepted, rejected=rejected, probes=len(cases), scans=accepted + rejected)


def main():
    require(len(sys.argv) == 1, "no arguments")
    with workspace() as folder:
        report = dict(task="017L-l02", synthetic=True, passed=False, cases={})
        try:
            report["config"] = config()
            report["summary"] = run(folder, report["cases"])
            report["stable"] = report["config"] == config()
            report["residue"] = len(list(folder.iterdir()))
            require(report["stable"] and report["residue"] == 0, "changed inputs or residual files")
            report["passed"] = True
        except Exception as exc:
            trace = exc.__traceback__
            lines = []
            while trace:
                lines.append(trace.tb_lineno)
                trace = trace.tb_next
            report.update(error=type(exc).__name__, lines=lines)
            if isinstance(exc, h.media.IngestError):
                report.update(code=exc.code, hint=exc.hint)
            raise
        finally:
            print("result", suite.publish(folder / "result.json", report), flush=True)


if __name__ == "__main__":
    main()
