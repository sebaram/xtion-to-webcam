"""Taskbar app: switch source, resolution and mirroring, like NVIDIA Broadcast."""
import ctypes
import ctypes.wintypes as wt
import sys
import threading
import time
import winreg
from pathlib import Path

from . import control, mfcam, register, settings
from .mfcam import MAX_CAMERAS, MFVirtualCamera
from .openni import (ONI_STREAM_PROPERTY_AUTO_EXPOSURE, ONI_STREAM_PROPERTY_AUTO_WHITE_BALANCE,
                     XtionCamera, _find_redist, device_uris, list_devices, reboot_firmware,
                     usb_controller)
from .render import to_rgb
from .vcam import DepthSink, VirtualCamera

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
MF_STRING, MF_GRAYED, MF_CHECKED, MF_POPUP, MF_SEPARATOR = 0x0, 0x1, 0x8, 0x10, 0x800
TPM_RIGHTBUTTON, TPM_RETURNCMD = 0x2, 0x100
WM_TIMER = 0x0113
IMAGE_ICON, LR_LOADFROMFILE = 1, 0x10
MB_OK, MB_ICONWARNING, MB_ICONINFO = 0x0, 0x30, 0x40
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
APP_NAME = "Xtion Camera"
ICON = (Path(sys._MEIPASS) if getattr(sys, "frozen", False) else Path(__file__).parent) / "icon.ico"
# Sensor modes that stream steadily over USB 2.0 (measured on a Xtion Pro Live;
# the native 1280x720 mode stalls after a few frames, so it is not offered;
# color 1280x960 is cropped from 1280x1024: the native one is grey).
COLOR_SIZES = [(320, 240), (640, 480), (1280, 960), (1280, 1024)]
DEPTH_SIZES = [(160, 120), (320, 240), (640, 480)]
IR_SIZES = [(320, 240), (640, 480), (1280, 1024)]  # IR replaces color: they can't run together
SIZES = {"color": COLOR_SIZES, "depth": DEPTH_SIZES, "ir": IR_SIZES}
LABEL = {"color": "RGB", "depth": "Depth", "ir": "IR"}
# sustained fps of the high-res modes (measured)
SLOW = {("color", (1280, 960)): 6, ("color", (1280, 1024)): 6, ("ir", (1280, 1024)): 9}
# What an app's choice on the Windows camera runs the sensor at: 720p is
# cropped from 640x480 by the camera source (smooth 30 fps).
SENSOR_FOR = {(1280, 720): (640, 480)}


