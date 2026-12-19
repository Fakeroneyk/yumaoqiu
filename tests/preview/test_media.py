"""TEST-017D d04/d05: actual synthetic transcodes and independent RGB controls."""
from contextlib import ExitStack
from fractions import Fraction
import hashlib
import json
from pathlib import Path
import re
import unittest

import rl_files as files
import rl_media as media
from rl_preview.mapping import PreviewMap
from rl_timeline import reader
from test_reader import BASE, ROOT, locked, never, sequential


OUTPUT = None
EVIDENCE = {}
_MANIFEST = "614cf24f83f9a0384efb3bbe0f9663f3b82b054ae9ee11987050581ed1e8eaec"
# Source ordinals [first, stop), exclusive end in raw 1/60000 source ticks.
_WINDOWS = {"a": (17, 137, 137137), "vfr": (0, 105, 300300), "hevc": (60, 180, 180180)}
_FRAME_BYTES = 320 * 180 * 3


def _digest(stream):
    stream.seek(0)
    return hashlib.file_digest(stream, "sha256").hexdigest()


def _fixtures(stack):
    # OUTPUT's pinned ancestor chain includes .local. Keep the actual fixture
    # directory pinned too, and parse exactly the bytes that passed the hash.
    stack.enter_context(files.pin(BASE))
    for folder in sorted(BASE.iterdir()):
        if not re.fullmatch(r"EXP-011-[a-z0-9_]{8}", folder.name):
            continue
        with files.pin(folder):
            try:
                data = files.read(folder / "verified.json", 65536)
            except FileNotFoundError:
                continue
            if hashlib.sha256(data).hexdigest() == _MANIFEST:
                stack.enter_context(files.pin(folder))
                return folder, json.loads(data)["cases"]
    raise ValueError("missing verified synthetic fixtures")


def _encode(source, target, start, end):
    # Keep the original input PTS in the log. The MP4 track uses twice the
    # encoder tick rate so comparing raw output timestamps would be wrong.
    args = ["-xerror", "-nostdin", "-nostats", "-n", "-copyts", "-noautorotate",
            "-err_detect", "explode", *media._INPUT, "-map", "0:V:0",
            "-map_metadata", "-1", "-map_metadata:s", "-1", "-map_chapters", "-1",
            "-an", "-sn", "-dn", "-vf",
            f"trim=start_pts={start}:end_pts={end},setpts=PTS-STARTPTS,format=yuv420p",
            "-c:v", "libx264", "-preset", "veryfast", "-threads:v", "1", "-g", "30", "-bf", "0",
            "-enc_time_base:v", "1/60000", "-fps_mode:v", "passthrough",
            "-movie_timescale", "240000", "-video_track_timescale", "120000",
            "-movflags", "+faststart", "-stats_enc_pre:v", "pipe:1",
            "-stats_enc_pre_fmt:v", "{n} {pts} {ptsi} {tb} {tbi}"]
    stats = media._run("ffmpeg.exe", [*args, str(target)], source, lambda out: out.read(32769), never)
    if not 0 < len(stats) <= 32768:
        raise ValueError("encoder record size")
    with target.with_suffix(".stats").open("xb") as log:
        log.write(stats)
    return stats, [*args, target.name]


def _streams(stream):
    args = ["-show_entries", "stream=index,codec_type,codec_name,pix_fmt,time_base,width,height,"
            "nb_frames,start_pts,duration_ts:stream_disposition=attached_pic", "-of", "json",
            *media._INPUT]
    data = media._run("ffprobe.exe", args, stream, lambda out: out.read(16385), never)
    if len(data) > 16384:
        raise ValueError("preview metadata size")
    return json.loads(data)["streams"]


