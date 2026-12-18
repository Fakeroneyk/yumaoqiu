"""EXP-008. Offline PTS, preview, seek and two-clock experiments. No source writes."""

import argparse
import hashlib
import json
import math
import platform
import re
import subprocess
import tempfile
from fractions import Fraction as F
from pathlib import Path

import psutil

from measure import GPU, measured
from timebase import Clip, ExcessiveSkew, Invalid, align, check_index, intersect, pick_video, require


ROOT = Path(__file__).resolve().parents[2]
LOCAL = ROOT / ".local"
FF = ["ffmpeg", "-nostdin", "-n", "-hide_banner", "-v", "error", "-xerror"]
HW = ["-hwaccel", "cuda", "-hwaccel_output_format", "cuda"]
ENTRIES = ("stream=index,codec_type,codec_name,codec_tag_string,width,height,pix_fmt,"
           "time_base,start_pts,duration_ts,sample_rate:stream_disposition=attached_pic")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write(path, data):
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf8")


def ffprobe(path, entries, *options):
    args = ["ffprobe", "-v", "error", "-of", "json", *options,
            "-show_entries", entries, str(path)]
    p = subprocess.run(args, capture_output=True, timeout=60)
    require(not p.stderr and not p.returncode, "ffprobe error")
    return json.loads(p.stdout)


def streams(path):
    info = ffprobe(path, ENTRIES)["streams"]
    return info, pick_video(info)


def decoded(path, index):
    return ffprobe(path, "frame=pts,duration,nb_samples", "-select_streams", str(index),
                   "-show_frames")["frames"]


def packets(path, video, window):
    tb = F(video["time_base"])
    end = video["duration_ts"]
    span = f"{int(end*tb)-4}%" if window == "tail" else "%+11"
    rows = ffprobe(path, "packet=pts,duration,pos", "-select_streams", str(video["index"]),
                   "-show_packets", "-read_intervals", span)["packets"]
    ordered = sorted(rows, key=lambda r: r["pts"])
    if window == "tail":
        chosen = ordered[-120:]
        require(chosen[-1]["pts"]+chosen[-1]["duration"] == end, "video duration mismatch")
    else:
        chosen = [r for r in ordered if r["pts"]*tb >= (0 if window == "head" else 7)][:120]
        if window == "head":
            require(chosen[0]["pts"] == 0, "missing start")
        else:
            require(chosen[0]["pts"]*tb < 8 < chosen[-1]["pts"]*tb, "missing boundary")
    require(len(chosen) == 120 and all(a["pts"]+a["duration"] == b["pts"]
            for a, b in zip(chosen, chosen[1:])), "unexpected source timeline")
    return chosen


def inputs(path, start, length, cuda=False):
    # Seek before the requested frame, trim by integer PTS. Bound decoding even for bad inputs.
    pre = max(0, math.floor(start*1_000_000)-20_000)
    return [*FF, "-copyts", "-ss", f"{pre//1_000_000}.{pre%1_000_000:06d}",
            "-t", f"{float(length)+0.5:.6f}", *(HW if cuda else []), "-i", str(path)]


def hash_frames(path, stream, tick, count, folder, tag):
    """A SHA-256 over decoded 320x180 YUV checks seeks within the SAME file only."""
    tb = F(stream["time_base"])
    argv = [*inputs(path, tick*tb, F(stream["duration_ts"])*tb if count > 1 else F(1, 4)),
            "-map", f"0:{stream['index']}", "-vf",
            f"trim=start_pts={tick},scale=320:180:flags=fast_bilinear,format=yuv420p",
            "-frames:v", str(count), "-enc_time_base:v", str(tb), "-fps_mode", "passthrough",
            "-threads:v", "1", "-f", "framehash", "-"]
    log, perf = measured(argv, folder, tag)
    require(f"#tb 0: {tb}" in log, "unexpected hash clock")
    rows = [s.split(",") for s in log.splitlines() if s and not s.startswith("#")]
    return [(int(r[2]), r[-1].strip()) for r in rows], perf


def seek(path, stream, frame, folder, tag):
    rows, perf = hash_frames(path, stream, frame[0], 1, folder, tag)
    require(rows == [frame], "seek returned wrong displayed frame")
    return perf["wall_s"]


