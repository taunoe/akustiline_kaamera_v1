from collections import deque
from functools import lru_cache
import math
import threading
import time
import tkinter as tk
from tkinter import ttk

from acoular_map import (
    AcoularMapProcessor,
    DEFAULT_MAP_SETTINGS,
    WINDOW_SIZE,
    MapSettings,
)

import cv2
import numpy as np
import serial
from PIL import Image, ImageTk
from serial.tools import list_ports
from traits.api import TraitError

from protocol import FrameDecoder, SAMPLE_COUNT


BACKGROUND = "#101820"
PANEL = "#192631"
TEXT = "#e7eef4"
MUTED = "#91a3b0"
ACCENT = "#43c6ac"
BAR_BACKGROUND = "#31434f"
HISTORY_SAMPLE_INTERVAL = 160
HISTORY_POINT_COUNT = 200


class SerialReader:
    def __init__(self, port_name):
        self.port_name = port_name
        self._stop_event = threading.Event()
        self._lock = threading.Lock()
        self._connected = False
        self._active = True
        self._error = ""
        self._sequence = None
        self._samples = (0,) * SAMPLE_COUNT
        self._levels = (0,) * SAMPLE_COUNT
        self._waveform_history = [
            deque(maxlen=HISTORY_POINT_COUNT) for _ in range(SAMPLE_COUNT)
        ]
        self._received_frames = 0
        self._dropped_frames = 0
        self._audio_window = deque(maxlen=WINDOW_SIZE)
        self._last_frame_time = 0.0
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self):
        self._thread.start()

    def stop(self):
        self._stop_event.set()

    def join(self, timeout=None):
        self._thread.join(timeout)

    def snapshot(self):
        with self._lock:
            return (
                self._connected,
                self._active,
                self._error,
                self._sequence,
                self._samples,
                self._levels,
                self._received_frames,
                self._dropped_frames,
                self._last_frame_time,
                tuple(tuple(history) for history in self._waveform_history),
            )

    def audio_window(self):
        with self._lock:
            return tuple(self._audio_window), self._sequence, self._last_frame_time

    def _run(self):
        decoder = FrameDecoder()
        squares = [0] * SAMPLE_COUNT
        frames_in_level_window = 0

        try:
            with serial.Serial(self.port_name, baudrate=115200, timeout=0.05) as device:
                with self._lock:
                    self._connected = True

                while not self._stop_event.is_set():
                    data = device.read(1024)
                    for sequence, samples in decoder.feed(data):
                        for index, sample in enumerate(samples):
                            squares[index] += sample * sample
                        frames_in_level_window += 1

                        if frames_in_level_window >= 256:
                            levels = tuple(
                                math.isqrt(total // frames_in_level_window)
                                for total in squares
                            )
                            squares = [0] * SAMPLE_COUNT
                            frames_in_level_window = 0
                        else:
                            levels = None

                        with self._lock:
                            self._sequence = sequence
                            self._samples = samples
                            self._received_frames += 1
                            self._dropped_frames = decoder.dropped_frames
                            self._audio_window.append(samples)
                            self._last_frame_time = time.monotonic()
                            if sequence % HISTORY_SAMPLE_INTERVAL == 0:
                                for history, sample in zip(
                                    self._waveform_history, samples
                                ):
                                    history.append(sample)
                            if levels is not None:
                                self._levels = levels
        except (serial.SerialException, OSError) as error:
            if not self._stop_event.is_set():
                with self._lock:
                    self._error = str(error)
        finally:
            with self._lock:
                self._connected = False
                self._active = False


class AcoularMapWorker:
    def __init__(self, reader, settings):
        self.reader = reader
        self._settings = settings
        self._stop_event = threading.Event()
        self._lock = threading.Lock()
        self._processor = AcoularMapProcessor()
        self._map = None
        self._map_settings = settings
        self._error = ""
        self._map_duration = 0.0
        self._map_updated_at = 0.0
        self._map_rate_hz = 0.0
        self._thread = threading.Thread(target=self._run, daemon=True)

    def update_settings(self, settings):
        with self._lock:
            self._settings = settings

    def start(self):
        self._thread.start()

    def stop(self):
        self._stop_event.set()

    def join(self, timeout=None):
        self._thread.join(timeout)

    def snapshot(self):
        with self._lock:
            return (
                self._map,
                self._map_settings,
                self._error,
                self._map_duration,
                self._map_updated_at,
                self._map_rate_hz,
            )

    def _run(self):
        last_sequence = None
        last_beamforming_settings = None
        while not self._stop_event.is_set():
            iteration_started = time.monotonic()
            samples, sequence, last_frame_time = self.reader.audio_window()
            with self._lock:
                settings = self._settings

            if sequence is None or time.monotonic() - last_frame_time >= 0.5:
                with self._lock:
                    self._map = None
                    self._error = ""
                    self._map_updated_at = 0.0
                last_sequence = None
            elif (
                len(samples) >= WINDOW_SIZE
                and (
                    sequence != last_sequence
                    or _beamforming_settings(settings) != last_beamforming_settings
                )
            ):
                try:
                    start_time = time.monotonic()
                    result = self._processor.process(samples, settings)
                    completed_at = time.monotonic()
                except (
                    ImportError,
                    OSError,
                    RuntimeError,
                    TraitError,
                    TypeError,
                    ValueError,
                    FloatingPointError,
                ) as error:
                    with self._lock:
                        self._error = str(error)
                    return
                with self._lock:
                    if result is None:
                        self._map = None
                        self._map_updated_at = 0.0
                        self._map_rate_hz = 0.0
                    elif self._map is None or self._map.shape != result.shape:
                        self._map = result
                    else:
                        self._map = 0.65 * self._map + 0.35 * result
                    if result is not None:
                        if self._map_updated_at > 0.0 and completed_at > self._map_updated_at:
                            self._map_rate_hz = 1.0 / (completed_at - self._map_updated_at)
                        self._map_updated_at = completed_at
                    self._map_settings = settings
                    self._error = ""
                    self._map_duration = completed_at - start_time
                last_sequence = sequence
                last_beamforming_settings = _beamforming_settings(settings)
            remaining = 1.0 / settings.update_rate_hz - (
                time.monotonic() - iteration_started
            )
            self._stop_event.wait(max(0.0, remaining))


class WebcamCapture:
    def __init__(self, camera_index):
        self.camera_index = camera_index
        self._stop_event = threading.Event()
        self._lock = threading.Lock()
        self._frame = None
        self._active = True
        self._error = ""
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self):
        self._stop_event.set()

    def join(self, timeout=None):
        self._thread.join(timeout)

    @property
    def is_alive(self):
        return self._thread.is_alive()

    def snapshot(self):
        with self._lock:
            frame = None if self._frame is None else self._frame.copy()
            return frame, self._active, self._error

    def _run(self):
        camera = None
        try:
            camera = cv2.VideoCapture(self.camera_index)
            if not camera.isOpened():
                with self._lock:
                    self._error = f"Cannot open webcam {self.camera_index}"
                return

            camera.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
            camera.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
            while not self._stop_event.is_set():
                ok, frame = camera.read()
                if not ok:
                    with self._lock:
                        self._error = "Webcam stopped returning frames"
                    break
                with self._lock:
                    self._frame = frame
        except cv2.error as error:
            with self._lock:
                self._error = str(error)
        finally:
            if camera is not None:
                camera.release()
            with self._lock:
                self._active = False


