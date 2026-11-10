"""Publish the Xtion color stream as the "OBS Virtual Camera" webcam."""
import pyvirtualcam

from .openni import XtionCamera


def main() -> None:
    with XtionCamera() as cam:
        print(f"{cam.device_name}: {cam.width}x{cam.height} @ {cam.fps} fps")
        with pyvirtualcam.Camera(cam.width, cam.height, cam.fps,
                                 fmt=pyvirtualcam.PixelFormat.RGB) as vcam:
            print(f"Streaming to '{vcam.device}'. Pick it in Teams/Zoom/Discord. Ctrl+C to stop.")
            while True:
                vcam.send(cam.read())
                vcam.sleep_until_next_frame()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
