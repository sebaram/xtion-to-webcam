"""Color and depth capture from an OpenNI2 device (ASUS Xtion) using ctypes + numpy.

The published Python OpenNI2 bindings are Python-2 era; this talks to the same
OpenNI2.dll the device driver already installed, so nothing extra is needed.
"""
from __future__ import annotations

import ctypes as C
import functools
import os
import struct
import threading
import sys
import time
from pathlib import Path

import numpy as np

ONI_SENSOR_COLOR = 2
ONI_SENSOR_IR = 1
ONI_SENSOR_DEPTH = 3
ONI_PIXEL_FORMAT_RGB888 = 200
ONI_PIXEL_FORMAT_DEPTH_1_MM = 100
ONI_PIXEL_FORMAT_GRAY16 = 203
ONI_STREAM_PROPERTY_VIDEO_MODE = 3
ONI_STREAM_PROPERTY_AUTO_WHITE_BALANCE = 100
ONI_STREAM_PROPERTY_AUTO_EXPOSURE = 101
ONI_DEVICE_PROPERTY_IMAGE_REGISTRATION = 5
ONI_DEVICE_PROPERTY_SERIAL_NUMBER = 3
XN_MODULE_PROPERTY_USB_INTERFACE = 0x1080F001  # PS1080.h
XN_SENSOR_USB_INTERFACE_BULK_ENDPOINTS = 2
ONI_STATUS_OK = 0
ONI_STATUS_TIME_OUT = 102
ONI_API_VERSION = 2002  # OniVersion.h: 2 * 1000 + 2
# kind -> (sensor type, pixel format)
SOURCES = {"color": (ONI_SENSOR_COLOR, ONI_PIXEL_FORMAT_RGB888),
           "depth": (ONI_SENSOR_DEPTH, ONI_PIXEL_FORMAT_DEPTH_1_MM),
           "ir": (ONI_SENSOR_IR, ONI_PIXEL_FORMAT_GRAY16)}  # IR cannot run while color does

_ONI_MAX_STR = 256


class _OniDeviceInfo(C.Structure):
    _fields_ = [("uri", C.c_char * _ONI_MAX_STR),
                ("vendor", C.c_char * _ONI_MAX_STR),
                ("name", C.c_char * _ONI_MAX_STR),
                ("usbVendorId", C.c_uint16),
                ("usbProductId", C.c_uint16)]


class _OniVideoMode(C.Structure):
    _fields_ = [("pixelFormat", C.c_int), ("resolutionX", C.c_int),
                ("resolutionY", C.c_int), ("fps", C.c_int)]


class _OniSensorInfo(C.Structure):
    _fields_ = [("sensorType", C.c_int), ("numSupportedVideoModes", C.c_int),
                ("pSupportedVideoModes", C.POINTER(_OniVideoMode))]


class _OniFrame(C.Structure):
    # Layout from OniCTypes.h; only data/dataSize/width/height/stride are used.
    _fields_ = [("dataSize", C.c_int), ("data", C.c_void_p),
                ("sensorType", C.c_int), ("timestamp", C.c_uint64),
                ("frameIndex", C.c_int), ("width", C.c_int), ("height", C.c_int),
                ("videoMode", _OniVideoMode), ("croppingEnabled", C.c_int),
                ("cropOriginX", C.c_int), ("cropOriginY", C.c_int),
                ("stride", C.c_int)]


def _find_redist() -> Path:
    pf = Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
    pf86 = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))
    candidates = [os.environ.get("OPENNI2_REDIST"), pf / "OpenNI2" / "Redist",
                  pf86 / "OpenNI2" / "Redist"]
    for c in candidates:
        if c and (Path(c) / "OpenNI2.dll").is_file():
            return Path(c)
    raise RuntimeError(
        "OpenNI2.dll not found. Install OpenNI2 2.2.0.33 x64 "
        "(https://structure.io/openni) or set OPENNI2_REDIST to its Redist folder.")


