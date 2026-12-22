"""Reload the Steam UI from a held controller button."""

import os
from pathlib import Path
import signal
import struct
import time


WIN5_STATES = {'win5_menu': 'state', 'win5_home': 'win5_home', 'win5_keyboard': 'win5_keyboard'}
BUTTONS = {
    'a': 304, 'b': 305, 'x': 307, 'y': 308, 'lb': 310, 'rb': 311,
    'view': 314, 'menu': 315, 'l3': 317, 'r3': 318, 'win5_menu': 316,
    'win5_home': 15, 'win5_keyboard': 111,
}
HOLD_SECONDS = 3
KEY_BYTES = 96
INPUT_EVENT = struct.Struct('@llHHi')
WIN5_MENU_STATE = Path('/run/umeyc-win5-menu/state')


def boot_time():
    if hasattr(time, 'CLOCK_BOOTTIME'):
        return time.clock_gettime(time.CLOCK_BOOTTIME)
    return time.monotonic()


def win5_press_state(button):
    try:
        state = WIN5_MENU_STATE.with_name(WIN5_STATES[button])
        updated, pressed = map(int, state.read_text().split())
        now = time.clock_gettime_ns(time.CLOCK_BOOTTIME)
    except (OSError, ValueError):
        return None
    if 0 <= now - updated <= 1_000_000_000 and 0 <= pressed <= updated:
        return pressed


def key_mask(fd, request):
    import fcntl
    return fcntl.ioctl(fd, (2 << 30) | (KEY_BYTES << 16) | (ord('E') << 8) | request,
                       bytes(KEY_BYTES))


