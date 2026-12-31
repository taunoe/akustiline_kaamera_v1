import unittest

import numpy as np

from main import apply_acoustic_overlay


class CameraOverlayTests(unittest.TestCase):
    def test_positive_x_and_y_peak_projects_to_top_right(self):
        frame = np.zeros((100, 200, 3), dtype=np.uint8)
        levels = np.zeros((3, 3), dtype=np.float64)
        levels[2, 2] = 10.0

        image, peak_index = apply_acoustic_overlay(frame, levels)

        self.assertEqual(peak_index, (2, 2))
        self.assertTrue(np.array_equal(image[0, 199], (0, 255, 255)))


if __name__ == "__main__":
    unittest.main()
