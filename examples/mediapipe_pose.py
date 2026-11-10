"""MediaPipe pose overlay on the Xtion feed, published through Xtion Virtual Camera."""
import sys
import time
import urllib.request
from pathlib import Path

import cv2
import mediapipe as mp

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from xtion_webcam import XtionCamera
from xtion_webcam.vcam import VirtualCamera

MODEL = Path(__file__).parent / "models" / "pose_landmarker_lite.task"
MODEL_URL = ("https://storage.googleapis.com/mediapipe-models/pose_landmarker/"
             "pose_landmarker_lite/float16/latest/pose_landmarker_lite.task")
CONNECTIONS = mp.tasks.vision.PoseLandmarksConnections.POSE_LANDMARKS


def ensure_model() -> str:
    if not MODEL.exists():
        MODEL.parent.mkdir(parents=True, exist_ok=True)
        print(f"Downloading {MODEL.name} ...")
        urllib.request.urlretrieve(MODEL_URL, MODEL)
    return str(MODEL)


def draw(frame, landmarks) -> None:
    h, w = frame.shape[:2]
    pts = [(int(lm.x * w), int(lm.y * h)) for lm in landmarks]
    for c in CONNECTIONS:
        cv2.line(frame, pts[c.start], pts[c.end], (0, 255, 0), 2)
    for p in pts:
        cv2.circle(frame, p, 3, (0, 0, 255), -1)


def main() -> None:
    options = mp.tasks.vision.PoseLandmarkerOptions(
        base_options=mp.tasks.BaseOptions(model_asset_path=ensure_model()),
        running_mode=mp.tasks.vision.RunningMode.VIDEO)
    with XtionCamera("color") as cam, \
            mp.tasks.vision.PoseLandmarker.create_from_options(options) as pose, \
            VirtualCamera(cam.width, cam.height, cam.fps) as vcam:
        print(f"{cam.width}x{cam.height} @ {cam.fps} fps -> 'Xtion Virtual Camera'. ESC to quit.")
        timestamp = 0
        while True:
            frame = cam.read()
            timestamp = max(int(time.monotonic() * 1000), timestamp + 1)
            result = pose.detect_for_video(
                mp.Image(image_format=mp.ImageFormat.SRGB, data=frame), timestamp)
            if result.pose_landmarks:
                draw(frame, result.pose_landmarks[0])
            vcam.send(frame)
            cv2.imshow("Xtion pose", cv2.cvtColor(frame, cv2.COLOR_RGB2BGR))
            if cv2.waitKey(1) == 27:
                break
    cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