def has_key(mask, code):
    return bool(mask[code // 8] & (1 << (code % 8)))


def open_controller(path, code):
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    try:
        keys = key_mask(fd, 0x21)  # EVIOCGBIT(EV_KEY)
        if has_key(keys, BUTTONS['a']) and has_key(keys, BUTTONS['b']) and has_key(keys, code):
            return fd
    except OSError:
        pass
    os.close(fd)


def button_released(fd, code):
    interrupted = False
    while True:
        try:
            events = os.read(fd, INPUT_EVENT.size * 64)
        except BlockingIOError:
            return interrupted
        if not events:
            raise OSError('input device disconnected')
        interrupted |= any(
            (kind, key, value) == (1, code, 0) or (kind, key) == (0, 3)  # SYN_DROPPED
            for _, _, kind, key, value in INPUT_EVENT.iter_unpack(events)
        )


def renderer_target(pid, uid):
    """Steam's Chromium children may retain their parent's zygote argv."""
    process = Path('/proc') / str(pid)
    try:
        if (process / 'comm').read_text().strip() != 'steamwebhelper' or process.stat().st_uid != uid:
            return None
        if (process / 'exe').resolve(strict=True).name != 'steamwebhelper':
            return None
        args = (process / 'cmdline').read_bytes().split(b'\0')
        if not {b'--type=renderer', b'--type=zygote'}.intersection(args):
            return None
        names = set()
        for thread in (process / 'task').iterdir():
            try:
                names.add((thread / 'comm').read_text().strip())
            except FileNotFoundError:
                continue
        if not {'Chrome_ChildIOT', 'Compositor'} <= names or 'VizCompositorTh' in names:
            return None
        fields = (process / 'stat').read_text().rsplit(') ', 1)[1].split()
        return pid, int(fields[19])
    except (OSError, IndexError, ValueError):
        return None


def worker_snapshot(uid):
    snapshot = {}
    for process in Path('/proc').iterdir():
        if not process.name.isdecimal():
            continue
        target = renderer_target(int(process.name), uid)
        if target:
            snapshot[target] = {thread.name for thread in (process / 'task').iterdir()
                                if (thread / 'comm').read_text().strip() == 'DedicatedWorker'}
    return snapshot


class RendererRegistration:
    def __init__(self):
        self.target = None
        self.samples = []
        self.deadline = 0

    def record(self, step, snapshot, now):
        if step == 0:
            self.target = None
            self.samples = []
            self.deadline = now + 10
        if step != len(self.samples) or now > self.deadline or not snapshot:
            self.samples = []
            return False
        if step < 3:
            self.samples.append(snapshot)
            return True
        before, first, second = self.samples
        self.samples = []
        if before != snapshot or before.keys() != first.keys() or before.keys() != second.keys():
            return False
        changed = [key for key in before if before[key] != first[key] or first[key] != second[key]]
        if len(changed) != 1:
            return False
        key = changed[0]
        if not (before[key] < first[key] < second[key] and len(second[key] - before[key]) == 2):
            return False
        self.target = key
        return True


def reload_steam_ui(uid, target):
    if uid == 0 or not hasattr(os, 'pidfd_open') or not hasattr(signal, 'pidfd_send_signal'):
        return False
    try:
        if not target or renderer_target(target[0], uid) != target:
            return False
        fd = os.pidfd_open(target[0])
        try:
            if renderer_target(target[0], uid) != target:
                return False
            signal.pidfd_send_signal(fd, signal.SIGKILL)
            return True
        finally:
            os.close(fd)
    except OSError:
        return False


class SteamUIShortcut:
    def __init__(self, uid, clock):
        self.registration = RendererRegistration()
        self.uid = uid
        self.clock = clock
        self.button = 'off'
        self.devices = {}
        self.hold = None
        self.fired = False
        self.scan_at = 0
        self.last_poll = None
        self.result = ''
        self.win5_press = None

    def set_button(self, button):
        for fd, _ in self.devices.values():
            os.close(fd)
        self.devices.clear()
        self.button = button
        self.hold = self.last_poll = None
        self.fired = False
        self.scan_at = 0
        self.result = ''
        self.win5_press = None

    def status(self):
        connected = self.win5_press is not None if self.button in WIN5_STATES else bool(self.devices)
        return {'connected': connected, 'result': self.result, 'registered': bool(self.registration.target)}

    def _trigger(self):
        self.hold = None
        self.fired = True
        if reload_steam_ui(self.uid, self.registration.target):
            self.registration.target = None
            self.result = '已请求重载 Steam 界面'
        else:
            self.result = '无法安全重载 Steam 界面'

    def _poll_win5(self, now, reset):
        previous, self.win5_press = self.win5_press, win5_press_state(self.button)
        if self.win5_press != previous or reset:
            self.hold = None
            self.fired = False
            if not reset and previous is not None and self.win5_press:
                self.hold = (None, now)
        if self.hold and now - self.hold[1] >= HOLD_SECONDS:
            self._trigger()

    def poll(self):
        code = BUTTONS.get(self.button)
        if code is None:
            return
        now = self.clock()
        reset = self.last_poll is None or now - self.last_poll > 1
        self.last_poll = now
        if reset:
            self.hold = None
        if self.button in WIN5_STATES:
            self._poll_win5(now, reset)
            return
        if now >= self.scan_at:
            self.scan_at = now + 2
            for path in Path('/dev/input').glob('event*'):
                if path in self.devices:
                    continue
                try:
                    fd = open_controller(path, code)
                    if fd is not None:
                        self.devices[path] = (fd, None)
                except OSError:
                    continue

        pressed = []
        newly_pressed = []
        for path, (fd, previous) in list(self.devices.items()):
            try:
                interrupted = button_released(fd, code)
                down = has_key(key_mask(fd, 0x18), code)  # EVIOCGKEY
            except OSError:
                os.close(fd)
                del self.devices[path]
                continue
            self.devices[path] = (fd, down)
            if interrupted and self.hold and self.hold[0] == path:
                self.hold = None
            if down:
                pressed.append(path)
                if previous is False and not reset and not interrupted:
                    newly_pressed.append(path)

        if not pressed:
            self.hold = None
            self.fired = False
            return
        if self.fired:
            return
        if self.hold is None or self.hold[0] not in pressed:
            self.hold = None
            if newly_pressed:
                self.hold = (newly_pressed[0], now)
            return
        _, started = self.hold
        if now - started >= HOLD_SECONDS:
            self._trigger()
