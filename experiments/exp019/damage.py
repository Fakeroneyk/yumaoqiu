"""EXP-019. Force both input decoder settings to handle a corrupted last packet."""
from contextlib import ExitStack, contextmanager
import hashlib
from pathlib import Path
import sys
import tempfile
from time import perf_counter_ns as now

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from experiments.exp019 import run, worker
from experiments.exp019.run import h, require, suite, test_scans
from rl_audio.window import plan
from rl_clip import preview, sound, writer
from rl_session.tools import locked


AREA = ROOT / ".local/exp019"
ORDER = ((None, 8), (8, None), (None, 8))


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
        folder = Path(tempfile.mkdtemp(dir=AREA))
        stack.enter_context(h.files.pin(folder))
        print(folder.name, flush=True)
        yield folder


def damaged(source, info):
    packets = test_scans.fixtures.probe(source, "packet=pos,size,pts")["packets"]
    require(len(packets) == 180 and packets[-1]["pts"] == 179179, "tail packet")
    position = int(packets[-1]["pos"])
    count = int(packets[-1]["size"])
    source.seek(0)
    body = source.read(info["bytes"] + 1)
    require(count == 839 and position == 177263 and len(body) == info["bytes"]
            and hashlib.sha256(body).hexdigest() == info["source"], "fixture identity")
    data = body[:position] + bytes(count) + body[position + count:]
    require(hashlib.sha256(data).hexdigest() == test_scans.TAIL, "negative fixture")
    return data


def write_once(tools, stream, args, scratch, row, clean):
    started = now()
    try:
        with writer._encode(stream, scratch, args, 180, h.never, tools.tool) as (out, stats):
            row["ns"] = now() - started
            require(clean, "corruption accepted")
            key = suite.sha(out)
            with h.reader._open_video(out, key, h.never, tools) as video:
                require(preview._profile(out, video.index, h.never, output=True, tools=tools)
                        == (320, 180), "output profile")
                mapping = preview.PreviewMap(clean.source, video.index, clean.first, clean.last, key, stats)
                require(len(mapping) == len(video.index) == 180, "output count")
                for i in range(180):
                    require(mapping.to_source(video.index.key_at(i)) == clean.source.key_at(i),
                            "output mapping")
                sound._verify(out, key, clean, h.never, tools.run)
            row.update(code="OK", sha256=key, stats_sha256=hashlib.sha256(stats).hexdigest())
    except h.media.IngestError as error:
        row.update(ns=now() - started, code=error.code, hint=error.hint)
        if clean or (error.code, error.hint) != ("INVALID", "format"):
            raise
    require(not list(scratch.iterdir()), "residual clip")


def exercise(folder, scratch, data):
    fixtures = test_scans.fixtures
    known = suite.load(run.REFERENCE)["small"]["cases"]["g06"]["source"]
    with (fixtures.sources.source(folder, fixtures.sources.SPECS["g06"]) as (source, info),
          locked(h.never) as tools):
        require(info["source"] == known == suite.sha(source), "signed g06")
        data.update(original=known, damaged=test_scans.TAIL, offset=177263, count=839)
        body = damaged(source, info)
        with h.reader._open_video(source, known, h.never, tools) as video:
            index = video.index
            first, last = index.key_at(0), index.key_at(179)
            frames, end = preview._interval(index, first, last)
            size = preview._fit(*preview._profile(source, index, h.never, tools=tools))
            track = sound._scan(source, known, h.never, tools.run)
            require((frames, end, size, track) == (180, 180180, (320, 180), None), "plan")
            window = plan(index, first, last, track)
        original = preview._arguments(window, end, frames, size)
        start = original.index("-protocol_whitelist")
        options = {None: original, 8: original[:start] + ["-threads:v", "8"] + original[start:]}
        with h.temporary(folder) as target:
            require(target.write(body) == len(body), "short fixture")
            with h.readonly(target) as bad:
                for turn, order in enumerate(ORDER, 1):
                    for n in order:
                        args = worker.arguments(window, end, frames, size, n)
                        require(args == options[n], "decoder arguments")
                        for handle, key, clean in ((source, known, window), (bad, test_scans.TAIL, None)):
                            require(suite.sha(handle) == key, "wrong file")
                            row = dict(turn=turn, threads=n, args=args, source=key)
                            data["trials"].append(row)
                            write_once(tools, handle, args, scratch, row, clean)
                            require(suite.sha(handle) == key, "source changed")
    trials = data["trials"]
    require(len(trials) == 12 and all(t["ns"] > 0 for t in trials), "coverage")
    require(len({(t["sha256"], t["stats_sha256"]) for t in trials[::2]}) == 1
            and all(t["code"] == "OK" for t in trials[::2])
            and all((t["code"], t["hint"]) == ("INVALID", "format") for t in trials[1::2]), "outcomes")


def main():
    require(len(sys.argv) == 1, "no arguments")
    with workspace() as folder:
        record = dict(task=run.TASK, trials=[], synthetic=True, passed=False)
        try:
            record["config"] = run.config()
            scratch = folder / "scratch"
            scratch.mkdir()
            with h.files.pin(scratch):
                exercise(folder, scratch, record)
            scratch.rmdir()
            record["residue"] = len(list(folder.iterdir()))
            require(not record["residue"] and suite.encoded(record["config"]) == suite.encoded(run.config()),
                    "environment")
            record["passed"] = True
        except Exception as error:
            record["failure"] = type(error).__name__
            raise
        finally:
            print("result", suite.publish(folder / "result.json", record), flush=True)


if __name__ == "__main__":
    main()