@functools.cache  # once per process: re-adding the DLL dir on every hotplug poll ends in WinError 206
def _load() -> C.CDLL:
    if sys.platform != "win32":
        raise RuntimeError("Only Windows is wired up; port _find_redist() for this OS.")
    redist = _find_redist()
    oni = C.CDLL(str(redist / "OpenNI2.dll"))
    oni._dll_dir = os.add_dll_directory(str(redist))  # keep alive for later driver loads
    sigs = {
        "oniInitialize": ([C.c_int], C.c_int),
        "oniShutdown": ([], None),
        "oniGetDeviceList": ([C.POINTER(C.POINTER(_OniDeviceInfo)), C.POINTER(C.c_int)], C.c_int),
        "oniReleaseDeviceList": ([C.POINTER(_OniDeviceInfo)], C.c_int),
        "oniDeviceOpen": ([C.c_char_p, C.POINTER(C.c_void_p)], C.c_int),
        "oniDeviceClose": ([C.c_void_p], C.c_int),
        "oniDeviceGetSensorInfo": ([C.c_void_p, C.c_int], C.POINTER(_OniSensorInfo)),
        "oniDeviceCreateStream": ([C.c_void_p, C.c_int, C.POINTER(C.c_void_p)], C.c_int),
        "oniStreamSetProperty": ([C.c_void_p, C.c_int, C.c_void_p, C.c_int], C.c_int),
        "oniStreamStart": ([C.c_void_p], C.c_int),
        "oniStreamStop": ([C.c_void_p], None),
        "oniStreamDestroy": ([C.c_void_p], None),
        "oniStreamReadFrame": ([C.c_void_p, C.POINTER(C.POINTER(_OniFrame))], C.c_int),
        "oniWaitForAnyStream": ([C.POINTER(C.c_void_p), C.c_int, C.POINTER(C.c_int), C.c_int], C.c_int),
        "oniFrameRelease": ([C.POINTER(_OniFrame)], None),
        "oniStreamGetProperty": ([C.c_void_p, C.c_int, C.c_void_p, C.POINTER(C.c_int)], C.c_int),
        "oniDeviceSetProperty": ([C.c_void_p, C.c_int, C.c_void_p, C.c_int], C.c_int),
        "oniDeviceGetProperty": ([C.c_void_p, C.c_int, C.c_void_p, C.POINTER(C.c_int)], C.c_int),
        "oniGetExtendedError": ([], C.c_char_p),
    }
    for name, (argtypes, restype) in sigs.items():
        fn = getattr(oni, name)
        fn.argtypes = argtypes
        fn.restype = restype
    # Keep OpenNI initialized for the whole process: each real init/shutdown cycle leaks
    # 2 handles inside OpenNI (~29k a day from the 6 s hotplug scan); later pairs only refcount.
    oni.oniInitialize(ONI_API_VERSION)
    return oni


def _check(oni: C.CDLL, status: int, what: str) -> None:
    if status != ONI_STATUS_OK:
        err = oni.oniGetExtendedError()
        raise RuntimeError(f"{what} failed ({status}): {err.decode(errors='replace') if err else ''}")


def list_devices() -> list[tuple[str, bytes]]:
    """(serial number, uri) of connected Xtions sorted by serial, so camera N is
    the same unit on any USB port; [] without OpenNI2. Opening a unit another
    thread streams from shares it and does not disturb the stream."""
    try:
        oni = _load()
    except RuntimeError:
        return []
    if oni.oniInitialize(ONI_API_VERSION) != ONI_STATUS_OK:
        return []
    hung = False
    try:
        devices, count = C.POINTER(_OniDeviceInfo)(), C.c_int()
        if oni.oniGetDeviceList(C.byref(devices), C.byref(count)) != ONI_STATUS_OK:
            return []
        units = []
        for d in devices[:count.value]:
            serial = _read_serial(oni, d.uri)
            if serial is None:
                # A wedged unit blocks oniDeviceOpen forever: skip it, restart
                # its firmware, and let a later scan pick it up.
                hung = True
                try:
                    reboot_firmware(d.uri)
                except OSError:
                    pass
            # A unit still booting (just plugged in, firmware restart) has no
            # readable serial yet; leave it for the next scan rather than
            # mistaking it for a new camera.
            elif serial:
                units.append((serial, d.uri))
        oni.oniReleaseDeviceList(devices)
        return sorted(units)
    finally:
        if not hung:  # a probe thread may still be inside OpenNI: keep it initialized
            oni.oniShutdown()


