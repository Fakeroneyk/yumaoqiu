"""Windows measurements for two hours at 60 fps and a fully keyed maximum index."""
import ctypes
from fractions import Fraction
import json
from pathlib import Path
import sys
from time import perf_counter_ns

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "components"))

from rl_camera_history.changes import require
from rl_camera_history.journal import Head
from rl_camera_store import axis, detached
from rl_timeline.index import Timeline


def peak():
    class Counters(ctypes.Structure):
        _fields_ = [("size", ctypes.c_uint32), ("faults", ctypes.c_uint32),
                    ("peak", ctypes.c_size_t), ("rest", ctypes.c_size_t * 7)]

    counters = Counters()
    counters.size = ctypes.sizeof(counters)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetCurrentProcess.restype = ctypes.c_void_p
    get_info = ctypes.WinDLL("psapi", use_last_error=True).GetProcessMemoryInfo
    get_info.argtypes = [ctypes.c_void_p, ctypes.POINTER(Counters), ctypes.c_uint32]
    if not get_info(kernel.GetCurrentProcess(), ctypes.byref(counters), counters.size):
        raise ctypes.WinError(ctypes.get_last_error())
    return counters.peak


def measure(frames, step):
    start = perf_counter_ns()
    rows = ((i*1000-30_000, i % step == 0, 1000) for i in range(frames))
    video = Timeline("0a"*32, 4, Fraction(1, 60000), rows)
    made = perf_counter_ns()
    scope, ref, body = axis.pack(video, "c0"*16, 180)
    packed = perf_counter_ns()
    del video
    h = detached.read_history(scope, ref, body, (), Head(0, scope.seal))
    done = perf_counter_ns()
    require(h.first_pts == -30_000 and h.end_pts == frames*1000-30_000 and h.frames == frames
            and len(h.sections) == 1 and h.sections[0].ticks == frames*1000, "exact coverage")
    require(ref.size == 83 + 8*frames + 4*((frames+step-1)//step), "object length")
    return dict(frames=frames, anchor_step=step, bytes=ref.size, sha256=ref.sha256,
                make_ns=made-start, pack_ns=packed-made, read_ns=done-packed,
                peak_working_set=peak())


if __name__ == "__main__":
    require(Path.cwd() == ROOT and sys.flags.isolated and sys.dont_write_bytecode
            and len(sys.argv) == 1, "test launcher")
    print(json.dumps(measure(432_000, 120), sort_keys=True), flush=True)
    print(json.dumps(measure(20_000_000, 1), sort_keys=True))
