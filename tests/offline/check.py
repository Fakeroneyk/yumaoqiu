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


def detail(**values):
    fields = ("member_us tcp_queue_us tcp_us udp_queue_us udp_us join_us recheck_us "
              "tcp_direct udp_direct gone_exited gone_outside gone_identity gone_unknown")
    return dict(dict.fromkeys(fields.split(), 0), **values)


def reply(counts, **extra):
    return (json.dumps({**counts, **detail(), **extra}) + "\r\n").encode("ascii")


def reading(reader=0, seq=1, offset=0, **values):
    counters = dict(dict.fromkeys(obs.COUNTERS, 0), host=1, seen=1)
    values.setdefault("elapsed_ns", (values.get("end_ms", offset + 8) - offset) * 10**6)
    return dict(dict(counters, reader=reader, seq=seq, start_ms=offset,
                     worker_ms=offset+1, flushed_ms=offset+2, read_ms=offset+6,
                     checked_ms=offset+7, end_ms=offset+8,
                     detail=detail(member_us=150, tcp_queue_us=30, tcp_us=2900, udp_queue_us=50,
                                   udp_us=2000, join_us=3000, recheck_us=30)), **values)


def phase(samples):
    row = dict(network=samples, hits=0, probes=0, confirmed=sum(bool(s["seen"]) for s in samples))
    row["submitted"] = [sum(sample["reader"] == i for sample in samples) for i in range(2)]
    for sample in samples:
        obs.record(row, {name: sample[name] for name in obs.COUNTERS})
    return row