def transcode(path, source, pos, end, folder, mode, gpu, audio=None):
    tb = F(source["time_base"])
    start = pos[0]
    length = (end-start)*tb
    cuda = mode == "cuda"
    scale = "scale_cuda=1280:720:format=nv12" if cuda else "scale=1280:720,format=yuv420p"
    codec = (["h264_nvenc", "-preset", "p4", "-cq", "24"] if cuda else
             ["libx264", "-preset", "veryfast", "-crf", "23"])
    target = folder / f"{mode}.mp4"
    mapping = folder / f"{mode}.map"
    av = []
    if audio:
        ab = F(audio["time_base"])
        first = round(start*tb/ab)
        last = round(end*tb/ab)
        av = ["-map", f"0:{audio['index']}", "-af",
              f"atrim=start_pts={first}:end_pts={last},asetpts=PTS-STARTPTS",
              "-c:a", "aac", "-b:a", "128k"]
    argv = [*inputs(path, start*tb, length, cuda), "-map", f"0:{source['index']}", *av,
            "-map_metadata", "-1", "-map_metadata:s", "-1", "-map_chapters", "-1",
            "-vf", f"trim=start_pts={start}:end_pts={end},{scale},setpts=PTS-STARTPTS",
            "-c:v", *codec, "-g", "60", "-bf", "0", "-enc_time_base:v", str(tb),
            "-fps_mode:v", "passthrough", "-movie_timescale", "240000",
            "-video_track_timescale", str(tb.denominator), "-movflags", "+faststart",
            "-stats_enc_pre:v", mapping.name, "-stats_enc_pre_fmt:v",
            "{n} {ni} {pts} {ptsi} {tb} {tbi}", target.name]
    _, perf = measured(argv, folder, mode+"_preview", gpu)
    items, video = streams(target)
    require(len(items) == 1+int(bool(audio)) and video["codec_name"] == "h264"
            and video["codec_tag_string"] == "avc1" and video["pix_fmt"] == "yuv420p"
            and (video["width"], video["height"]) == (1280, 720)
            and video["start_pts"] == 0, "unexpected preview streams")
    out_tb = F(video["time_base"])
    require(video["duration_ts"]*out_tb == length, "wrong preview video end")
    pts = [row["pts"] for row in decoded(target, video["index"])]
    pairs = []
    for line in mapping.read_text().splitlines():
        n, _, t, original, base, orig_base = line.split()
        require(int(n) == len(pairs), "encoder order")
        pairs.append((int(original)*F(orig_base), int(t)*F(base)))
    reverse = check_index([t*tb for t in pos], pairs, [t*out_tb for t in pts])
    stats = dict(perf=perf, bytes=target.stat().st_size, frames=len(reverse),
                 map_bytes=mapping.stat().st_size, clock=str(out_tb))
    if audio:
        a = items[1]
        require(a["codec_name"] == "aac" and a["start_pts"] == 0 and F(a["time_base"]) == ab
                and a["duration_ts"] == last-first, "wrong AAC edit duration")
        sound = decoded(target, a["index"])
        decoded_end = sound[-1]["pts"]+sound[-1]["nb_samples"]
        require(sound[0]["pts"] == 0 and 0 <= decoded_end-(last-first) < 1024
                and all(x["pts"]+x["nb_samples"] == y["pts"] for x, y in zip(sound, sound[1:])),
                "unexpected gap or padding in AAC")
        stats.update(aac_pad=decoded_end-(last-first), audio_samples=last-first,
                     av_end_ms=round(float(((last-first)*ab-length)*1000), 6),
                     av_origin_ms=round(float((first*ab-start*tb)*1000), 6))
    hashes, _ = hash_frames(target, video, pts[0], len(pts), folder, mode+"_display")
    require([k for k, _ in hashes] == pts, "preview digest index")
    return target, video, hashes, reverse, stats


