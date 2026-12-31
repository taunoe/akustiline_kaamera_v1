# Acoustic sensor viewer

A small Tkinter application that reads the RP2350 firmware's USB CDC stream,
shows the latest signed PCM sample and RMS level for each microphone, and
overlays the estimated sound direction on a webcam image.

## venv

```sh
python3 -m venv .venv

source .venv/bin/activate

deactivate
```

## Run

Python 3.10 or later and Tkinter are required. From this directory:

```sh
python -m venv .venv
. .venv/bin/activate

python3 -m pip install -r requirements.txt
python3 main.py
```

On Windows, activate with `.venv\Scripts\activate` instead.
Choose the board's USB serial port and select **Connect**. Open the **Camera +
sound** tab to see the webcam overlay. Camera index 0 and horizontal/vertical
fields of view are initial guesses; change them to match the attached webcam.
The serial baud setting is ignored by USB CDC. The viewer expects the 38-byte
`AC` frames documented in `firmware/acoustic_sensor/README.md`.

The overlay estimates far-field direction from the synchronized microphone
channels using SRP-PHAT and projects azimuth/elevation into the image. It does
not estimate source distance. Accurate pixel alignment depends on camera FOV,
orientation, and microphone/camera alignment; the default FOV values may need
calibration.

Run the protocol tests with:

```sh
python3 -m unittest
```

The tests also include a synthetic plane-wave direction check.
