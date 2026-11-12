"""Shared guard for tests that need the Xtion / frame mappings to themselves."""
import ctypes
import unittest

_SYNCHRONIZE = 0x00100000


def tray_running() -> bool:
    """The tray app holds the devices and the shared frame mappings."""
    k32 = ctypes.WinDLL("kernel32")
    k32.OpenMutexW.restype = ctypes.c_void_p
    handle = k32.OpenMutexW(_SYNCHRONIZE, False, "Local\\XtionCameraTray")
    if handle:
        k32.CloseHandle(ctypes.c_void_p(handle))
    return bool(handle)


skip_if_tray = unittest.skipIf(tray_running(), "quit the Xtion Camera tray app first (it holds the camera)")
