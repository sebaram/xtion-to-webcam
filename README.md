# xtion-to-webcam

Use an ASUS Xtion Pro Live as a normal webcam, with the same "it's just a
camera now" experience as an Intel RealSense.

```
Xtion --OpenNI2--> xtion_webcam --shared memory--> Xtion Virtual Camera --> Teams / Zoom / Discord / OpenCV
```

No OBS, no pyvirtualcam, no administrator rights. `driver/` contains our own
user-mode DirectShow virtual-camera filter; the only Python dependency is numpy.

## Requirements (Windows)

- ASUS Xtion Pro Live (the model with an RGB camera).
- [OpenNI2 2.2.0.33 x64](https://structure.io/openni) and its driver.
  Device Manager should list a `PrimeSense Carmine` device.
- Python 3.9+ (64-bit).
- MSVC 2019/2022 only if you want to rebuild the driver; prebuilt x64 and x86
  DLLs are included.

## Setup

```powershell
.\setup.ps1
```

This creates `.venv`, installs numpy, and registers the virtual camera for the
current user (`HKCU`, no elevation).

## Run

Taskbar app (NVIDIA-Broadcast-style control):

```powershell
.\.venv\Scripts\python.exe -m xtion_webcam.tray
```

Click the tray icon to open the control menu: **RGB / Depth** at any supported
size, **Mirror**, and **Quit.** Size and source switches apply within a second.
A calling app that is already connected keeps its negotiated stream until it
reconnects (same behavior as switching a physical camera). If a sensor mode
does not start, the app falls back to 640x480 and logs the reason.

Command line instead:

```powershell
.\.venv\Scripts\python.exe -m xtion_webcam                        # RGB 640x480
.\.venv\Scripts\python.exe -m xtion_webcam --size 1280x720        # other modes
.\.venv\Scripts\python.exe -m xtion_webcam --source depth         # colorized depth
.\.venv\Scripts\python.exe -m xtion_webcam --preview              # live window alongside the camera
```

Color modes: 320x240, 640x480, 1280x720, 1280x960, 1280x1024 (30/15/60 fps as reported).
Depth modes: 160x120, 320x240, 640x480. An unsupported size lists what the sensor offers.
The tray app uses 640x480; resolution is chosen when the CLI starts.

## Works with

- **Chrome** — verified: `enumerateDevices()` lists *Xtion Virtual Camera* and
  `getUserMedia()` streams 640x480 @ 30 fps (also 1280x720).
- **Zoom** — verified: Zoom Workplace picks *Xtion Virtual Camera* as its
  default camera (the driver registers first in the DirectShow device list) and
  the driver log shows Zoom's own capture graph `Run` with continuous
  640x480@30 frames. The Quest virtual camera's filter was unloaded when Zoom
  switched.
- **32-bit apps** — verified: an x86 DirectShow consumer enumerates and reads
  frames from the same stream (the driver is registered in both COM views).
- **Teams / Slack / Discord / OBS-aware apps** — same DirectShow device;
  Slack and the Claude desktop app were observed loading the filter during
  camera enumeration. Teams/Slack were not scripted.
- Apps that enumerate exclusively through Media Foundation (some UWP camera
  apps) will not see it. `MFCreateVirtualCamera` exists on this build, so an
  MF front door is a possible follow-up.
- After installing or updating the driver, restart the app so it re-enumerates.

## Example: MediaPipe pose overlay

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-example.txt
.\.venv\Scripts\python.exe examples\mediapipe_pose.py
```

Draws the pose skeleton on the RGB feed and publishes it through the same
virtual camera, with a preview window (ESC quits). The pose model (~5.8 MB)
downloads on first run.

## How it works

- `xtion_webcam/openni.py` — OpenNI2 color/depth capture through `ctypes`;
  no Python OpenNI2 binding exists for Python 3.13.
- `xtion_webcam/vcam.py` — writes top-down RGB frames into the named mapping
  `Local\XtionVirtualCam` (32-byte header followed by RGB32 pixels).
- `driver/XtionVirtualCam.cpp` — a raw-COM DirectShow source filter with
  capture and preview pins. It reads that mapping and delivers RGB32/RGB24
  samples; no kernel driver, no code signing.
- `driver/register.py` — per-user COM + video-input-category registration.

Rebuild the driver after changing the C++:

```powershell
.\driver\build.ps1
```

Remove the camera registration:

```powershell
.\.venv\Scripts\python.exe driver\register.py --unregister
```

## Replacing OpenNI2 (work in progress)

OpenNI2 is still the capture backend. The device protocol has been mapped and
partially implemented without it:

```powershell
python tools\psdrv_probe.py
```

This enumerates the device through the installed `psdrv3` kernel driver, issues
raw USB control transfers, and completes a native firmware `GET_VERSION`
exchange — no `OpenNI2.dll`. Details, IOCTLs, framing, opcodes, and what remains
for full capture are in [docs/reverse-engineering.md](docs/reverse-engineering.md).

## Test

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

## Troubleshooting

- **No device found** — prefer a USB 2.0 port. If it still fails, apply the
  `FWUpdate_5_8_22.zip` firmware patch from ASUS; after that the camera works
  with OpenNI2 only.
- **`OpenNI2.dll not found`** — install OpenNI2, or point `OPENNI2_REDIST`
  at its `Redist` folder.
- **Camera missing from an app** — only 64-bit DirectShow consumers are
  registered. Restart the app after running `setup.ps1`.
- **Nothing happens** — start the tray app first; it creates the shared frame
  buffer the driver reads.
