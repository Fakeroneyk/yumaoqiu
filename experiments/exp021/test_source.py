"""EXP-021 l06a. Pure checks of the generator arguments and decoded tables."""
import hashlib
import io
import json
from pathlib import Path
import sys
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from experiments.exp021 import source


# Independent values from the l06a contract, including the AAC priming packet.
CASES = ((240, "4.004", 192192, 189, 704),
         (720, "12.012", 576576, 565, 64),
         (1440, "24.024", 1153152, 1128, 128))


def table(n, duration, samples, packets, tail):
    ticks = int(duration.replace(".", "")) * 60
    video = dict(index=0, codec_type="video", codec_name="hevc", profile="Main 10",
                 pix_fmt="yuv420p10le", width=3840, height=2160, sample_aspect_ratio="1:1",
                 time_base="1/60000", start_pts=0, duration_ts=ticks, nb_frames=str(n))
    audio = dict(index=1, codec_type="audio", codec_name="aac", profile="LC", channels=1,
                 channel_layout="mono", sample_rate="48000", time_base="1/48000", start_pts=0,
                 duration_ts=samples, nb_frames=str(packets))
    frames = [dict(stream_index=0, pts=t, duration=1001, width=3840, height=2160,
                   key_frame=int(t % 30030 == 0)) for t in range(0, ticks, 1001)]
    frames.extend(dict(stream_index=1, pts=i * 1024, nb_samples=1024,
                       duration=tail if i == packets - 2 else 1024) for i in range(packets - 1))
    return dict(streams=[video, audio], frames=frames)


