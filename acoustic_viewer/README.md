# Acoustic sensor viewer

A small Tkinter application that reads the RP2350 firmware's USB CDC stream,
shows each microphone's recent waveform, latest signed PCM sample, and RMS
level, and overlays an Acoular beamforming map on a webcam image.

## venv

```sh
python3 -m venv .venv

source .venv/bin/activate

deactivate
```

## Run

Python 3.11-3.14 and Tkinter are required. From this directory:

```sh
python -m venv .venv
. .venv/bin/activate

python3 -m pip install -r requirements.txt
python3 main.py
```

On Windows, activate with `.venv\Scripts\activate` instead.
Choose the board's USB serial port and select **Connect**. Open the **Camera +
map** tab to see the webcam overlay. Camera index 0 and horizontal/vertical
fields of view are initial guesses; change them to match the attached webcam.
The map depth defaults to 1 m and is a fixed analysis plane, not a measured
source distance. The band-center control selects a one-third-octave Acoular
beamforming band. Grid percentage trades spatial detail for processing time;
the update-rate control sets the target map refresh frequency. Processing time
and achieved map rate are shown below the image.
Horizontal/vertical offsets and roll adjust the map-to-camera alignment.
Positive horizontal offset moves the map right; positive vertical offset moves
it up; positive roll rotates the map counter-clockwise.
The Camera + map controls include small symbols to make each setting easier to
identify. Use **ⓘ Hide control guide** to collapse the on-page explanations;
the same button changes to **ⓘ Show control guide** to restore them.
The serial baud setting is ignored by USB CDC. The viewer expects the 38-byte
`AC` frames documented in `firmware/acoustic_sensor/README.md`.

### Camera + map controls

- **Webcam** selects the camera device index. Press **Restart webcam** after
  changing it; index 0 is usually the default camera.
- **Horizontal / vertical FOV** should match the camera lens. Incorrect values
  distort the position and shape of the projected map.
- **Map depth** selects an assumed analysis plane in meters. It is not a
  measured distance; start with an estimate of how far away the source is.
- **Band center** selects the center of the one-third-octave frequency band.
  Try a frequency range where the sound is strongest.
- **Grid %** controls spatial resolution. Lower values show more detail but
  take longer to calculate; raise it if processing cannot keep up.
- **Map Hz** is the target refresh rate. Actual map rate and calculation
  duration are displayed under the camera image.
- **H / V offset** align the array's map with the camera: positive H moves
  right, positive V moves up.
- **Roll** rotates the map; positive values rotate counter-clockwise.

On the **Channels** tab, each microphone card plots its recent waveform over
approximately two seconds. The line is downsampled for display; the numeric
sample and RMS bar continue to show the latest reading and level.

The overlay uses Acoular's frequency-domain delay-and-sum beamformer with the
16 microphone positions and the latest 1024 synchronized samples. The resulting
map is projected across the configured camera field of view at the selected
depth. It is relative acoustic intensity, not calibrated sound pressure or
absolute source range. Accurate alignment requires the camera and array axes
to be calibrated. A stale-map indicator appears when incoming audio or map
processing stops; temporal smoothing reduces flicker between updates.

Run the tests with:

```sh
python3 -m unittest
```

The tests include a synthetic point-source beamforming check on the selected
depth plane.
