"""EXP-013 / TEST-017F f05. Local synthetic PCM, real AAC-LC and MP4 edit duration."""
from array import array
from contextlib import ExitStack, contextmanager
from fractions import Fraction
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from experiments.exp012 import run as handles
import rl_wire
from rl_timeline.index import Timeline


fixture, media, files = handles.fixture, handles.media, handles.files
_LOCAL = ROOT / ".local"
_AREA = _LOCAL / "exp013"
# All lengths and positions count samples *per channel*. The same 2.002 s
# picture interval may contain a shorter track, but no invented silence.
# name, rate, channels, valid, skip, offset, unused source suffix, AAC padding
CASES = (
    ("middle", 48000, 1, 96096, 4097, 0, 1231, 160),
    ("late", 48000, 2, 96000, 0, 96, 1231, 256),
    ("fractional", 44100, 2, 88288, 4097, 0, 1231, 800),
    ("early", 44100, 1, 86016, 4097, 0, 0, 0),
    ("one", 48000, 1, 1, 0, 0, 0, 1023),
    ("short", 48000, 1, 150, 0, 0, 0, 874),
    ("over", 48000, 1, 1025, 0, 0, 0, 1023),
)


@contextmanager
def workspace():
    files.require_local(_AREA)
    with ExitStack() as stack:
        for path in (*reversed(_AREA.parents), _AREA):
            if path == Path(_AREA.anchor):
                continue
            if path in (_LOCAL, _AREA):
                path.mkdir(exist_ok=True)
            stack.enter_context(files.pin(path))
        folder = Path(tempfile.mkdtemp(dir=_AREA))
        stack.enter_context(files.pin(folder))
        print(folder.name, flush=True)
        yield folder


def sha(data):
    return hashlib.sha256(data).hexdigest()


def signal(rate, channels, length):
    """Distinct two-tone sweeps on the left and right, with no repeated period."""
    samples = array("h")
    duration = length / rate
    for n in range(length):
        t = n / rate
        sweep = t * t / (2 * duration)
        for a, b, c, d in ((1800, 4000, 5000, 8800), (12500, 9600, 7050, 4600))[:channels]:
            x = math.sin(math.tau * (a * t + (b - a) * sweep))
            y = math.cos(math.tau * (c * t + (d - c) * sweep))
            samples.append(round(8000 * (x + y)))
    return samples.tobytes()


def similarity(left, right):
    """Cosine similarity of equal-length, signed PCM segments."""
    dot = math.sumprod
    return dot(left, right) / math.sqrt(dot(left, left) * dot(right, right))


