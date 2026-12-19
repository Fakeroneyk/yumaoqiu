"""EXP-015 j02 probes. No media, package, desktop or system-wide enumeration."""
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

SCRIPT = Path(__file__).resolve()
ROOT = SCRIPT.parents[2]


def _probe(case):
    folder = Path(os.environ["TMP"])
    if (Path.cwd() != ROOT or folder.parent != ROOT / ".local/exp015"
            or os.environ["TEMP"] != str(folder) or not (folder / "samples.json").is_file()
            or not sys.flags.isolated or not sys.flags.dont_write_bytecode
            or sys.flags.utf8_mode != 1 or "error" not in sys.warnoptions):
        return 91
    if case in ("leaf", "sleeper"):
        data = b"j" * (8 * 1024 * 1024)
        hashlib.sha256(data).digest()
        time.sleep(0.2 if case == "leaf" else 30)
        return 0
    if case not in ("normal", "nonzero", "timeout", "orphan"):
        return 92
    role = "sleeper" if case in ("timeout", "orphan") else "leaf"
    command = [sys.executable, "-I", "-B", "-X", "utf8", "-W", "error", str(SCRIPT), "--probe", role]
    with subprocess.Popen(command, creationflags=subprocess.CREATE_NO_WINDOW) as child:
        if case == "orphan":
            time.sleep(0.3)
            os._exit(0)  # Leave a live child behind a zero exit for the observer.
        if child.wait():
            return 93
    return 17 if case == "nonzero" else 0


if __name__ == "__main__" and sys.argv[1:2] == ["--probe"]:
    raise SystemExit(_probe(sys.argv[2]) if len(sys.argv) == 3 else 94)

sys.path.insert(0, str(SCRIPT.parent))
_before = sys.path[:]
import observe


