"""EXP-021 worker. Three ordinary sessions, followed by one diagnostic session."""
from contextlib import nullcontext
from fractions import Fraction
import hashlib
import os
from pathlib import Path
import sys
from time import perf_counter_ns as now

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from experiments.exp021 import run, meter
from experiments.exp021.run import discover, h, require, suite
from experiments.exp015 import fixture
from experiments.exp015.worker import key
from rl_session.session import open_session
import worker as legacy


def _inspect(clip, source_id, n, first):
    size = os.fstat(clip.stream.fileno()).st_size
    require(0 < size <= 64 << 20 and not clip.stream.writable()
            and clip.duration == Fraction(1001, 500)
            and suite.sha(clip.stream) == clip.fingerprint, "clip")
    audio = clip.audio
    start = round(Fraction(first * 4004, 5))
    require(audio.status == "present" and audio.start == audio.skip == start
            and audio.stop == start + 96096 and audio.count == 96096 and audio.offset == 0
            and audio.track.samples == n * 4004 // 5 and audio.track.rate == 48000
            and audio.track.channels == 1 and audio.track.fingerprint == source_id, "samples")
    mapping = clip.mapping
    require(len(mapping) == len(mapping.preview) == 120 and len(mapping.source) == n
            and mapping.source.duration == Fraction(n * 1001, 60000), "timeline")
    for i in range(120):
        a, b = key(source_id, first + i), key(clip.fingerprint, i, False)
        require(mapping.source.key_at(first + i) == a and mapping.preview.key_at(i) == b
                and mapping.to_preview(a) == b and mapping.to_source(b) == a, "mapping")
    require(mapping.at(clip.duration) == key(source_id, first + 119), "last frame")
    stats = mapping.stats
    require(stats == h.expected_log([(first + i) * 1001 for i in range(120)]), "output log")
    return dict(first=first, bytes=size, sha256=clip.fingerprint, mapped=len(mapping),
                audio=[audio.start, audio.count], stats=stats.decode("ascii"),
                stats_sha256=hashlib.sha256(stats).hexdigest())


def _reads(reader, fingerprint, order, hashes, progress, **options):
    expected = dict(sha256=fingerprint, order=list(order), reference=hashes)
    result = legacy.reads(reader, fingerprint, order, expected, progress, **options)
    del progress["reads"]
    return result


def _session(stream, n, scratch, refs, progress, *, diagnostic):
    run.confirm(stream, n, refs)
    ref = refs[str(n)]
    fingerprint = ref["expected"]["sha256"]
    windows = [(a, key(fingerprint, a), key(fingerprint, a + 119)) for a in discover.windows(n)]
    result = progress["active"] = dict(frames=n, sha256=fingerprint, diagnostic=diagnostic, clips=[])
    progress["phase"] = "open"
    require(sys.getprofile() is None and sys.gettrace() is None, "external tracing")
    with meter.trace(stream) if diagnostic else nullcontext() as spans:
        began = now()
        with open_session(stream, fingerprint, h.never) as session:
            opened = now()
            result.update(begin=began, opened=opened)
            for i, (first, a, b) in enumerate(windows):
                progress["phase"] = "window_" + str(i)
                # There is no uncharged interval from entry to the first usable clip.
                start = opened if i == 0 else now()
                with session.preview(a, b, scratch) as window:
                    clip = window.clip
                    ready = now()
                    item = dict(begin=start, ready=ready)
                    result["clips"].append(item)
                    item["identity"] = _inspect(clip, fingerprint, n, first)
                    if not diagnostic:
                        order = suite.ORDER if i == 1 else (0, 119)
                        hashes = fixture.reference(clip.stream, sorted(order), 1280, 720)
                        item["validated"] = now()
                        item["rgb"] = {str(k): v for k, v in hashes.items()}
                        item["reads"] = _reads(window, clip.fingerprint, order, item["rgb"], progress,
                                                preview_origin=(fingerprint, first),
                                                limit=150 if i == 1 else 0)
                    else:
                        item["validated"] = now()
                    item["cleanup"] = now()
                item["end"] = now()
                require(clip.stream.closed and not any(scratch.iterdir()), "release")
            progress["phase"] = "index"
            index = session.index
            require(len(index) == n and all(index.key_at(j) == key(fingerprint, j) for j in range(n)),
                    "all source frames")
            if not diagnostic:
                progress["phase"] = "source_reads"
                middle, edges = discover.positions(n)
                result["source"] = _reads(session, fingerprint, middle, ref["rgb"], progress, limit=750)
                result["edges"] = _reads(session, fingerprint, edges, ref["rgb"], progress, limit=0)
            result["cleanup"] = now()
        result["closed"] = now()
    require(sys.getprofile() is None and not any(scratch.iterdir()), "session release")
    if diagnostic:
        result["spans"] = spans
    else:
        progress["phase"] = "source_reference"
        rgb, elapsed = discover.reference(stream, n)
        require(rgb == ref["rgb"], "sequential source frames")
        result.update(rgb=rgb, reference_ns=elapsed)
    run.confirm(stream, n, refs)
    result["end"] = now()
    del progress["active"]
    return result


def main():
    require(len(sys.argv) == 2, "arguments")
    with suite.workspace(sys.argv[1]) as folder:
        progress = dict(phase="inputs", sessions=[])
        try:
            from experiments.exp021 import verify
            require(os.environ.get("TEMP") == os.environ.get("TMP") == str(folder)
                    and {p.name for p in folder.iterdir()} == {"start.json", "samples.json"},
                    "workspace")
            before, refs = run.config(), run.anchors()
            start = suite.load(folder / "start.json")
            turn = start["turn"]
            require(type(turn) is int and 0 <= turn < 3 and run.same(start["config"], before),
                    "worker setup")
            order = run.ORDERS[turn]
            scratch = folder / "scratch"
            scratch.mkdir()
            with h.files.pin(scratch), run.opened(start["index"], before, refs) as streams:
                for n in order:
                    row = _session(streams[n], n, scratch, refs, progress, diagnostic=False)
                    progress["sessions"].append(row)
                row = _session(streams[order[0]], order[0], scratch, refs, progress, diagnostic=True)
                progress["sessions"].append(row)
            scratch.rmdir()
            progress["phase"] = "validation"
            data = dict(task=run.TASK, turn=turn, sessions=progress["sessions"], residue=0,
                        start=suite.digest(folder / 'start.json'))
            verify.batch(data, refs, turn, run.measure.TIMEOUT - 1)
            require(run.same(before, run.config()), "worker inputs changed")
            require(len(suite.encoded(data)) <= 1 << 20, "record limit")
            suite.publish(folder / "worker.json", data)
        except Exception as error:
            trace, lines = error.__traceback__, []
            while trace:
                lines.append([Path(trace.tb_frame.f_code.co_filename).name, trace.tb_lineno])
                trace = trace.tb_next
            progress.update(error=type(error).__name__, lines=lines)
            if isinstance(error, h.media.IngestError):
                progress.update(code=error.code, hint=error.hint)
            suite.publish(folder / "failure.json", progress)
            raise


if __name__ == "__main__":
    main()
