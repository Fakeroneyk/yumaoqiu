"""EXP-006 only. No external transport, configuration store or real credential source."""
from dataclasses import dataclass, replace
import errno
import hashlib
import http.client
import io
import json
import re
import secrets
import select
import socket
import sys
import threading
import time
from urllib.parse import urlsplit


HOST = "127.0.0.1"
TTL_NS = 300_000_000_000
QUESTION = "对手触球时，你是否已经从后场开始回动？"
TOPIC = "回动时机"
TEST_FIXTURE = {
    "version": 1, "kind": "match", "skill": "吊上网", "good": 1, "bad": 1,
    "examples": [
        {"id": "E1", "ok": False, "state": "主动", "end": "非受迫失误"},
        {"id": "E2", "ok": True, "state": "主动", "end": "直接制胜"},
    ],
}


def observe_network(port=None):
    """Count Python audit events in this process, denying DNS and other destinations."""
    totals = {"allowed": 0, "denied": 0, "dns": 0, "bind": 0}
    lock = threading.Lock()

    def audit(event, args):
        if not event.startswith("socket."):
            return
        with lock:
            if event == "socket.bind" and port is None and args[1] == (HOST, 0):
                totals["bind"] += 1
                return
            if event == "socket.connect" and port is not None and args[1] == (HOST, port):
                totals["allowed"] += 1
                return
            if event in ("socket.getaddrinfo", "socket.gethostbyaddr", "socket.gethostbyname",
                         "socket.getnameinfo", "socket.getservbyname"):
                totals["dns"] += 1
            elif event not in ("socket.bind", "socket.connect", "socket.sendto", "socket.sendmsg"):
                return
            totals["denied"] += 1
            raise PermissionError("fixture only")

    sys.addaudithook(audit)
    return totals


class Reject(ValueError):
    pass


def require(valid, code="summary"):
    if not valid:
        raise Reject(code)


def target(service, raw):
    """Recognize only logical fixtures. No returned URL enters a socket API."""
    require(type(raw) is str and re.fullmatch(r"[A-Za-z0-9:./\[\]-]{1,250}", raw), "target")
    try:
        url = urlsplit(raw)
        port = url.port
    except ValueError:
        raise Reject("target") from None
    if url.hostname in ("localhost", "::1", HOST):
        raise Reject("unverified")
    host = url.hostname
    allowed = {"custom": ("coach.invalid", "other.invalid"), "preset": ("official.invalid",)}
    require(host in allowed.get(service, ()) and url.scheme == "https"
            and port in (None, 443) and url.netloc.lower() in (host, host + ":443"), "target")
    require(re.fullmatch(r"(?:/v1)?(?:/chat/completions)?/?", url.path), "target")
    path = url.path.removesuffix("/").removesuffix("/chat/completions")
    require(service != "preset" or not path, "target")
    return f"https://{host}{path}/chat/completions"


