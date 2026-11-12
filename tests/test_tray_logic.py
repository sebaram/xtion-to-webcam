"""Hot-plug matching and per-camera settings, without hardware or windows."""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from xtion_webcam import settings, tray


class FakeTray:
    """Just the state Tray._rescan/_add_camera/_save touch."""
    _rescan = tray.Tray._rescan
    _save = tray.Tray._save

    def __init__(self, saved=None):
        self.streamers, self.saved, self.added = [], saved or {}, []

    def _add_camera(self, serial, uri):
        st = tray.Streamer(len(self.streamers), uri, serial)
        st.apply(self.saved.get(serial, {}))
        self.streamers.append(st)
        self.added.append(serial)


class RescanTest(unittest.TestCase):
    def rescan(self, t, units):
        with mock.patch.object(tray, "list_devices", return_value=units):
            t._rescan()

    def test_first_unit_adopts_waiting_camera_and_its_settings(self):
        t = FakeTray({"A1": {"source": "depth", "size": [320, 240], "mirror": True}})
        t._add_camera(None, None)  # tray started with nothing plugged in
        self.rescan(t, [("A1", b"usb#1")])
        st = t.streamers[0]
        self.assertEqual((st.serial, st.uri), ("A1", b"usb#1"))
        self.assertEqual(st.active(), ("depth", (320, 240), True))
        self.assertEqual(len(t.streamers), 1)

    def test_replug_on_another_port_keeps_camera_number(self):
        t = FakeTray()
        t._add_camera("A1", b"usb#1")
        t._add_camera("B2", b"usb#2")
        self.rescan(t, [("A1", b"usb#7"), ("B2", b"usb#2")])
        self.assertEqual([st.uri for st in t.streamers], [b"usb#7", b"usb#2"])
        self.assertEqual(len(t.streamers), 2)

    def test_new_unit_gets_next_camera_up_to_the_limit(self):
        t = FakeTray()
        t._add_camera("A1", b"usb#1")
        units = [("A1", b"usb#1")] + [(f"S{i}", f"usb#{i}".encode()) for i in range(2, 9)]
        self.rescan(t, units)
        self.assertEqual(len(t.streamers), tray.MAX_CAMERAS)
        self.assertEqual(t.added[1:], ["S2", "S3", "S4"])


class LaserWarningTest(unittest.TestCase):
    def test_warns_only_when_another_laser_hits_a_depth_user(self):
        cams = [tray.Streamer(i) for i in range(3)]
        feeders = [tray.DepthFeeder(st, cams) for st in cams]
        self.assertEqual(tray.laser_warnings(cams, feeders), [])
        feeders[0].active = True                      # cam 1 serves depth alone
        self.assertEqual(tray.laser_warnings(cams, feeders), [])
        cams[1].set(source="ir", size=(640, 480))     # cam 2 IR: its laser is on
        self.assertEqual(tray.laser_warnings(cams, feeders), ["! cam 2 laser lowers cam 1 depth"])
        cams[1].idle = True                           # no app uses cam 2: sensor off
        self.assertEqual(tray.laser_warnings(cams, feeders), [])
        feeders[2].active = True                      # cams 1 and 3 both serve depth
        self.assertEqual(sorted(tray.laser_warnings(cams, feeders)),
                         ["! cam 1 laser lowers cam 3 depth", "! cam 3 laser lowers cam 1 depth"])


class StarvingTest(unittest.TestCase):
    def test_wanted_video_without_frames_is_starving_after_grace(self):
        st = tray.Streamer(0)
        st.wanted_since, st.last_frame = 100.0, 0.0
        self.assertFalse(st.starving(101.0))   # just opened: still starting up
        self.assertTrue(st.starving(103.0))    # wanted 3 s, no frame
        st.last_frame = 102.0
        self.assertFalse(st.starving(103.0))   # frames flowing
        st.idle, st.last_frame = True, 0.0
        self.assertFalse(st.starving(200.0))   # nobody wants it


class ControllerWarningTest(unittest.TestCase):
    def test_flags_only_units_sharing_a_controller(self):
        cams = [tray.Streamer(0, b"a", "A"), tray.Streamer(1, b"b", "B"),
                tray.Streamer(2, b"c", "C"), tray.Streamer(3)]  # cam 4: not plugged in
        ctrl = {b"a": "PCI\\X", b"b": "PCI\\Y", b"c": "PCI\\X"}.get
        self.assertEqual(tray.controller_warnings(cams, ctrl),
                         ["! cam 1+3 share 1 USB controller: depth limited"])
        self.assertEqual(tray.controller_warnings(cams[:2], ctrl), [])


class SettingsTest(unittest.TestCase):
    def test_round_trip_and_invalid_values_ignored(self):
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(settings, "PATH", Path(d) / "settings.json"):
            st = tray.Streamer(0, b"usb#1", "A1")
            st.set(source="ir", size=(640, 480), mirror=True,
                   control=(tray.ONI_STREAM_PROPERTY_AUTO_EXPOSURE, False))
            t = FakeTray()
            t.streamers = [st]
            t._save()
            restored = tray.Streamer(0, b"usb#1", "A1")
            restored.apply(settings.load()["A1"])
            self.assertEqual(restored.settings(), st.settings())

            bad = tray.Streamer(0)
            bad.apply({"source": "color", "size": [1280, 720], "mirror": "yes"})  # 720p not a sensor mode
            self.assertEqual(bad.active(), ("color", (640, 480), False))


if __name__ == "__main__":
    unittest.main()
