"""Register the Xtion Virtual Camera DirectShow filter for the current user.

Registers both the 64-bit and 32-bit COM views of HKCU\\Software\\Classes,
so no administrator rights are needed. One entry per camera: camera N uses
the base CLSID with N added to its last byte (see CamIndex() in
XtionVirtualCam.cpp) and reads Local\\XtionVirtualCam[N].

    python -m xtion_webcam.register [count]      # default 1
    python -m xtion_webcam.register --unregister
"""
import sys
import winreg
from pathlib import Path

MAX_CAMERAS = 4
VIDEO_INPUT_CATEGORY = "{860BB310-5D01-11d0-BD3B-00A0C911CE86}"
LEGACY_CLSIDS = ["{7B3C4F2A-9E41-4C8B-9F2D-5A6E1C0D8B71}"]


def bin_path(arch: str, name: str) -> Path:
    """A driver binary: bundled next to the app (XtionCamera.exe) or in driver/bin."""
    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS) / name
    return Path(__file__).resolve().parent.parent / "driver" / "bin" / arch / name


ARCHS = {"x64": bin_path("x64", "XtionVC640.dll"), "x86": bin_path("x86", "XtionVC32.dll")}
VIEWS = {"x64": winreg.KEY_WOW64_64KEY, "x86": winreg.KEY_WOW64_32KEY}


def clsid(index: int) -> str:
    # sorts first in the device list, so apps default to camera 1
    return "{0011A4F2-9E41-4C8B-9F2D-5A6E1C0D8B%02X}" % (0x71 + index)


def name(index: int) -> str:
    return "Xtion Virtual Camera" + (f" {index + 1}" if index else "")


def register_kind(index: int, dll: Path, view: int) -> None:
    base = rf"Software\Classes\CLSID\{clsid(index)}"
    instance = rf"Software\Classes\CLSID\{VIDEO_INPUT_CATEGORY}\Instance\{clsid(index)}"
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, base, 0, winreg.KEY_WRITE | view) as key:
        winreg.SetValueEx(key, None, 0, winreg.REG_SZ, name(index))
        with winreg.CreateKeyEx(key, "InprocServer32", 0, winreg.KEY_WRITE) as sub:
            winreg.SetValueEx(sub, None, 0, winreg.REG_SZ, str(dll))
            winreg.SetValueEx(sub, "ThreadingModel", 0, winreg.REG_SZ, "Both")
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, instance, 0, winreg.KEY_WRITE | view) as key:
        winreg.SetValueEx(key, None, 0, winreg.REG_SZ, name(index))
        winreg.SetValueEx(key, "CLSID", 0, winreg.REG_SZ, clsid(index))
        winreg.SetValueEx(key, "FriendlyName", 0, winreg.REG_SZ, name(index))


def register(count: int = 1) -> None:
    """Register cameras 0..count-1 and remove any registered beyond that."""
    for dll in ARCHS.values():
        if not dll.is_file():
            raise FileNotFoundError(f"Missing {dll}. Run driver/build.ps1 first.")
    count = max(1, min(count, MAX_CAMERAS))
    for index in range(count):
        for kind, view in VIEWS.items():
            register_kind(index, ARCHS[kind], view)
    _remove([clsid(i) for i in range(count, MAX_CAMERAS)])
    print(f"Registered {', '.join(repr(name(i)) for i in range(count))} (x64 + x86) for the current user.")


def _delete_tree(root, path, view):
    try:
        with winreg.OpenKey(root, path, 0, winreg.KEY_ALL_ACCESS | view) as key:
            names = []
            while True:
                try:
                    names.append(winreg.EnumKey(key, len(names)))
                except OSError:
                    break
        for sub in names:
            _delete_tree(root, path + "\\" + sub, view)
        try:
            winreg.DeleteKeyEx(root, path, view)
        except OSError as exc:
            print(f"could not delete {path}: {exc}", file=sys.stderr)
    except FileNotFoundError:
        pass


def _remove(clsids) -> None:
    for c in clsids:
        instance = rf"Software\Classes\CLSID\{VIDEO_INPUT_CATEGORY}\Instance\{c}"
        base = rf"Software\Classes\CLSID\{c}"
        for view in VIEWS.values():
            _delete_tree(winreg.HKEY_CURRENT_USER, instance, view)
            _delete_tree(winreg.HKEY_CURRENT_USER, base, view)


def unregister() -> None:
    _remove([clsid(i) for i in range(MAX_CAMERAS)] + LEGACY_CLSIDS)
    print("Unregistered the Xtion virtual cameras.")


if __name__ == "__main__":
    if "--unregister" in sys.argv:
        unregister()
    else:
        register(int(sys.argv[1]) if len(sys.argv) > 1 else 1)
