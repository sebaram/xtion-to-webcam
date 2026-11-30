import unittest

import numpy as np

from xtion_webcam import XtionCamera

try:
    from hardware import skip_if_tray
except ImportError:
    from tests.hardware import skip_if_tray


@skip_if_tray
class CaptureTest(unittest.TestCase):
    def test_reads_rgb_frame(self):
        try:
            cam = XtionCamera()
        except RuntimeError as e:
            self.skipTest(str(e))
        with cam:
            frame = cam.read()
        self.assertEqual(frame.dtype, np.uint8)
        self.assertEqual(frame.shape, (cam.height, cam.width, 3))
        self.assertTrue(frame.flags.c_contiguous and frame.flags.writeable)

    def test_1280x960_is_color(self):
        # the firmware's own 1280x960 mode is grey; it must come from the color 1280x1024 mode
        try:
            cam = XtionCamera(size=(1280, 960))
        except RuntimeError as e:
            self.skipTest(str(e))
        with cam:
            for _ in range(20):  # ~3 s: auto white balance starts near grey
                frame = cam.read().astype(np.int16)
        self.assertEqual(frame.shape, (960, 1280, 3))
        self.assertTrue(frame.flags.c_contiguous)
        self.assertGreater(np.abs(frame[..., 0] - frame[..., 1]).mean(), 1.0)  # grey frames: ~0


if __name__ == "__main__":
    unittest.main()
