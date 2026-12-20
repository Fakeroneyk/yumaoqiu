"""Bounded RGB comparison stream. The caller owns subprocess exit and timeouts.

Each block begins with magic, geometry, frame count, one-based block number
and prior frame count. A zero count terminates the stream with the processed
block and frame totals and the 32-byte cumulative digest. Close stdin then.
One canonical JSON line per block and one for the verified terminator. Only
the separate TIME trailer is nondeterministic. No image is sent twice.
"""
import hashlib
import json
from pathlib import Path
import re
import struct
import sys
from time import perf_counter_ns
import weakref

import numpy as np


_MAGIC = b"RGB3"
_HEADER = struct.Struct(">4sHHBQQ")
_TIMER = struct.Struct(">4sQ")
_BYTES = 320 * 180 * 3
_MAX_LINE = 128 * 1024
_TOKEN = re.compile(r"[A-Za-z0-9_.-]{1,80}")
_KINDS = ("none", "cut", "zoom", "roll", "lines", "pan", "fade", "occlusion", "unknown")


def _require(ok, reason):
    if not ok:
        raise ValueError(reason)


def canonical(value):
    return (json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
            + "\n").encode("ascii")


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _write(pipe, data):
    view = memoryview(data)
    while view:
        n = pipe.write(view)
        _require(type(n) is int and 0 < n <= len(view), "short output")
        view = view[n:]


def _read_into(pipe, target):
    view = memoryview(target).cast("B")
    while view:
        n = pipe.readinto(view)
        _require(type(n) is int and 0 < n <= len(view), "short input")
        view = view[n:]


def _fixed(pipe, size):
    buf = bytearray(size)
    _read_into(pipe, buf)
    return buf


def _token(value):
    return type(value) is str and _TOKEN.fullmatch(value) is not None


def _check(obs):
    # Keep the frozen sampling.check contract without importing a scheduler
    # or any experiment-specific clip information into the worker.
    _require(type(obs) is dict and obs.keys() == {"kind", "confidence", "features", "reason", "refine"}
             and type(obs["kind"]) is str and obs["kind"] in _KINDS
             and type(obs["confidence"]) is int and 0 <= obs["confidence"] <= 1000
             and type(obs["refine"]) is bool and _token(obs["reason"]), "pair proposal")
    fields = obs["features"]
    _require(type(fields) is dict and 0 < len(fields) <= 128
             and all(_token(k) and type(v) is int for k, v in fields.items()), "features")


class _Ledger:
    """One canonical digest entry per frame and its incoming comparison."""
    def __init__(self, width, height, config):
        _require(type(width) is type(height) is int and (width, height) in ((320, 180), (180, 320)),
                 "frame geometry")
        self.shape = width, height
        self.config = _digest(canonical(config))
        self.evidence = hashlib.sha256(canonical([_MAGIC.decode(), width, height, self.config]))
        self.total = self.block = 0

    def header(self, count):
        return _HEADER.pack(_MAGIC, *self.shape, count, self.block + int(count > 0), self.total)

    def receipt(self, hashes, results, peak):
        _require(type(results) is list and len(results) == len(hashes) - int(self.total == 0),
                 "wrong number of comparisons")
        items = iter(results)
        for digest in hashes:
            obs = None
            if self.total:
                obs = next(items)
                _check(obs)
            self.evidence.update(canonical([digest, obs]))
            self.total += 1
        if hashes:
            self.block += 1
        return dict(version=_MAGIC.decode(), width=self.shape[0], height=self.shape[1],
                    config=self.config, hashes=hashes, results=results, block=self.block,
                    total=self.total, comparisons=self.total-1, end=not hashes,
                    peak_frames=peak, peak_bytes=peak*_BYTES, evidence=self.evidence.hexdigest())


