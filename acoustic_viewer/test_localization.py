import unittest

import numpy as np

from localization import (
    DirectionEstimator,
    MICROPHONE_POSITIONS_MM,
    SAMPLE_RATE,
    SOUND_SPEED_METERS_PER_SECOND,
    WINDOW_SIZE,
)


def plane_wave(azimuth_degrees, elevation_degrees):
    azimuth = np.deg2rad(azimuth_degrees)
    elevation = np.deg2rad(elevation_degrees)
    direction = np.array(
        [
            np.sin(azimuth) * np.cos(elevation),
            np.sin(elevation),
            np.cos(azimuth) * np.cos(elevation),
        ]
    )
    source = np.random.default_rng(42).standard_normal(WINDOW_SIZE + 64)
    times = np.arange(WINDOW_SIZE) + 32
    microphone_positions = np.column_stack(
        (MICROPHONE_POSITIONS_MM / 1000.0, np.zeros(len(MICROPHONE_POSITIONS_MM)))
    )
    channels = []
    for position in microphone_positions:
        delay = np.dot(position, direction) * SAMPLE_RATE / SOUND_SPEED_METERS_PER_SECOND
        channels.append(np.interp(times + delay, np.arange(len(source)), source))
    return (np.asarray(channels).T * 5000.0).astype(np.int16)


class DirectionEstimatorTests(unittest.TestCase):
    def test_returns_no_direction_for_silence(self):
        estimate = DirectionEstimator().estimate(np.zeros((WINDOW_SIZE, 16)))

        self.assertIsNone(estimate)

    def test_estimates_synthetic_plane_wave_direction(self):
        estimator = DirectionEstimator()
        for expected_azimuth, expected_elevation in ((22.5, 10.0), (-32.5, -17.5)):
            with self.subTest(azimuth=expected_azimuth, elevation=expected_elevation):
                estimate = estimator.estimate(
                    plane_wave(expected_azimuth, expected_elevation)
                )

                self.assertIsNotNone(estimate)
                self.assertLessEqual(abs(estimate.azimuth_degrees - expected_azimuth), 5.0)
                self.assertLessEqual(abs(estimate.elevation_degrees - expected_elevation), 5.0)


if __name__ == "__main__":
    unittest.main()
