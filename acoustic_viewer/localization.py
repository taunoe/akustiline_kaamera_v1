from typing import NamedTuple

import numpy as np


SAMPLE_RATE = 16000
WINDOW_SIZE = 1024
SOUND_SPEED_METERS_PER_SECOND = 343.0
MICROPHONE_POSITIONS_MM = np.array(
    [
        (22.0, 0.0),
        (-21.9, 20.0),
        (3.1, -35.5),
        (24.8, 32.4),
        (-44.7, -7.9),
        (41.8, -26.6),
        (-13.9, 51.6),
        (-26.2, -50.6),
        (56.7, 20.7),
        (-58.7, 24.2),
        (28.2, -60.3),
        (20.8, 66.3),
        (-62.5, -36.2),
        (73.2, -16.1),
        (-44.6, 63.4),
        (-10.3, -79.3),
    ],
    dtype=np.float64,
)


class Direction(NamedTuple):
    azimuth_degrees: float
    elevation_degrees: float
    contrast: float


class DirectionEstimator:
    """Estimate a far-field direction with a small SRP-PHAT search grid."""

    def __init__(self):
        self._window = np.hanning(WINDOW_SIZE)
        positions = np.column_stack(
            (MICROPHONE_POSITIONS_MM / 1000.0, np.zeros(len(MICROPHONE_POSITIONS_MM)))
        )
        self._pair_i, self._pair_j = np.triu_indices(len(positions), 1)
        self._pair_deltas = positions[self._pair_j] - positions[self._pair_i]

        azimuths = np.arange(-75.0, 75.01, 2.5)
        elevations = np.arange(-50.0, 50.01, 2.5)
        az_grid, el_grid = np.meshgrid(azimuths, elevations, indexing="ij")
        az_rad = np.deg2rad(az_grid.ravel())
        el_rad = np.deg2rad(el_grid.ravel())
        self._az_grid = az_grid.ravel()
        self._el_grid = el_grid.ravel()
        self._directions = np.column_stack(
            (
                np.sin(az_rad) * np.cos(el_rad),
                np.sin(el_rad),
                np.cos(az_rad) * np.cos(el_rad),
            )
        )
        self._predicted_lags = (
            self._directions @ self._pair_deltas.T
        ) * SAMPLE_RATE / SOUND_SPEED_METERS_PER_SECOND
        self._frequency_mask = self._build_frequency_mask()

    @staticmethod
    def _build_frequency_mask():
        frequencies = np.fft.rfftfreq(WINDOW_SIZE * 2, d=1.0 / SAMPLE_RATE)
        return (frequencies >= 300.0) & (frequencies <= 2500.0)

    def estimate(self, samples):
        data = np.asarray(samples, dtype=np.float64)
        if data.ndim != 2 or data.shape[1] != len(MICROPHONE_POSITIONS_MM):
            raise ValueError("expected sample rows with 16 microphone channels")
        if data.shape[0] < WINDOW_SIZE:
            return None

        data = data[-WINDOW_SIZE:, :].T.copy()
        data -= np.mean(data, axis=1, keepdims=True)
        rms = float(np.sqrt(np.mean(data * data)))
        if rms < 20.0:
            return None

        spectrum = np.fft.rfft(data * self._window, n=WINDOW_SIZE * 2, axis=1)
        cross_spectrum = spectrum[self._pair_i] * np.conj(spectrum[self._pair_j])
        cross_spectrum[:, ~self._frequency_mask] = 0.0
        cross_spectrum /= np.maximum(np.abs(cross_spectrum), 1e-12)
        correlations = np.fft.irfft(cross_spectrum, n=WINDOW_SIZE * 2, axis=1)

        lower_lags = np.floor(self._predicted_lags).astype(np.int32)
        fractions = self._predicted_lags - lower_lags
        pair_indices = np.arange(len(self._pair_i))[None, :]
        lower = correlations[pair_indices, lower_lags % (WINDOW_SIZE * 2)]
        upper = correlations[pair_indices, (lower_lags + 1) % (WINDOW_SIZE * 2)]
        scores = np.sum(lower * (1.0 - fractions) + upper * fractions, axis=1)

        best_index = int(np.argmax(scores))
        best_azimuth = float(self._az_grid[best_index])
        best_elevation = float(self._el_grid[best_index])
        outside_peak = (
            (np.abs(self._az_grid - best_azimuth) > 5.0)
            | (np.abs(self._el_grid - best_elevation) > 5.0)
        )
        second_score = float(np.max(scores[outside_peak]))
        best_score = float(scores[best_index])
        confidence = max(0.0, (best_score - second_score) / max(abs(best_score), 1e-12))
        return Direction(best_azimuth, best_elevation, confidence)
