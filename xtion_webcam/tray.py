"""Taskbar app: pick RGB or depth, then quit. No GUI toolkit, only Win32 via ctypes."""
import ctypes
import ctypes.wintypes as wt
import sys
import threading

from .openni import XtionCamera
from .render import colorize_depth
from .vcam import VirtualCamera

user32 = ctypes.WinDLL("user32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

WM_APP = 0x8000
WM_TRAY = WM_APP + 1
WM_DESTROY = 0x0002
WM_RBUTTONUP = 0x0205
NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
NIF_MESSAGE, NIF_ICON, NIF_TIP = 1, 2, 4
MF_STRING, MF_GRAYED, MF_CHECKED, MF_SEPARATOR = 0x0, 0x1, 0x8, 0x800
TPM_RIGHTBUTTON, TPM_RETURNCMD = 0x2, 0x100
ID_RGB, ID_DEPTH, ID_QUIT = 1, 2, 3
TIPS = {"color": "Xtion Virtual Camera (RGB)", "depth": "Xtion Virtual Camera (Depth)"}


class Streamer:
    """Capture loop that can switch source without tearing down the frame mapping."""

    def __init__(self) -> None:
        self._source = "color"
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def set_source(self, source: str) -> None:
        self._source = source

    def source(self) -> str:
        return self._source

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        # shortcut: both Xtion sources are 640x480; reopen the sink if that changes.
        sink = VirtualCamera(640, 480, 30)
        try:
            while not self._stop.is_set():
                source = self._source
                try:
                    with XtionCamera(source) as cam:
                        while not self._stop.is_set() and self._source == source:
                            frame = cam.read()
                            sink.send(colorize_depth(frame) if source == "depth" else frame)
                except Exception as exc:
                    print(f"{source}: {exc}", file=sys.stderr)
                    self._stop.wait(2)
        finally:
            sink.close()


class GUID(ctypes.Structure):
    _fields_ = [("Data1", ctypes.c_uint32), ("Data2", ctypes.c_uint16),
                ("Data3", ctypes.c_uint16), ("Data4", ctypes.c_ubyte * 8)]


WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [("cbSize", wt.UINT), ("style", wt.UINT), ("lpfnWndProc", WNDPROC),
                ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
                ("hInstance", wt.HINSTANCE), ("hIcon", wt.HICON), ("hCursor", wt.HANDLE),
                ("hbrBackground", wt.HBRUSH), ("lpszMenuName", wt.LPCWSTR),
                ("lpszClassName", wt.LPCWSTR), ("hIconSm", wt.HICON)]


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("hWnd", wt.HWND), ("uID", wt.UINT),
                ("uFlags", wt.UINT), ("uCallbackMessage", wt.UINT), ("hIcon", wt.HICON),
                ("szTip", ctypes.c_wchar * 128), ("dwState", wt.DWORD),
                ("dwStateMask", wt.DWORD), ("szInfo", ctypes.c_wchar * 256),
                ("uVersion", wt.UINT), ("szInfoTitle", ctypes.c_wchar * 64),
                ("dwInfoFlags", wt.DWORD), ("guidItem", GUID), ("hBalloonIcon", wt.HICON)]


user32.DefWindowProcW.restype = ctypes.c_ssize_t
user32.DefWindowProcW.argtypes = (wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
user32.RegisterClassExW.argtypes = (ctypes.POINTER(WNDCLASSEXW),)
user32.CreateWindowExW.restype = wt.HWND
user32.CreateWindowExW.argtypes = (wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, ctypes.c_int,
                                   ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.HWND, wt.HMENU,
                                   wt.HINSTANCE, ctypes.c_void_p)
user32.LoadIconW.restype = wt.HICON
user32.LoadIconW.argtypes = (wt.HINSTANCE, wt.LPCWSTR)
user32.LoadCursorW.restype = wt.HANDLE
user32.LoadCursorW.argtypes = (wt.HINSTANCE, wt.LPCWSTR)
shell32.Shell_NotifyIconW.argtypes = (wt.DWORD, ctypes.POINTER(NOTIFYICONDATAW))
user32.CreatePopupMenu.restype = wt.HMENU
user32.AppendMenuW.argtypes = (wt.HMENU, wt.UINT, ctypes.c_size_t, wt.LPCWSTR)
user32.TrackPopupMenu.restype = ctypes.c_int
user32.TrackPopupMenu.argtypes = (wt.HMENU, wt.UINT, ctypes.c_int, ctypes.c_int,
                                  ctypes.c_int, wt.HWND, ctypes.c_void_p)
user32.GetMessageW.argtypes = (ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT)


class Tray:
    def __init__(self) -> None:
        self.streamer = Streamer()
        self._wndproc = WNDPROC(self._on_message)
        hinst = kernel32.GetModuleHandleW(None)
        wc = WNDCLASSEXW(ctypes.sizeof(WNDCLASSEXW), 0, self._wndproc, 0, 0, hinst,
                         user32.LoadIconW(None, ctypes.cast(ctypes.c_void_p(32512), wt.LPCWSTR)),
                         user32.LoadCursorW(None, ctypes.cast(ctypes.c_void_p(32512), wt.LPCWSTR)),
                         None, None, "XtionTrayWindow", None)
        user32.RegisterClassExW(ctypes.byref(wc))
        self.hwnd = user32.CreateWindowExW(0, "XtionTrayWindow", "Xtion Virtual Camera", 0,
                                           0, 0, 0, 0, None, None, hinst, None)
        self.nid = NOTIFYICONDATAW()
        self.nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        self.nid.hWnd = self.hwnd
        self.nid.uID = 1
        self.nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        self.nid.uCallbackMessage = WM_TRAY
        self.nid.hIcon = user32.LoadIconW(None, ctypes.cast(ctypes.c_void_p(32512), wt.LPCWSTR))
        self.nid.szTip = TIPS["color"]
        shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(self.nid))

    def _set_source(self, source: str) -> None:
        self.streamer.set_source(source)
        self.nid.szTip = TIPS[source]
        shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(self.nid))

    def _menu(self) -> None:
        menu = user32.CreatePopupMenu()
        current = self.streamer.source()
        user32.AppendMenuW(menu, MF_STRING | MF_GRAYED, 0, "Xtion Virtual Camera")
        user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
        user32.AppendMenuW(menu, MF_STRING | (MF_CHECKED if current == "color" else 0), ID_RGB, "RGB")
        user32.AppendMenuW(menu, MF_STRING | (MF_CHECKED if current == "depth" else 0), ID_DEPTH, "Depth")
        user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
        user32.AppendMenuW(menu, MF_STRING, ID_QUIT, "Quit")

        pt = wt.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        user32.SetForegroundWindow(self.hwnd)
        cmd = user32.TrackPopupMenu(menu, TPM_RIGHTBUTTON | TPM_RETURNCMD, pt.x, pt.y, 0,
                                    self.hwnd, None)
        user32.DestroyMenu(menu)
        if cmd == ID_RGB:
            self._set_source("color")
        elif cmd == ID_DEPTH:
            self._set_source("depth")
        elif cmd == ID_QUIT:
            user32.PostQuitMessage(0)

    def _on_message(self, hwnd, msg, wparam, lparam):
        if msg == WM_TRAY and lparam == WM_RBUTTONUP:
            self._menu()
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def run(self) -> None:
        self.streamer.start()
        print("Running in the taskbar. Right-click the icon to switch RGB/Depth or quit.")
        msg = wt.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
        self.streamer.stop()
        shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self.nid))


if __name__ == "__main__":
    Tray().run()