def _read_serial(oni, uri: bytes, timeout: float = 5.0):
    """Serial number, "" if not readable yet, None if the open hung."""
    result = {}

    def probe():
        handle, buf = C.c_void_p(), C.create_string_buffer(64)
        if oni.oniDeviceOpen(uri, C.byref(handle)) == ONI_STATUS_OK:
            size = C.c_int(64)
            oni.oniDeviceGetProperty(handle, ONI_DEVICE_PROPERTY_SERIAL_NUMBER, buf, C.byref(size))
            oni.oniDeviceClose(handle)
        result["serial"] = buf.value.decode(errors="replace")

    worker = threading.Thread(target=probe, daemon=True)
    worker.start()
    worker.join(timeout)
    return result.get("serial")


def usb_controller(uri: bytes) -> str | None:
    """PCI instance id of the USB host controller a unit hangs off, or None.

    Xtions on one controller share its USB 2.0 bandwidth (~40 MB/s): two color
    streams fit, color + depth on both do not, whichever ports or hubs are used.
    """
    # interface path \\?\usb#vid_1d27&pid_0601&mi_00#c&21b6...#{guid} -> instance id
    parts = uri.decode(errors="replace").split("#")
    if len(parts) < 3:
        return None
    instance = f"{parts[0][4:]}\\{parts[1]}\\{parts[2]}".upper()
    cfg = C.WinDLL("cfgmgr32")
    node, buf = C.c_uint32(), C.create_unicode_buffer(512)
    if cfg.CM_Locate_DevNodeW(C.byref(node), instance, 0) != 0:
        return None
    for _ in range(12):
        parent = C.c_uint32()
        if cfg.CM_Get_Parent(C.byref(parent), node, 0) != 0:
            return None
        node = parent
        if cfg.CM_Get_Device_IDW(node, buf, len(buf), 0) != 0:
            return None
        if buf.value.upper().startswith("PCI\\"):
            return buf.value
    return None


def device_uris() -> list[bytes]:
    return [uri for _, uri in list_devices()]


def device_count() -> int:
    return len(list_devices())


def reboot_firmware(uri: bytes) -> None:
    """Restart the Xtion's firmware without admin rights or replugging.

    Clears the state where streams stop starting (oniStreamStart fails, or depth
    never delivers) after many mode switches. The OpenNI URI is the PSDrv driver
    interface path; send it SET_MODE(REBOOT) as a vendor control transfer
    (protocol in docs/reverse-engineering.md). The device re-enumerates in ~8 s.
    """
    k32 = C.WinDLL("kernel32", use_last_error=True)
    k32.CreateFileW.restype = C.c_void_p
    k32.CreateFileW.argtypes = (C.c_wchar_p, C.c_uint32, C.c_uint32, C.c_void_p, C.c_uint32,
                                C.c_uint32, C.c_void_p)
    k32.DeviceIoControl.argtypes = (C.c_void_p, C.c_uint32, C.c_void_p, C.c_uint32, C.c_void_p,
                                    C.c_uint32, C.POINTER(C.c_uint32), C.c_void_p)
    k32.CloseHandle.argtypes = (C.c_void_p,)
    handle = k32.CreateFileW(uri.decode(), 0xC0000000, 3, None, 3, 0, None)  # RW, share RW, OPEN_EXISTING
    if handle in (None, C.c_void_p(-1).value):
        raise OSError(C.get_last_error(), "cannot open the Xtion driver interface")
    try:
        # A unit that hangs on open has a stalled control pipe, which swallows
        # the reboot command: clear it first with the driver's RESET_DEVICE.
        returned = C.c_uint32()
        k32.DeviceIoControl(handle, (0x22 << 16) | (1 << 2), None, 0, None, 0, C.byref(returned), None)
        # CONTROL_TRANSFER: host->device, vendor request 0, 3 s timeout (packed, 11 bytes)
        ctrl = struct.pack("<BBBHHI", 0, 2, 0, 0, 0, 3000)
        # firmware command: magic, size in words, opcode SET_MODE (6), id, mode REBOOT (4)
        cmd = C.create_string_buffer(struct.pack("<5H", 0x4D47, 1, 6, 1, 4), 10)
        returned = C.c_uint32()
        ioctl_control_transfer = (0x22 << 16) | (4 << 2) | 2  # METHOD_OUT_DIRECT
        # the firmware reboots before acknowledging, so a failed transfer is expected
        k32.DeviceIoControl(handle, ioctl_control_transfer, ctrl, len(ctrl), cmd, 10,
                            C.byref(returned), None)
    finally:
        k32.CloseHandle(handle)


