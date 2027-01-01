import unittest

import numpy as np

from acoular_map import DEFAULT_MAP_SETTINGS
from main import _beamforming_settings, apply_acoustic_overlay


class CameraOverlayTests(unittest.TestCase):
    def test_positive_x_and_y_peak_projects_to_top_right(self):
        frame = np.zeros((100, 200, 3), dtype=np.uint8)
        levels = np.zeros((3, 3), dtype=np.float64)
        levels[2, 2] = 10.0

        image, peak_index = apply_acoustic_overlay(frame, levels)

        self.assertEqual(peak_index, (2, 2))
        self.assertTrue(np.array_equal(image[0, 199], (0, 255, 255)))

    def test_horizontal_offset_moves_overlay_right(self):
        frame = np.zeros((100, 200, 3), dtype=np.uint8)
        levels = np.zeros((5, 5), dtype=np.float64)
        levels[2, 2] = 10.0
        centered, _ = apply_acoustic_overlay(frame, levels)
        shifted_settings = DEFAULT_MAP_SETTINGS._replace(horizontal_offset_degrees=10.0)
        shifted, _ = apply_acoustic_overlay(frame, levels, shifted_settings)

        centered_pixels = np.where(np.all(centered == (0, 255, 255), axis=2))
        shifted_pixels = np.where(np.all(shifted == (0, 255, 255), axis=2))

        self.assertGreater(np.mean(shifted_pixels[1]), np.mean(centered_pixels[1]))

    def test_roll_rotates_right_side_peak_upward(self):
        frame = np.zeros((100, 200, 3), dtype=np.uint8)
        levels = np.zeros((5, 5), dtype=np.float64)
        levels[4, 2] = 10.0
        unrotated, _ = apply_acoustic_overlay(frame, levels)
        rotated_settings = DEFAULT_MAP_SETTINGS._replace(rotation_degrees=20.0)
        rotated, _ = apply_acoustic_overlay(frame, levels, rotated_settings)

        unrotated_pixels = np.where(np.all(unrotated == (0, 255, 255), axis=2))
        rotated_pixels = np.where(np.all(rotated == (0, 255, 255), axis=2))

        self.assertLess(np.mean(rotated_pixels[0]), np.mean(unrotated_pixels[0]))

    def test_alignment_and_rate_changes_do_not_change_beamforming_grid(self):
        settings = DEFAULT_MAP_SETTINGS
        display_settings = settings._replace(
            update_rate_hz=8.0,
            horizontal_offset_degrees=12.0,
            vertical_offset_degrees=-4.0,
            rotation_degrees=15.0,
        )

        self.assertEqual(
            _beamforming_settings(settings),
            _beamforming_settings(display_settings),
        )
        self.assertNotEqual(
            _beamforming_settings(settings),
            _beamforming_settings(settings._replace(grid_step_fraction=0.08)),
        )


if __name__ == "__main__":
    unittest.main()
