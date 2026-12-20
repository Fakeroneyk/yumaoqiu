"""REVIEW-212. Provenance survives undo and is local to one observed island."""
from test_journal import Fixture, VIDEO, PT, Level, Risk, claim, scan, span, court
from rl_camera_history.changes import Adopt, Adjust, Confirm, Edit, Undo
from rl_camera_history.journal import Journal


class Regressions(Fixture):
    def test_undone_event_never_changes_scope(self):
        self.send(Undo(self.send(Edit(claim(2, region=span(1, 3))))))
        self.book = Journal.replay(VIDEO, self.context().archive, 90, self.book.records(), self.book.head)
        self.bad(Edit(claim(4, region=span(3, 5))))
        self.send(Edit(claim(1, region=span(1, 3))))

    def test_scan_cannot_reassign_a_reversed_manual_event(self):
        self.send(Undo(self.send(Edit(claim(2, region=span(1, 3))))))
        self.bad(scan(claim(4, region=span(3, 5), level=Level.FINE), level=Level.FINE))
        self.send(Adopt(self.send(scan(claim(1, region=span(1, 3), level=Level.NORMAL)))))

    def test_risk_cannot_hop_over_unobserved_frames(self):
        n = self.send(scan(scans=(span(0, 2), span(4, 6)),
                           risks=(Risk(span(0, 2), "occlusion"), Risk(span(4, 6), "motion"))))
        self.send(Adopt(n))
        self.bad(Adjust(n, 0, span(4, 6)))
        self.bad(Adjust(n, 0, span(1, 5)))
        self.bad(Confirm(span(0, 2)))

    def test_adjust_must_still_overlap_original_not_just_previous_edit(self):
        n = self.send(scan(scans=(span(0, 2), span(2, 6)), risks=(Risk(span(0, 2), "motion"),)))
        self.send(Adopt(n))
        self.send(Adjust(n, 0, span(1, 4)))
        self.bad(Adjust(n, 0, span(3, 5)))
        self.bad(Adjust(n, 0, span(2, 4)))

    def test_identical_section_retains_independent_approval(self):
        self.send(Adopt(self.send(scan(claim(3, level=Level.NORMAL)))))
        self.send(Confirm(span(0, 3)))
        self.send(court(0, 3))
        old = self.book.view.courts[0].binding
        self.send(Confirm(span(3, 6)))
        self.assertEqual(self.project(old, 2), PT)
        self.assertIsNone(self.project(old, 3))
        self.assertEqual(self.book.view.camera, old.camera)

    def test_merge_revokes_both_old_approvals(self):
        self.send(Adopt(self.send(scan())))
        self.send(Confirm(span(0, 3)))
        self.send(Confirm(span(3, 6)))
        self.send(court(0, 3))
        self.send(court(3, 6))
        left, right = (c.binding for c in self.book.view.courts)
        self.send(Confirm(span(2, 4)))
        self.assertIsNone(self.project(left, 2))
        self.assertIsNone(self.project(right, 3))
        self.assertEqual(self.book.view.courts, ())