class Streamer:
    """Capture loop switching source/size/mirror without dropping the frame mapping
    while a consumer still holds it."""

    def __init__(self, index: int = 0, uri: bytes | None = None, serial: str | None = None) -> None:
        self.index = index
        self.uri, self.serial = uri, serial  # the physical unit (None: not plugged in yet)
        self.error = ""
        self.last_frame = 0.0  # time.monotonic() of the last published frame
        # Capture only while an app has the Windows camera open (set when the MF
        # camera is up; the DirectShow fallback cannot tell, so it always runs).
        self.on_demand = False
        self.idle = False
        self.wanted_since = time.monotonic()  # when an app last started wanting video
        self._last_request = None
        self._failures = 0
        self._cv = threading.Condition()
        self._source, self._size, self._mirror = "color", (640, 480), False
        # color controls, applied live (no reopen); off = lock the current value
        self.controls = {ONI_STREAM_PROPERTY_AUTO_EXPOSURE: True,
                         ONI_STREAM_PROPERTY_AUTO_WHITE_BALANCE: True}
        self._stop_flag = False
        self._thread = threading.Thread(target=self._run, daemon=True)

    def starving(self, now: float) -> bool:
        """An app wants video but none has come for a while (e.g. depth took the USB bandwidth)."""
        return not self.idle and now - self.wanted_since > 3.5 and now - self.last_frame > 3.5

    def start(self) -> None:
        self._thread.start()

    def set(self, source=None, size=None, mirror=None, control=None) -> None:
        if control is not None:
            prop, on = control
            self.controls = {**self.controls, prop: on}  # replaced whole: the loop compares dicts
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

    @property
    def device(self):
        """What XtionCamera opens: this unit, or camera N until one is assigned."""
        return self.uri or self.index

    def settings(self) -> dict:
        src, size, mirror = self.active()
        return {"source": src, "size": list(size), "mirror": mirror,
                "auto_exposure": self.controls[ONI_STREAM_PROPERTY_AUTO_EXPOSURE],
                "auto_white_balance": self.controls[ONI_STREAM_PROPERTY_AUTO_WHITE_BALANCE]}

    def apply(self, saved: dict) -> None:
        """Restore settings() output; anything invalid (hand-edited file) is ignored."""
        src, size = saved.get("source"), tuple(saved.get("size") or ())
        if src in SIZES and size in SIZES[src]:
            self.set(source=src, size=size)
        if isinstance(saved.get("mirror"), bool):
            self.set(mirror=saved["mirror"])
        for key, prop in (("auto_exposure", ONI_STREAM_PROPERTY_AUTO_EXPOSURE),
                          ("auto_white_balance", ONI_STREAM_PROPERTY_AUTO_WHITE_BALANCE)):
            if isinstance(saved.get(key), bool):
                self.set(control=(prop, saved[key]))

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
                return VirtualCamera(size[0], size[1], 30, self.index)
            except OSError:
                time.sleep(0.2)  # an app still holds the previous mapping
        return None

    def _open_camera(self, src, size):
        """Settle, open and verify one frame before committing to a camera session."""
        for attempt in range(3):
            if attempt:  # settle only before a retry: a cold start needs no wait
                self._stop_wait(0.3)
            if self.stopping():
                return None
            cam = None
            try:
                cam = XtionCamera(src, size=size, device=self.device)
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
                if self.on_demand and sink.requested_size() is None:
                    # No app has the camera open: leave the sensor off (USB
                    # bandwidth for the other Xtions, CPU) until one does.
                    self.idle = True
                    self._stop_wait(0.1)  # poll fast: apps time out waiting for frames
                    continue
                # (Re)opening takes ~1.5 s (close + open + first frame) and is no
                # sign of starvation: restart the starvation clock.
                self.wanted_since = time.monotonic()
                self.idle = False
                cam = self._open_camera(src, size)
                if cam is None and not self.stopping():
                    # Sensor did not deliver the requested mode: degrade to the default.
                    print(f"{src} {size[0]}x{size[1]} unavailable; falling back", file=sys.stderr)
                    with self._cv:
                        self._size = (640, 480)
                    self._failures += 1
                    if self._failures >= 3:
                        self._recover()
                    self._stop_wait(1.0)
                    continue
                with cam:
                    self.error = ""
                    frames = 0
                    applied = {}
                    unwanted_since = None
                    while not self.stopping() and (src, size, mirror) == self.active():
                        if self.on_demand and sink.requested_size() is None:
                            unwanted_since = unwanted_since or time.monotonic()
                            if time.monotonic() - unwanted_since > 2.0:  # last app closed it
                                break
                        else:
                            unwanted_since = None
                        if src == "color" and applied != self.controls:
                            applied = dict(self.controls)
                            for prop, on in applied.items():
                                try:
                                    cam.set_property(prop, int(on))
                                except RuntimeError as exc:  # a control must never stop the video
                                    print(f"camera {self.index + 1}: {exc}", file=sys.stderr)
                        frame = cam.read()
                        frames += 1
                        if frames == 60:  # streaming steadily: not wedged
                            self._failures = 0
                        if mirror:
                            frame = frame[:, ::-1]
                        sink.send(to_rgb(src, frame),
                                  cam.frame_index, cam.host_time, cam.timestamp)
                        self.last_frame = time.monotonic()  # DepthFeeder's starvation check
                        self._follow_app_request(sink, src)
            except Exception as exc:
                self.error = str(exc)  # shown in the tray tooltip
                print(f"camera {self.index + 1} {src}: {exc}", file=sys.stderr)
                self._failures += 1
                if self._failures >= 3:
                    self._recover()
                self._stop_wait(2.0)
        if sink:
            sink.close()
            sink = None
            current = None

    def _recover(self) -> None:
        """The sensor keeps refusing to start: restart its firmware (no admin)."""
        self._failures = 0
        if self.uri not in device_uris():  # unplugged, or not assigned yet
            return
        self.error = "restarting the Xtion firmware..."
        print(f"camera {self.index + 1}: rebooting firmware", file=sys.stderr)
        try:
            reboot_firmware(self.uri)
        except OSError as exc:
            print(f"camera {self.index + 1}: firmware reboot failed: {exc}", file=sys.stderr)
        self._stop_wait(10.0)  # re-enumeration

    def _follow_app_request(self, sink, src) -> None:
        """An app that picks a size on the Windows camera switches the sensor to
        it, like choosing a resolution on a USB camera."""
        req = sink.requested_size()
        if req == self._last_request:
            return
        self._last_request = req
        req = SENSOR_FOR.get(req, req)
        if req and req in SIZES[src] and req != self.active()[1]:
            self.set(size=req)

    def _stop_wait(self, seconds: float) -> None:
        deadline = time.time() + seconds
        while time.time() < deadline and not self.stopping():
            time.sleep(0.05)


