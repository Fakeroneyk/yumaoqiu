"""EXP-022 f1. Exercise the synthetic specification without running media tools."""
from contextlib import nullcontext
import hashlib
import io
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from experiments.exp022 import source


CASES = {
    "closed": ("hevc", 30, 0, False),
    "open": ("hevc", 90, 0, True),
    "offset": ("h264", 240, 75000, True),
    "variable": ("h264", 30, 0, False),
}


def table(case):
    """Independent display clock. Assign byte offsets in coded order."""
    codec, gop, start, reordered = CASES[case]
    video = dict(index=0, codec_type="video", codec_name=codec, width=320, height=180,
                 profile="Main 10" if codec == "hevc" else "High",
                 pix_fmt="yuv420p10le" if codec == "hevc" else "yuv420p",
                 sample_aspect_ratio="1:1", time_base="1/60000", has_b_frames=int(reordered),
                 start_pts=start, duration_ts=1441440, nb_frames="1440")
    pts, frames = start, []
    for n in range(1440):
        duration = (1251, 751, 1001, 1001)[n % 4] if case == "variable" else 1001
        key = n % gop == 0
        kind = "I" if key else "P"
        pos = n
        # Swap the coding order of a B/P pair within every group.
        if reordered and n % gop in (1, 2):
            if n % gop == 1:
                kind, pos = "B", n + 1
            else:
                pos = n - 1
        if case == "open":
            if key and n:
                pos = n - 1
            if (n + 1) % gop == 0 and n < 1439:
                kind, pos = "B", n + 1
        frames.append(dict(stream_index=0, width=320, height=180, pts=pts, duration=duration,
                           key_frame=int(key), pict_type=kind, pkt_pos=str(48 + pos * 64)))
        pts += duration
    return dict(streams=[video], frames=frames)


