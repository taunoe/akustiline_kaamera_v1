# Acoustic sensor viewer

A small Tkinter application that reads the RP2350 firmware's USB CDC stream
and shows the latest signed PCM sample and a short-window RMS level for each
microphone (M1-M16).

## venv

```sh
python3 -m venv .venv

source .venv/bin/activate

deactivate
```

## Run

Python 3.10 or later and Tkinter are required. From this directory:

```sh
python3 -m pip install -r requirements.txt
python3 main.py
```

Choose the board's USB serial port and select **Connect**. The serial baud
setting is ignored by USB CDC. The viewer expects the 38-byte `AC` frames
documented in `firmware/acoustic_sensor/README.md`.

Run the protocol tests with:

```sh
python3 -m unittest
```
