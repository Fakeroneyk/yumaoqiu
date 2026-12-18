"""Isolated EXP-006 harness. Run with python -I -B -S -X utf8 experiments/exp006/run.py."""
from datetime import datetime, timezone
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import select
import socket
import socketserver
import subprocess
import sys
import threading
import time
import tracemalloc

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from protocol import HOST, QUESTION, TOPIC, encode, observe_network


def answer(mode, authorization):
    obj = {"question": QUESTION, "topic": TOPIC, "refs": ["E1", "E2"]}
    if mode == "malformed":
        return b"{"
    if mode == "oversize":
        return b" " * 4097
    if mode == "bad_ref":
        obj["refs"] = ["E1", "E3"]
    elif mode == "duplicate_ref":
        obj["refs"] = ["E1", "E1"]
    elif mode == "inline_ref":
        obj["question"] = "E3 " + QUESTION
    elif mode == "claim":
        obj["question"] = "我看过原片，失误达 90%。"
    elif mode == "two_questions":
        obj["question"] = QUESTION * 2
    elif mode == "leak_echo":
        obj["question"] = authorization
    content = encode(obj).decode()
    if mode == "duplicate_field":
        content = '{"topic":"unknown",' + content[1:]
    message = {"role": "assistant", "content": content}
    if mode == "tool_call":
        message["tool_calls"] = [{"name": "fixture"}]
    return encode({"choices": [{"message": message, "finish_reason": "stop"}]})


class Fixture(HTTPServer):
    # Avoid HTTPServer's optional host-name lookup. Do not log address, headers or exceptions.
    server_bind = socketserver.TCPServer.server_bind
    allow_reuse_address = False
    errors = 0

    def handle_error(self, request, client_address):
        self.errors += 1

    def begin(self, mode, key_hash):
        self.mode, self.key_hash = mode, key_hash
        self.stats = {"posts": 0, "path_ok": 0, "auth_ok": 0, "empty": 0}
        self.arrived = threading.Event()
        self.release = threading.Event()
        self.finished = threading.Event()


class Handler(BaseHTTPRequestHandler):
    timeout = 3

    def log_message(self, *args):
        pass

    def handle_one_request(self):
        super().handle_one_request()
        if self.raw_requestline == b"":
            self.server.stats["empty"] += 1
            self.server.finished.set()

    def do_POST(self):
        server = self.server
        arrived, release, finished = server.arrived, server.release, server.finished
        mode, stats = server.mode, server.stats
        try:
            stats["posts"] += 1
            size = int(self.headers["Content-Length"])
            if not 0 < size <= 4096:
                raise ValueError
            body = self.rfile.read(size)
            stats["digest"] = hashlib.sha256(body).hexdigest()
            auth = self.headers.get("Authorization", "")
            token = auth.removeprefix("Bearer ")
            stats["auth_ok"] += int(auth.startswith("Bearer ") and len(token) == 64
                                    and hashlib.sha256(token.encode()).hexdigest() == server.key_hash
                                    and token.encode() not in body and token not in self.path)
            stats["path_ok"] += int(self.path in ("/v1/chat/completions", "/chat/completions")
                                    and self.headers.get("Host") == f"{HOST}:{server.server_address[1]}"
                                    and self.headers.get("Proxy-Authorization") is None)
            arrived.set()
            if mode == "partial":
                stats["partial"] = 0 < len(body) < size
                stats["partial_bytes"] = len(body)
                return
            if mode in ("hold", "timeout") and not release.wait(4):
                raise TimeoutError
            status = {"rate": 429, "unauth": 401, "missing": 404, "error": 503,
                      "redirect302": 302, "redirect307": 307, "redirect308": 308}.get(mode, 200)
            response = answer(mode, auth)
            self.send_response(status)
            if 300 <= status < 400:
                self.send_header("Location", "https://redirect.invalid/chat/completions")
            self.send_header("Content-Length", str(len(response)))
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(response)
        except OSError:
            if mode not in ("hold", "timeout"):
                raise
        finally:
            finished.set()


