"""TEST-017K k04–05. Compare two public paths and fixed synthetic references."""
from contextlib import ExitStack, contextmanager
from dataclasses import asdict
from fractions import Fraction
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests/clip"))
import test_clip as old
import rl_ingest as ingest
from rl_clip.preview import open_preview
from rl_session.session import open_session
from rl_timeline.index import FrameKey
from rl_timeline.reader import open_video


h, media, never = old.h, old.media, old.never
sources = old.mixed.sources
AREA = ROOT / ".local/017k"
ARCHIVE = ROOT / "docs/06-测试与验收/M1-受控预览集成.json"
REFERENCE = "1b00566954fd73a74c86b9f85e3a343258624fa9229b66beebce5bdb9fa33444"
TICK = Fraction(1, 60000)
OUTPUT = None
CASES = {}
REJECTED = {}


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def identity(stream):
    return ingest._identity(ingest._handle(stream)), h.digest(stream)


def probe(stream, fields):
    args = ["-show_entries", fields, "-of", "json=compact=1", *media._INPUT]
    raw = media._run("ffprobe.exe", args, stream, lambda out: out.read(65537), never)
    if len(raw) > 65536:
        raise ValueError("metadata too long")
    return json.loads(raw)


@contextmanager
def generated(*, offset):
    # Keep the open-GOP case close to TEST-017B t08, with the session's time base.
    args = ["-nostdin", "-v", "error", "-xerror", "-f", "lavfi", "-i",
            "testsrc2=size=96x64:rate=30000/1001:duration=3.003"]
    if offset:
        args += ["-itsoffset", "0.125"]
    args += ["-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo:d=6",
             "-map", "1:a:0", "-map", "0:v:0", "-c:a", "aac", "-c:v", "libx264",
             "-preset", "veryfast", "-vf", "setpts=PTS+31", "-fps_mode", "vfr", "-bf", "3",
             "-x264-params", "threads=2:open-gop=1:scenecut=0:keyint=12",
             "-video_track_timescale", "60000", "-movie_timescale", "17640000",
             "-f", "mp4", "-fd", "1", "fd:"]
    with h.temporary(OUTPUT) as target:
        with media._tool("ffmpeg.exe", never) as exe:
            child = subprocess.run([exe, *args], stdin=subprocess.DEVNULL, stdout=target,
                                   stderr=subprocess.PIPE, cwd=media._BIN, timeout=30,
                                   env={"SystemRoot": os.environ["SystemRoot"]}, close_fds=True,
                                   creationflags=subprocess.CREATE_NO_WINDOW)
        if child.returncode or child.stderr or not 0 < target.seek(0, 2) <= 1024 * 1024:
            raise ValueError("synthetic encoding")
        with h.readonly(target) as source:
            yield source


def table(index):
    # Include the actual seek anchors, not just the average rate or elapsed time.
    pts = [index.key_at(i) for i in range(len(index))]
    rows = []
    for key in pts:
        anchor, target = index.seek(index.elapsed(key))
        if target != key or pts[index.ordinal(anchor)] != anchor:
            raise ValueError("inconsistent seek table")
        rows.append([key.pts, anchor.pts])
    return dict(sha256=index.fingerprint, stream=index.stream, time_base=str(index.time_base),
                first=pts[0].pts, last=pts[-1].pts, duration=str(index.duration), frames=len(pts),
                rows=sha(json.dumps(rows).encode("ascii")))