class DepthFeeder:
    """Runs the depth sensor only while an app streams the Windows camera's
    depth stream, registered to (and mirrored like) the color image."""

    BACKOFF_S = 30.0  # after depth starved the video, wait before trying again

    def __init__(self, streamer: Streamer, all_streamers: list) -> None:
        self.streamer = streamer
        self.all_streamers = all_streamers  # the tray's live list (cameras added later count too)
        self.error = ""
        self.active = False  # serving depth right now
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        index = self.streamer.index
        with DepthSink(index) as sink:
            while not self._stop.is_set():
                req = sink.requested_size()
                if req not in DEPTH_SIZES:
                    self.error = ""
                    self._stop.wait(0.5)
                    continue
                try:
                    if self._stream(sink, req):
                        continue
                    # Video has priority: depth starved another camera's color
                    # stream (Xtions sharing one USB 2.0 hub path), so stop it.
                    self.error = "depth off: USB busy, use another USB controller"
                    print(f"camera {index + 1} depth stopped: it starved video an app is using "
                          "(the Xtions share one USB controller); use a port on another controller",
                          file=sys.stderr)
                    self._stop.wait(self.BACKOFF_S)
                except Exception as exc:
                    print(f"camera {index + 1} depth: {exc}", file=sys.stderr)
                    self._stop.wait(2.0)

    def _stream(self, sink, req) -> bool:
        """Serve depth while requested; False if video someone wants is starving.

        Checked continuously over every camera, this one's own included: with
        another Xtion on the same USB controller even this unit's color + depth
        no longer fit, and its color may start after its depth. A color stream
        pauses briefly while depth starts, hence the grace periods."""
        started = time.monotonic()
        with XtionCamera("depth", size=req, device=self.streamer.device) as cam:
            try:
                cam.register_to_color()
            except RuntimeError as exc:  # unaligned depth beats no depth
                print(f"camera {self.streamer.index + 1} depth: {exc}", file=sys.stderr)
            self.active = True
            try:
                while not self._stop.is_set() and sink.requested_size() == req:
                    depth = cam.read()
                    if self.streamer.active()[2]:
                        depth = depth[:, ::-1]
                    sink.send(depth, cam.frame_index, cam.host_time, cam.timestamp)
                    now = time.monotonic()
                    starved = [st for st in self.all_streamers if st.starving(now)]
                    if now - started > 2.5 and starved:
                        print("starving: " + ", ".join(
                            f"cam {st.index + 1} (wanted {now - st.wanted_since:.1f} s, "
                            f"last frame {now - st.last_frame:.1f} s ago)" for st in starved),
                            file=sys.stderr)
                        return False
            finally:
                self.active = False
        return True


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
user32.LoadImageW.restype = wt.HANDLE
user32.LoadImageW.argtypes = (wt.HINSTANCE, wt.LPCWSTR, wt.UINT, ctypes.c_int, ctypes.c_int, wt.UINT)
user32.LoadCursorW.restype = wt.HANDLE
user32.LoadCursorW.argtypes = (wt.HINSTANCE, wt.LPCWSTR)
shell32.Shell_NotifyIconW.argtypes = (wt.DWORD, ctypes.POINTER(NOTIFYICONDATAW))
user32.CreatePopupMenu.restype = wt.HMENU
user32.AppendMenuW.argtypes = (wt.HMENU, wt.UINT, ctypes.c_size_t, wt.LPCWSTR)
user32.TrackPopupMenu.restype = ctypes.c_int
user32.TrackPopupMenu.argtypes = (wt.HMENU, wt.UINT, ctypes.c_int, ctypes.c_int,
                                  ctypes.c_int, wt.HWND, ctypes.c_void_p)
user32.GetMessageW.argtypes = (ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT)


def mf_name(index: int) -> str:
    return "Xtion Camera" + (f" {index + 1}" if index else "")