class SyntheticTest(unittest.TestCase):
    def test_generator(self):
        self.assertEqual(source.CASES, tuple(CASES))
        for case, (codec, gop, _, reordered) in CASES.items():
            args = source.arguments(case)
            self.assertEqual(args.count("-i"), 1)
            self.assertEqual(args[args.index("-i") + 1],
                             "testsrc2=size=320x180:rate=60000/1001:duration=24.024")
            for flag, value in (("-g", str(gop)), ("-bf", "2" if reordered else "0"),
                                ("-c:v", "libx265" if codec == "hevc" else "libx264"),
                                ("-video_track_timescale", "60000"), ("-enc_time_base:v", "1/60000"),
                                ("-fps_mode:v", "passthrough"), ("-frames:v", "1440")):
                self.assertEqual(args.count(flag), 1)
                self.assertEqual(args[args.index(flag) + 1], value)
            self.assertIn("-an", args)
            self.assertIn("open-gop=" + str(int(case == "open")), " ".join(args))
            self.assertEqual(args[-7:], ["-fs", str(128 << 20), "-f", "mp4", "-fd", "1", "fd:"])
            self.assertEqual(args, source.arguments(case))

    def test_no_custom_input(self):
        for name in ("", "variable ", "other", "OPEN", None, False, [], Path("."), b"closed"):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "case"):
                source.create(None, name)
            with self.assertRaisesRegex(ValueError, "case"):
                source.arguments(name)
        for f in (None, "input.mp4", Path(".local/exp015/tmp12345678"), source.fixture._AREA):
            with self.assertRaises(ValueError), source.fixture._new_output(f):
                self.fail("unexpected workspace")

    def test_all_tables(self):
        for key, (_, gop, start, _) in CASES.items():
            meta = table(key)
            raw = json.dumps(meta, separators=(",", ":")).encode("ascii")
            data = source._verify(source.decode(source._read_probe(io.BytesIO(raw))), key)
            self.assertEqual(data["video"], meta["streams"][0])
            self.assertEqual(data["pts"], [r["pts"] for r in meta["frames"]])
            self.assertEqual(data["keys"], list(range(0, 1440, gop)))
            self.assertEqual(data["tail"], 1001)
            self.assertEqual(data["pts"][-1] + data["tail"] - start, 1441440)
            self.assertEqual(data["b_frames"], sum(r["pict_type"] == "B" for r in meta["frames"]))
            for other in CASES:
                if other != key:
                    with self.assertRaises(ValueError):
                        source._verify(meta, other)

    def test_missing_or_extra(self):
        meta = table("closed")
        rows = meta["frames"]
        for bad in (None, {}, [], dict(meta, streams=meta["streams"] + [dict(codec_type="audio")]),
                    dict(meta, frames=tuple(rows)), dict(meta, frames=rows[:-1]),
                    dict(meta, frames=rows + rows[-1:]), dict(meta, frames=[None] + rows[1:]),
                    dict(meta, frames=rows[:29] + rows[30:31] + rows[30:])):
            with self.assertRaises(ValueError):
                source._verify(bad, "closed")

    def test_bad_video(self):
        for case in CASES:
            meta = table(case)
            video = meta["streams"][0]
            for field, val in (("index", False), ("width", 320.0), ("time_base", "1/60001"),
                               ("nb_frames", 1440), ("duration_ts", 1441439), ("start_pts", 1),
                               ("color_transfer", "smpte2084"), ("has_b_frames", True),
                               ("sample_aspect_ratio", "1:2"), ("side_data_list", [{"rotation": -90}])):
                with self.subTest(case=case, field=field), self.assertRaises(ValueError):
                    source._verify(dict(meta, streams=[{**video, field: val}]), case)

    def test_misaligned(self):
        for case in CASES:
            meta = table(case)
            rows = meta["frames"]
            for n, field, val in ((0, "stream_index", False), (0, "key_frame", True),
                                  (0, "key_frame", 0), (0, "pict_type", "P"), (9, "key_frame", 1),
                                  (9, "pts", rows[9]["pts"] + 1), (9, "pts", rows[8]["pts"]),
                                  (9, "height", 182), (9, "duration", rows[9]["duration"] - 1),
                                  (9, "pkt_pos", rows[42]["pkt_pos"]), (9, "pkt_pos", "N/A"),
                                  (9, "pkt_pos", "-1"), (1439, "duration", 1000)):
                old = rows[n]
                rows[n] = {**old, field: val}
                with self.subTest(case=case, field=field, value=val), self.assertRaises(ValueError):
                    source._verify(meta, case)
                rows[n] = old
        regular = table("variable")
        for n, row in enumerate(regular["frames"]):
            row.update(pts=n * 1001, duration=1001)
        with self.assertRaises(ValueError):
            source._verify(regular, "variable")

    def test_picture_order(self):
        for case in ("open", "offset"):
            meta = table(case)
            for row in meta["frames"]:
                if row["pict_type"] == "B":
                    row["pict_type"] = "P"
            with self.assertRaises(ValueError):
                source._verify(meta, case)
            meta = table(case)
            n = CASES[case][1]
            last, key = meta["frames"][n - 1:n + 1]
            last["pkt_pos"], key["pkt_pos"] = key["pkt_pos"], last["pkt_pos"]
            with self.assertRaises(ValueError):
                source._verify(meta, case)
        meta = table("variable")
        meta["frames"][3]["pict_type"] = "B"
        with self.assertRaises(ValueError):
            source._verify(meta, "variable")

    def test_bound(self):
        raw = b" " * (1 << 20)
        self.assertEqual(source._read_probe(io.BytesIO(raw)), raw)
        for bad in (b"", raw + b" ", raw * 2):
            with io.BytesIO(bad) as stream, self.assertRaises(ValueError):
                source._read_probe(stream)
        for bad in (b'{"n":0,"n":1}', b'{"n":0.5}', b'{"n":NaN}', b'{"n":"\xff"}'):
            with self.assertRaises(ValueError):
                source.decode(source._read_probe(io.BytesIO(bad)))

    def test_tool_and_probe_contract(self):
        media = source.h.media
        for name, value in (("_SHA", {}), ("_BIN", Path("media"))):
            with (patch.object(media, name, value), patch.object(source.fixture, "_new_output") as create,
                  self.assertRaisesRegex(ValueError, "configuration")):
                source.create(None, "open")
            create.assert_not_called()
        meta = table("offset")
        raw = json.dumps(meta).encode("ascii")
        contents = io.BytesIO(b"x" * 131072)
        with patch.object(media, "_run", return_value=raw) as probe:
            details = source._inspect(contents, "offset")
            name, args, stream, parse, _ = probe.call_args.args
            self.assertIs(stream, contents)
            self.assertIs(parse, source._read_probe)
            self.assertEqual(name, "ffprobe.exe")
            self.assertEqual(args[-len(media._INPUT):], media._INPUT)
            self.assertIn("pkt_pos", args[args.index("-show_entries") + 1])
            self.assertEqual(details["probe_sha256"], hashlib.sha256(raw).hexdigest())
            # A valid decimal packet position at EOF cannot refer to a picture.
            meta["frames"][0]["pkt_pos"] = "131072"
            probe.return_value = json.dumps(meta).encode("ascii")
            with self.assertRaisesRegex(ValueError, "packet position"):
                source._inspect(contents, "offset")
        contents.close()

    def test_output_guards(self):
        # Never launch a tool or create a directory. Exercise the hand-off and
        # rejection checks around borrowed handles separately from codec tests.
        payload = b"x" * 131072
        digest = hashlib.sha256(payload).hexdigest()
        for mode in ("ok", "oversize", "empty", "stderr", "error", "changed"):
            out = io.BytesIO(payload)
            child = SimpleNamespace(returncode=int(mode == "error"), stderr=b"!" if mode == "stderr" else b"")
            if mode == "empty":
                out.truncate(0)
            if mode == "oversize":
                out.seek = lambda *_: (128 << 20) + 1
            with (patch.object(source.fixture, "_tools") as check,
                  patch.object(source.fixture, "_new_output", return_value=nullcontext(out)),
                  patch.object(source.h.media, "_tool", return_value=nullcontext("unused")),
                  patch.object(source.subprocess, "run", return_value=child) as encode,
                  patch.object(source.h, "readonly", return_value=nullcontext(out)),
                  patch.object(source, "_inspect", return_value={}) as inspect,
                  patch.object(source.h, "digest", side_effect=[digest, "" if mode == "changed" else digest])):
                if mode == "ok":
                    result = source.create(None, "closed")
                    self.assertEqual((result["bytes"], result["sha256"]), (len(payload), digest))
                else:
                    with self.subTest(mode=mode), self.assertRaises(ValueError):
                        source.create(None, "closed")
                check.assert_called_once()
                self.assertEqual(inspect.call_count, int(mode in ("ok", "changed")))
                self.assertIs(encode.call_args.kwargs["stdout"], out)
            out.close()


if __name__ == "__main__":
    source.require(__debug__ and len(sys.argv) == 1, "complete synthetic tests")
    unittest.main(verbosity=2)
