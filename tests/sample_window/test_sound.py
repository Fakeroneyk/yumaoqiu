"""Negative controls for the native element track and the independent level monitor."""
import base64
import copy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import markers
from sound_check import samples, levels, playback, frame_link, monitor_phases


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
        self.assertEqual(frame_link(self.rows,[1150,.15,1210,.21],0,0,1),[0.0,0.0])
        for changed in ([750,.15,810,.21], [1150,.35,1210,.41], [1150,.15,1210,.08],
                        [1150,.15,1710,.71], [1150,.15,1210,.5]):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                frame_link(self.rows,changed,0,0,1)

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
