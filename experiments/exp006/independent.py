"""Independent BUG-026 regression, only synthetic data and private loopback.

Run from project root with python -I -B -S -X utf8 experiments/exp006/independent.py
"""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import secrets
import socket
import sys
from threading import Event, Thread
import time
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import protocol
from run import Fixture, Handler


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def main():
    check(protocol.HOST == "127.0.0.1", "loopback required")
    allowed = None
    network = Counter()

    def audit(event, args):
        if not event.startswith("socket."):
            return
        if event == "socket.bind" and args[1] == ("127.0.0.1", 0) and allowed is None:
            network["bind"] += 1
        elif event == "socket.connect" and allowed and args[1] == allowed:
            network["connect"] += 1
        elif event in ("socket.connect", "socket.bind", "socket.sendto", "socket.sendmsg") or event.startswith("socket.get"):
            network["denied"] += 1
            raise PermissionError("fixture only")

    sys.addaudithook(audit)
    key = secrets.token_hex(32)
    digest = sha256(key.encode()).hexdigest()
    data = deepcopy(protocol.TEST_FIXTURE)
    results = []
    with Fixture((protocol.HOST, 0), Handler) as srv:
        allowed = srv.server_address
        server = Thread(target=srv.serve_forever, args=(0.01,), daemon=True)
        server.start()

        def case(name):
            srv.begin("hold", digest)
            ticks = [0]
            gate = protocol.Gate(allowed[1], clock=lambda: ticks[0], timeout=2)
            gate.configure("custom", "https://coach.invalid/v1", "mock-a")
            gate.bind(key)
            gate.set_privacy(False)
            token = gate.confirm(gate.preview("review", data))
            before = network["connect"]
            row = dict(case=name)

            def dispatch():
                return gate.dispatch(token, "review", data)

            if name in ("privacy", "cancel", "reconfigure", "expired_during_connect"):
                # Pause the client after initiating the real loopback connection, before
                # control can return to dispatch for its first application write.
                entered, resume, requested = Event(), Event(), Event()

                def intercept(method):
                    def delay(sock, address):
                        outcome = method(sock, address)
                        if name == "expired_during_connect":
                            ticks[0] = protocol.TTL_NS
                        else:
                            entered.set()
                            check(resume.wait(3), "connection barrier")
                        return outcome
                    return delay

                def revoke():
                    requested.set()
                    if name == "privacy":
                        gate.set_privacy(True)
                    elif name == "cancel":
                        gate.cancel()
                    else:
                        gate.configure("custom", "https://coach.invalid/v1", "mock-b")

                with (patch.object(socket.socket, "connect", intercept(socket.socket.connect)),
                      patch.object(socket.socket, "connect_ex", intercept(socket.socket.connect_ex)),
                      ThreadPoolExecutor(2) as worker):
                    if name == "expired_during_connect":
                        ticks[0] = protocol.TTL_NS - 1
                        reply = dispatch()
                    else:
                        outgoing = worker.submit(dispatch)
                        try:
                            check(entered.wait(2), "connection not observed")
                            started = time.monotonic()
                            revocation = worker.submit(revoke)
                            check(requested.wait(1), "revocation not attempted")
                            time.sleep(0.15)
                            row["revoked_before_resume"] = revocation.done()
                            row["posts_before_resume"] = srv.stats["posts"]
                        finally:
                            resume.set()
                        revocation.result(timeout=1)
                        row["observation_ms"] = round((time.monotonic() - started) * 1000, 1)
                        reply = outgoing.result(timeout=1)
                row["expect"] = "no-post"
            elif name == "expired_during_validation":
                # Deterministic synthetic clock. Cross the deadline as the request
                # bytes are recomputed, before any socket connection is necessary.
                ticks[0] = protocol.TTL_NS - 1
                wire = protocol.wire_bytes

                def slow_check(*args, **kwargs):
                    body = wire(*args, **kwargs)
                    ticks[0] = protocol.TTL_NS
                    return body

                with patch.object(protocol, "wire_bytes", slow_check):
                    reply = dispatch()
                row["expect"] = "no-connect"
            else:
                check(name == "control", "unknown case")
                srv.release.set()
                reply = dispatch()
                row["expect"] = "one-post"
            row["replay"] = dispatch().code
            srv.release.set()
            calls = network["connect"] - before
            if calls:
                check(srv.finished.wait(2), "missing server event")
            row.update(connect=calls, posts=srv.stats["posts"], empty=srv.stats["empty"],
                       code=reply.code, source=reply.source)
            check(calls == row["posts"] + row["empty"], "server counts")
            check(row["replay"] == "unauthorized", "grant replay")
            check(key not in repr((reply, gate.export_settings(), gate.log)), "credential isolation")
            if row["expect"] == "no-connect":
                ok = calls == 0 and reply.code == "expired"
            elif row["expect"] == "one-post":
                ok = calls == row["posts"] == srv.stats["auth_ok"] == srv.stats["path_ok"] == 1
                ok = ok and reply.code == "accepted"
            elif name == "expired_during_connect":
                ok = calls == row["empty"] == 1 and not row["posts"] and reply.code == "expired"
            else:
                ok = row["revoked_before_resume"] and not row["posts_before_resume"]
                ok = ok and calls == row["empty"] == 1 and not row["posts"] and reply.source == "discard"
            results.append(dict(row, passed=ok))

        try:
            for name in ("control", "expired_during_connect", "expired_during_validation",
                         "privacy", "cancel", "reconfigure"):
                case(name)
        finally:
            srv.release.set()
            srv.shutdown()
            server.join()
        check(srv.errors == 0 and network["denied"] == 0, "fixture network or server error")
    source = {p.name: sha256(p.read_bytes()).hexdigest() for p in sorted(HERE.glob("*.py"))}
    failed = [row["case"] for row in results if not row["passed"]]
    report = dict(rows=results, counts=network, source=source, python=sys.version.split()[0], failed=failed)
    scratch = HERE.parents[1] / ".local" / "security_review"
    scratch.mkdir(parents=True, exist_ok=True)
    out = scratch / datetime.now(timezone.utc).strftime("independent-%Y%m%d-%H%M%S-%f.json")
    with out.open("x", encoding="utf-8", newline="\n") as handle:
        json.dump(report, handle, indent=2)
        handle.write("\n")
    print(out.name, sha256(out.read_bytes()).hexdigest(), "cases", len(results), "failed", failed)
    check(len(results) == 6 and not failed, "BUG-026")


if __name__ == "__main__":
    main()