def real(key, item, window, run, gpu):
    folder = run / (key+"_"+window)
    folder.mkdir()
    base = (ROOT / "实验视频").resolve()
    path = (base / item["name"]).resolve()
    require(path.parent == base and path.suffix.lower() == ".mp4", "source outside media root")

    def unchanged():
        return (path.stat().st_size, path.stat().st_mtime_ns) == (item["size"], item["mtime"])

    audit = json.loads((LOCAL / "media" / f"{key}.json").read_text(encoding="utf8"))
    require(unchanged() and audit["source"] == item and audit["decode"]["passed"], "source changed")
    items, video = streams(path)
    covers = [s for s in items if s["disposition"]["attached_pic"]]
    audio, = [s for s in items if s["codec_type"] == "audio"]
    tb, ab = F(video["time_base"]), F(audio["time_base"])
    require(video["codec_name"] == "hevc" and video["pix_fmt"] == "yuv420p10le"
            and (video["width"], video["height"]) == (3840, 2160) and tb == F(1, 60000)
            and audio["codec_name"] == "aac" and ab == F(1, 48000)
            and video["start_pts"] == audio["start_pts"] == 0
            and len(covers) == 1 and covers[0]["codec_name"] == "mjpeg", "source profile changed")
    rows = packets(path, video, window)
    pos = [r["pts"] for r in rows]
    end = pos[-1]+rows[-1]["duration"]
    start = pos[0]
    ms = (audio["duration_ts"]*ab-video["duration_ts"]*tb)*1000
    require(ms >= 0, "shorter audio needs separate policy")
    if window == "tail":
        require(min(int(r["pos"]) for r in rows) > 2**31, "expected 64-bit file positions")
    result = dict(id=key, window=window, main=video["index"], cover=covers[0]["index"],
                  audio=audio["index"], ticks=[start, end], audio_tail_ms=round(float(ms), 5),
                  high_pos=max(int(r["pos"]) for r in rows))
    ref, _ = hash_frames(path, video, start, len(pos), folder, "reference")
    require([t for t, _ in ref] == pos, "decoded input differs from packets")
    for mode in (("cpu", "cuda") if gpu else ("cpu",)):
        cmd = [*inputs(path, start*tb, (end-start)*tb, mode == "cuda"),
               "-map", f"0:{video['index']}", "-vf", f"trim=start_pts={start}:end_pts={end}",
               "-fps_mode", "passthrough", "-progress", "pipe:1", "-f", "null", "-"]
        out, decode = measured(cmd, folder, mode+"_decode", gpu)
        require("progress=end" in out and int(re.findall(r"^frame=(\d+)", out, re.M)[-1])
                == len(pos), "decode count")
        preview, stream, hashes, reverse, data = transcode(
            path, video, pos, end, folder, mode, gpu, audio)
        data.update(decode=decode, seeks=[])
        for i in [0, 60, 119]:
            sp = seek(preview, stream, hashes[i], folder, f"{mode}_preview_{i}")
            mapped = reverse[hashes[i][0]*F(stream["time_base"])]/tb
            require(mapped.denominator == 1 and int(mapped) == ref[i][0], "backlink")
            sr = seek(path, video, ref[pos.index(int(mapped))], folder, f"{mode}_source_{i}")
            data["seeks"].append(dict(pts=int(mapped), preview_s=sp, source_s=sr))
        result[mode] = data
    if window == "tail":
        empty, _ = hash_frames(path, video, end, 1, folder, "beyond_end")
        require(not empty, "audio-only range returned a frame")
        result["eof_empty_exit0"] = True
        result["retry_s"] = seek(path, video, ref[-1], folder, "recover_last")
    require(unchanged(), "source size or timestamp changed")
    write(folder / "summary.json", result)
    return result


