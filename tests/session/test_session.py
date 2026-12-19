"""TEST-017K k02/k03. Exercise lifetime, cancellation and clean recovery on MP4 handles."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from dataclasses import replace
from fractions import Fraction
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from experiments.exp012 import run as h
from rl_session.session import open_session

sys.path.insert(0, str(ROOT / "tests/clip"))
from test_sound import _make


AREA = ROOT / ".local/017k"
OUTPUT = None
EVIDENCE = {}
Error = h.media.IngestError


@contextmanager
def workspace():
    with ExitStack() as stack:
        h.files.require_local(AREA)
        for part in (*reversed(AREA.parents), AREA):
            if part == Path(AREA.anchor):
                continue
            if part == AREA:
                part.mkdir(exist_ok=True)
            stack.enter_context(h.files.pin(part))
        folder = Path(tempfile.mkdtemp(dir=AREA))
        stack.enter_context(h.files.pin(folder))
        print(folder.name, flush=True)
        yield folder


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.stream, self.fingerprint = self.enterContext(_make(OUTPUT))
        self.addCleanup(self.assert_source)
        self.original = set(OUTPUT.iterdir())

    def assert_source(self):
        self.assertEqual(h.digest(self.stream), self.fingerprint)
        self.assertEqual(set(OUTPUT.iterdir()), self.original)
        self.assertFalse(any(t.name.startswith(("rl-clip-stats", "rl-session-read"))
                             for t in threading.enumerate()))

    def start(self, cancel=h.never):
        return open_session(self.stream, self.fingerprint, cancel)

    @contextmanager
    def error(self, code, hint=None):
        with self.assertRaises(Error) as caught:
            yield
        self.assertEqual(caught.exception.code, code)
        if hint:
            self.assertEqual(caught.exception.hint, hint)

    def test_wrong_source_and_recovery(self):
        other = "c" * 64
        self.assertNotEqual(other, self.fingerprint)
        for source, key, expected in ((self.stream, other, "CONFLICT"),
                                      (io.BytesIO(), self.fingerprint, "DENIED"),
                                      (None, self.fingerprint, "DENIED")):
            with self.error(expected), open_session(source, key, h.never):
                self.fail("accepted invalid source")
        with self.error("DENIED", "cancelled"), self.start(lambda: True):
            self.fail("cancel ignored")
        with self.start() as session:
            first, last = session.index.key_at(0), session.index.key_at(4)
            invalid = [replace(first, fingerprint=other), replace(first, stream=1),
                       replace(first, pts=1), replace(first, time_base=Fraction(1, 30)), True]
            for wrong in invalid:
                with self.error("INVALID"):
                    session.read(wrong)
                with self.error("INVALID"), session.preview(wrong, last, OUTPUT):
                    self.fail("bad key")
            with self.error("INVALID"), session.preview(last, first, OUTPUT):
                self.fail("reversed")
            with self.error("DENIED"), session.preview(first, last, str(OUTPUT)):
                self.fail("untyped scratch")
            self.assertEqual(session.read(last).key, last)

    def test_lifetime_and_order(self):
        with self.start() as session:
            a, b, c = (session.index.key_at(i) for i in (0, 3, 7))
            with session.preview(a, b, OUTPUT) as first:
                old = first.key_for(a)
                self.assertEqual(first.read(old).key, old.preview)
                stream = first.clip.stream
                with self.error("INVALID"):
                    first.read(a)
                with self.error("BUSY"):
                    session.read(a)
                with self.error("BUSY"), session.preview(b, c, OUTPUT):
                    self.fail("re-entry")
            self.assertTrue(stream.closed)
            with session.preview(b, c, OUTPUT) as second:
                new = second.key_for(b)
                with self.error("CONFLICT"):
                    first.read(new)
                with self.error("INVALID"):
                    second.read(old)
                self.assertEqual(second.read(new).key, new.preview)
                second.clip.stream.close()
                with self.error("CONFLICT"):
                    second.read(new)
            self.assertEqual(session.read(c).key, c)
        with self.error("CONFLICT"):
            session.read(a)
        with self.error("CONFLICT"):
            _ = session.index
        with self.error("CONFLICT"), session.preview(a, b, OUTPUT):
            self.fail("closed session")

    def test_thread_and_recursion(self):
        pending = []

        def reenter():
            if pending:
                read, target = pending.pop()
                with self.error("BUSY"):
                    read(target)
                attempts.append(True)
            return False

        attempts = []
        with ThreadPoolExecutor(1) as other, self.start(reenter) as session:
            key = session.index.key_at(2)
            pending.append((session.read, key))
            self.assertEqual(session.read(key).key, key)
            with self.error("BUSY"):
                other.submit(session.read, key).result(timeout=10)
            with session.preview(key, key, OUTPUT) as window:
                current = window.key_for(key)
                pending.append((window.read, current))
                with self.error("BUSY"):
                    other.submit(window.read, current).result(timeout=10)
                self.assertEqual(window.read(current).key, current.preview)
        self.assertEqual(len(attempts), 2)

    def test_consumer_error_and_outer_exit(self):
        for problem in (ValueError(), OSError(), RuntimeError()):
            with self.assertRaises(type(problem)) as caught:
                with self.start() as session:
                    a = session.index.key_at(8)
                    with session.preview(a, a, OUTPUT) as window:
                        stream = window.clip.stream
                        raise problem
            self.assertIs(caught.exception, problem)
            self.assertTrue(stream.closed)
        with ExitStack() as late:
            with self.start() as session:
                a = session.index.key_at(4)
                window = late.enter_context(session.preview(a, a, OUTPUT))
                output = window.clip.stream
                key = window.key_for(a)
            self.assertTrue(output.closed)
            with self.error("CONFLICT"):
                window.read(key)

    def test_borrower_loses_stream(self):
        with h.readonly(self.stream) as duplicate, open_session(duplicate, self.fingerprint, h.never) as session:
            a = session.index.key_at(0)
            duplicate.close()
            with self.error("CONFLICT"):
                session.read(a)
            with self.error("CONFLICT"), session.preview(a, a, OUTPUT):
                self.fail("lost source")

    def test_cancel_with_live_child(self):
        counts = {}
        for phase in ("open", "encode", "verify", "read", "preview"):
            cancelled = threading.Event()
            children = []
            real = subprocess.Popen

            def trigger(*args, **kwargs):
                proc = real(*args, **kwargs)
                children.append(proc)
                if len(children) == (2 if phase == "verify" else 1):
                    cancelled.set()
                return proc

            def inject():
                return patch.object(subprocess, "Popen", trigger)

            if phase == "open":
                with self.error("DENIED", "cancelled"), inject(), self.start(cancelled.is_set):
                    self.fail("open cancelled")
            else:
                with self.start(cancelled.is_set) as session:
                    a, b = session.index.key_at(1), session.index.key_at(8)
                    if phase == "read":
                        with self.error("DENIED", "cancelled"), inject():
                            session.read(a)
                    elif phase == "preview":
                        with session.preview(a, b, OUTPUT) as window:
                            key = window.key_for(a)
                            with self.error("DENIED", "cancelled"), inject():
                                window.read(key)
                    else:
                        with self.error("DENIED", "cancelled"), inject(), session.preview(a, b, OUTPUT):
                            self.fail("cancelled output delivered")
                    cancelled.clear()
                    with self.error("DENIED", "cancelled"):
                        session.read(a)
            self.assertEqual(len(children), 2 if phase == "verify" else 1)
            self.assertTrue(all(p.poll() is not None for p in children))
            self.assert_source()
            counts[phase] = len(children)
        with self.start() as session:
            a = session.index.key_at(1)
            self.assertEqual(session.read(a).key, a)
        EVIDENCE["cancelled_processes"] = counts

    def test_property_revocation(self):
        rows = []
        for cancel in (True, False):
            flag = threading.Event()
            expected = ("DENIED", "cancelled") if cancel else ("CONFLICT", "changed")
            with h.readonly(self.stream) as stream, open_session(stream, self.fingerprint, flag.is_set) as session:
                a = session.index.key_at(1)
                with session.preview(a, a, OUTPUT) as window:
                    if cancel:
                        flag.set()
                    else:
                        stream.close()
                    for obj, name in ((window, "clip"), (session, "index")) * 2:
                        try:
                            getattr(obj, name)
                        except Error as exc:
                            rows.append((exc.code, exc.hint))
                        else:
                            rows.append(("accepted", name))
                        flag.clear()
                with self.subTest(cancel=cancel):
                    self.assertEqual(rows[-4:], [expected] * 4)
        EVIDENCE["revoked"] = rows

    def test_property_recursion(self):
        pending = []
        results = []

        def check():
            if pending:
                pending.pop()()
            return False

        with self.start(check) as session:
            a = session.index.key_at(1)
            with session.preview(a, a, OUTPUT) as window:
                def nested():
                    for obj, name in ((window, "clip"), (session, "index")):
                        try:
                            getattr(obj, name)
                        except Error as exc:
                            results.append((exc.code, exc.hint))
                        else:
                            results.append(("accepted", name))

                clip = window.clip
                request = window.key_for(a)
                for call in (lambda: window.read(request), lambda: window.clip, lambda: session.index):
                    pending.append(nested)
                    call()
                    pending.clear()
                EVIDENCE["nested"] = results
                self.assertEqual(results, [("BUSY", "busy")] * 6)
                self.assertIs(window.clip, clip)
                pending.append(clip.stream.close)
                with self.error("CONFLICT", "changed"):
                    _ = window.clip

    def test_early_exit_from_callback(self):
        class BoundedLock:
            # Preserve the real reader lock, but fail a blocking close promptly
            # if it would be waiting on this very same thread.
            def __init__(self, lock):
                self.acquire, self.release = lock.acquire, lock.release
                self.locked = lock.locked

            def __enter__(self):
                if not self.acquire(timeout=0.2):
                    raise AssertionError("same-thread close")

            def __exit__(self, *args):
                self.release()

        results = EVIDENCE["early_exit"] = []
        for phase in ("source", "window", "parent", "both", "live"):
            with self.subTest(phase=phase), ExitStack() as outer, ExitStack() as inner:
                armed = False
                calls = []
                children = []
                original = subprocess.Popen

                def launch(*args, **kwargs):
                    child = original(*args, **kwargs)
                    children.append(child)
                    return child

                def check():
                    if not armed or calls or not lock.locked() or (phase == "live" and not children):
                        return False
                    calls.append(phase)
                    if phase in ("window", "both", "live"):
                        inner.close()
                    if phase in ("source", "parent", "both"):
                        outer.close()
                    self.assertFalse(output.closed)
                    self.assertTrue(session._tools._executables)
                    return False

                session = outer.enter_context(self.start(check))
                source = session.index.key_at(1)
                if phase == "source":
                    target, key, reader, output = session, source, session._video, self.stream
                else:
                    target = inner.enter_context(session.preview(source, source, OUTPUT))
                    key, reader, output = target.key_for(source), target._reader, target.clip.stream
                lock = BoundedLock(reader._lock)
                armed = True
                with patch.object(reader, "_lock", lock), patch.object(subprocess, "Popen", launch):
                    with self.error("CONFLICT", "changed"):
                        target.read(key)
                self.assertEqual(calls, [phase])
                self.assertFalse(lock.locked())
                self.assertEqual(len(children), int(phase == "live"))
                self.assertTrue(all(c.poll() is not None for c in children))
                self.assertEqual(output.closed, phase != "source")
                with self.error("CONFLICT"):
                    target.read(key)
                if phase in ("window", "live"):
                    self.assertEqual(session.read(source).key, source)
                else:
                    self.assertFalse(session._tools._executables)
                    with self.error("CONFLICT"):
                        _ = session.index
                results.append(phase)
        self.assertEqual(len(results), 5)

    def test_identical_windows(self):
        args = ["-v", "error", "-xerror", "-nostdin", "-nostats", "-f", "lavfi", "-i",
                "color=black:size=96x64:rate=5:duration=2", "-map", "0:v", "-an", "-c:v", "libx264",
                "-bf", "0", "-threads:v", "1", "-movie_timescale", "120000", "-video_track_timescale", "60000",
                "-f", "mp4", "-fd", "1", "fd:"]
        with h.temporary(OUTPUT) as dest:
            with h.media._tool("ffmpeg.exe", h.never) as exe:
                proc = subprocess.run([exe, *args], stdin=subprocess.DEVNULL, stdout=dest,
                                      stderr=subprocess.PIPE, cwd=h.media._BIN, timeout=20,
                                      env={"SystemRoot": os.environ["SystemRoot"]},
                                      close_fds=True, creationflags=subprocess.CREATE_NO_WINDOW)
            self.assertEqual((proc.returncode, proc.stderr), (0, b""))
            self.assertTrue(0 < dest.seek(0, 2) < 2**20)
            with h.readonly(dest) as stream, open_session(stream, h.digest(stream), h.never) as session:
                at = session.index.key_at
                with session.preview(at(0), at(4), OUTPUT) as first:
                    clip = first.clip
                    raw = clip.stream.read(2**20)
                    target = clip.mapping.to_preview(at(2))
                    old = first.key_for(at(2))
                    rgb = first.read(old).rgb24
                for start in (5, 0):
                    with session.preview(at(start), at(start + 4), OUTPUT) as current:
                        clip = current.clip
                        self.assertEqual(clip.stream.read(2**20), raw)
                        source = at(start + 2)
                        self.assertEqual(clip.mapping.to_preview(source), target)
                        self.assertEqual(clip.mapping.to_source(target), source)
                        EVIDENCE.setdefault("identical", []).append(
                            dict(output=clip.fingerprint, previous=at(2).pts, current=source.pts))
                        with self.subTest(start=start), self.error("INVALID"):
                            current.read(old)
                        request = current.key_for(source)
                        for invalid in (target, replace(request, source=at(start)),
                                        replace(request, preview=clip.mapping.preview.key_at(1))):
                            with self.error("INVALID"):
                                current.read(invalid)
                        with self.error("INVALID"):
                            current.key_for(at(2 if start else 7))
                        self.assertEqual(current.read(request).rgb24, rgb)

    def test_verified_once(self):
        original = h.media._tool
        calls = []

        def trace(name, check):
            calls.append(name)
            return original(name, check)

        images = []
        with patch.object(h.media, "_tool", trace), self.start() as session:
            for n in (1, 7, 1):
                a, b = session.index.key_at(n), session.index.key_at(n + 3)
                picture = session.read(b)
                with session.preview(a, b, OUTPUT) as window:
                    clip = window.clip
                    result = window.read(window.key_for(b))
                    images.append(dict(source=hashlib.sha256(picture.rgb24).hexdigest(),
                                       rgb=hashlib.sha256(result.rgb24).hexdigest(),
                                       output=clip.fingerprint, samples=clip.audio.count))
            self.assertEqual(sorted(calls), ["ffmpeg.exe", "ffprobe.exe"])
            self.assertEqual(images[0], images[2])
            self.assertNotEqual(images[0], images[1])
        EVIDENCE.update(tools=calls, images=images)


def inputs():
    paths = [Path(__file__).resolve(), ROOT / "tests/clip/test_sound.py", ROOT / "experiments/exp012/run.py"]
    for name in ("rl_session", "rl_timeline", "rl_audio", "rl_preview", "rl_clip"):
        paths += sorted((ROOT / "components" / name).glob("*.py"))
    return {p.relative_to(ROOT).as_posix(): h.fixture.digest(p) for p in paths} | h.fixture.inputs()


def main():
    global OUTPUT
    if not __debug__ or len(sys.argv) != 1:
        raise ValueError("full test required")
    package = h.fixture.checked_bundle(h.fixture.current())
    manifest = h.fixture.digest(package / "bundle.json")
    if (package.name != "3899847a1add" or h.media._SHA != h.fixture.PINS
            or manifest != "247cd7de11a5004fb7043009f14df342c8d1515cbf9704e36ed3d50595d4fde7"):
        raise ValueError("unexpected bundle")
    h.media._BIN = package / "core/media"
    before = inputs()
    with workspace() as folder:
        OUTPUT = folder
        tests = unittest.defaultTestLoader.loadTestsFromTestCase(SessionTests)
        outcome = unittest.TextTestRunner(verbosity=2).run(tests)
        passed = (outcome.wasSuccessful() and not outcome.skipped and outcome.testsRun == 11
                  and before == inputs() and not list(folder.iterdir()))
        result = dict(build=package.name, manifest=manifest, inputs=before, cases=EVIDENCE,
                      tests=outcome.testsRun, skipped=len(outcome.skipped), stable=before == inputs(),
                      failed=[t.id() for t, _ in outcome.errors + outcome.failures], passed=passed)
        report = folder / "result.json"
        with report.open("x", encoding="utf8", newline="\n") as handle:
            handle.write(json.dumps(result, indent=2, sort_keys=True) + "\n")
        print(h.fixture.digest(report))
        if not passed:
            raise SystemExit(1)


if __name__ == "__main__":
    main()
