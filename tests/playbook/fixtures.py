"""Small, generated-only TEST-112B media. No caller-supplied paths or media."""
from contextlib import ExitStack, contextmanager
import ctypes
from ctypes import wintypes as w
from hashlib import sha256
import json
import msvcrt
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).absolute().parents[2]
sys.path.insert(0, str(ROOT / "src/core"))
import rl_files as files
import rl_media as media
from rl_wire import decode


_BUILD = "3899847a1add"
_BUNDLE = f"out/app/{_BUILD}/bundle.json"
_PIN = "247cd7de11a5004fb7043009f14df342c8d1515cbf9704e36ed3d50595d4fde7"
_BIN = (ROOT / _BUNDLE).parent / "core/media"
_AREA = ROOT / ".local/112b"
_LIMIT = 1 << 20
_MP4, _WEBM, _AUDIO = "red-blue.mp4", "green.webm", "audio.mp4"
_FORMATS = {
    _MP4: dict(video="h264", audio="aac", duration_ms=4000, width=320, height=180, frames=100),
    _WEBM: dict(video="vp9", audio=None, duration_ms=2000, width=180, height=320, frames=50),
    _AUDIO: dict(video=None, audio="aac", duration_ms=1000, width=0, height=0, frames=0),
}
_duplicate = files._bind("DuplicateHandle", w.BOOL, w.HANDLE, w.HANDLE, w.HANDLE,
                         ctypes.POINTER(w.HANDLE), w.DWORD, w.BOOL, w.DWORD)
_process = files._bind("GetCurrentProcess", w.HANDLE)


def require(ok, label):
    if not ok:
        raise ValueError(label)


def _config(stack):
    for name in ("out", "out/app", f"out/app/{_BUILD}", "src", "src/core", "tests", "tests/playbook"):
        stack.enter_context(files.pin(ROOT / name))
    inputs = {}
    for name in (_BUNDLE, "src/core/rl_files.py", "src/core/rl_wire.py", "src/core/rl_media.py",
                 "tests/playbook/fixtures.py"):
        raw = stack.enter_context(files._file(ROOT / name)).read(_LIMIT + 1)
        require(0 < len(raw) <= _LIMIT, "source size")
        inputs[name] = sha256(raw).hexdigest()
        if name == _BUNDLE:
            require(inputs[name] == _PIN, "development package")
            bundle = json.loads(raw)
        elif name.startswith("src/"):
            require(inputs[name] == bundle["sources"][name], "reader source")
    pins = {key: bundle["files"]["core/media/" + key] for key in ("ffmpeg.exe", "ffprobe.exe")}
    require(bundle["build"] == _BUILD and media._SHA == pins, "media programs")
    return dict(build=_BUILD, tools=pins, inputs=inputs)


def arguments(name):
    require(name in _FORMATS, "generated sources only")
    args = ["-v", "error", "-nostdin", "-nostats", "-xerror", "-max_alloc", "67108864"]
    if name == _MP4:
        args += ["-f", "lavfi", "-i", "color=red:s=320x180:r=25:d=4,"
                 "drawbox=color=blue:t=fill:enable='gte(t,2)'"]
    elif name == _WEBM:
        args += ["-f", "lavfi", "-i", "color=lime:s=180x320:r=25:d=2"]
    if name != _WEBM:
        seconds = _FORMATS[name]["duration_ms"] // 1000
        args += ["-f", "lavfi", "-i", f"sine=frequency=997:sample_rate=48000:duration={seconds}"]
    args += ["-map_metadata", "-1", "-map_chapters", "-1", "-fflags", "+bitexact"]
    if name != _AUDIO:
        args += ["-map", "0:v:0", "-pix_fmt", "yuv420p", "-threads:v", "1", "-g", "25",
                 "-fps_mode:v", "passthrough", "-flags:v", "+bitexact"]
        if name == _MP4:
            args += ["-c:v", "libx264", "-bf", "0", "-video_track_timescale", "1000"]
        else:
            args += ["-c:v", "libvpx-vp9", "-lossless", "1", "-deadline", "realtime"]
    if name != _WEBM:
        args += ["-map", "1:a:0" if name == _MP4 else "0:a:0", "-c:a", "aac",
                 "-profile:a", "aac_low", "-b:a", "64k", "-threads:a", "1", "-flags:a", "+bitexact"]
    return args + ["-fs", str(_LIMIT), "-f", "webm" if name == _WEBM else "mp4", "-fd", "1", "fd:"]


def _expect(row, **fields):
    require(type(row) is dict and all(type(row.get(k)) is type(v) and row[k] == v
                                     for k, v in fields.items()), "unexpected source properties")


def verify_table(name, meta):
    spec = _FORMATS[name]
    tracks, frames = meta["streams"], meta["frames"]
    video = bool(spec["video"])
    audio = bool(spec["audio"])
    require(type(tracks) is list and len(tracks) == int(video) + int(audio)
            and type(frames) is list, "track count")
    _expect(meta["format"], duration=f"{spec['duration_ms'] // 1000}.000000")
    if video:
        _expect(tracks[0], index=0, codec_type="video", codec_name=spec["video"],
                width=spec["width"], height=spec["height"], time_base="1/1000",
                start_pts=0, pix_fmt="yuv420p")
    samples = spec["duration_ms"] * 48 if audio else 0
    if audio:
        _expect(tracks[-1], index=int(video), codec_type="audio", codec_name="aac",
                channels=1, sample_rate="48000", time_base="1/48000", start_pts=0,
                duration_ts=samples)
    ordinal = offset = 0
    for frame in frames:
        if video and frame["stream_index"] == 0:
            _expect(frame, stream_index=0, pts=40 * ordinal, duration=40,
                    width=spec["width"], height=spec["height"])
            ordinal += 1
        else:
            window = min(1024, samples - offset)
            require(window > 0, "unexpected audio")
            _expect(frame, stream_index=int(video), pts=offset, duration=window, nb_samples=1024)
            offset += window
    require(ordinal == spec["frames"] and offset == samples, "missing samples or frames")