def synthetic(run):
    clips, fixtures, summary = [], [], {}
    for tag, rate, pivot in (("A", "30000/1001", 38), ("B", "50", 72)):
        folder = run / tag
        folder.mkdir()
        original = folder / "test.mp4"
        filt = [] if tag == "A" else ["-vf", r"select=not(eq(mod(n\,5)\,2))"]
        cmd = [*FF, "-f", "lavfi", "-i", f"testsrc2=size=320x180:rate={rate}:duration=4",
               *filt, "-fps_mode", "passthrough", "-c:v", "libx264", "-g", "25",
               "-video_track_timescale", "60000", original.name]
        measured(cmd, folder, "make")
        _, video = streams(original)
        pts = [r["pts"] for r in decoded(original, 0)]
        gaps = sorted(set(b-a for a, b in zip(pts, pts[1:])))
        require(gaps == ([2002] if tag == "A" else [1200, 2400]), "fixture rate changed")
        source, _ = hash_frames(original, video, pts[0], len(pts), folder, "reference")
        require([t for t, _ in source] == pts, "bad synthetic reference")
        end = video["duration_ts"]
        proxy, pv, images, reverse, stats = transcode(original, video, pts, end, folder, "cpu", None)
        tb = F(video["time_base"])
        clips.append(Clip(tuple(t*tb for t in pts), end*tb, pts[pivot]*tb))
        fixtures.append((original, video, source, proxy, pv, images, reverse))
        summary[tag] = dict(ticks=gaps, anchor=pts[pivot], end=end, preview=stats)
        if tag == "B":
            # Deliberate retiming destroys one-to-one event evidence.
            bad = folder / "forced.mp4"
            measured([*FF, "-i", original.name, "-r", "30", "-fps_mode", "cfr",
                      "-c:v", "libx264", bad.name], folder, "forced")
            wrong = decoded(bad, 0)
            require(len(wrong) != len(pts), "CFR counterexample lost")
            summary["forced_cfr_frames"] = len(wrong)
    a, b = clips
    for shift in [F(0), F(1, 50)]:
        lo, hi = intersect(a, b, shift)
        pairs, rejected = [], []
        for t in a.pts:
            if lo <= t-a.pivot < hi:
                try:
                    pairs.append(align(a, b, t-a.pivot, shift))
                except ExcessiveSkew as exc:
                    rejected.append((t, exc.args[0]))
        expected = [] if shift else [(F(0), F(838, 30000))]
        require(rejected == expected, "unexpected rejected pairs")
        skews = [abs(x-a.pivot-(y-b.pivot-shift)) for x, y in pairs]
        require(max(skews) <= F(1, 50), "excessive pair skew")
        for i in (0, len(pairs)//2, len(pairs)-1):
            for j, t in enumerate(pairs[i]):
                original, video, source, proxy, pv, images, reverse = fixtures[j]
                k = clips[j].pts.index(t)
                label = f"{shift.numerator}_{j}_{i}"
                seek(proxy, pv, images[k], run, label+"_proxy")
                require(reverse[images[k][0]*F(pv["time_base"])] == t, "bad synthetic return")
                seek(original, video, source[k], run, label+"_source")
        summary[str(shift)] = dict(range_s=[str(lo), str(hi)], pairs=len(pairs),
                                   max_ms=round(float(max(skews)*1000), 5),
                                   rejected_ms=[round(float(delta*1000), 5) for _, delta in rejected],
                                   first_valid_s=str(pairs[0][0]-a.pivot), seek_pairs=3)
    try:
        intersect(a, b, F(10))
    except Invalid:
        summary["no_overlap_rejected"] = True
    else:
        raise Invalid("disjoint clips accepted")
    return summary


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--real", action="store_true", help="include all six local sources")
    parser.add_argument("--cuda", action="store_true", help="add NVDEC / NVENC to real trials")
    args = parser.parse_args()
    output = LOCAL / "exp008"
    output.mkdir(parents=True, exist_ok=True)
    run = Path(tempfile.mkdtemp(dir=output))
    print(f"EXP-008 {run.name}", flush=True)
    result = dict(code={p.name: digest(p) for p in sorted(Path(__file__).parent.glob("*.py"))},
                  python=platform.python_version(), psutil=psutil.__version__,
                  versions={exe: subprocess.check_output([exe, "-version"]).decode().splitlines()[0]
                            for exe in ("ffmpeg", "ffprobe")}, real=[])
    write(run / "start.json", result)
    result["synthetic"] = synthetic(run)
    print("synthetic", result["synthetic"]["0"], flush=True)
    write(run / "synthetic.json", result["synthetic"])
    if args.real:
        gpu = GPU() if args.cuda else None
        manifest = json.loads((LOCAL / "media" / "manifest.json").read_text(encoding="utf8"))
        require(sorted(manifest) == [f"V{i:02d}" for i in range(1, 7)], "expected six sources")
        windows = [(key, "tail") for key in sorted(manifest)] + [("V01", "head"), ("V01", "8s")]
        for key, window in windows:
            row = real(key, manifest[key], window, run, gpu)
            result["real"].append(row)
            print(key, window, row["ticks"], "OK", flush=True)
    write(run / "result.json", result)
    print("result.json sha256", digest(run / "result.json"))


if __name__ == "__main__":
    main()
