"""EXP-022 f4. Mutation tests of the stored pair checker, without media."""
from copy import deepcopy
import hashlib
from pathlib import Path
import sys
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from experiments.exp022 import comparison as compare
from rl_audio.window import plan
from rl_clip import preview


def fixture():
    data = dict(sha256="a" * 64, keys=list(range(0, 1440, 30)), tail=1001,
                pts=[i * 1001 for i in range(1440)])
    index = compare.timeline(data)
    rows = []
    for first, count in ((0, 120), (1291, 120), (1307, 120), (1319, 120), (1320, 120), (1439, 1)):
        raw = [i * 1001 for i in range(first, first + count)]
        log = "".join(f"{n} {1001*n} {pts} 1/60000 1/60000\n" for n, pts in enumerate(raw))
        for mode in ("sequential", "seek"):
            attempts = []
            t = 100 * (1 + len(rows))
            if mode == "seek":
                w = plan(index, index.key_at(first), index.key_at(first + count - 1), None)
                args = preview._arguments(w, (first + count) * 1001, count, (320, 180))
                anchor = first // 30 * 30
                us = None
                if anchor:
                    us = anchor * 1001 * 1_000_000 // 60_000
                    p = args.index("-protocol_whitelist")
                    args[p:p] = ["-seek_timestamp", "1", "-ss", str(us) + "us", "-noaccurate_seek"]
                attempts.append(dict(anchor=anchor, us=us, args=args, start_ns=t + 1, end_ns=t + 2, error=None))
            clip = dict(source=[data["sha256"], 0, first, first + count - 1],
                        sha256="b" * 64, bytes=2000, stats=log, frames=[[p, n * 2002] for n, p in enumerate(raw)],
                        ticks=count * 1001, rgb=[f"{p:064x}" for p in raw])
            rows.append(dict(mode=mode, first=first, count=count, attempts=attempts, clip=clip,
                             started=t, ready=t + 4, checked=t + 7, closed=t + 8, released=True))
    return data, rows


class Record(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data, cls.rows = fixture()

    def reject(self, *changes):
        clone = deepcopy(self.rows)
        for path, value in changes:
            part = clone
            for k in path[:-1]:
                part = part[k]
            part[path[-1]] = value
        with self.assertRaises(ValueError):
            compare.verify(clone, self.data)

    def test_valid(self):
        self.assertEqual(compare.verify(self.rows, self.data),
                         dict(pairs=6, compared_frames=601, retries=0, sequential_fallback=0))

    def test_image(self):
        for path, value in ((["rgb", 96], "1" * 64), (["sha256"], "c" * 64), (["bytes"], 2001),
                            (["frames", 0, 1], 1), (["frames", 70, 0], 0), (["ticks"], 120119)):
            with self.subTest(path=path):
                self.reject(([5, "clip", *path], value))

    def test_bad_both(self):
        for field, value in (("stats", self.rows[10]["clip"]["stats"][:-1]), ("ticks", 1000),
                             ("frames", [[0, 0]]), ("rgb", []), ("bytes", True)):
            with self.subTest(field=field):
                self.reject(*[([i, "clip", field], value) for i in [10, 11]])

    def test_seek(self):
        for field, value in (("anchor", 1260), ("us", 0), ("args", []), ("start_ns", 4000),
                             ("end_ns", 0), ("error", "INVALID")):
            with self.subTest(field=field):
                self.reject(([3, "attempts", 0, field], value))
        self.reject(([3, "attempts"], []))
        self.reject(([0, "attempts"], self.rows[1]["attempts"]))

    def test_cumulative_attempt_deadline(self):
        limit = 120_000_000_000
        for retry in (False, True):
            for duration in (limit - 1, limit, limit + 1, limit + 1_000_000_000):
                with self.subTest(retry=retry, duration=duration):
                    rows = deepcopy(self.rows)
                    row = rows[3]
                    step = row["attempts"][0]
                    shift = duration - (step["end_ns"] - step["start_ns"])
                    for other in rows[4:]:
                        for field in ("started", "ready", "checked", "closed"):
                            other[field] += shift
                        for attempt in other["attempts"]:
                            attempt["start_ns"] += shift
                            attempt["end_ns"] += shift
                    for field in ("ready", "checked", "closed"):
                        row[field] += shift
                    step["end_ns"] += shift
                    if retry:
                        middle = step["start_ns"] + duration // 2
                        pts = self.data["pts"][1292:1411]
                        log = "".join(f"{n} {1001*n} {p} 1/60000 1/60000\n" for n, p in enumerate(pts))
                        failed = dict(step, end_ns=middle, error="INVALID", missing=1,
                                      suffix_sha256=hashlib.sha256(log.encode()).hexdigest())
                        row["attempts"].insert(0, failed)
                        stamp = 1260 * 1001 * 1_000_000 // 60_000
                        step.update(start_ns=middle + 1, anchor=1260, us=stamp, args=step["args"].copy())
                        step["args"][step["args"].index("-ss") + 1] = f"{stamp}us"
                    if duration < limit:
                        self.assertEqual(compare.verify(rows, self.data)["retries"], int(retry))
                    else:
                        with self.assertRaises(ValueError):
                            compare.verify(rows, self.data)

    def test_foreign_pair(self):
        changed = dict(self.data, sha256="f" * 64)
        with self.assertRaises(ValueError):
            compare.verify(self.rows, changed)

    def test_order_and_lifetime(self):
        for field, value in (("mode", "seek"), ("first", False), ("count", 119), ("released", 1),
                             ("closed", 105), ("started", 0), ("ready", 107), ("checked", 201)):
            with self.subTest(field=field):
                self.reject(([0, field], value))
        with self.assertRaises(ValueError):
            compare.verify(self.rows[:-1], self.data)


if __name__ == "__main__":
    unittest.main(verbosity=2)
