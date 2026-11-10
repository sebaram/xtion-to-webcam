"""Talk to the Xtion through the installed PSDrv kernel driver, without OpenNI2.

This is the first step of replacing OpenNI2: enumerate the device interface,
open it, query the driver, and issue a raw USB control transfer.

Usage:  python tools/psdrv_probe.py
"""
import ctypes
import ctypes.wintypes as wt
import struct
import sys
import time

setupapi = ctypes.WinDLL("setupapi", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)


class GUID(ctypes.Structure):
    _fields_ = [("Data1", ctypes.c_uint32), ("Data2", ctypes.c_uint16),
                ("Data3", ctypes.c_uint16), ("Data4", ctypes.c_ubyte * 8)]


# From ThirdParty/PSCommon/XnLib/Driver/Win32/Build/sys/PSDrvPublic.h
GUID_CLASS_PSDRV_USB = GUID(0xC3B5F022, 0x5A42, 0x1980,
                            (ctypes.c_ubyte * 8)(0x19, 0x09, 0xEA, 0x72, 0x09, 0x56, 0x01, 0xB1))
FILE_DEVICE_UNKNOWN = 0x22


def ctl_code(function, method=0):
    return (FILE_DEVICE_UNKNOWN << 16) | (function << 2) | method


IOCTL_GET_CONFIG_DESCRIPTOR = ctl_code(0)
IOCTL_RESET_DEVICE = ctl_code(1)
IOCTL_CONTROL_TRANSFER = ctl_code(4, 2)  # METHOD_OUT_DIRECT
IOCTL_GET_DRIVER_VERSION = ctl_code(6)
IOCTL_GET_DEVICE_SPEED = ctl_code(7)


class SP_DEVICE_INTERFACE_DATA(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("InterfaceClassGuid", GUID),
                ("Flags", wt.DWORD), ("Reserved", ctypes.c_size_t)]


class SP_DEVICE_INTERFACE_DETAIL_DATA_W(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("DevicePath", wt.WCHAR * 1)]


class CONTROL_TRANSFER(ctypes.Structure):
    _pack_ = 1
    _fields_ = [("cDirection", ctypes.c_ubyte), ("cRequestType", ctypes.c_ubyte),
                ("cRequest", ctypes.c_ubyte), ("nValue", ctypes.c_uint16),
                ("nIndex", ctypes.c_uint16), ("nTimeout", ctypes.c_uint32)]


class DRIVER_VERSION(ctypes.Structure):
    _fields_ = [("major", wt.DWORD), ("minor", wt.DWORD),
                ("maintenance", wt.DWORD), ("build", wt.DWORD)]


setupapi.SetupDiGetClassDevsW.restype = wt.HANDLE
setupapi.SetupDiGetClassDevsW.argtypes = (ctypes.POINTER(GUID), wt.LPCWSTR, wt.HWND, wt.DWORD)
setupapi.SetupDiEnumDeviceInterfaces.argtypes = (wt.HANDLE, ctypes.c_void_p, ctypes.POINTER(GUID),
                                                wt.DWORD, ctypes.POINTER(SP_DEVICE_INTERFACE_DATA))
setupapi.SetupDiGetDeviceInterfaceDetailW.argtypes = (wt.HANDLE, ctypes.POINTER(SP_DEVICE_INTERFACE_DATA),
                                                     ctypes.c_void_p, wt.DWORD,
                                                     ctypes.POINTER(wt.DWORD), ctypes.c_void_p)
kernel32.CreateFileW.restype = wt.HANDLE
kernel32.CreateFileW.argtypes = (wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.c_void_p, wt.DWORD,
                                 wt.DWORD, wt.HANDLE)
kernel32.DeviceIoControl.argtypes = (wt.HANDLE, wt.DWORD, ctypes.c_void_p, wt.DWORD,
                                     ctypes.c_void_p, wt.DWORD, ctypes.POINTER(wt.DWORD),
                                     ctypes.c_void_p)
kernel32.CloseHandle.argtypes = (wt.HANDLE,)
setupapi.SetupDiDestroyDeviceInfoList.argtypes = (wt.HANDLE,)

DIGCF_PRESENT, DIGCF_DEVICEINTERFACE = 0x2, 0x10
GENERIC_READ, GENERIC_WRITE = 0x80000000, 0x40000000
OPEN_EXISTING = 3
FILE_SHARE_READ, FILE_SHARE_WRITE = 1, 2


