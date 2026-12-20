import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
import project_board as board


class BoardTests(unittest.TestCase):
    def setUp(self):
        self.tasks, self.roadmap, self.bugs = [
            board.read("management/" + fn + ".md") for fn in ("TASKS", "ROADMAP", "BUGS")
        ]
        self.model = board.snapshot(self.tasks, self.roadmap, self.bugs)
        self.focus = self.model["focus"]

    def reject(self, tasks):
        self.assertNotEqual(tasks, self.tasks)
        with self.assertRaises(ValueError):
            board.snapshot(tasks, self.roadmap, self.bugs)

    def test_full_projection_matches_release(self):
        self.assertEqual(board.publish(self.model, board.TARGET, True), "数据已同步")
        self.assertEqual([stage["id"] for stage in self.model["stages"]], board.STAGES)
        self.assertGreaterEqual(len(self.model["steps"]), 100)

    def test_stage_and_step_are_independent(self):
        for stage in self.model["stages"]:
            rows = [r for r in self.model["steps"] if r["id"].startswith(stage["id"] + ".")]
            self.assertGreater(len(rows), 1)
            if stage["state"] == "已通过":
                self.assertTrue(stage["signoff"])
                self.assertTrue(all(row["state"] == "已通过" for row in rows))
        for step in self.model["steps"]:
            self.assertTrue((board.ROOT / step["url"]).is_file())
            if step["state"] == "已通过":
                self.assertTrue(step["ref"].startswith("REVIEW-"))

    def test_reject_ambiguous_stale_or_unsigned(self):
        cases = [
            ("|M0.01|", "|M0.02|"),
            ("|M0.01|工程基础|已通过|", "|M0.01|工程基础|待验收|"),
            ("|D.01|设计基线|已通过|", "|D.01|设计基线|约八成|"),
            ("|REVIEW-014|", "|TEST-222|"),
            ("|REVIEW-014|", "|REVIEW-000|"),
            ("|REVIEW-014|", "|REVIEW-001|"),
            ("M0=REVIEW-030", "M0=REVIEW-001"),
            ("|复审首版产品与交互|", "|首版正式发布|"),
            ("|REVIEW-014|", "|../../secret|"),
            ("当前步骤 " + self.focus, "当前步骤 D.01"),
            ("下一步骤 " + self.model["next"], "下一步骤 D.01"),
            ("M0=REVIEW-030", "M0=TEST-109B3"),
            ("<!-- /board -->", ""),
        ]
        for old, new in cases:
            with self.subTest(change=new):
                self.reject(self.tasks.replace(old, new))
        with self.assertRaises(ValueError):
            board.snapshot(self.tasks, self.roadmap.replace("|M5|", "|M6|"), self.bugs)

    def test_no_current_or_next_requires_no_candidate(self):
        data = self.tasks.replace("当前步骤 " + self.focus, "当前步骤 无")
        if self.focus != "无":
            self.reject(data)
        if self.model["next"] != "无":
            self.reject(self.tasks.replace("下一步骤 " + self.model["next"], "下一步骤 无"))
        data = data.replace("|进行中|", "|受阻|")
        self.assertEqual(board.snapshot(data, self.roadmap, self.bugs)["focus"], "无")

    def test_synthetic_last_step_and_signoff(self):
        # Independent in-memory ledger. No production state or evidence is rewritten.
        ref = "REVIEW-123"
        paths = []
        rows = []
        for s in self.model["stages"]:
            paths.append((s["id"], ref, s["name"]))
        for step in self.model["steps"]:
            paths.append((step["id"], ref, step["title"]))
            rows.append("|" + "|".join([step["id"], step["group"], "已通过", step["title"], "测试", ref]) + "|")
        marker = "## 进度看板\n"
        body = self.tasks.split(marker)[1]
        prefix = self.tasks.split(marker)[0] + marker + body.split("当前步骤 ")[0]
        table = "|---|---|---|---|---|---|\n" + "\n".join(rows) + "\n<!-- /board -->\n"
        stages = "阶段签署 " + " ".join(code + "=" + ref for code in board.STAGES)
        target = self.model["steps"][-1]["id"]
        first = prefix + f"当前步骤 {target}\n下一步骤 无\n" + stages.rsplit(" ", 1)[0] + "\n"
        previous = "|".join(rows[-1].split("|")[:3]) + "|"
        last = first + table.replace(previous + "已通过|", previous + "进行中|")
        full = prefix + "当前步骤 无\n下一步骤 无\n" + stages + "\n" + table
        index = {k: (r, title) for k, r, title in paths}
        with mock.patch.object(board, "signatures", side_effect=lambda _: dict(index)):
            self.reject(last)
            complete = board.snapshot(full, self.roadmap, self.bugs)
            self.assertTrue(all(s["state"] == "已通过" for s in complete["stages"]))
            del index["M8"]
            del index[target]
            self.reject(full)
            model = board.snapshot(last, self.roadmap, self.bugs)
            self.assertEqual((model["next"], model["focus"]), ("无", target))

    def test_defect_ledger(self):
        example = "BUG-001 BUG-002 BUG-003\n累计 3 项，按范围关闭 1 项。仍开放或待验证 2 项，编号 1–2。"
        self.assertEqual(board.defects(example), dict(total=3, closed=1, open=[1, 2]))
        with self.assertRaises(ValueError):
            board.defects("BUG-001 BUG-003\n累计 3 项，按范围关闭 2 项。仍开放或待验证 1 项，编号 1。")
        self.assertEqual(board.defects("BUG-001\n累计 1 项，按范围关闭 1 项。仍开放或待验证 0 项，编号 无。")["open"], [])
        for old, new in [("3 项", "4 项"), ("1–2", "2、2"), ("1–2", "2–1"), ("1–2", "1、4"),
                         ("BUG-001", "BUG-004"), ("1 项", "0 项"), ("。", "。 \n缺少总结")]:
            with self.subTest(change=new), self.assertRaises(ValueError):
                board.defects(example.replace(old, new))

    def test_text_is_not_markup(self):
        data = {"title": "</script><i>标签</i>\"\\\n"}
        encoded = board.render(data, "now")
        self.assertNotIn("<", encoded)
        self.assertEqual(json.loads(encoded[len("RallyBoard.load("):-3]), dict(data, published="now"))

    def test_publish_atomic_and_idempotent(self):
        directory = board.ROOT / ".local/board-publish"
        directory.mkdir(parents=True, exist_ok=True)
        target = Path(tempfile.mkdtemp(dir=directory)) / "data.js"
        with self.assertRaises(ValueError):
            board.publish(self.model, target, True)
        self.assertFalse(target.exists())
        board.publish(self.model, target, False)
        original = target.read_bytes()
        self.assertEqual(board.publish(self.model, target, False), "数据已同步")
        self.assertEqual(original, target.read_bytes())
        self.model["steps"][0]["title"] += " 测试"
        with self.assertRaises(ValueError):
            board.publish(self.model, target, True)
        with mock.patch.object(board.os, "replace", side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                board.publish(self.model, target, False)
        self.assertEqual(original, target.read_bytes())
        self.assertEqual(list(target.parent.iterdir()), [target])
        board.publish(self.model, target, False)
        self.assertNotEqual(original, target.read_bytes())

    def test_repair_corrupted_publication(self):
        directory = board.ROOT / ".local/board-publish"
        directory.mkdir(parents=True, exist_ok=True)
        target = Path(tempfile.mkdtemp(dir=directory)) / "data.js"
        bad_date = board.render(self.model, "2026-02-31T00:00:00.000000+08:00")
        for bad in (bad_date.encode("utf-8"), bytes([255, 254])):
            target.write_bytes(bad)
            with self.assertRaises(ValueError):
                board.publish(self.model, target, True)
            self.assertEqual(target.read_bytes(), bad)
            self.assertEqual(board.publish(self.model, target, False), "已发布")
            self.assertEqual(board.publish(self.model, target, True), "数据已同步")


if __name__ == "__main__":
    unittest.main()
