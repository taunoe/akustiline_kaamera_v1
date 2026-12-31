from collections import deque
import math
import threading
import time
import tkinter as tk
from tkinter import ttk

import cv2
import serial
from PIL import Image, ImageTk
from serial.tools import list_ports

from localization import DirectionEstimator, WINDOW_SIZE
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
            return tuple(self._audio_window), self._last_frame_time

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


class SoundDirectionWorker:
    def __init__(self, reader):
        self.reader = reader
        self.estimator = DirectionEstimator()
        self._stop_event = threading.Event()
        self._lock = threading.Lock()
        self._direction = None
        self._error = ""
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self):
        self._thread.start()

    def stop(self):
        self._stop_event.set()

    def snapshot(self):
        with self._lock:
            return self._direction, self._error

    def _run(self):
        while not self._stop_event.is_set():
            samples, last_frame_time = self.reader.audio_window()
            direction = None
            if (
                len(samples) >= WINDOW_SIZE
                and time.monotonic() - last_frame_time < 0.5
            ):
                try:
                    direction = self.estimator.estimate(samples)
                except (ValueError, FloatingPointError) as error:
                    with self._lock:
                        self._error = str(error)
                    return

            with self._lock:
                self._direction = direction
            self._stop_event.wait(0.12)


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
        self.localizer = None
        self.webcam = None
        self.ports = {}
        self.port_name = tk.StringVar()
        self.camera_index = tk.IntVar(value=0)
        self.horizontal_fov = tk.IntVar(value=70)
        self.vertical_fov = tk.IntVar(value=45)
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
        self.tabs.add(self.camera_tab, text="Camera + sound")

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
        self.localizer = SoundDirectionWorker(self.reader)
        self.localizer.start()
        self.status.set(f"Connecting to {port}...")
        self.connect_button.configure(state="disabled")

    def restart_webcam(self):
        try:
            camera_index = self.camera_index.get()
            horizontal_fov = self.horizontal_fov.get()
            vertical_fov = self.vertical_fov.get()
        except tk.TclError:
            self.camera_status.set("Camera index and FOV values must be integers")
            return

        if not 20 <= horizontal_fov <= 150 or not 15 <= vertical_fov <= 120:
            self.camera_status.set("FOV must be H: 20-150, V: 15-120 degrees")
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
                if self.localizer is not None:
                    self.localizer.stop()
                    self.localizer = None
                self.reader = None

            if sequence is not None:
                for meter, sample, rms in zip(self.meters, samples, levels):
                    meter.update(sample, rms)
                self.info.set(
                    f"Frame {sequence}   ·   Received {received:,}   ·   "
                    f"Missing {dropped:,}"
                )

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

        direction = None
        localization_error = ""
        if self.localizer is not None:
            direction, localization_error = self.localizer.snapshot()

        height, width = frame.shape[:2]
        if direction is None:
            message = localization_error or "Waiting for a stable sound direction..."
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
        else:
            try:
                horizontal_fov = min(max(self.horizontal_fov.get(), 20), 150)
                vertical_fov = min(max(self.vertical_fov.get(), 15), 120)
            except tk.TclError:
                horizontal_fov, vertical_fov = 70, 45

            azimuth = math.radians(direction.azimuth_degrees)
            elevation = math.radians(direction.elevation_degrees)
            x = width / 2 + width / (2 * math.tan(math.radians(horizontal_fov / 2))) * math.tan(azimuth)
            y = height / 2 - height / (2 * math.tan(math.radians(vertical_fov / 2))) * math.tan(elevation)
            message = (
                f"Direction az {direction.azimuth_degrees:+.1f} deg, "
                f"el {direction.elevation_degrees:+.1f} deg "
                f"(peak contrast {direction.contrast:.2f})"
            )
            self.camera_status.set(message)
            if 0 <= x < width and 0 <= y < height:
                point = (round(x), round(y))
                cv2.circle(frame, point, 18, (0, 255, 255), 3, cv2.LINE_AA)
                cv2.drawMarker(
                    frame,
                    point,
                    (0, 255, 255),
                    cv2.MARKER_CROSS,
                    32,
                    2,
                    cv2.LINE_AA,
                )
                cv2.putText(
                    frame,
                    message,
                    (14, 28),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.55,
                    (0, 255, 255),
                    2,
                    cv2.LINE_AA,
                )
            else:
                self.camera_status.set(f"{message} - outside configured camera FOV")

        image = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
        self.camera_photo = ImageTk.PhotoImage(image=image)
        self.camera_view.configure(image=self.camera_photo, text="")

    def close(self):
        if self.reader is not None:
            self.reader.stop()
        if self.localizer is not None:
            self.localizer.stop()
        if self.webcam is not None:
            self.webcam.stop()
        self.root.destroy()


def main():
    root = tk.Tk()
    AcousticViewer(root)
    root.mainloop()


if __name__ == "__main__":
    main()
