"""Isolated RGB3 entry point. The worker directory holds only these 4 modules."""
from pathlib import Path
import struct
import sys

import numpy as np


def prepare_math():
    # NumPy defers dependencies for floating-point medians until first use.
    # Finish loading before reading any pixels or restricting subsequent I/O.
    np.median(np.ones(2, dtype=np.float32))


def main():
    folder = Path.cwd()
    allowed = {"block_worker.py", "protocol.py", "photometry.py", "detector.py"}
    if (not sys.flags.isolated or not sys.dont_write_bytecode or sys.argv[1:] not in ([], ["pairs"])
            or Path(__file__).resolve() != folder / "block_worker.py"
            or {p.name for p in folder.iterdir()} != allowed):
        raise ValueError("worker scope")
    sys.path.insert(0, str(folder))
    import protocol
    import photometry
    prepare_math()
    sys.addaudithook(protocol._restricted)
    if len(sys.argv) == 1:
        protocol.serve(sys.stdin.buffer.raw, sys.stdout.buffer.raw, photometry.CONFIG, photometry.compare)
        return
    # Independent pairs, no comparison between the end of one and the next.
    inp = sys.stdin.buffer.raw
    while head := inp.read(1):
        w, h = struct.unpack(">HH", head + protocol._fixed(inp, 3))
        if (w, h) not in ((320, 180), (180, 320)):
            raise ValueError("pair geometry")
        buffers = protocol._Buffers()
        x, y = (buffers.read(inp, w, h) for _ in range(2))
        obs = photometry.compare(x, y)
        protocol._check(obs)
        report = [w, h, protocol._digest(x), protocol._digest(y), obs]
        del x, y
        buffers.check(0)
        protocol._write(sys.stdout.buffer.raw, protocol.canonical(report))


if __name__ == "__main__":
    main()
