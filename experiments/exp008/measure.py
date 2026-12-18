"""EXP-008. Windows child-process and whole-GPU samples. No network or external logs."""

import ctypes as c
import subprocess
import time

import psutil


class Memory(c.Structure):
    _fields_ = [(name, c.c_ulonglong) for name in ("total", "free", "used")]


class GPU:
    def __init__(self):
        self.lib = c.WinDLL("nvml.dll")
        self.device = c.c_void_p()
        if self.lib.nvmlInit_v2() or self.lib.nvmlDeviceGetHandleByIndex_v2(0, c.byref(self.device)):
            raise RuntimeError("NVML init failed")

    def sample(self):
        mem, value, period = Memory(), c.c_uint(), c.c_uint()
        if self.lib.nvmlDeviceGetMemoryInfo(self.device, c.byref(mem)):
            raise RuntimeError("NVML memory")
        sample = {"vram_mib": round(mem.used/2**20, 1)}
        for name in ("Decoder", "Encoder"):
            query = getattr(self.lib, f"nvmlDeviceGet{name}Utilization")
            if not query(self.device, c.byref(value), c.byref(period)):
                sample[name.lower()+"_pct"] = value.value
                sample[name.lower()+"_sample_us"] = period.value
        return sample


def measured(argv, folder, name, gpu=None):
    """File-backed streams avoid pipe stalls. Only read generated machine output."""
    out = folder / (name + ".out")
    err = folder / (name + ".err")
    stats = {"peak_wset_mib": 0, "cpu_s": 0, "samples": 0}
    if gpu:
        stats["vram_before_mib"] = gpu.sample()["vram_mib"]
    with out.open("xb") as stdout, err.open("xb") as stderr:
        start = time.perf_counter()
        child = subprocess.Popen(argv, cwd=folder, stdin=subprocess.DEVNULL,
                                 stdout=stdout, stderr=stderr)
        try:
            proc = psutil.Process(child.pid)
            while child.poll() is None:
                if time.perf_counter()-start > 120:
                    raise RuntimeError(f"{name} timed out")
                try:
                    mem = proc.memory_info()
                    cpu = proc.cpu_times()
                    stats["peak_wset_mib"] = max(stats["peak_wset_mib"], round(mem.peak_wset/2**20, 1))
                    stats["cpu_s"] = round(cpu.user+cpu.system, 3)
                    stats["samples"] += 1
                except psutil.NoSuchProcess:
                    break
                if gpu:
                    for field, value in gpu.sample().items():
                        stats[field] = max(stats.get(field, 0), value)
                try:
                    child.wait(timeout=0.025)
                except subprocess.TimeoutExpired:
                    pass
            child.wait(timeout=1)
        finally:
            if child.poll() is None:
                child.kill()
                child.wait()
        stats["wall_s"] = round(time.perf_counter()-start, 4)
    if child.returncode or err.stat().st_size:
        raise RuntimeError(f"{name} failed ({child.returncode}), see local .err")
    return out.read_text(encoding="utf8"), stats
