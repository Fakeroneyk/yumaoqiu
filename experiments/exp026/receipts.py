"""One RGB3 transport for both frozen time domains with independent receipt replay."""
from contextlib import contextmanager
import hashlib
from itertools import pairwise
from pathlib import Path
import sys
from time import perf_counter_ns

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent/"exp025b")]

import detect as prior
from detect import LENGTHS, a, b, canonical, digest, e, files, media, p, require, s, t, wire
from source25 import clocks, flow, rig
import photometry as model


COMPLEX = s.NAMES
EARLY = tuple(sorted(t.ref.CASES))
NAMES = (*COMPLEX, *EARLY)
require(len(set(NAMES)) == len(NAMES) == 27, "overlapping identities")


def profile(books, key):
    require(type(key) is str and key in NAMES, "scoring domain")
    modern, early = books
    if key in COMPLEX:
        film = modern["media"][key]
        axis = film["axis"]
        records = [[pts, duration, sha, sha] for pts, duration, sha in
                   zip(axis["pts"], axis["transport"], film["decoded"], strict=True)]
        require(axis["eligible"] is True and len(records) == 41, "complex domain")
        return wire.identity(film), records, "0"
    axis = t.identity(t.timeline(early, key), early["samples"][key]["rotation"])
    ticks = axis["pts"] + [axis["stop"]]
    obs = early["observed"][key]
    records = [[pts, end-pts, raw, display] for (pts, end), raw, display in
               zip(pairwise(ticks), obs["raw"], obs["display"], strict=True)]
    require(len(records) == 24, "short domain")
    return axis, records, axis["rotation"]


def chunks(n, length):
    require(type(length) is int and length in LENGTHS and type(n) is int and n in (24, 41),
            "block or domain")
    return [min(n-i, length) for i in range(0, n, length)]


def shape(angle):
    require(angle in ("0", "90"), "rotation")
    return (180, 320) if angle == "90" else (320, 180)


def replay(expected, row, length):
    """Do not trust worker-reported frame or feature ordering, totals or chain."""
    source, records, angle = expected
    w, h = shape(angle)
    n = len(records)
    sizes = chunks(n, length)
    require(type(row) is dict and row.keys() == wire.FIELDS and type(row["blocks"]) is list
            and len(row["blocks"]) == len(sizes) and canonical(source) == canonical(row["source"])
            and canonical(records) == canonical(row["frames"]), "identity, timing or blocks")
    config = digest(canonical(model.CONFIG))
    chain = hashlib.sha256(canonical(["RGB3", w, h, config]))
    received, start, pairs = 12, 0, []
    for count, msg in zip([*sizes, 0], [*row["blocks"], row["final"]], strict=True):
        end = start+count
        indices = range(max(start, 1), end)
        require(type(msg) is dict and type(msg.get("results")) is list
                and len(msg["results"]) == len(indices), "block layout")
        pairs.extend([i-1, i, obs] for i, obs in zip(indices, msg["results"], strict=True))
        for i in range(start, end):
            chain.update(canonical([records[i][3], pairs[i-1][2] if i else None]))
        reply = dict(version="RGB3", width=w, height=h, config=config, results=msg["results"],
                     hashes=[item[3] for item in records[start:end]], total=end, block=(end+length-1)//length,
                     comparisons=end-1, end=not count, evidence=chain.hexdigest(),
                     peak_frames=2, peak_bytes=2*flow.BYTES)
        data = canonical(reply)
        require(canonical(msg) == data, "receipt")
        received += len(data)
        start = end
    sent = n*flow.BYTES+25*len(sizes)+57
    require(canonical([row["sent"], row["received"], row["parent_peak"]]) ==
            canonical([sent, received, 1+int(angle == "90")]), "transfer totals")
    packet = dict(delivered=list(range(n)), comparisons=pairs)
    p.sampling.validate(packet, list(pairwise(range(n))))
    return packet


@contextmanager
def validated(books, key, identity, tools, cancel):
    modern, early = books
    if key in EARLY:
        source = early["sources"][key]
        with t.capture.opened(key, source, identity["fingerprint"], tools, cancel) as (video, info):
            t.check_source(early, key, t.identity(video.index, info["rotation"]))
            yield source
        return
    source = modern["handles"][key]
    fp = identity["sha256"]
    require(t.capture.file_digest(source) == fp, "source drift")
    probe = ["-show_entries", clocks.ENTRIES, "-of", "json", *media._INPUT]
    report = tools.run("ffprobe.exe", probe, source, rig.parse, cancel)
    axis = clocks.table(rig.CASES[key][1], report, modern["pin"]["assets"][key]["bytes"])
    require(canonical(identity["axis"]) == canonical(axis)
            and digest(canonical(report)) == modern["media"][key]["probe_sha"], "timing")
    rig.check_details(t.capture.inspection.describe(source, fp, cancel, lambda *_: None), axis)
    with t.capture.reader._open_video(source, fp, cancel, tools) as video:
        clocks.check_index(axis, video.index, fp)
        yield source
    require(t.capture.file_digest(source) == fp, "source drift")


def transfer(children, expected, length, deadline, cancel):
    source, frames, angle = expected
    decoder, worker = children
    rgb = decoder.stdout.raw
    peak, records, blocks = flow.Peak(), [], []
    client = p.block_worker.Client(*shape(angle), model.CONFIG)
    flow.header(decoder.stderr)
    for count in chunks(len(frames), length):
        client.begin(worker.stdin, count)
        for _ in range(count):
            p.watch.poll(deadline, cancel)
            want = frames[len(records)]
            image, meta = flow.read_frame(rgb, decoder.stderr, *want[:2], angle, deadline, peak)
            require(meta == want and client.send(worker.stdin, image) == want[3], "frame changed")
            del image
            records.append(meta)
        blocks.append(client.receive(worker.stdout))
    flow.finish(rgb, decoder.stderr)
    client.finish(worker.stdin, len(frames))
    worker.stdin.close()
    final = client.complete(worker.stdout)
    require(peak.retained() == 0, "retained RGB frame")
    row = dict(source=source, frames=records, blocks=blocks, final=final, sent=client.sent_bytes,
               received=client.received_bytes, parent_peak=peak.frames)
    return row, dict(read_ns=peak.read_ns, display_ns=peak.transform_ns,
                     hash_ns=peak.verify_ns, compare_ns=client.compare_ns)


def session(books, key, length, folder, tools, cancel):
    start = perf_counter_ns()
    expected = profile(books, key)
    with validated(books, key, expected[0], tools, cancel) as source:
        with tools.tool("ffmpeg.exe", cancel) as exe:
            ready = perf_counter_ns()
            deadline = flow.Deadline()
            with p.watch.managed(lambda: p._decoder(exe, source), lambda: p._worker(folder),
                                 deadline, cancel) as children:
                row, timing = transfer(children, expected, length, deadline, cancel)
            p.watch.poll(deadline, cancel)
            done = perf_counter_ns()
    replay(expected, row, length)
    timing.update(setup_ns=ready-start, stream_ns=done-ready, verify_ns=perf_counter_ns()-done)
    return row, timing
