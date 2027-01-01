import unittest

from acoular_map import (
    AcoularMapProcessor,
    DEFAULT_MAP_SETTINGS,
    MICROPHONE_POSITIONS_MM,
    SAMPLE_RATE,
    SOUND_SPEED_METERS_PER_SECOND,
    WINDOW_SIZE,
    compute_map,
)
import numpy as np


def point_source_samples(source_position):
    generator = np.random.default_rng(42)
    source = generator.standard_normal(WINDOW_SIZE + 64)
    times = np.arange(WINDOW_SIZE) + 32
    microphone_positions = np.column_stack(
        (MICROPHONE_POSITIONS_MM / 1000.0, np.zeros(len(MICROPHONE_POSITIONS_MM)))
    )
    distances = np.linalg.norm(microphone_positions - source_position, axis=1)
    minimum_distance = distances.min()
    channels = []
    for distance in distances:
        delay = (distance - minimum_distance) * SAMPLE_RATE / SOUND_SPEED_METERS_PER_SECOND
        channels.append(np.interp(times - delay, np.arange(len(source)), source))
    return (np.asarray(channels).T * 5000.0).astype(np.int16)


class AcoularMapTests(unittest.TestCase):
    def test_silence_has_no_map(self):
        result = compute_map(np.zeros((WINDOW_SIZE, 16)), DEFAULT_MAP_SETTINGS)

        self.assertIsNone(result)

    def test_beamforming_map_localizes_synthetic_source_on_depth_plane(self):
        source_position = np.array((0.10, -0.05, -1.0))
        samples = point_source_samples(source_position)

        result = compute_map(samples, DEFAULT_MAP_SETTINGS)

        self.assertEqual(result.ndim, 2)
        self.assertTrue(np.all(np.isfinite(result)))
        x_index, y_index = np.unravel_index(np.argmax(result), result.shape)
        x_extent = DEFAULT_MAP_SETTINGS.depth_m * np.tan(
            np.deg2rad(DEFAULT_MAP_SETTINGS.horizontal_fov_degrees / 2.0)
        )
        y_extent = DEFAULT_MAP_SETTINGS.depth_m * np.tan(
            np.deg2rad(DEFAULT_MAP_SETTINGS.vertical_fov_degrees / 2.0)
        )
        peak_x = -x_extent + 2.0 * x_extent * x_index / (result.shape[0] - 1)
        peak_y = -y_extent + 2.0 * y_extent * y_index / (result.shape[1] - 1)

        self.assertLess(abs(peak_x - source_position[0]), 0.12)
        self.assertLess(abs(peak_y - source_position[1]), 0.12)

    def test_processor_reuses_steering_for_frequency_only_changes(self):
        samples = point_source_samples(np.array((0.10, -0.05, -1.0)))
        processor = AcoularMapProcessor()
        processor.process(samples, DEFAULT_MAP_SETTINGS)
        steering = processor._steering

        processor.process(
            samples,
            DEFAULT_MAP_SETTINGS._replace(center_frequency_hz=2500),
        )

        self.assertIs(processor._steering, steering)


if __name__ == "__main__":
    unittest.main()
