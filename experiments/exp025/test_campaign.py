"""Publication must cover all pairs, the rejected tail, and the actual locked files."""
import unittest
from unittest.mock import patch

import campaign
import rig


class Publication(unittest.TestCase):
    def setUp(self):
        self.rows = {k: dict(sha256=f"{i:064x}", axis={"eligible": k != "tail"})
                     for i, k in enumerate(rig.CASES)}
        for k, row in self.rows.items():
            row["decoded"] = [f"{i+1:064x}" for i in range(41)]
            if k.startswith(("hidden-", "restore-")):
                row["decoded"][13:20] = ["a"*64]*7
        self.handles = {k: r["sha256"] for k, r in self.rows.items()}

    def check(self):
        with patch.object(campaign.c, "file_digest", lambda h: h):
            return campaign.admit(self.rows, self.handles)

    def test_paired(self):
        self.assertEqual(self.check(), [k for k in rig.CASES if k != "tail"])

    def test_missing_or_additional(self):
        for k in tuple(self.rows):
            row = self.rows.pop(k)
            self.assertRaises(ValueError, self.check)
            self.rows[k] = row
        self.handles["extra"] = "a"*64
        self.assertRaises(ValueError, self.check)

    def test_hidden_cut_must_not_be_cued_by_codec(self):
        self.rows["hidden-gop"]["decoded"][16] = "f"*64
        self.assertRaises(ValueError, self.check)
        self.rows["hidden-gop"]["decoded"][13:20] = ["f"*64]*7
        self.assertRaises(ValueError, self.check)

    def test_unexpected_repeat_or_truncation(self):
        self.rows["cross-intra"]["decoded"].pop()
        self.assertRaises(ValueError, self.check)
        self.rows["cross-intra"]["decoded"].append("0"*63+"1")
        self.assertRaises(ValueError, self.check)

    def test_control_must_fail(self):
        for wrong in (True, 0, None):
            self.rows["tail"]["axis"]["eligible"] = wrong
            self.assertRaises(ValueError, self.check)

    def test_same_media_twice(self):
        self.rows["cross-gop"] = self.rows["cross-intra"]
        self.handles["cross-gop"] = self.handles["cross-intra"]
        self.assertRaises(ValueError, self.check)

    def test_replaced_source(self):
        self.handles["tail"] = "f"*64
        self.assertRaises(ValueError, self.check)

    def test_dependency_pin(self):
        known = campaign.prior("024")
        self.assertTrue(known["plan"]["synthetic"])
        with patch.dict(campaign.PINS, {"024": "e"*64}):
            self.assertRaises(ValueError, campaign.prior, "024")