class Client:
    """Synchronous parent. Any failed protocol operation invalidates the session."""
    def __init__(self, width, height, config):
        self._record = _Ledger(width, height, config)
        self._phase = "ready"
        self.sent_bytes = self.received_bytes = 0
        self.compare_ns = None

    def _enter(self, required):
        phase, self._phase = self._phase, "failed"
        _require(phase == required, "unexpected stream operation")

    def begin(self, stdin, count):
        self._enter("ready")
        _require(type(count) is int and 1 <= count <= 8, "invalid block length")
        self._hashes, self._count = [], count
        _write(stdin, self._record.header(count))
        self.sent_bytes += _HEADER.size
        self._phase = "sending"

    def send(self, stdin, frame):
        self._enter("sending")
        _require(type(frame) in (bytes, memoryview), "RGB buffer type")
        view = memoryview(frame)
        _require(view.readonly and view.c_contiguous and view.ndim == 1
                 and view.format == "B" and view.nbytes == _BYTES, "RGB buffer")
        sha = _digest(view)
        _write(stdin, view)
        self.sent_bytes += _BYTES
        self._hashes.append(sha)
        if len(self._hashes) == self._count:
            stdin.flush()
            self._phase = "reply"
        else:
            self._phase = "sending"
        return sha

    def _reply(self, stdout, hashes):
        line = stdout.readline(_MAX_LINE+1)
        _require(type(line) is bytes and line.endswith(b"\n") and len(line) <= _MAX_LINE,
                 "missing or oversized receipt")
        self.received_bytes += len(line)
        try:
            value = json.loads(line)
        except RecursionError as error:
            raise ValueError("invalid receipt nesting") from error
        _require(type(value) is dict, "invalid receipt")
        expected = self._record.receipt(hashes, value.get("results"),
                                        min(2, self._record.total + len(hashes)))
        _require(line == canonical(expected), "inconsistent receipt")
        return expected

    def receive(self, stdout):
        self._enter("reply")
        record = self._reply(stdout, self._hashes)
        self._phase = "ready"
        return record

    def finish(self, stdin, expected_frames):
        """After this method the parent must close the worker's stdin."""
        self._enter("ready")
        _require(type(expected_frames) is int and expected_frames == self._record.total > 0,
                 "incomplete stream")
        _write(stdin, self._record.header(0) + self._record.evidence.digest())
        stdin.flush()
        self.sent_bytes += _HEADER.size + 32
        self._phase = "final"

    def complete(self, stdout):
        self._enter("final")
        result = self._reply(stdout, [])
        tag, elapsed = _TIMER.unpack(_fixed(stdout, _TIMER.size))
        _require(tag == b"TIME" and (self._record.total > 1 or elapsed == 0)
                 and stdout.read(1) == b"", "invalid timing or trailing output")
        self.received_bytes += _TIMER.size
        self.compare_ns = elapsed
        self._phase = "closed"
        return result


class _Buffers:
    """Track owning RGB arrays, including slices retained via ndarray.base."""
    def __init__(self):
        self.refs = []
        self.peak = 0

    def check(self, count):
        self.refs = [ref for ref in self.refs if ref() is not None]
        _require(len(self.refs) == count, "unexpected RGB lifetime")

    def read(self, pipe, width, height):
        owner = np.empty(_BYTES, dtype=np.uint8)
        self.refs.append(weakref.ref(owner))
        self.peak = max(self.peak, len(self.refs))
        _read_into(pipe, owner)
        owner.setflags(write=False)
        return owner.reshape(height, width, 3)


def serve(reader, writer, config, compare):
    """One stream. Never prefetch frames or concatenate payloads."""
    ledger = previous = None
    buffers = _Buffers()
    elapsed = 0
    while True:
        header = _fixed(reader, _HEADER.size)
        _, w, h, count, _, _ = _HEADER.unpack(header)
        if ledger is None:
            _require(count > 0, "empty stream")
            ledger = _Ledger(w, h, config)
        _require(count <= 8 and header == ledger.header(count), "block header mismatch")
        if not count:
            _require(_fixed(reader, 32) == ledger.evidence.digest() and reader.read(1) == b"",
                     "incorrect final digest or trailing input")
            del previous
            buffers.check(0)
            _write(writer, canonical(ledger.receipt([], [], buffers.peak)))
            _write(writer, _TIMER.pack(b"TIME", elapsed))
            writer.flush()
            return
        hashes, results = [], []
        for _ in range(count):
            current = buffers.read(reader, w, h)
            hashes.append(_digest(current))
            if previous is not None:
                start = perf_counter_ns()
                obs = compare(previous, current)
                elapsed += perf_counter_ns() - start
                results.append(obs)
            previous = current
            del current
            buffers.check(1)
        line = canonical(ledger.receipt(hashes, results, buffers.peak))
        _require(len(line) <= _MAX_LINE, "oversized receipt")
        _write(writer, line)
        writer.flush()


def _restricted(event, args):
    if event == "open" or event.startswith(("os.", "socket.", "subprocess.", "ctypes.", "urllib.")):
        raise ValueError("unexpected I/O during comparison")


def main():
    directory = Path.cwd()
    if (not sys.flags.isolated or not sys.dont_write_bytecode or len(sys.argv) != 1
            or Path(__file__).resolve() != directory / "block_worker.py"
            or {p.name for p in directory.iterdir()} != {"block_worker.py", "detector.py"}):
        raise ValueError("worker scope")
    sys.path.insert(0, str(directory))
    import detector
    sys.addaudithook(_restricted)
    # Bypass BufferedReader prefetch. All partial OS reads/writes are retried.
    reader = getattr(sys.stdin.buffer, "raw", sys.stdin.buffer)
    writer = getattr(sys.stdout.buffer, "raw", sys.stdout.buffer)
    serve(reader, writer, detector.CONFIG, detector.compare)


if __name__ == "__main__":
    main()
