"""Negative controls for the native element track and the independent level monitor."""
import base64
import copy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import markers
from sound_check import samples, levels, playback, frame_link, monitor_phases, track_clock


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        rate = 48000
        self.src = markers.signal(rate, 2)
        self.rows = []
        for i in range(60):
            start = 4800 + 480*i
            data = base64.b64encode(self.src[start*4:(start+480)*4]).decode()
            self.rows.append([i, 1000+i*10, i*.01, rate, 480, 2, "f32-planar", data])
        self.quiet = [[i, 1000+i*40, i*2048/rate, rate, 2048, 0, 0] for i in range(16)]

    def test_channels_and_real_time(self):
        pcm = samples(self.rows, 48000)
        self.assertEqual(pcm, self.src[4800*4:33600*4])
        self.assertTrue(markers.passed(playback(self.rows, self.src, 48000, 4800)))
        for index, value in ((0, 5), (1, 0), (2, 0), (3, 44100), (4, 481), (5, 1), (6, "s16"), (7, "")):
            with self.subTest(index=index), self.assertRaises(ValueError):
                bad = copy.deepcopy(self.rows)
                bad[12][index] = value
                samples(bad, 48000)

    def test_playback_clock_and_replay(self):
        for key in (1, 2):
            bad = copy.deepcopy(self.rows)
            for row in bad:
                row[key] = 3
            with self.assertRaises(ValueError):
                samples(bad, 48000)
        for i in (0, 27, 59):
            bad = copy.deepcopy(self.rows)
            bad[i][-1] = bad[1][-1]
            with self.assertRaises(ValueError):
                playback(bad, self.src, 48000, 4800)

    def test_repartition_preserving_total(self):
        for sizes in ((240,720), (1024,3072)):
            bad = copy.deepcopy(self.rows)
            for i, n in enumerate(sizes):
                bad[i][4] = n
                bad[i][7] = base64.b64encode(bytes(n*4)).decode()
            with self.assertRaises(ValueError):
                samples(bad, 48000)

    def test_polarity_and_midstream_loss(self):
        import numpy as np
        for mode in ("inversion", "gap", "silent", "shift"):
            bad = copy.deepcopy(self.rows)
            for row in bad:
                x = np.frombuffer(base64.b64decode(row[7]), dtype="<i2").reshape(-1,2).copy()
                if mode == "inversion":
                    x[:,0] *= -1
                elif mode == "silent":
                    x.fill(0)
                elif mode == "gap" and row[0] == 25:
                    x[128:256] = 0
                row[7] = base64.b64encode(x.tobytes()).decode()
            with self.subTest(mode=mode), self.assertRaises(ValueError):
                playback(bad, self.src, 48000, 12000 if mode == "shift" else 4800)

    def test_quiet_requires_continued_clock(self):
        self.assertGreaterEqual(levels(self.quiet, 48000, True)["ms"], 500)
        for key, value in ((0,1), (1,0), (2,0), (3,44100), (4,1024), (5,.0001), (6,float("nan"))):
            bad = copy.deepcopy(self.quiet)
            bad[7][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                levels(bad, 48000, True)
        with self.assertRaises(ValueError):
            levels(self.quiet[:11], 48000, True)
        with self.assertRaises(ValueError):
            levels(self.quiet, 48000, False)
        self.quiet[5][4], self.quiet[6][4] = 1024, 3072
        with self.assertRaises(ValueError):
            levels(self.quiet, 48000, True)

    def test_frame_edges_use_actual_track(self):
        self.assertEqual(frame_link(self.rows,[1150,.15,1210,.21],0,0,1)["prefetchMs"],[0.0,0.0])
        for changed in ([750,.15,810,.21], [1150,.35,1210,.41], [1150,.15,1210,.08],
                        [1150,.15,1710,.71], [1150,.15,1210,.5]):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                frame_link(self.rows,changed,0,0,1)

    def test_batch_clock(self):
        # One pair delivered at 1200 ms, with distinct consecutive samples.
        rows = copy.deepcopy(self.rows)
        for i, r in enumerate(rows):
            r[2] = (i - min(i, 6.5)) * .01
        rows[21][1:3] = [1200.1, .1351]
        totals = track_clock(rows, 0)
        self.assertEqual(totals["pairs"], 1)
        self.assertEqual(totals["above70"], 1)
        self.assertAlmostEqual(totals["rawPeakMs"], 74.9)
        marks = frame_link(rows, [1200.2,.1352,1250,.185], 0, 0, 1)
        self.assertEqual(marks["prefetchMs"], [74.8, 65.0])
        self.assertEqual(marks["batchMs"], [64.8, 65.0])
        self.assertEqual(marks["clockMs"], [65.0, 65.0])
        for index, ms, position in ((21,1202,.1351), (21,1200.1,.138), (22,1200.2,.1352),
                                    (20,1200,.129), (26,1269,.195), (50,1500,.429)):
            bad = copy.deepcopy(rows)
            bad[index][1:3] = [ms, position]
            with self.subTest(index=index, ms=ms), self.assertRaises(ValueError):
                track_clock(bad, 0)
        # Both edges, the source-frame boundary, and the fixed first-block anchor matter.
        for edge in ([1200.2,.129,1250,.185], [1200.2,.1352,1250,.179]):
            with self.assertRaises(ValueError):
                frame_link(rows, edge, 0, 0, 1)
        with self.assertRaises(ValueError):
            frame_link(rows, [1200.2,.1352,1205,.14], 0, 0, .205)
        with self.assertRaises(ValueError):
            track_clock([[n,t+(66 if n>5 else 0),*rest] for n,t,*rest in self.rows], 0)

    def test_exact_deadlines(self):
        rows = [[i, 1000+20*i, (5000+20*i)/1000, 48000, 960] for i in range(30)]
        for field, value, allowed in ((2, 5.17, True), (2, 5.169999, False),
                                      (2, 5.285, False), (2, 5.284999, True),
                                      (1, 1305, False), (1, 1304.999, True)):
            work = copy.deepcopy(rows)
            work[12][field] = value
            if field == 1:
                for r in work[13:]:
                    r[1] += value-1240
            with self.subTest(field=field, value=value):
                if allowed:
                    self.assertEqual(track_clock(work, 5)["above70"], 0)
                else:
                    with self.assertRaises(ValueError):
                        track_clock(work, 5)
        rows[12][1:3] = [1221, 5.221]
        self.assertEqual(track_clock(rows, 5)["pairs"], 1)
        rows[12][2] = 5.221001
        with self.assertRaises(ValueError):
            track_clock(rows, 5)
        for i, row in enumerate(rows):
            row[1:3] = [1000+20*i, (5000+20*i-min(i*10,60))/1000]
        for column, first, near, end in ((1, 1000.1, 1065.099, 1065.1),
                                         (2, 5.23, 5.294999, 5.295)):
            jump = copy.deepcopy(self.rows)
            # Use the 10 ms test blocks and keep the extra interval below 45 ms.
            margin = 10 if column == 1 else .01
            for index, row in enumerate(jump):
                row[column] = first if not index else near+(index-2)*margin
            samples(jump, 48000)
            jump[1][column] = round(end-margin, 6)
            with self.assertRaises(ValueError):
                samples(jump, 48000)
        stamps = [1240, 5.17, 1300, 5.23]
        self.assertEqual(frame_link(rows, stamps, 5, 5, 6)["clockMs"], [70,70])
        for side in (1, 3):
            bad = stamps[:]
            bad[side] -= .000001
            with self.assertRaises(ValueError):
                frame_link(rows, bad, 5, 5, 6)

    def test_cannot_reuse_silent_levels(self):
        report = {}
        for i, key in enumerate(["initial", "playing", "paused", "held", "resume", "stopped"]):
            peak = .18 if key in ("playing","resume") else 0
            report[key] = [[j,j*2048/48,j*2048/48000,48000,2048,peak,peak]
                           for j in range(i*20,i*20+16)]
        self.assertEqual(len(monitor_phases(report,48000)),6)
        for field in (1,2):
            bad = copy.deepcopy(report)
            bad["stopped"][4][field] = bad["stopped"][3][field]
            with self.subTest(field=field), self.assertRaises(ValueError):
                monitor_phases(bad,48000)
        report["stopped"] = report["initial"]
        with self.assertRaises(ValueError):
            monitor_phases(report,48000)

    def test_late_corruption_and_tail(self):
        src = markers.signal(48000,3)
        rows = []
        for i in range(175):
            offset = i*480
            block = src[offset*4:(offset+480)*4] if i < 150 else bytes(1920)
            rows.append([i,1000+i*10,i/100,48000,480,2,"f32-planar",base64.b64encode(block).decode()])
        valid = 150*480
        self.assertTrue(markers.passed(playback(rows,src,48000,0,valid=valid)))
        for where in (136,149,151,174):
            bad = copy.deepcopy(rows)
            bad[where][-1] = rows[2][-1]
            with self.subTest(where=where), self.assertRaises(ValueError):
                playback(bad,src,48000,0,valid=valid)


if __name__ == "__main__":
    unittest.main(verbosity=2)