class SourceTest(unittest.TestCase):
    def test_arguments(self):
        self.assertEqual(source.LENGTHS, (240, 720, 1440))
        base = source.fixture._arguments()
        for n, duration, *_ in CASES:
            args = source.arguments(n)
            self.assertEqual(args, [arg.replace("duration=4.004", "duration=" + duration)
                                    for arg in base])
            self.assertEqual(sum(arg.endswith(":duration=" + duration) for arg in args), 2)
            self.assertEqual(source.fixture._arguments(), base)

    def test_length_and_directory(self):
        for bad in (None, 0, -240, False, True, 240.0, "720", 239, 241, 480, 960, 1441, [240]):
            for call in (source.arguments, lambda n: source.create(None, n),
                         lambda n: source.reference(None, [], n)):
                with self.subTest(length=bad), self.assertRaisesRegex(ValueError, "frame count"):
                    call(bad)
        for bad in (None, "input.mp4", Path(".local/exp015/tmp12345678"), source.suite.AREA):
            with self.assertRaises(ValueError), source.fixture._new_output(bad):
                self.fail("unexpected output")

    def test_all_tables(self):
        for case in CASES:
            n = case[0]
            meta = table(*case)
            raw = json.dumps(meta).encode("ascii")
            verified = source._verify(source.decode(source._read_probe(io.BytesIO(raw))), n)
            self.assertEqual(verified, dict(video=meta["streams"][0], audio=meta["streams"][1],
                                            keyframes=list(range(0, n, 30))))
            if n == 240:
                self.assertEqual(verified, source.fixture._verify(meta))
            for other in source.LENGTHS:
                if n != other:
                    with self.assertRaises(ValueError):
                        source._verify(meta, other)

    def test_table_shape(self):
        meta = table(*CASES[0])
        rows = meta["frames"]
        streams = meta["streams"]
        for bad in (None, {}, {"streams": streams}, {"frames": rows}, dict(meta, streams=streams[::-1]),
                    dict(meta, streams=streams[:1]), dict(meta, streams=streams + streams[:1]),
                    dict(meta, frames=tuple(rows)), dict(meta, frames=[None] + rows[1:]),
                    dict(meta, frames=rows[1:]), dict(meta, frames=rows[:-1]),
                    dict(meta, frames=[rows[0]] + rows), dict(meta, frames=rows + rows[-1:]),
                    dict(meta, frames=rows[:239] + rows[240:] + rows[-1:]),
                    dict(meta, frames=rows[:240] + [dict(rows[0], pts=240240)] + rows[240:-1])):
            with self.assertRaises(ValueError):
                source._verify(bad, 240)

    def check_fields(self, meta, n, row, changes):
        original = row.copy()
        for name, value in changes:
            with self.subTest(n=n, field=name, value=value), self.assertRaises(ValueError):
                row[name] = value
                source._verify(meta, n)
            row.clear()
            row.update(original)

    def test_tracks(self):
        for case in CASES:
            n, _, samples, packets, _ = case
            meta = table(*case)
            video, audio = meta["streams"]
            self.check_fields(meta, n, video, [
                ("index", False), ("height", 2160.0), ("profile", "Main"), ("start_pts", 1),
                ("time_base", "1/60001"), ("duration_ts", n * 1001 + 1), ("nb_frames", n),
                ("color_transfer", "smpte2084"), ("side_data_list", [{"rotation": 90}]),
            ])
            self.check_fields(meta, n, audio, [
                ("channels", True), ("channel_layout", "stereo"), ("sample_rate", 48000),
                ("time_base", "1/44100"), ("start_pts", False), ("duration_ts", samples - 1),
                ("nb_frames", str(packets - 1)), ("profile", "HE-AAC"),
            ])

    def test_frame_timing(self):
        for case in CASES:
            n, _, _, _, tail = case
            meta = table(*case)
            rows = meta["frames"]
            self.check_fields(meta, n, rows[0], [("stream_index", False), ("pts", False)])
            self.check_fields(meta, n, rows[29], [("key_frame", 1), ("stream_index", 2)])
            self.check_fields(meta, n, rows[30], [("key_frame", 0), ("key_frame", True)])
            self.check_fields(meta, n, rows[n - 1], [
                ("pts", (n - 1) * 1001 - 1), ("duration", 1002), ("width", 3839),
            ])
            self.check_fields(meta, n, rows[n], [
                ("stream_index", True), ("pts", -1024), ("nb_samples", 1023), ("duration", 1023),
            ])
            self.check_fields(meta, n, rows[-1], [
                ("pts", rows[-1]["pts"] + 1), ("nb_samples", tail),
                ("duration", tail - 1), ("duration", tail + 1), ("duration", 1024),
            ])

    def test_probe_ceiling(self):
        # JSON lengths depend on serialization. Exercise fixed byte boundaries
        # on a valid table by appending only insignificant JSON whitespace.
        meta = table(*CASES[1])
        body = json.dumps(meta, separators=(",", ":")).encode("ascii")
        for size in (131072, 131073, 1 << 20):
            raw = body.ljust(size, b" ")
            self.assertEqual(len(raw), size)
            result = source._read_probe(io.BytesIO(raw))
            self.assertEqual(result, raw)
            self.assertEqual(source._verify(source.decode(result), 720), source._verify(meta, 720))
        for bad in (b"", raw + b" ", raw * 2):
            with io.BytesIO(bad) as stream:
                with self.assertRaises(ValueError):
                    source._read_probe(stream)
                self.assertLessEqual(stream.tell(), (1 << 20) + 1)
        for bad in (b'{"n":0,"n":1}', b'{"n":1.0}', b'{"n":NaN}', b'{"n":"\xff"}'):
            with self.assertRaises(ValueError):
                source.decode(source._read_probe(io.BytesIO(bad)))

    def test_reference_input(self):
        with io.BufferedReader(io.BytesIO()) as stream:
            for n in source.LENGTHS:
                for bad in ([], (0,), [True], ["0"], [1.0], [-1], [n], [2, 1], [1, 1], [0] * (n + 1)):
                    with self.assertRaisesRegex(ValueError, "frame list|display order"):
                        source.reference(stream, bad, n)
            self.assertFalse(stream.closed)
        with io.BytesIO() as writable:
            for bad in (stream, writable, None, "input.mp4", Path("input.mp4")):
                with self.assertRaisesRegex(ValueError, "read-only"):
                    source.reference(bad, [0], 240)

    def test_reference_pixels(self):
        first, last = b"a" * 262147, b"b" * 262147
        expected = {0: hashlib.sha256(first).hexdigest(), 1439: hashlib.sha256(last).hexdigest()}
        reader = source.fixture._hash_frames
        self.assertEqual(reader(io.BytesIO(first + last), (0, 1439), len(first)), expected)
        for bad in (b"", first, first + last[:-1], first + last + b"x"):
            with self.assertRaises(ValueError):
                reader(io.BytesIO(bad), (0, 1439), len(first))


if __name__ == "__main__":
    source.require(__debug__ and len(sys.argv) == 1, "complete source tests")
    unittest.main(verbosity=2)
