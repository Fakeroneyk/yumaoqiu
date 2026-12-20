"""TEST-229A. A valid event is not proof that the connection ran the detector."""
from contextlib import closing
from dataclasses import replace
from io import BytesIO
import json

from test_transactions import (
    Case, encode, legacy_check, prepared, progress, register, running, scan, token,
)
from main import serve
from rl_imports import ImportSession
from rl_wire import error


class ScanBoundary(Case):
    def setUp(self):
        super().setUp()
        self.create()
        other, self.second = self.examples[1]
        register(self.db, self.archive, 1, other, self.second, self.work)
        self.db.close()
        before = legacy_check.snapshot(self.work)
        self.addCleanup(lambda: self.assertTrue(before == legacy_check.snapshot(self.work),
                                                "source, archive or mapping changed"))
        self.assertEqual(self.reopen(), 2)
        self.s = self.enterContext(closing(ImportSession(self.db)))
        self.proposal = replace(scan(self.video), engine="no-analysis-performed")
        self.op = token()
        self.raw = prepared(self.video, self.archive, 2, self.op, self.proposal)

    def test_direct_storage_is_still_a_control_not_a_connection_grant(self):
        raw = self.db.camera_prepare(self.archive, 2, self.op, self.fp, self.proposal,
                                     running, progress)
        self.assertTrue(raw == self.raw)
        self.assertIsNone(self.find(self.op, raw))
        intent = self.db.camera_admit(self.archive, 2, self.fp, 0, "scan", running)
        self.reject("DENIED", self.db.camera_prepare_admitted, intent, self.op, self.proposal,
                    running, progress)
        self.reject("DENIED", self.db.camera_prepare_admitted, intent, self.op, self.proposal,
                    running, progress)

    def test_reject_typed_scan_even_for_registered_source(self):
        self.assertEqual(self.video.key_at(0).pts, self.second.key_at(0).pts)
        self.assertNotEqual(self.fp, self.second.fingerprint)
        for change in (self.proposal, scan(self.second)):
            with self.subTest(same=change is self.proposal):
                ticket = self.s.camera_begin(self.archive, 2, self.fp, 0, "scan", running)
                self.reject("DENIED", self.s.camera_prepare, ticket, self.op, change, running, progress)
                self.reject("DENIED", self.s.camera_prepare, ticket, self.op, change, running, progress)
        self.assertIsNone(self.find(self.op, self.raw))

    def test_wire_has_no_scan_or_submission_route(self):
        self.s.close()
        self.db.close()
        status = dict(v=1, op="archive.status", id=token(), archive=None, rev=None, body={})
        foreign = [dict(v=1, op=name, id=token(), archive=self.archive, rev=2,
                        body={"change": json.loads(self.raw), "fingerprint": self.fp})
                   for name in ("camera.scan", "camera.begin", "camera.observe", "camera.prepare",
                                "camera.save", "camera.admit", "camera.replay")]
        requests = [status, *foreign, dict(status, id=token())]
        replies = BytesIO()
        self.assertEqual(serve(BytesIO(b"".join(encode(r)+b"\n" for r in requests)), replies), 0)
        rows = [json.loads(r) for r in replies.getvalue().splitlines()]
        self.assertTrue(rows[0]["ok"] and rows[-1]["ok"] and rows[-1]["rev"] == 2)
        self.assertEqual(rows[1:-1], [error(None, "INVALID")]*len(foreign))
