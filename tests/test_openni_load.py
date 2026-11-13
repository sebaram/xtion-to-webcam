"""OpenNI2 is loaded once per process: list_devices() polls for hotplug, and re-adding the
DLL directory on every poll eventually fails with WinError 206 in a long-running tray app."""
import unittest
from pathlib import Path
from unittest import mock

from xtion_webcam import openni


class LoadOnceTest(unittest.TestCase):
    def setUp(self):
        openni._load.cache_clear()

    tearDown = setUp

    def test_load_registers_dll_directory_once(self):
        with mock.patch.object(openni, "_find_redist", return_value=Path(".")), \
             mock.patch.object(openni.C, "CDLL", return_value=mock.MagicMock()), \
             mock.patch.object(openni.os, "add_dll_directory", create=True) as add:
            first = openni._load()
            self.assertIs(openni._load(), first)
            self.assertEqual(add.call_count, 1)
            # held initialized for the process: init/shutdown cycles leak handles in OpenNI
            first.oniInitialize.assert_called_once()

    def test_load_failure_is_not_cached(self):
        with mock.patch.object(openni, "_find_redist", side_effect=RuntimeError("missing")):
            for _ in range(2):
                with self.assertRaises(RuntimeError):
                    openni._load()
        self.assertEqual(openni._load.cache_info().currsize, 0)  # a later OpenNI2 install is picked up


if __name__ == "__main__":
    unittest.main()