class Observation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        stack = ExitStack()
        cls.addClassCleanup(stack.close)
        base = observe.BASE
        observe.files.require_local(base)
        for path in reversed(base.parents):
            if path != Path(base.anchor):
                stack.enter_context(observe.files.pin(path))
        base.mkdir(exist_ok=True)
        stack.enter_context(observe.files.pin(base))

    def fresh(self):
        folder = Path(tempfile.mkdtemp(dir=observe.BASE))
        self.enterContext(observe.files.pin(folder))
        return folder

    def test_guard(self):
        self.assertEqual(_before, sys.path)
        folder = self.fresh()
        for bad in (str(folder), Path(folder.name), folder.parent, folder / folder.name,
                    folder.with_name("tmp--------"), folder / ".." / folder.name,
                    Path("//invalid/share") / folder.name):
            with self.assertRaises(ValueError):
                observe._test_measure(bad, "normal")
        for bad in (True, 0, -2, 601, float("nan"), float("inf"), "1"):
            with self.assertRaises(ValueError):
                observe._test_measure(folder, "normal", bad)
        for bad in ("", None, "-c", "normal --probe", object()):
            with self.assertRaises(ValueError):
                observe._test_measure(folder, bad)
        self.assertEqual(list(folder.iterdir()), [])
        marker = folder / "samples.json"
        with marker.open("xb") as out:
            out.write(b"preserve")
        with self.assertRaises(ValueError):
            observe._test_measure(folder, "normal")
        self.assertEqual(marker.read_bytes(), b"preserve")

    def check_case(self, case, code, timed_out=False, forced=False):
        folder = self.fresh()
        result = observe._test_measure(folder, case, timeout_s=1.5 if timed_out else 10)
        print(case, folder.name, json.dumps(result, sort_keys=True), flush=True)
        self.assertEqual([item.name for item in folder.iterdir()], ["samples.json"])
        raw = (folder / "samples.json").read_bytes()
        self.assertEqual(result.pop("samples_sha256"), hashlib.sha256(raw).hexdigest())
        data = json.loads(raw)
        self.assertEqual(data["summary"], result)
        self.assertEqual(result["exit"], code)
        self.assertIs(result["timed_out"], timed_out)
        self.assertIs(result["forced"], forced)
        self.assertIs(result["ok"], case == "normal")
        self.assertEqual(result["remaining"], 0)
        self.assertGreaterEqual(result["total"], 2)
        self.assertEqual(result["period_ms"], 20)
        self.assertGreater(result["peak_job_commit_bytes"], 0)
        ticks = result["cpu_user_100ns"] + result["cpu_kernel_100ns"]
        self.assertGreater(ticks, 0)
        self.assertEqual(result["cpu_seconds"], ticks / 10_000_000)
        if timed_out:
            self.assertGreaterEqual(result["wall_ns"], 1_500_000_000)
            self.assertLess(result["wall_ns"], 10_000_000_000)

        rows = data["rows"]
        self.assertEqual(result["sample_count"], len(rows))
        self.assertGreater(len(rows), 2)
        members = {}
        missed = 0
        last, gap = 0, 0
        working, private = [], []
        for row in rows:
            self.assertEqual(set(row), {"at_ns", "active", "retries", "members", "missed"})
            self.assertGreater(row["at_ns"], last)
            gap = max(gap, row["at_ns"] - last)
            last = row["at_ns"]
            seen = set()
            ws = pv = 0
            for record in row["members"]:
                self.assertEqual(set(record), {"member", "role", "working_set_bytes", "private_bytes"})
                self.assertEqual(members.setdefault(record["member"], record["role"]), record["role"])
                seen.add(record["member"])
                ws += record["working_set_bytes"]
                pv += record["private_bytes"]
            self.assertEqual(len(seen), len(row["members"]))
            self.assertEqual(row["active"] - len(seen), row["missed"])
            missed += row["missed"]
            working.append(ws)
            private.append(pv)
        self.assertEqual(set(members), set(range(1, len(members) + 1)))
        self.assertEqual(list(members.values()).count("python"), 2, members)
        self.assertLessEqual(set(members.values()), {"python", "console"})
        self.assertEqual(result["observed"], len(members))
        self.assertEqual(result["unseen"], result["total"] - len(members))
        self.assertEqual(result["missed"], missed)
        self.assertEqual(result["max_gap_ns"], max(gap, result["wall_ns"] - last))
        self.assertEqual(result["peak_working_set_bytes"], max(working))
        self.assertEqual(result["peak_private_bytes"], max(private))
        self.assertGreater(min(max(working), max(private)), 8 * 1024 * 1024)

    def test_normal(self):
        self.check_case("normal", 0)

    def test_nonzero(self):
        self.check_case("nonzero", 17)

    def test_timeout(self):
        self.check_case("timeout", 5, timed_out=True, forced=True)

    def test_slow_sample_past_deadline(self):
        from unittest.mock import patch

        folder = self.fresh()
        sample = observe._sample

        def delayed_sample(job, began, identities):
            row = sample(job, began, identities)
            # The real leaf sleeps 200 ms. The observer wakes up after both
            # the 100 ms deadline and the normal exit of the process tree.
            time.sleep(1.25)
            return row

        with patch.object(observe, "_sample", delayed_sample):
            result = observe._test_measure(folder, "normal", timeout_s=0.1)
        print("slow_sample", folder.name, json.dumps(result, sort_keys=True), flush=True)
        raw = (folder / "samples.json").read_bytes()
        self.assertEqual(result.pop("samples_sha256"), hashlib.sha256(raw).hexdigest())
        self.assertEqual(json.loads(raw)["summary"], result)
        self.assertGreaterEqual(result["wall_ns"], 100_000_000)
        self.assertEqual(result["exit"], 0)
        self.assertEqual(result["remaining"], 0)
        self.assertIs(result["forced"], False)
        self.assertIs(result["timed_out"], True)
        self.assertIs(result["ok"], False)

    def test_orphan(self):
        self.check_case("orphan", 0, forced=True)


if __name__ == "__main__":
    unittest.main()
