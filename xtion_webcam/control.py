"""Script control of the running Xtion Camera tray app (any language, via HTTP).

The tray serves JSON on http://127.0.0.1:8765 (local programs only):

    GET  /cameras        -> [{"camera": 1, "serial": ..., "source": "color", "size": [640, 480],
                              "mirror": false, "auto_exposure": true, "auto_white_balance": true,
                              "status": "RGB 640x480", "modes": {...}}, ...]
    GET  /cameras/1      -> one camera
    POST /cameras/1      {"size": [1280, 960], "mirror": true, ...}   (any subset)
                         -> the camera after the change; 400 + {"error": ...} if invalid

Changes act like the tray menu: applied within a second, remembered per camera.
POST needs "Content-Type: application/json" (so web pages can't send it).

Python:
    from xtion_webcam import control
    control.cameras()
    control.set(1, size=(1280, 960), source="color", mirror=True, auto_exposure=False)

Command line:
    python -m xtion_webcam.control list
    python -m xtion_webcam.control set 1 size=1280x960 mirror=on auto_exposure=off
"""
import json
import sys
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = 8765
_LOCAL_HOSTS = {f"127.0.0.1:{PORT}", f"localhost:{PORT}", "127.0.0.1", "localhost"}


# ------------------------------------------------------------------ server side

def validate(changes: dict, current: dict, sizes: dict) -> dict:
    """Normalized changes, or ValueError with a message for the caller."""
    if not isinstance(changes, dict):
        raise ValueError("expected a JSON object")
    # (changes.keys(), not set(): this module's set() is the client call below)
    unknown = changes.keys() - {"source", "size", "mirror", "auto_exposure", "auto_white_balance"}
    if unknown:
        raise ValueError(f"unknown setting(s): {', '.join(sorted(unknown))}")
    out = {}
    source = changes.get("source", current["source"])
    if source not in sizes:
        raise ValueError(f"source must be one of {sorted(sizes)}")
    if "source" in changes:
        out["source"] = source
    if "size" in changes:
        size = changes["size"]
        if isinstance(size, str):
            size = size.lower().split("x")
        try:
            size = (int(size[0]), int(size[1]))
        except (TypeError, ValueError, IndexError):
            raise ValueError('size must be [width, height] or "WxH"') from None
        out["size"] = size
    size = out.get("size", tuple(current["size"]))
    if size not in sizes[source]:
        if "source" in out and "size" not in out:
            # switching source only: fall back to its 640x480 mode (or its first)
            out["size"] = (640, 480) if (640, 480) in sizes[source] else sizes[source][0]
        else:
            raise ValueError(f"{size[0]}x{size[1]} is not a {source} mode; "
                             f"choose one of {[f'{w}x{h}' for w, h in sizes[source]]}")
    for key in ("mirror", "auto_exposure", "auto_white_balance"):
        if key in changes:
            if not isinstance(changes[key], bool):
                raise ValueError(f"{key} must be true or false")
            out[key] = changes[key]
    return out


class Handler(BaseHTTPRequestHandler):
    # set by serve(): api.describe(i) -> dict, api.update(i, changes) -> dict, api.count()
    api = None

    def _reply(self, code: int, body) -> None:
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _camera(self):
        parts = self.path.rstrip("/").split("/")
        if parts[1:2] != ["cameras"] or len(parts) > 3:
            return None, False
        if len(parts) == 2:
            return None, True
        try:
            index = int(parts[2]) - 1
        except ValueError:
            return None, False
        return (index if 0 <= index < self.api.count() else -1), True

    def _local(self) -> bool:
        # A web page can make the browser call localhost; the Host header of such
        # a request (DNS rebinding) is the attacker's name, not ours.
        if self.headers.get("Host", "") not in _LOCAL_HOSTS:
            self._reply(403, {"error": "local requests only"})
            return False
        return True

    def do_GET(self):  # noqa: N802 (http.server naming)
        if not self._local():
            return
        index, ok = self._camera()
        if not ok or index == -1:
            return self._reply(404, {"error": "use /cameras or /cameras/<n> (n from 1)"})
        if index is None:
            return self._reply(200, [self.api.describe(i) for i in range(self.api.count())])
        self._reply(200, self.api.describe(index))

    def do_POST(self):  # noqa: N802
        if not self._local():
            return
        if self.headers.get("Content-Type", "").split(";")[0].strip() != "application/json":
            return self._reply(415, {"error": "send Content-Type: application/json"})
        index, ok = self._camera()
        if not ok or index is None or index == -1:
            return self._reply(404, {"error": "POST to /cameras/<n> (n from 1)"})
        try:
            length = int(self.headers.get("Content-Length", 0))
            changes = json.loads(self.rfile.read(min(length, 65536)) or b"{}")
            self._reply(200, self.api.update(index, changes))
        except (ValueError, json.JSONDecodeError) as exc:
            self._reply(400, {"error": str(exc)})

    def log_message(self, *args) -> None:  # quiet: the tray has no console
        pass


def serve(api, port: int = PORT):
    """Start the control server in a daemon thread; returns it (or raises OSError)."""
    handler = type("BoundHandler", (Handler,), {"api": api})
    server = ThreadingHTTPServer(("127.0.0.1", port), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


# ------------------------------------------------------------------ client side

def _call(method: str, path: str, body=None, port: int = PORT):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        raise ValueError(json.loads(exc.read()).get("error", str(exc))) from None
    except urllib.error.URLError:
        raise ConnectionError("Xtion Camera is not running (start XtionCamera.exe)") from None


def cameras(port: int = PORT) -> list:
    """Every camera with its settings, status and available modes."""
    return _call("GET", "/cameras", port=port)


def get(camera: int = 1, port: int = PORT) -> dict:
    return _call("GET", f"/cameras/{camera}", port=port)


def set(camera: int = 1, port: int = PORT, **changes) -> dict:  # noqa: A001 (mirrors the API verb)
    """e.g. set(1, size=(1280, 960), source="depth", mirror=True, auto_exposure=False)."""
    if isinstance(changes.get("size"), tuple):
        changes["size"] = list(changes["size"])
    return _call("POST", f"/cameras/{camera}", changes, port=port)


def _parse(value: str):
    v = value.lower()
    if v in ("on", "true", "yes", "1"):
        return True
    if v in ("off", "false", "no", "0"):
        return False
    return value


def main(argv=None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    try:
        if not args or args[0] == "list":
            for cam in cameras():
                print(f"camera {cam['camera']} ({cam['serial'] or 'not plugged in'}): {cam['status']}, "
                      f"mirror {'on' if cam['mirror'] else 'off'}, "
                      f"auto exposure {'on' if cam['auto_exposure'] else 'off'}, "
                      f"auto white balance {'on' if cam['auto_white_balance'] else 'off'}")
            return 0
        if args[0] == "set" and len(args) >= 3:
            changes = dict(arg.split("=", 1) for arg in args[2:])
            cam = set(int(args[1]), **{k: _parse(v) for k, v in changes.items()})
            print(f"camera {cam['camera']}: {cam['status']}")
            return 0
    except (ValueError, ConnectionError) as exc:
        print(exc, file=sys.stderr)
        return 1
    print(__doc__.split("Command line:")[1].strip(), file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