def laser_warnings(streamers, feeders) -> list[str]:
    """An Xtion's IR projector runs while it serves depth or IR, and its dot
    pattern costs every other Xtion's depth ~12 points of valid pixels (74% ->
    61%, measured with overlapping views). The firmware refuses to switch the
    projector off in IR mode, so warn instead."""
    lasers = [i for i, (st, fd) in enumerate(zip(streamers, feeders))
              if fd.active or (st.active()[0] == "ir" and not st.idle)]
    return [f"! cam {j + 1} laser lowers cam {i + 1} depth"
            for i, fd in enumerate(feeders) if fd.active for j in lasers if j != i]


class ControlApi:
    """What the script control server (control.py) may see and change."""

    def __init__(self, tray) -> None:
        self.tray = tray

    def count(self) -> int:
        return len(self.tray.streamers)

    def describe(self, i: int) -> dict:
        st = self.tray.streamers[i]
        return {"camera": i + 1, "serial": st.serial, **st.settings(),
                "status": st.error or Tray._describe(st),
                "modes": {src: [f"{w}x{h}" for w, h in sizes] for src, sizes in SIZES.items()}}

    def update(self, i: int, changes: dict) -> dict:
        st = self.tray.streamers[i]
        c = control.validate(changes, st.settings(), SIZES)  # ValueError -> HTTP 400
        st.set(source=c.get("source"), size=c.get("size"), mirror=c.get("mirror"))
        for key, prop in (("auto_exposure", ONI_STREAM_PROPERTY_AUTO_EXPOSURE),
                          ("auto_white_balance", ONI_STREAM_PROPERTY_AUTO_WHITE_BALANCE)):
            if key in c:
                st.set(control=(prop, c[key]))
        self.tray._save()  # remembered like a tray-menu change
        return self.describe(i)


def controller_warnings(streamers, controller_of) -> list[str]:
    """Xtions on one USB controller share ~40 MB/s: video on both fits, depth
    next to it does not. Point the user at the fix (another controller's port)."""
    groups = {}
    for i, st in enumerate(streamers):
        ctrl = controller_of(st.uri) if st.uri else None
        if ctrl:
            groups.setdefault(ctrl, []).append(i + 1)
    return [f"! cam {'+'.join(map(str, cams))} share 1 USB controller: depth limited"
            for cams in groups.values() if len(cams) > 1]


def _self_command() -> tuple[str, str]:
    """(program, arguments) that relaunch this app: XtionCamera.exe, or the
    windowless Python running XtionCamera.pyw from a source checkout."""
    if getattr(sys, "frozen", False):
        return sys.executable, ""
    root = Path(__file__).resolve().parent.parent
    return str(Path(sys.executable).with_name("pythonw.exe")), f'"{root / "XtionCamera.pyw"}"'


def _autostart() -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, APP_NAME)
        return True
    except OSError:
        return False


def _set_autostart(on: bool) -> None:
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
        if on:
            program, args = _self_command()
            winreg.SetValueEx(k, APP_NAME, 0, winreg.REG_SZ, f'"{program}" {args}'.strip())
        else:
            try:
                winreg.DeleteValue(k, APP_NAME)
            except FileNotFoundError:
                pass


def _ensure_mf_installed() -> None:
    """First run (or after an update): one UAC prompt to register the Windows
    camera source machine-wide; we relaunch ourselves elevated and wait."""
    if mfcam.is_installed():
        return
    program, args = _self_command()
    shell32.ShellExecuteW(None, "runas", program, f"{args} --install".strip(), None, 0)
    deadline = time.time() + 120  # covers the user reading the UAC prompt
    while time.time() < deadline and not mfcam.is_installed():
        time.sleep(0.5)


def _message(text: str, flags: int = MB_ICONINFO) -> None:
    user32.MessageBoxW(None, text, APP_NAME, MB_OK | flags)


