"""Windows 11 Media Foundation virtual camera, owned by this process.

MFCreateVirtualCamera with session lifetime and current-user access needs no
administrator rights: the camera appears in the Camera app, Teams, Zoom and
browsers while this process runs and disappears when it exits, like plugging
in a USB camera. The media source itself (driver/XtionMFSource.cpp) must be
registered once, elevated, by driver/admin-setup.ps1.
"""
import ctypes as C

# IMFVirtualCamera vtable: IUnknown (0-2), IMFAttributes (3-32), then
# AddDeviceSourceInfo, AddProperty, AddRegistryEntry, Start (36), Stop, Remove (38).
_RELEASE, _START, _REMOVE = 2, 36, 38
_MF_VERSION = 0x00020070
_SOFTWARE_CAMERA, _SESSION_LIFETIME, _CURRENT_USER = 0, 0, 0
MAX_CAMERAS = 4


def source_clsid(index: int) -> str:
    """Matches CamClsid() in XtionMFSource.cpp."""
    return "{B7A6E91F-4C10-4B9E-8F5E-33C7D1E2F4%02X}" % (0xA6 + index)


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
