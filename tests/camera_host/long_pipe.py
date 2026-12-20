"""TEST-218A. One generated maximum-length axis, two services and real EOF."""
from contextlib import ExitStack, chdir, closing, contextmanager
from fractions import Fraction
from pathlib import Path
import sys
from time import perf_counter, sleep
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from channel import ROOT, batch, body, files, require, service, token
from test_transactions import Archive, prepared, progress, register, running
import rl_camera_archive
from rl_camera.intervals import Evidence, Level, Span
from rl_camera_history.changes import Scan
from rl_library import digest, write_new
from rl_timeline.index import Timeline

COUNT = 20_000_000
FIRST = -(2**62)+1
DATA = b"TEST-218A synthetic timeline only"
FP = digest(DATA)


def make(work):
    # Use a generated time table in place of the source observation only.
    source = work.parent/"generated.mp4"
    write_new(source, DATA)
    video = Timeline(FP, 4, Fraction(1, 60000),
                     ((FIRST+i, i % 120 == 0, 1) for i in range(COUNT)))

    @contextmanager
    def simulated(*args):
        yield video, 0, lambda: None

    with chdir(work), closing(Archive(create_camera=True)) as db:
        archive = db.status()[1]["archive"]
        register(db, archive, 0, source, video, work)
        spans = (Span.frames(video, 0, 1), Span.frames(video, 1, COUNT))
        scan = Scan("synthetic", digest(DATA), Level.NORMAL, Evidence(scans=spans))
        op = token()
        raw = prepared(video, archive, 1, op, scan)
        with patch.object(rl_camera_archive, "_source", simulated):
            require(db.camera_save(archive, 1, op, FP, raw, running, progress)[0] == 2)
    directory = files.native(work/"archive"/"videos"/FP/"camera")
    axis, = directory.glob("*.axis")
    require(axis.stat().st_size == 83+8*COUNT+4*((COUNT+119)//120))
    print("axis bytes", axis.stat().st_size, flush=True)


def measure(work):
    with service(work) as first, service(work) as second:
        require(not first.reader and second.reader)
        t0 = perf_counter()
        req = second.start(body(FP))
        latency = perf_counter()-t0
        sleep(.65)
        require(second.status()["error"] == "BUSY")
        require(second.send(dict(req, id=token()))["error"] == "BUSY")
        before = perf_counter()
        require(second.finish(req, cancel=True)["result"] == {"state": "cancelled"})
        cancel = perf_counter()-before
        require(second.poll(req)["error"] == "DENIED")
        before = perf_counter()
        result = second.page(FP, "scans", 2)
        duration = perf_counter()-before
        summary = result["summary"]
        require(summary["frames"] == COUNT and summary["first"] == str(FIRST)
                and summary["end"] == str(FIRST+COUNT) and summary["denominator"] == "60000"
                and summary["numerator"] == "1" and summary["stream"] == 4
                and result["rows"] == [dict(position=0, span=dict(first=str(FIRST), stop=str(FIRST+1))),
                                       dict(position=1, span=dict(first=str(FIRST+1), stop=None))])
        first.start(body(FP))
        sleep(.6)
        require(first.status()["error"] == "BUSY")
        closing_at = perf_counter()
    elapsed = perf_counter()-closing_at
    print("frames", COUNT, "initial/cancel/read/EOF ms",
          *(round(t*1000) for t in (latency, cancel, duration, elapsed)), flush=True)
    with service(work) as reopened:
        require(not reopened.reader and reopened.rev == 2)


if __name__ == "__main__":
    require(Path.cwd() == ROOT and sys.flags.isolated and sys.dont_write_bytecode and len(sys.argv) == 1)
    with ExitStack() as pins:
        target = batch(pins)/"max"
        target.mkdir()
        pins.enter_context(files.pin(target))
        make(target)
        measure(target)