class Tray:
    def __init__(self) -> None:
        try:
            _find_redist()
        except RuntimeError:
            _message("OpenNI2 is not installed, so the Xtion cannot be read.\n\n"
                     "Install OpenNI2 2.2.0.33 x64 (with its driver) from "
                     "https://structure.io/openni, plug in the Xtion and start Xtion Camera again.",
                     MB_ICONWARNING)
        first_run = not mfcam.is_installed()
        _ensure_mf_installed()
        if first_run and not _autostart():
            _set_autostart(True)  # behave like a USB camera: there after sign-in
        self.saved = settings.load()
        self.streamers, self.depth_feeders, self.mf_cams = [], [], []
        self._mf_ok = True
        self._ticks = 0
        for serial, uri in list_devices()[:MAX_CAMERAS]:
            self._add_camera(serial, uri)
        if not self.streamers:  # nothing plugged in yet: one camera that waits for it
            self._add_camera(None, None)
        self._wndproc = WNDPROC(self._on_message)
        hinst = kernel32.GetModuleHandleW(None)
        icon = user32.LoadImageW(None, str(ICON), IMAGE_ICON, 0, 0, LR_LOADFROMFILE) or \
            user32.LoadIconW(None, ctypes.cast(ctypes.c_void_p(32512), wt.LPCWSTR))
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

    def _add_camera(self, serial, uri) -> None:
        """One more Xtion: capture + depth workers, its Windows and DirectShow cameras."""
        st = Streamer(len(self.streamers), uri, serial)
        st.apply(self.saved.get(serial, {}))
        self.streamers.append(st)
        self.depth_feeders.append(DepthFeeder(st, self.streamers))
        if self._mf_ok:
            try:
                self.mf_cams.append(MFVirtualCamera(st.index, mf_name(st.index)))
            except OSError as exc:
                self._mf_ok = False
                print(f"Windows camera '{mf_name(st.index)}' unavailable ({exc}); "
                      "using the DirectShow camera 'Xtion Virtual Camera'.", file=sys.stderr)
        # Windows 11 shows the MF camera to DirectShow apps too (verified with
        # live frames and all modes), so our own DirectShow filter would only be
        # a duplicate entry; it remains the fallback where MF is unavailable.
        if self._mf_ok:
            register.unregister()
        else:
            register.register(len(self.streamers))
        for s in self.streamers:
            s.on_demand = self._mf_ok
        if self._ticks:  # already running: start now (run() starts the first ones)
            st.start()
            self.depth_feeders[-1].start()

    def _rescan(self) -> None:
        """Hot-plug: a new Xtion gets the next camera; a replugged one (any USB
        port) is matched back to its camera by serial number."""
        by_serial = {st.serial: st for st in self.streamers}
        for serial, uri in list_devices():
            st = by_serial.get(serial) or by_serial.get(None)  # None: waiting for a first unit
            if st is not None:
                if st.serial is None:
                    st.serial = serial
                    st.apply(self.saved.get(serial, {}))
                    by_serial[serial] = by_serial.pop(None)
                st.uri = uri
            elif len(self.streamers) < MAX_CAMERAS:
                self._add_camera(serial, uri)
                by_serial[serial] = self.streamers[-1]

    def _controller_of(self, uri):
        """Cached per uri: a replug to another port gives a new uri."""
        cache = self.__dict__.setdefault("_controllers", {})
        if uri not in cache:
            cache[uri] = usb_controller(uri)
        return cache[uri]

    def _save(self) -> None:
        for st in self.streamers:
            if st.serial:
                self.saved[st.serial] = st.settings()
        try:
            settings.save(self.saved)
        except OSError as exc:
            print(f"could not save settings: {exc}", file=sys.stderr)

    @staticmethod
    def _describe(streamer) -> str:
        src, size, mirror = streamer.active()
        return (("idle: " if streamer.idle else "") + f"{LABEL[src]} {size[0]}x{size[1]}"
                + (" mirrored" if mirror else ""))

    def _tip(self) -> None:
        many = len(self.streamers) > 1
        lines = [APP_NAME] + [(f"{i + 1}: " if many else "") + (st.error or self._describe(st))
                              + (f" ({fd.error})" if fd.error else "")
                              for i, (st, fd) in enumerate(zip(self.streamers, self.depth_feeders))]
        lines += laser_warnings(self.streamers, self.depth_feeders)
        lines += controller_warnings(self.streamers, self._controller_of)
        self.nid.szTip = "\n".join(lines)[:127]
        shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(self.nid))

    def _menu(self) -> None:
        menu = user32.CreatePopupMenu()
        actions = {}  # command id -> (streamer, Streamer.set kwargs)
        user32.AppendMenuW(menu, MF_STRING | MF_GRAYED, 0, "Xtion Virtual Camera")
        user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
        for i, st in enumerate(self.streamers):
            # one camera: flat menu; several: a submenu each
            target = menu if len(self.streamers) == 1 else user32.CreatePopupMenu()
            src, size, mirror = st.active()
            for source, sizes in SIZES.items():
                for s in sizes:
                    actions[len(actions) + 1] = (st, {"source": source, "size": s})
                    text = f"{LABEL[source]}  {s[0]}x{s[1]}" + \
                        (f"  ({SLOW[source, s]} fps)" if (source, s) in SLOW else "")
                    flags = MF_STRING | (MF_CHECKED if (src == source and size == s) else 0)
                    user32.AppendMenuW(target, flags, len(actions), text)
            user32.AppendMenuW(target, MF_SEPARATOR, 0, None)
            actions[len(actions) + 1] = (st, {"mirror": not mirror})
            user32.AppendMenuW(target, MF_STRING | (MF_CHECKED if mirror else 0), len(actions), "Mirror")
            for prop, label in ((ONI_STREAM_PROPERTY_AUTO_EXPOSURE, "Auto exposure"),
                                (ONI_STREAM_PROPERTY_AUTO_WHITE_BALANCE, "Auto white balance")):
                on = st.controls[prop]
                actions[len(actions) + 1] = (st, {"control": (prop, not on)})
                flags = MF_STRING | (MF_CHECKED if on else 0) | (MF_GRAYED if src != "color" else 0)
                user32.AppendMenuW(target, flags, len(actions), label)
            if target != menu:
                user32.AppendMenuW(menu, MF_STRING | MF_POPUP, target,
                                   f"Camera {i + 1}: {self._describe(st)}")
        user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
        autostart, autostart_id, quit_id = _autostart(), len(actions) + 1, len(actions) + 2
        user32.AppendMenuW(menu, MF_STRING | (MF_CHECKED if autostart else 0), autostart_id,
                           "Start with Windows")
        user32.AppendMenuW(menu, MF_STRING, quit_id, "Quit")

        pt = wt.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        user32.SetForegroundWindow(self.hwnd)
        cmd = user32.TrackPopupMenu(menu, TPM_RIGHTBUTTON | TPM_RETURNCMD, pt.x, pt.y, 0,
                                    self.hwnd, None)
        user32.DestroyMenu(menu)  # also destroys the submenus
        if cmd == quit_id:
            user32.PostQuitMessage(0)
        elif cmd == autostart_id:
            _set_autostart(not autostart)
        elif cmd in actions:
            streamer, change = actions[cmd]
            streamer.set(**change)
            self._save()
        self._tip()

    def _on_message(self, hwnd, msg, wparam, lparam):
        if msg == WM_TRAY and lparam in (WM_RBUTTONUP, WM_LBUTTONUP):
            self._menu()
            return 0
        if msg == WM_TIMER:
            self._ticks += 1
            if self._ticks % 3 == 0:  # every 6 s
                self._rescan()
            self._tip()  # surfaces "no device" etc. without opening the menu
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def run(self) -> None:
        for worker in self.streamers + self.depth_feeders:
            worker.start()
        user32.SetTimer(self.hwnd, 1, 2000, None)
        try:
            self._control = control.serve(ControlApi(self))
        except OSError as exc:  # port taken (e.g. a second copy): scripts just can't connect
            print(f"script control unavailable on port {control.PORT}: {exc}", file=sys.stderr)
        names = ", ".join(mf_name(i) for i in range(len(self.mf_cams))) or "none"
        print(f"Running in the taskbar with {len(self.streamers)} camera(s); Windows cameras: "
              f"{names}. Click the icon for source, resolution and mirror.")
        msg = wt.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
        for worker in self.streamers + self.depth_feeders:
            worker.stop()
        deadline = time.time() + 2.0
        while any(st._thread.is_alive() for st in self.streamers) and time.time() < deadline:
            time.sleep(0.05)
        for cam in self.mf_cams:
            cam.close()
        shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self.nid))


def main() -> None:
    if "--install" in sys.argv:  # elevated relaunch from _ensure_mf_installed
        try:
            mfcam.install()
        except OSError as exc:
            _message(f"Could not register the Windows camera: {exc}", MB_ICONWARNING)
        return
    # one tray per user: a second launch would fight over the cameras
    kernel32.CreateMutexW(None, False, "Local\\XtionCameraTray")
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        _message("Xtion Camera is already running (see the taskbar notification area).")
        return
    Tray().run()


if __name__ == "__main__":
    main()
