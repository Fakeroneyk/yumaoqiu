"""EXP-005, Windows only. All inputs and outputs belong to a new .local run."""
import errno
import hashlib
import json
import multiprocessing as mp
import os
from pathlib import Path
import shutil
import sqlite3
import sys
import time
import unittest
from contextlib import contextmanager
from uuid import uuid4

import probe as p


def child(root, mode, barrier, channel):
    if mode == "reader":
        snapshot = p.latest(root)
        with snapshot.open("rb") as pinned:
            channel.send("ready")
            reads = 0
            seqs = set()
            while True:
                state = p.load(root)
                view = p.project(root, state)
                # Test oracle: odd revisions select R1, even select R2.
                assert view["version"] == ("R1" if state["rev"] % 2 else "R2")
                assert view["points"] == [1, 0] and view["revisions"] == 1
                seqs.add(state["rev"])
                reads += 1
                if channel.poll() and state["rev"] == barrier:
                    channel.recv()
                    assert pinned.read() == snapshot.read_bytes()
                    channel.send((reads, sorted(seqs)))
                    return
    if mode == "restart":
        with p.writer(root) as w:
            channel.send((w.state["status"], p.scan(root, w.state), p.project(root, w.state)))
        return

    def stop(phase):
        if phase == barrier:
            channel.send(phase)
            channel.recv()  # Parent kills only this process, without closing handles.

    with p.writer(root, stop) as w:
        if mode == "adopt":
            w.adopt("R2", "right")
            p.rebuild(root, w.state, stop)
        elif mode == "edit":
            w.edit("away")
        elif mode == "next":
            w.segment(101, expected=101)
        else:
            raise ValueError(mode)


@contextmanager
def launched(root, mode, phase=None):
    ctx = mp.get_context("spawn")
    receiver, sender = ctx.Pipe()
    worker = ctx.Process(target=child, args=(root, mode, phase, sender), daemon=True)
    worker.start()
    sender.close()
    try:
        yield worker, receiver
    finally:
        if worker.is_alive():
            worker.kill()
        worker.join(10)
        receiver.close()
        worker.close()


