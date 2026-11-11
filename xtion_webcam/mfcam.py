"""Windows 11 Media Foundation virtual camera, owned by this process.

MFCreateVirtualCamera with session lifetime and current-user access needs no
administrator rights: the camera appears in the Camera app, Teams, Zoom and
browsers while this process runs and disappears when it exits, like plugging
in a USB camera. The media source itself (driver/XtionMFSource.cpp) must be
registered once, elevated, by install() (the tray app asks on first run).
"""
import ctypes as C
import os
import shutil
import subprocess
import time
import winreg
from pathlib import Path

from .register import bin_path

# IMFVirtualCamera vtable: IUnknown (0-2), IMFAttributes (3-32), then
# AddDeviceSourceInfo, AddProperty, AddRegistryEntry, Start (36), Stop, Remove (38).
_RELEASE, _START, _REMOVE = 2, 36, 38
_MF_VERSION = 0x00020070
_SOFTWARE_CAMERA, _SESSION_LIFETIME, _CURRENT_USER = 0, 0, 0
MAX_CAMERAS = 4
INSTALL_DIR = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "XtionWebcam"
LOG_DIR = Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "XtionWebcam"


def source_clsid(index: int) -> str:
    """Matches CamClsid() in XtionMFSource.cpp."""
    return "{B7A6E91F-4C10-4B9E-8F5E-33C7D1E2F4%02X}" % (0xA6 + index)


def is_installed() -> bool:
    """The machine-wide source is registered and matches the bundled DLL."""
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            rf"SOFTWARE\Classes\CLSID\{source_clsid(MAX_CAMERAS - 1)}\InprocServer32") as k:
            registered = Path(winreg.QueryValue(k, None))
        return registered.read_bytes() == bin_path("x64", "XtionMFSource.dll").read_bytes()
    except OSError:
        return False


def install() -> None:
    """Elevated, once (like installing a webcam driver): copy the source to
    Program Files and register it in HKLM so the frame server can load it."""
    INSTALL_DIR.mkdir(parents=True, exist_ok=True)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    # diagnostics log, written by the frame server (LOCAL SERVICE) and users
    subprocess.run(["icacls", str(LOG_DIR), "/grant", "*S-1-5-19:(OI)(CI)M",
                    "*S-1-5-11:(OI)(CI)M", "/T"], capture_output=True)
    try:
        remove_system_camera("Xtion Virtual Camera")  # left by v0.2.0
    except OSError:
        pass
    dll = INSTALL_DIR / "XtionMFSource.dll"
    for old in INSTALL_DIR.glob("*.old"):
        old.unlink(missing_ok=True)
    if dll.exists():  # the frame server may hold it: renaming a loaded DLL is allowed
        dll.rename(dll.with_name(f"XtionMFSource.{time.time_ns()}.old"))
    shutil.copyfile(bin_path("x64", "XtionMFSource.dll"), dll)
    rc = subprocess.run(["regsvr32", "/s", str(dll)]).returncode
    if rc:
        raise OSError(f"regsvr32 failed ({rc})")


def _method(obj: C.c_void_p, slot: int, *argtypes):
    vtbl = C.cast(obj, C.POINTER(C.POINTER(C.c_void_p)))[0]
    return C.WINFUNCTYPE(C.HRESULT, C.c_void_p, *argtypes)(vtbl[slot])


def _create(index: int, name: str, lifetime: int, access: int) -> C.c_void_p:
    C.oledll.ole32.CoInitializeEx(None, 0)  # COINIT_MULTITHREADED
    C.oledll.mfplat.MFStartup(_MF_VERSION, 0)
    create = C.oledll.mfsensorgroup.MFCreateVirtualCamera
    create.argtypes = [C.c_int, C.c_int, C.c_int, C.c_wchar_p, C.c_wchar_p,
                       C.c_void_p, C.c_ulong, C.POINTER(C.c_void_p)]
    cam = C.c_void_p()
    create(_SOFTWARE_CAMERA, lifetime, access, name, source_clsid(index), None, 0, C.byref(cam))
    return cam


def remove_system_camera(name: str, index: int = 0) -> None:
    """Delete a machine-wide camera left by older versions (needs elevation)."""
    cam = MFVirtualCamera.__new__(MFVirtualCamera)
    cam._cam = _create(index, name, 1, 1)  # System lifetime, all users
    cam.close()


class MFVirtualCamera:
    """Raises OSError if the OS lacks MFCreateVirtualCamera or the source is unregistered."""

    def __init__(self, index: int, name: str) -> None:
        self._cam = _create(index, name, _SESSION_LIFETIME, _CURRENT_USER)
        try:
            _method(self._cam, _START, C.c_void_p)(self._cam, None)
        except OSError:
            # Start reports MF_E_SHUTDOWN here, yet the Camera app, MediaCapture
            # and MSMF all stream from the camera (verified); keep it listed.
            pass

    def close(self) -> None:
        if self._cam:
            try:
                _method(self._cam, _REMOVE)(self._cam)
            except OSError:
                pass
            C.WINFUNCTYPE(C.c_ulong, C.c_void_p)(
                C.cast(self._cam, C.POINTER(C.POINTER(C.c_void_p)))[0][_RELEASE])(self._cam)
            self._cam = C.c_void_p()
