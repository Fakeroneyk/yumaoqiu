"""Run only under run.py with a disposable loopback fixture and isolated environment."""
import copy
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import secrets
import sys
from threading import Barrier
import time
import tracemalloc

sys.path.insert(0, str(Path(__file__).resolve().parent))
from protocol import Gate, Reject, observe_network, rules, wire_bytes


def exchange(op, **fields):
    print(json.dumps(dict(op=op, **fields)), flush=True)
    return json.loads(sys.stdin.readline())


EXAMPLE = {
    "version": 1, "kind": "match", "skill": "吊上网", "good": 1, "bad": 1,
    "examples": [
        {"id": "E1", "ok": False, "state": "主动", "end": "非受迫失误"},
        {"id": "E2", "ok": True, "state": "主动", "end": "直接制胜"},
    ],
}
URL = "https://coach.invalid/v1"
MODEL = "mock-a"
KEY = secrets.token_hex(32)
KEY_HASH = hashlib.sha256(KEY.encode()).hexdigest()


def check(condition):
    if not condition:
        raise AssertionError


def refused(code, fn, *args):
    try:
        fn(*args)
    except Reject as exc:
        check(exc.args == (code,))
        return
    raise AssertionError


def run():
    started_cpu = time.process_time_ns()
    tracemalloc.start()
    port = exchange("ready")["port"]
    observed = observe_network(port)
    rows = []

    @contextmanager
    def case(name, posts=0, fault="ok", duration=2, no_body=0):
        exchange("begin", mode=fault, key_hash=KEY_HASH)
        connects = observed["allowed"]
        started = time.monotonic_ns()
        now = [0]
        gate = Gate(port, clock=lambda: now[0], timeout=duration)
        try:
            yield gate, now
            stats = exchange("stats", wait_close=bool(no_body))
            connections = observed["allowed"] - connects
            check(stats["posts"] == posts and connections == posts + no_body)
            check(stats["empty"] == no_body)
            check(stats["auth_ok"] == posts and stats["path_ok"] == posts)
            check(KEY not in json.dumps([gate.log, gate.export_settings(), rows]))
            check("Authorization" not in str(gate.log))
            if fault == "partial":
                check(stats["partial"] and stats["partial_bytes"] == 1)
            rows.append(dict(case=name, posts=stats["posts"], connections=connections,
                             empty=stats["empty"], auth_ok=stats["auth_ok"], path_ok=stats["path_ok"],
                             expected=posts, reason=gate.log[:],
                             us=(time.monotonic_ns() - started) // 1000))
            if fault == "partial":
                rows[-1]["partial_bytes"] = stats["partial_bytes"]
        except Exception as exc:
            tb = exc.__traceback__
            lines = []
            while tb:
                lines.append(tb.tb_lineno)
                tb = tb.tb_next
            rows.append(dict(case=name, expected=posts, posts=exchange("stats")["posts"],
                             connections=observed["allowed"] - connects,
                             failed=type(exc).__name__, lines=lines))
        finally:
            gate.cancel()
            exchange("release")

    def configure(g):
        g.configure("custom", URL, MODEL)
        g.bind(KEY)
        g.set_privacy(False)

    def authorize(g, data=EXAMPLE, purpose="review"):
        configure(g)
        preview = g.preview(purpose, data)
        return g.confirm(preview)

    def send(g, grant, code, data=EXAMPLE, purpose="review"):
        result = g.dispatch(grant, purpose, data)
        check(result.code == code)
        source = {"accepted": "fixture", "stale": "discard"}.get(code, "rules")
        check(result.source == source)
        if source == "rules":
            check(result.question == rules(data).question)
        if source == "discard":
            check(not result.question and not result.refs)
        return result

    with case("default_rules") as (g, _):
        check(g.private and rules(EXAMPLE).refs == ("E1", "E2"))
        check(rules(dict(EXAMPLE, examples=[])).refs == ())
        refused("rules", g.preview, "review", EXAMPLE)
        check(not any(k.casefold().endswith("_key") for k in os.environ))
        check(os.environ["HTTPS_PROXY"] == os.environ["HTTP_PROXY"])
    with case("unverified_loopback") as (g, _):
        for private in (True, False):
            g.set_privacy(private)
            for service in ("ollama", "custom"):
                for host in ("127.0.0.1", "localhost", "[::1]"):
                    for model in ("model-local", "alias:cloud"):
                        refused("unverified", g.configure, service, f"http://{host}:{port}/v1", model)
    with case("invalid_target") as (g, _):
        for url in ("http://coach.invalid", "https://user@coach.invalid", URL + "?arg",
                    URL + "#part", URL + "%2f", URL + "/../v2", URL + "\\other",
                    URL + "/chat/completions/chat/completions", "https://192.0.2.3",
                    "https://coach.invalid:444", "https://127.1", "https://coach.invalid\n"):
            refused("target", g.configure, "custom", url, MODEL)
        refused("target", g.configure, "preset", URL, MODEL)
        refused("target", g.configure, "ollama", URL, MODEL)
        refused("model", g.configure, "custom", URL, "mock-a\r\nbad")
    with case("private_blocks_test_and_review") as (g, _):
        g.configure("custom", URL, MODEL)
        g.bind(KEY)
        for purpose in ("test", "review"):
            refused("privacy", g.preview, purpose, EXAMPLE)
        g.set_privacy(False)
        g.preview("test", EXAMPLE)
        send(g, "no-consent", "unauthorized", purpose="test")
    with case("preview_integrity") as (g, _):
        configure(g)
        p = g.preview("test", EXAMPLE)
        check(p.fee_warning and p.model == MODEL and p.target == URL + "/chat/completions")
        check(p.body == wire_bytes(MODEL, EXAMPLE) and KEY not in repr(p))
        refused("preview", g.confirm, replace(p, fee_warning=False))
        refused("preview", g.confirm, p)
    with case("canonical_test_once", 1) as (g, _):
        g.configure("custom", "https://COACH.invalid:443/v1/chat/completions/", MODEL)
        g.bind(KEY)
        g.set_privacy(False)
        p = g.preview("test", EXAMPLE)
        check(p.target == URL + "/chat/completions")
        token = g.confirm(p)
        refused("preview", g.confirm, p)
        r = send(g, token, "accepted", purpose="test")
        check(r.refs == ("E1", "E2") and r.question.count("？") == 1)
        check(exchange("stats")["digest"] == hashlib.sha256(p.body).hexdigest())
        send(g, token, "unauthorized", purpose="test")
    with case("preset_test_once", 1) as (g, _):
        g.configure("preset", "https://official.invalid", MODEL)
        g.bind(KEY)
        g.set_privacy(False)
        p = g.preview("test", EXAMPLE)
        check(p.target == "https://official.invalid/chat/completions")
        send(g, g.confirm(p), "accepted", purpose="test")
    with case("case_limit_8", 1) as (g, _):
        many = [dict(EXAMPLE["examples"][i % 2], id=f"E{i+1}") for i in range(8)]
        data = dict(EXAMPLE, examples=many, good=4, bad=4, kind="training")
        send(g, authorize(g, data), "accepted", data)
    with case("case_limit_9") as (g, _):
        configure(g)
        many = [dict(EXAMPLE["examples"][i % 2], id=f"E{i+1}") for i in range(9)]
        refused("summary", g.preview, "review", dict(EXAMPLE, examples=many, good=4, bad=5))
    with case("deny_extra_fields") as (g, _):
        configure(g)
        for field in ("path", "name", "file", "time", "video", "sound", "pose", "note",
                      "profile", "prompt", "observation", "key", "filename"):
            refused("summary", g.preview, "review", dict(EXAMPLE, **{field: "fixture"}))
            data = copy.deepcopy(EXAMPLE)
            data["examples"][0][field] = "fixture"
            refused("summary", g.preview, "review", data)
    with case("deny_invalid_values") as (g, _):
        configure(g)
        for field, value in (("skill", "笔记"), ("version", True), ("kind", ["match"]),
                             ("good", False), ("bad", 0), ("bad", -1), ("examples", {})):
            refused("summary", g.preview, "review", dict(EXAMPLE, **{field: value}))
        for field, value in (("id", "E2"), ("end", "笔记"), ("state", "姓名"), ("ok", 1)):
            data = copy.deepcopy(EXAMPLE)
            data["examples"][0][field] = value
            refused("summary", g.preview, "review", data)
    for name, change in (("summary_changed", {"good": 2}), ("extra_after_confirm", {"path": "fixture"})):
        with case(name) as (g, _):
            token = authorize(g)
            send(g, token, "mismatch", dict(EXAMPLE, **change))
            send(g, token, "unauthorized")
    with case("purpose_changed") as (g, _):
        send(g, authorize(g), "mismatch", purpose="test")
    with case("test_requires_fixture") as (g, _):
        configure(g)
        refused("test_fixture", g.preview, "test", dict(EXAMPLE, good=2))
    with case("new_preview_revokes") as (g, _):
        token = authorize(g)
        g.preview("review", dict(EXAMPLE, good=2))
        send(g, token, "unauthorized")
    with case("wrong_session") as (g, _):
        token = authorize(g)
        second = Gate(port)
        configure(second)
        send(second, token, "unauthorized")
    for name, action in (
            ("cancel", lambda g: g.cancel()),
            ("save_same", lambda g: g.configure("custom", URL, MODEL)),
            ("change_model", lambda g: g.configure("custom", URL, "mock-b")),
            ("change_key", lambda g: g.bind(secrets.token_hex(32))),
            ("privacy_off_on_off", lambda g: (g.set_privacy(True), g.set_privacy(False))),
            ("switch_rules", lambda g: g.configure("rules"))):
        with case(name) as (g, _):
            token = authorize(g)
            action(g)
            send(g, token, "unauthorized")
    with case("change_endpoint_back") as (g, _):
        token = authorize(g)
        for url in ("https://other.invalid/v1", URL):
            g.configure("custom", url, MODEL)
            refused("credential", g.preview, "review", EXAMPLE)
            send(g, token, "unauthorized")
    for tick, code in ((299999, "accepted"), (300000, "expired"), (300001, "expired")):
        with case(f"ttl_{tick}ms", int(code == "accepted")) as (g, now):
            token = authorize(g)
            now[0] = tick * 1000000
            send(g, token, code)
            now[0] = 0
            send(g, token, "unauthorized")
    with case("expiry_before_first_write", no_body=1) as (g, _):
        ticks = iter((0, 299_999_999_999, 300_000_000_000))
        g._clock = lambda: next(ticks)
        send(g, authorize(g), "expired")
    with case("race_replay", 1) as (g, _):
        token = authorize(g)
        barrier = Barrier(2, timeout=2)

        def attempt():
            barrier.wait()
            return g.dispatch(token, "review", EXAMPLE).code

        with ThreadPoolExecutor(2) as threads:
            futures = [threads.submit(attempt) for _ in range(2)]
            check(sorted(f.result() for f in futures) == ["accepted", "unauthorized"])
    for name, action in (("privacy", lambda g: g.set_privacy(True)),
                         ("reconfigure", lambda g: g.configure("custom", URL, "mock-b")),
                         ("cancel", lambda g: g.cancel())):
        with case("inflight_" + name, 1, "hold") as (g, _):
            token = authorize(g)
            with ThreadPoolExecutor(1) as threads:
                future = threads.submit(g.dispatch, token, "review", EXAMPLE)
                check(exchange("arrived"))
                started = time.monotonic_ns()
                action(g)
                check(future.result(timeout=1).code == "stale")
                elapsed = (time.monotonic_ns() - started) // 1000
                check(exchange("release"))
        rows[-1]["cancel_us"] = elapsed if "failed" not in rows[-1] else None
    with case("late_valid_result", 1) as (g, _):
        original = g.receive

        def revoke_after_read(response):
            parsed = original(response)
            g.set_privacy(True)
            g.set_privacy(False)
            return parsed

        g.receive = revoke_after_read
        send(g, authorize(g), "stale")
    for mode, code in (
        ("redirect302", "redirect"), ("redirect307", "redirect"), ("redirect308", "redirect"),
        ("rate", "rate"), ("unauth", "auth"), ("missing", "model"), ("error", "http"),
        ("malformed", "response"), ("bad_ref", "response"), ("duplicate_ref", "response"),
        ("inline_ref", "response"), ("claim", "response"), ("two_questions", "response"),
        ("tool_call", "response"), ("leak_echo", "response"), ("duplicate_field", "response"),
        ("oversize", "response"), ("timeout", "timeout"),
    ):
        with case(mode, 1, mode, 0.25 if mode == "timeout" else 2) as (g, _):
            token = authorize(g)
            result = send(g, token, code)
            check(KEY not in repr(result))
            send(g, token, "unauthorized")
    if "--with-races" in sys.argv:
        race_cases(case, authorize, send, rows)
    check(observed["denied"] == observed["dns"] == 0)
    exchange("done", cases=rows, observed=observed, peak_python_bytes=tracemalloc.get_traced_memory()[1],
             cpu_ms=(time.process_time_ns() - started_cpu) // 1_000_000)


def race_cases(case, authorize, send, rows):
    import protocol
    import select
    import socket
    from threading import Event
    from unittest.mock import patch

    with case("expired_after_digest") as (g, now):
        token = authorize(g)
        now[0] = protocol.TTL_NS - 1

        def advance_clock(*args):
            body = wire_bytes(*args)
            now[0] = protocol.TTL_NS
            return body

        with patch.object(protocol, "wire_bytes", advance_clock):
            send(g, token, "expired")
        send(g, token, "unauthorized")

    def revoke_during(target, method, action):
        # Pause the critical stage in one thread and insist that the revoker
        # returns on another thread before the controller releases the stage.
        entered, resume = Event(), Event()
        original = getattr(target, method)
        token = authorize(g)

        def pause(*args):
            result = original(*args)
            if not entered.is_set():
                entered.set()
                check(resume.wait(2))
            return result

        with patch.object(target, method, pause), ThreadPoolExecutor(2) as pool:
            old = pool.submit(g.dispatch, token, "review", EXAMPLE)
            try:
                check(entered.wait(1))
                start = time.monotonic_ns()
                successor = pool.submit(action, g).result(timeout=0.5)
                duration = (time.monotonic_ns() - start) // 1000
            finally:
                resume.set()
            reply = old.result(timeout=1)
            check(reply.source == "discard" and reply.code == "stale")
            check(not reply.refs and not reply.question and not reply.may_have_sent)
        send(g, token, "unauthorized")
        if successor:
            send(g, successor, "accepted")
        return duration

    for label, target, method, action in (
        ("digest_cancel", protocol, "wire_bytes", lambda g: g.cancel()),
        ("digest_superseded", protocol, "wire_bytes", lambda g: g.confirm(g.preview("review", EXAMPLE))),
        ("connect_cancel", socket.socket, "connect_ex", lambda g: g.cancel()),
        ("connect_privacy", socket.socket, "connect_ex", lambda g: g.set_privacy(True)),
        ("connect_model", socket.socket, "connect_ex", lambda g: g.configure("custom", URL, "mock-b")),
        ("connect_credential", socket.socket, "connect_ex", lambda g: g.bind(secrets.token_hex(32))),
    ):
        with case(label, posts=int(label == "digest_superseded"), no_body=int(method == "connect_ex")) as (g, _):
            elapsed = revoke_during(target, method, action)
        rows[-1]["revoke_us"] = elapsed if "failed" not in rows[-1] else None

    for name in ("write_stall_cancel", "write_stall_expire", "write_partial_cancel",
                 "write_partial_expire", "write_partial_ok"):
        partial = name.startswith("write_partial")
        success = name == "write_partial_ok"
        with case(name, int(partial), "partial" if partial and not success else "ok",
                  no_body=int(not partial)) as (g, now):
            token = authorize(g)
            original_send, original_select = socket.socket.send, select.select
            blocked, resume = Event(), Event()
            calls = []

            def short_write(sock, data):
                check(sock.gettimeout() == 0)
                calls.append(len(data))
                if partial and len(calls) == 1:
                    header = bytes(data).index(b"\r\n\r\n") + 4
                    return original_send(sock, data[:header + 1])
                if not blocked.is_set():
                    blocked.set()
                    raise BlockingIOError
                return original_send(sock, data[:61])

            def wait_for_write(read, write, error, timeout):
                if blocked.is_set() and write:
                    check(resume.wait(2))
                return original_select(read, write, error, timeout)

            with (patch.object(socket.socket, "send", short_write),
                  patch.object(select, "select", wait_for_write),
                  ThreadPoolExecutor(2) as pool):
                task = pool.submit(g.dispatch, token, "review", EXAMPLE)
                try:
                    check(blocked.wait(1))
                    if name.endswith("cancel"):
                        pool.submit(g.cancel).result(timeout=0.5)
                    elif name.endswith("expire"):
                        now[0] = protocol.TTL_NS
                finally:
                    resume.set()
                result = task.result(timeout=1)
            check(result.may_have_sent is partial)
            if success:
                check(result.code == "accepted" and len(calls) > 2)
                check(exchange("stats")["digest"] == hashlib.sha256(wire_bytes(MODEL, EXAMPLE)).hexdigest())
            else:
                check(result.code == ("stale" if name.endswith("cancel") else "expired"))
                check(len(calls) == 1 + int(partial))
                if partial:
                    check(exchange("stats", wait_close=True)["partial"])
            send(g, token, "unauthorized")
        if "failed" not in rows[-1]:
            rows[-1]["may_have_sent"] = result.may_have_sent


if __name__ == "__main__":
    run()
