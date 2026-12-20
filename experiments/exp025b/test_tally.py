"""EXP-025B. Independent in-memory fixtures for the sealed 41-frame protocol."""
import json
import unittest

import tally


def batch():
    scenes = {name: dict(cuts=[], latent=[], movement=[], pan=[], unknown=[], visible_edges=[])
              for name in ("cross", "return", "hidden", "restore", "combo", "flash")}
    scenes["return"].update(movement=[[7, 13], [20, 23]], pan=[[7, 12], [20, 22]])
    scenes["flash"]["cuts"] = [7, 8]
    for name, latent in (("hidden", [16]), ("restore", [16, 17])):
        scenes[name].update(latent=latent, unknown=[[13, 20]], visible_edges=[12, 20])
    axis = [9000]
    for delta in [6000, 4000]*18 + [5000]*4:
        axis.append(axis[-1]+delta)
    sources = {f"{name}-{codec}": [name, codec] for name in scenes for codec in ("intra", "gop")}
    results = {name: dict(visited=list(range(41)), points=[], spans=[], gaps=[]) for name in sources}
    sources["tail"] = ["cross", "tail"]
    plan = dict(protocol="exp025a-v1", frames=41, synthetic=True, time_base=[1, 60000],
                expected_stop=214000, ticks=dict(intra=axis, gop=axis.copy()), sources=sources,
                scenes=scenes)
    return plan, results