def verify_colors(name, raw):
    # Downsample every frame to an 8 by 8 RGB grid. Check both sides of the cut.
    size = 8 * 8 * 3
    require(name in (_MP4, _WEBM) and len(raw) == _FORMATS[name]["frames"] * size, "frame bytes")
    for n in range(_FORMATS[name]["frames"]):
        frame = raw[n * size:(n + 1) * size]
        dominant = 1 if name == _WEBM else 0 if n < 50 else 2
        for channel in range(3):
            values = frame[channel::3]
            require(min(values) >= 235 if channel == dominant else max(values) <= 20, "frame color")


def _never():
    return False


@contextmanager
def _readonly(output):
    # Same exclusive file, reduced to GENERIC_READ for the tool's stdin.
    proc, duplicate = _process(), w.HANDLE()
    if not _duplicate(proc, msvcrt.get_osfhandle(output.fileno()), proc, ctypes.byref(duplicate),
                      0x120089, False, 0):
        raise ctypes.WinError(ctypes.get_last_error())
    with files._stream(duplicate.value) as source:
        yield source


def _new_file(stack, path):
    # CREATE_NEW, no sharing. Keep all outputs locked through result publication.
    handle = files._open(str(files.native(path)), files._GENERIC_READ | files._GENERIC_WRITE,
                         0, None, 1, files._OPEN_REPARSE_POINT, None)
    if handle == files._INVALID:
        raise ctypes.WinError(ctypes.get_last_error())
    return stack.enter_context(files._stream(handle, writable=True))


def _create(name, output):
    args = arguments(name)
    with media._tool("ffmpeg.exe", _never) as exe:
        child = subprocess.run([exe, *args], stdin=subprocess.DEVNULL, stdout=output,
                               stderr=subprocess.PIPE, timeout=30, close_fds=True, cwd=_BIN,
                               creationflags=subprocess.CREATE_NO_WINDOW,
                               env={"SystemRoot": os.environ["SystemRoot"]})
    size = output.seek(0, 2)
    require(child.returncode == 0 and not child.stderr and 0 < size <= _LIMIT, "encoder")
    os.fsync(output.fileno())
    source_args = (["-protocol_whitelist", "fd", "-f", "matroska", "-i", "fd:"]
                   if name == _WEBM else media._INPUT)
    with _readonly(output) as source:
        source.seek(0)
        data = source.read(_LIMIT + 1)
        require(len(data) == size, "source length")
        probe = ["-show_entries", "stream=index,codec_type,codec_name,pix_fmt,width,height,"
                 "time_base,start_pts,duration_ts,sample_rate,channels:frame=stream_index,"
                 "pts,duration,width,height,nb_samples:frame_side_data=:format=duration",
                 "-of", "json=compact=1", "-err_detect", "explode", *source_args]
        table = media._run("ffprobe.exe", probe, source, lambda out: out.read(_LIMIT + 1), _never)
        require(0 < len(table) <= _LIMIT, "metadata size")
        verify_table(name, decode(table))
        if name != _AUDIO:
            pixels = ["-nostdin", "-nostats", "-xerror", "-err_detect", "explode", *source_args,
                      "-an", "-map", "0:0", "-vf", "scale=8:8:flags=area", "-fps_mode", "passthrough",
                      "-pix_fmt", "rgb24", "-threads:v", "1", "-f", "rawvideo", "pipe:1"]
            raw = media._run("ffmpeg.exe", pixels, source, lambda out: out.read(19201), _never)
            verify_colors(name, raw)
        source.seek(0)
        require(source.read(_LIMIT + 1) == data, "source changed")
    return dict(_FORMATS[name], bytes=size, sha256=sha256(data).hexdigest(),
                probe_sha256=sha256(table).hexdigest())


def generate():
    require(ROOT == Path.cwd() and sys.platform == "win32" and sys.flags.isolated
            and sys.flags.utf8_mode and sys.dont_write_bytecode and __debug__, "runtime")
    files.require_local(_AREA)
    with ExitStack() as stack:
        for path in (*reversed(_AREA.parents), _AREA):
            if path == Path(_AREA.anchor):
                continue
            if path in (_AREA.parent, _AREA):
                files.native(path).mkdir(exist_ok=True)
            stack.enter_context(files.pin(path))
        config = _config(stack)
        folder = Path(tempfile.mkdtemp(dir=_AREA))
        stack.enter_context(files.pin(folder))
        print(folder.name, flush=True)
        report = dict(task="112B", synthetic=True, passed=False, files={}, **config)
        previous = media._BIN
        try:
            media._BIN = _BIN
            for name in _FORMATS:
                report["files"][name] = _create(name, _new_file(stack, folder / name))
            require({p.name for p in folder.iterdir()} == set(_FORMATS), "unexpected files")
            report["passed"] = True
        except Exception as error:
            report["failure"] = type(error).__name__
            raise
        finally:
            media._BIN = previous
            raw = (json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode()
            output = _new_file(stack, folder / "result.json")
            require(output.write(raw) == len(raw), "incomplete report")
            os.fsync(output.fileno())
            print(sha256(raw).hexdigest(), flush=True)
    return folder


if __name__ == "__main__":
    require(len(sys.argv) == 1, "no arguments")
    generate()
