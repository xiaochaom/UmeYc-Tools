"""End the focused SteamOS game from a held controller button."""

import os
from pathlib import Path
import re
import signal
import struct
import subprocess
import time


BUTTONS = {
    'a': 304, 'b': 305, 'x': 307, 'y': 308, 'lb': 310, 'rb': 311,
    'view': 314, 'menu': 315, 'l3': 317, 'r3': 318, 'win5_menu': 316,
}
HOLD_SECONDS = 3
KEY_BYTES = 96
INPUT_EVENT = struct.Struct('@llHHi')
FOCUSED_GFX = 'GAMESCOPE_FOCUSED_APP_GFX'
FOCUSED_WINDOW = 'GAMESCOPE_FOCUSED_WINDOW'
FOCUSABLE_WINDOWS = 'GAMESCOPE_FOCUSABLE_WINDOWS'
WIN5_MENU_STATE = Path('/run/umeyc-win5-menu/state')


def win5_menu_press():
    try:
        updated, pressed = map(int, WIN5_MENU_STATE.read_text().split())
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


def focused_window(display):
    # Steam's on-screen keyboard can own input while the game stays in the base layer.
    names = (FOCUSED_GFX, FOCUSED_WINDOW, FOCUSABLE_WINDOWS)
    try:
        result = subprocess.check_output(
            ['/usr/bin/xprop', '-display', display, '-root', *names],
            timeout=0.5, stderr=subprocess.DEVNULL, text=True, env={**os.environ, 'LC_ALL': 'C'},
        )
        values = {name: tuple(map(int, raw.split(', '))) for name, raw in re.findall(
            r'^(GAMESCOPE_\w+)\(CARDINAL\) = (\d+(?:, \d+)*)$', result, re.MULTILINE,
        )}
        app, = values[FOCUSED_GFX]
        window, = values[FOCUSED_WINDOW]
        windows = values[FOCUSABLE_WINDOWS]
    except (OSError, subprocess.SubprocessError, KeyError, ValueError):
        return None
    if app in (0, 769) or not window or len(windows) % 3:
        return None
    pids = {pid for xid, owner, pid in zip(windows[::3], windows[1::3], windows[2::3])
            if xid == window and owner == app and pid > 1}
    if len(pids) == 1:
        return display, app, window, pids.pop()


def game_process(app, pid, uid):
    process = Path('/proc') / str(pid)
    try:
        if uid == 0 or process.stat().st_uid != uid:
            return None
        executable = (process / 'exe').resolve(strict=True).name
        if executable in ('steam', 'steamwebhelper', 'gamescope', 'Xwayland', 'wineserver', 'wineserver64'):
            return None
        fields = (process / 'stat').read_text().rsplit(') ', 1)[1].split()
        env = dict(entry.split(b'=', 1) for entry in (process / 'environ').read_bytes().split(b'\0')
                   if b'=' in entry)
        for key in (b'SteamAppId', b'SteamGameId', b'SteamOverlayGameId'):
            value = env.get(key, b'')
            if not re.fullmatch(rb'-?\d{1,20}', value):
                continue
            game_id = int(value) & 0xffffffffffffffff
            if (game_id == app or (app >= 2**31 and int(value) == app - 2**32)
                    or (key != b'SteamAppId' and game_id & 0xffffffff == 0x02000000
                        and game_id >> 32 == app)):
                return int(fields[19])
    except (OSError, IndexError, ValueError):
        return None


def foreground_game(uid):
    matches = []
    for socket in sorted(Path('/tmp/.X11-unix').glob('X*')):
        if not socket.name[1:].isdigit():
            continue
        target = focused_window(':' + socket.name[1:])
        if target:
            matches.append(target)
    if len(matches) == 1:
        display, app, window, pid = matches[0]
        start = game_process(app, pid, uid)
        if start is not None:
            return display, app, window, pid, start


def end_game(target, uid):
    if not hasattr(os, 'pidfd_open') or not hasattr(signal, 'pidfd_send_signal'):
        return False
    try:
        fd = os.pidfd_open(target[3])
        try:
            if foreground_game(uid) != target:
                return False
            signal.pidfd_send_signal(fd, signal.SIGKILL)
            return True
        finally:
            os.close(fd)
    except OSError:
        return False


class GameShortcut:
    def __init__(self, uid, clock):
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
        connected = self.win5_press is not None if self.button == 'win5_menu' else bool(self.devices)
        return {'connected': connected, 'result': self.result}

    def _trigger(self, target):
        self.hold = None
        self.fired = True
        self.result = ('已结束前台游戏' if target and end_game(target, self.uid)
                       else '未能确认并结束前台游戏')

    def _poll_win5_menu(self, now, reset):
        previous, self.win5_press = self.win5_press, win5_menu_press()
        if self.win5_press != previous or reset:
            self.hold = None
            self.fired = False
            if not reset and previous is not None and self.win5_press:
                self.hold = (None, now, foreground_game(self.uid))
        if self.hold and now - self.hold[1] >= HOLD_SECONDS:
            self._trigger(self.hold[2])

    def poll(self):
        code = BUTTONS.get(self.button)
        if code is None:
            return
        now = self.clock()
        reset = self.last_poll is None or now - self.last_poll > 1
        self.last_poll = now
        if reset:
            self.hold = None
        if self.button == 'win5_menu':
            self._poll_win5_menu(now, reset)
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
                self.hold = (newly_pressed[0], now, foreground_game(self.uid))
            return
        _, started, target = self.hold
        if now - started >= HOLD_SECONDS:
            self._trigger(target)