class ChannelMeter:
    def __init__(self, parent, channel):
        self.frame = tk.Frame(
            parent,
            bg=PANEL,
            padx=12,
            pady=10,
            highlightbackground="#263946",
            highlightthickness=1,
        )
        self.frame.grid(row=channel // 4, column=channel % 4, sticky="nsew", padx=6, pady=6)

        top = tk.Frame(self.frame, bg=PANEL)
        top.pack(fill="x")
        tk.Label(
            top,
            text=f"M{channel + 1:02}",
            font=("TkDefaultFont", 12, "bold"),
            fg=TEXT,
            bg=PANEL,
        ).pack(side="left")
        self.value = tk.Label(
            top,
            text="+0",
            font=("TkFixedFont", 11),
            fg=MUTED,
            bg=PANEL,
        )
        self.value.pack(side="right")

        self.canvas = tk.Canvas(
            self.frame,
            height=64,
            bg=PANEL,
            highlightthickness=0,
        )
        self.canvas.pack(fill="x", pady=(8, 0))

    def update(self, sample, rms, history):
        self.value.configure(text=f"{sample:+6d}")
        self.canvas.delete("all")
        width = max(self.canvas.winfo_width(), 120)
        center_y = 27
        graph_top = 11
        graph_bottom = 43
        self.canvas.create_text(
            4, 1, text="~2 s", anchor="nw", fill=MUTED, font=("TkDefaultFont", 7)
        )
        self.canvas.create_text(
            width - 4,
            1,
            text="now",
            anchor="ne",
            fill=MUTED,
            font=("TkDefaultFont", 7),
        )
        self.canvas.create_line(
            4, graph_top, width - 4, graph_top, fill="#263946"
        )
        self.canvas.create_line(
            4, center_y, width - 4, center_y, fill="#425663"
        )
        self.canvas.create_line(
            4, graph_bottom, width - 4, graph_bottom, fill="#263946"
        )
        coordinates = waveform_coordinates(history, width, graph_top, graph_bottom)
        if len(coordinates) >= 4:
            self.canvas.create_line(
                *coordinates,
                fill=ACCENT,
                width=1.5,
                smooth=False,
            )

        meter_top = 51
        meter_bottom = 60
        self.canvas.create_rectangle(
            0,
            meter_top,
            width,
            meter_bottom,
            fill=BAR_BACKGROUND,
            outline=BAR_BACKGROUND,
        )
        level_width = round(width * min(rms / 32768.0, 1.0))
        if level_width:
            self.canvas.create_rectangle(
                0,
                meter_top,
                level_width,
                meter_bottom,
                fill=ACCENT,
                outline=ACCENT,
            )


class AcousticViewer:
    def __init__(self, root):
        self.root = root
        self.root.title("Acoustic sensor")
        self.root.geometry("1120x720")
        self.root.minsize(800, 560)
        self.root.configure(bg=BACKGROUND)

        self.reader = None
        self.mapper = None
        self.webcam = None
        self.ports = {}
        self.port_name = tk.StringVar()
        self.camera_index = tk.IntVar(value=0)
        self.horizontal_fov = tk.IntVar(value=70)
        self.vertical_fov = tk.IntVar(value=45)
        self.depth_m = tk.DoubleVar(value=DEFAULT_MAP_SETTINGS.depth_m)
        self.center_frequency_hz = tk.IntVar(
            value=DEFAULT_MAP_SETTINGS.center_frequency_hz
        )
        self.grid_step_percent = tk.IntVar(value=4)
        self.map_update_rate = tk.IntVar(value=4)
        self.horizontal_offset = tk.DoubleVar(value=0.0)
        self.vertical_offset = tk.DoubleVar(value=0.0)
        self.image_rotation = tk.DoubleVar(value=0.0)
        self.status = tk.StringVar(value="Disconnected")
        self.info = tk.StringVar(value="No samples received")
        self.camera_status = tk.StringVar(value="Starting webcam...")
        self.meters = []
        self.camera_photo = None
        self._webcam_restart_id = 0

        self._build_ui()
        self.refresh_ports()
        self.webcam = WebcamCapture(self.camera_index.get())
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.root.after(33, self.update_ui)

    def _build_ui(self):
        header = tk.Frame(self.root, bg=BACKGROUND, padx=20, pady=16)
        header.pack(fill="x")

        tk.Label(
            header,
            text="Acoustic sensor",
            font=("TkDefaultFont", 20, "bold"),
            fg=TEXT,
            bg=BACKGROUND,
        ).pack(anchor="w")
        tk.Label(
            header,
            text="16 microphone channels · 16 kHz PCM",
            font=("TkDefaultFont", 10),
            fg=MUTED,
            bg=BACKGROUND,
        ).pack(anchor="w", pady=(2, 0))

        controls = tk.Frame(header, bg=BACKGROUND)
        controls.pack(fill="x", pady=(14, 0))
        tk.Label(controls, text="Serial port", fg=TEXT, bg=BACKGROUND).pack(side="left")
        self.port_combo = ttk.Combobox(
            controls,
            textvariable=self.port_name,
            state="readonly",
            width=28,
        )
        self.port_combo.pack(side="left", padx=(8, 6))
        ttk.Button(controls, text="Refresh", command=self.refresh_ports).pack(side="left")
        self.connect_button = ttk.Button(
            controls, text="Connect", command=self.toggle_connection
        )
        self.connect_button.pack(side="left", padx=(8, 14))
        self.status_label = tk.Label(
            controls,
            textvariable=self.status,
            fg=ACCENT,
            bg=BACKGROUND,
            anchor="w",
        )
        self.status_label.pack(side="left", fill="x", expand=True)

        self.tabs = ttk.Notebook(self.root)
        self.tabs.pack(fill="both", expand=True, padx=14, pady=4)
        self.channels_tab = tk.Frame(self.tabs, bg=BACKGROUND)
        self.camera_tab = tk.Frame(self.tabs, bg=BACKGROUND)
        self.tabs.add(self.channels_tab, text="Channels")
        self.tabs.add(self.camera_tab, text="Camera + map")

        grid = tk.Frame(self.channels_tab, bg=BACKGROUND, padx=4, pady=4)
        grid.pack(fill="both", expand=True)
        for column in range(4):
            grid.columnconfigure(column, weight=1, uniform="channel")
        for row in range(4):
            grid.rowconfigure(row, weight=1, uniform="channel")
        for channel in range(SAMPLE_COUNT):
            self.meters.append(ChannelMeter(grid, channel))

        self._build_camera_tab()

        footer = tk.Frame(self.root, bg=PANEL, padx=20, pady=10)
        footer.pack(fill="x", side="bottom")
        tk.Label(
            footer,
            textvariable=self.info,
            fg=MUTED,
            bg=PANEL,
            anchor="w",
        ).pack(fill="x")

    def _build_camera_tab(self):
        controls = tk.Frame(self.camera_tab, bg=BACKGROUND, padx=8, pady=8)
        controls.pack(fill="x")
        tk.Label(controls, text="◉ Webcam", fg=TEXT, bg=BACKGROUND).pack(side="left")
        tk.Spinbox(
            controls,
            from_=0,
            to=10,
            width=3,
            textvariable=self.camera_index,
        ).pack(side="left", padx=(5, 12))

        tk.Label(controls, text="↔ H FOV", fg=TEXT, bg=BACKGROUND).pack(side="left")
        tk.Spinbox(
            controls,
            from_=20,
            to=150,
            width=4,
            textvariable=self.horizontal_fov,
        ).pack(side="left", padx=(5, 12))
        tk.Label(controls, text="↕ V FOV", fg=TEXT, bg=BACKGROUND).pack(side="left")
        tk.Spinbox(
            controls,
            from_=15,
            to=120,
            width=4,
            textvariable=self.vertical_fov,
        ).pack(side="left", padx=(5, 12))
        tk.Label(controls, text="⌖ Map depth (m)", fg=TEXT, bg=BACKGROUND).pack(side="left")
        tk.Spinbox(
            controls,
            from_=0.25,
            to=5.0,
            increment=0.25,
            width=5,
            textvariable=self.depth_m,
        ).pack(side="left", padx=(5, 12))
        tk.Label(controls, text="♫ Band center (Hz)", fg=TEXT, bg=BACKGROUND).pack(side="left")
        tk.Spinbox(
            controls,
            from_=500,
            to=7000,
            increment=250,
            width=6,
            textvariable=self.center_frequency_hz,
        ).pack(side="left", padx=(5, 12))
        ttk.Button(controls, text="↻ Restart webcam", command=self.restart_webcam).pack(
            side="left"
        )

        calibration = tk.Frame(self.camera_tab, bg=BACKGROUND, padx=8, pady=8)
        calibration.pack(fill="x")
        for label, variable, start, end, increment, width in (
            ("▦ Grid %", self.grid_step_percent, 2, 10, 1, 3),
            ("⟳ Map Hz", self.map_update_rate, 1, 10, 1, 3),
            ("↔ H offset deg", self.horizontal_offset, -45, 45, 1, 5),
            ("↕ V offset deg", self.vertical_offset, -45, 45, 1, 5),
            ("⤾ Roll deg", self.image_rotation, -45, 45, 1, 5),
        ):
            tk.Label(calibration, text=label, fg=TEXT, bg=BACKGROUND).pack(side="left")
            tk.Spinbox(
                calibration,
                from_=start,
                to=end,
                increment=increment,
                width=width,
                textvariable=variable,
            ).pack(side="left", padx=(5, 12))

        self._build_parameter_help()

        tk.Label(
            self.camera_tab,
            textvariable=self.camera_status,
            fg=MUTED,
            bg=BACKGROUND,
            anchor="w",
            padx=8,
        ).pack(fill="x")
        self.camera_view = tk.Label(
            self.camera_tab,
            text="Waiting for webcam...",
            fg=TEXT,
            bg="#080d11",
            width=80,
            height=28,
        )
        self.camera_view.pack(fill="both", expand=True, padx=8, pady=(4, 8))

    def _build_parameter_help(self):
        guide_controls = tk.Frame(self.camera_tab, bg=BACKGROUND)
        guide_controls.pack(fill="x", padx=8, pady=(0, 4))
        self.guide_toggle_button = ttk.Button(
            guide_controls,
            text="ⓘ Hide control guide",
            command=self._toggle_parameter_help,
        )
        self.guide_toggle_button.pack(side="right")

        guide = tk.LabelFrame(
            self.camera_tab,
            text="Control guide",
            fg=TEXT,
            bg=BACKGROUND,
            padx=8,
            pady=6,
        )
        guide.pack(fill="x", padx=8, pady=(0, 6))
        self.parameter_guide = guide
        for column in range(3):
            guide.columnconfigure(column, weight=1, uniform="help")

        tk.Label(
            guide,
            text="Connect the sensor with the button at the top. Settings update the map live; restart the webcam only after changing its index.",
            fg=MUTED,
            bg=BACKGROUND,
            anchor="w",
            justify="left",
            wraplength=1000,
        ).grid(row=0, column=0, columnspan=3, sticky="ew", pady=(0, 5))

        help_items = (
            (
                "Webcam",
                "Camera device number (0 is usually the built-in/default camera). Choose another number if needed, then press Restart webcam.",
            ),
            (
                "Horizontal / vertical FOV",
                "The camera lens view in degrees. Set these to the webcam's actual field of view; wrong values stretch or misplace the heatmap.",
            ),
            (
                "Map depth",
                "Assumed distance plane in meters, not a measured source distance. It controls the map's physical width and height; begin near the sound source.",
            ),
            (
                "Band center",
                "Center frequency in Hz for the one-third-octave beamforming band. Choose a band where the sound is strong; higher bands can form narrower peaks.",
            ),
            (
                "Grid %",
                "Map grid spacing as a percentage of depth. Smaller values give more spatial detail but take longer; increase it if map processing is slow.",
            ),
            (
                "Map Hz",
                "Target map refreshes per second. Processing may be slower than this target; compare the measured map rate and duration shown under the image.",
            ),
            (
                "H / V offset",
                "Alignment adjustment in degrees: positive H moves the map right, positive V moves it up. Adjust until the sound peak lines up with its visible source.",
            ),
            (
                "Roll",
                "Rotates the acoustic map relative to the camera. Positive values turn it counter-clockwise; use this if the camera and sensor are tilted relative to each other.",
            ),
            (
                "Restart webcam",
                "Releases and reopens the selected camera device. Use after changing Webcam; it does not reset FOV or map-alignment settings.",
            ),
        )
        for index, (title, description) in enumerate(help_items):
            row, column = divmod(index, 3)
            cell = tk.Frame(guide, bg=PANEL, padx=7, pady=4)
            cell.grid(row=row + 1, column=column, sticky="nsew", padx=3, pady=3)
            tk.Label(
                cell,
                text=title,
                fg=TEXT,
                bg=PANEL,
                font=("TkDefaultFont", 9, "bold"),
                anchor="w",
            ).pack(fill="x")
            tk.Label(
                cell,
                text=description,
                fg=MUTED,
                bg=PANEL,
                justify="left",
                anchor="nw",
                wraplength=310,
            ).pack(fill="x")

    def _toggle_parameter_help(self):
        if self.parameter_guide.winfo_manager():
            self.parameter_guide.pack_forget()
            self.guide_toggle_button.configure(text="ⓘ Show control guide")
        else:
            self.parameter_guide.pack(fill="x", padx=8, pady=(0, 6))
            self.guide_toggle_button.configure(text="ⓘ Hide control guide")

    def refresh_ports(self):
        current = self.port_name.get()
        available = list(list_ports.comports())
        self.ports = {
            f"{port.device} - {port.description}": port.device
            for port in available
        }
        choices = list(self.ports)
        self.port_combo.configure(values=choices)
        if current in self.ports:
            self.port_name.set(current)
        elif choices:
            self.port_name.set(choices[0])
        else:
            self.port_name.set("")
            self.status.set("No serial ports found")

    def toggle_connection(self):
        if self.reader is not None and self.reader.snapshot()[1]:
            self.reader.stop()
            self.status.set("Disconnecting...")
            self.connect_button.configure(state="disabled")
            return

        port = self.ports.get(self.port_name.get())
        if not port:
            self.status.set("Select a serial port")
            return

        self.reader = SerialReader(port)
        self.reader.start()
        settings = self._current_map_settings() or DEFAULT_MAP_SETTINGS
        self.mapper = AcoularMapWorker(self.reader, settings)
        self.mapper.start()
        self.status.set(f"Connecting to {port}...")
        self.connect_button.configure(state="disabled")

    def _current_map_settings(self):
        try:
            horizontal_fov = self.horizontal_fov.get()
            vertical_fov = self.vertical_fov.get()
            depth = self.depth_m.get()
            frequency = self.center_frequency_hz.get()
            grid_step = self.grid_step_percent.get()
            update_rate = self.map_update_rate.get()
            horizontal_offset = self.horizontal_offset.get()
            vertical_offset = self.vertical_offset.get()
            rotation = self.image_rotation.get()
        except tk.TclError:
            return None

        if (
            not 20 <= horizontal_fov <= 150
            or not 15 <= vertical_fov <= 120
            or not 0.25 <= depth <= 5.0
            or not 500 <= frequency <= 7000
            or not 2 <= grid_step <= 10
            or not 1 <= update_rate <= 10
            or not -45 <= horizontal_offset <= 45
            or not -45 <= vertical_offset <= 45
            or not -45 <= rotation <= 45
        ):
            return None
        return MapSettings(
            horizontal_fov,
            vertical_fov,
            depth,
            frequency,
            grid_step / 100.0,
            update_rate,
            horizontal_offset,
            vertical_offset,
            rotation,
        )

    def restart_webcam(self):
        try:
            camera_index = self.camera_index.get()
        except tk.TclError:
            self.camera_status.set("Camera index must be an integer")
            return

        self._webcam_restart_id += 1
        restart_id = self._webcam_restart_id
        if self.webcam is not None:
            self.webcam.stop()
            self.camera_status.set(f"Stopping webcam before opening {camera_index}...")
            self._wait_for_webcam_stop(
                camera_index,
                time.monotonic() + 2.0,
                restart_id,
            )
            return
        self._open_webcam(camera_index)

    def _wait_for_webcam_stop(self, camera_index, deadline, restart_id):
        if restart_id != self._webcam_restart_id:
            return
        if self.webcam is None or not self.webcam.is_alive:
            if self.webcam is not None:
                self.webcam.join(0)
            self._open_webcam(camera_index)
        elif time.monotonic() >= deadline:
            self.camera_status.set(
                "The old webcam thread is still stopping; restart was cancelled"
            )
        else:
            self.root.after(
                50,
                lambda: self._wait_for_webcam_stop(
                    camera_index,
                    deadline,
                    restart_id,
                ),
            )

    def _open_webcam(self, camera_index):
        self.webcam = WebcamCapture(camera_index)

    def update_ui(self):
        if self.reader is not None:
            (
                connected,
                active,
                error,
                sequence,
                samples,
                levels,
                received,
                dropped,
                last_frame_time,
                waveform_history,
            ) = self.reader.snapshot()

            if connected:
                age = time.monotonic() - last_frame_time if last_frame_time else 0.0
                suffix = " · no recent audio" if age >= 0.5 else ""
                self.status.set(f"Connected: {self.reader.port_name}{suffix}")
                self.connect_button.configure(text="Disconnect", state="normal")
            elif active:
                self.status.set(f"Connecting to {self.reader.port_name}...")
                self.connect_button.configure(state="disabled")
            else:
                self.status.set(f"Connection error: {error}" if error else "Disconnected")
                self.connect_button.configure(text="Connect", state="normal")
                if self.mapper is not None:
                    self.mapper.stop()
                    self.mapper.join(0.2)
                    self.mapper = None
                self.reader.join(0.2)
                self.reader = None

            if sequence is not None:
                for meter, sample, rms, history in zip(
                    self.meters,
                    samples,
                    levels,
                    waveform_history,
                ):
                    meter.update(sample, rms, history)
                self.info.set(
                    f"Frame {sequence}   ·   Received {received:,}   ·   "
                    f"Missing {dropped:,}"
                )

        settings = self._current_map_settings()
        if self.mapper is not None and settings is not None:
            self.mapper.update_settings(settings)
        self._update_camera()
        self.root.after(33, self.update_ui)

    def _update_camera(self):
        if self.tabs.select() != str(self.camera_tab):
            return
        if self.webcam is None:
            self.camera_status.set("Webcam is not running")
            return

        frame, active, error = self.webcam.snapshot()
        if frame is None:
            self.camera_status.set(error or ("Starting webcam..." if active else "Webcam unavailable"))
            return

        settings = self._current_map_settings()
        if settings is None:
            message = "Invalid map settings"
            levels = None
        elif self.mapper is None:
            message = "Connect the sensor to calculate an Acoular map"
            levels = None
        else:
            (
                levels,
                map_settings,
                error,
                map_duration,
                map_updated_at,
                map_rate_hz,
            ) = self.mapper.snapshot()
            requested_settings = settings
            if error:
                message = f"Acoular error: {error}"
                levels = None
            elif levels is None:
                message = "No current map: waiting for signal or samples..."
            else:
                settings = map_settings._replace(
                    update_rate_hz=requested_settings.update_rate_hz,
                    horizontal_offset_degrees=requested_settings.horizontal_offset_degrees,
                    vertical_offset_degrees=requested_settings.vertical_offset_degrees,
                    rotation_degrees=requested_settings.rotation_degrees,
                )

        if levels is not None:
            frame, peak_index = apply_acoustic_overlay(frame, levels, settings)
            x_index, y_index = peak_index
            x_extent = settings.depth_m * math.tan(
                math.radians(settings.horizontal_fov_degrees / 2.0)
            )
            y_extent = settings.depth_m * math.tan(
                math.radians(settings.vertical_fov_degrees / 2.0)
            )
            peak_x = -x_extent + 2.0 * x_extent * x_index / (levels.shape[0] - 1)
            peak_y = -y_extent + 2.0 * y_extent * y_index / (levels.shape[1] - 1)
            message = (
                f"Acoular 1/3-octave {settings.center_frequency_hz} Hz, "
                f"plane {settings.depth_m:.2f} m, peak x={peak_x:+.2f} "
                f"y={peak_y:+.2f} m · {map_duration * 1000:.0f} ms"
            )
            if map_rate_hz > 0.0:
                message += f" · {map_rate_hz:.1f} maps/s"
            cv2.putText(
                frame,
                f"{settings.center_frequency_hz} Hz / {settings.depth_m:.2f} m",
                (14, 28),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.6,
                (0, 255, 255),
                2,
                cv2.LINE_AA,
            )
            age = max(0.0, time.monotonic() - map_updated_at)
            if age > max(0.5, 2.0 / settings.update_rate_hz):
                message = f"Stale map ({age:.1f}s) · {message}"
                cv2.putText(
                    frame,
                    "STALE",
                    (14, 58),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.7,
                    (0, 0, 255),
                    2,
                    cv2.LINE_AA,
                )
        else:
            cv2.putText(
                frame,
                message[:80],
                (14, 28),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.6,
                (230, 238, 244),
                2,
                cv2.LINE_AA,
            )
        self.camera_status.set(message)

        image = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
        target_width = max(self.camera_view.winfo_width() - 8, 320)
        target_height = max(self.camera_view.winfo_height() - 8, 240)
        image.thumbnail((target_width, target_height), Image.Resampling.LANCZOS)
        self.camera_photo = ImageTk.PhotoImage(image=image)
        self.camera_view.configure(image=self.camera_photo, text="")

    def close(self):
        if self.reader is not None:
            self.reader.stop()
            self.reader.join(0.5)
        if self.mapper is not None:
            self.mapper.stop()
            self.mapper.join(0.5)
        if self.webcam is not None:
            self.webcam.stop()
            self.webcam.join(0.5)
        self.root.destroy()


def waveform_coordinates(samples, width, graph_top, graph_bottom):
    if not samples:
        return ()

    left = 4
    right = max(width - 4, left + 1)
    span = right - left
    intervals = max(HISTORY_POINT_COUNT - 1, len(samples) - 1, 1)
    center = (graph_top + graph_bottom) / 2.0
    amplitude = (graph_bottom - graph_top) / 2.0
    coordinates = []
    for index, sample in enumerate(samples):
        x = right - (len(samples) - 1 - index) * span / intervals
        y = center - max(-32768, min(32767, sample)) * amplitude / 32768.0
        coordinates.extend((x, y))
    return tuple(coordinates)


def apply_acoustic_overlay(frame, levels_db, settings=DEFAULT_MAP_SETTINGS):
    levels = np.asarray(levels_db, dtype=np.float64)
    if levels.ndim != 2 or min(levels.shape) < 2:
        return frame, (0, 0)

    finite = np.isfinite(levels)
    if not np.any(finite):
        return frame, (0, 0)
    peak_x, peak_y = np.unravel_index(np.argmax(np.where(finite, levels, -np.inf)), levels.shape)
    peak = float(levels[peak_x, peak_y])
    normalized = np.clip((levels - (peak - 15.0)) / 15.0, 0.0, 1.0)
    normalized = np.where(finite, normalized, 0.0)
    height, width = frame.shape[:2]
    projection_settings = (
        settings.horizontal_fov_degrees,
        settings.vertical_fov_degrees,
        settings.depth_m,
        settings.horizontal_offset_degrees,
        settings.vertical_offset_degrees,
        settings.rotation_degrees,
    )
    map_x, map_y = _projection_maps(width, height, levels.shape, projection_settings)
    rotation = math.radians(settings.rotation_degrees)
    cosine = math.cos(rotation)
    sine = math.sin(rotation)
    x_extent = settings.depth_m * math.tan(
        math.radians(settings.horizontal_fov_degrees / 2.0)
    )
    y_extent = settings.depth_m * math.tan(
        math.radians(settings.vertical_fov_degrees / 2.0)
    )
    source_map = np.flipud(normalized.T).astype(np.float32)
    image_map = cv2.remap(
        source_map,
        map_x,
        map_y,
        interpolation=cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=0.0,
    )
    heatmap = cv2.applyColorMap(np.uint8(image_map * 255.0), cv2.COLORMAP_TURBO)
    alpha = (image_map * 0.55)[:, :, np.newaxis]
    blended = (
        frame.astype(np.float32) * (1.0 - alpha)
        + heatmap.astype(np.float32) * alpha
    ).astype(np.uint8)
    image = np.where((image_map > 0.03)[:, :, np.newaxis], blended, frame)

    array_angle_x = math.atan(
        (-x_extent + 2.0 * x_extent * peak_x / (levels.shape[0] - 1))
        / settings.depth_m
    )
    array_angle_y = math.atan(
        (-y_extent + 2.0 * y_extent * peak_y / (levels.shape[1] - 1))
        / settings.depth_m
    )
    camera_angle_x = (
        cosine * array_angle_x
        - sine * array_angle_y
        + math.radians(settings.horizontal_offset_degrees)
    )
    camera_angle_y = (
        sine * array_angle_x
        + cosine * array_angle_y
        + math.radians(settings.vertical_offset_degrees)
    )
    pixel_x = (
        math.tan(camera_angle_x)
        / math.tan(math.radians(settings.horizontal_fov_degrees / 2.0))
        + 1.0
    ) * (width - 1) / 2.0
    pixel_y = (
        1.0
        - math.tan(camera_angle_y)
        / math.tan(math.radians(settings.vertical_fov_degrees / 2.0))
    ) * (height - 1) / 2.0
    if 0 <= pixel_x < width and 0 <= pixel_y < height:
        point = (round(pixel_x), round(pixel_y))
        cv2.circle(image, point, 12, (0, 255, 255), 2, cv2.LINE_AA)
        cv2.drawMarker(
            image,
            point,
            (0, 255, 255),
            cv2.MARKER_CROSS,
            24,
            2,
            cv2.LINE_AA,
        )
    return image, (peak_x, peak_y)


@lru_cache(maxsize=16)
def _projection_maps(width, height, map_shape, settings):
    x_count, y_count = map_shape
    horizontal_fov, vertical_fov, depth, horizontal_offset, vertical_offset, roll = (
        settings
    )
    camera_x = np.arctan(
        (2.0 * np.arange(width, dtype=np.float32) / max(width - 1, 1) - 1.0)
        * math.tan(math.radians(horizontal_fov / 2.0))
    )
    camera_y = np.arctan(
        (1.0 - 2.0 * np.arange(height, dtype=np.float32) / max(height - 1, 1))
        * math.tan(math.radians(vertical_fov / 2.0))
    )
    camera_x_grid, camera_y_grid = np.meshgrid(camera_x, camera_y)
    camera_x_grid -= math.radians(horizontal_offset)
    camera_y_grid -= math.radians(vertical_offset)
    rotation = math.radians(roll)
    cosine = math.cos(rotation)
    sine = math.sin(rotation)
    array_x = cosine * camera_x_grid + sine * camera_y_grid
    array_y = -sine * camera_x_grid + cosine * camera_y_grid
    x_extent = depth * math.tan(math.radians(horizontal_fov / 2.0))
    y_extent = depth * math.tan(math.radians(vertical_fov / 2.0))
    physical_x = depth * np.tan(array_x)
    physical_y = depth * np.tan(array_y)
    map_x = (physical_x + x_extent) * (x_count - 1) / (2.0 * x_extent)
    map_y = (y_extent - physical_y) * (y_count - 1) / (2.0 * y_extent)
    return map_x.astype(np.float32), map_y.astype(np.float32)


def _beamforming_settings(settings):
    return (
        settings.horizontal_fov_degrees,
        settings.vertical_fov_degrees,
        settings.depth_m,
        settings.center_frequency_hz,
        settings.grid_step_fraction,
    )


def main():
    root = tk.Tk()
    AcousticViewer(root)
    root.mainloop()


if __name__ == "__main__":
    main()
