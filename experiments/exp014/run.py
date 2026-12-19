"""EXP-014. Mixed video/AAC windows, generated and checked on isolated Windows fds."""
from contextlib import ExitStack, contextmanager
from dataclasses import replace
from fractions import Fraction
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from experiments.exp013 import run as audio
from experiments.exp014 import sound, sources
from rl_audio.window import plan
from rl_preview.mapping import PreviewMap
from rl_timeline import reader


h, media, files = audio.handles, audio.media, audio.files
_LOCAL = ROOT / ".local"
_AREA = _LOCAL / "exp014"
_CASES = ("g01", "g02", "g03", "g04", "g05", "g06")
_COUNTS = (96096, 88289, 96096, 86016, 59259, None)


@contextmanager
def workspace():
    files.require_local(_AREA)
    with ExitStack() as stack:
        for directory in (*reversed(_AREA.parents), _AREA):
            if directory == Path(_AREA.anchor):
                continue
            if directory in (_LOCAL, _AREA):
                directory.mkdir(exist_ok=True)
            stack.enter_context(files.pin(directory))
        folder = Path(tempfile.mkdtemp(dir=_AREA))
        stack.enter_context(files.pin(folder))
        print(folder.name, flush=True)
        yield folder


def arguments(window, end, mode):
    sound.check_start(window)
    scale = 120000
    args = ["-v", "error", "-xerror", "-nostdin", "-nostats", "-copyts", "-noautorotate",
            "-err_detect", "explode", *media._INPUT, "-map", "0:0"]
    if window.status == "present":
        scale = math.lcm(scale, window.track.rate)
        stop = window.skip + window.count - int(mode == "short-audio")
        args += ["-map", f"0:{window.track.stream}", "-af",
                 f"atrim=start_sample={window.skip}:end_sample={stop},asetpts=PTS-STARTPTS",
                 "-c:a", "aac", "-profile:a", "aac_low",
                 "-b:a", "224k" if window.track.channels == 2 else "128k"]
    else:
        args += ["-an"]
    args += ["-map_metadata", "-1", "-map_metadata:s", "-1", "-map_chapters", "-1", "-sn", "-dn",
             "-vf", f"trim=start_pts={window.first.pts}:end_pts={end},setpts=PTS-STARTPTS,format=yuv420p",
             "-c:v", "libx264", "-threads:v", "1", "-preset", "veryfast", "-g", "30", "-bf", "0",
             "-enc_time_base:v", "1/60000", "-fps_mode:v", "passthrough",
             "-movie_timescale", str(scale), "-video_track_timescale", "120000",
             "-stats_enc_pre:v", "pipe:2", "-stats_enc_pre_fmt:v", "{n} {pts} {ptsi} {tb} {tbi}"]
    # The muxer has no subsequent packet from which to infer the final
    # display duration. Set it in encoder ticks, before the MP4 track rescale.
    last = window.source.ordinal(window.last) - window.source.ordinal(window.first)
    tail = end - window.last.pts
    if mode == "short-tick":
        tail -= 1
    elif mode == "short-video":
        tail = 1001
    args += ["-bsf:v", f"setts=duration='if(eq(N,{last}),{tail},DURATION)'"]
    return [*args, "-f", "mp4", "-fd", "1", "fd:"]


@contextmanager
def encode(folder, source, window, end, mode="normal"):
    args = arguments(window, end, mode)
    with ExitStack() as stack:
        with h.temporary(folder) as dest:
            source.seek(0)
            with media._tool("ffmpeg.exe", h.never) as exe:
                result = subprocess.run([exe, *args], stdin=source, stdout=dest, stderr=subprocess.PIPE,
                                        cwd=media._BIN, env={"SystemRoot": os.environ["SystemRoot"]},
                                        creationflags=subprocess.CREATE_NO_WINDOW, close_fds=True, timeout=30)
            assert result.returncode == 0 and 0 < dest.seek(0, 2) <= 2**20
            pts = window.source
            expected = [pts.key_at(i).pts for i in range(pts.ordinal(window.first),
                                                         pts.ordinal(window.last) + 1)]
            assert result.stderr == h.expected_log(expected)
            output = stack.enter_context(h.readonly(dest))
        assert not output.writable()
        yield output, result.stderr, audio.sha(json.dumps(args).encode())


def reject(fn, *args):
    try:
        fn(*args)
    except ValueError:
        return
    raise AssertionError("invalid window accepted")


