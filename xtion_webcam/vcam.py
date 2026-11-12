"""Publish frames through the shared mappings the camera drivers read.

Local\\XtionVirtualCam[N]: the DirectShow filter, loaded inside each app.
Global\\XtionCamN: the Media Foundation source, hosted by the Windows frame
server in session 0. That service creates the section (a normal user cannot
create Global objects); we open it once it exists and mirror every frame.
"""
import ctypes
import mmap
import struct
import time

import numpy as np

MAGIC = 0x32565458  # "XTV2"
# magic, width, height, fps, seq, frame index, capture time (100 ns, MFGetSystemTime
# clock), sensor time (us). Must match ShmHeader in driver/*.cpp.
_HEADER = struct.Struct("<6I2Q")
# Size an MF app negotiated, written by the frame-server source (not by us).
_REQUEST = struct.Struct("<2I")
HEADER_SIZE = _HEADER.size + _REQUEST.size
# Fixed mapping size so producers can switch resolution while consumers hold
# the section open; the header carries the actual rows.
_MAX_BYTES = HEADER_SIZE + 1280 * 1024 * 4
_FILE_MAP_WRITE = 0x0002
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_kernel32.OpenFileMappingW.restype = ctypes.c_void_p
_kernel32.OpenFileMappingW.argtypes = (ctypes.c_uint32, ctypes.c_int, ctypes.c_wchar_p)
_kernel32.CloseHandle.argtypes = (ctypes.c_void_p,)


def local_name(index: int) -> str:
    return r"Local\XtionVirtualCam" + (str(index) if index else "")


def global_name(index: int) -> str:
    return rf"Global\XtionCam{index}"


def depth_name(index: int) -> str:
    return rf"Global\XtionDepth{index}"


def _open_existing(name: str):
    """mmap of an existing section, or None. Never creates it: a section we
    created would carry our default DACL and lock the frame server out."""
    handle = _kernel32.OpenFileMappingW(_FILE_MAP_WRITE, False, name)
    if not handle:
        return None
    try:
        return mmap.mmap(-1, _MAX_BYTES, tagname=name)
    except OSError:
        return None
    finally:
        _kernel32.CloseHandle(handle)


class VirtualCamera:
    """BGRA32 frame sink for camera `index` (top-down RGB frames in)."""

    def __init__(self, width: int, height: int, fps: int = 30, index: int = 0) -> None:
        self.width, self.height, self.fps, self.index = width, height, fps, index
        self._map = mmap.mmap(-1, _MAX_BYTES, tagname=local_name(index))
        self._pixels = np.ndarray((height, width, 4), np.uint8, buffer=self._map, offset=HEADER_SIZE)
        self._global = None
        self._next_global_try = 0.0
        self._seq = 0
        self._stamp = (0, 0, 0)
        self._write_header()

    def _write_header(self) -> None:
        for m in (self._map, self._global):
            if m is not None:
                _HEADER.pack_into(m, 0, MAGIC, self.width, self.height, self.fps, self._seq,
                                  *self._stamp)

    def requested_size(self):
        """(w, h) an app has the Windows camera open at, or None (no app)."""
        if self._global is None and time.monotonic() >= self._next_global_try:
            self._global = _open_existing(global_name(self.index))
            self._next_global_try = time.monotonic() + 1.0
        if self._global is None:
            return None
        w, h = _REQUEST.unpack_from(self._global, _HEADER.size)
        return (w, h) if w and h else None

    def send(self, rgb: np.ndarray, frame_index: int = 0, capture_time: int = 0,
             device_time: int = 0) -> None:
        """capture_time: time.perf_counter_ns() // 100 when the frame arrived
        (the MFGetSystemTime clock); device_time: sensor timestamp in us."""
        if self._global is None and time.monotonic() >= self._next_global_try:
            self._global = _open_existing(global_name(self.index))
            self._next_global_try = time.monotonic() + 1.0
        self._seq += 1  # odd: frame is being written
        self._stamp = (frame_index & 0xFFFFFFFF, capture_time or time.perf_counter_ns() // 100,
                       device_time)
        self._write_header()
        px = self._pixels
        px[..., 0] = rgb[:, :, 2]
        px[..., 1] = rgb[:, :, 1]
        px[..., 2] = rgb[:, :, 0]
        px[..., 3] = 255
        if self._global is not None:
            end = HEADER_SIZE + self.width * self.height * 4
            self._global[HEADER_SIZE:end] = self._map[HEADER_SIZE:end]
        self._seq += 1  # even: frame complete
        self._write_header()

    def close(self) -> None:
        self._pixels = None
        self._map.close()
        if self._global is not None:
            self._global.close()
            self._global = None

    def __enter__(self) -> "VirtualCamera":
        return self

    def __exit__(self, *exc) -> None:
        self.close()


class DepthSink:
    """Depth (uint16 millimetres) for the Windows camera's depth stream. The
    frame server creates the section when it hosts the camera and posts the
    size an app selected; no app, no request, no depth sensor running."""

    def __init__(self, index: int = 0) -> None:
        self.index = index
        self._map = None
        self._seq = 0

    def requested_size(self):
        if self._map is None:
            self._map = _open_existing(depth_name(self.index))
            if self._map is None:
                return None
        w, h = _REQUEST.unpack_from(self._map, _HEADER.size)
        return (w, h) if w and h else None

    def send(self, depth: np.ndarray, frame_index: int, capture_time: int, device_time: int) -> None:
        h, w = depth.shape
        self._seq += 1  # odd: writing
        _HEADER.pack_into(self._map, 0, MAGIC, w, h, 30, self._seq, frame_index & 0xFFFFFFFF,
                          capture_time, device_time)
        self._map[HEADER_SIZE:HEADER_SIZE + w * h * 2] = np.ascontiguousarray(depth, np.uint16).tobytes()
        self._seq += 1
        _HEADER.pack_into(self._map, 0, MAGIC, w, h, 30, self._seq, frame_index & 0xFFFFFFFF,
                          capture_time, device_time)

    def close(self) -> None:
        if self._map is not None:
            self._map.close()
            self._map = None

    def __enter__(self) -> "DepthSink":
        return self

    def __exit__(self, *exc) -> None:
        self.close()
