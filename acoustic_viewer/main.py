import math
import threading
import tkinter as tk
from tkinter import ttk

import serial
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
        self.ports = {}
        self.port_name = tk.StringVar()
        self.status = tk.StringVar(value="Disconnected")
        self.info = tk.StringVar(value="No samples received")
        self.meters = []

        self._build_ui()
        self.refresh_ports()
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

        grid = tk.Frame(self.root, bg=BACKGROUND, padx=14, pady=4)
        grid.pack(fill="both", expand=True)
        for column in range(4):
            grid.columnconfigure(column, weight=1, uniform="channel")
        for row in range(4):
            grid.rowconfigure(row, weight=1, uniform="channel")
        for channel in range(SAMPLE_COUNT):
            self.meters.append(ChannelMeter(grid, channel))

        footer = tk.Frame(self.root, bg=PANEL, padx=20, pady=10)
        footer.pack(fill="x", side="bottom")
        tk.Label(
            footer,
            textvariable=self.info,
            fg=MUTED,
            bg=PANEL,
            anchor="w",
        ).pack(fill="x")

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
        self.status.set(f"Connecting to {port}...")
        self.connect_button.configure(state="disabled")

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
                self.reader = None

            if sequence is not None:
                for meter, sample, rms in zip(self.meters, samples, levels):
                    meter.update(sample, rms)
                self.info.set(
                    f"Frame {sequence}   ·   Received {received:,}   ·   "
                    f"Missing {dropped:,}"
                )

        self.root.after(33, self.update_ui)

    def close(self):
        if self.reader is not None:
            self.reader.stop()
        self.root.destroy()


def main():
    root = tk.Tk()
    AcousticViewer(root)
    root.mainloop()


if __name__ == "__main__":
    main()