class Timing(unittest.TestCase):
    def test_probe_envelope(self):
        counts = dict(dict.fromkeys(obs.COUNTERS, 0), host=1, seen=1)
        # The two providers overlap. Their sum may exceed the join time.
        metrics = reading()["detail"]
        data = reply(counts, **metrics)
        self.assertEqual(obs.decode(data, 0), (counts, metrics))
        direct = dict(metrics, tcp_direct=1)
        self.assertEqual(obs.decode(reply(counts, **direct), 1), (counts, direct))
        for invalid in (data.rstrip(), data[:-8], data+b"{}\n", b" " * 2048+data,
                        data.replace(b'{"seen"', b'{"seen":0,"seen"'),
                        data.replace(b'"member_us": 150, ', b''),
                        reply(counts, **direct), reply(counts, tcp_direct=2), reply(counts, udp_direct=True),
                        reply(counts, pid=1), reply(counts, tcp_us=-1), reply(counts, udp_us=1.0),
                        reply(counts, gone_unknown=1), reply(counts, tcp_queue_us=3, tcp_us=4, join_us=5),
                        reply(counts, member_us=2**31), reply(counts, seen=129, host=129),
                        reply(counts, hits_core=1, udp=1), reply(counts, stale=1),
                        reply(counts, host=0, seen=0, join_us=5)):
            with self.subTest(invalid=invalid[:40]), self.assertRaises(ValueError):
                obs.decode(invalid, 0)

    def test_lost_identity_is_not_automatically_an_exit(self):
        for category in ("gone_exited", "gone_outside", "gone_identity", "gone_unknown"):
            counts = dict(dict.fromkeys(obs.COUNTERS, 0), missed=1, stale=2, gone=1)
            row, info = obs.decode(reply(counts, **{category: 1}), 0)
            self.assertEqual((row["seen"], row["missed"], info[category]), (0, 1, 1))
            with self.assertRaises(ValueError):
                obs.decode(reply(counts), 0)

    def test_queue_read_and_collection_are_separate(self):
        for diff in (dict(start_ms=0, worker_ms=400, flushed_ms=401, read_ms=409,
                          checked_ms=410, end_ms=411),
                     dict(read_ms=660, checked_ms=661, end_ms=670),
                     dict(end_ms=700)):
            row = phase([reading(**diff), reading(1)])
            obs.summarize_readers(row)
            self.assertEqual([x["confirmed"] for x in row["readers"]], [1, 1])
        for invalid in (dict(worker_ms=-1), dict(worker_ms=True), dict(flushed_ms=0),
                        dict(read_ms=1), dict(checked_ms=float("nan")), dict(end_ms=6),
                        dict(end_ms=8000), dict(seq=0), dict(seq=True), dict(reader=False),
                        dict(reader=2), dict(detail=detail(member_us=9000)),
                        dict(detail=detail(join_us=7000))):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                obs.summarize_readers(phase([reading(**invalid)]))

    def test_per_reader_sequence_and_totals(self):
        row = phase([reading(), reading(1), reading(seq=2, offset=8)])
        obs.summarize_readers(row)
        self.assertEqual([x["requests"] for x in row["readers"]], [2, 1])
        for change in (dict(probes=2), dict(confirmed=2), dict(hits=1), dict(probe_host=2)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                obs.summarize_readers(dict(row, **change))
        for seq, start in ((1, 8), (2, 7), (3, 9)):
            with self.subTest(seq=seq, start=start), self.assertRaises(ValueError):
                obs.summarize_readers(phase([reading(), reading(seq=seq, offset=start)]))

    def test_missing_reader_is_not_masked_or_counted_as_a_hit(self):
        missing = reading(host=0, seen=0, gone=1, detail=detail(gone_unknown=1))
        for samples, expect in (([reading(1)], [0]), ([missing, reading(1)], [0]),
                                ([reading()], [1]), ([reading(), reading(1)], [])):
            runs = []
            for name in ("first", "reopen", "privacy", "restore"):
                row = dict(phase(samples if name == "first" else [reading(), reading(1)]), phase=name)
                obs.summarize_readers(row)
                runs.append(row)
            result = dict(runs=runs)
            self.assertEqual(obs.verdict(result), 1 if expect else 0)
            self.assertEqual(result["status"], "incomplete" if expect else "sampled")
            self.assertEqual(result["reader_gaps"], [dict(phase="first", reader=i) for i in expect])
            self.assertEqual(result["aggregate_status"], "sampled")

    def test_verdict_rechecks_both_readers_against_samples(self):
        for wrong in ("drop", "count", "type", "hit"):
            runs = []
            for name in ("first", "reopen", "privacy", "restore"):
                row = dict(phase([reading(), reading(1)]), phase=name)
                obs.summarize_readers(row)
                runs.append(row)
            readers = runs[-1]["readers"]
            if wrong == "drop":
                readers.pop()
            elif wrong == "count":
                readers[1]["confirmed"] += 1
            elif wrong == "type":
                readers[1]["confirmed"] = True
            else:
                runs[-1]["hits"] = 1
            with self.subTest(wrong=wrong), self.assertRaisesRegex(ValueError, "reader mismatch"):
                obs.verdict(dict(runs=runs))

    def test_late_stale_and_current_hits_survive_missing_coverage(self):
        for late in (reading(reader=1, seq=2, offset=10, host=0, seen=0, gone=1, stale=1,
                             detail=detail(gone_identity=1)),
                     reading(reader=1, seq=2, offset=10, unknown=1, hits_host=1)):
            runs = []
            for name in ("first", "reopen", "privacy", "restore"):
                data = [reading(1), late] if name == "reopen" else [reading(), reading(1)]
                row = dict(phase(data), phase=name)
                obs.summarize_readers(row)
                runs.append(row)
            result = dict(runs=runs)
            self.assertEqual(obs.verdict(result), 3)
            self.assertEqual(result["status"], "investigate")
            self.assertEqual(result["reader_gaps"], [dict(phase="reopen", reader=0)])
            self.assertEqual(runs[1]["readers"][1]["hits"], 1)

    def test_drain_records_ready_results_before_waiting(self):
        from concurrent.futures import Future

        first, second = Future(), Future()
        counts = dict(dict.fromkeys(obs.COUNTERS, 0), seen=1, host=1)
        earlier = 1000000
        later = 2000000
        second.set_result((counts, detail(), (later, later, later+1, later+2)))
        row = dict(probes=0, hits=0, network=[])
        pending = {0: (1, earlier, first), 1: (1, later, second)}

        def wake(futures, timeout, return_when):
            self.assertEqual([x["reader"] for x in row["network"]], [1])
            self.assertEqual(list(futures), [first])
            self.assertAlmostEqual(timeout, 7.998)
            first.set_result((counts, detail(), (earlier, later, later+1, later+2)))
            return {first}, set()

        with patch.object(obs.time, "perf_counter_ns", return_value=3000000), \
                patch.object(obs, "wait", side_effect=wake) as waited:
            obs.collect(row, pending, 0, drain=True)
        self.assertEqual(waited.call_count, 1)
        self.assertEqual((row["probes"], pending), (2, {}))
        self.assertEqual([x["reader"] for x in row["network"]], [1, 0])

    def test_completed_hit_survives_other_reader_error(self):
        from concurrent.futures import Future

        failed, hit = Future(), Future()
        failed.set_exception(ValueError("incomplete probe response"))
        counts = dict(dict.fromkeys(obs.COUNTERS, 0), seen=1, core=1, hits_core=1, loop=1)
        hit.set_result((counts, detail(), (1, 2, 3, 4)))
        row = dict(probes=0, hits=0, network=[])
        pending = {0: (1, 0, failed), 1: (1, 1, hit)}
        with patch.object(obs.time, "perf_counter_ns", return_value=10), \
                self.assertRaisesRegex(ValueError, "incomplete probe response"):
            obs.collect(row, pending, 0, drain=False)
        self.assertEqual((row["hits"], row["probes"], row["network"][0]["reader"]), (1, 1, 1))

    def test_peer_ready_while_propagating_reader_error(self):
        from concurrent.futures import Future

        peer = Future()
        counts = dict(dict.fromkeys(obs.COUNTERS, 0), seen=1, host=1, hits_host=1, udp=1)

        class Failed(Future):
            def result(self):
                peer.set_result((counts, detail(), (1, 2, 3, 4)))
                return super().result()

        failed = Failed()
        failed.set_exception(ValueError("incomplete probe response"))
        pending = {0: (1, 0, peer), 1: (1, 1, failed)}
        row = dict(probes=0, hits=0, network=[])
        with patch.object(obs.time, "perf_counter_ns", return_value=10), \
                patch.object(obs, "wait") as waited, self.assertRaisesRegex(ValueError, "incomplete probe response"):
            obs.collect(row, pending, 0, drain=True)
        waited.assert_not_called()
        self.assertEqual((row["hits"], row["probes"], pending), (1, 1, {}))

    def test_historical_counts_are_exact_integers(self):
        original = reading()
        shared = {key: original[key] for key in ("reader", *obs.COUNTERS)}
        self.assertEqual(obs.reader_totals([shared])[0]["confirmed"], 1)
        for key, value in (("seen", True), ("gone", -1), ("stale", 0.0), ("hits_host", False),
                           ("host", 0), ("seen", 2**31), ("udp", 1)):
            with self.subTest(key=key), self.assertRaises(ValueError):
                obs.reader_totals([dict(shared, **{key: value})])

    def test_warmup_deadlines_do_not_stack_or_count_as_run(self):
        from concurrent.futures import Future

        warm, later = Future(), Future()
        counts = dict(dict.fromkeys(obs.COUNTERS, 0), host=1, seen=1)
        warm.set_result((counts, detail(), (100, 101, 103, 105)))
        row = dict(probes=0, network=[], hits=0)
        with patch.object(obs.time, "perf_counter_ns", side_effect=[0, 100, 200, 7000000000, 7000000100]), \
                patch.object(obs, "wait", return_value=(set(), {later})) as waited, \
                self.assertRaisesRegex(ValueError, "probe timeout"):
            obs.warmup(row, [lambda: warm, lambda: later], [None])
        self.assertAlmostEqual(waited.call_args.kwargs["timeout"], 1.0000001)
        self.assertEqual((row["probes"], row["network"], row["hits"]), (0, [], 0))
        self.assertEqual(len(row["suspended"]), 1)
        later.set_result((dict(counts, hits_host=1, udp=1), detail(), (201, 202, 203, 204)))
        with patch.object(obs.time, "perf_counter_ns", side_effect=[0, 100, 200, 400, 500]), \
                self.assertRaisesRegex(ValueError, "suspended coverage"):
            obs.warmup(row, [lambda: warm, lambda: later], [None])
        self.assertEqual(row["suspended"][1]["udp"], 1)
        self.assertEqual((row["hits"], row["probes"]), (0, 0))

    def test_timeout_boundary_uses_raw_clock(self):
        from concurrent.futures import Future

        completed = Future()
        counts = dict(dict.fromkeys(obs.COUNTERS, 0), host=1, seen=1, listen=1, hits_host=1)
        completed.set_result((counts, detail(), (1001, 2002, 3003, 4004)))
        for delta in (-1, 0, 1):
            row = dict(probes=0, hits=0, network=[], confirmed=1, submitted=[1, 0])
            pending = {0: (1, 999, completed)}
            with patch.object(obs.time, "perf_counter_ns", return_value=8000000999 + delta):
                if delta < 0:
                    obs.collect(row, pending, 0, drain=True)
                    obs.summarize_readers(row)
                else:
                    with self.assertRaisesRegex(ValueError, "probe timeout"):
                        obs.collect(row, pending, 0, drain=True)
            self.assertEqual(row["hits"], 1)
            self.assertEqual(row["network"][0]["elapsed_ns"], 8000000000 + delta)

    def test_final_reader_gap_cannot_disappear_by_dropping_a_row(self):
        row = phase([reading(), reading(1)])
        obs.summarize_readers(row)
        for wrong in ([1, 2], [1, False], [1], [1, 1, 0]):
            with self.subTest(value=wrong), self.assertRaises(ValueError):
                obs.summarize_readers(dict(row, submitted=wrong))
        for key in ("confirmed", "probe_host", "hits", "probe_other"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                obs.summarize_readers(dict(row, **{key: float(row[key])}))

    def test_no_sleep_during_observation_and_no_deadline_reset(self):
        from concurrent.futures import Future

        pending = {0: (1, 0, Future()), 1: (1, 5000000, Future())}
        with patch.object(obs.time, "perf_counter_ns", return_value=7999000000), \
                patch.object(obs, "wait") as waited:
            obs.collect({}, pending, 0, drain=False)
            waited.assert_not_called()
        with patch.object(obs.time, "perf_counter_ns", return_value=8000000000), \
                self.assertRaisesRegex(ValueError, "probe timeout"):
            obs.collect({}, pending, 0, drain=True)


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
            self.assertEqual(obs.decode(reply(dict(row, retries=n)), 0)[0]["retries"], n)
        for invalid in (3, -1, True):
            with self.assertRaises(ValueError):
                obs.decode(reply(dict(row, retries=invalid)), 0)
        self.assertEqual(obs.failure_code(ValueError("job list incomplete")), "job list incomplete")
        self.assertEqual(obs.failure_code(ValueError("sensitive file name")), "unspecified")
        self.assertEqual(obs.failure_code(OSError("job query")), "unspecified")

    def test_bad_counters_cannot_report_a_quiet_sample(self):
        row = dict.fromkeys(obs.COUNTERS, 0)
        valid = dict(row, seen=1, host=1)
        self.assertEqual(obs.decode(reply(valid), 0)[0], valid)
        for diff in (dict(seen=-1), dict(missed=True), dict(host=3),
                     dict(address="192.0.2.2"), dict(pid=12), dict(udp=1)):
            with self.subTest(diff=diff), self.assertRaises(ValueError):
                obs.decode(reply(dict(valid, **diff)), 0)
        with self.assertRaises(ValueError):
            obs.decode(b"{}\n", 0)
        with self.assertRaises(ValueError):
            obs.decode(b"not-json\n", 0)

    def test_hit_cannot_be_overwritten_by_a_later_quiet_sample(self):
        for key in ("listen", "bound", "remote", "loop", "unknown", "udp", "stale"):
            with self.subTest(key=key):
                row = report()
                counts = dict.fromkeys(obs.COUNTERS, 0)
                sample = dict(counts, seen=1, host=1, **{key: 1})
                if key != "stale":
                    sample["hits_host"] = 1
                else:
                    sample["gone"] = 1
                obs.record(row, obs.decode(reply(sample, gone_unknown=sample["gone"]), 0)[0])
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
