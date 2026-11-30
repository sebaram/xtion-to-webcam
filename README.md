# xtion-to-webcam

Use an ASUS Xtion Pro Live as a normal webcam, with the same "it's just a
camera now" experience as an Intel RealSense: color for video calls, plus
depth for RGB-D apps.

```
Xtion(s) --OpenNI2--> tray app --shared memory--> "Xtion Camera" (Windows camera, frame server)
                                                    color -> Camera app / Teams / Zoom / Chrome / Edge / OBS / DirectShow apps
                                                    depth -> RGB-D apps (MediaFrameReader), aligned to color
```

No OBS, no pyvirtualcam, no kernel driver. `driver/` contains our own
user-mode cameras; the only Python dependency is numpy.

## Install

1. Install [OpenNI2 2.2.0.33 x64](https://structure.io/openni) (provides the Xtion USB driver;
   Device Manager then lists a `PrimeSense Carmine` device per Xtion).
2. Download `XtionCamera-<version>.zip` from
   [Releases](https://github.com/sebaram/xtion-to-webcam/releases) and extract it anywhere.
3. Run `XtionCamera.exe` and approve the administrator prompt **once** (it registers
   the Windows camera, like installing a webcam driver). The exe is not code-signed,
   so Windows SmartScreen may ask first: *More info → Run anyway*.

That's it. While the tray app runs, each connected Xtion appears as
**Xtion Camera** (**Xtion Camera 2**, ... up to 4) in every app: the Windows
Camera app, Teams, Zoom, Chrome/Edge (WebRTC), OBS and other DirectShow apps.
It starts with Windows (toggle in its menu); quitting it removes the cameras.
Xtions can be plugged in or moved to another USB port while it runs: camera
numbers follow the serial number, and each camera remembers its settings.

Requires Windows 11 for the Windows camera. On Windows 10 (or if the
administrator prompt is declined) the app falls back to a DirectShow-only
camera, **Xtion Virtual Camera**, which Zoom/OBS/OpenCV still see.

From source instead (Python 3.9+ 64-bit): `.\setup.ps1`, or run
`.\.venv\Scripts\pythonw.exe XtionCamera.pyw`. Build the zip with `.\release.ps1 <version>`.

## Tray app

Click the tray icon (one submenu per camera when there are several):

- **RGB / Depth / IR** at the sizes the sensor sustains over USB 2.0
  (high-res modes show their real frame rate). Depth is shown colorized, IR as
  auto-gained grey. IR replaces RGB: the sensor cannot run both.
- **Mirror**, **Auto exposure**, **Auto white balance** (off = lock the current value).
- **Start with Windows**, **Quit**.

Hover the icon for each camera's mode or its problem (e.g. no device found).
Apps choose a resolution like on any webcam: picking 1280x960 on *Xtion
Camera* switches the sensor to it. If the Xtion's firmware stops delivering
frames (it happens after many mode switches), the app restarts the firmware
by itself (no admin, no replugging).

## Script control (Python, PowerShell, curl, any language)

While the tray app runs, it serves a small JSON API on `http://127.0.0.1:8765`
(local programs only). Everything the tray menu can change is scriptable;
changes apply within a second and are remembered per camera.

```python
from xtion_webcam import control          # pip-free: just the repo / installed package

control.cameras()                         # every camera: settings, status, available modes
control.set(1, size=(1280, 960))          # camera 1 to 1280x960
control.set(2, source="depth", mirror=True)
control.set(1, auto_exposure=False, auto_white_balance=False)   # lock exposure / colour
```

```powershell
python -m xtion_webcam.control list
python -m xtion_webcam.control set 1 size=1280x960 mirror=on
Invoke-RestMethod http://127.0.0.1:8765/cameras
Invoke-RestMethod -Method Post http://127.0.0.1:8765/cameras/1 -ContentType application/json -Body '{"size":[640,480]}'
```

```bash
curl -X POST http://127.0.0.1:8765/cameras/1 -H "Content-Type: application/json" -d '{"source":"ir","size":[640,480]}'
```

| Setting | Values |
|---|---|
| `source` | `"color"`, `"depth"` (colorized), `"ir"` |
| `size` | `[w, h]` or `"WxH"`; a sensor mode of that source (see `modes` in `GET /cameras`) |
| `mirror`, `auto_exposure`, `auto_white_balance` | `true` / `false` |

Invalid values return HTTP 400 with the reason (e.g. the list of valid sizes).
`POST` requires `Content-Type: application/json` and a `localhost` Host header,
so web pages cannot change the camera. When an app opens the camera and picks a
resolution itself, that choice wins at that moment, like on any webcam.

## Modes and data

| Stream | Offered to apps | Notes |
|---|---|---|
| Color | 640x480@30, 1280x720@30, 1280x960@6, 320x240@30 | 720p is cropped and scaled from 640x480: the sensor's native 720p mode stalls after a few frames. 1280x960 is cropped from the 1280x1024 color mode: the sensor's native 960p mode is greyscale |
| Depth | 640x480@30, 320x240@30, D16 in millimetres | Registered (aligned) to color; runs only while an app reads it |

Every frame carries its real capture time (the sample time, on the
`MFGetSystemTime` clock) and the sensor timestamp
(`MFSampleExtension_DeviceTimestamp`); each sensor frame is delivered once.
Both streams publish pinhole intrinsics (`MFStreamExtension_PinholeCameraIntrinsics`,
f ≈ 570 px at 640x480 from the 58.6° × 45.6° field of view), so apps can turn
depth into 3D points. Depth is deselected by default, so webcam apps only see color.

Reading depth (C#/C++/Python WinRT): `MediaFrameSourceGroup.FindAllAsync()` →
group *Xtion Camera* → `MediaCapture` with that `SourceGroup` →
`CreateFrameReaderAsync` on the source whose `SourceKind` is `Depth`.
`DepthMediaFrame.DepthFormat.DepthScaleInMeters` is 0.001.
[tests/depth_check.ps1](tests/depth_check.ps1) is a working example.

Command line instead of the tray (one camera):

```powershell
.\.venv\Scripts\python.exe -m xtion_webcam                        # Xtion 1, RGB 640x480
.\.venv\Scripts\python.exe -m xtion_webcam --device 2             # second Xtion (serial order)
.\.venv\Scripts\python.exe -m xtion_webcam --size 1280x960        # other modes
.\.venv\Scripts\python.exe -m xtion_webcam --source depth         # colorized depth (or: ir)
.\.venv\Scripts\python.exe -m xtion_webcam --preview              # live window alongside the camera
```

## Several Xtions

Measured with two Xtion Pro Live sharing one USB 2.0 hub path:

- **Video on both at once: fine** (30 fps each). Sensors run only while an app
  has that camera open, so idle cameras cost no USB bandwidth.
- **IR projector interference is real** when the views overlap: an Xtion's
  laser runs while it serves **depth or IR**, and it costs every other Xtion's
  depth about 12 points of valid pixels (74 % → 61 %, flicker 15 % → 24 %;
  same for IR mode and depth mode, repeated 3×). Depth values that remain are
  not noisier. Video-only cameras never disturb depth. The firmware refuses to
  switch the laser off in IR mode, so the tray warns instead ("! cam 2 laser
  lowers cam 1 depth"). For two depth cameras, avoid overlapping views.
- **USB bandwidth is per USB host controller**, not per port: Xtions on one
  controller share ~40 MB/s even on different root ports. Two color streams
  fit; adding any depth does not (only one unit's color + depth gets through).
  Video has priority: if an app's depth would starve video an app is using
  (either camera's), the tray stops that depth within ~3 s and says so in its
  tooltip, which also flags "cam 1+2 share 1 USB controller". Plug one Xtion
  into a port of another controller (on this test PC the free one was a
  different motherboard port group) to run video and depth on both.
- **Alternating the lasers ("time-multiplexing") is not practical**: switching
  a laser off takes effect in ~1 frame, but switching it on blocks ~260 ms and
  pauses that unit's depth for ~0.3 s, and the Xtion has no sync input. Slots
  would have to be about a second long, leaving each camera depth only in bursts.
- Some USB ports/hubs refuse the Xtion's isochronous mode ("Failed to set USB
  interface"); the app uses bulk transfers, which work there.

[tests/two_camera_check.py](tests/two_camera_check.py) repeats these measurements.

## Verified (one Xtion Pro Live, Windows 11)

- **Windows Camera app API** — WinRT `MediaCapture` lists the four color modes,
  selecting 720p/960p switches the sensor, photos come back at that size
  ([tests/camera_check.ps1](tests/camera_check.ps1)).
- **Depth** — `MediaFrameReader` reads depth and color together: ~29 unique
  frames/s each, 33.4 ms timestamp steps, scale 0.001 m, f = (570.2, 570.9),
  ~70 % valid pixels from 0.8 to 9.9 m ([tests/depth_check.ps1](tests/depth_check.ps1)).
- **Frame delivery** — the camera source logged 0 repeated frames in 600
  samples. (OpenCV's MSMF reader itself repeats ~7 % of frames when polled
  faster than frames arrive; the WinRT reader does not.)
- **DirectShow apps** — OpenCV `CAP_DSHOW` gets live frames at 640x480 and
  1280x720 from *Xtion Camera* through Windows' own bridge.
- **Second camera** — verified with a synthetic second producer through
  MediaCapture and DirectShow (`tests/test_vcam.py`); hot-plug, replug on a
  new port and per-camera settings are covered by `tests/test_tray_logic.py`,
  and an unplug/replug (firmware restart) recovers in ~10 s.

## Example: MediaPipe pose overlay

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-example.txt
.\.venv\Scripts\python.exe examples\mediapipe_pose.py
```

Draws the pose skeleton on the RGB feed and publishes it through the same
virtual camera, with a preview window (ESC quits). The pose model (~5.8 MB)
downloads on first run.

## How it works

- `xtion_webcam/openni.py` — OpenNI2 color/depth/IR capture through `ctypes`;
  `list_devices()` orders units by serial number; `reboot_firmware()` restarts
  a stuck Xtion through its USB driver (no admin).
- `xtion_webcam/vcam.py` — the shared-memory frame protocol: a 48-byte header
  (size, sequence, frame index, capture/sensor time, the size an app picked)
  then pixels. Color goes to `Local\XtionVirtualCam[N]` (DirectShow fallback)
  and `Global\XtionCamN`; depth to `Global\XtionDepthN`. The frame server hosts
  the camera source as LOCAL SERVICE in session 0, so the source creates the
  Global sections and the non-elevated tray opens them.
- `xtion_webcam/mfcam.py` — `MFCreateVirtualCamera` with session lifetime and
  current-user access (no elevation, gone when the tray exits), and the
  one-time elevated `install()`.
- `xtion_webcam/tray.py` — capture threads, on-demand depth, hot-plug,
  settings (`%APPDATA%\XtionCamera\settings.json`), tray UI.
- `driver/XtionMFSource.cpp` — the Media Foundation camera source (one CLSID
  per camera, last byte + N; color + depth streams), copied to
  `%ProgramFiles%\XtionWebcam` and registered in HKLM. Diagnostic log:
  `%ProgramData%\XtionWebcam\mfsource.log`.
- `driver/XtionVirtualCam.cpp` — raw-COM DirectShow source filter, used only
  when the Windows camera is unavailable; `xtion_webcam/register.py`
  registers it per user (HKCU, x64 + x86).

Rebuild after changing the C++ (the tray notices the changed camera DLL and
asks to reinstall it on its next start):

```powershell
.\driver\build.ps1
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
powershell -File tests\camera_check.ps1 -Width 1280 -Height 720   # needs the tray + a Xtion
powershell -File tests\depth_check.ps1
```

## Troubleshooting

- **No device found** — prefer a USB 2.0 port. If it still fails, apply the
  `FWUpdate_5_8_22.zip` firmware patch from ASUS; after that the camera works
  with OpenNI2 only.
- **`OpenNI2.dll not found`** — install OpenNI2, or point `OPENNI2_REDIST`
  at its `Redist` folder.
- **Camera missing from an app** — the tray app must be running; restart the
  app after starting the tray so it re-enumerates.
- **Only "Xtion Virtual Camera"** — the administrator prompt was declined or
  this is Windows 10; restart Xtion Camera to be asked again.
- **Black image for a moment** — after an app opens the camera, or while the
  sensor switches mode or restarts its firmware; the tooltip says which.
- **Depth all zero for the first frames** — the depth sensor's warm-up; real
  depth follows within a second.

## License

MIT, see [LICENSE](LICENSE). OpenNI2 (Apache-2.0) is installed separately and
not redistributed. The release zip bundles the Python runtime (PSF License),
numpy (BSD, license files included) and the PyInstaller bootloader (GPL with
an exception that permits this use).

Not affiliated with or endorsed by ASUS, PrimeSense/Apple or Intel; product
names are their owners' trademarks and are used only to say which hardware this works with.
