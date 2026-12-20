"""One anonymous session per isolated interpreter, no source IDs."""
import hashlib
import json
from pathlib import Path
import struct
import sys

import numpy as np


_HEADER = struct.Struct(">4sHHBB")
_VERSION = b"RGB2"
_LIMIT = _HEADER.size + 2*23 + 24 + 24*320*180*3


def canonical(value):
    return (json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n").encode("ascii")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def _layout(w, h, n, pairs):
    if (type(w) is not int or type(h) is not int or (w, h) not in ((320, 180), (180, 320))
            or not 2 <= n <= 24 or type(pairs) is not list or not 1 <= len(pairs) < n
            or any(type(p) is not tuple or len(p) != 2 or any(type(v) is not int for v in p)
                   or p[1] != p[0]+1 for p in pairs)
            or sorted(set(pairs)) != pairs or {x for p in pairs for x in p} != set(range(n))):
        raise ValueError("packet geometry or order")


def encode(width, height, frames, pairs, refs=None):
    _layout(width, height, len(frames), pairs)
    if any(type(f) is not bytes or len(f) != width*height*3 for f in frames):
        raise ValueError("RGB frame")
    header = _HEADER.pack(_VERSION, width, height, len(frames), len(pairs))
    if refs is None:
        refs = [255]*len(frames)
    if len(refs) != len(frames) or any(type(v) is not int or not 0 <= v <= 255 for v in refs):
        raise ValueError("cache references")
    fresh = b"".join(f for f, slot in zip(frames, refs, strict=True) if slot == 255)
    return header + bytes(x for p in pairs for x in p) + bytes(refs) + fresh


def unpack(packet, previous=()):
    if type(packet) is not bytes or not _HEADER.size <= len(packet) <= _LIMIT:
        raise ValueError("packet size")
    tag, w, h, n, count = _HEADER.unpack_from(packet)
    start = _HEADER.size + count*2
    refs = packet[start:start+n]
    cached = [i for i in refs if i != 255]
    if (tag != _VERSION or len(packet) != start + n + refs.count(255)*w*h*3
            or cached != sorted(set(cached)) or any(i >= len(previous) for i in cached)
            or (len(previous) and (len(cached) < 2 or 255 not in refs))):
        raise ValueError("packet framing")
    pairs = [tuple(packet[i:i+2]) for i in range(_HEADER.size, start, 2)]
    _layout(w, h, n, pairs)
    fresh = iter(np.frombuffer(packet, np.uint8, offset=start+n).reshape(-1, h, w, 3))
    frames = tuple(next(fresh) if i == 255 else previous[i] for i in refs)
    if any(f.shape != (h, w, 3) for f in frames):
        raise ValueError("cache shape")
    return frames, pairs


def receipt(packet, config, frames, pairs):
    return dict(request=digest(packet), config=digest(canonical(config)),
                version=_VERSION.decode(), hashes=[digest(frame) for frame in frames], pairs=pairs)


def respond(packet, config, compare, previous=()):
    frames, pairs = unpack(packet, previous)
    results = [compare(frames[a], frames[b]) for a, b in pairs]
    return canonical(dict(receipt(packet, config, frames, pairs), results=results))


def receive(response, packet, config, previous=()):
    reply = json.loads(response)
    frames, pairs = unpack(packet, previous)
    if (type(reply) is not dict or type(reply.get("results")) is not list
            or len(reply["results"]) != len(pairs)
            or response != canonical(dict(receipt(packet, config, frames, pairs), results=reply["results"]))):
        raise ValueError("worker receipt")
    return reply["results"]


def _restricted(event, args):
    if event in {"open", "os.listdir", "os.scandir", "os.system", "subprocess.Popen",
                 "os.chdir", "socket.__new__", "os.startfile"}:
        raise ValueError("unexpected I/O during comparison")


def main():
    directory = Path.cwd()
    if (not sys.flags.isolated or not sys.dont_write_bytecode or len(sys.argv) != 1
            or Path(__file__).resolve() != directory / "worker.py"
            or {p.name for p in directory.iterdir()} != {"worker.py", "detector.py"}):
        raise ValueError("worker scope")
    sys.path.insert(0, str(directory))
    import detector
    sys.addaudithook(_restricted)
    previous = ()
    for stage in range(2):
        prefix = sys.stdin.buffer.read(4)
        if not prefix and stage:
            return
        size = int.from_bytes(prefix, "big")
        if len(prefix) != 4 or not 0 < size <= _LIMIT:
            raise ValueError("packet prefix")
        packet = sys.stdin.buffer.read(size)
        if len(packet) != size:
            raise ValueError("truncated packet")
        reply = respond(packet, detector.CONFIG, detector.compare, previous)
        previous, _ = unpack(packet, previous)
        sys.stdout.buffer.write(reply)
        sys.stdout.buffer.flush()
    if sys.stdin.buffer.read(1):
        raise ValueError("unexpected packet")


if __name__ == "__main__":
    main()
