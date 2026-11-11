"""Stream the Xtion (RGB or depth) to the Xtion Virtual Camera."""
import argparse
import sys

from .mfcam import MFVirtualCamera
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
    parser.add_argument("--device", type=int, default=1, help="which Xtion, 1-4 (default 1)")
    parser.add_argument("--preview", action="store_true", help="show a live window (needs OpenCV)")
    args = parser.parse_args()

    cv2 = None
    if args.preview:
        try:
            import cv2
        except ImportError:
            sys.exit("--preview needs OpenCV: pip install -r requirements-example.txt")

    try:
        cam = XtionCamera(args.source, size=args.size, device=args.device - 1)
    except ValueError as exc:
        sys.exit(str(exc))
    index = args.device - 1
    name = "Xtion Camera" + (f" {args.device}" if index else "")
    try:
        mf = MFVirtualCamera(index, name)
    except OSError as exc:
        mf = None
        print(f"Windows camera unavailable ({exc}); DirectShow apps still work.", file=sys.stderr)

    with cam, VirtualCamera(cam.width, cam.height, cam.fps, index) as vcam:
        print(f"{cam.device_name} {args.source} {cam.width}x{cam.height}@{cam.fps} "
              f"-> 'Xtion Virtual Camera'. {'Q/ESC to quit.' if cv2 else 'Ctrl+C to stop.'}")
        while True:
            frame = cam.read()
            image = colorize_depth(frame) if args.source == "depth" else frame
            vcam.send(image, cam.frame_index, cam.host_time, cam.timestamp)
            if cv2:
                cv2.imshow(f"Xtion - {args.source}", cv2.cvtColor(image, cv2.COLOR_RGB2BGR))
                if cv2.waitKey(1) & 0xFF in (27, ord("q")):
                    break

    if cv2:
        cv2.destroyAllWindows()
    if mf:
        mf.close()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
