"""TEST-017L l03. Replay bounded in-memory responses. No files or media tools."""
from fractions import Fraction
from io import BytesIO
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests/session"))
import test_media
from experiments.exp017 import union
from rl_audio.window import Track
from rl_clip import preview, sound


media = test_media.media
KEY = "a" * 64
REJECTED = {}


def encode(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()


def packet(*rows, **changes):
    doc = dict(programs=[], stream_groups=[], streams=list(rows))
    doc.update(changes)
    return encode(doc)


def index(stream=0, scale=60000):
    return SimpleNamespace(stream=stream, time_base=Fraction(1, scale))


def image(i=0):
    return dict(index=i, codec_type="video", codec_name="h264", width=320, height=180,
                sample_aspect_ratio="1:1", pix_fmt="yuv420p", color_transfer="bt709",
                color_primaries="bt709", color_space="bt709", disposition=dict(attached_pic=0))


def video(i=0, scale=60000):
    return dict(image(i), profile="High", time_base=f"1/{scale}", start_pts=0,
                duration_ts=scale, nb_frames="30")


def info(i=1, rate=48000, channels=2):
    return dict(index=i, codec_type="audio", codec_name="aac", profile="LC",
                sample_rate=str(rate), time_base=f"1/{rate}", start_pts=0, duration_ts=1025,
                nb_frames="3", channels=channels, channel_layout="mono" if channels == 1 else "stereo")


def audio(i=1, rate=48000, channels=2):
    return dict(info(i, rate, channels), disposition=dict(attached_pic=0))


def audio_image(i=1):
    return dict(index=i, codec_type="audio", codec_name="aac", disposition=dict(attached_pic=0))


class Pure(unittest.TestCase):
    def reject(self, name, raw, *, main=None, key=KEY, output=False):
        # Track the first rejecting step without requiring one particular implementation.
        with self.subTest(case=name):
            stage = "split"
            with self.assertRaises(media.IngestError) as caught:
                pair = union.split(raw)
                stage = "validate"
                union.validate(pair, index() if main is None else main, key, output=output)
            self.assertEqual((caught.exception.code, caught.exception.hint), ("INVALID", "format"))
            REJECTED[name] = stage

    def test_single_query_keeps_both_field_sets_and_locked_input(self):
        self.assertEqual(union.ARGS[:1], ["-show_entries"])
        self.assertEqual(union.ARGS[2:], ["-of", "json", *media._INPUT])
        images, *extra = preview._STREAMS[1].split(":")
        fields, *actual = union.ARGS[1].split(":")
        self.assertEqual(actual, extra)
        self.assertTrue(fields.startswith("stream="))
        expected = set(images.removeprefix("stream=").split(","))
        expected.update(sound._INFO[3].removeprefix("stream=").split(","))
        self.assertCountEqual(fields.removeprefix("stream=").split(","), expected)

    def test_exact_legacy_fields_and_track_order(self):
        for first, rate, channels in ((0, 48000, 2), (1, 44100, 1)):
            with self.subTest(video=first):
                a = 1 - first
                rows = [video(first), audio(a, rate, channels)]
                images = [image(first), audio_image(a)]
                pair = union.split(packet(*(rows[::-1] if first else rows)))
                want = packet(*(images[::-1] if first else images)), packet(info(a, rate, channels))
                # Dict equality alone can equate false and zero.
                self.assertEqual(tuple(encode(json.loads(p)) for p in pair), want)
                self.assertEqual(union.validate(pair, index(first), KEY),
                                 ((320, 180), Track(KEY, a, rate, channels, 0, 1025)))

    def test_cover_preserves_side_data_and_stream_limit(self):
        cover = dict(index=0, codec_type="video", codec_name="mjpeg", disposition=dict(attached_pic=1),
                     side_data_list=[dict(side_data_type="Display Matrix", rotation=-90)])
        data = [dict(index=i, codec_type="data", disposition=dict(attached_pic=0)) for i in range(2, 33)]
        pair = union.split(packet(cover, video(1), *data[:-1]))
        self.assertEqual(encode(json.loads(pair[0])), packet(cover, image(1), *data[:-1]))
        self.assertEqual(encode(json.loads(pair[1])), packet())
        self.assertEqual(union.validate(pair, index(1), KEY), ((320, 180), None))
        self.reject("33-streams", packet(cover, video(1), *data), main=index(1))

    def test_output_profile(self):
        main = index(scale=120000)
        row = video(scale=120000)
        high = dict(video(), codec_name="hevc", pix_fmt="yuv420p10le", profile="Main 10")
        self.assertEqual(union.validate(union.split(packet(high)), index(), KEY), ((320, 180), None))
        for sound_rows in ([], [audio()]):
            pair = union.split(packet(row, *sound_rows))
            track = Track(KEY, 1, 48000, 2, 0, 1025) if sound_rows else None
            self.assertEqual(union.validate(pair, main, KEY, output=True), ((320, 180), track))
        self.reject("output-timescale", packet(row), output=True)
        self.reject("output-order", packet(audio(0), video(1, 120000)), main=index(1, 120000), output=True)
        for field, value in (("codec_name", "hevc"), ("pix_fmt", "yuv420p10le")):
            self.reject("output-" + field, packet(dict(row, **{field: value})), main=main, output=True)

    def test_wire_and_structure(self):
        raw = packet(video(), audio())
        exact = raw.ljust(65536)
        self.assertEqual(union.split(exact), union.split(raw))
        for name, value in (
            ("overflow", exact + b" "), ("raw-type", bytearray(raw)), ("empty", b""),
            ("duplicate", raw.replace(b'"index":0', b'"index":0,"index":0', 1)),
            ("encoding", raw + b"\xff"), ("truncated", raw[:-1]), ("zero-streams", packet()),
            ("programs", packet(video(), programs=[{}])), ("groups", packet(video(), stream_groups=[{}])),
            ("top-key", packet(video(), extra=[])), ("top-missing", encode(dict(programs=[], streams=[video()]))),
            ("stream-type", packet(streams={})), ("row-type", packet(None)),
            ("two-videos", packet(video(), video(1))), ("no-video", packet(audio(0))),
            ("two-audios", packet(video(), audio(), audio(2))),
        ):
            self.reject(name, value)
        self.reject("source-index", raw, main=index(1))
        self.reject("source-timescale", raw, main=index(scale=120000))
        self.reject("key", raw, key="A" * 64)

    def test_video_fields(self):
        for field, value in (
            ("index", False), ("index", 1), ("codec_type", "unknown"), ("codec_name", "vp9"),
            ("disposition", {}), ("disposition", dict(attached_pic=0, other=0)),
            ("disposition", dict(attached_pic=False)), ("disposition", dict(attached_pic=2)),
            ("disposition", dict(attached_pic=1)), ("width", True), ("width", 320.0),
            ("width", 8193), ("height", 0), ("pix_fmt", "yuv444p"), ("sample_aspect_ratio", "4:3"),
            ("color_transfer", "smpte2084"), ("color_primaries", "bt2020"), ("color_space", "bt2020nc"),
            ("side_data_list", [dict(side_data_type="Display Matrix", rotation=90)]),
            ("channels", 2), ("unexpected", "metadata"),
        ):
            self.reject(f"video-{field}-{value}", packet(dict(video(), **{field: value}), audio()))
        for field in ("index", "codec_type", "codec_name", "disposition", "width", "height",
                      "pix_fmt", "sample_aspect_ratio"):
            row = video()
            del row[field]
            self.reject("video-missing-" + field, packet(row, audio()))

    def test_audio_fields(self):
        # Use valid mono as a control. True compares equal to 1 in plain dicts.
        mono = audio(channels=1)
        self.assertEqual(union.validate(union.split(packet(video(), mono)), index(), KEY)[1],
                         Track(KEY, 1, 48000, 1, 0, 1025))
        self.reject("mono-bool-channel", packet(video(), dict(mono, channels=True)))
        for field, value in (
            ("index", True), ("index", 0), ("codec_type", "data"), ("codec_name", "mp3"),
            ("disposition", dict(attached_pic=1)), ("profile", "HE-AAC"),
            ("sample_rate", "32000"), ("sample_rate", 48000), ("time_base", "1/44100"),
            ("channels", 3), ("channels", 1), ("channel_layout", "mono"),
            ("duration_ts", 0), ("duration_ts", 1024), ("duration_ts", 1 << 63),
            ("nb_frames", "2"), ("nb_frames", 3), ("start_pts", False), ("start_pts", 1024),
            ("side_data_list", []), ("width", 320), ("extra", 0),
        ):
            self.reject(f"audio-{field}-{value!r}", packet(video(), dict(audio(), **{field: value})))
        for field in audio():
            row = audio()
            del row[field]
            self.reject("audio-missing-" + field, packet(video(), row))

    def test_bounded_read_and_cancellation(self):
        source = object()
        calls = []
        raw = packet(video()).ljust(65536)

        def cancelled():
            return stop and bool(calls)

        def run(name, args, stream, parse, check):
            self.assertEqual((name, args, stream, check), ("ffprobe.exe", union.ARGS, source, cancelled))
            calls.append(name)
            return parse(pipe)

        stop = False
        with self.assertRaises(media.IngestError) as caught:
            union.acquire(run, source, lambda: True)
        self.assertEqual((caught.exception.code, caught.exception.hint), ("DENIED", "cancelled"))
        self.assertEqual(calls, [])
        pipe = BytesIO(raw)
        self.assertEqual(union.acquire(run, source, cancelled), union.split(raw))
        self.assertEqual(calls, ["ffprobe.exe"])
        for stop, suffix, error in ((False, b"  ", ("INVALID", "format")), (True, b"", ("DENIED", "cancelled"))):
            calls.clear()
            pipe = BytesIO(raw + suffix)
            with self.subTest(stop=stop):
                with self.assertRaises(media.IngestError) as caught:
                    union.acquire(run, source, cancelled)
                self.assertEqual((caught.exception.code, caught.exception.hint), error)
                self.assertEqual(calls, ["ffprobe.exe"])
                self.assertEqual(pipe.tell(), 65536 if stop else 65537)

    def test_first_tool_error_survives(self):
        for code, hint in (("UNAVAILABLE", "tool"), ("UNAVAILABLE", "timeout"), ("CONFLICT", "changed")):
            calls = []
            error = media.IngestError(code, hint)

            def fail(*args):
                calls.append(args[0])
                raise error

            with self.subTest(hint=hint):
                with self.assertRaises(media.IngestError) as caught:
                    union.acquire(fail, object(), lambda: bool(calls))
                self.assertIs(caught.exception, error)
                self.assertEqual(calls, ["ffprobe.exe"])


if __name__ == "__main__":
    result = unittest.main(verbosity=2, exit=False).result
    print(json.dumps(REJECTED, sort_keys=True))
    sys.exit(0 if result.wasSuccessful() else 1)
