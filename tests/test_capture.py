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


if __name__ == "__main__":
    unittest.main()
