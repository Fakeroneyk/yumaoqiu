"""Counterexamples for the reordered source clock, with no codec required."""
import copy
from fractions import Fraction
import unittest

from campaign import clocks
from rl_timeline.index import Timeline


def probe(mode):
    long = mode != "intra"
    pos = 48
    events = []
    frames = {}
    order = (0, 3, 1, 2, 6, 4, 5, 9, 7, 8, 12, 10, 11, 15, 13, 14)
    decoding = [*order, *(16+i for i in order), 32, 35, 33, 34, 38, 36, 37, 40, 39] if long else range(41)
    pts = [9000+5000*i+1000*(i%2) for i in range(41)]
    if mode != "tail":
        pts[37], pts[39] = 194000, 204000
    dts = [3000]+pts[:-1] if long else pts
    for j, i in enumerate(decoding):
        anchor = not long or i % 16 == 0
        pair = dict(stream_index=0, pts=pts[i], duration=dts[j+1]-dts[j] if j < 40 else 5000)
        events.append(dict(type="packet", dts=dts[j], pos=str(pos), size="300",
                           flags="K__" if anchor else "___", **pair))
        frames[i] = dict(type="frame", key_frame=int(anchor), pkt_pos=str(pos), pkt_size="300",
                         pict_type="I" if anchor else "P" if j < i else "B", **pair)
        pos += 300
    stream = dict(codec_type="video", codec_name="h264", index=0, width=320, height=180,
                  pix_fmt="yuv420p", has_b_frames=int(long), start_pts=9000, duration_ts=205000,
                  time_base="1/60000", nb_frames="41")
    return dict(streams=[stream], stream_groups=[], programs=[],
                packets_and_frames=events+[frames[i] for i in range(41)])


def index(mode, anchors=None):
    frames = probe(mode)["packets_and_frames"][41:]
    rows = [(r["pts"], bool(r["key_frame"]) if anchors is None else i in anchors, r["duration"])
            for i, r in enumerate(frames)]
    return Timeline("a"*64, 0, Fraction(1, 60000), rows)


class Reordering(unittest.TestCase):
    def test_display_does_not_follow_dts(self):
        result = clocks.table("gop", probe("gop"), 13000)
        self.assertEqual(result["order"][:4], [0, 3, 1, 2])
        self.assertEqual(result["transport"][3], 6000)
        self.assertEqual(result["display"][3], 4000)
        self.assertEqual(result["stop"], 214000)
        self.assertTrue(result["eligible"])
        self.assertEqual(result["anchors"], [0, 16, 32])

    def test_intra(self):
        result = clocks.table("intra", probe("intra"), 13000)
        self.assertEqual(result["order"], list(range(41)))
        self.assertEqual(result["display"], result["transport"])

    def test_tail_conflict_excluded(self):
        result = clocks.table("tail", probe("tail"), 13000)
        self.assertFalse(result["eligible"])
        self.assertEqual(result["stop"], 215000)
        self.assertEqual(result["display"][-1], 6000)
        self.assertRaises(ValueError, clocks.table, "gop", probe("tail"), 13000)
        self.assertRaises(ValueError, clocks.table, "tail", probe("gop"), 13000)

    def test_reject_bad_frame_or_packet(self):
        for pos, key, value in ((0, "stream_index", False), (1, "dts", 3000), (1, "pts", 15000),
                                (1, "duration", 4000), (1, "flags", "K__"), (1, "size", "00"),
                                (1, "pos", "48"), (41, "key_frame", True), (42, "pkt_size", "2"),
                                (43, "pkt_pos", "348"), (43, "pts", 19000.0), (43, "duration", 0),
                                (43, "pict_type", "P"), (44, "key_frame", 1), (81, "duration", 4000)):
            sample = probe("gop")
            sample["packets_and_frames"][pos][key] = value
            with self.subTest(pos=pos, key=key):
                self.assertRaises(ValueError, clocks.table, "gop", sample, 13000)

    def test_reject_tracks(self):
        for key, value in (("codec_type", "audio"), ("has_b_frames", True), ("start_pts", 0),
                           ("duration_ts", 206000), ("width", 319), ("time_base", "1/1000")):
            sample = probe("gop")
            sample["streams"][0][key] = value
            self.assertRaises(ValueError, clocks.table, "gop", sample, 13000)
        sample = probe("gop")
        sample["streams"] *= 2
        self.assertRaises(ValueError, clocks.table, "gop", sample, 13000)

    def test_truncated_extra_and_swapped(self):
        sample = probe("gop")
        self.assertRaises(ValueError, clocks.table, "gop", sample, 12000)
        for i in (1, 42):
            for mode in ("drop", "append", "swap"):
                data = copy.deepcopy(sample)
                rows = data["packets_and_frames"]
                if mode == "drop":
                    rows.pop(i)
                elif mode == "append":
                    rows.append(rows[i])
                else:
                    rows[i], rows[i+1] = rows[i+1], rows[i]
                self.assertRaises(ValueError, clocks.table, "gop", data, 13000)

    def test_earlier_key_and_endpoint(self):
        for mode in ("intra", "gop", "tail"):
            result = clocks.table(mode, probe(mode), 13000)
            keys = clocks.check_index(result, index(mode), "a"*64)
            self.assertEqual(keys[-1], 40 if mode == "intra" else 32)

    def test_wrong_anchor_or_fingerprint(self):
        result = clocks.table("gop", probe("gop"), 13000)
        for wrong in (index("intra"), index("tail"), index("gop", {0, 15, 32})):
            self.assertRaises(ValueError, clocks.check_index, result, wrong, "a"*64)
        self.assertRaises(ValueError, clocks.check_index, result, index("gop"), "b"*64)
