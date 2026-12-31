from collections import deque
import math
import threading
import time
import tkinter as tk
from tkinter import ttk

from acoular_map import (
    DEFAULT_MAP_SETTINGS,
    WINDOW_SIZE,
    MapSettings,
    compute_map,
)

import cv2
import numpy as np
import serial
from PIL import Image, ImageTk
from serial.tools import list_ports

from protocol import FrameDecoder, SAMPLE_COUNT


BACKGROUND = "#101820"
PANEL = "#192631"
TEXT = "#e7eef4"
MUTED = "#91a3b0"
ACCENT = "#43c6ac"
BAR_BACKGROUND = "#31434f"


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
        self._received_frames = 0
        self._dropped_frames = 0
        self._audio_window = deque(maxlen=WINDOW_SIZE)
        self._last_frame_time = 0.0
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self):
        self._thread.start()

    def stop(self):
        self._stop_event.set()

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
        self._map = None
        self._map_settings = settings
        self._error = ""
        self._thread = threading.Thread(target=self._run, daemon=True)

    def update_settings(self, settings):
        with self._lock:
            self._settings = settings

    def start(self):
        self._thread.start()

    def stop(self):
        self._stop_event.set()

    def snapshot(self):
        with self._lock:
            return self._map, self._map_settings, self._error

    def _run(self):
        last_sequence = None
        last_settings = None
        while not self._stop_event.is_set():
            samples, sequence, last_frame_time = self.reader.audio_window()
            with self._lock:
                settings = self._settings

            if sequence is None or time.monotonic() - last_frame_time >= 0.5:
                with self._lock:
                    self._map = None
                    self._error = ""
                last_sequence = None
                last_settings = settings
            elif (
                len(samples) >= WINDOW_SIZE
                and (sequence != last_sequence or settings != last_settings)
            ):
                try:
                    result = compute_map(samples, settings)
                except (
                    ImportError,
                    OSError,
                    RuntimeError,
                    TypeError,
                    ValueError,
                    FloatingPointError,
                ) as error:
                    with self._lock:
                        self._error = str(error)
                    return
                with self._lock:
                    self._map = result
                    self._map_settings = settings
                    self._error = ""
                last_sequence = sequence
                last_settings = settings
            self._stop_event.wait(0.25)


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
            height=22,
            bg=PANEL,
            highlightthickness=0,
        )
        self.canvas.pack(fill="x", pady=(8, 0))

    def update(self, sample, rms):
        self.value.configure(text=f"{sample:+6d}")
        self.canvas.delete("all")
        width = max(self.canvas.winfo_width(), 120)
        self.canvas.create_rectangle(
            0, 2, width, 20, fill=BAR_BACKGROUND, outline=BAR_BACKGROUND
        )
        level_width = round(width * min(rms / 32768.0, 1.0))
        if level_width:
            self.canvas.create_rectangle(
                0, 2, level_width, 20, fill=ACCENT, outline=ACCENT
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
        self.status = tk.StringVar(value="Disconnected")
        self.info = tk.StringVar(value="No samples received")
        self.camera_status = tk.StringVar(value="Starting webcam...")
        self.meters = []
        self.camera_photo = None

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
        tk.Label(controls, text="Webcam", fg=TEXT, bg=BACKGROUND).pack(side="left")
        tk.Spinbox(
            controls,
            from_=0,
            to=10,
            width=3,
            textvariable=self.camera_index,
        ).pack(side="left", padx=(5, 12))

        tk.Label(controls, text="Horizontal FOV", fg=TEXT, bg=BACKGROUND).pack(side="left")
        tk.Spinbox(
            controls,
            from_=20,
            to=150,
            width=4,
            textvariable=self.horizontal_fov,
        ).pack(side="left", padx=(5, 12))
        tk.Label(controls, text="Vertical FOV", fg=TEXT, bg=BACKGROUND).pack(side="left")
        tk.Spinbox(
            controls,
            from_=15,
            to=120,
            width=4,
            textvariable=self.vertical_fov,
        ).pack(side="left", padx=(5, 12))
        tk.Label(controls, text="Map depth (m)", fg=TEXT, bg=BACKGROUND).pack(side="left")
        tk.Spinbox(
            controls,
            from_=0.25,
            to=5.0,
            increment=0.25,
            width=5,
            textvariable=self.depth_m,
        ).pack(side="left", padx=(5, 12))
        tk.Label(controls, text="Band center (Hz)", fg=TEXT, bg=BACKGROUND).pack(side="left")
        tk.Spinbox(
            controls,
            from_=500,
            to=7000,
            increment=250,
            width=6,
            textvariable=self.center_frequency_hz,
        ).pack(side="left", padx=(5, 12))
        ttk.Button(controls, text="Restart webcam", command=self.restart_webcam).pack(
            side="left"
        )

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
        except tk.TclError:
            return None

        if (
            not 20 <= horizontal_fov <= 150
            or not 15 <= vertical_fov <= 120
            or not 0.25 <= depth <= 5.0
            or not 500 <= frequency <= 7000
        ):
            return None
        return MapSettings(horizontal_fov, vertical_fov, depth, frequency)

    def restart_webcam(self):
        try:
            camera_index = self.camera_index.get()
        except tk.TclError:
            self.camera_status.set("Camera index must be an integer")
            return

        if self._current_map_settings() is None:
            self.camera_status.set(
                "Map settings must be H: 20-150, V: 15-120 deg, "
                "depth: 0.25-5 m, frequency: 500-7000 Hz"
            )
            return

        if self.webcam is not None:
            self.webcam.stop()
        self.camera_status.set(f"Opening webcam {camera_index}...")
        self.root.after(500, lambda: self._open_webcam(camera_index))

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
            ) = self.reader.snapshot()

            if connected:
                self.status.set(f"Connected: {self.reader.port_name}")
                self.connect_button.configure(text="Disconnect", state="normal")
            elif active:
                self.status.set(f"Connecting to {self.reader.port_name}...")
                self.connect_button.configure(state="disabled")
            else:
                self.status.set(f"Connection error: {error}" if error else "Disconnected")
                self.connect_button.configure(text="Connect", state="normal")
                if self.mapper is not None:
                    self.mapper.stop()
                    self.mapper = None
                self.reader = None

            if sequence is not None:
                for meter, sample, rms in zip(self.meters, samples, levels):
                    meter.update(sample, rms)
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
            levels, map_settings, error = self.mapper.snapshot()
            if error:
                message = f"Acoular error: {error}"
                levels = None
            elif levels is None:
                message = "Waiting for acoustic samples..."
            else:
                settings = map_settings

        if levels is not None:
            frame, peak_index = apply_acoustic_overlay(frame, levels)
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
                f"y={peak_y:+.2f} m"
            )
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
        self.camera_photo = ImageTk.PhotoImage(image=image)
        self.camera_view.configure(image=self.camera_photo, text="")

    def close(self):
        if self.reader is not None:
            self.reader.stop()
        if self.mapper is not None:
            self.mapper.stop()
        if self.webcam is not None:
            self.webcam.stop()
        self.root.destroy()


def apply_acoustic_overlay(frame, levels_db):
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
    image_map = cv2.resize(
        np.flipud(normalized.T).astype(np.float32),
        (width, height),
        interpolation=cv2.INTER_LINEAR,
    )
    heatmap = cv2.applyColorMap(np.uint8(image_map * 255.0), cv2.COLORMAP_TURBO)
    alpha = (image_map * 0.55)[:, :, np.newaxis]
    blended = (
        frame.astype(np.float32) * (1.0 - alpha)
        + heatmap.astype(np.float32) * alpha
    ).astype(np.uint8)
    image = np.where((image_map > 0.03)[:, :, np.newaxis], blended, frame)

    point = (
        round(peak_x * (width - 1) / (levels.shape[0] - 1)),
        round((levels.shape[1] - 1 - peak_y) * (height - 1) / (levels.shape[1] - 1)),
    )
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


def main():
    root = tk.Tk()
    AcousticViewer(root)
    root.mainloop()


if __name__ == "__main__":
    main()
