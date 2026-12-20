"""EXP-025A. Distinguish coded packet order, display order and visible duration."""
from fractions import Fraction
import re

from reference import require
from rl_timeline.index import Timeline


N = 41
BASE = Fraction(1, 60000)
MODES = ("intra", "gop", "tail")
ENTRIES = ("stream=index,codec_name,codec_type,pix_fmt,has_b_frames,time_base,nb_frames,"
           "start_pts,duration_ts,width,height:packet=stream_index,pts,dts,duration,flags,pos,size:"
           "frame=stream_index,key_frame,pict_type,pts,duration,pkt_pos,pkt_size:frame_side_data=")


def clock(mode):
    require(type(mode) is str and mode in MODES, "clock profile")
    return [9000+5000*i+1000*(i % 2 if i < 36 or mode == "tail" else 0) for i in range(N)]


def structure(mode):
    """Closed groups. Each P picture is sent before up to two dependent B pictures."""
    order, types = [], []
    group = 1 if mode == "intra" else 16
    for start in range(0, N, group):
        order.append(start)
        types.append("I")
        end = min(N, start+group)
        for i in range(start+1, end, 3):
            future = min(i+2, end-1)
            order.extend([future, *range(i, future)])
            types.extend(["B"]*(future-i)+["P"])
    return order, types


def fields(row, **expected):
    require(type(row) is dict and all(type(row.get(k)) is type(v) and row[k] == v
                                      for k, v in expected.items()), "probe fields")


def number(row, field):
    value = row.get(field)
    require(type(value) is str and re.fullmatch(r"[1-9][0-9]{0,7}", value), "packet range")
    return int(value)


def table(mode, report, size):
    pts = clock(mode)
    require(type(size) is int and 0 < size < 8388608 and type(report) is dict, "probe input")
    streams, rows = report.get("streams"), report.get("packets_and_frames")
    require(type(streams) is list and len(streams) == 1 and type(rows) is list and len(rows) == 2*N
            and all(type(r) is dict for r in rows), "track count")
    fields(streams[0], codec_name="h264", index=0, codec_type="video", pix_fmt="yuv420p",
           width=320, height=180, has_b_frames=int(mode != "intra"), start_pts=9000,
           time_base="1/60000", nb_frames="41", duration_ts=205000)
    packets = [r for r in rows if r.get("type") == "packet"]
    frames = [r for r in rows if r.get("type") == "frame"]
    require(len(packets) == len(frames) == N, "packet or picture count")
    order, types = structure(mode)
    dts = pts if mode == "intra" else [3000]+pts[:-1]
    durations = [b-a for a, b in zip(dts, dts[1:])] + [5000]
    offset = 0
    for j, packet in enumerate(packets):
        i = order[j]
        sync = types[i] == "I"
        fields(packet, stream_index=0, pts=pts[i], dts=dts[j], duration=durations[j],
               flags="K__" if sync else "___")
        pos, length = number(packet, "pos"), number(packet, "size")
        require(offset <= pos and pos+length <= size, "overlap or truncated packet")
        offset = pos+length
        fields(frames[i], stream_index=0, pts=packet["pts"], duration=packet["duration"],
               key_frame=int(sync), pict_type=types[i], pkt_pos=str(pos), pkt_size=str(length))
    stop = frames[-1]["pts"]+frames[-1]["duration"]
    eligible = stop == 214000
    require(eligible == (mode != "tail"), "unexpected display endpoint")
    return dict(pts=[f["pts"] for f in frames], stop=stop, eligible=eligible,
                display=[b-a for a, b in zip(pts, pts[1:]+[stop], strict=True)],
                transport=[f["duration"] for f in frames],
                order=[pts.index(p["pts"]) for p in packets], dts=[p["dts"] for p in packets],
                offsets=[[int(p["pos"]), int(p["size"])] for p in packets],
                types="".join(f["pict_type"] for f in frames),
                anchors=[i for i, f in enumerate(frames) if f["key_frame"]])


def check_index(axis, index, fingerprint):
    require(type(index) is Timeline and index.fingerprint == fingerprint and index.stream == 0
            and index.time_base == BASE and len(index) == N
            and index.duration == (axis["stop"]-axis["pts"][0])*BASE, "video clock")
    starts = []
    for i, pts in enumerate(axis["pts"]):
        anchor = max(j for j in axis["anchors"] if j <= i)
        target = index.key_at(i)
        pair = index.key_at(anchor), target
        tick = (pts-axis["pts"][0])*BASE
        require(target.pts == pts and index.elapsed(target) == tick
                and index.seek(tick) == pair
                and index.seek(tick+(axis["display"][i]-1)*BASE) == pair, "wrong picture or anchor")
        starts.append(anchor)
    require(index.seek(index.duration) == (index.key_at(starts[-1]), index.key_at(N-1)), "last picture")
    return starts
