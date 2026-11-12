"""Publish a solid colour on camera N and read it back through DirectShow."""
import threading
import unittest

import numpy as np

from xtion_webcam.register import register, unregister
from xtion_webcam.vcam import VirtualCamera

try:
    from hardware import skip_if_tray
except ImportError:
    from tests.hardware import skip_if_tray

try:
    import cv2
except ImportError:
    cv2 = None


@skip_if_tray
@unittest.skipIf(cv2 is None, "needs OpenCV")
class DirectShowIndexTest(unittest.TestCase):
    def test_second_camera_reads_its_own_mapping(self):
        register(2)
        colors = {0: (255, 0, 0), 1: (0, 0, 255)}  # RGB
        stop = threading.Event()

        def publish(index):
            with VirtualCamera(320, 240, 30, index) as vcam:
                frame = np.empty((240, 320, 3), np.uint8)
                frame[:] = colors[index]
                while not stop.is_set():
                    vcam.send(frame)
                    stop.wait(0.03)

        threads = [threading.Thread(target=publish, args=(i,), daemon=True) for i in colors]
        for t in threads:
            t.start()
        try:
            seen = {}
            for device in range(6):
                cap = cv2.VideoCapture(device, cv2.CAP_DSHOW)
                ok, frame = cap.read() if cap.isOpened() else (False, None)
                for _ in range(5):  # let the filter pick up a fresh frame
                    ok, frame = cap.read() if ok else (ok, frame)
                cap.release()
                if ok and frame.shape[:2] == (240, 320):
                    b, g, r = frame[120, 160]
                    seen[device] = (int(r), int(g), int(b))
            for index, rgb in colors.items():
                self.assertTrue(any(np.allclose(v, rgb, atol=8) for v in seen.values()),
                                f"camera {index + 1} colour {rgb} not seen; got {seen}")
        finally:
            stop.set()
            for t in threads:
                t.join(2)
            unregister()  # the tray app re-registers whatever it needs on start


if __name__ == "__main__":
    unittest.main()