class TallyTests(unittest.TestCase):
    def test_denominators_and_no_predictions(self):
        plan, results = batch()
        report = tally.score(plan, results)
        self.assertEqual(json.loads(json.dumps(report, allow_nan=False)), report)
        self.assertEqual(set(report["samples"]), set(results))
        self.assertEqual(set(report["groups"]), {"intra", "gop", "total"})
        for key, multiple in (("intra", 1), ("gop", 1), ("total", 2)):
            group = report["groups"][key]
            self.assertEqual(group["clips"], 6*multiple)
            for scope, frames, boundaries, ticks, truth in (
                    ("full", 246, 240, 1230000, 5), ("visible", 232, 224, 1162000, 2)):
                row = group[scope]
                self.assertEqual(row["frames"], frames*multiple)
                self.assertEqual(row["boundaries"], boundaries*multiple)
                self.assertEqual(row["ticks"], ticks*multiple)
                cuts = row["points"]["cut"]
                self.assertEqual(cuts["truth"], truth*multiple)
                self.assertEqual(cuts["missed"], truth*multiple)
                self.assertEqual(cuts["recall"], 0)
                self.assertIsNone(cuts["precision"])
                self.assertIsNone(row["points"]["zoom"]["recall"])
            self.assertEqual(group["full"]["pending"]["missed_ticks"], 68000*multiple)
            self.assertEqual(group["latent"]["truth"], 3*multiple)
            self.assertEqual(group["latent"]["rechecks"], 2*multiple)

    def test_exact_matches_and_duplicate_wrong_kind_and_wrong_time(self):
        plan, results = batch()
        results["flash-intra"]["points"] = [["cut", 7], ["cut", 7], ["roll", 8], ["cut", 9]]
        results["flash-gop"]["points"] = [["cut", 7], ["cut", 8]]
        report = tally.score(plan, results)
        row = report["samples"]["flash-intra"]
        counts = row["visible"]["points"]["all"]
        self.assertEqual([counts[k] for k in ("matched", "duplicates", "missed", "extra")],
                         [1, 1, 1, 3])
        self.assertEqual([v["delta_ticks"] for v in row["point_errors"]], [0, None, 6000])
        self.assertEqual(row["missed_points"], [["cut", 8]])
        self.assertEqual(report["groups"]["total"]["full"]["points"]["all"]["recall"], 3/10)
        self.assertEqual(report["groups"]["total"]["visible"]["points"]["all"]["recall"], 3/4)

    def test_full_mask_coincidence_and_recovery_are_not_matches(self):
        plan, results = batch()
        results["restore-gop"]["points"] = [
            ["cut", 13], ["cut", 16], ["cut", 16], ["lines", 17], ["cut", 20], ["cut", 21]]
        row = tally.score(plan, results)["samples"]["restore-gop"]
        self.assertEqual(row["full"]["points"]["all"]["matched"], 0)
        self.assertEqual(row["full"]["points"]["all"]["missed"], 2)
        self.assertEqual(row["full"]["points"]["all"]["extra"], 6)
        self.assertEqual(row["visible"]["points"]["all"]["extra"], 1)
        self.assertEqual(row["latent"]["coincidences"], 1)
        self.assertEqual(row["latent"]["masked_reports"], 4)
        self.assertEqual(row["latent"]["recovery_reports"], 1)
        self.assertEqual(row["recovery_frames"], [20])
        self.assertEqual(row["point_errors"][4]["delta_ticks"], 14000)
        self.assertIsNone(row["point_errors"][4]["visible_delta_ticks"])

    def test_movement_pairs_do_not_extend_display_duration(self):
        plan, results = batch()
        perfect = [["pan", 7, 12], ["pan", 20, 22]]
        results["return-gop"]["spans"] = perfect
        results["return-intra"]["spans"] = [["pan", 7, 13], ["pan", 20, 23]]
        report = tally.score(plan, results)
        row = report["samples"]["return-gop"]
        self.assertEqual(row["movement_pairs"], 9)
        self.assertEqual(row["full"]["spans"]["pan"]["matched_ticks"], 34000)
        self.assertEqual(row["span_errors"]["pan"], [[0, 0], [0, 0]])
        self.assertEqual(report["groups"]["intra"]["full"]["spans"]["pan"]["extra_ticks"], 12000)

    def test_union_unequal_ticks_and_first_overlap_assignment(self):
        plan, results = batch()
        results["return-intra"]["spans"] = [
            ["pan", 9, 11], ["pan", 6, 9], ["pan", 6, 8], ["pan", 21, 23], ["fade", 40, 41]]
        results["return-gop"]["spans"] = [["pan", 7, 22]]
        report = tally.score(plan, results)
        row = report["samples"]["return-intra"]
        pan = row["full"]["spans"]["pan"]
        self.assertEqual([pan[k+"_ticks"] for k in ("matched", "missed", "extra", "union")],
                         [24000, 10000, 12000, 46000])
        self.assertEqual(pan["iou"], 24/46)
        self.assertEqual(row["full"]["spans"]["fade"]["extra_ticks"], 5000)
        self.assertEqual(row["span_errors"]["pan"], [[-6000, -4000], [6000, 6000]])
        self.assertEqual(report["samples"]["return-gop"]["span_errors"]["pan"],
                         [[0, 50000], [None, None]])

    def test_abstention_overlap_and_review_union(self):
        plan, results = batch()
        results["hidden-gop"]["spans"] = [["occlusion", 12, 17], ["unknown", 16, 21],
                                            ["unknown", 16, 20]]
        row = tally.score(plan, results)["samples"]["hidden-gop"]
        full = row["full"]
        self.assertEqual(full["unknown_ticks"], 26000)
        self.assertEqual(full["unknown_occlusion_ticks"], 6000)
        self.assertEqual(full["spans"]["occlusion"]["matched_ticks"], 20000)
        self.assertEqual(full["pending"]["matched_ticks"], 34000)
        self.assertEqual(full["pending"]["extra_ticks"], 12000)
        self.assertEqual(full["pending"]["missed_ticks"], 0)
        self.assertEqual(row["visible"]["pending"]["reported_ticks"], 12000)
        self.assertEqual(row["span_errors"]["pending"], [[-6000, 6000]])
        self.assertEqual(row["span_errors"]["occlusion"], [[-6000, -14000]])

    def test_control_denominators_are_clip_specific(self):
        plan, results = batch()
        results["cross-gop"]["points"] = [["lines", 1], ["cut", 2], ["cut", 2]]
        results["cross-gop"]["spans"] = [["pan", 6, 8], ["pan", 7, 9], ["unknown", 10, 20]]
        results["combo-gop"]["spans"] = [["fade", 10, 27]]
        report = tally.score(plan, results)
        controls = report["samples"]["cross-gop"]["full"]["negative"]
        self.assertEqual(controls["camera"]["events"], 3)
        self.assertEqual(controls["lines"]["events"], 1)
        self.assertEqual(controls["unchanged"]["events"], 4)
        self.assertEqual(controls["camera"]["per_minute"], 3*3600000/205000)
        group = report["groups"]["gop"]["full"]["negative"]["camera"]
        self.assertEqual([group["clips"], group["ticks"], group["events"]], [2, 410000, 4])
        self.assertIsNone(report["samples"]["restore-gop"]["visible"]["negative"]["camera"]["per_minute"])

    def test_reject_wrong_batch_clock_and_labels(self):
        for mutate in (
            lambda p, r: r.pop("return-gop"),
            lambda p, r: r.update(tail=r["cross-gop"]),
            lambda p, r: p["sources"].update({"flash-intra": ["return", "gop"]}),
            lambda p, r: p["ticks"]["intra"].__setitem__(4, 29001),
            lambda p, r: p.update(expected_stop=214001),
            lambda p, r: p.update(time_base=[True, 60000]),
            lambda p, r: p["scenes"]["return"].update(pan=[[7, 13], [20, 23]]),
            lambda p, r: p["scenes"]["hidden"].update(latent=[20]),
            lambda p, r: p["scenes"]["restore"].update(visible_edges=[12, 21]),
            lambda p, r: p["scenes"]["flash"].update(cuts=[True, 8]),
        ):
            plan, results = batch()
            mutate(plan, results)
            with self.subTest(mutate=mutate), self.assertRaises(ValueError):
                tally.score(plan, results)

    def test_reject_missing_visits_and_invalid_candidates(self):
        for key, value in (
                ("visited", list(range(40))), ("visited", [False]+list(range(1, 41))),
                ("visited", [1, 0]+list(range(2, 41))), ("gaps", [[1, 4, "none"]]),
                ("points", [["cut", 0]]), ("points", [["cut", 41]]), ("points", [["cut", True]]),
                ("points", [["pan", 7]]), ("points", [["cut"]]), ("spans", [["cut", 1, 2]]),
                ("spans", [["fade", -1, 20]]), ("spans", [["unknown", 4, 4]]),
                ("spans", [["pan", 40, 42]]), ("spans", [["occlusion", True, 2]]),
                ("other", [])):
            plan, results = batch()
            results["cross-intra"][key] = value
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                tally.score(plan, results)
