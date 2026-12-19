"""TEST-017K k06 child. Only the public session API delivers timed pictures."""
import hashlib
import os
from pathlib import Path
import sys
from time import perf_counter_ns as now

sys.path.insert(0, str(Path(__file__).resolve().parent))
import measure
from experiments.exp015 import fixture, run as suite
from experiments.exp015.run import h, require
from experiments.exp015.worker import key, verify_clip
from rl_session.session import open_session


def reads(reader, fingerprint, positions, expected, progress, *, limit, preview_origin=None):
    original = preview_origin is None
    size = (3840, 2160) if original else (1280, 720)
    keys = [key(fingerprint, n, original) for n in positions]
    source_keys = keys
    if not original:
        source_id, first = preview_origin
        source_keys = [key(source_id, first + n, True) for n in positions]
    rounds = []
    result = dict(sha256=fingerprint, size=list(size), order=list(positions), rounds=rounds)
    progress["reads"] = result
    require(fingerprint == expected["sha256"] and list(positions) == expected["order"], "read plan")
    for _ in range(2 if limit else 1):
        row = dict(ns=[], rgb=[])
        rounds.append(row)
        for n, target, source_key in zip(positions, keys, source_keys, strict=True):
            start = now()
            # Charge each preview lookup for binding the source key to this
            # window. The expected picture key remains independent of that map.
            picture = reader.read(source_key if original else reader.key_for(source_key))
            elapsed = now() - start
            row["ns"].append(elapsed)
            require(picture.key == target and (picture.width, picture.height) == size
                    and len(picture.rgb24) == size[0] * size[1] * 3, "picture")
            digest = hashlib.sha256(picture.rgb24).hexdigest()
            del picture
            row["rgb"].append(digest)
            require(digest == expected["reference"][str(n)], "017J frame mismatch")
        if limit:
            row["summary"] = suite.timing(row["ns"], 30, limit)
    return result


def reference(stream, row):
    start = now()
    hashes = fixture.reference(stream, sorted(row["order"]), *row["size"])
    row["reference_ns"] = now() - start
    row["reference"] = {str(n): digest for n, digest in hashes.items()}
    require(all(item["rgb"] == [hashes[n] for n in row["order"]] for item in row["rounds"]),
            "sequential decode")


def execute(folder, plan, signed, progress):
    fingerprint = plan["sha256"]
    expected = signed["calls"]
    windows = [(first, key(fingerprint, first), key(fingerprint, first + 119))
               for first in suite.WINDOWS]
    scratch = folder / "scratch"
    scratch.mkdir()
    clips = []
    result = dict(sha256=fingerprint, clips=clips)
    progress["partial"] = result
    with h.files.pin(scratch), h.files._file(folder / "input.mp4") as source:
        suite.confirm(source, plan)
        progress["phase"] = "open"
        began = now()
        with open_session(source, fingerprint, h.never) as session:
            opened = now()
            result["session_ns"] = opened - began
            for i, (first, a, b) in enumerate(windows):
                progress["phase"] = "window_" + str(i)
                # The first interval starts at session delivery. No test
                # setup, index inspection or validation separates the calls.
                start = opened if i == 0 else now()
                with session.preview(a, b, scratch) as window:
                    clip = window.clip
                    ready = now()
                    row = dict(ready_ns=ready - start)
                    clips.append(row)
                    if i == 0:
                        result["first_delivery_ns"] = ready - began
                    row.update(verify_clip(clip, fingerprint, first))
                    original = expected["clips"][i]
                    require(row["sha256"] == original["sha256"] and row["bytes"] == original["bytes"],
                            "017J clip mismatch")
                    row["validation_ns"] = now() - ready
                    middle = first == 60
                    row["reads"] = reads(window, clip.fingerprint, suite.ORDER if middle else (0, 119),
                                         original["reads"], progress, preview_origin=(fingerprint, first),
                                         limit=150 if middle else 0)
                    del progress["reads"]
                    reference(clip.stream, row["reads"])
                    cleanup = now()
                row["cleanup_ns"] = now() - cleanup
                require(clip.stream.closed and not any(scratch.iterdir()), "window release")

            progress["phase"] = "source"
            index = session.index
            require(len(index) == 240 and all(index.key_at(n) == key(fingerprint, n)
                                             for n in range(240)), "source index")
            result["source"] = reads(session, fingerprint, tuple(60 + n for n in suite.ORDER),
                                     expected["source"], progress, limit=750)
            progress["phase"] = "edges"
            result["edges"] = reads(session, fingerprint, (0, 119, 120, 239), expected["edges"],
                                    progress, limit=0)
            del progress["reads"]
            cleanup = now()
        result["session_cleanup_ns"] = now() - cleanup

        # The session has returned the exclusive source loan. Decode each
        # reference series independently in display order, as in 017J.
        progress["phase"] = "source_reference"
        suite.confirm(source, plan)
        reference(source, result["source"])
        reference(source, result["edges"])
        result["elapsed_ns"] = now() - began
        suite.confirm(source, plan)
    scratch.rmdir()
    result["residue"] = 0
    return result


def main():
    require(len(sys.argv) == 2, "arguments")
    with suite.workspace(sys.argv[1]) as folder:
        progress = dict(phase="initialize")
        try:
            require(os.environ.get("TEMP") == os.environ.get("TMP") == str(folder)
                    and {p.name for p in folder.iterdir()} == suite.FILES | {"samples.json"},
                    "workspace")
            signed = measure.baseline()
            before = measure.config(signed)
            require(suite.encoded(suite.load(folder / "start.json")["config"]) ==
                    suite.encoded(before), "worker inputs")
            plan = suite.load(folder / "plan.json")
            measure.verify_plan(plan, signed["fixture"])
            result = execute(folder, plan, signed, progress)
            progress["phase"] = "verification"
            measure.validate(result, plan, signed)
            require(before == measure.config(signed), "changed worker")
            suite.publish(folder / "worker.json", result)
        except Exception as exc:
            frame = exc.__traceback__
            lines = []
            while frame:
                lines.append(frame.tb_lineno)
                frame = frame.tb_next
            progress.update(error=type(exc).__name__, lines=lines)
            if isinstance(exc, h.media.IngestError):
                progress.update(code=exc.code, hint=exc.hint)
            suite.publish(folder / "failure.json", progress)
            raise


if __name__ == "__main__":
    main()
