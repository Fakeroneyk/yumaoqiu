"""41-frame RGB3 sessions. Keep the packet duration separate from display time."""
import hashlib
from itertools import pairwise
from time import perf_counter_ns

from source25 import LENGTHS, NAMES, canonical, clocks, digest, flow, media, p, require, rig, t


N = clocks.N
PAIRS = list(pairwise(range(N)))
FIELDS = {"source", "frames", "blocks", "final", "sent", "received", "parent_peak"}


def sizes(length):
    require(type(length) is int and length in LENGTHS, "chunk length")
    return [min(length, N-i) for i in range(0, N, length)]


def identity(film):
    return dict(sha256=film["sha256"], axis=film["axis"])


def normalize(packet):
    """Use the original adjacent-run rule over this trial's complete domain."""
    p.sampling.validate(packet, PAIRS)
    edges = packet["comparisons"]
    points = [[r["kind"], i] for _, i, r in edges if r["kind"] in p.sampling.POINTS]
    spans = sorted(p.sampling._spans(edges), key=lambda x: x[1])
    return dict(visited=list(packet["delivered"]), points=points, spans=spans, gaps=[])


def replay(film, row, length):
    """Rebuild the entire per-frame chain independently of the worker ledger."""
    counts = sizes(length)
    axis = film["axis"]
    require(type(row) is dict and row.keys() == FIELDS and axis["eligible"] is True
            and canonical(row["source"]) == canonical(identity(film)), "film identity")
    hashes = film["decoded"]
    frames = [[pts, dur, sha, sha] for pts, dur, sha in
              zip(axis["pts"], axis["transport"], hashes, strict=True)]
    require(len(frames) == N and canonical(row["frames"]) == canonical(frames), "presentation")
    require(type(row["blocks"]) is list and len(row["blocks"]) == len(counts), "block count")
    config = digest(canonical(t.detector.CONFIG))
    chain = hashlib.sha256(canonical(["RGB3", 320, 180, config]))
    pairs = []
    received, total = 12, 0
    for count, item in zip([*counts, 0], [*row["blocks"], row["final"]], strict=True):
        require(type(item) is dict and type(item.get("results")) is list, "block structure")
        results = item["results"]
        start = total
        right = range(max(1, start), start+count)
        require(len(results) == len(right), "lost or extra comparison")
        pairs.extend([i-1, i, obs] for i, obs in zip(right, results, strict=True))
        for i in range(start, start+count):
            obs = pairs[i-1][2] if i else None
            chain.update(canonical([hashes[i], obs]))
        total += count
        expected = dict(version="RGB3", width=320, height=180, config=config, results=results,
                        hashes=hashes[start:total], total=total, block=(total+length-1)//length,
                        comparisons=total-1, end=not count, evidence=chain.hexdigest(),
                        peak_frames=2, peak_bytes=2*flow.BYTES)
        encoded = canonical(expected)
        require(canonical(item) == encoded, "receipt mismatch")
        received += len(encoded)
    sent = 25*len(counts)+57+flow.BYTES*N
    require(canonical([row["sent"], row["received"], row["parent_peak"]]) ==
            canonical([sent, received, 1]), "transfer census")
    packet = dict(delivered=list(range(total)), comparisons=pairs)
    p.sampling.validate(packet, PAIRS)
    return packet


def convey(children, film, length, deadline, cancel):
    decoder, worker = children
    rgb = decoder.stdout.raw
    axis = film["axis"]
    peak, records, blocks = flow.Peak(), [], []
    client = p.block_worker.Client(320, 180, t.detector.CONFIG)
    flow.header(decoder.stderr)
    for count in sizes(length):
        client.begin(worker.stdin, count)
        for _ in range(count):
            p.watch.poll(deadline, cancel)
            i = len(records)
            frame, metadata = flow.read_frame(rgb, decoder.stderr, axis["pts"][i],
                                              axis["transport"][i], "0", deadline, peak)
            require(metadata[3] == film["decoded"][i], "changed pixels")
            require(client.send(worker.stdin, frame) == metadata[3], "changed transfer")
            del frame
            records.append(metadata)
        blocks.append(client.receive(worker.stdout))
    flow.finish(rgb, decoder.stderr)
    client.finish(worker.stdin, N)
    worker.stdin.close()
    final = client.complete(worker.stdout)
    require(not peak.retained() and peak.frames == 1, "RGB still held")
    return (dict(source=identity(film), frames=records, blocks=blocks, final=final, sent=client.sent_bytes,
                 received=client.received_bytes, parent_peak=peak.frames),
            dict(read_ns=peak.read_ns, hash_ns=peak.verify_ns, compare_ns=client.compare_ns))


def session(book, key, length, folder, tools, cancel):
    require(type(key) is str and key in NAMES, "not a scoring input")
    sizes(length)
    start = perf_counter_ns()
    source, film = book["handles"][key], book["media"][key]
    fp = film["sha256"]
    require(t.capture.file_digest(source) == fp, "changed source")
    probe = ["-show_entries", clocks.ENTRIES, "-of", "json", *media._INPUT]
    report = tools.run("ffprobe.exe", probe, source, rig.parse, cancel)
    meta = book["pin"]["assets"][key]
    axis = clocks.table(rig.CASES[key][1], report, meta["bytes"])
    require(axis["eligible"] and canonical(axis) == canonical(film["axis"])
            and digest(canonical(report)) == film["probe_sha"], "changed time or encoding")
    rig.check_details(t.capture.inspection.describe(source, fp, cancel, lambda *_: None), axis)
    with t.capture.reader._open_video(source, fp, cancel, tools) as video:
        clocks.check_index(axis, video.index, fp)
        with tools.tool("ffmpeg.exe", cancel) as exe:
            ready = perf_counter_ns()
            deadline = flow.Deadline()
            with p.watch.managed(lambda: p._decoder(exe, source), lambda: p._worker(folder),
                                 deadline, cancel) as children:
                row, timing = convey(children, film, length, deadline, cancel)
            p.watch.poll(deadline, cancel)
            done = perf_counter_ns()
    replay(film, row, length)
    require(t.capture.file_digest(source) == fp, "source drift")
    timing.update(setup_ns=ready-start, stream_ns=done-ready, verify_ns=perf_counter_ns()-done)
    return row, timing
