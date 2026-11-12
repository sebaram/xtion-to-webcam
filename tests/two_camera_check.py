"""Two Xtions together: USB bandwidth and structured-light (IR projector) interference.

Needs two Xtions and the tray app NOT running. For camera 1's depth it prints
valid-pixel fraction, temporal noise (median per-pixel std, mm) and flicker
(pixels toggling valid/invalid) under several camera-2 conditions, plus the
frame rate of every stream.

    python tests/two_camera_check.py
"""
import ctypes as C
import threading
import time

import numpy as np

from xtion_webcam.openni import XtionCamera, list_devices

EMITTER_STATE = 0x1080E007  # PS1080.h XN_MODULE_PROPERTY_EMITTER_STATE


def emitter(cam: XtionCamera, on: bool) -> int:
    v = C.c_int(int(on))
    return cam._oni.oniDeviceSetProperty(cam._device, EMITTER_STATE, C.byref(v), C.sizeof(v))


def grab(cams: dict, seconds: float = 3.0) -> dict:
    """Read every stream in its own thread for `seconds`; a stalled stream just stops."""
    out = {k: [] for k in cams}
    stop = time.time() + seconds

    def run(k):
        while time.time() < stop:
            try:
                out[k].append(cams[k].read(1500))
            except TimeoutError:
                pass

    threads = [threading.Thread(target=run, args=(k,)) for k in cams]
    [t.start() for t in threads]
    [t.join() for t in threads]
    return out


def fps(frames: dict, seconds: float = 3.0) -> str:
    return " ".join(f"{k} {len(v) / seconds:.0f}" for k, v in frames.items())


def depth_stats(frames) -> str:
    if len(frames) < 5:
        return "no depth (stalled)"
    d = np.stack(frames[-60:]).astype(np.float32)
    valid = d > 0
    always = valid.all(axis=0)
    noise = float(np.median(d[:, always].std(axis=0))) if always.any() else float("nan")
    flicker = float((valid.any(axis=0) & ~always).mean())
    return f"valid {valid.mean():.0%}, noise {noise:.1f} mm, flicker {flicker:.1%}"


def scenario(label, cams, warm=1.0):
    grab(cams, warm)
    f = grab(cams)
    print(f"{label:38s} cam1 depth: {depth_stats(f['d1']) if 'd1' in f else '-':45s} fps: {fps(f)}")
    return f


def main():
    units = list_devices()
    print("units:", [s for s, _ in units])
    if len(units) < 2:
        raise SystemExit("needs two Xtions")
    (_, u1), (_, u2) = units[:2]

    c1, c2 = XtionCamera("color", device=u1), XtionCamera("color", device=u2)
    scenario("both color", {"c1": c1, "c2": c2})
    d1 = XtionCamera("depth", size=(640, 480), device=u1)
    scenario("cam1 color+depth, cam2 color", {"c1": c1, "c2": c2, "d1": d1})
    c2.close()

    scenario("cam1 depth alone (cam2 idle)", {"d1": d1})
    d2 = XtionCamera("depth", size=(640, 480), device=u2)
    f = scenario("cam1 depth + cam2 depth (both lasers)", {"d1": d1, "d2": d2})
    print(f"{'':38s} cam2 depth: {depth_stats(f['d2'])}")
    print("cam2 emitter off:", "ok" if emitter(d2, False) == 0 else "rejected")
    f = scenario("cam1 depth + cam2 depth, cam2 laser off", {"d1": d1, "d2": d2}, warm=1.5)
    print(f"{'':38s} cam2 depth: {depth_stats(f['d2'])}")
    emitter(d2, True)
    d2.close()

    d2 = XtionCamera("depth", size=(320, 240), device=u2)
    c2 = XtionCamera("color", device=u2)
    scenario("all four (cam2 depth 320x240)", {"c1": c1, "c2": c2, "d1": d1, "d2": d2})
    for cam in (d2, c2, d1, c1):
        cam.close()


if __name__ == "__main__":
    main()