def picks(index):
    n = len(index)
    mid = index.key_at(n // 2)
    anchor = index.ordinal(index.seek(index.elapsed(mid))[0])
    return [n - 1, 0, anchor, max(0, anchor - 1), n // 2, n - 1]


def controls(stream, order, size):
    # Independent display-order decode. This path does not seek by timestamp.
    width, height = size
    selected = sorted(set(order))
    frames = h.sequential(stream, selected, width * height * 3)
    return {i: sha(frames[i]) for i in selected}


class SessionMedia(unittest.TestCase):
    def tearDown(self):
        self.assertFalse(list(OUTPUT.iterdir()))

    def refused(self, context):
        with self.assertRaises(media.IngestError) as error:
            with context:
                self.fail("invalid media delivered")
        self.assertEqual(error.exception.code, "INVALID")
        return error.exception.hint

    def bad_source(self, name, source, **details):
        before = identity(source)
        row = probe(source, "stream=index,codec_type,start_pts,time_base,nb_frames")["streams"]
        video, = [s for s in row if s["codec_type"] == "video"]
        self.assertEqual(video["time_base"], "1/60000")
        first = FrameKey(before[1], video["index"], video["start_pts"], TICK)
        baseline = self.refused(open_preview(source, before[1], first, first, OUTPUT, never))
        current = self.refused(open_session(source, before[1], never))
        self.assertEqual(baseline, current)
        self.assertTrue(identity(source) == before)
        REJECTED[name] = dict(source=before[1], baseline=baseline, session=current, streams=row, **details)

    def test_k04_invalid(self):
        with sources.source(OUTPUT, sources.SPECS["multi"]) as (source, info):
            self.assertEqual(info["audio_streams"], 2)
            self.bad_source("multi", source)
        with old.generated(OUTPUT, wide=True, odd=True) as source:
            video, = probe(source, "stream=sample_aspect_ratio")["streams"]
            self.assertEqual(video["sample_aspect_ratio"], "4:3")
            self.bad_source("non_square", source, sar="4:3")
        with generated(offset=True) as source:
            audio, video = probe(source, "stream=codec_type,start_pts")["streams"]
            self.assertEqual((audio["codec_type"], video["codec_type"]), ("audio", "video"))
            self.assertGreater(audio["start_pts"], 0)
            self.bad_source("offset", source)
        # Break the final sample only, leaving a readable MP4 header and the full frame count.
        with sources.source(OUTPUT, sources.SPECS["g06"]) as (source, info):
            packets = probe(source, "packet=pos,size,pts")["packets"]
            self.assertEqual((len(packets), packets[-1]["pts"]), (180, 179179))
            pos, length = int(packets[-1]["pos"]), int(packets[-1]["size"])
            source.seek(0)
            raw = source.read(info["bytes"] + 1)
            self.assertEqual(sha(raw), info["source"])
            self.assertTrue(0 < pos < pos + length <= len(raw))
            with h.temporary(OUTPUT) as dest:
                damaged = raw[:pos] + bytes(length) + raw[pos + length:]
                self.assertNotEqual(sha(damaged), info["source"])
                self.assertEqual(dest.write(damaged), len(raw))
                with h.readonly(dest) as bad:
                    self.bad_source("tail", bad, original=info["source"], damaged_bytes=length)
                    self.assertEqual(REJECTED["tail"]["streams"][0]["nb_frames"], "180")

    def images(self, reader, index, order, reference, size, *, trace=False, to_source=None):
        hashes, attempts = [], []
        original = subprocess.Popen

        def launch(command, **kwargs):
            # Observe only the requested start offsets. No fabricated errors or pixels.
            starts.append(command[command.index("-ss") + 1] if "-ss" in command else None)
            return original(command, **kwargs)

        with ExitStack() as stack:
            if trace:
                stack.enter_context(patch.object(subprocess, "Popen", launch))
            for i in order:
                starts = []
                key = index.key_at(i)
                request = key if to_source is None else reader.key_for(to_source(key))
                image = reader.read(request)
                self.assertEqual((image.key, image.width, image.height), (key, *size))
                self.assertEqual(sha(image.rgb24), reference[i], i)
                hashes.append(reference[i])
                if trace:
                    self.assertTrue(1 <= len(starts) <= 4)
                    attempts.append(starts)
        return dict(order=order, hashes=hashes, attempts=attempts)

    def clip_info(self, clip, index, begin, end, size):
        mapping = clip.mapping
        self.assertFalse(clip.stream.writable())
        self.assertEqual(clip.stream.tell(), 0)
        self.assertEqual(h.digest(clip.stream), clip.fingerprint)
        self.assertEqual(table(mapping.source), table(index))
        self.assertEqual(len(mapping), end - begin + 1)
        left = index.key_at(begin)
        stop = index.duration if end + 1 == len(index) else index.elapsed(index.key_at(end + 1))
        self.assertEqual(clip.duration, stop - index.elapsed(left))
        self.assertEqual(mapping.at(clip.duration), index.key_at(end))
        for j in range(len(mapping)):
            key = index.key_at(begin + j)
            target = FrameKey(clip.fingerprint, 0, (key.pts - left.pts) * 2, TICK / 2)
            self.assertEqual(mapping.preview.key_at(j), target)
            self.assertEqual(mapping.to_source(target), key)
            self.assertEqual(mapping.to_preview(key), target)
        audio = clip.audio
        self.assertEqual((audio.first, audio.last), (left, index.key_at(end)))
        self.assertEqual(table(audio.source), table(index))
        order = picks(mapping.preview)
        refs = controls(clip.stream, order, size)
        archived = dict(source=index.fingerprint, stream=index.stream, preview=clip.fingerprint,
                        frames=len(mapping), first=begin, last=end, duration=str(clip.duration),
                        size=list(size), sound=audio.status, samples=audio.count, stats=sha(mapping.stats))
        return dict(archive=archived, preview=table(mapping.preview), track=asdict(audio.track) if audio.track else None,
                    start=audio.start, stop=audio.stop, skip=audio.skip, offset=audio.offset), order, refs

    def compare(self, name, source, windows):
        archive = json.loads(ARCHIVE.read_bytes())["checks"]["clip-tests"]["cases"]
        before = identity(source)
        initial = set(OUTPUT.iterdir())
        key = before[1]
        size = (320, 180)
        with open_video(source, key, never) as old_reader:
            index = old_reader.index
        self.assertEqual(index.time_base, TICK)
        order = picks(index)
        refs = controls(source, order, size)
        reject_long = name == "audio_first"
        if reject_long:
            left, right = index.key_at(0), index.key_at(len(index) - 1)
            self.assertGreater(index.duration, 8)
            bad = self.refused(open_preview(source, key, left, right, OUTPUT, never))
        # Finish every original invocation before the source is lent to the session.
        originals = {}
        for label, a, b in dict.fromkeys(windows):
            with open_preview(source, key, index.key_at(a), index.key_at(b), OUTPUT, never) as clip:
                item = self.clip_info(clip, index, a, b, size)
                if label in archive:
                    self.assertEqual(item[0]["archive"], {k: v for k, v in archive[label].items() if k != "rgb"})
                originals[label] = item
            self.assertTrue(clip.stream.closed)
            self.assertEqual(set(OUTPUT.iterdir()), initial)
        with open_session(source, key, never) as session:
            self.assertEqual(table(session.index), table(index))
            if reject_long:
                current = self.refused(session.preview(left, right, OUTPUT))
                self.assertEqual(current, bad)
                REJECTED["duration"] = dict(source=key, baseline=bad, session=current, seconds=str(index.duration))
            reads = self.images(session, index, order, refs, size)
            records = []
            for label, a, b in windows:
                with session.preview(index.key_at(a), index.key_at(b), OUTPUT) as window:
                    clip = window.clip
                    info, targets, frames = self.clip_info(clip, index, a, b, size)
                    self.assertEqual((info, targets, frames), originals[label])
                    dst = clip.mapping.preview
                    pictures = self.images(window, dst, targets, frames, size, to_source=clip.mapping.to_source)
                    last_request = window.key_for(index.key_at(a))
                    records.append(dict(label=label, **info, reads=pictures))
                self.assertTrue(clip.stream.closed)
                with self.assertRaises(ValueError):
                    clip.stream.read(1)
                with self.assertRaises(media.IngestError):
                    window.read(last_request)
                self.assertEqual(set(OUTPUT.iterdir()), initial)
            self.assertEqual(self.images(session, index, order, refs, size), reads)
        self.assertTrue(identity(source) == before)
        self.assertEqual(set(OUTPUT.iterdir()), initial)
        CASES[name] = dict(index=table(index), source_reads=reads, source_passes=2, windows=records)
        return records

    def test_k04_05_mixed(self):
        for name in ("g02", "g04", "g05", "g06"):
            spec = sources.SPECS[name]
            with self.subTest(name=name), sources.source(OUTPUT, spec) as (source, info):
                windows = [(name, spec.first, spec.stop - 1)]
                if name == "g05":
                    self.assertEqual((info["first_pts"], info["last_duration"]), (120120, 4004))
                    windows = [("head", 0, 59), *windows, ("tail", 90, 104), ("head", 0, 59)]
                records = self.compare(name, source, windows)
                if name == "g05":
                    self.assertEqual(records[0], records[-1])
                    self.assertEqual(records[2]["archive"]["duration"], str(15 * 4004 * TICK))

    def test_k04_05_audio_first(self):
        with old.generated(OUTPUT) as source:
            both, empty = self.compare("audio_first", source, [("audio-first", 360, 449), ("empty", 449, 539)])
            self.assertEqual((both["track"]["stream"], both["skip"], both["archive"]["samples"]),
                             (0, 288288, 48048))
            self.assertEqual(empty["archive"]["sound"], "empty")

    def test_k05_open_gop(self):
        with generated(offset=False) as source:
            before = identity(source)
            order = [89, 0, 12, 11, 13, 24, 35, 36, 47, 48, 59, 60, 61, 71, 72, 84, 89]
            size = (96, 64)
            refs = controls(source, order, size)
            with open_video(source, before[1], never) as reader:
                index = reader.index
                self.assertEqual((len(index), index.stream, index.time_base), (90, 1, TICK))
                self.assertEqual((index.key_at(0).pts, index.duration), (62062, Fraction(3003, 1000)))
                baseline = self.images(reader, index, order, refs, size, trace=True)
            with open_session(source, before[1], never) as session:
                self.assertEqual(table(session.index), table(index))
                actual = self.images(session, index, order, refs, size, trace=True)
                self.assertEqual(actual, baseline)
                retried = sum(len(attempt) > 1 for attempt in actual["attempts"])
                self.assertGreater(retried, 0)
            self.assertTrue(identity(source) == before)
            CASES["open_gop"] = dict(index=table(index), source_reads=actual, retried=retried)


def inputs():
    paths = [Path(__file__).resolve(), ARCHIVE, *sorted((ROOT / "components/rl_session").glob("*.py"))]
    return old.inputs() | {p.relative_to(ROOT).as_posix(): h.fixture.digest(p) for p in paths}


def main():
    global OUTPUT
    fixture = h.fixture
    if not __debug__ or media._SHA != fixture.PINS or fixture.digest(ARCHIVE) != REFERENCE:
        raise RuntimeError("verification configuration")
    package = fixture.checked_bundle(fixture.current())
    manifest = fixture.digest(package / "bundle.json")
    if package.name != "3899847a1add" or manifest != "247cd7de11a5004fb7043009f14df342c8d1515cbf9704e36ed3d50595d4fde7":
        raise RuntimeError("test package")
    media._BIN = package / "core/media"
    before = inputs()
    with ExitStack() as stack:
        h.files.require_local(AREA)
        for p in (*reversed(AREA.parents), AREA):
            if p == Path(AREA.anchor):
                continue
            if p in (AREA.parent, AREA):
                p.mkdir(exist_ok=True)
            stack.enter_context(h.files.pin(p))
        OUTPUT = Path(tempfile.mkdtemp(dir=AREA))
        stack.enter_context(h.files.pin(OUTPUT))
        print(OUTPUT.name, flush=True)
        suite = unittest.defaultTestLoader.loadTestsFromTestCase(SessionMedia)
        result = unittest.TextTestRunner(verbosity=2).run(suite)
        stable = (inputs() == before and fixture.checked_bundle(fixture.current()) == package
                  and fixture.digest(package / "bundle.json") == manifest and media._SHA == fixture.PINS)
        residue = len(list(OUTPUT.iterdir()))
        passed = (result.wasSuccessful() and not result.skipped and result.testsRun == 4 and stable
                  and set(CASES) == {"g02", "g04", "g05", "g06", "audio_first", "open_gop"}
                  and set(REJECTED) == {"duration", "multi", "non_square", "tail", "offset"} and residue == 0)
        report = dict(build=package.name, manifest=manifest, inputs=before, stable=stable, tools=fixture.PINS,
                      passed=passed, tests=result.testsRun, skipped=len(result.skipped), residue=residue,
                      failed=[case.id() for case, _ in result.errors + result.failures], cases=CASES,
                      rejected=REJECTED)
        record = OUTPUT / "result.json"
        with record.open("x", encoding="ascii", newline="\n") as handle:
            handle.write(json.dumps(report, indent=2, sort_keys=True) + "\n")
        print("result", fixture.digest(record), flush=True)
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
