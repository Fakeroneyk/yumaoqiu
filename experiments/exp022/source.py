"""EXP-022 f1. Create and verify four short silent sources for the seek comparison."""
import hashlib
import os
import re
import subprocess
from time import perf_counter_ns

from experiments.exp015 import fixture
from experiments.exp015.run import h, require
from rl_wire import decode


CASES = ("closed", "open", "offset", "variable")
_GOP = {"closed": 30, "open": 90, "offset": 240, "variable": 30}
_COUNT = 1440
_MAX_PROBE = 1 << 20


def _case(case):
    require(type(case) is str and case in CASES, "unrecognized synthetic case")


def arguments(case):
    _case(case)
    filters = "setsar=1,settb=1/60000"
    if case == "offset":
        filters += ",setpts=PTS+75000"
    elif case == "variable":
        # Delay the second picture in each group of four by 250 ticks while
        # keeping the final interval and total duration unchanged.
        filters += ",setpts='PTS+250*eq(mod(N,4),1)'"
    args = [
        "-v", "error", "-nostdin", "-nostats", "-xerror", "-copyts", "-max_alloc", "268435456",
        "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=60000/1001:duration=24.024",
        "-map", "0:v:0", "-an", "-map_metadata", "-1", "-map_chapters", "-1",
        "-vf", filters, "-frames:v", str(_COUNT), "-threads:v", "1", "-g", str(_GOP[case]),
        "-bf", "2" if case in ("open", "offset") else "0",
    ]
    if case in ("closed", "open"):
        args += ["-c:v", "libx265", "-pix_fmt", "yuv420p10le", "-tag:v", "hvc1",
                 "-preset:v", "ultrafast", "-x265-params",
                 "pools=none:frame-threads=1:wpp=0:scenecut=0:b-adapt=0:log-level=error:"
                 f"open-gop={int(case == 'open')}"]
    else:
        args += ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset:v", "veryfast",
                 "-x264-params", "open-gop=0:scenecut=0:b-adapt=0:8x8dct=1:cabac=1"]
    return args + [
        "-fps_mode:v", "passthrough", "-enc_time_base:v", "1/60000",
        "-video_track_timescale", "60000", "-movie_timescale", "240000", "-use_editlist", "1",
        "-fs", str(fixture._MAX_BYTES), "-f", "mp4", "-fd", "1", "fd:",
    ]


def _verify(meta, case, size=fixture._MAX_BYTES):
    _case(case)
    require(type(size) is int and 0 < size <= fixture._MAX_BYTES, "synthetic input size")
    require(type(meta) is dict and type(meta.get("streams")) is list and len(meta["streams"]) == 1
            and type(meta.get("frames")) is list and len(meta["frames"]) == _COUNT, "synthetic probe")
    video, rows = meta["streams"][0], meta["frames"]
    hevc = case in ("closed", "open")
    reordered = case in ("open", "offset")
    origin = 75000 if case == "offset" else 0
    fixture._expect(video, index=0, codec_type="video", codec_name="hevc" if hevc else "h264",
                    profile="Main 10" if hevc else "High", pix_fmt="yuv420p10le" if hevc else "yuv420p",
                    width=320, height=180, sample_aspect_ratio="1:1", time_base="1/60000",
                    start_pts=origin, duration_ts=_COUNT * 1001, nb_frames=str(_COUNT))
    delay = video.get("has_b_frames")
    require(type(delay) is int and 0 <= delay <= 16 and (delay > 0) == reordered
            and video.get("side_data_list", []) == [] and video.get("color_transfer") in (None, "bt709"),
            "unexpected video profile")

    gop = _GOP[case]
    pts, keys, positions = [], [], []
    b_frames = 0
    clock = origin
    for n, row in enumerate(rows):
        step = (1251, 751, 1001, 1001)[n % 4] if case == "variable" else 1001
        key = n % gop == 0
        fixture._expect(row, stream_index=0, width=320, height=180, key_frame=int(key),
                        pts=clock, duration=step)
        kind, pos = row.get("pict_type"), row.get("pkt_pos")
        require(kind in ("I", "P", "B") and (kind == "I") == key, "picture type")
        require(type(pos) is str and re.fullmatch(r"[1-9]\d{0,8}", pos, re.ASCII)
                and int(pos) < size, "packet position")
        if key:
            keys.append(n)
        if kind == "B":
            b_frames += 1
        positions.append(int(pos))
        pts.append(row["pts"])
        clock += step
    require(len(set(positions)) == _COUNT and clock == origin + video["duration_ts"], "incomplete table")
    require((b_frames > 0) == reordered and (positions != sorted(positions)) == reordered,
            "unexpected reorder")
    # The table is in display order, the packet offsets are in coding order.
    # Require actual leading B pictures across open boundaries, not just the
    # encoder switch. Closed groups must occupy disjoint increasing ranges.
    for k in keys:
        if reordered:
            require(any(r["pict_type"] == "B" for r in rows[k:k + gop]), "missing B pictures")
        if k == 0:
            continue
        if case == "open":
            require(rows[k - 1]["pict_type"] == "B" and positions[k - 1] > positions[k],
                    "missing leading picture")
        else:
            require(max(positions[k - gop:k]) < min(positions[k:k + gop]), "crossed closed boundary")
    return dict(case=case, video=video, pts=pts, keys=keys, tail=rows[-1]["duration"], b_frames=b_frames)


def _read_probe(out):
    raw = out.read(_MAX_PROBE + 1)
    require(0 < len(raw) <= _MAX_PROBE, "synthetic metadata length")
    return raw


def _inspect(stream, case):
    size = stream.seek(0, 2)
    args = ["-show_entries",
            "stream=index,codec_type,codec_name,profile,pix_fmt,width,height,sample_aspect_ratio,"
            "time_base,start_pts,duration_ts,nb_frames,has_b_frames,color_transfer:"
            "stream_side_data=side_data_type,rotation:frame=stream_index,key_frame,pict_type,pts,"
            "duration,width,height,pkt_pos:frame_side_data=",
            "-of", "json=compact=1", "-err_detect", "explode", *h.media._INPUT]
    raw = h.media._run("ffprobe.exe", args, stream, _read_probe, fixture._deadline(120))
    return dict(_verify(decode(raw), case, size), probe_sha256=hashlib.sha256(raw).hexdigest())


def create(folder, case):
    """Require the fresh, pinned EXP-015 workspace and a verified tool configuration."""
    args = arguments(case)
    fixture._tools()
    with fixture._new_output(folder) as output:
        with h.media._tool("ffmpeg.exe", h.never) as exe:
            started = perf_counter_ns()
            child = subprocess.run([exe, *args], stdin=subprocess.DEVNULL, stdout=output,
                                   stderr=subprocess.PIPE, timeout=120, cwd=h.media._BIN, close_fds=True,
                                   env={"SystemRoot": os.environ["SystemRoot"]},
                                   creationflags=subprocess.CREATE_NO_WINDOW)
            encode_ns = perf_counter_ns() - started
        size = output.seek(0, 2)
        require(child.returncode == 0 and not child.stderr and 0 < size <= fixture._MAX_BYTES,
                "synthetic encode")
        with h.readonly(output) as stream:
            before = h.digest(stream)
            started = perf_counter_ns()
            details = _inspect(stream, case)
            probe_ns = perf_counter_ns() - started
            require(h.digest(stream) == before, "synthetic input changed")
    return dict(details, sha256=before, bytes=size, args=args, encode_ns=encode_ns, probe_ns=probe_ns)
