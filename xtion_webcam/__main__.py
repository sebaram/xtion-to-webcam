"""Stream the Xtion (RGB or depth) to the Xtion Virtual Camera."""
import argparse

from .openni import XtionCamera
from .render import colorize_depth
from .vcam import VirtualCamera


def main() -> None:
    parser = argparse.ArgumentParser(prog="xtion_webcam")
    parser.add_argument("--source", choices=["color", "depth"], default="color")
    args = parser.parse_args()

    with XtionCamera(args.source) as cam, VirtualCamera(cam.width, cam.height, cam.fps) as vcam:
        print(f"{cam.device_name} {args.source} {cam.width}x{cam.height}@{cam.fps} "
              f"-> 'Xtion Virtual Camera'. Ctrl+C to stop.")
        while True:
            frame = cam.read()
            vcam.send(colorize_depth(frame) if args.source == "depth" else frame)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