def video_info(handle, codec, audio_streams):
    args = ["-show_entries", "stream=index,codec_type,codec_name,pix_fmt,width,height:stream_disposition="
            "attached_pic", "-of", "json", *media._INPUT]
    payload = media._run("ffprobe.exe", args, handle, lambda out: out.read(16385), h.never)
    assert len(payload) <= 16384
    streams = audio.rl_wire.decode(payload)["streams"]
    assert type(streams) is list
    assert len(streams) == audio_streams + 1
    main = streams[0]
    assert (main["index"], main["codec_type"], main["codec_name"]) == (0, "video", codec)
    assert main["pix_fmt"] == ("yuv420p10le" if codec == "hevc" else "yuv420p")
    assert type(main["width"]) is type(main["height"]) is int
    assert (main["width"], main["height"]) == (320, 180)
    for i, stream in enumerate(streams):
        assert type(stream["index"]) is type(stream["disposition"]["attached_pic"]) is int
        assert stream["disposition"]["attached_pic"] == 0
        if i:
            assert (stream["index"], stream["codec_type"], stream["codec_name"]) == (i, "audio", "aac")
    return main["pix_fmt"]


def check_video(handle, key, picks):
    # Control uses a sequential decode. The indexed reads take place in reverse order.
    controls = h.sequential(handle, picks, 320 * 180 * 3)
    with reader.open_video(handle, key, h.never) as clip:
        for i in reversed(picks):
            assert clip.read(clip.index.key_at(i)).rgb24 == controls[i]
        return clip.index, audio.sha(b"".join(controls[i] for i in picks))


