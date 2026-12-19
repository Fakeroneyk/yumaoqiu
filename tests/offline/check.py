"""Offline observer tests. The fixtures do not start RallyLens or use real connections."""
import contextlib
import io
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

TEST = Path(__file__).resolve().parent
sys.path.insert(0, str(TEST.parents[1] / "tools"))
import observe_offline as obs
from bundle_check import REQUIRED
sys.path.insert(0, str(TEST))
import exit_cases


def report():
    return dict(exit=[0], residual=0, unseen=0, notification_only=0,
                peak_core=1, peak_webview=4, peak_host=1,
                probe_host=2, probe_webview=1, probe_core=1, probes=2, hits=0)


class Observer(unittest.TestCase):
    def test_distinct_reader_requests(self):
        self.assertEqual(obs.sample_command(0), b"sample\n")
        self.assertEqual(obs.sample_command(1), b"sample-leaf\n")
        for bad in (-1, 2, True, "1", 0.0):
            with self.assertRaises(ValueError):
                obs.sample_command(bad)

    def test_missing_role_even_after_fast_reader(self):
        for missing in ("core", "webview"):
            row = report()
            row["probe_" + missing] = 0
            row["probes"] = 1000
            with self.assertRaises(ValueError):
                obs.complete(row)

    def test_archive_count_requires_integer_zero(self):
        folder = obs.workspace()
        key = "d" * 32
        manifest = folder / "work/archive/manifest.json"
        manifest.parent.mkdir(parents=True)
        manifest.write_text(json.dumps(dict(archive=key)))
        status = dict(code="OK", readOnly=False, privacyEnabled=True, privacySaved=True,
                      archiveDigest=obs.hashlib.sha256(key.encode("ascii")).hexdigest())
        for value in (0, False, 0.0, -0.0, "0", None, [], {}, 1, -1):
            with self.subTest(value=value):
                (folder / "status.json").write_text(json.dumps(dict(status, recordings=value)))
                if type(value) is int and value == 0:
                    self.assertEqual(obs.archive(folder, 0), obs.digest(manifest))
                else:
                    with self.assertRaises(ValueError):
                        obs.archive(folder, 0)

    def test_armed_marker_visibility(self):
        from unittest.mock import Mock
        marker = Mock()
        marker.read_bytes.side_effect = [FileNotFoundError(), PermissionError(13, "sharing"), b"1"]
        with patch.object(exit_cases.win, "WaitForSingleObject", return_value=exit_cases.win.WAIT_OBJECT_0), \
                patch.object(exit_cases.time, "sleep"):
            exit_cases.wait_for_marker(marker, 123)
        self.assertEqual(marker.read_bytes.call_count, 3)

    def test_marker_cannot_be_assumed(self):
        from unittest.mock import Mock
        marker = Mock()
        with patch.object(exit_cases.win, "WaitForSingleObject", return_value=exit_cases.win.WAIT_OBJECT_0), \
                patch.object(exit_cases.time, "sleep"):
            for content in (b"", b"0", b"11", b"1\n"):
                marker.read_bytes.return_value = content
                with self.assertRaisesRegex(ValueError, "missing fault"):
                    exit_cases.wait_for_marker(marker, 123)
            marker.read_bytes.side_effect = FileNotFoundError()
            with self.assertRaisesRegex(ValueError, "missing fault"):
                exit_cases.wait_for_marker(marker, 123)
            marker.read_bytes.side_effect = OSError(5, "I/O")
            with self.assertRaises(OSError):
                exit_cases.wait_for_marker(marker, 123)
            marker.read_bytes.side_effect = PermissionError(13, "sharing")
            with patch.object(exit_cases.time, "monotonic", side_effect=[0, 1, 11]), \
                    self.assertRaisesRegex(ValueError, "observer timeout"):
                exit_cases.wait_for_marker(marker, 123)

    def test_late_marker_does_not_pass(self):
        from unittest.mock import Mock
        for reads, times in (([b"1"], [0, 10.01]), ([FileNotFoundError(), b"1"], [0, 9.999, 10.01])):
            marker = Mock()
            marker.read_bytes.side_effect = reads
            with patch.object(exit_cases.win, "WaitForSingleObject", return_value=exit_cases.win.WAIT_TIMEOUT), \
                    patch.object(exit_cases.time, "monotonic", side_effect=times), \
                    self.assertRaisesRegex(ValueError, "observer timeout"):
                exit_cases.wait_for_marker(marker, 123)

    def test_all_observer_handles_get_a_close_attempt(self):
        with patch.object(exit_cases.win, "CloseHandle", side_effect=[OSError(), None, None]) as close:
            with self.assertRaises(OSError):
                exit_cases.close_handles(1, 2, 3)
        self.assertEqual([c.args for c in close.call_args_list], [(3,), (2,), (1,)])

    def test_cleanup_requires_confirmed_exit(self):
        api = exit_cases.win
        for denied in (False, True):
            for ended in (False, True):
                with self.subTest(denied=denied, ended=ended):
                    final = api.WAIT_OBJECT_0 if ended else api.WAIT_TIMEOUT
                    with patch.object(api, "WaitForSingleObject", side_effect=[api.WAIT_TIMEOUT, final]), \
                            patch.object(api, "TerminateProcess", side_effect=PermissionError() if denied else None) as end:
                        if ended:
                            exit_cases.finish_process(123)
                        else:
                            with self.assertRaisesRegex(ValueError, "observer cleanup timeout"):
                                exit_cases.finish_process(123)
                        end.assert_called_once_with(123, 5)
        with patch.object(api, "WaitForSingleObject", return_value=api.WAIT_OBJECT_0), \
                patch.object(api, "TerminateProcess") as end:
            exit_cases.finish_process(123)
            end.assert_not_called()

    def test_observer_loss(self):
        folder = obs.workspace()
        print("exit evidence", folder.relative_to(obs.ROOT), flush=True)
        for row in exit_cases.exercise(folder):
            with self.subTest(mode=row["mode"]):
                self.assertEqual(row["remaining"], 0)
                self.assertEqual(row["post_cleanup"], 0)

    def test_failed_assignment_never_resumes(self):
        folder = obs.workspace()
        with patch.object(obs.startup, "assign", return_value=False), \
                patch.object(obs.startup, "resume") as resume, self.assertRaises(ValueError):
            obs.run({}, None, [[sys.executable, "-B", "-I", "-c", "pass"]], folder, folder)
        resume.assert_not_called()

    def test_failed_job_limit_prevents_launch(self):
        folder = obs.workspace()
        with patch.object(obs, "associate", return_value=False) as configure, \
                patch.object(obs.startup, "assign") as assign, \
                patch.object(obs.startup, "resume") as resume:
            with self.assertRaises(ValueError):
                obs.run({}, None, [[sys.executable, "-B", "-I", "-c", "pass"]], folder, folder)
        self.assertEqual(configure.call_args.args[1], 9)
        assign.assert_not_called()
        resume.assert_not_called()

    def test_missing_creation_guard_has_no_unguarded_fallback(self):
        folder = obs.workspace()
        with patch.object(obs, "update", return_value=False) as update, \
                patch.object(obs, "launch") as launch, patch.object(obs.win, "CreateProcess") as ordinary:
            with self.assertRaises(ValueError):
                obs.run({}, None, [[sys.executable, "-B", "-I", "-c", "pass"]], folder, folder)
        self.assertEqual(update.call_args.args[2], obs.JOB_LIST)
        launch.assert_not_called()
        ordinary.assert_not_called()

    def test_arguments_require_pins(self):
        b, p = "a" * 12, "1" * 64
        valid = ["--build", b, "--manifest-sha256", p]
        self.assertEqual(obs.arguments(valid), (b, p))
        for args in ([], valid[:2], valid[2:], valid[:-1] + ["F" * 64],
                     ["--build", "../" + b] + valid[2:]):
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                obs.arguments(args)

    def test_pin_blocks_even_when_current_exists(self):
        args = ["--build", "a" * 12, "--manifest-sha256", "f" * 64]
        with patch.object(obs, "preflight", side_effect=ValueError), \
                patch.object(obs, "workspace") as allocate, \
                patch.object(obs, "launch") as create:
            with self.assertRaises(ValueError):
                obs.measure(args)
            allocate.assert_not_called()
            create.assert_not_called()

    def test_reject_missing_coverage_and_residue(self):
        obs.complete(report())
        for key in ("peak_host", "peak_core", "peak_webview", "probe_host",
                    "probe_core", "probe_webview", "probes", "exit", "residual", "unseen",
                    "notification_only"):
            value = [1] if key == "exit" else int(key in ("residual", "unseen", "notification_only"))
            with self.subTest(key=key), self.assertRaises(ValueError):
                obs.complete(dict(report(), **{key: value}))

    def test_new_process_notifications_alone_never_count(self):
        row = report()
        seen = {42, 43}
        obs.coverage(row, 3, seen, [42, 42, 44])
        self.assertEqual(row["notified"], 2)
        self.assertEqual(row["notification_only"], 1)
        self.assertEqual(row["observed"], 2)
        self.assertEqual(row["unseen"], 1)
        with self.assertRaises(ValueError):
            obs.complete(row)
        obs.coverage(row, 2, seen, [42, 44])
        with self.assertRaises(ValueError):
            obs.complete(row)
        obs.coverage(row, 2, seen, [42, 42])
        self.assertEqual(row["verified_notifications"], 1)
        self.assertEqual(row["tree_only"], 1)
        obs.complete(row)

    def test_port_only_wakes_observation(self):
        post = obs.startup.bind("PostQueuedCompletionStatus", obs.w.BOOL, obs.w.HANDLE,
                                obs.w.DWORD, obs.c.c_size_t, obs.w.LPVOID)
        job = obs.startup.create(None, None)
        self.assertTrue(job)
        try:
            with obs.notification_port(job) as port:
                self.assertIsNone(obs.receive(port, 0))
                self.assertTrue(post(port, obs.NEW_PROCESS, obs.JOB_KEY, 555))
                candidate = obs.receive(port, 50)
                self.assertEqual(candidate, 555)
                seen = set()
                with patch.object(obs.startup, "open_pid") as opener:
                    self.assertEqual(obs.tree(job, seen, candidate)["active"], 0)
                    opener.assert_not_called()
                self.assertFalse(seen)
                self.assertTrue(post(port, obs.NEW_PROCESS, 0, 555))
                with self.assertRaises(ValueError):
                    obs.receive(port, 50)
        finally:
            obs.win.CloseHandle(job)

    def test_real_digest_mismatch_and_added_file(self):
        folder = obs.workspace() / "aabbccddeeff"
        folder.mkdir()
        files = {}
        for name in REQUIRED:
            target = folder / name
            target.parent.mkdir(exist_ok=True)
            target.write_bytes(b"non-executable fixture")
            files[name] = obs.digest(target)
        manifest = folder / "bundle.json"
        manifest.write_text(json.dumps(dict(build=folder.name, files=files)))
        pin = obs.digest(manifest)
        obs.preflight(folder, pin)
        with self.assertRaises(ValueError):
            obs.preflight(folder, "f" * 64)
        (folder / "RallyLens.exe").write_bytes(b"tampered")
        with self.assertRaises(ValueError):
            obs.preflight(folder, pin)
        (folder / "RallyLens.exe").write_bytes(b"non-executable fixture")
        (folder / "unknown.txt").write_bytes(b"extra")
        with self.assertRaises(ValueError):
            obs.preflight(folder, pin)

    def test_truncated_job_never_opens_a_pid(self):
        def truncated(job, kind, out, length, written):
            out._obj.assigned = 129
            return True
        with patch.object(obs.startup, "query", side_effect=truncated), \
                patch.object(obs.startup, "open_pid") as opener:
            with self.assertRaises(ValueError):
                obs.tree(None, set())
            opener.assert_not_called()

    def test_partial_snapshot_uses_only_fresh_ids(self):
        def exiting(job, kind, raw, length, written):
            current = raw._obj
            if not samples:
                current.assigned, current.count, current.pids[0] = 2, 1, 777
            else:
                current.assigned, current.count, current.pids[0] = 1, 1, 112
            samples.append(current)
            return True
        samples = []
        seen = set()
        with patch.object(obs.startup, "query", side_effect=exiting), \
                patch.object(obs.startup, "open_pid", return_value=0) as opener:
            row = obs.tree(None, seen, 777)
        self.assertEqual(len(samples), 2)
        self.assertIsNot(samples[0], samples[1])
        opener.assert_called_once_with(obs.startup.QUERY_LIMITED, False, 112)
        self.assertEqual((row["active"], row["missed"], row["retries"]), (1, 1, 1))
        self.assertFalse(seen)

    def test_only_bounded_truncation_is_retried(self):
        for ok, assigned, ids, attempts in ((False, 2, [1], 1), (True, 2, [1], 3),
                                            (True, 129, [1], 1), (True, 0, [1], 1),
                                            (True, 1, [0], 1), (True, 1, [2**32], 1),
                                            (True, 2, [8, 8], 1)):
            def invalid(job, kind, raw, length, written):
                raw._obj.assigned, raw._obj.count = assigned, len(ids)
                raw._obj.pids[:len(ids)] = ids
                return ok
            with self.subTest(ok=ok, assigned=assigned, ids=ids), \
                    patch.object(obs.startup, "query", side_effect=invalid) as query, \
                    patch.object(obs.startup, "open_pid") as opener:
                with self.assertRaises(ValueError):
                    obs.tree(None, set())
                self.assertEqual(query.call_count, attempts)
                opener.assert_not_called()

    def test_two_partial_snapshots_then_empty_still_requires_coverage(self):
        counts = iter([1, 1, 0])

        def leaving(job, kind, raw, length, written):
            raw._obj.assigned = next(counts)
            return True

        seen = set()
        with patch.object(obs.startup, "query", side_effect=leaving):
            self.assertEqual(obs.tree(None, seen)["retries"], 2)
        row = report()
        obs.coverage(row, 1, seen, [7])
        with self.assertRaises(ValueError):
            obs.complete(row)

    def test_retry_counts_and_failure_codes(self):
        row = dict.fromkeys(obs.COUNTERS, 0)
        for n in (0, 1, 2):
            self.assertEqual(obs.decode(json.dumps(dict(row, retries=n)))["retries"], n)
        for invalid in (3, -1, True):
            with self.assertRaises(ValueError):
                obs.decode(json.dumps(dict(row, retries=invalid)))
        self.assertEqual(obs.failure_code(ValueError("job list incomplete")), "job list incomplete")
        self.assertEqual(obs.failure_code(ValueError("sensitive file name")), "unspecified")
        self.assertEqual(obs.failure_code(OSError("job query")), "unspecified")

    def test_bad_counters_cannot_report_a_quiet_sample(self):
        row = dict.fromkeys(obs.COUNTERS, 0)
        valid = dict(row, seen=1, host=1)
        self.assertEqual(obs.decode(json.dumps(valid)), valid)
        for diff in (dict(seen=-1), dict(missed=True), dict(host=3),
                     dict(address="192.0.2.2"), dict(pid=12), dict(udp=1)):
            with self.subTest(diff=diff), self.assertRaises(ValueError):
                obs.decode(json.dumps(dict(valid, **diff)))
        with self.assertRaises(ValueError):
            obs.decode("{}")
        with self.assertRaises(ValueError):
            obs.decode("not-json")

    def test_hit_cannot_be_overwritten_by_a_later_quiet_sample(self):
        for key in ("listen", "bound", "remote", "loop", "unknown", "udp", "stale"):
            with self.subTest(key=key):
                row = report()
                counts = dict.fromkeys(obs.COUNTERS, 0)
                sample = dict(counts, seen=1, host=1, **{key: 1})
                if key != "stale":
                    sample["hits_host"] = 1
                obs.record(row, obs.decode(json.dumps(sample)))
                obs.record(row, counts)
                self.assertEqual(row["hits"], 1)
                self.assertEqual(row["probe_" + key], 1)

    def test_compiled_cases(self):
        folder = obs.workspace()
        binary = obs.compile_probe(folder, tests=True)
        run = subprocess.run([binary], cwd=folder, capture_output=True, timeout=20,
                             creationflags=subprocess.CREATE_NO_WINDOW)
        self.assertEqual(run.returncode, 0)
        self.assertEqual(run.stdout.strip(), b"PASS offline probe cases")
        self.assertEqual(run.stderr, b"")


if __name__ == "__main__":
    unittest.main(verbosity=2)
