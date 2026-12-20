"""TEST-225A. Check the final delivery point on a real writer and source."""
from copy import copy, deepcopy
from unittest.mock import patch

from test_camera_session import SessionCase


class Delivery(SessionCase):
    def test_lease_objects_cannot_be_copied(self):
        ticket = self.begin()
        for owner in (self.db, self.s):
            for duplicate in (copy, deepcopy):
                with self.subTest(original=type(owner).__name__, method=duplicate.__name__):
                    with self.assertRaises(TypeError):
                        duplicate(owner)
        self.assertTrue(self.prepare(ticket) == self.expected)
        self.reject("DENIED", self.prepare, ticket)

    def test_clock_reaches_limit_at_delivery(self):
        # Let both the real source preparation and the last successor probe
        # finish. Only advance the controlled clock at the end of that probe.
        for opening in (True, False):
            with self.subTest(opening=opening):
                ticket = None if opening else self.begin()
                name = "camera_admit" if opening else "camera_prepare_admitted"
                original, probe = getattr(self.db, name), self.db.camera_current
                trace = []

                def prepared(*args):
                    result = original(*args)
                    trace.append("prepared")
                    return result

                def at_limit(rev):
                    probe(rev)
                    if trace == ["prepared"]:
                        trace.append("probe")
                        self.now += 120.

                with patch.object(self.db, name, prepared), patch.object(self.db, "camera_current", at_limit):
                    if opening:
                        self.reject("DENIED", self.begin)
                    else:
                        self.reject("DENIED", self.prepare, ticket)
                self.assertEqual(trace, ["prepared", "probe"])
                self.assertFalse(self.s.busy)
        self.assertTrue(self.prepare(self.begin()) == self.expected)
