"""Stream the Xtion (RGB or depth) to the Xtion Virtual Camera."""
import argparse
import sys

from .openni import XtionCamera
from .render import colorize_depth
from .vcam import VirtualCamera


def _parse_size(text: str) -> tuple[int, int]:
    try:
        width, height = text.lower().split("x")
        return int(width), int(height)
    except ValueError:
        raise argparse.ArgumentTypeError("expected WxH, e.g. 1280x720")


def main() -> None:
    parser = argparse.ArgumentParser(prog="xtion_webcam")
    parser.add_argument("--source", choices=["color", "depth"], default="color")
    parser.add_argument("--size", type=_parse_size, metavar="WxH",
                        help="capture size, e.g. 1280x720 (default 640x480)")
    parser.add_argument("--preview", action="store_true", help="show a live window (needs OpenCV)")
    args = parser.parse_args()

    cv2 = None
    if args.preview:
        try:
            import cv2
        except ImportError:
            sys.exit("--preview needs OpenCV: pip install -r requirements-example.txt")

    try:
        cam = XtionCamera(args.source, size=args.size)
    except ValueError as exc:
        sys.exit(str(exc))

    with cam, VirtualCamera(cam.width, cam.height, cam.fps) as vcam:
        print(f"{cam.device_name} {args.source} {cam.width}x{cam.height}@{cam.fps} "
              f"-> 'Xtion Virtual Camera'. {'Q/ESC to quit.' if cv2 else 'Ctrl+C to stop.'}")
        while True:
            frame = cam.read()
            image = colorize_depth(frame) if args.source == "depth" else frame
            vcam.send(image)
            if cv2:
                cv2.imshow(f"Xtion - {args.source}", cv2.cvtColor(image, cv2.COLOR_RGB2BGR))
                if cv2.waitKey(1) & 0xFF in (27, ord("q")):
                    break

    if cv2:
        cv2.destroyAllWindows()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