class Disk(unittest.TestCase):
    def setUp(self):
        self.case = self._testMethodName
        self.root = RUN / self.case
        self.root.mkdir()
        self.log = {}
        REPORT["tests"][self.case] = self.log
        self.started = time.monotonic()

    def tearDown(self):
        self.log["ms"] = round((time.monotonic() - self.started) * 1000)
        (RUN / "progress.json").write_text(json.dumps(REPORT, indent=2), encoding="utf8")

    def receive(self, channel):
        self.assertTrue(channel.poll(20), "barrier timed out")
        return channel.recv()

    def restart(self, root):
        with launched(root, "restart") as (worker, channel):
            result = self.receive(channel)
            worker.join(10)
            self.assertEqual(worker.exitcode, 0)
            return result

    def interrupt(self, root, mode, phase):
        with launched(root, mode, phase) as (worker, channel):
            self.assertEqual(self.receive(channel), phase)
            with self.assertRaises(p.Busy):
                with p.writer(root):
                    self.fail("second writer acquired the lock")
            before_kill = p.load(root)
            worker.kill()
            worker.join(10)
            self.assertIsNotNone(worker.exitcode)
            self.assertNotEqual(worker.exitcode, 0)
            return before_kill["rev"], worker.exitcode

    def test_adoption_crashes(self):
        stages = ("object_half", "object_flushed", "object_published", "manifest_half",
                  "manifest_flushed", "manifest_published", "index_open", "index_committed")
        for phase in stages:
            with self.subTest(phase=phase):
                root = self.root / phase
                with p.writer(root) as w:
                    w.initialize()
                    old = p.rebuild(root, w.state)
                rev, code = self.interrupt(root, "adopt", phase)
                _, _, view = self.restart(root)
                expected = 2 if phase in stages[5:] else 1
                self.assertEqual((rev, view["rev"], view["version"]), (expected, expected, f"R{expected}"))
                self.assertEqual((view["points"], view["revisions"]), ([1, 0], 1))
                self.assertEqual(view["evidence"], old["evidence"])
                cached = p.cached(root)
                self.assertEqual(cached["rev"], 2 if phase == "index_committed" else 1)
                self.assertEqual(p.lookup(root), view)
                with p.writer(root) as w:
                    self.assertEqual(p.rebuild(root, w.state), view)
                    if rev == 1:
                        w.adopt("R2", "right")
                    self.assertEqual(p.project(root, w.state)["version"], "R2")
                self.log[phase] = dict(kill=code, live=rev, restart=view["rev"], index=cached["rev"])

    def test_reader(self):
        root = self.root
        head = root / "mutable"
        head.write_bytes(b"old")
        temp = root / "new"
        temp.write_bytes(b"new")
        with head.open("rb") as f:
            with self.assertRaises(PermissionError) as denied:
                os.replace(temp, head)
            self.log["naive_winerror"] = denied.exception.winerror
            self.assertEqual(f.read(), b"old")
        with p.writer(root) as w:
            w.initialize()
            with launched(root, "reader", 41) as (reader, channel):
                self.assertEqual(self.receive(channel), "ready")
                for _ in range(20):
                    w.adopt("R2", "right")
                    time.sleep(0.002)
                    w.adopt("R1", "whole")
                    time.sleep(0.002)
                channel.send("done")
                count, seen = self.receive(channel)
                reader.join(10)
                self.assertEqual(reader.exitcode, 0)
                self.assertGreater(len(seen), 2)
                self.assertEqual({s % 2 for s in seen}, {0, 1})
                self.log.update(reads=count, seen=seen)

    def test_segments(self):
        root = self.root
        with p.writer(root) as w:
            w.initialize()
            for n in range(1, 101):
                w.segment(n, expected=n)
            checkpoint = w.state["segments"].copy()
            first_view = p.project(root, w.state)
        self.assertEqual(p.interval(195), (1552000, 1560000))
        self.assertEqual(p.interval(196, 1560001), (1560000, 1560001))
        self.assertRaises(ValueError, p.interval, 196)
        rev, code = self.interrupt(root, "next", "object_half")
        _, progress, _ = self.restart(root)
        self.assertEqual((rev, progress["resume_ms"], progress["total"]), (101, 800000, 195))
        self.log.update(kill=code, before=progress)
        broken = root / "objects" / checkpoint["60"]
        broken.write_bytes(b"truncated")
        _, progress, _ = self.restart(root)
        self.log["after"] = progress
        self.assertEqual((progress["prefix"], progress["resume_ms"], progress["reuse"], progress["repair"]),
                         (59, 472000, 99, [60]))
        with p.writer(root) as w:
            for n in progress["repair"]:
                w.segment(n, expected=w.state["rev"])
            current = w.state
            self.assertEqual([k for k in checkpoint if checkpoint[k] != current["segments"][k]], ["60"])
            self.assertEqual(p.scan(root, current)["prefix"], 100)
            self.assertEqual(first_view["evidence"], p.project(root, current)["evidence"])
            self.assertTrue(broken.exists())
            self.log["repaired"] = p.scan(root, current)
            for field in ("model", "source", "parameters"):
                with self.assertRaises(p.Changed):
                    p.scan(root, current, {**p.IDENTITY, field: "changed"})

    def test_dependencies(self):
        with p.writer(self.root) as w:
            w.initialize()
            for n, deps in enumerate(([], [1], [2], []), 1):
                w.segment(n, deps, expected=n)
            wrong = self.root / "objects" / w.state["segments"]["1"]
            wrong.write_bytes(b"")
            self.assertEqual(p.scan(self.root, w.state)["repair"], [1, 2, 3])
            w.segment(1, expected=5)
            self.assertEqual(p.scan(self.root, w.state)["repair"], [])
            w.segment(1, payload="new outcome", expected=6)
            self.assertEqual(p.scan(self.root, w.state)["repair"], [2, 3])
            w.segment(2, [1], expected=7)
            w.segment(3, [2], expected=8)
            self.assertEqual(p.scan(self.root, w.state)["prefix"], 4)
            self.log["after"] = p.scan(self.root, w.state)

    def test_queue(self):
        root = self.root
        with p.writer(root) as w:
            w.initialize()
            w.segment(1, expected=1)
            w.command("pause", 2, "op1")
            w.command("pause", 2, "op1")
            self.assertEqual(w.state["rev"], 3)
            self.assertRaises(p.Changed, w.command, "resume", 2, "op2")
            self.assertRaises(p.Changed, w.command, "resume", 3, "op1")
            self.assertRaises(p.Changed, w.segment, 2, expected=3)
        paused, _, _ = self.restart(root)
        self.assertEqual(paused, "paused")
        with p.writer(root) as w:
            w.command("resume", 3, "op3")
            self.assertRaises(p.Changed, w.segment, 2, expected=2)
            self.assertRaises(p.Changed, w.command, "end", 4, "op4")
            w.command("end", 4, "op5", confirm=True)
        ended, progress, _ = self.restart(root)
        self.assertEqual((ended, progress["prefix"]), ("ended", 1))
        with p.writer(root) as w:
            self.assertRaises(p.Changed, w.command, "resume", 5, "op6")
            self.assertRaises(p.Changed, w.segment, 2, expected=5)
        self.log.update(restarts=[paused, ended], retained=progress["prefix"])

    def test_manual(self):
        root = self.root
        with p.writer(root) as w:
            w.initialize()
            original = w.state["edits"][0]
            self.assertRaises(p.Changed, w.adopt, "R2", None)
            self.assertRaises(p.Changed, w.adopt, "R2", "left")
            self.assertEqual(p.load(root)["rev"], 1)
            w.adopt("R2", "right")
        for phase, expected in [("manifest_flushed", 1), ("manifest_published", 2)]:
            _, code = self.interrupt(root, "edit", phase)
            _, _, recovered = self.restart(root)
            self.assertEqual(recovered["revisions"], expected)
            self.log[phase] = dict(kill=code, recovered=recovered)
        with p.writer(root) as w:
            w.adopt("R1", "whole")
            self.assertEqual(w.state["edits"][0], original)
            rollback = p.project(root, w.state)
            self.assertEqual((rollback["version"], rollback["points"], rollback["revisions"]),
                             ("R1", [0, 1], 2))
            p.rebuild(root, w.state)
            (root / "index.sqlite").rename(root / "backup.sqlite")
            self.assertEqual(p.lookup(root), rollback)
            (root / "index.sqlite").write_bytes(b"not a sqlite file")
            self.assertRaises(sqlite3.DatabaseError, p.cached, root)
            self.assertEqual(p.lookup(root), rollback)
            self.assertEqual(p.rebuild(root, w.state), rollback)
            self.log["after_rebuild"] = rollback
            (root / "objects" / original).write_bytes(b"corruption")
            self.assertRaises(p.Damaged, p.project, root, w.state)
        p.latest(root).write_bytes(b"bad manifest")
        self.assertRaises(p.Damaged, p.load, root)

    def test_space(self):
        with p.writer(self.root) as w:
            w.initialize()
        for stage in ("object_half", "manifest_half"):
            def inject(phase):
                if phase == stage:
                    raise OSError(errno.ENOSPC, "injected storage exhaustion")

            with self.assertRaises(OSError) as full:
                with p.writer(self.root, inject) as w:
                    w.segment(1, expected=1)
            self.assertEqual(full.exception.errno, errno.ENOSPC)
            self.assertEqual(p.load(self.root)["rev"], 1)
            self.log[stage] = full.exception.errno
        with p.writer(self.root) as w:
            w.segment(1, expected=1)
            self.assertEqual(p.scan(self.root, w.state)["prefix"], 1)

    def test_source(self):
        # Testing writer exclusion even when size and mtime remain stable.
        src = self.root / "incoming.dat"
        with src.open("wb") as writing:
            writing.write(b"partial")
            writing.flush()
            stamps = []
            for delay in (0, 3, 3):
                time.sleep(delay)
                st = src.stat()
                stamps.append((st.st_size, st.st_mtime_ns))
            self.assertEqual(len(set(stamps)), 1)
            with self.assertRaises(PermissionError) as busy:
                p.fingerprint(src)
            self.assertEqual(busy.exception.winerror, 32)
            writing.write(b"-end")
        first = p.fingerprint(src)
        alias = self.root / "same.dat"
        shutil.copyfile(src, alias)
        self.assertEqual(p.fingerprint(alias), first)
        old = src.stat()
        src.write_bytes(b"changed-end")
        os.utime(src, ns=(old.st_atime_ns, old.st_mtime_ns))
        self.assertEqual((src.stat().st_size, src.stat().st_mtime_ns), (old.st_size, old.st_mtime_ns))
        self.assertNotEqual(p.fingerprint(src), first)
        self.log.update(samples=len(stamps), held=busy.exception.winerror,
                        original=first, replacement=p.fingerprint(src))

    def test_snapshot(self):
        root = self.root / "archive"
        target = self.root / "restore"
        target.mkdir()
        keep = target / "unrelated"
        keep.write_bytes(b"existing")
        with p.writer(root) as w:
            w.initialize()
            w.segment(1, expected=1)
            w.edit("away")
            self.assertRaises(p.Changed, w.snapshot, target, 2)
            mark = w.state["edits"][-1]

            def damage(stage):
                (stage / "objects" / mark).write_bytes(b"truncated")

            self.assertRaises(p.Damaged, w.snapshot, target, 3, damage)
            self.assertEqual(list(target.iterdir()), [keep])
            original = p.rebuild(root, w.state)
            destination = w.snapshot(target, 3)
        self.assertNotEqual(target, destination)
        self.assertEqual(keep.read_bytes(), b"existing")
        self.assertFalse((destination / "index.sqlite").exists())
        _, progress, restored = self.restart(destination)
        self.assertEqual(restored, original)
        self.assertEqual(progress["prefix"], 1)
        self.log.update(nonempty="separate", restore_rev=restored["rev"], points=restored["points"])

    def test_cache(self):
        with p.writer(self.root) as w:
            w.initialize()
            w.segment(1, expected=1)
            initial = p.load(self.root)
            cache = self.root / "cache"
            cache.mkdir()
            now = time.time_ns()
            for key in ("thumb", "partial", "frame", "preview", "unknown"):
                path = cache / key
                path.write_bytes(key.encode())
                os.utime(path, ns=(now, now))
            catalog = {"thumb": "thumbnail", "partial": "import", "frame": "frame", "preview": "preview"}
            week = 7 * 86400 * 10**9
            self.assertEqual(p.expired(cache, catalog, now + week - 1), {})
            plan = p.expired(cache, catalog, now + week)
            self.assertEqual(set(plan), {"thumb", "frame", "preview"})
            (cache / "frame").write_bytes(b"changed")
            with (cache / "thumb").open("rb"):
                moved = p.retire(cache, catalog, plan, now + week)
            self.assertEqual(moved, ["preview"])
            self.assertTrue(all((cache / n).is_file() for n in ("thumb", "frame", "partial", "unknown")))
            self.assertEqual(initial, p.load(self.root))
            self.assertEqual(p.scan(self.root, initial)["prefix"], 1)
            self.log.update(preview=sorted(plan), retired=moved)


if __name__ == "__main__":
    if not __debug__ or sys.flags.optimize:
        sys.exit("Run without -O")
    folder = Path(__file__).resolve().parent
    RUN = folder.parents[1] / ".local" / "exp005" / uuid4().hex[:10]
    RUN.mkdir(parents=True)
    REPORT = dict(python=sys.version.split()[0], windows=sys.getwindowsversion().build,
                  sqlite=sqlite3.sqlite_version, tests={},
                  scripts={f.name: hashlib.sha256(f.read_bytes()).hexdigest()
                           for f in folder.glob("*.py")})
    print("EXP-005", RUN.name, flush=True)
    result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(Disk))
    REPORT.update(ok=result.wasSuccessful(), count=result.testsRun,
                  failures=[test.id() for test, _ in result.failures + result.errors])
    (RUN / "result.json").write_text(json.dumps(REPORT, indent=2), encoding="utf8")
    sys.exit(int(not REPORT["ok"]))
