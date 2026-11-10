"""Register the Xtion Virtual Camera DirectShow filter for the current user.

Writes HKCU\\Software\\Classes, so no administrator rights are needed.
"""
import sys
import winreg
from pathlib import Path

CLSID = "{7B3C4F2A-9E41-4C8B-9F2D-5A6E1C0D8B71}"
VIDEO_INPUT_CATEGORY = "{860BB310-5D01-11d0-BD3B-00A0C911CE86}"
NAME = "Xtion Virtual Camera"
DLL = Path(__file__).resolve().parent / "bin" / "x64" / "XtionVirtualCam.dll"
BASE = rf"Software\Classes\CLSID\{CLSID}"
INSTANCE = rf"Software\Classes\CLSID\{VIDEO_INPUT_CATEGORY}\Instance\{CLSID}"
VIEW = winreg.KEY_WRITE | winreg.KEY_WOW64_64KEY


def _delete_tree(root, path):
    try:
        with winreg.OpenKey(root, path, 0, winreg.KEY_ALL_ACCESS | winreg.KEY_WOW64_64KEY) as key:
            while True:
                try:
                    name = winreg.EnumKey(key, 0)
                except OSError:
                    break
                _delete_tree(root, path + "\\" + name)
        winreg.DeleteKey(root, path)
    except FileNotFoundError:
        pass


def register():
    if not DLL.is_file():
        sys.exit(f"Missing {DLL}. Run driver/build.ps1 first.")
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, BASE, 0, VIEW) as key:
        winreg.SetValueEx(key, None, 0, winreg.REG_SZ, NAME)
        with winreg.CreateKeyEx(key, "InprocServer32", 0, winreg.KEY_WRITE) as sub:
            winreg.SetValueEx(sub, None, 0, winreg.REG_SZ, str(DLL))
            winreg.SetValueEx(sub, "ThreadingModel", 0, winreg.REG_SZ, "Both")
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, INSTANCE, 0, VIEW) as key:
        winreg.SetValueEx(key, None, 0, winreg.REG_SZ, NAME)
        winreg.SetValueEx(key, "CLSID", 0, winreg.REG_SZ, CLSID)
        winreg.SetValueEx(key, "FriendlyName", 0, winreg.REG_SZ, NAME)
    print(f"Registered '{NAME}' for the current user.")


def unregister():
    _delete_tree(winreg.HKEY_CURRENT_USER, INSTANCE)
    _delete_tree(winreg.HKEY_CURRENT_USER, BASE)
    print(f"Unregistered '{NAME}'.")


if __name__ == "__main__":
    unregister() if "--unregister" in sys.argv else register()
