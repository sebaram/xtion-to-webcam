# xtion-to-webcam

Use an ASUS Xtion Pro Live as a normal webcam, with the same "it's just a
camera now" experience as an Intel RealSense.

```
Xtion(s) --OpenNI2--> tray app --shared memory--> Xtion Camera (Media Foundation, Windows 11)  --> Camera app / Teams / Chrome / Edge / Zoom
                                              \--> Xtion Virtual Camera (DirectShow)          --> Zoom / OBS / OpenCV / 32-bit apps
```

No OBS, no pyvirtualcam, no kernel driver. `driver/` contains our own
user-mode cameras; the only Python dependency is numpy.

## Requirements (Windows)

- One or more ASUS Xtion Pro Live (the model with an RGB camera), up to 4.
- [OpenNI2 2.2.0.33 x64](https://structure.io/openni) and its driver.
  Device Manager should list a `PrimeSense Carmine` device per Xtion.
- Windows 11 for the Media Foundation camera (Camera app, browsers, Teams).
  On Windows 10 only the DirectShow camera is available.

## Install

1. Install [OpenNI2 2.2.0.33 x64](https://structure.io/openni) (provides the Xtion USB driver).
2. Download `XtionCamera-<version>.zip` from
   [Releases](https://github.com/sebaram/xtion-to-webcam/releases), extract it anywhere.
3. Run `XtionCamera.exe`. Approve the administrator prompt **once** (it registers
   the Windows camera, like installing a webcam driver).

That's it: the Xtion now behaves like a USB webcam. While the tray app runs,
each connected Xtion appears as **Xtion Camera** (**Xtion Camera 2**, ...) in
the Windows Camera app, Teams, Chrome/Edge (WebRTC) and Zoom, and as
**Xtion Virtual Camera** (**... 2**) in DirectShow apps. The app starts with
Windows (toggle in its menu). Quitting it removes the cameras. Plug in all
Xtions before it starts; it picks up the device count at start.

From source instead (Python 3.9+ 64-bit): `.\setup.ps1`, or run
`.\.venv\Scripts\pythonw.exe XtionCamera.pyw`. Build the zip with `.\release.ps1 <version>`.

## Tray app

Click the tray icon: **RGB / Depth** at any supported size, **Mirror**,
**Start with Windows** and **Quit**; with several Xtions there is a submenu per
camera. Switches apply within a second. An app that is already streaming keeps
its negotiated size (the image is scaled into it) until it reopens the camera.
Hover the icon to see each camera's mode or its error (e.g. no device found).

Command line instead (one camera):

```powershell
.\.venv\Scripts\python.exe -m xtion_webcam                        # Xtion 1, RGB 640x480
.\.venv\Scripts\python.exe -m xtion_webcam --device 2             # second Xtion
.\.venv\Scripts\python.exe -m xtion_webcam --size 1280x720        # other modes
.\.venv\Scripts\python.exe -m xtion_webcam --source depth         # colorized depth
.\.venv\Scripts\python.exe -m xtion_webcam --preview              # live window alongside the camera
```

Color modes: 320x240, 640x480, 1280x720, 1280x960, 1280x1024 (30/15/60 fps as reported).
Depth modes: 160x120, 320x240, 640x480.

## Verified

- **Windows Camera app API** — WinRT `MediaCapture.InitializeAsync` +
  `CapturePhotoToStreamAsync` on *Xtion Camera* return the live Xtion image
  through the Windows frame server (the source runs in the frame server, not
  in the app).
- **Media Foundation (MSMF)** — OpenCV `CAP_MSMF` reads the live frame
  (mean pixel difference ~3 vs. the producer, i.e. frame timing only).
- **Second camera** — *Xtion Camera 2* (MF) and *Xtion Virtual Camera 2*
  (DirectShow) each deliver their own stream (`tests/test_vcam.py`, and a
  synthetic producer through MediaCapture). Tested with one physical Xtion.
- **Zoom** (DirectShow), **Chrome** `getUserMedia`, **32-bit DirectShow**
  consumers — verified in earlier versions.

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
  devices are ordered by USB path so *Camera N* stays the same Xtion.
- `xtion_webcam/vcam.py` — writes BGRA frames to `Local\XtionVirtualCam[N]`
  (DirectShow) and mirrors them into `Global\XtionCamN` (Media Foundation).
  The frame server hosts the MF source as LOCAL SERVICE in session 0, so the
  source creates the Global section and the non-elevated tray opens it.
- `xtion_webcam/mfcam.py` — `MFCreateVirtualCamera` with session lifetime and
  current-user access: no elevation, gone when the tray exits.
- `driver/XtionMFSource.cpp` — the MF media source (one CLSID per camera,
  last byte + N), copied to `%ProgramFiles%\XtionWebcam` and registered in HKLM
  by `mfcam.install()` (the tray relaunches itself elevated on first run). Diagnostic
  log: `%ProgramData%\XtionWebcam\mfsource.log`.
- `driver/XtionVirtualCam.cpp` — raw-COM DirectShow source filter (one CLSID
  per camera); `xtion_webcam/register.py` registers it per user (HKCU, x64 + x86).

Rebuild after changing the C++ (the tray notices the changed MF DLL and asks
to reinstall it on its next start):

```powershell
.\driver\build.ps1
```

Remove the DirectShow registration:

```powershell
.\.venv\Scripts\python.exe -m xtion_webcam.register --unregister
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
- **Camera missing from an app** — the tray app must be running; restart the
  app after starting the tray so it re-enumerates.
- **No "Xtion Camera" (only "Xtion Virtual Camera")** — the administrator
  prompt was declined or this is Windows 10; restart Xtion Camera to be asked again.
- **Black image** — the first second after an app opens the camera is black
  while the tray attaches; if it stays black, check the tray is running and
  the Xtion is connected.
