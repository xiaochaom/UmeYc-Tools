"""Route short and long presses of the GPD Win 5's built-in Menu button."""

import fcntl
import json
import os
from pathlib import Path
import pwd
import re
import signal
import stat
import subprocess
import time


DEVICE = Path('/dev/input/by-id/usb-045e_Game_for_windows-event-joystick')
STATE = Path('/run/umeyc-win5-menu/state')
EVIOCGKEY = (2 << 30) | (96 << 16) | (ord('E') << 8) | 0x18
BTN_MODE = 316
HOLD_NS = 3_000_000_000
BUS = 'org.shadowblip.InputPlumber'
IFACE = 'org.shadowblip.Input.CompositeDevice'
PROFILE = Path('/etc/inputplumber/profiles/win5-short-press-swap.yaml')
PROFILE_NAME = 'UmeYc Tools Win5 Menu'
MENU_RULE = '''  - name: Win5 Menu Screen Keyboard Chord
    source_event:
      gamepad:
        button: Screenshot
    target_events:
      - gamepad:
          button: Guide
      - gamepad:
          button: North
'''
MUTED_RULE = MENU_RULE.split('    target_events:', 1)[0] + '    target_events: []\n'


def bus(*args):
    return subprocess.check_output(
        ['/usr/bin/busctl', '--timeout=1s', '--json=short', *args],
        stderr=subprocess.DEVNULL, text=True, timeout=1.5,
    )


def properties(path, *names):
    return [json.loads(line)['data'] for line in
            bus('get-property', BUS, path, IFACE, *names).splitlines()]


def composite():
    for path in bus('--list', 'tree', BUS).split():
        if re.fullmatch(r'/org/shadowblip/InputPlumber/CompositeDevice\d+', path):
            if properties(path, 'Name') == ['GPD Win5']:
                return path


def take_over(path):
    name, original = properties(path, 'ProfileName', 'ProfilePath')
    if name == PROFILE_NAME and not original:
        return True
    if original != str(PROFILE):
        return False
    profile = PROFILE.read_text()
    original_name = f'name: {name}\n'
    if profile.count(MENU_RULE) != 1 or profile.count(original_name) != 1:
        return False
    muted = profile.replace(MENU_RULE, MUTED_RULE).replace(original_name, f'name: {PROFILE_NAME}\n')
    bus('call', BUS, path, IFACE, 'LoadProfileFromYaml', 's', muted)
    return properties(path, 'ProfileName', 'ProfilePath') == [PROFILE_NAME, '']


def restore(path):
    if path and properties(path, 'ProfileName', 'ProfilePath') == [PROFILE_NAME, '']:
        bus('call', BUS, path, IFACE, 'LoadProfilePath', 's', str(PROFILE))


def enabled(account):
    lease = Path(f'/run/user/{account.pw_uid}/umeyc-win5-menu')
    try:
        fd = os.open(lease, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, 'rb') as source:
            info = os.fstat(source.fileno())
            if info.st_uid == account.pw_uid and stat.S_ISREG(info.st_mode):
                updated = int(source.read(32))
                now = time.clock_gettime_ns(time.CLOCK_BOOTTIME)
                return 0 <= now - updated < 2_000_000_000
    except (OSError, ValueError):
        pass
    return False


def watch(device, account):
    temporary = STATE.with_suffix('.tmp')
    pressed = previous = updated = check_at = 0
    was_down = ready = False
    path = None
    try:
        while True:
            now = time.clock_gettime_ns(time.CLOCK_BOOTTIME)
            if now >= check_at:
                if not enabled(account):
                    break
                if path is None:
                    path = composite()
                if not path or not take_over(path):
                    break
                check_at = now + 1_000_000_000

            mask = fcntl.ioctl(device.fileno(), EVIOCGKEY, bytes(96))
            down = bool(mask[BTN_MODE // 8] & (1 << (BTN_MODE % 8)))
            if now - previous > 1_000_000_000:
                ready = False
                pressed = 0
            if not down:
                if pressed and now - pressed < HOLD_NS and enabled(account):
                    send_keyboard(path)
                ready = True
                pressed = 0
            elif ready and not was_down:
                pressed = now
            if not updated or now - updated >= 250_000_000 or down != was_down:
                temporary.write_text(f'{now} {pressed}\n')
                os.replace(temporary, STATE)
                updated = now
            previous, was_down = now, down
            time.sleep(0.02)
    finally:
        STATE.unlink(missing_ok=True)
        restore(path)


def send_keyboard(path):
    if properties(path, 'ProfileName', 'ProfilePath') == [PROFILE_NAME, '']:
        bus('call', BUS, path, IFACE, 'SendButtonChord', 'as', '2',
            'Gamepad:Button:Guide', 'Gamepad:Button:North')


def main():
    if (Path('/sys/class/dmi/id/sys_vendor').read_text().strip(),
            Path('/sys/class/dmi/id/product_name').read_text().strip()) != ('GPD', 'G1618-05'):
        return
    account = pwd.getpwnam('deck')
    while True:
        try:
            if enabled(account):
                with DEVICE.open('rb', buffering=0) as device:
                    watch(device, account)
            else:
                restore(composite())
        except (OSError, subprocess.SubprocessError):
            pass
        time.sleep(1)


def stop(_signum, _frame):
    raise SystemExit(0)


if __name__ == '__main__':
    signal.signal(signal.SIGTERM, stop)
    main()
