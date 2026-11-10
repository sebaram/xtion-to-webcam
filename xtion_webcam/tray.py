"""Taskbar app: switch source, resolution and mirroring, like NVIDIA Broadcast."""
import ctypes
import ctypes.wintypes as wt
import sys
import threading
import time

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
WM_LBUTTONUP = 0x0202
NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
NIF_MESSAGE, NIF_ICON, NIF_TIP = 1, 2, 4
MF_STRING, MF_GRAYED, MF_CHECKED, MF_SEPARATOR = 0x0, 0x1, 0x8, 0x800
TPM_RIGHTBUTTON, TPM_RETURNCMD = 0x2, 0x100
# Supported sensor modes (Xtion Pro Live); sizes for the color and depth stream.
COLOR_SIZES = [(320, 240), (640, 480), (1280, 720), (1280, 960), (1280, 1024)]
DEPTH_SIZES = [(160, 120), (320, 240), (640, 480)]


class Streamer:
    """Capture loop switching source/size/mirror without dropping the frame mapping
    while a consumer still holds it."""

    def __init__(self) -> None:
        self._cv = threading.Condition()
        self._source, self._size, self._mirror = "color", (640, 480), False
        self._stop_flag = False
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def set(self, source=None, size=None, mirror=None) -> None:
        with self._cv:
            if source is not None:
                self._source = source
            if size is not None:
                self._size = size
            if mirror is not None:
                self._mirror = mirror
            self._cv.notify_all()

    def active(self):
        """What is actually being served right now; a request may revert."""
        with self._cv:
            return self._source, self._size, self._mirror

    def stop(self) -> None:
        with self._cv:
            self._stop_flag = True
            self._cv.notify_all()

    def stopping(self) -> bool:
        with self._cv:
            return self._stop_flag

    def _open_sink(self, size):
        deadline = time.time() + 2.0
        while time.time() < deadline:
            try:
                return VirtualCamera(size[0], size[1], 30)
            except OSError:
                time.sleep(0.2)  # an app still holds the previous mapping
        return None

    def _open_camera(self, src, size):
        """Settle, open and verify one frame before committing to a camera session."""
        for _ in range(3):
            self._stop_wait(0.3)
            if self.stopping():
                return None
            cam = None
            try:
                cam = XtionCamera(src, size=size)
                cam.read(2000)
                if (cam.width, cam.height) == size:
                    return cam
            except TimeoutError:
                pass
            except ValueError as exc:
                print(f"{src} {size[0]}x{size[1]}: {exc}", file=sys.stderr)
                return None
            if cam:
                cam.close()
        return None

    def _run(self) -> None:
        sink = None
        current = None
        while not self.stopping():
            with self._cv:
                src, size, mirror = self._source, self._size, self._mirror
            try:
                if current != (src, size, mirror) and (sink is None or (sink.width, sink.height) != size):
                    # The mapping name is fixed: closing the old sink frees it,
                    # so a fresh CreateFileMapping decides whether the new size sticks.
                    if sink:
                        sink.close()
                        sink = None
                    new_sink = self._open_sink(size)
                    if new_sink is None:
                        # A consumer still holds the previous mapping: keep serving it.
                        prev = (current[1] if current else (640, 480))
                        new_sink = self._open_sink(prev)
                        if new_sink:
                            print(f"{size[0]}x{size[1]} busy; staying at "
                                  f"{prev[0]}x{prev[1]}", file=sys.stderr)
                            with self._cv:
                                self._size = prev
                            size = prev
                    if new_sink is None:
                        self._stop_wait(0.5)
                        continue
                    sink = new_sink
                current = (src, size, mirror)
                cam = self._open_camera(src, size)
                if cam is None and not self.stopping():
                    # Sensor did not deliver the requested mode: degrade to the default.
                    print(f"{src} {size[0]}x{size[1]} unavailable; falling back", file=sys.stderr)
                    with self._cv:
                        self._size = (640, 480)
                    self._stop_wait(1.0)
                    continue
                with cam:
                    while not self.stopping() and (src, size, mirror) == self.active():
                        frame = cam.read()
                        if mirror:
                            frame = frame[:, ::-1]
                        sink.send(colorize_depth(frame) if src == "depth" else frame)
            except Exception as exc:
                print(f"{src}: {exc}", file=sys.stderr)
                self._stop_wait(2.0)
        if sink:
            sink.close()
            sink = None
            current = None

    def _stop_wait(self, seconds: float) -> None:
        deadline = time.time() + seconds
        while time.time() < deadline and not self.stopping():
            time.sleep(0.05)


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
        icon = user32.LoadIconW(None, ctypes.cast(ctypes.c_void_p(32512), wt.LPCWSTR))
        wc = WNDCLASSEXW(ctypes.sizeof(WNDCLASSEXW), 0, self._wndproc, 0, 0, hinst,
                         icon, user32.LoadCursorW(None, ctypes.cast(ctypes.c_void_p(32512), wt.LPCWSTR)),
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
        self.nid.hIcon = icon
        self._tip()
        shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(self.nid))

    def _tip(self) -> None:
        src, size, mirror = self.streamer.active()
        text = f"Xtion Virtual Camera\n{src} {size[0]}x{size[1]}" + (" (mirrored)" if mirror else "")
        self.nid.szTip = text
        shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(self.nid))

    def _menu(self) -> None:
        menu = user32.CreatePopupMenu()
        ids = []
        command = 1
        user32.AppendMenuW(menu, MF_STRING | MF_GRAYED, 0, "Xtion Virtual Camera")
        user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
        src, size, mirror = self.streamer.active()
        for source, sizes in (("color", COLOR_SIZES), ("depth", DEPTH_SIZES)):
            for s in sizes:
                text = f"{'RGB' if source == 'color' else 'Depth'}  {s[0]}x{s[1]}"
                flags = MF_STRING | (MF_CHECKED if (src == source and size == s) else 0)
                user32.AppendMenuW(menu, flags, command, text)
                ids.append((command, source, s))
                command += 1
        user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
        user32.AppendMenuW(menu, MF_STRING | (MF_CHECKED if mirror else 0), command, "Mirror")
        mirror_id = command
        command += 1
        user32.AppendMenuW(menu, MF_STRING, command, "Quit")
        quit_id = command

        pt = wt.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        user32.SetForegroundWindow(self.hwnd)
        cmd = user32.TrackPopupMenu(menu, TPM_RIGHTBUTTON | TPM_RETURNCMD, pt.x, pt.y, 0,
                                    self.hwnd, None)
        user32.DestroyMenu(menu)
        for entry in ids:
            if cmd == entry[0]:
                if (src, size) != (entry[1], entry[2]):
                    self.streamer.set(source=entry[1], size=entry[2])
                break
        else:
            if cmd == mirror_id:
                self.streamer.set(mirror=not mirror)
            elif cmd == quit_id:
                user32.PostQuitMessage(0)
        self._tip()

    def _on_message(self, hwnd, msg, wparam, lparam):
        if msg == WM_TRAY and lparam in (WM_RBUTTONUP, WM_LBUTTONUP):
            self._menu()
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def run(self) -> None:
        self.streamer.start()
        print("Running in the taskbar. Click the icon for source, resolution and mirror.")
        msg = wt.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
        self.streamer.stop()
        self._stop_wait_streamer()
        shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self.nid))

    def _stop_wait_streamer(self) -> None:
        deadline = time.time() + 2.0
        while self.streamer._thread.is_alive() and time.time() < deadline:
            time.sleep(0.05)


if __name__ == "__main__":
    Tray().run()