class TestPreviewMedia(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        EVIDENCE.clear()
        if not isinstance(OUTPUT, Path) or not OUTPUT.is_relative_to(ROOT / ".local") or ".." in OUTPUT.parts:
            raise ValueError("missing private output")
        stack = cls.enterClassContext(ExitStack())
        files.require_local(OUTPUT)
        for directory in (*reversed(OUTPUT.parents), OUTPUT):
            if directory != Path(OUTPUT.anchor):
                stack.enter_context(files.pin(directory))
        base, rows = _fixtures(stack)
        cls.cases = {}
        for name, (first, stop, end) in _WINDOWS.items():
            row = rows[name]
            source = stack.enter_context(locked(base / row["path"]))
            if _digest(source) != row["sha256"]:
                raise ValueError("synthetic source changed")
            target = OUTPUT / (name + ".mp4")
            stats, command = _encode(source, target, row["pts"][first], end)
            preview = stack.enter_context(locked(target))
            expected = _digest(preview)
            cls.cases[name] = source, preview, row, expected, stats
            EVIDENCE[name] = dict(source=row["sha256"], preview=expected, first=first, last=stop - 1,
                                  stats_sha256=hashlib.sha256(stats).hexdigest(), encode_args=command)

    @classmethod
    def tearDownClass(cls):
        for source, preview, row, expected, _ in cls.cases.values():
            if _digest(source) != row["sha256"] or _digest(preview) != expected:
                raise ValueError("synthetic media changed")

    def test_d04_transcode_and_verify_every_frame(self):
        for name, (first, stop, end) in _WINDOWS.items():
            with self.subTest(name=name):
                source, preview, row, expected, stats = self.cases[name]
                pts = row["pts"]
                start = pts[first]
                extent = end - start
                self.assertEqual(_streams(preview), [
                    dict(index=0, codec_type="video", codec_name="h264", pix_fmt="yuv420p",
                         width=320, height=180, start_pts=0, time_base="1/120000",
                         duration_ts=extent * 2, nb_frames=str(stop - first),
                         disposition=dict(attached_pic=0))])
                with (reader.open_video(source, row["sha256"], never) as original,
                      reader.open_video(preview, expected, never) as encoded):
                    src, dst = original.index, encoded.index
                    self.assertEqual(src.time_base, Fraction(1, 60000))
                    self.assertEqual(dst.time_base, Fraction(1, 120000))
                    self.assertEqual([src.key_at(i).pts for i in range(len(src))], pts)
                    boundary = pts[stop] if stop < len(pts) else pts[0] + src.duration / src.time_base
                    self.assertEqual(boundary, end)
                    self.assertEqual(dst.duration, Fraction(extent, 60000))
                    self.assertEqual(len(dst), stop - first)
                    self.assertEqual(stats.splitlines(), [
                        f"{i} {tick - start} {tick} 1/60000 1/60000".encode("ascii")
                        for i, tick in enumerate(pts[first:stop])])
                    args = (src, dst, src.key_at(first), src.key_at(stop - 1))
                    mapping = PreviewMap(*args, expected, stats)
                    self.assertEqual(len(mapping), stop - first)
                    for i, tick in enumerate(pts[first:stop]):
                        key, shown = src.key_at(first + i), dst.key_at(i)
                        self.assertEqual(shown.pts, 2 * (tick - start))
                        self.assertEqual(mapping.to_source(shown), key)
                        self.assertEqual(mapping.to_preview(key), shown)
                        self.assertEqual(mapping.at(Fraction(tick - start, 60000)), key)
                    self.assertEqual(mapping.at(dst.duration), src.key_at(stop - 1))
                    EVIDENCE[name].update(frames=len(mapping), source_tb=str(src.time_base),
                                          preview_tb=str(dst.time_base), duration=str(dst.duration))

    def test_d05_seek_both_sides_and_reject_wrong_binding(self):
        for name, (first, stop, _) in _WINDOWS.items():
            with self.subTest(name=name):
                source, preview, row, expected, stats = self.cases[name]
                offsets = [0, (stop - first) // 2, stop - first - 1]
                checked = [first + n for n in offsets]
                src_rgb = sequential(source, checked, _FRAME_BYTES)
                dst_rgb = sequential(preview, offsets, _FRAME_BYTES)
                with (reader.open_video(source, row["sha256"], never) as original,
                      reader.open_video(preview, expected, never) as encoded):
                    src, dst = original.index, encoded.index
                    args = (src, dst, src.key_at(first), src.key_at(stop - 1))
                    mapping = PreviewMap(*args, expected, stats)
                    for i, n in reversed(list(zip(checked, offsets))):
                        shown = dst.key_at(n)
                        source_key = mapping.to_source(shown)
                        frame, picture = original.read(source_key), encoded.read(shown)
                        self.assertEqual((frame.key, picture.key), (src.key_at(i), shown))
                        self.assertTrue(frame.rgb24 == src_rgb[i], ("source", i))
                        self.assertTrue(picture.rgb24 == dst_rgb[n], ("preview", n))
                    other = self.cases["hevc" if name == "a" else "a"][3]
                    self.assertNotEqual(other, expected)
                    with self.assertRaises(ValueError):
                        PreviewMap(*args, other, stats)
                    # Preserve valid syntax and order, shift one source PTS by a single tick.
                    tick = row["pts"][checked[1]]
                    bad = stats.replace(f" {tick} 1/60000 ".encode(), f" {tick + 1} 1/60000 ".encode(), 1)
                    self.assertNotEqual(bad, stats)
                    with self.assertRaises(ValueError):
                        PreviewMap(*args, expected, bad)
                    EVIDENCE[name].update(
                        checked=checked, rejected=2,
                        source_rgb_sha256=hashlib.sha256(b"".join(src_rgb.values())).hexdigest(),
                        preview_rgb_sha256=hashlib.sha256(b"".join(dst_rgb.values())).hexdigest())
