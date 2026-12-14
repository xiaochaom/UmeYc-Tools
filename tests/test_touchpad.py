from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from main import OpticalTouchpad


class OpticalTouchpadTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.devices = self.root / "bus/usb/devices"
        self.driver = self.root / "bus/usb/drivers/usbhid"
        self.driver.mkdir(parents=True)
        self.probe = self.root / "bus/usb/drivers_probe"
        self.probe.touch()
        self.put(self.root / "class/dmi/id/sys_vendor", "GPD")
        self.put(self.root / "class/dmi/id/product_name", "G1618-05")
        self.add_device("8-2.4", "0603", "1010")
        self.add_device("8-2.5", "045e", "028e")
        self.mouse = self.add_interface("8-2.4:1.0", "00", "02")
        self.sibling = self.add_interface("8-2.4:1.1", "01", "00")
        self.gamepad = self.add_interface("8-2.5:1.0", "00", "00")
        self.controller = OpticalTouchpad(self.root)

    def put(self, path, value):
        path.parent.mkdir(parents=True, exist_ok=True)
        return path.write_text(value, encoding="ascii")

    def add_device(self, name, vendor, product):
        self.put(self.devices / name / "idVendor", vendor)
        self.put(self.devices / name / "idProduct", product)
        self.put(self.devices / name / "authorized", "1")

    def add_interface(self, name, number, protocol):
        interface = self.devices / name
        for attribute, value in {
            "bInterfaceNumber": number, "bInterfaceClass": "03",
            "bInterfaceProtocol": protocol, "authorized": "1",
        }.items():
            self.put(interface / attribute, value)
        (interface / "driver").symlink_to(self.driver)
        return interface

    def simulated_writes(self):
        writes = []
        original_write = Path.write_text

        def write(path, value, **kwargs):
            writes.append((path, value))
            result = original_write(path, value, **kwargs)
            if path == self.mouse / "authorized" and value == "0":
                (self.mouse / "driver").unlink()
            if path == self.probe and value == self.mouse.name:
                (self.mouse / "driver").symlink_to(self.driver)
            return result

        return writes, patch.object(Path, "write_text", write)

    def test_only_optical_mouse_interface_is_disabled_and_reprobed(self):
        self.assertEqual(self.controller.status(), {"enabled": True})
        writes, simulation = self.simulated_writes()
        with simulation:
            self.assertEqual(self.controller.set_enabled(False), {"enabled": False})
            self.assertEqual(self.controller.set_enabled(False), {"enabled": False})
            self.assertEqual(self.controller.set_enabled(True), {"enabled": True})
            self.assertEqual(self.controller.set_enabled(True), {"enabled": True})
        self.assertEqual(writes, [
            (self.mouse / "authorized", "0"),
            (self.mouse / "authorized", "1"),
            (self.probe, self.mouse.name),
        ])
        for unaffected in (self.sibling, self.gamepad, self.devices / "8-2.4"):
            self.assertEqual((unaffected / "authorized").read_text(), "1")

    def test_authorized_but_unbound_interface_can_be_retried(self):
        (self.mouse / "driver").unlink()
        writes, simulation = self.simulated_writes()
        with simulation:
            self.assertEqual(self.controller.set_enabled(True), {"enabled": True})
        self.assertEqual(writes, [(self.probe, self.mouse.name)])

    def test_failed_probe_does_not_report_success(self):
        (self.mouse / "driver").unlink()
        status = self.controller.set_enabled(True)
        self.assertIs(status["enabled"], False)
        self.assertIn("error", status)

    def test_wrong_model_ambiguous_device_and_invalid_boolean_never_write(self):
        self.assert_no_write("false", expected=True)
        self.put(self.root / "class/dmi/id/product_name", "Jupiter")
        self.assert_no_write(False)
        self.put(self.root / "class/dmi/id/product_name", "G1618-05")
        self.add_device("8-2.6", "0603", "1010")
        self.assert_no_write(False)

    def test_wrong_protocol_or_driver_never_write(self):
        self.put(self.mouse / "bInterfaceProtocol", "01")
        self.assert_no_write(False)
        self.put(self.mouse / "bInterfaceProtocol", "02")
        (self.mouse / "driver").unlink()
        (self.mouse / "driver").symlink_to(self.driver.with_name("another-driver"))
        self.assert_no_write(False)

    def assert_no_write(self, requested, expected=None):
        with patch.object(Path, "write_text") as write:
            status = self.controller.set_enabled(requested)
        write.assert_not_called()
        self.assertIs(status["enabled"], expected)
        self.assertIn("error", status)