def find_device_path():
    devs = setupapi.SetupDiGetClassDevsW(ctypes.byref(GUID_CLASS_PSDRV_USB), None, None,
                                         DIGCF_PRESENT | DIGCF_DEVICEINTERFACE)
    if devs in (None, wt.HANDLE(-1).value):
        raise RuntimeError(f"SetupDiGetClassDevs failed: {ctypes.get_last_error()}")
    try:
        iface = SP_DEVICE_INTERFACE_DATA()
        iface.cbSize = ctypes.sizeof(SP_DEVICE_INTERFACE_DATA)
        if not setupapi.SetupDiEnumDeviceInterfaces(devs, None, ctypes.byref(GUID_CLASS_PSDRV_USB),
                                                    0, ctypes.byref(iface)):
            raise RuntimeError("No PSDrv device interface found (is the Xtion plugged in?)")
        needed = wt.DWORD()
        setupapi.SetupDiGetDeviceInterfaceDetailW(devs, ctypes.byref(iface), None, 0,
                                                  ctypes.byref(needed), None)
        detail = ctypes.create_string_buffer(needed.value)
        ctypes.cast(detail, ctypes.POINTER(wt.DWORD))[0] = ctypes.sizeof(SP_DEVICE_INTERFACE_DETAIL_DATA_W)
        if not setupapi.SetupDiGetDeviceInterfaceDetailW(devs, ctypes.byref(iface), detail,
                                                         needed.value, ctypes.byref(needed), None):
            raise RuntimeError(f"SetupDiGetDeviceInterfaceDetail failed: {ctypes.get_last_error()}")
        return ctypes.wstring_at(ctypes.addressof(detail) + ctypes.sizeof(wt.DWORD))
    finally:
        setupapi.SetupDiDestroyDeviceInfoList(devs)


def ioctl(handle, code, in_buf, in_size, out_size):
    out = ctypes.create_string_buffer(out_size)
    returned = wt.DWORD()
    ok = kernel32.DeviceIoControl(handle, code, in_buf, in_size, out, out_size,
                                  ctypes.byref(returned), None)
    if not ok:
        raise OSError(ctypes.get_last_error(), "DeviceIoControl failed")
    return out.raw[:returned.value]


def control(handle, direction, data, size, timeout=5000):
    """direction: 0 = host->device (data), 1 = device->host (returns bytes)."""
    ctrl = CONTROL_TRANSFER(direction, 2, 0, 0, 0, timeout)  # request type 2 = vendor
    buf = ctypes.create_string_buffer(data if data is not None else size, size)
    returned = wt.DWORD()
    ok = kernel32.DeviceIoControl(handle, IOCTL_CONTROL_TRANSFER, ctypes.byref(ctrl),
                                  ctypes.sizeof(ctrl), buf, size, ctypes.byref(returned), None)
    if not ok:
        raise OSError(ctypes.get_last_error(), "control transfer failed")
    return returned.value if direction == 0 else buf.raw[:returned.value]