class XtionCamera:
    """RGB (HxWx3 uint8) or depth (HxW uint16 millimetres) frames from OpenNI2."""

    def __init__(self, source: str = "color", size: tuple[int, int] | None = None,
                 fps: int | None = None, device: int | bytes = 0) -> None:
        if source not in SOURCES:
            raise ValueError(f"source must be one of {list(SOURCES)}")
        self.source = source
        self._sensor, self._format = SOURCES[source]
        # The firmware's 1280x960 color mode (and 720p) sends luminance only: the
        # image is grey. Crop 1280x960 from the color 1280x1024 mode instead.
        self._crop = 0
        if source == "color" and size and tuple(size) == (1280, 960):
            size, self._crop = (1280, 1024), 32
        self.modes: list[tuple[int, int, int]] = []
        self._oni = _load()
        _check(self._oni, self._oni.oniInitialize(ONI_API_VERSION), "oniInitialize")
        self._device = C.c_void_p()
        self._stream = C.c_void_p()
        self._device_list = C.POINTER(_OniDeviceInfo)()
        try:
            count = C.c_int()
            _check(self._oni, self._oni.oniGetDeviceList(C.byref(self._device_list), C.byref(count)),
                   "oniGetDeviceList")
            if count.value == 0:
                raise RuntimeError("No OpenNI2 device found. Check the Xtion is on a USB 2.0 port "
                                   "and appears as 'PrimeSense Carmine' in Device Manager.")
            if isinstance(device, bytes):  # a specific unit (uri from list_devices)
                uri = device
                if uri not in [d.uri for d in self._device_list[:count.value]]:
                    raise RuntimeError("Xtion not connected (unplugged?)")
            else:  # camera N, in serial-number order
                units = list_devices()
                if device >= len(units):
                    raise RuntimeError(f"Xtion #{device + 1} not connected ({len(units)} found)")
                uri = units[device][1]
            self.device_name = uri.decode(errors="replace")
            _check(self._oni, self._oni.oniDeviceOpen(uri, C.byref(self._device)), "oniDeviceOpen")
            # BULK endpoints instead of the Windows default ISO: an isochronous
            # bandwidth reservation fails behind hubs / with a second Xtion
            # ("Failed to set USB interface"); bulk needs none. Rejected
            # harmlessly when this unit is already streaming (shared handle).
            usb = C.c_uint64(XN_SENSOR_USB_INTERFACE_BULK_ENDPOINTS)
            self._oni.oniDeviceSetProperty(self._device, XN_MODULE_PROPERTY_USB_INTERFACE,
                                           C.byref(usb), C.sizeof(usb))
            _check(self._oni, self._oni.oniDeviceCreateStream(self._device, self._sensor,
                                                              C.byref(self._stream)),
                   "oniDeviceCreateStream")

            # Default device mode is 320x240; pick 640x480 (or the requested size).
            sensor = self._oni.oniDeviceGetSensorInfo(self._device, self._sensor)
            if sensor:
                raw = sensor.contents.pSupportedVideoModes
                self.modes = [(m.resolutionX, m.resolutionY, m.fps)
                              for m in raw[:sensor.contents.numSupportedVideoModes]
                              if m.pixelFormat == self._format]
            chosen = self._pick_mode(size, fps)
            if chosen:
                self._oni.oniStreamSetProperty(self._stream, ONI_STREAM_PROPERTY_VIDEO_MODE,
                                               C.byref(_OniVideoMode(self._format, *chosen)),
                                               C.sizeof(_OniVideoMode))

            mode, size = _OniVideoMode(), C.c_int(C.sizeof(_OniVideoMode))
            _check(self._oni, self._oni.oniStreamGetProperty(self._stream, ONI_STREAM_PROPERTY_VIDEO_MODE,
                                                             C.byref(mode), C.byref(size)),
                   "oniStreamGetProperty(VIDEO_MODE)")
            if mode.pixelFormat != self._format:
                raise RuntimeError(f"{self.source} stream is pixel format {mode.pixelFormat}, "
                                   f"expected {self._format}")
            self.width, self.height, self.fps = mode.resolutionX, mode.resolutionY - 2 * self._crop, mode.fps
            _check(self._oni, self._oni.oniStreamStart(self._stream), "oniStreamStart")
        except Exception:
            self.close()
            self._oni.oniShutdown()
            raise

    def _available(self) -> str:
        return ", ".join(f"{w}x{h}@{f}" for w, h, f in sorted(set(self.modes))) or "none"

    def _pick_mode(self, size: tuple[int, int] | None, fps: int | None):
        if not self.modes:
            return None
        want = size or (640, 480)
        matches = [m for m in self.modes if m[:2] == tuple(want)]
        if not matches and size:
            raise ValueError(f"{want[0]}x{want[1]} not supported; available: {self._available()}")
        matches = matches or self.modes
        if fps:
            exact = [m for m in matches if m[2] == fps]
            if not exact:
                raise ValueError(f"{want[0]}x{want[1]}@{fps} not supported; available: {self._available()}")
            matches = exact
        # Prefer 30 fps, otherwise the closest rate to it.
        return max(matches, key=lambda m: (m[2] == 30, -abs(m[2] - 30)))

    def read(self, timeout_ms: int = 5000) -> np.ndarray:
        """Block for the next frame and return a writable, contiguous array.

        Also sets: timestamp (sensor clock, us), frame_index, and host_time
        (arrival, 100 ns units of time.perf_counter_ns, the MFGetSystemTime clock)."""
        streams = (C.c_void_p * 1)(self._stream.value)
        index = C.c_int()
        status = self._oni.oniWaitForAnyStream(streams, 1, C.byref(index), timeout_ms)
        self.host_time = time.perf_counter_ns() // 100
        if status == ONI_STATUS_TIME_OUT:
            raise TimeoutError(f"no {self.source} frame within {timeout_ms} ms")
        _check(self._oni, status, "oniWaitForAnyStream")
        frame = C.POINTER(_OniFrame)()
        _check(self._oni, self._oni.oniStreamReadFrame(self._stream, C.byref(frame)), "oniStreamReadFrame")
        try:
            f = frame.contents
            self.timestamp, self.frame_index = f.timestamp, f.frameIndex
            raw = C.string_at(f.data, f.stride * f.height)
            if self.source in ("depth", "ir"):  # 16-bit
                row = f.stride // 2
                return np.frombuffer(raw, np.uint16, count=row * f.height).reshape(f.height, row) \
                    [:, : f.width].copy()
            return np.frombuffer(raw, np.uint8).reshape(f.height, f.stride)[:, : f.width * 3] \
                .reshape(f.height, f.width, 3)[self._crop: f.height - self._crop].copy()
        finally:
            self._oni.oniFrameRelease(frame)

    def set_property(self, prop: int, value: int) -> None:
        """Integer/bool stream property, e.g. AUTO_EXPOSURE (off = lock current)."""
        v = C.c_int(value)
        _check(self._oni, self._oni.oniStreamSetProperty(self._stream, prop, C.byref(v), C.sizeof(v)),
               f"oniStreamSetProperty({prop})")

    def register_to_color(self) -> None:
        """Hardware depth-to-color registration: depth pixels line up with the RGB image."""
        v = C.c_int(1)  # IMAGE_REGISTRATION_DEPTH_TO_COLOR
        _check(self._oni, self._oni.oniDeviceSetProperty(self._device, ONI_DEVICE_PROPERTY_IMAGE_REGISTRATION,
                                                         C.byref(v), C.sizeof(v)), "image registration")

    def close(self) -> None:
        if self._stream:
            self._oni.oniStreamStop(self._stream)
            self._oni.oniStreamDestroy(self._stream)
            self._stream = C.c_void_p()
        if self._device:
            self._oni.oniDeviceClose(self._device)
            self._device = C.c_void_p()
        if self._device_list:
            self._oni.oniReleaseDeviceList(self._device_list)
            self._device_list = C.POINTER(_OniDeviceInfo)()

    def __enter__(self) -> "XtionCamera":
        return self

    def __exit__(self, *exc) -> None:
        self.close()
        self._oni.oniShutdown()
