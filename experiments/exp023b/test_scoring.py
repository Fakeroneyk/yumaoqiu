"""EXP-023B counterexamples. Synthetic tables only, no generator, media or files."""
from copy import deepcopy
import json
import unittest

from scoring import score


def inputs(step=1):
    samples, results = {}, {}
    copies = dict(noise="play", vfr="flash", rot90="flash")
    for name in "play occlusion light cut flash pan lines zoom roll fade repeat side noise vfr rot90".split():
        source = copies.get(name, name)
        pts = [5000*i + (9000 + 1000*(i % 2) if name == "vfr" else 0) for i in range(24)]
        plan = dict(source=source, pts=pts, stop=pts[-1]+5000, cuts=[], lines=[], zoom=[], roll=[],
                    pan=[], fade=[], occlusion=[])
        if source == "flash":
            plan["cuts"] = [7, 8]
        elif source == "cut":
            plan["cuts"] = [12]
        elif source in ("lines", "zoom", "roll"):
            plan[source] = [12]
        elif source in ("pan", "fade"):
            plan[source] = [[6, 16]]
        elif source == "occlusion":
            plan[source] = [[8, 16]]
        samples[name] = plan
        ids = list(range(0, 24, step))
        gaps = [[a, b, "none"] for a, b in zip(ids, ids[1:]) if b > a+1]
        results[name] = dict(visited=ids, points=[], spans=[], gaps=gaps)
    return samples, results


