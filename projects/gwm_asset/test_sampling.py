import unittest
import numpy as np
from .sampling import surface_samples


class SamplingTests(unittest.TestCase):
    def test_actual_surface_samples_and_physical_footprints(self):
        # One broad face, one extremely thin face, one degenerate face.
        points = np.array([[[0, 0, 0], [.2, 0, 0], [0, .1, 0]],
                           [[0, 0, .1], [.3, 0, .1], [.3, .00001, .1]],
                           [[0, 0, 0], [0, 0, 0], [0, 0, 0]]], dtype=float)
        tri, bary, frame, scale = surface_samples(points, .006)
        self.assertTrue(np.all(bary >= 0))
        np.testing.assert_allclose(bary.sum(1), 1)
        self.assertNotIn(2, tri)
        self.assertIn(1, tri)
        positions = np.einsum('sk,skc->sc', bary, points[tri])
        self.assertTrue(np.all(positions >= points[tri].min(1) - 1e-12))
        self.assertTrue(np.all(positions <= points[tri].max(1) + 1e-12))
        self.assertLessEqual(scale.max(), .7 * .006 + 1e-12)
        self.assertTrue(np.all(scale > 0))
        np.testing.assert_allclose(frame.transpose(0, 2, 1) @ frame,
                                   np.repeat(np.eye(3)[None], len(frame), axis=0), atol=1e-12)
        np.testing.assert_allclose(np.linalg.det(frame), 1)
        for a, b in zip(surface_samples(points, .006), (tri, bary, frame, scale)):
            np.testing.assert_array_equal(a, b)


if __name__ == '__main__':
    unittest.main()
