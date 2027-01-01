from typing import NamedTuple

import acoular as ac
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


class MapSettings(NamedTuple):
    horizontal_fov_degrees: float
    vertical_fov_degrees: float
    depth_m: float
    center_frequency_hz: int
    grid_step_fraction: float
    update_rate_hz: float
    horizontal_offset_degrees: float
    vertical_offset_degrees: float
    rotation_degrees: float


DEFAULT_MAP_SETTINGS = MapSettings(70.0, 45.0, 1.0, 2000, 0.04, 4.0, 0.0, 0.0, 0.0)


class AcoularMapProcessor:
    def __init__(self):
        positions = np.vstack(
            (MICROPHONE_POSITIONS_MM.T / 1000.0, np.zeros(len(MICROPHONE_POSITIONS_MM)))
        )
        self._microphones = ac.MicGeom(pos_total=positions)
        self._steering_key = None
        self._steering = None

    def process(self, samples, settings):
        data = np.asarray(samples, dtype=np.float64)
        if data.ndim != 2 or data.shape[1] != len(MICROPHONE_POSITIONS_MM):
            raise ValueError("expected sample rows with 16 microphone channels")
        if data.shape[0] < WINDOW_SIZE:
            return None

        data = data[-WINDOW_SIZE:, :].copy()
        data -= np.mean(data, axis=0, keepdims=True)
        if float(np.sqrt(np.mean(data * data))) < 20.0:
            return None

        steering_key = (
            settings.horizontal_fov_degrees,
            settings.vertical_fov_degrees,
            settings.depth_m,
            settings.grid_step_fraction,
        )
        if steering_key != self._steering_key:
            depth = settings.depth_m
            half_width = depth * np.tan(
                np.deg2rad(settings.horizontal_fov_degrees / 2.0)
            )
            half_height = depth * np.tan(
                np.deg2rad(settings.vertical_fov_degrees / 2.0)
            )
            grid = ac.RectGrid(
                x_min=-half_width,
                x_max=half_width,
                y_min=-half_height,
                y_max=half_height,
                z=-depth,
                increment=depth * settings.grid_step_fraction,
            )
            self._steering = ac.SteeringVector(grid=grid, mics=self._microphones)
            self._steering_key = steering_key

        time_samples = ac.TimeSamples(
            data=data / 32768.0,
            sample_freq=SAMPLE_RATE,
        )
        spectra = ac.PowerSpectra(
            source=time_samples,
            block_size=256,
            window="Hanning",
            overlap="50%",
            cached=False,
        )
        beamformer = ac.BeamformerBase(
            freq_data=spectra,
            steer=self._steering,
            cached=False,
        )
        levels_db = np.asarray(
            ac.L_p(beamformer.synthetic(settings.center_frequency_hz, 3)),
            dtype=np.float64,
        )
        if not np.any(np.isfinite(levels_db)):
            return None
        return levels_db.copy()


def compute_map(samples, settings):
    return AcoularMapProcessor().process(samples, settings)