def get_version(handle):
    """First PS1080 firmware command: GET_VERSION (opcode 0).

    OpenNI2's device init assumes FW >= 5.1 first, so the header is V26
    (magic XN_HOST_MAGIC_26) and the very first send often times out.
    """
    request = struct.pack("<4H", 0x4D47, 0, 0, 0)  # magic, size(words), opcode, id
    for attempt in range(3):
        try:
            sent = control(handle, 0, request, len(request), timeout=10000)
            if sent != len(request):
                raise OSError(f"only {sent} of {len(request)} bytes sent")
            reply = control(handle, 1, None, 4096, timeout=10000)
            break
        except OSError as exc:
            print(f"attempt {attempt + 1}: {exc}; resetting device and retrying")
            try:
                ioctl(handle, IOCTL_RESET_DEVICE, None, 0, 4)
            except OSError as reset_exc:
                print("reset failed:", reset_exc)
            time.sleep(2)
    else:
        raise OSError("device did not answer GET_VERSION")
    if len(reply) < 12:
        raise RuntimeError(f"short reply ({len(reply)} bytes)")
    # Locate the firmware header; the transport may prepend garbage.
    offset = 0
    while offset + 12 <= len(reply):
        magic = struct.unpack_from("<H", reply, offset)[0]
        if magic in (0x5350, 0x4252):  # XN_FW_MAGIC_25, XN_FW_MAGIC_26
            break
        offset += 2
    else:
        raise RuntimeError(f"no firmware magic in reply: {reply[:32].hex(' ')}")
    if magic == 0x5350:
        hdr = struct.unpack_from("<5H", reply, offset)  # magic, size, opcode, id, crc
        error = struct.unpack_from("<H", reply, offset + 10)[0]
        data = reply[offset + 12:]
    else:
        hdr = struct.unpack_from("<4H", reply, offset) + (0,)  # magic, size, opcode, id
        error = struct.unpack_from("<H", reply, offset + 8)[0]
        data = reply[offset + 10:]
    print(f"GET_VERSION reply: magic=0x{hdr[0]:04x} words={hdr[1]} opcode={hdr[2]} "
          f"id={hdr[3]} error={error} data={len(data)} bytes")
    if data:
        # XnHostProtocolGetVersion byte-swaps the first u16: data[1] is major.
        major, minor = data[1], data[0]
        build = struct.unpack_from("<H", data, 2)[0]
        chip = struct.unpack_from("<I", data, 4)[0]
        print(f"firmware: {major}.{minor}.{build} (chip 0x{chip:08x})")
    return reply


def reboot(handle):
    """SET_MODE with XN_HOST_PROTOCOL_MODE_REBOOT (4); restores the depth sensor
    after a USB RESET_DEVICE has left it uninitialized."""
    request = struct.pack("<5H", 0x4D47, 1, 6, 1, 4)  # magic, words, opcode, id, mode
    return control(handle, 0, request, len(request), timeout=3000)


def main():
    path = find_device_path()
    print("device path:", path)
    handle = kernel32.CreateFileW(path, GENERIC_READ | GENERIC_WRITE,
                                  FILE_SHARE_READ | FILE_SHARE_WRITE, None, OPEN_EXISTING, 0, None)
    if handle == wt.HANDLE(-1).value:
        raise OSError(ctypes.get_last_error(), "CreateFile failed")

    if "--reboot" in sys.argv:
        try:
            reboot(handle)
        except OSError as exc:
            print("reboot send ended:", exc)
        kernel32.CloseHandle(handle)
        print("firmware reboot sent; wait ~8 s before capturing depth")
        return 0

    version = DRIVER_VERSION()
    ctypes.memmove(ctypes.byref(version), ioctl(handle, IOCTL_GET_DRIVER_VERSION, None, 0,
                                                ctypes.sizeof(version)), ctypes.sizeof(version))
    print(f"psdrv version: {version.major}.{version.minor}.{version.maintenance}.{version.build}")

    speed = wt.DWORD()
    raw = ioctl(handle, IOCTL_GET_DEVICE_SPEED, None, 0, 4)
    ctypes.memmove(ctypes.byref(speed), raw, 4)
    print("device speed:", {0: "low", 1: "full", 2: "high"}.get(speed.value, speed.value))

    # Standard GET_DESCRIPTOR(DEVICE): proves raw control transfers work.
    ctrl = CONTROL_TRANSFER(1, 0, 0x06, 0x0100, 0, 5000)
    desc = ioctl(handle, IOCTL_CONTROL_TRANSFER, ctypes.byref(ctrl), ctypes.sizeof(ctrl), 18)
    if len(desc) >= 12:
        vid = desc[8] | (desc[9] << 8)
        pid = desc[10] | (desc[11] << 8)
        print(f"usb device descriptor: {len(desc)} bytes, VID=0x{vid:04x} PID=0x{pid:04x}")
    else:
        print("control transfer returned", desc.hex())

    raw = ioctl(handle, IOCTL_GET_CONFIG_DESCRIPTOR, None, 0, 4096)
    print(f"config descriptor: {len(raw)} bytes")
    print(raw[:32].hex(" "))

    print("--- firmware protocol ---")
    try:
        reply = get_version(handle)
        print("raw reply:", reply[:48].hex(" "))
    except OSError as exc:
        print("protocol probe failed:", exc)

    kernel32.CloseHandle(handle)
    return 0


if __name__ == "__main__":
    sys.exit(main())
