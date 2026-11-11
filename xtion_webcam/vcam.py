"""Publish frames through the shared mapping the DirectShow filter reads."""
import mmap
import struct

import numpy as np

MAP_NAME = r"Local\XtionVirtualCam"
MAGIC = 0x31565458  # "XTV1"
_HEADER = struct.Struct("<8I")
HEADER_SIZE = _HEADER.size
# Fixed mapping size so producers can switch resolution while consumers hold
# the section open; the header carries the actual rows.
_MAX_BYTES = HEADER_SIZE + 1280 * 1024 * 4


class VirtualCamera:
    """RGB32 frame sink for XtionVirtualCam.dll (top-down frames in, bottom-up out)."""

    def __init__(self, width: int, height: int, fps: int = 30) -> None:
        self.width, self.height, self.fps = width, height, fps
        self._map = mmap.mmap(-1, _MAX_BYTES, tagname=MAP_NAME)
        self._pixels = np.ndarray((height, width, 4), np.uint8, buffer=self._map, offset=HEADER_SIZE)
        self._seq = 0
        self._write_header()

    def _write_header(self) -> None:
        _HEADER.pack_into(self._map, 0, MAGIC, self.width, self.height, self.fps, self._seq, 0, 0, 0)

    def send(self, rgb: np.ndarray) -> None:
        self._seq += 1  # odd: frame is being written
        self._write_header()
        px = self._pixels
        px[..., 0] = rgb[:, :, 2]
        px[..., 1] = rgb[:, :, 1]
        px[..., 2] = rgb[:, :, 0]
        px[..., 3] = 255
        self._seq += 1  # even: frame complete
        self._write_header()

    def close(self) -> None:
        self._pixels = None
        self._map.close()

    def __enter__(self) -> "VirtualCamera":
        return self

    def __exit__(self, *exc) -> None:
        self.close()