class Scoring(unittest.TestCase):
    def test_denominators_and_independence(self):
        plans, rows = inputs()
        first = deepcopy((plans, rows))
        report = score(plans, rows)
        self.assertEqual(first, (plans, rows))
        self.assertEqual(report, json.loads(json.dumps(report, allow_nan=False)))
        self.assertEqual(report, score(dict(reversed(list(plans.items()))), rows))
        for group, count, events, ticks in (("base", 12, 6, 1440000), ("copies", 3, 4, 361000),
                                           ("total", 15, 10, 1801000)):
            summary = report["groups"][group]
            self.assertEqual(summary["clips"], count)
            self.assertEqual(summary["frames"], 24*count)
            self.assertEqual(summary["visited_ticks"], ticks)
            self.assertEqual(summary["observed_boundaries"], 23*count)
            self.assertEqual(summary["full"], summary["observed"])
            all_points = summary["full"]["points"]["all"]
            self.assertEqual(all_points["missed"], events)
            self.assertEqual(all_points["recall"], 0)
            self.assertIsNone(all_points["precision"])
        self.assertEqual(report["groups"]["total"]["full"]["points"]["cut"]["truth"], 7)
        self.assertEqual(report["groups"]["total"]["full"]["spans"]["occlusion"]["truth_ticks"], 40000)

    def test_sparse_gaps_do_not_rescue_misses(self):
        plans, rows = inputs(3)
        rows["vfr"]["gaps"][2][-1] = "cut"
        rows["play"]["gaps"][0][-1] = "unknown"
        total = score(plans, rows)["groups"]["total"]
        self.assertEqual((total["visited"], total["visited_ticks"], total["unvisited_ticks"]),
                         (120, 600000, 1201000))
        self.assertEqual((total["boundaries"], total["observed_boundaries"]), (345, 0))
        self.assertEqual(total["full"]["points"]["all"]["missed"], 10)
        self.assertIsNone(total["observed"]["points"]["all"]["recall"])
        self.assertEqual(total["gaps"]["counts"]["none"], 103)
        self.assertEqual(total["gaps"]["unlocated"], 1)
        self.assertEqual(total["gaps"]["unknown"], 1)
        self.assertEqual(total["gaps"]["ticks"], 1050000)
        self.assertEqual(total["observed"]["spans"]["pan"]["truth_ticks"], 20000)

    def test_partial_boundary_and_nonuniform_gap(self):
        plans, rows = inputs(3)
        row = rows["vfr"]
        row["visited"].insert(3, 7)
        row["points"] = [["cut", 7]]
        row["gaps"][2] = [7, 9, "cut"]
        clip = score(plans, rows)["samples"]["vfr"]
        self.assertEqual((clip["visited_ticks"], clip["observed_boundaries"]), (44000, 1))
        self.assertEqual(clip["gaps"]["by_kind_ticks"]["cut"], 6000)
        self.assertEqual(clip["gaps"]["unbracketed_ticks"], 11000)
        self.assertEqual(clip["full"]["points"]["cut"]["recall"], 0.5)
        self.assertEqual(clip["observed"]["points"]["cut"]["recall"], 1)
        self.assertEqual(clip["missed_points"], [["cut", 8]])
        row["points"].append(["cut", 8])
        self.assertRaises(ValueError, score, plans, rows)

    def test_gap_review_is_not_a_localized_occlusion(self):
        for kind in ("occlusion", "unknown"):
            with self.subTest(kind=kind):
                plans, rows = inputs(3)
                rows["occlusion"]["gaps"][2] = [6, 9, kind]
                rows["occlusion"]["gaps"][3] = [9, 12, "cut"]
                rows["vfr"]["gaps"][2] = [6, 9, kind]
                plans["vfr"]["occlusion"] = [[8, 16]]
                report = score(plans, rows)
                for name, inside, outside in (("occlusion", 5000, 5000), ("vfr", 6000, 4000)):
                    clip = report["samples"][name]
                    self.assertEqual(clip["gaps"]["pending"], dict(
                        ticks=10000, occluded_ticks=inside, outside_ticks=outside))
                    for domain in ("full", "observed"):
                        self.assertEqual(clip[domain]["pending"]["ticks"], 0)
                        self.assertEqual(clip[domain]["spans"]["occlusion"]["matched_ticks"], 0)
                        self.assertEqual(clip[domain]["spans"]["occlusion"]["reported_ticks"], 0)
                self.assertEqual(report["groups"]["total"]["gaps"]["pending"], dict(
                    ticks=20000, occluded_ticks=11000, outside_ticks=9000))

    def test_exact_matching_wrong_kind_duplicates_and_timebase(self):
        plans, rows = inputs()
        rows["flash"]["points"] = [["cut", 7], ["cut", 7], ["roll", 8]]
        rows["vfr"]["points"] = [["cut", 9], ["cut", 6]]
        rows["cut"]["points"] = [["cut", 12]]
        report = score(plans, rows)
        stats = report["groups"]["total"]["full"]["points"]["all"]
        self.assertEqual([stats[k] for k in ("truth", "reported", "matched", "missed", "extra", "duplicates")],
                         [10, 6, 2, 8, 4, 1])
        offsets = report["samples"]["vfr"]["point_errors"]
        self.assertEqual([r["delta_ticks"] for r in offsets], [-6000, 6000])
        self.assertIsNone(report["samples"]["flash"]["point_errors"][-1]["delta_ticks"])
        # Use the supplied truth, never infer the event from the clip name.
        plans["cut"]["cuts"] = [11]
        self.assertEqual(score(plans, rows)["groups"]["total"]["full"]["points"]["all"]["matched"], 1)

    def test_union_and_unvisited_ticks(self):
        plans, rows = inputs(3)
        rows["pan"]["spans"] = [["pan", 5, 11], ["pan", 7, 14], ["pan", 5, 11]]
        rows["fade"]["spans"] = [["fade", 0, 24]]
        rows["occlusion"]["spans"] = [["unknown", 7, 13], ["occlusion", 10, 17]]
        detail = score(plans, rows)["samples"]
        pan = detail["pan"]["full"]["spans"]["pan"]
        self.assertEqual([pan[k] for k in ("truth_ticks", "reported_ticks", "matched_ticks",
                                        "missed_ticks", "extra_ticks")], [50000, 45000, 40000, 10000, 5000])
        self.assertEqual(detail["pan"]["span_errors"]["pan"], [[-5000, -10000]])
        self.assertEqual(detail["pan"]["observed"]["spans"]["pan"]["reported_ticks"], 15000)
        self.assertEqual(detail["fade"]["full"]["spans"]["fade"]["extra_ticks"], 70000)
        pending = detail["occlusion"]["full"]["pending"]
        self.assertEqual([pending[k] for k in ("ticks", "occluded_ticks", "outside_ticks")],
                         [50000, 40000, 10000])
        self.assertEqual(detail["occlusion"]["observed"]["unknown_ticks"], 10000)
        self.assertEqual(detail["occlusion"]["pending_unvisited_ticks"], 35000)

    def test_false_alarms_are_not_averaged_over_clips(self):
        plans, rows = inputs()
        rows["lines"]["points"] = [["lines", 12], ["cut", 15]]
        rows["noise"]["spans"] = [["pan", 1, 5], ["pan", 4, 7], ["unknown", 8, 9]]
        report = score(plans, rows)
        negative = report["groups"]["total"]["full"]["negative"]
        self.assertEqual(negative["camera"]["ticks"], 840000)
        self.assertEqual(negative["camera"]["events"], 2)
        self.assertAlmostEqual(negative["camera"]["per_minute"], 60/7)
        self.assertEqual(negative["unchanged"]["ticks"], 720000)
        self.assertEqual(negative["unchanged"]["events"], 1)
        self.assertEqual(report["samples"]["lines"]["full"]["negative"]["camera"]["per_minute"], 30)
        self.assertIsNone(report["samples"]["cut"]["full"]["negative"]["camera"]["per_minute"])

    def test_uncertain_signals_and_spans_do_not_fill_access_holes(self):
        plans, rows = inputs(3)
        row = rows["play"]
        row["gaps"][0][-1] = "roll"
        row["gaps"][1][-1] = "unknown"
        row["spans"] = [["fade", 1, 5], ["unknown", 2, 6], ["pan", 4, 5]]
        clip = score(plans, rows)["samples"]["play"]
        self.assertEqual(clip["unvisited_span_ticks"], {"fade": 15000, "pan": 5000,
                                                        "occlusion": 0, "unknown": 15000})
        self.assertEqual(clip["unvisited_span_union_ticks"], 20000)
        self.assertEqual(clip["gaps"]["unlocated_ticks"], 10000)
        self.assertEqual(clip["gaps"]["unknown_ticks"], 10000)
        self.assertEqual(clip["full"]["negative"]["camera"]["events"], 2)
        self.assertEqual(clip["observed"]["negative"]["camera"]["events"], 1)
        self.assertEqual(clip["gaps"]["negative_signals"]["camera"], 1)
        self.assertEqual(clip["full"]["points"]["all"]["reported"], 0)

    def test_perfect_and_cross_source_swaps(self):
        plans, rows = inputs()
        for name, plan in plans.items():
            row = rows[name]
            for kind in ("cut", "zoom", "roll", "lines"):
                row["points"].extend([kind, i] for i in plan["cuts" if kind == "cut" else kind])
            for kind in ("pan", "fade", "occlusion"):
                row["spans"].extend([kind, start, end] for start, end in plan[kind])
        total = score(plans, rows)["groups"]["total"]["full"]
        self.assertEqual(total["points"]["all"]["matched"], 10)
        self.assertTrue(all(row["precision"] == row["recall"] == 1 for row in total["spans"].values()))
        rows["roll"], rows["zoom"] = rows["zoom"], rows["roll"]
        rows["pan"], rows["fade"] = rows["fade"], rows["pan"]
        wrong = score(plans, rows)["groups"]["total"]["full"]
        self.assertEqual(wrong["points"]["all"]["matched"], 8)
        self.assertEqual(wrong["points"]["all"]["extra"], 2)
        self.assertEqual(wrong["spans"]["pan"]["matched_ticks"], 0)
        self.assertEqual(wrong["spans"]["fade"]["extra_ticks"], 50000)

    def test_reject_invalid_batch(self):
        for key, invalid in (("visited", [False, 1]), ("visited", [0, 0]), ("visited", [2, 1]),
                             ("visited", [24]), ("points", [["cut", 0]]), ("points", [["cut", True]]),
                             ("spans", [["fade", 1, 25]]), ("spans", [["unknown", 1, 1]]),
                             ("spans", [["cut", 1, 3]]), ("gaps", [[1, 2, "cut"]]), ("extra", [])):
            plans, rows = inputs()
            rows["flash"][key] = invalid
            self.assertRaises(ValueError, score, plans, rows)
        for bad in (lambda p, r: r.pop("side"), lambda p, r: p.pop("play"),
                    lambda p, r: p["vfr"].update(source="play"),
                    lambda p, r: p["cut"].update(stop=115000),
                    lambda p, r: p["light"]["pts"].__setitem__(1, 0),
                    lambda p, r: p["pan"].update(pan=[[True, 7]]),
                    lambda p, r: r["flash"].update(points=[["cut", 7]]),
                    lambda p, r: r["zoom"]["gaps"].pop(),
                    lambda p, r: r["zoom"]["gaps"].append([0, 3, "cut"])):
            plans, rows = inputs(3)
            bad(plans, rows)
            self.assertRaises(ValueError, score, plans, rows)
