"""Register the Xtion Virtual Camera DirectShow filter for the current user.

Registers both the 64-bit and 32-bit COM views of HKCU\\Software\\Classes,
so no administrator rights are needed.
"""
import sys
import winreg
from pathlib import Path

CLSID = "{0011A4F2-9E41-4C8B-9F2D-5A6E1C0D8B71}"   # sorts first: apps default to it
LEGACY_CLIP = (CLSID, "{7B3C4F2A-9E41-4C8B-9F2D-5A6E1C0D8B71}")
VIDEO_INPUT_CATEGORY = "{860BB310-5D01-11d0-BD3B-00A0C911CE86}"
NAME = "Xtion Virtual Camera"
BASE = rf"Software\Classes\CLSID\{CLSID}"
INSTANCE = rf"Software\Classes\CLSID\{VIDEO_INPUT_CATEGORY}\Instance\{CLSID}"
ARCHS = {"x64": Path(__file__).resolve().parent / "bin" / "x64" / "XtionVC640.dll",
         "x86": Path(__file__).resolve().parent / "bin" / "x86" / "XtionVC32.dll"}
VIEWS = {"x64": winreg.KEY_WOW64_64KEY, "x86": winreg.KEY_WOW64_32KEY}


def register_kind(dll: Path, view: int) -> None:
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, BASE, 0, winreg.KEY_WRITE | view) as key:
        winreg.SetValueEx(key, None, 0, winreg.REG_SZ, NAME)
        with winreg.CreateKeyEx(key, "InprocServer32", 0, winreg.KEY_WRITE) as sub:
            winreg.SetValueEx(sub, None, 0, winreg.REG_SZ, str(dll))
            winreg.SetValueEx(sub, "ThreadingModel", 0, winreg.REG_SZ, "Both")
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, INSTANCE, 0, winreg.KEY_WRITE | view) as key:
        winreg.SetValueEx(key, None, 0, winreg.REG_SZ, NAME)
        winreg.SetValueEx(key, "CLSID", 0, winreg.REG_SZ, CLSID)
        winreg.SetValueEx(key, "FriendlyName", 0, winreg.REG_SZ, NAME)


def register() -> None:
    for kind, dll in ARCHS.items():
        if not dll.is_file():
            sys.exit(f"Missing {dll}. Run driver/build.ps1 first.")
    for kind, view in VIEWS.items():
        register_kind(ARCHS[kind], view)
    print(f"Registered '{NAME}' (x64 + x86) for the current user.")


def _delete_tree(root, path, view):
    try:
        with winreg.OpenKey(root, path, 0, winreg.KEY_ALL_ACCESS | view) as key:
            names = []
            while True:
                try:
                    names.append(winreg.EnumKey(key, len(names)))
                except OSError:
                    break
        for name in names:
            _delete_tree(root, path + "\\" + name, view)
        try:
            winreg.DeleteKey(root, path)
        except OSError as exc:
            print(f"could not delete {path}: {exc}", file=sys.stderr)
    except FileNotFoundError:
        pass


def unregister() -> None:
    for clsid in LEGACY_CLIP:
        instance = rf"Software\Classes\CLSID\{VIDEO_INPUT_CATEGORY}\Instance\{clsid}"
        base = rf"Software\Classes\CLSID\{clsid}"
        for view in VIEWS.values():
            _delete_tree(winreg.HKEY_CURRENT_USER, instance, view)
            _delete_tree(winreg.HKEY_CURRENT_USER, base, view)
    print(f"Unregistered '{NAME}'.")


if __name__ == "__main__":
    unregister() if "--unregister" in sys.argv else register()