def serve_probe(server, proxy):
    endpoint = f"http://{HOST}:{proxy.getsockname()[1]}"
    env = {"HTTP_PROXY": endpoint, "HTTPS_PROXY": endpoint, "ALL_PROXY": endpoint}
    if sys.platform == "win32":
        env["SystemRoot"] = os.environ["SystemRoot"]
    cmd = [sys.executable, "-I", "-B", "-S", "-X", "utf8", str(HERE / "cases.py")]
    if sys.argv[1:] == ["--with-races"]:
        cmd.append("--with-races")
    with subprocess.Popen(cmd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, text=True, encoding="utf-8") as child:
        watchdog = threading.Timer(30, child.kill)
        watchdog.start()
        report = None
        try:
            for line in child.stdout:
                request = json.loads(line)
                op = request["op"]
                reply = True
                if op == "ready":
                    reply = {"port": server.server_address[1]}
                elif op == "begin":
                    server.begin(request["mode"], request["key_hash"])
                elif op == "arrived":
                    reply = server.arrived.wait(2)
                elif op == "stats":
                    if request.get("wait_close"):
                        server.finished.wait(2)
                    reply = server.stats
                elif op == "release":
                    server.release.set()
                    if server.stats["posts"]:
                        reply = server.finished.wait(2)
                elif op == "done":
                    report = {"cases": request["cases"], "client": request["observed"],
                              "client_cpu_ms": request["cpu_ms"],
                              "client_peak_python_bytes": request["peak_python_bytes"]}
                else:
                    raise ValueError
                child.stdin.write(json.dumps(reply) + "\n")
                child.stdin.flush()
            rc = child.wait(5)
        finally:
            watchdog.cancel()
        if rc or report is None:
            raise RuntimeError("isolated probe failed")
        return report


def main():
    if sys.argv[1:] not in ([], ["--with-races"]):
        raise SystemExit("run.py [--with-races]")
    started_cpu = time.process_time_ns()
    tracemalloc.start()
    started = time.monotonic_ns()
    monitor = observe_network()
    with Fixture((HOST, 0), Handler) as server, socket.socket() as proxy:
        proxy.bind((HOST, 0))
        proxy.listen(1)
        listener = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
        listener.start()
        try:
            report = serve_probe(server, proxy)
        finally:
            server.shutdown()
            listener.join()
        report["server"] = monitor
        report["server_errors"] = server.errors
        report["proxy_hit"] = bool(select.select([proxy], [], [], 0)[0])
    rows = report["cases"]
    failures = [r for r in rows if "failed" in r]
    count = 63 if "--with-races" in sys.argv else 51
    ok = (len(rows) == len({r["case"] for r in rows}) == count
          and not failures and not server.errors and not report["proxy_hit"]
          and not monitor["denied"] and not monitor["allowed"] and monitor["bind"] == 2
          and report["client"]["allowed"] == sum(r["connections"] for r in rows))
    digest = {file.name: hashlib.sha256(file.read_bytes()).hexdigest()
              for file in sorted(HERE.glob("*.py"))}
    report.update(source_sha256=digest, python=sys.version.split()[0], platform=sys.platform,
                  server_cpu_ms=(time.process_time_ns() - started_cpu) // 1_000_000,
                  server_peak_python_bytes=tracemalloc.get_traced_memory()[1],
                  elapsed_ms=(time.monotonic_ns() - started) // 1_000_000, checks_ok=ok)
    output = HERE.parents[1] / ".local" / "exp006"
    output.mkdir(parents=True, exist_ok=True)
    name = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%fZ.json")
    with (output / name).open("x", encoding="utf-8", newline="\n") as file:
        json.dump(report, file, ensure_ascii=False, indent=2)
        file.write("\n")
    print(json.dumps(dict(report=name, cases=len(rows), failures=failures, ok=ok,
                          client=report["client"], server=monitor, server_errors=server.errors,
                          proxy_hit=report["proxy_hit"], elapsed_ms=report["elapsed_ms"])))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