def encode(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()


def validate(data):
    require(type(data) is dict and set(data) == {"version", "kind", "skill", "good", "bad", "examples"})
    require(type(data["version"]) is int and data["version"] == 1)
    require(data["kind"] in ("match", "training") and data["skill"] == "吊上网")
    for name in ("good", "bad"):
        require(type(data[name]) is int and 0 <= data[name] <= 1_000_000)
    rows = data["examples"]
    require(type(rows) is list and len(rows) <= 8)
    for i, row in enumerate(rows, 1):
        require(type(row) is dict and set(row) == {"id", "ok", "state", "end"})
        require(row["id"] == f"E{i}" and type(row["ok"]) is bool)
        require(row["state"] in ("主动", "均势", "被动", "未知"))
        require(row["end"] in ("直接制胜", "受迫失误", "非受迫失误", "待核"))
    good = sum(r["ok"] for r in rows)
    require(good <= data["good"] and len(rows) - good <= data["bad"])


def wire_bytes(model, data):
    # Validate the immutable serialized snapshot, not a caller-owned mutable object.
    try:
        snapshot = encode(data)
        require(len(snapshot) <= 2048)
        validate(strict_json(snapshot))
    except (TypeError, ValueError, RecursionError):
        raise Reject("summary") from None
    # Only this reviewed card is represented. User notes cannot become observations.
    instruction = f"围绕{TOPIC}，仅返回 question、topic、refs 的 JSON。问题限“{QUESTION}”，仅引用本次编号。"
    return encode({"model": model, "stream": False, "max_tokens": 128,
                   "messages": [{"role": "system", "content": instruction},
                                {"role": "user", "content": snapshot.decode()}]})


def strict_json(text):
    def unique(pairs):
        obj = dict(pairs)
        require(len(obj) == len(pairs), "response")
        return obj

    return json.loads(text, object_pairs_hook=unique)


@dataclass(frozen=True)
class Preview:
    nonce: str
    revision: int
    service: str
    target: str
    model: str
    purpose: str
    body: bytes
    fee_warning: bool = True


@dataclass(frozen=True)
class Result:
    source: str
    code: str
    question: str = ""
    refs: tuple = ()
    may_have_sent: bool = False


@dataclass(eq=False)
class Flight:
    sock: socket.socket
    view: Preview
    digest: bytes
    expires: int
    deadline: float
    written: int = 0


class Packet:
    def __init__(self, data):
        self.data = data

    def makefile(self, mode):
        return io.BytesIO(self.data)


def rules(data, code="offline"):
    try:
        validate(data)
    except Reject:
        return Result("rules", code)
    rows = data["examples"]
    if not rows:
        return Result("rules", code)
    first = rows[0]
    opposite = next((r for r in rows if r["ok"] != first["ok"]), None)
    refs = (first["id"], opposite["id"]) if opposite else (first["id"],)
    return Result("rules", code, QUESTION, refs)


def accept_response(raw, refs):
    outer = strict_json(raw.decode("utf-8"))
    choices = outer["choices"]
    require(type(choices) is list and len(choices) == 1, "response")
    message = choices[0]["message"]
    require(set(message) == {"role", "content"} and message["role"] == "assistant"
            and type(message["content"]) is str and choices[0]["finish_reason"] == "stop", "response")
    obj = strict_json(message["content"])
    require(type(obj) is dict and set(obj) == {"question", "topic", "refs"}, "response")
    require(obj["topic"] == TOPIC and obj["question"] == QUESTION, "response")
    cited = obj["refs"]
    require(type(cited) is list and 1 <= len(cited) <= len(refs)
            and all(type(r) is str and r in refs for r in cited)
            and len(set(cited)) == len(cited), "response")
    return Result("fixture", "accepted", QUESTION, tuple(cited))


class Gate:
    """One preview, grant or in-flight operation per session. All edits invalidate it."""
    def __init__(self, port, clock=time.monotonic_ns, timeout=2):
        self._port, self._clock, self._timeout = port, clock, timeout
        self._lock = threading.RLock()
        self.private, self._revision = True, 0
        self._service, self._url, self._model = "rules", "", ""
        self._key = self._building = self._preview = self._grant = self._flight = None
        self.log = []

    def export_settings(self):
        # Positive selection for this experiment. No saved session, target, secret or body.
        with self._lock:
            return dict(version=1, service=self._service, revision=self._revision)

    def cancel(self):
        with self._lock:
            # Revocation changes session state only. The I/O owner closes its own
            # socket after the current nonblocking call or bounded poll returns.
            self._building = self._grant = self._preview = self._flight = None

    def configure(self, service, url="", model=""):
        with self._lock:
            endpoint = ""
            if service != "rules":
                endpoint = target(service, url)
                require(model in ("mock-a", "mock-b"), "model")
            self.cancel()
            self._revision += 1
            if (service, endpoint) != (self._service, self._url):
                self._key = None
            self._service, self._url, self._model = service, endpoint, model

    def bind(self, key):
        with self._lock:
            require(self._url and re.fullmatch(r"[0-9a-f]{64}", key), "credential")
            self.cancel()
            self._revision += 1
            self._key = (self._service, self._url, key)

    def set_privacy(self, enabled):
        with self._lock:
            require(type(enabled) is bool, "privacy")
            self.cancel()
            self._revision += 1
            self.private = enabled

    def _check(self):
        require(self._service != "rules", "rules")
        require(not self.private, "privacy")
        require(self._key and self._key[:2] == (self._service, self._url), "credential")

    def preview(self, purpose, data):
        with self._lock:
            self.cancel()
            self._check()
            require(purpose in ("test", "review"), "purpose")
            self._building = marker = object()
            model = self._model
        body = wire_bytes(model, data)
        if purpose == "test":
            require(body == wire_bytes(model, TEST_FIXTURE), "test_fixture")
        with self._lock:
            require(self._building is marker, "stale")
            self._building = None
            self._preview = Preview(secrets.token_hex(16), self._revision, self._service, self._url,
                                    model, purpose, body)
            return self._preview

    def confirm(self, view):
        with self._lock:
            pending, self._preview = self._preview, None
            require(pending and pending == view, "preview")
            self._check()
            token = secrets.token_hex(32)
            self._grant = (token, pending, hashlib.sha256(pending.body).digest(), self._clock() + TTL_NS)
            return token

    def _consume(self, token, purpose, sock):
        with self._lock:
            require(self._grant and type(token) is str and token == self._grant[0], "unauthorized")
            _, view, digest, expires = self._grant
            self._grant = None
            self._check()
            require(view.purpose == purpose, "mismatch")
            self._flight = Flight(sock, view, digest, expires, time.monotonic() + self._timeout)
            return self._flight

    def _active(self, flight):
        # Called under the session lock. Identity also covers plain cancellation
        # or a new preview with the same configuration revision.
        view = flight.view
        return (self._flight is flight and not self.private and self._key is not None
                and self._key[:2] == (view.service, view.target)
                and (self._revision, self._service, self._model, self._url) ==
                    (view.revision, view.service, view.model, view.target))

    def _packet(self, flight, data):
        view = flight.view
        try:
            body = wire_bytes(view.model, data)
        except Reject:
            raise Reject("mismatch") from None
        require(hashlib.sha256(body).digest() == flight.digest, "mismatch")
        with self._lock:
            require(self._active(flight), "stale")
            key = self._key[2]
        path = urlsplit(view.target).path
        headers = (f"POST {path} HTTP/1.1\r\nHost: {HOST}:{self._port}\r\n"
                   f"Authorization: Bearer {key}\r\nContent-Type: application/json\r\n"
                   f"Content-Length: {len(view.body)}\r\nConnection: close\r\n\r\n")
        return headers.encode("ascii") + view.body

    def _wait_writable(self, flight):
        sock = flight.sock
        while True:
            with self._lock:
                require(self._active(flight), "stale")
            remaining = flight.deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError
            _, ready, failed = select.select([], [sock], [sock], min(remaining, 0.025))
            if failed or (ready and sock.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR)):
                raise OSError
            if ready:
                return
            with self._lock:
                self._before_io(flight)

    def _before_io(self, flight):
        require(self._active(flight), "stale")
        if time.monotonic() >= flight.deadline:
            raise TimeoutError
        require(self._clock() < flight.expires, "expired")

    def _send(self, flight, packet):
        # Revalidate after recomputing the exact payload. Never hold the lock
        # over connect_ex, select, or a blocking send.
        sock = flight.sock
        with self._lock:
            self._before_io(flight)
        status = sock.connect_ex((HOST, self._port))
        if status in (errno.EINPROGRESS, errno.EWOULDBLOCK, errno.EALREADY, errno.EINTR):
            self._wait_writable(flight)
        elif status:
            raise OSError
        while flight.written < len(packet):
            chunk = packet[flight.written:flight.written + 1024]
            try:
                with self._lock:
                    self._before_io(flight)
                    written = sock.send(chunk)
                    if not written:
                        raise OSError
                    flight.written += written
            except BlockingIOError:
                self._wait_writable(flight)

    def receive(self, sock):
        # Windows shutdown alone did not wake a blocked read in the first experiment.
        # The fixture always closes after a single reply. Cap both total time and bytes.
        packet = bytearray()
        while True:
            with self._lock:
                flight = self._flight
                require(flight and flight.sock is sock and self._active(flight), "stale")
            remaining = flight.deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError
            if not select.select([sock], [], [], min(remaining, 0.025))[0]:
                continue
            try:
                part = sock.recv(8193 - len(packet))
            except BlockingIOError:
                continue
            if not part:
                break
            packet.extend(part)
            require(len(packet) <= 8192, "response")
        with http.client.HTTPResponse(Packet(packet)) as response:
            response.begin()
            status = response.status
            if status != 200:
                if 300 <= status < 400:
                    raise Reject("redirect")
                raise Reject({429: "rate", 401: "auth", 404: "model"}.get(status, "http"))
            require(response.getheader("Content-Type") == "application/json"
                    and response.getheader("Transfer-Encoding") is None
                    and response.getheader("Content-Encoding") is None
                    and response.length is not None and 0 < response.length <= 4096, "response")
            return response.read()

    def dispatch(self, token, purpose, data):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.setblocking(False)
            try:
                flight = self._consume(token, purpose, sock)
            except Reject as exc:
                with self._lock:
                    self.log.append(exc.args[0])
                return rules(data, exc.args[0])
            try:
                self._send(flight, self._packet(flight, data))
                raw = self.receive(sock)
                confirmed = json.loads(json.loads(flight.view.body)["messages"][1]["content"])
                result = accept_response(raw, tuple(r["id"] for r in confirmed["examples"]))
            except Reject as exc:
                result = rules(data, exc.args[0])
            except TimeoutError:
                result = rules(data, "timeout")
            except OSError:
                result = rules(data, "socket")
            except (ValueError, TypeError, IndexError, KeyError,
                    RecursionError, http.client.HTTPException):
                result = rules(data, "response")
            with self._lock:
                if not self._active(flight):
                    result = Result("discard", "stale")
                if self._flight is flight:
                    self._flight = None
                self.log.append(result.code)
                return replace(result, may_have_sent=bool(flight.written))
