# xtion-to-webcam

Use an ASUS Xtion Pro Live as a normal webcam, the same way you'd plug in a
RealSense and start streaming.

```
Xtion --OpenNI2--> Python (ctypes) --pyvirtualcam--> "OBS Virtual Camera" --> Teams / Zoom / Discord / Chrome
```

The Xtion is not a UVC camera: its RGB stream only exists behind OpenNI2.
This repo reads that stream and republishes it through the virtual-camera
driver that ships with OBS.

## Requirements (Windows)

- ASUS Xtion Pro Live (the model with an RGB camera).
- [OpenNI2 2.2.0.33 x64](https://structure.io/openni) including its driver.
  Device Manager should list a `PrimeSense Carmine` device.
- [OBS Studio](https://obsproject.com/) — only for the virtual-camera driver.
  OBS itself does not need to be running.
- Python 3.9+.

## Setup

```powershell
.\setup.ps1
```

## Run it as a webcam

```powershell
.\.venv\Scripts\python.exe -m xtion_webcam
```

Then choose **OBS Virtual Camera** as the camera in any app.

## Example: MediaPipe pose overlay

```powershell
.\.venv\Scripts\python.exe examples\mediapipe_pose.py
```

Draws the pose skeleton on the Xtion feed and streams the result to the
virtual camera, with a preview window (ESC quits). The first run downloads a
~5.8 MB pose model into `examples/models/`.

## Test

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

## Troubleshooting

- **No device found** — prefer a USB 2.0 port. If it still fails, apply the
  `FWUpdate_5_8_22.zip` firmware patch from ASUS; after that the camera
  works with OpenNI2 only.
- **`OpenNI2.dll not found`** — install OpenNI2, or point `OPENNI2_REDIST`
  at its `Redist` folder.
- **App shows nothing** — pick `OBS Virtual Camera`. The driver allows one
  consumer at a time.
- **`pyvirtualcam` fails to open the camera** — stop OBS's own
  *Start Virtual Camera*; this process owns the device instead.
