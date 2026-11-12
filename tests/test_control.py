"""Script control API: real HTTP server + client against a fake tray (no hardware)."""
import io
import unittest
import urllib.error
import urllib.request
from contextlib import redirect_stdout

from xtion_webcam import control, tray


class FakeTray:
    def __init__(self):
        self.streamers = [tray.Streamer(0, b"usb#1", "A1"), tray.Streamer(1, b"usb#2", "B2")]
        self.saves = 0

    def _save(self):
        self.saves += 1


class ControlTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tray = FakeTray()
        cls.server = control.serve(tray.ControlApi(cls.tray), port=0)
        cls.port = cls.server.server_address[1]
        control._LOCAL_HOSTS.add(f"127.0.0.1:{cls.port}")

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def test_list_and_get(self):
        cams = control.cameras(port=self.port)
        self.assertEqual([c["camera"] for c in cams], [1, 2])
        self.assertEqual(cams[0]["serial"], "A1")
        self.assertIn("1280x960", cams[0]["modes"]["color"])
        self.assertEqual(control.get(2, port=self.port)["serial"], "B2")

    def test_set_applies_and_persists(self):
        saves = self.tray.saves
        cam = control.set(1, port=self.port, size=(1280, 960), mirror=True, auto_exposure=False)
        self.assertEqual((cam["size"], cam["mirror"], cam["auto_exposure"]), ([1280, 960], True, False))
        st = self.tray.streamers[0]
        self.assertEqual(st.active(), ("color", (1280, 960), True))
        self.assertFalse(st.controls[tray.ONI_STREAM_PROPERTY_AUTO_EXPOSURE])
        self.assertEqual(self.tray.saves, saves + 1)

    def test_source_switch_picks_a_valid_size(self):
        control.set(2, port=self.port, source="color", size="1280x960")  # no depth mode at this size
        cam = control.set(2, port=self.port, source="depth")
        self.assertEqual((cam["source"], cam["size"]), ("depth", [640, 480]))
        cam = control.set(2, port=self.port, source="color", size="1280x1024")
        self.assertEqual(cam["size"], [1280, 1024])

    def test_invalid_changes_are_rejected_with_a_reason(self):
        for changes, words in (({"size": (1280, 720)}, "not a color mode"),
                               ({"source": "thermal"}, "source must be"),
                               ({"mirror": "yes"}, "true or false"),
                               ({"brightness": 3}, "unknown setting")):
            with self.subTest(changes=changes), self.assertRaises(ValueError) as ctx:
                control.set(1, port=self.port, **changes)
            self.assertIn(words, str(ctx.exception))
        with self.assertRaises(ValueError):
            control.set(9, port=self.port, mirror=True)  # no camera 9

    def test_browser_style_requests_are_refused(self):
        url = f"http://127.0.0.1:{self.port}/cameras/1"
        form = urllib.request.Request(url, data=b'{"mirror": true}', method="POST",
                                      headers={"Content-Type": "text/plain"})
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(form, timeout=5)
        self.assertEqual(ctx.exception.code, 415)
        rebound = urllib.request.Request(url, headers={"Host": "evil.example"})
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(rebound, timeout=5)
        self.assertEqual(ctx.exception.code, 403)

    def test_command_line(self):
        out = io.StringIO()
        with redirect_stdout(out), mock_port(self.port):
            self.assertEqual(control.main(["set", "2", "source=ir", "size=320x240", "mirror=off"]), 0)
            self.assertEqual(control.main(["list"]), 0)
        self.assertIn("camera 2: IR 320x240", out.getvalue())

    def test_not_running_is_a_clear_error(self):
        with self.assertRaises(ConnectionError):
            control.cameras(port=1)


class mock_port:
    """Point the module-level default port (used by main()) at the test server."""

    def __init__(self, port):
        self.port = port

    def __enter__(self):
        self.saved = control.PORT
        for fn in (control.cameras, control.get, control.set, control._call):
            fn.__defaults__ = tuple(self.port if d == self.saved else d for d in fn.__defaults__)

    def __exit__(self, *exc):
        for fn in (control.cameras, control.get, control.set, control._call):
            fn.__defaults__ = tuple(self.saved if d == self.port else d for d in fn.__defaults__)


if __name__ == "__main__":
    unittest.main()
