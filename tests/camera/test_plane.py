"""TEST-109B3e a08. Synthetic correspondences only, no media or device access."""
from dataclasses import FrozenInstanceError, replace
from fractions import Fraction as F
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "components"))
from rl_camera.plane import Plane, project_point, valid_plane


Z, Q, H, O = F(0), F(1, 4), F(1, 2), F(1)
SQUARE = ((Z, Z), (O, Z), (O, O), (Z, O))
NET = ((Z, H), (O, H))
IDENTITY = ((O, Z, Z), (Z, O, Z), (Z, Z, O))
BASE = Plane(SQUARE, IDENTITY, NET, (((Q, H), (Q, H)),), Z)

# Synthetic camera u=(x+1)/(y+3), v=(2*y+1)/(y+3). The court is a trapezoid.
VIEW = Plane(
    ((F(1, 3), F(1, 3)), (F(2, 3), F(1, 3)), (H, 3*Q), (Q, 3*Q)),
    ((F(5), O, F(-2)), (Z, F(3), -O), (Z, -O, F(2))),
    ((F(2, 7), F(4, 7)), (F(4, 7), F(4, 7))),
    (((F(6, 13), F(6, 13)), (H, Q)), ((F(8, 13), F(6, 13)), (O, Q))), Z)


class PlaneTests(unittest.TestCase):
    def reject(self, plane):
        self.assertIs(valid_plane(plane), False)
        self.assertIsNone(project_point(plane, (H, H)))

    def test_identity_frozen_and_exact(self):
        self.assertFalse(hasattr(BASE, "__dict__"))
        with self.assertRaises(FrozenInstanceError):
            BASE.tolerance = Q
        self.assertIs(valid_plane(BASE), True)
        for point in (*SQUARE, *NET, (F(1, 10**24), F(7, 31))):
            actual = project_point(BASE, point)
            self.assertEqual(actual, point)
            self.assertIs(type(actual), tuple)
            self.assertTrue(all(type(v) is F for v in actual))

    def test_perspective_and_homogeneous_scale(self):
        for scale in (O, -O, F(-1, 10**20)):
            matrix = tuple(tuple(n * scale for n in row) for row in VIEW.matrix)
            plane = replace(VIEW, matrix=matrix)
            self.assertIs(valid_plane(plane), True)
            for point, target in zip(plane.corners + plane.net, SQUARE + NET):
                self.assertEqual(project_point(plane, point), target)
            self.assertEqual(project_point(plane, (H, H)), (F(2, 3), F(1, 3)))
            for point in ((Z, H), (H, O), (Q, H), (F(3, 5), F(7, 10))):
                self.assertIsNone(project_point(plane, point))

    def test_order_is_set_by_correspondence(self):
        mirrored = Plane(((O, Z), (Z, Z), (Z, O), (O, O)), ((-O, Z, O), *IDENTITY[1:]),
                         NET[::-1], (((3*Q, H), (Q, H)),), Z)
        self.assertIs(valid_plane(mirrored), True)
        self.assertEqual(project_point(mirrored, (Q, H)), (3*Q, H))
        self.reject(replace(BASE, corners=mirrored.corners))
        self.reject(replace(BASE, net=NET[::-1]))
        self.reject(replace(BASE, net=((Z, Q), (O, H))))

    def test_degenerate_court_and_poles(self):
        a, b, c, d = SQUARE
        for corners in ((a, c, b, d), (a, b, b, d), (a, (H, Z), b, d), (a, b, (Q, Q), d)):
            self.reject(replace(BASE, corners=corners))
        for matrix in ((IDENTITY[0], IDENTITY[0], IDENTITY[2]),
                       (*IDENTITY[:2], (Z, Z, Z)),
                       (*IDENTITY[:2], (O, Z, -H)),
                       (*IDENTITY[:2], (O, Z, -O))):
            self.reject(replace(BASE, matrix=matrix))

    def test_every_holdout_is_independent(self):
        self.reject(replace(BASE, holdout=()))
        for landmark in SQUARE + NET:
            self.reject(replace(BASE, holdout=((landmark, landmark),)))
        # Close enough to pass the residual test, but one endpoint is reused.
        near = (F(1, 100), H)
        for pair in ((NET[0], near), (near, NET[0])):
            self.reject(replace(BASE, holdout=(pair,), tolerance=F(1, 50)))
        self.reject(replace(VIEW, holdout=VIEW.holdout + (((H, H), (H, H)),)))

    def test_holdout_is_one_to_one_even_with_noise(self):
        midpoint = (H, H)
        close = (F(51, 100), H)
        for other in ((midpoint, close), (close, midpoint), (midpoint, midpoint)):
            with self.subTest(other=other):
                self.reject(replace(BASE, holdout=((midpoint, midpoint), other), tolerance=F(1, 50)))

    def test_euclidean_error_and_tolerance_bound(self):
        # A 3-4-5 offset lies exactly on the acceptance circle.
        shifted = replace(BASE, holdout=(((Q, H), (Q + F(3, 100), H + F(4, 100))),),
                          tolerance=F(1, 20))
        self.assertIs(valid_plane(shifted), True)
        self.reject(replace(shifted, tolerance=F(1, 20) - F(1, 10**30)))
        for tolerance in (-O, Q, O, F(7), 0, False, 0.01, None):
            self.reject(replace(BASE, tolerance=tolerance))

    def test_no_extrapolation_even_with_tolerance(self):
        # The inset camera maps the whole image into [1/10,9/10]^2.
        matrix = ((F(4, 5), Z, F(1, 10)), (Z, F(4, 5), F(1, 10)), IDENTITY[2])
        inset = replace(BASE, matrix=matrix, tolerance=F(3, 20))
        self.assertIs(valid_plane(inset), True)
        self.assertIsNone(project_point(inset, (-F(1, 100), H)))
        self.assertIsNone(project_point(inset, (H, O + F(1, 100))))
        # In the image, but outside the observed court. The erroneous
        # calibration would map this point inside the unit square.
        small = replace(BASE, corners=((Q, Q), (3*Q, Q), (3*Q, 3*Q), (Q, 3*Q)),
                        matrix=((F(9, 5), Z, F(-2, 5)), (Z, F(9, 5), F(-2, 5)), IDENTITY[2]),
                        net=((Q, H), (3*Q, H)), holdout=(((H, H), (H, H)),), tolerance=F(1, 10))
        self.assertIs(valid_plane(small), True)
        self.assertIsNone(project_point(small, (F(6, 25), H)))

    def test_strict_types_and_shapes(self):
        self.reject(None)
        self.reject((SQUARE, IDENTITY, NET, BASE.holdout, Z))
        for field, bad in (
            ("corners", (SQUARE[:3], SQUARE + (NET[0],), list(SQUARE), (None,) * 4)),
            ("matrix", (None, list(IDENTITY), IDENTITY[:2], (list(IDENTITY[0]), *IDENTITY[1:]),
                        ((O, Z), *IDENTITY[1:]), ((1, Z, Z), *IDENTITY[1:]))),
            ("net", (None, NET[:1], list(NET), (NET[0], (True, H)))),
            ("holdout", (None, list(BASE.holdout), ((),), (None,), ((NET[0],),), ((None, None),)))):
            for item in bad:
                self.reject(replace(BASE, **{field: item}))
        for point in (None, [H, H], (H,), (H, H, Z), (True, H), (0, H), (0.5, H),
                      (H, -Q), (O+Q, H), ("0.5", H)):
            self.assertIsNone(project_point(BASE, point))
            self.reject(replace(BASE, holdout=((point, (H, H)),)))
            self.reject(replace(BASE, holdout=(((H, H), point),)))
