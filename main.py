"""Decky backend for the GPD Win 5 optical touchpad."""

import asyncio
from pathlib import Path
import re


USB_DEVICE = re.compile(r"[0-9]+-[0-9]+(?:\.[0-9]+)*")


class TouchpadUnavailable(Exception):
    pass


class OpticalTouchpad:
    def __init__(self, sysfs=Path("/sys")):
        self.dmi = sysfs / "class/dmi/id"
        self.usb = sysfs / "bus/usb"

    @staticmethod
    def read(path):
        return path.read_text(encoding="ascii").strip()

    def mouse_interface(self):
        try:
            vendor = self.read(self.dmi / "sys_vendor")
            model = self.read(self.dmi / "product_name")
        except FileNotFoundError as error:
            raise TouchpadUnavailable("未能确认设备型号") from error
        if (vendor, model) != ("GPD", "G1618-05"):
            raise TouchpadUnavailable("此开关仅支持 GPD Win 5（G1618-05）")

        devices = self.usb / "devices"
        matching = []
        for device in devices.iterdir():
            if not USB_DEVICE.fullmatch(device.name):
                continue
            try:
                identity = (self.read(device / "idVendor"), self.read(device / "idProduct"))
            except FileNotFoundError:
                continue
            if identity == ("0603", "1010"):
                matching.append(device)
        if len(matching) != 1:
            raise TouchpadUnavailable("未找到唯一的光学触摸板（0603:1010）")

        device = matching[0]
        interfaces = []
        for interface in devices.glob(f"{device.name}:*.*"):
            try:
                signature = tuple(self.read(interface / key) for key in (
                    "bInterfaceNumber", "bInterfaceClass", "bInterfaceProtocol",
                ))
            except FileNotFoundError:
                continue
            if signature == ("00", "03", "02"):
                interfaces.append(interface)
        if len(interfaces) != 1:
            raise TouchpadUnavailable("未找到唯一的光学触摸板鼠标接口")
        return interfaces[0]

    def interface_state(self, interface):
        authorized = self.read(interface / "authorized")
        driver_link = interface / "driver"
        driver = driver_link.resolve().name if driver_link.is_symlink() else None
        if authorized not in {"0", "1"} or driver not in {None, "usbhid"}:
            raise TouchpadUnavailable("鼠标接口的授权状态或驱动不受支持")
        if authorized == "0" and driver is not None:
            raise TouchpadUnavailable("触摸板接口尚未断开驱动，请刷新状态")
        return authorized, driver

    def status(self):
        try:
            authorized, driver = self.interface_state(self.mouse_interface())
            return {"enabled": authorized == "1" and driver == "usbhid"}
        except TouchpadUnavailable as error:
            return {"enabled": None, "error": str(error)}
        except OSError:
            return {"enabled": None, "error": "无法读取光学触摸板状态"}

    def set_enabled(self, enabled):
        if type(enabled) is not bool:
            return {**self.status(), "error": "无效的开关状态"}
        try:
            interface = self.mouse_interface()
            authorized, driver = self.interface_state(interface)
            if enabled:
                if authorized == "0":
                    (interface / "authorized").write_text("1", encoding="ascii")
                if driver is None:
                    (self.usb / "drivers_probe").write_text(interface.name, encoding="ascii")
            elif authorized == "1":
                (interface / "authorized").write_text("0", encoding="ascii")
            status = self.status()
            if status.get("enabled") is not enabled and "error" not in status:
                status["error"] = "未能确认切换成功；请重试开启或重启设备恢复"
            return status
        except TouchpadUnavailable as error:
            return {**self.status(), "error": str(error)}
        except OSError:
            return {**self.status(), "error": "切换失败；请检查 Decky 后端权限，或重试开启"}


class Plugin:
    def __init__(self):
        self._touchpad = OpticalTouchpad()
        self._lock = asyncio.Lock()

    async def get_optical_touchpad(self):
        async with self._lock:
            return await asyncio.to_thread(self._touchpad.status)

    async def set_optical_touchpad(self, enabled):
        async with self._lock:
            return await asyncio.to_thread(self._touchpad.set_enabled, enabled)
