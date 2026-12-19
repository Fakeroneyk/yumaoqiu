"""EXP-020. Validate projections, calls, late returns and session lifetimes."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager, nullcontext
from fractions import Fraction
import io
import json
from pathlib import Path
import subprocess
import sys
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from experiments.exp020 import candidate, run
from experiments.exp020.test_gate import GateTests
from experiments.exp020.run import suite, h, fixture, measure, require
from experiments.exp017 import union
from experiments.exp015.worker import verify_clip
from rl_clip import preview, sound
from rl_session import tools
from rl_timeline import reader


Error = h.media.IngestError
KEY = suite.SYNTHETIC


class _Checks(unittest.TestCase):
    @contextmanager
    def refused(self, code="INVALID", hint="format"):
        with self.assertRaises(Error) as error:
            yield
        self.assertEqual((error.exception.code, error.exception.hint), (code, hint))


class Projection(_Checks):
    def setUp(self):
        self.stream = self.enterContext(io.BytesIO(b"abc"))
        self.stream.writable = lambda: False
        self.identity = 1
        self.enterContext(patch.object(preview, "_identity", lambda f: self.identity))
        self.index = SimpleNamespace(stream=0, time_base=Fraction(1, 60000), fingerprint=KEY)
        self.image = dict(index=0, codec_type="video", codec_name="hevc", width=3840, height=2160,
                          pix_fmt="yuv420p10le", sample_aspect_ratio="1:1", disposition={"attached_pic": 0})
        self.cancel = False
        self.calls = []
        self.check = lambda: self.cancel
        self.query = lambda: self.metadata().inspect()

    def metadata(self):
        return candidate._Metadata(self.stream, self.index, KEY, self.check, self.toolset())

    def toolset(self):
        def respond(name, args, stream, parse, check):
            self.assertEqual((name, args, stream, check), ("ffprobe.exe", union.ARGS, self.stream, self.check))
            self.calls.append(name)
            raw = dict(streams=[self.image], programs=[], stream_groups=[])
            return parse(io.BytesIO(json.dumps(raw).encode()))
        guard = tools._Tools(self.check)
        return SimpleNamespace(run=respond, tool=lambda *_: nullcontext(), _configured=guard._configured)

    def test_configuration_changed_in_final_projection_check(self):
        for name, value in (("_BIN", Path(str(h.media._BIN))), ("_SHA", h.media._SHA.copy())):
            def changed():
                if meta._state == "packets":
                    setattr(h.media, name, value)
                return False

            self.check = changed
            meta = self.metadata()
            with patch.object(h.media, name, getattr(h.media, name)), self.refused("UNAVAILABLE", "tool"):
                meta.inspect()
            self.assertIsNone(meta._pair)

    def test_empty_audio_one_shot_and_rejection(self):
        meta = self.metadata()
        self.assertEqual(meta.inspect(), ((1280, 720), None))
        with self.refused():
            meta.inspect()
        self.assertIsNone(meta._pair)
        self.assertEqual(len(self.calls), 1)
        self.image.update(sample_aspect_ratio="4:3")
        with self.refused():
            self.query()
        self.image.update(extra=7)
        with self.refused():
            self.query()
        self.image.update(extra="x" * 65536)
        with self.refused():
            self.query()

    def test_changes_and_cancellation(self):
        meta = self.metadata()
        self.identity = 2
        with self.refused("CONFLICT", "changed"):
            meta.inspect()
        self.stream.writable = lambda: True
        with self.refused("CONFLICT", "changed"):
            self.query()
        self.stream.writable = lambda: False
        self.index.fingerprint = "b" * 64
        with self.refused("CONFLICT", "changed"):
            self.query()
        self.index.fingerprint = KEY
        self.cancel = True
        with self.refused("DENIED", "cancelled"):
            self.query()
        self.assertFalse(self.calls)

    def test_cannot_swap_or_skip_projections(self):
        meta = self.metadata()
        args = ("ffprobe.exe", preview._STREAMS, self.stream, preview._streams, self.check)
        with self.refused():
            meta.run(*args)
        original = preview._profile

        def reordered(stream, index, check, *, output, tools):
            with self.refused():
                tools.run("ffprobe.exe", sound._INFO, stream, preview._streams, check)
            with self.refused(), io.BytesIO() as other:
                tools.run("ffprobe.exe", preview._STREAMS, other, preview._streams, check)
            with self.refused():
                tools.run(*args[:-1], h.never)
            result = original(stream, index, check, output=output, tools=tools)
            with self.refused():
                tools.run(*args)
            return result

        with patch.object(preview, "_profile", reordered):
            self.assertEqual(meta.inspect(), ((1280, 720), None))
        with self.refused():
            meta.run(*args)

    def test_first_error_and_no_replay(self):
        meta = self.metadata()
        first = Error("UNAVAILABLE", "timeout")
        with patch.object(meta._tool, "run", side_effect=first), self.assertRaises(Error) as error:
            meta.inspect()
        self.assertIs(error.exception, first)
        with self.refused():
            meta.inspect()
        self.assertFalse(self.calls)


class Live(_Checks):
    def setUp(self):
        self.source = self.enterContext(h.files._file(self.folder / "input.mp4"))
        suite.confirm(self.source, self.plan)
        self.addCleanup(self.clean)

    def clean(self):
        self.assertFalse(list(self.scratch.iterdir()))
        self.assertEqual(threading.enumerate(), [threading.main_thread()])
        suite.confirm(self.source, self.plan)

    def start(self, check=h.never, **kw):
        return candidate.open_session(self.source, KEY, check, **kw)

    @contextmanager
    def watch(self):
        original = subprocess.Popen
        calls = []

        def execute(cmd, *args, **options):
            process = original(cmd, *args, **options)
            calls.append((cmd, process))
            return process

        with patch.object(subprocess, "Popen", execute):
            try:
                yield calls
            finally:
                self.assertTrue(all(child.poll() is not None for _, child in calls))

    def test_real_arguments_and_both_paths(self):
        for parallel in (False, True):
            spans = []
            pending = []

            def check():
                if pending:
                    name, value = pending.pop()
                    setattr(h.media, name, value)
                return False

            with self.watch() as calls, self.start(check, parallel=parallel, timeline=spans) as active:
                a, b = active.index.key_at(0), active.index.key_at(119)
                with active.preview(a, b, self.scratch) as window:
                    clip = window.clip
                    verify_clip(clip, KEY, 0)
                    self.assertEqual(clip.mapping.stats, h.expected_log([n * 1001 for n in range(120)]))
                    for obj, attr in ((active, "index"), (window, "clip")):
                        for name, value in (("_BIN", Path(str(h.media._BIN))), ("_SHA", h.media._SHA.copy())):
                            pending.append((name, value))
                            with (patch.object(h.media, name, getattr(h.media, name)),
                                  self.refused("UNAVAILABLE", "tool")):
                                getattr(obj, attr)
                            self.assertFalse(pending)
            self.assertTrue(clip.stream.closed)
            self.assertFalse(active._tools._executables)
            self.assertEqual([v[0] for v in spans], ["tools", "index", "metadata", "encode", "readback"])
            commands = [cmd for cmd, _ in calls]
            self.assertEqual(len(commands), 10)
            probes = [cmd[5:] for cmd in commands if Path(cmd[0]).name == "ffprobe.exe"]
            self.assertEqual(probes, [reader._PROBE, ["-threads", "8", *reader._SCAN],
                                      union.ARGS, sound._ROWS] * 2)
            self.assertEqual(commands[-1][5:], sound._PCM)
            encoder = commands[4]
            before = encoder.index("-i")
            self.assertEqual(encoder[encoder.index("-threads:v") + 1], "8")
            self.assertTrue(encoder.index("-threads:v") < before < encoder.index("-threads:v", before))
            self.assertEqual(encoder[encoder.index("-threads:v", before) + 1], "1")

    def test_owner_stale_request_and_early_exit(self):
        pending = []

        def check():
            if pending:
                pending.pop()()
            return False

        with ExitStack() as outer, ExitStack() as inner:
            parent = self.start(check)
            active = outer.enter_context(parent)
            a, b = active.index.key_at(0), active.index.key_at(119)
            with active.preview(a, b, self.scratch) as first:
                stale = first.key_for(a)
            current = active.preview(a, b, self.scratch)
            window = inner.enter_context(current)
            stream = window.clip.stream
            request = window.key_for(a)
            with self.refused():
                window.read(stale)
            with self.refused("BUSY", "busy"):
                active.read(a)
            with ThreadPoolExecutor(1) as other:
                for ctx in (current, parent):
                    with self.refused("BUSY", "busy"):
                        other.submit(ctx.__exit__, None, None, None).result(timeout=5)
                with self.refused("BUSY", "busy"):
                    other.submit(window.read, request).result(timeout=5)

            def close():
                inner.close()
                outer.close()
                self.assertFalse(stream.closed)
                self.assertTrue(active._tools._executables)

            pending.append(close)
            with self.refused("CONFLICT", "changed"):
                window.read(request)
            self.assertFalse(pending)
            self.assertTrue(stream.closed)
            self.assertFalse(active._tools._executables)
            with self.refused("CONFLICT", "changed"):
                window.read(request)

    def test_cancel_during_pcm_and_recover(self):
        with self.watch() as calls:
            def cancel():
                return bool(calls and calls[-1][0][5:] == sound._PCM)

            with self.start(cancel) as active:
                a, b = active.index.key_at(0), active.index.key_at(119)
                with self.refused("DENIED", "cancelled"), active.preview(a, b, self.scratch):
                    self.fail("cancelled preview")
                self.assertEqual(len(calls), 10)
                self.assertTrue(calls[-1][1].poll() is not None)
                with self.refused("DENIED", "cancelled"):
                    active.read(a)
        self.assertFalse(active._tools._executables)
        with self.start() as active:
            self.assertEqual(len(active.index), 240)

    def test_late_union_and_invalid_fingerprint(self):
        real = tools._read

        def late(*args):
            output = real(*args)
            if len(calls) == 3:
                output.started -= 21601
            return output

        with self.watch() as calls:
            with self.refused(), candidate.open_session(self.source, "b" * 64, h.never):
                self.fail("wrong fingerprint accepted")
            self.assertFalse(calls)
            with patch.object(tools, "_read", late), self.refused("UNAVAILABLE", "timeout"), self.start():
                self.fail("late union accepted")
            self.assertEqual(len(calls), 3)
            self.assertEqual(calls[-1][0][5:], union.ARGS)

    def test_first_callback_cannot_rebind(self):
        def changed():
            h.media._SHA = h.media._SHA.copy()
            return False

        for parallel in (False, True):
            with (self.watch() as calls, patch.object(h.media, "_SHA", h.media._SHA),
                  self.refused("UNAVAILABLE", "tool"), self.start(changed, parallel=parallel)):
                self.fail("changed configuration accepted")
            self.assertFalse(calls)

    def test_failed_metadata_does_not_fall_back(self):
        first = Error("INVALID", "format")
        with self.watch() as calls, patch.object(union, "split", side_effect=first):
            with self.refused(), self.start():
                self.fail("invalid union accepted")
            self.assertEqual(len(calls), 3)
            self.assertEqual(calls[-1][0][5:], union.ARGS)


def main():
    require(len(sys.argv) == 1, "arguments")
    with suite.workspace() as folder:
        print(folder.name, flush=True)
        report = dict(task=run.TASK, synthetic=True, passed=False)
        try:
            report["config"] = run.config()
            with unittest.TestCase().assertRaisesRegex(ValueError, "fresh experiment required"):
                with fixture._new_output(folder):
                    raise AssertionError("input created without start record")
            start = dict(config=report["config"], utc=suite.stamp())
            report["start"] = suite.publish(folder / "start.json", start)
            Live.folder = folder
            Live.plan = report["fixture"] = fixture.create(folder)
            measure.verify_plan(Live.plan, measure.baseline()["fixture"])
            Live.scratch = folder / "scratch"
            Live.scratch.mkdir()
            with h.files.pin(Live.scratch):
                cases = unittest.TestSuite()
                names = []
                for group in (GateTests, Projection, Live):
                    batch = unittest.defaultTestLoader.loadTestsFromTestCase(group)
                    names.extend(case.id() for case in batch)
                    cases.addTests(batch)
                log = io.StringIO()
                result = unittest.TextTestRunner(verbosity=2, stream=log).run(cases)
                sys.stderr.write(log.getvalue())
                with (folder / "tests.txt").open("xb") as output:
                    content = log.getvalue().encode()
                    require(output.write(content) == len(content), "test log")
                report.update(log=suite.digest(folder / "tests.txt"), tests=names, count=result.testsRun,
                              failed=len(result.failures), errors=len(result.errors), skipped=len(result.skipped))
                require(result.wasSuccessful() and not result.skipped and not result.expectedFailures
                        and result.testsRun == len(set(names)) == 19, "tests")
            Live.scratch.rmdir()
            require({p.name for p in folder.iterdir()} == {"start.json", "input.mp4", "tests.txt"}
                    and suite.digest(folder / "start.json") == report["start"]
                    and threading.active_count() == 1, "residue")
            with h.files._file(folder / "input.mp4") as stream:
                suite.confirm(stream, Live.plan)
            require(suite.encoded(report["config"]) == suite.encoded(run.config()), "config changed")
            measure.self_check()
            report.update(passed=True, stable=True, residue=0)
        except Exception as error:
            report["failure"] = type(error).__name__
            raise
        finally:
            print("result", suite.publish(folder / "result.json", report), flush=True)


if __name__ == "__main__":
    main()
