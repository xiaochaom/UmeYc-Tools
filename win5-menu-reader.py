"""Route the selected GPD Win 5 hardware shortcut."""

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
BODY_KEYS = {'win5_home': 15, 'win5_keyboard': 111}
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


def selected(account):
    lease = Path(f'/run/user/{account.pw_uid}/umeyc-win5-menu')
    try:
        fd = os.open(lease, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, 'rb') as source:
            info = os.fstat(source.fileno())
            if info.st_uid == account.pw_uid and stat.S_ISREG(info.st_mode):
                fields = source.read(64).split()
                if len(fields) not in (1, 2):
                    return None
                updated = int(fields[0])
                button = fields[1].decode('ascii') if len(fields) == 2 else 'win5_menu'
                now = time.clock_gettime_ns(time.CLOCK_BOOTTIME)
                if 0 <= now - updated < 2_000_000_000 and button in ('win5_menu', *BODY_KEYS):
                    return button
    except (OSError, ValueError):
        pass
    return None


def body_device():
    for node in Path('/sys/class/input').glob('event*'):
        try:
            if ((node / 'device/phys').read_text().strip() == 'isa0060/serio0/input0' and
                    (node / 'device/name').read_text().strip() == 'AT Translated Set 2 keyboard'):
                return Path('/dev/input') / node.name
        except OSError:
            continue
    raise FileNotFoundError('WIN5 internal buttons unavailable')


def watch(device, account, button):
    menu = button == 'win5_menu'
    code = BTN_MODE if menu else BODY_KEYS[button]
    state = STATE if menu else STATE.with_name(button)
    temporary = state.with_suffix('.tmp')
    pressed = previous = updated = check_at = 0
    was_down = ready = False
    path = None
    try:
        while True:
            now = time.clock_gettime_ns(time.CLOCK_BOOTTIME)
            if now >= check_at:
                if selected(account) != button:
                    break
                if menu:
                    if path is None:
                        path = composite()
                    if not path or not take_over(path):
                        break
                check_at = now + 1_000_000_000

            mask = fcntl.ioctl(device.fileno(), EVIOCGKEY, bytes(96))
            down = bool(mask[code // 8] & (1 << (code % 8)))
            if now - previous > 1_000_000_000:
                ready = False
                pressed = 0
            if not down:
                if menu and pressed and now - pressed < HOLD_NS and selected(account) == button:
                    send_keyboard(path)
                ready = True
                pressed = 0
            elif ready and not was_down:
                pressed = now
            if not updated or now - updated >= 250_000_000 or down != was_down:
                temporary.write_text(f'{now} {pressed}\n')
                os.replace(temporary, state)
                updated = now
            previous, was_down = now, down
            time.sleep(0.02)
    finally:
        state.unlink(missing_ok=True)
        if menu:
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
            button = selected(account)
            if button != 'win5_menu':
                restore(composite())
            if button:
                source = DEVICE if button == 'win5_menu' else body_device()
                with source.open('rb', buffering=0) as device:
                    watch(device, account, button)
                continue
        except (OSError, subprocess.SubprocessError):
            pass
        time.sleep(1)


def stop(_signum, _frame):
    raise SystemExit(0)


if __name__ == '__main__':
    signal.signal(signal.SIGTERM, stop)
    main()
