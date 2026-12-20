"""Read only public pins in these tests, never the local media."""
import copy
import json
import unittest
from unittest.mock import patch

import source25 as src


class PinnedSources(unittest.TestCase):
    def setUp(self):
        self.pin = json.loads(src.PUBLIC.read_bytes())

    def test_eligible(self):
        self.assertEqual(len(src.NAMES), 12)
        self.assertNotIn("tail", src.NAMES)
        self.assertEqual(self.pin["eligible"], list(src.NAMES))
        self.assertEqual(src.digest(src.PUBLIC.read_bytes()), src.PIN)

    def test_success_record(self):
        rows = [src.BATCH.name, *("checking "+k for k in (*src.NAMES, "tail")),
                "verified "+self.pin["verified"]+" "+self.pin["trials"]["integration"]["metrics"]]
        content = ("\n".join(rows)+"\n").encode("utf-8-sig")
        src.check_log(self.pin, content)
        for bad in (content[:-5], content+b"x", content.replace(b"tail", b"fake"),
                    content.replace(b"verified", b"failed"), content.replace(b"checking ", b"")):
            self.assertRaises(ValueError, src.check_log, self.pin, bad)

    def test_changed_inputs(self):
        for k, v in (("eligible", self.pin["eligible"]+["tail"]), ("verified", "0"*64),
                     ("config", {})):
            self.assertRaises(ValueError, src.check_pin, {**self.pin, k: v})

    def test_membership(self):
        src.members(self.pin)
        for wrong in ("tail", "cross-intra"):
            data = copy.deepcopy(self.pin)
            data["assets"][wrong]["eligible"] = wrong == "tail"
            self.assertRaises(ValueError, src.members, data)
        for wrong in (["tail"], src.NAMES[:-1], src.NAMES[::-1], src.NAMES+src.NAMES[:1]):
            self.assertRaises(ValueError, src.members, {**self.pin, "eligible": list(wrong)})

    def test_frozen_helpers(self):
        src.helpers(self.pin)
        with patch.object(src.b, "config", return_value={}):
            self.assertRaises(ValueError, src.helpers, self.pin)
        with patch.object(src.e, "config", return_value={}):
            self.assertRaises(ValueError, src.helpers, self.pin)

    def test_target(self):
        self.assertEqual(src.directory("tmpabcdefgh"), src.BASE/"tmpabcdefgh")
        for bad in ("tmpabcd/efg", "..", "../tmpabcdefgh", False, "tmpabcdefgh ", "tmpq", b"name"):
            self.assertRaises(ValueError, src.directory, bad)
