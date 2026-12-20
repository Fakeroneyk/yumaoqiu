"""End-to-end TEST-218A on new NTFS archives. No existing archive is opened."""
from contextlib import ExitStack, chdir, closing
import json
import time
import unittest

from channel import batch, body, files, request, service, token
import legacy_check
import rl_labels
from rl_archive import Archive
from rl_library import write_new
from seed import seed, detached
from test_transactions import register


def pts(i):
    return None if i == 41 else str(9000+5000*i+1000*(min(i, 36) % 2))


def span(a, b):
    return dict(first=pts(a), stop=pts(b))


class Service(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pins = cls.enterClassContext(ExitStack())
        cls.base = batch(pins)
        cls.live = cls.base/"live"
        cls.live.mkdir()
        pins.enter_context(files.pin(cls.live))
        cls.archive, cls.rev, cls.fp, cls.other = seed(cls.live)

    def setUp(self):
        self.work = self.base/self._testMethodName
        self.work.mkdir()
        self.enterContext(files.pin(self.work))

    def offline(self):
        detached(self.live, self.work)
        self.assertFalse((self.work/"origins").exists())

    def pages(self, client, view, event, total):
        rows = []
        for offset in range(0, total+3, 2):
            page = client.page(self.fp, view, event, offset)
            self.assertEqual(page["total"], total)
            self.assertEqual(page["availability"], "available")
            self.assertEqual(page["summary"], dict(head=16, frames=41, stream=0, rotation=0,
                                                   first="9000", end="214000", numerator="1",
                                                   denominator="60000", events=11, sections=10,
                                                   pending=0, links=1))
            self.assertEqual(len(page["rows"]), max(0, min(2, total-offset)))
            text = json.dumps(page)
            self.assertLess(len(text), 4096)
            self.assertNotRegex(text, r"source|axis|seal|digest|parameters|boundary-|engine|[.]mp4|plane|matrix")
            self.assertNotIn(self.other, text)
            rows.extend(page["rows"])
        return rows

    def test_isolated_readers_and_detached_pages(self):
        self.offline()
        before = legacy_check.snapshot(self.work)
        with service(self.work) as writer, service(self.work) as reader:
            self.assertFalse(writer.reader)
            self.assertTrue(reader.reader)
            self.assertEqual((reader.archive, reader.rev), (self.archive, 16))
            for client in (writer, reader):
                rows = self.pages(client, "events", None, 11)
                self.assertEqual([r["revision"] for r in rows], [16, 15, 14, 13, 12, 11, 10, 9, 8, 6, 4])
                self.assertEqual([r["kind"] for r in rows],
                                 "confirm undo edit adjust adopt scan link survey confirm adopt scan".split())
                self.assertEqual(rows[0]["span"], span(0, 7))
                self.assertEqual(rows[1]["edit"], 14)
                self.assertTrue(rows[2]["undone"])
                self.assertEqual(rows[2]["cut"], pts(8))
                self.assertEqual(rows[3], dict(kind="adjust", revision=13, scan=11, index=0,
                                               span=span(10, 13), undone=False))
                self.assertEqual(rows[5]["counts"], dict(scans=3, stable=0, opinions=3, risks=3))
                self.assertEqual(rows[6], dict(kind="link", revision=10, review=3, first="9000", survey=9))
                self.assertFalse(rows[7]["retained"])
                query = dict(fingerprint=self.fp, clip=None, offset=0)
                old = client.send(request(self.archive, self.rev, query, "quality.history"))
                original, = old["result"]["rows"]
                self.assertEqual(original["version"], 3)
                self.assertIsNone(original["cameraVersion"])
                self.assertIsNone(original["courtVersion"])
                other = client.page(self.other)
                self.assertEqual([r["revision"] for r in other["rows"]], [7, 5])
                self.assertEqual(other["summary"]["links"], 0)
                self.assertNotIn(self.fp, json.dumps(other))
        self.assertEqual(before, legacy_check.snapshot(self.work))

    def test_sections_and_children(self):
        self.offline()
        with service(self.work) as client:
            sections = self.pages(client, "sections", None, 10)
            edges = [0, 7, 10, 13, 20, 22, 25, 31, 34, 36, 41]
            self.assertEqual([r["span"] for r in sections], [span(a, b) for a, b in zip(edges, edges[1:])])
            self.assertEqual(sum(int(r["ticks"]) for r in sections), 205000)
            self.assertEqual(sections[0]["blocked"], [])
            self.assertEqual(sections[1]["cuts"], ["cut"])
            self.assertIn("motion", sections[2]["blocked"])
            self.assertEqual([r["span"] for r in self.pages(client, "scans", 11, 3)],
                             [span(0, 14), span(12, 31), span(30, 41)])
            self.assertEqual(self.pages(client, "stable", 11, 0), [])
            self.assertEqual([r["reason"] for r in self.pages(client, "risks", 11, 3)],
                             ["motion", "occlusion", "uncertain"])
            self.assertEqual([r["cut"] for r in self.pages(client, "opinions", 11, 3)],
                             list(map(pts, (7, 20, 31))))
            self.assertEqual([r["pts"] for r in self.pages(client, "anchors", 9, 5)],
                             list(map(pts, (0, 7, 16, 32, 40))))

    def test_no_grants_and_foreign_event(self):
        self.offline()
        with service(self.work) as client:
            for data in (body(self.fp, "risks", 5), body(self.fp, "risks", 9),
                         body(self.fp, "anchors", 11), body(self.fp, "anchors", 100)):
                self.assertEqual(client.finish(client.start(data))["error"], "INVALID")
            req = client.start(body(self.fp))
            self.assertEqual(client.finish(req)["result"]["state"], "history")
            self.assertEqual(client.poll(req)["error"], "DENIED")
            self.assertEqual(client.send(req)["error"], "DENIED")
            for op in ("sample.close", "sample.poll"):
                other = request(self.archive, self.rev, dict(operation=req["id"]), op)
                self.assertEqual(client.send(other)["error"], "DENIED")
            for op in ("camera.save", "camera.prepare", "camera.replay"):
                self.assertEqual(client.send(dict(req, op=op))["error"], "INVALID")

    def test_foreign_archive_old_revision_unknown_source(self):
        with service(self.live) as client:
            for options, error in ((dict(archive=token()), "DENIED"), (dict(rev=15), "STALE"),
                                   (dict(rev=17), "STALE"), (dict(body=body("00"*32)), "MISSING")):
                req = client.start(body(self.fp), **options)
                self.assertEqual(client.finish(req)["error"], error)
            self.assertTrue(client.page(self.fp)["rows"])

    def test_cancel_and_switch(self):
        with service(self.live) as client:
            req = client.start(body(self.fp))
            self.assertEqual(client.finish(req, cancel=True)["result"], dict(state="cancelled"))
            self.assertEqual(client.page(self.other)["summary"]["events"], 2)
            self.assertEqual(client.poll(req)["error"], "DENIED")

    def test_cross_process_commit_invalidates_precomputed_result_and_next_page(self):
        self.offline()
        with service(self.work) as writer, service(self.work) as reader:
            self.assertTrue(reader.page(self.fp)["rows"])
            req = reader.start(body(self.fp, offset=2))
            until = time.monotonic()+5
            while not reader.status()["ok"]:
                self.assertLess(time.monotonic(), until)
                time.sleep(.01)
            fields = rl_labels.to_wire(legacy_check.LABELS)
            change = dict(fingerprint=self.other, version=0, labels=fields)
            self.assertEqual(writer.send(request(self.archive, 16, change, "library.annotate"))["rev"], 17)
            self.assertEqual(reader.poll(req)["error"], "STALE")
            self.assertEqual(reader.finish(reader.start(body(self.fp, offset=2)))["error"], "STALE")
            reader.rev = reader.status()["rev"]
            self.assertEqual(reader.page(self.fp)["summary"]["head"], 16)

    def test_partial_receipt_never_repaired_by_page(self):
        self.offline()
        receipt = self.work/"archive"/"receipts"/"000000000016.json"
        with service(self.work) as client:
            receipt.rename(self.work/"withheld")
            self.assertEqual(client.finish(client.start(body(self.fp)))["error"], "UNAVAILABLE")
            self.assertFalse(receipt.exists())

    def test_corrupt_index_is_not_empty(self):
        self.offline()
        directory = files.native(self.work/"archive"/"videos"/self.fp/"camera")
        axis, = directory.glob("*.axis")
        with files.native(axis).open("r+b") as handle:
            self.assertEqual(handle.read(8), b"RLAXIS01")
            handle.seek(0)
            first = handle.read(1)[0]
            handle.seek(0)
            handle.write(bytes([first ^ 1]))
        before = legacy_check.snapshot(self.work)
        with service(self.work) as client:
            self.assertEqual(client.finish(client.start(body(self.fp)))["error"], "UNAVAILABLE")
        self.assertEqual(before, legacy_check.snapshot(self.work))

    def check_blank(self, enabled):
        src = self.base/(self.work.name+".mp4")
        write_new(src, legacy_check.PAYLOAD)
        with chdir(self.work), closing(Archive(create_camera=enabled)) as db:
            archive = db.status()[1]["archive"]
            register(db, archive, 0, src, legacy_check.VIDEO, self.work)
        before = legacy_check.snapshot(self.work)
        with service(self.work) as client:
            result = client.page(legacy_check.FP)
            self.assertEqual(result["availability"], "empty" if enabled else "unsupported")
            self.assertEqual((result["summary"], result["total"], result["rows"]), (None, 0, []))
        self.assertEqual(before, legacy_check.snapshot(self.work))

    def test_legacy_never_upgraded(self):
        self.check_blank(False)

    def test_new_without_events(self):
        self.check_blank(True)