def alignment(reference, actual, channels):
    assert len(reference) == len(actual)
    src, dst = array("h", reference), array("h", actual)
    measurements = []
    for channel in range(channels):
        a, b = src[channel::channels], dst[channel::channels]
        width = 4096
        starts = (0, (len(a) - width) // 2, len(a) - width)
        for start in starts:
            end = start + width
            score = similarity(a[start:end], b[start:end])
            controls = {}
            for delta in (-1024, -1, 1, 1024):
                lo, hi = max(start, -delta), min(end, len(a) - delta)
                controls[str(delta)] = similarity(a[lo:hi], b[lo + delta:hi + delta])
            if start in (starts[0], starts[-1]):
                other = starts[-1] if start == 0 else 0
                controls["other_end"] = similarity(a[start:end], b[other:other + width])
            if channels == 2:
                other = dst[1 - channel::channels]
                controls["other_channel"] = similarity(a[start:end], other[start:end])
            assert score > 0.95 and score - max(controls.values()) > 0.05
            assert all(abs(value) < 0.2 for key, value in controls.items() if key not in ("-1", "1"))
            measurements.append(dict(channel=channel, start=start, length=width, score=round(score, 6),
                                     controls={k: round(v, 6) for k, v in controls.items()}))
    return measurements


def encode(dest, pcm, rate, channels):
    args = ["-v", "error", "-xerror", "-nostdin", "-nostats", "-protocol_whitelist", "pipe",
            "-f", "s16le", "-ar", str(rate), "-ac", str(channels), "-i", "pipe:0",
            "-map", "0:a:0", "-map_metadata", "-1", "-c:a", "aac", "-profile:a", "aac_low",
            "-b:a", "128k" if channels == 1 else "224k", "-movie_timescale", str(rate),
            "-f", "mp4", "-fd", "1", "fd:"]
    with media._tool("ffmpeg.exe", handles.never) as exe:
        child = subprocess.run([exe, *args], input=pcm, stdout=dest, stderr=subprocess.PIPE,
                               cwd=media._BIN, env={"SystemRoot": os.environ["SystemRoot"]},
                               timeout=20, close_fds=True, creationflags=subprocess.CREATE_NO_WINDOW)
    assert child.returncode == 0 and child.stderr == b"" and 0 < dest.seek(0, 2) < 512000


def decode(folder, pcm, rate, channels):
    probe = ["-show_entries", "stream=index,codec_name,profile,codec_type,sample_rate,time_base,"
             "start_pts,duration_ts,channels,channel_layout:frame=stream_index,pts,nb_samples",
             "-of", "json", *media._INPUT]
    extract = ["-xerror", "-nostdin", "-err_detect", "explode", *media._INPUT,
               "-map", "0:a:0", "-c:a", "pcm_s16le", "-f", "s16le", "pipe:1"]
    with ExitStack() as stack:
        with handles.temporary(folder) as dest:
            encode(dest, pcm, rate, channels)
            source = stack.enter_context(handles.readonly(dest))
        assert not source.writable()
        digest = handles.digest(source)
        meta = media._run("ffprobe.exe", probe, source, lambda out: out.read(65537), handles.never)
        data = media._run("ffmpeg.exe", extract, source, lambda out: out.read(512001), handles.never)
        assert len(meta) <= 65536 and len(data) <= 512000 and handles.digest(source) == digest
    return digest, rl_wire.decode(meta), data


def attempt(folder, name, rate, channels, valid, skip, offset, extra, padding):
    from rl_audio.window import Track, plan

    length = skip + valid + extra
    raw = signal(rate, channels, length)
    source_id = sha(raw)
    # A synthetic variable-rate timeline uses the same source ID as its PCM.
    # 60 preceding frames, then 120 at 60000/1001, then one following frame.
    rows = [(n * 1000, n == 0, 1000) for n in range(60)]
    rows.extend((60000 + n * 1001, n == 0, 1001) for n in range(121))
    video = Timeline(source_id, 0, Fraction(1, 60000), rows)
    track = Track(source_id, 1, rate, channels, rate - skip + offset, length)
    window = plan(video, video.key_at(60), video.key_at(179), track)
    assert window.status == "present" and window.start == rate
    assert window.stop == (144096 if rate == 48000 else 132388)
    assert (window.skip, window.offset, window.count) == (skip, offset, valid)
    unit = 2 * channels
    clip = raw[window.skip * unit:(window.skip + window.count) * unit]
    assert len(clip) == valid * unit
    preview_id, meta, pcm = decode(folder, clip, rate, channels)
    assert meta["streams"] == [
        dict(index=0, codec_name="aac", profile="LC", codec_type="audio", sample_rate=str(rate),
             time_base=f"1/{rate}", start_pts=0, duration_ts=valid, channels=channels,
             channel_layout="mono" if channels == 1 else "stereo")]
    info = meta["streams"][0]
    decoded = Track(preview_id, info["index"], int(info["sample_rate"]), info["channels"],
                    info["start_pts"], info["duration_ts"])
    frames = [(row["pts"], row["nb_samples"]) for row in meta["frames"]]
    assert all(type(row["stream_index"]) is int and row["stream_index"] == 0 for row in meta["frames"])
    assert frames == [(i, 1024) for i in range(0, valid, 1024)]
    assert sum(n for _, n in frames) == valid + padding and len(pcm) == (valid + padding) * unit
    trimmed = window.trim(preview_id, 0, decoded, frames, pcm)
    assert type(trimmed) is bytes and trimmed == pcm[:valid * unit]
    # BUG-096. A short last frame plus one extra, fully redundant frame
    # gives continuous timestamps and only one sample of total excess.
    invalid = frames[:-1] + [(frames[-1][0], 1024 - padding), (valid, 1)]
    try:
        window.trim(preview_id, 0, decoded, invalid, trimmed + bytes(unit))
    except ValueError:
        pass
    else:
        raise AssertionError("accepted redundant audio frame")
    checks = alignment(clip, trimmed, channels) if valid >= 86016 else []
    return dict(name=name, source=source_id, rate=rate, channels=channels, samples=length,
                start=window.start, stop=window.stop, offset=offset, skip=skip, effective=valid,
                encode_pcm=sha(clip), preview=preview_id, stream=info, frames=frames,
                decode_pcm=sha(pcm), trimmed_pcm=sha(trimmed), decoded=len(pcm) // unit,
                padding=padding, redundant_frame_rejected=True, alignment=checks)


def inputs():
    paths = [Path(__file__).resolve(), Path(handles.__file__).resolve(), ROOT / "tools/bundle_check.py",
             ROOT / "components/rl_audio/__init__.py", ROOT / "components/rl_audio/window.py"]
    return fixture.inputs() | {p.relative_to(ROOT).as_posix(): fixture.digest(p) for p in paths}


def main():
    if not __debug__ or media._SHA != fixture.PINS or sys.byteorder != "little" or array("h").itemsize != 2:
        raise RuntimeError("unsupported verification environment")
    package = fixture.checked_bundle(fixture.current())
    media._BIN = package / "core/media"
    report = dict(build=package.name, manifest=fixture.digest(package / "bundle.json"), inputs=inputs(),
                  tools=fixture.PINS, synthetic=True, cases=[], passed=False)
    with workspace() as folder:
        try:
            for case in CASES:
                result = attempt(folder, *case)
                assert not list(folder.iterdir())
                report["cases"].append(result)
                print(result["name"], result["effective"], result["decoded"], result["padding"], flush=True)
            assert fixture.checked_bundle(fixture.current()) == package
            assert fixture.digest(package / "bundle.json") == report["manifest"] and inputs() == report["inputs"]
            report["passed"] = True
        except Exception as exc:
            report["error"] = type(exc).__name__
            raise
        finally:
            report["residue"] = len(list(folder.iterdir()))
            output = folder / "result.json"
            with output.open("x", encoding="ascii", newline="\n") as target:
                target.write(json.dumps(report, sort_keys=True, indent=2) + "\n")
            print("result", fixture.digest(output), flush=True)


if __name__ == "__main__":
    main()