def inspect_source(spec, handle, key):
    video_info(handle, spec.codec, spec.audio_streams)
    first, stop = spec.first, spec.stop
    src, rgb = check_video(handle, key, [first, first + (stop - first) // 2, stop - 1])
    assert src.stream == 0 and src.time_base == Fraction(1, 60000)
    right = (src.key_at(stop).pts if stop < len(src)
             else src.key_at(0).pts + src.duration * 60000)
    assert src.key_at(first).pts == spec.start_pts and right == spec.end_pts
    track, frames, data = sound.read_audio(handle, key)
    window = plan(src, src.key_at(first), src.key_at(stop - 1), track)
    assert window.count == _COUNTS[_CASES.index(spec.name)]
    if track is None:
        assert not frames and data == b"" and window.status == "absent" and spec.audio_streams == 0
        return window, b"", rgb
    assert (track.rate, track.channels, track.samples) == (spec.rate, spec.channels, spec.samples)
    assert track.start == window.offset == 0 and track.stream == 1 and track.fingerprint == key
    assert window.skip == spec.audio_first and window.skip + window.count == spec.audio_stop
    stride = 2 * track.channels
    # The reference is decoded source audio. Never feed AAC padding back to the encoder.
    reference = data[window.skip * stride:(window.skip + window.count) * stride]
    assert len(reference) == window.count * stride
    return window, reference, rgb


def verify_audio(output, key, window, reference):
    track, frames, data = sound.read_audio(output, key)
    if window.status == "absent":
        assert track is None and frames == [] and data == b""
        return dict(status="absent")
    assert track.stream == 1 and track.fingerprint == key
    good = window.trim(key, 1, track, frames, data)
    assert len(good) == len(reference) and good == data[:len(reference)]
    checks = audio.alignment(reference, good, track.channels)
    reject(window.trim, key, 0, track, frames, data)
    reject(window.trim, key, 1, replace(track, channels=3 - track.channels), frames, data)
    reject(window.trim, window.source.fingerprint, 1, track, frames, data)
    redundant = frames[:-1] + [(frames[-1][0], track.samples - frames[-1][0]), (track.samples, 1)]
    reject(window.trim, key, 1, track, redundant, good + bytes(track.channels * 2))
    return dict(status="present", effective=track.samples, skip=window.skip, rate=track.rate,
                channels=track.channels, padding=sum(n for _, n in frames) - track.samples,
                decoded_frames=len(frames), reference=audio.sha(reference), valid=audio.sha(good),
                frame_table=audio.sha(json.dumps(frames).encode()), alignment=checks,
                rejected=["wrong_stream", "wrong_channels", "wrong_audio_id", "redundant_frame"])


def inspect_output(spec, output, log, args_id, window, reference):
    key = h.digest(output)
    pixel = video_info(output, "h264", spec.audio_streams)
    count = spec.stop - spec.first
    preview, rgb = check_video(output, key, [0, count // 2, count - 1])
    assert preview.time_base == Fraction(1, 120000)
    src = window.source
    mapping = PreviewMap(src, preview, window.first, window.last, key, log)
    assert len(mapping) == count and preview.duration * 60000 == spec.end_pts - spec.start_pts
    for i in range(count):
        original, target = src.key_at(spec.first + i), preview.key_at(i)
        assert mapping.to_source(target) == original and mapping.to_preview(original) == target
        assert mapping.at(preview.elapsed(target)) == original
    assert mapping.at(preview.duration) == window.last
    tail = spec.end_pts - window.last.pts
    assert tail == (4004 if spec.vfr else 1001)
    reject(PreviewMap, src, preview, window.first, window.last, src.fingerprint, log)
    reject(PreviewMap, src, preview, src.key_at(spec.first - 1), src.key_at(spec.stop - 2), key, log)
    reject(PreviewMap, src, preview, window.first, window.last, key, log[:-1])
    track = verify_audio(output, key, window, reference)
    assert h.digest(output) == key
    return dict(preview=key, settings=args_id, stats=audio.sha(log), preview_rgb=rgb, pixel=pixel,
                frames=count, duration=str(preview.duration), tail_ticks=tail, audio=track,
                rejected=["wrong_video_id", "wrong_interval", "truncated_stats"])


def wrong_output(folder, handle, spec, window, mode):
    with encode(folder, handle, window, spec.end_pts, mode) as (output, log, args_id):
        key = h.digest(output)
        video_info(output, "h264", 1)
        with reader.open_video(output, key, h.never) as clip:
            preview = clip.index
        assert len(preview) == spec.stop - spec.first
        src = window.source
        track, frames, data = sound.read_audio(output, key)
        if mode == "short-audio":
            PreviewMap(src, preview, window.first, window.last, key, log)
            assert track.samples == window.count - 1 == 88288
            reject(window.trim, key, 1, track, frames, data)
        else:
            assert mode in ("short-video", "short-tick")
            expected = 1001 if mode == "short-video" else 4003
            actual = (preview.duration - preview.elapsed(preview.key_at(len(preview) - 1))) * 60000
            assert actual == expected
            assert spec.end_pts - spec.start_pts - preview.duration * 60000 == 4004 - expected
            for i in range(len(preview)):
                assert preview.elapsed(preview.key_at(i)) == src.elapsed(src.key_at(spec.first + i)) - src.elapsed(window.first)
            assert len(window.trim(key, 1, track, frames, data)) == window.count * track.channels * 2
            reject(PreviewMap, src, preview, window.first, window.last, key, log)
        assert h.digest(output) == key
        return dict(rejected=mode, preview=key, settings=args_id, audio_samples=track.samples,
                    duration=str(preview.duration), frames=len(preview))


def attempt(folder, spec):
    with sources.source(folder, spec) as (handle, info):
        key = h.digest(handle)
        assert info["source"] == key and not handle.writable()
        if spec.name == "multi":
            video_info(handle, "h264", 2)
            reject(sound.read_audio, handle, key)
            assert h.digest(handle) == key
            return dict(name=spec.name, fixture=info, rejected="ambiguous_audio")
        window, reference, rgb = inspect_source(spec, handle, key)
        negatives = []
        if spec.name == "g01":
            late = replace(window, track=replace(window.track, start=window.start + 13))
            assert late.offset == 13
            reject(arguments, late, spec.end_pts, "normal")
            negatives.append(dict(rejected="delayed_audio", offset=late.offset))
        if spec.name in ("g02", "g05"):
            mode = "short-audio" if spec.name == "g02" else "short-video"
            negatives.append(wrong_output(folder, handle, spec, window, mode))
            if spec.name == "g05":
                negatives.append(wrong_output(folder, handle, spec, window, "short-tick"))
        with encode(folder, handle, window, spec.end_pts) as (output, log, settings):
            result = inspect_output(spec, output, log, settings, window, reference)
        assert h.digest(handle) == key
        return dict(name=spec.name, fixture=info, start=spec.start_pts, stop=spec.end_pts,
                    source_rgb=rgb, negatives=negatives, **result)


def inputs():
    paths = [Path(__file__).resolve(), Path(sources.__file__), Path(sound.__file__),
             ROOT / "components/rl_preview/__init__.py", ROOT / "components/rl_preview/mapping.py"]
    return audio.inputs() | {p.relative_to(ROOT).as_posix(): audio.fixture.digest(p) for p in paths}


def main():
    fixture = audio.fixture
    if not __debug__ or media._SHA != fixture.PINS or sys.byteorder != "little" or audio.array("h").itemsize != 2:
        raise RuntimeError("unsupported verification environment")
    package = fixture.checked_bundle(fixture.current())
    media._BIN = package / "core/media"
    report = dict(build=package.name, manifest=fixture.digest(package / "bundle.json"), inputs=inputs(),
                  tools=fixture.PINS, synthetic=True, cases=[], passed=False)
    with workspace() as folder:
        try:
            for name in ("multi", *_CASES):
                print(name, flush=True)
                spec = sources.SPECS[name]
                assert spec.name == name
                result = attempt(folder, spec)
                assert not list(folder.iterdir())
                report["cases"].append(result)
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
