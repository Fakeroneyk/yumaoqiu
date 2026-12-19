"""EXP-020. Run one full session, then nine independent first deliveries."""
import hashlib
import os
from pathlib import Path
import sys
from time import perf_counter_ns as now

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from experiments.exp020 import run
from experiments.exp020.run import h, measure, require, suite
from experiments.exp020 import verify as checks
from experiments.exp015.worker import key, verify_clip
from rl_session.session import open_session as original_session
import worker as legacy


def verify(data, plan, wall_ns):
    """Reject malformed nested 017K records before publishing any counts."""
    try:
        return checks.verify(data, plan, wall_ns)
    except (AttributeError, IndexError, KeyError, TypeError, OverflowError):
        raise ValueError("invalid combined record") from None


def _inspect(clip, first, row, expected):
    # Validate the actual encoder evidence after delivery, without charging
    # independent comparisons to the interval ending at window.clip.
    stats = clip.mapping.stats
    row.update(stats=stats.decode("ascii"), stats_sha256=hashlib.sha256(stats).hexdigest())
    row.update(verify_clip(clip, suite.SYNTHETIC, first))
    require(suite.encoded({k: row[k] for k in expected}) == suite.encoded(expected),
            "clip or encoder log")


def _full(candidate, source, plan, scratch, refs, expected, progress):
    fingerprint = plan["sha256"]
    windows = [(n, key(fingerprint, n), key(fingerprint, n + 119)) for n in suite.WINDOWS]
    result = progress["main"] = dict(sha256=fingerprint, clips=[])
    progress["phase"] = "open"
    epoch = now()
    with candidate.open_session(source, fingerprint, h.never) as session:
        opened = now()
        result["session_ns"] = opened - epoch
        for i, (first, a, b) in enumerate(windows):
            progress["phase"] = "window_" + str(i)
            # Include all time between the session becoming available and the
            # first window. The other three calls start after prior cleanup.
            start = opened if not i else now()
            with session.preview(a, b, scratch) as window:
                clip = window.clip
                ready = now()
                if not i:
                    result["first_delivery_ns"] = ready - epoch
                row = dict(begin=start - epoch, ready=ready - epoch, ready_ns=ready - start)
                result["clips"].append(row)
                _inspect(clip, first, row, refs[i])
                row["validation_ns"] = now() - ready
                middle = first == 60
                row["reads"] = legacy.reads(
                    window, clip.fingerprint, suite.ORDER if middle else (0, 119),
                    expected["clips"][i]["reads"], progress, limit=150 if middle else 0,
                    preview_origin=(fingerprint, first))
                del progress["reads"]
                legacy.reference(clip.stream, row["reads"])
                cleanup = now()
            released = now()
            row.update(cleanup_ns=released - cleanup, end=released - epoch)
            require(clip.stream.closed and not any(scratch.iterdir()), "window release")

        progress["phase"] = "source"
        index = session.index
        require(len(index) == 240 and all(index.key_at(i) == key(fingerprint, i)
                                         for i in range(240)), "source index")
        result["source"] = legacy.reads(session, fingerprint, tuple(60 + n for n in suite.ORDER),
                                        expected["source"], progress, limit=750)
        progress["phase"] = "edges"
        result["edges"] = legacy.reads(session, fingerprint, (0, 119, 120, 239),
                                       expected["edges"], progress, limit=0)
        del progress["reads"]
        cleanup = now()
    result["session_cleanup_ns"] = now() - cleanup
    progress["phase"] = "source_reference"
    suite.confirm(source, plan)
    legacy.reference(source, result["source"])
    legacy.reference(source, result["edges"])
    result["elapsed_ns"] = now() - epoch
    require(not any(scratch.iterdir()), "main residue")
    result["residue"] = 0
    return epoch


def _opening(candidate, source, scratch, expected, epoch, row):
    fingerprint = suite.SYNTHETIC
    a, b = key(fingerprint, 0), key(fingerprint, 119)
    # Keep incomplete stage intervals on a failed call too. Only the success
    # record below replaces the raw clock with times relative to the job.
    stages = row["pending_stages"] = []
    options = {}
    opener = original_session
    if row["mode"] != "original":
        opener = candidate.open_session
        options.update(parallel=row["mode"] == "parallel", timeline=stages)

    begin = now()
    row["begin"] = begin - epoch
    with opener(source, fingerprint, h.never, **options) as session:
        opened = now()
        row.update(opened=opened - epoch, session_ns=opened - begin)
        with session.preview(a, b, scratch) as window:
            clip = window.clip
            ready = now()
            row.update(ready=ready - epoch, first_delivery_ns=ready - begin,
                       generation_ns=ready - opened, clip={})
            _inspect(clip, 0, row["clip"], expected)
            row["checked"] = now() - epoch
    row["end"] = now() - epoch
    require(clip.stream.closed and not any(scratch.iterdir()), "diagnostic release")
    row["stages"] = [[name, start - epoch, stop - epoch] for name, start, stop in stages]
    del row["pending_stages"]


def execute(folder, plan, signed, refs, progress):
    from experiments.exp020 import candidate
    require(Path(legacy.__file__).resolve() == run.ROOT / "tests/session/worker.py"
            and Path(candidate.__file__).resolve() == run.HERE / "candidate.py", "driver identity")
    scratch = folder / "scratch"
    scratch.mkdir()
    with h.files.pin(scratch), h.files._file(folder / "input.mp4") as source:
        suite.confirm(source, plan)
        epoch = _full(candidate, source, plan, scratch, refs, signed["calls"], progress)
        suite.confirm(source, plan)
        for turn, mode in checks.ORDER:
            progress["phase"] = "diagnostic_" + str(turn) + "_" + mode
            row = dict(turn=turn, mode=mode)
            progress["diagnostics"].append(row)
            try:
                _opening(candidate, source, scratch, refs[0], epoch, row)
            except Exception:
                row["failed"] = now() - epoch
                raise
            suite.confirm(source, plan)
    scratch.rmdir()
    progress.update(residue=0, elapsed_ns=now() - epoch)


def main():
    require(len(sys.argv) == 2, "arguments")
    with suite.workspace(sys.argv[1]) as folder:
        progress = dict(task=run.TASK, phase="initialize", diagnostics=[])
        try:
            require(os.environ.get("TEMP") == os.environ.get("TMP") == str(folder)
                    and {p.name for p in folder.iterdir()} == suite.FILES | {"samples.json"},
                    "workspace")
            before = run.config()
            require(suite.encoded(suite.load(folder / "start.json")["config"]) ==
                    suite.encoded(before), "worker inputs")
            signed = measure.baseline()
            plan = suite.load(folder / "plan.json")
            measure.verify_plan(plan, signed["fixture"])
            refs = checks.identities(signed)
            execute(folder, plan, signed, refs, progress)
            progress["phase"] = "verification"
            data = {k: v for k, v in progress.items() if k != "phase"}
            checks.validate(data, plan, signed, refs, measure.TIMEOUT - 1)
            require(suite.encoded(before) == suite.encoded(run.config()), "worker setup changed")
            require(len(suite.encoded(data)) <= 1 << 20, "worker record limit")
            suite.publish(folder / "worker.json", data)
        except Exception as error:
            trace, lines = error.__traceback__, []
            while trace:
                lines.append(trace.tb_lineno)
                trace = trace.tb_next
            progress.update(error=type(error).__name__, lines=lines)
            if isinstance(error, h.media.IngestError):
                progress.update(code=error.code, hint=error.hint)
            suite.publish(folder / "failure.json", progress)
            raise


if __name__ == "__main__":
    main()
