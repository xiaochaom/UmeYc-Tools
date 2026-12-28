"""GPD Win 5: fixed-path snapshots and post-restore checks, run with system Python -I."""

import datetime
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import struct
import subprocess
import sys
import tempfile
import time

import yaml


STORE = Path('/home/.umeyc-win5-keys')
SNAPSHOT = STORE / 'current.json'
MAP = Path('/etc/inputplumber/capability_maps.d/gpd_type4.yaml')
PROFILE = Path('/etc/inputplumber/profiles/win5-short-press-swap.yaml')
LOADER = Path('/etc/inputplumber/load-win5-short-press-swap.sh')
PADDLE = Path('/etc/udev/rules.d/89-win5-paddle-shift.rules')
UNITS = ('win5-short-press-swap.service', 'umeyc-win5-menu.service')
FILES = (MAP, PROFILE, LOADER, Path('/etc/umeyc-win5-menu/win5-menu-reader.py'),
         *(Path('/etc/systemd/system') / unit for unit in UNITS), PADDLE)
VENDOR = tuple(Path('/usr/share/inputplumber') / name for name in (
    'devices/50-gpd_win5.yaml', 'capability_maps/gpd_menu.yaml', 'capability_maps/gpd_type4.yaml'))
STATE = Path('/run/umeyc-win5-menu/state')
SHORTCUT = Path('/home/deck/.config/UmeYc-Tools/game-shortcut.json')
BODY_KEYS = {'win5_home': 'Home', 'win5_keyboard': '键盘图标'}
BUTTONS = ('off', 'win5_menu', *BODY_KEYS, 'a', 'b', 'x', 'y', 'lb', 'rb', 'view', 'menu', 'l3', 'r3')
LEGACY_READER = '58cb4074b1ea08a0dbbfefa46a6e09e94b01bffb6ba1e1e25b66ca9d59511d2e'
MENU_PROFILE = 'UmeYc Tools Win5 Menu'
DEFAULT_PROFILE = Path('/usr/share/inputplumber/profiles/default.yaml')
PRESETS = ('default', 'recommended')
ROOT = Path(__file__).resolve().parent
RESOURCES = ROOT / 'presets/win5'
KNOWN_VENDOR = ('c8b6d6315893009b970a6afd1a08256ca0ada1ee320728438f05c142acad20a7',
                '1fb10436c4ee885c7205f279467e1d00b4045b4279a22025fe628faa27351318',
                '605b7c67c389ce4ac67a2e2be832a6f45cf3f05bdb2a227732dc4432483da857')
RESOURCE_HASHES = {
    '89-win5-paddle-shift.rules': 'fad33ba5dbf46df57d2552dea8c84e5b845685d9473c277348ef6004b64e309f',
    'gpd_type4.yaml': '405f567afe912bac70d898fe217339b1d0492ab8a76b37ddc29f882bbd12490a',
    'win5-short-press-swap.yaml': '4ff64e9816598f98f2057a55d824727390701c820f19784b190d9d6730108c41',
    'load-win5-short-press-swap.sh': '1fa672a8fb8a7bcb70570edfacf9e2ae0eb964994922a853e46b98cc1ff1eb53',
    'win5-menu-reader.py': '8d48f277999d4c5a06458ab6b95f3e3ad012c61f5b3cc35bc9ac910783fa8d99',
    'win5-short-press-swap.service': '4cc578a8b2e02429a3ffda4995f97824151d5d16cd439d841eb190e271ffc18a',
    'umeyc-win5-menu.service': 'a9f48ef4f7d46ce25a09abe24a9d1e6b13f725dc0b810b8b0c3a9fca2cd7f5e6',
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def trusted(path):
    for part in (*reversed(path.parents), path):
        try:
            info = part.lstat()
        except FileNotFoundError:
            return
        kind = stat.S_ISREG if part == path else stat.S_ISDIR
        require(kind(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o022,
                f'拒绝不安全的路径或权限：{part}')


def atomic(path, data, mode=0o644):
    trusted(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o755)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
        try:
            stream.write(data)
            stream.flush()
            os.fchmod(stream.fileno(), mode)
            os.fsync(stream.fileno())
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def vendor():
    return {str(path): digest(path.read_bytes()) for path in VENDOR}


def menu_button():
    menu_map = yaml.safe_load(VENDOR[1].read_bytes())
    menu, = [action(rule['target_event']) for rule in menu_map['mapping']
             if any(event.get('evdev', {}).get('event_code') == 'BTN_MODE' for event in rule['source_events'])]
    return menu


def recommended_files():
    files = {}
    for path in FILES:
        base = ROOT if path.name in ('win5-menu-reader.py', UNITS[1]) else RESOURCES
        content = (base / path.name).read_bytes()
        require(digest(content) == RESOURCE_HASHES[path.name], f'推荐配置校验失败：{path.name}')
        files[str(path)] = content.decode()
    return files


def preset(name):
    require(name in PRESETS, '未知预设')
    if name == 'default':
        files = {str(MAP): VENDOR[2].read_text(), str(PROFILE): DEFAULT_PROFILE.read_text()}
        return {'preset': name, 'files': files, 'button': 'off', 'menu': menu_button(), 'vendor': vendor()}
    return {'preset': name, 'files': recommended_files(), 'button': 'win5_menu', 'menu': 'Screenshot',
            'vendor': dict(zip(map(str, VENDOR), KNOWN_VENDOR))}


def encode(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True).encode()


def read_backup():
    trusted(SNAPSHOT)
    record = json.loads(SNAPSHOT.read_bytes())
    data = record['data']
    require(record['id'] == digest(encode(data)), '备份校验失败')
    paths = set(map(str, FILES))
    require(set(data['files']) in (paths, paths - {str(PADDLE)}) and data['button'] in BUTTONS,
            '备份内容不完整')
    if str(PADDLE) in data['files']:
        validate_paddle(data['files'][str(PADDLE)].encode())
    return record


def action(event):
    return event.get('gamepad', {}).get('button') or event.get('keyboard') or (
        json.dumps(event, ensure_ascii=False) if event else '')


def details(data):
    mapping = yaml.safe_load(data['files'][str(MAP)])
    profile = yaml.safe_load(data['files'][str(PROFILE)])
    require(mapping['id'] == 'gpd4' and profile['kind'] == 'DeviceProfile', '无法识别键位格式')
    routes = {action(rule['source_event']): [action(target) for target in rule['target_events']]
              for rule in profile['mapping']}
    names = {('KeyF13',): 'F13', ('KeyF14',): '左背键', ('KeyF15',): '右背键',
             ('KeyLeftMeta', 'KeyD'): 'Home 短按', ('KeyTab',): 'Home 长按',
             ('KeyLeftMeta', 'KeyLeftCtrl', 'KeyO'): '键盘图标短按', ('KeyDelete',): '键盘图标长按'}
    labels = {'Guide + RightBumper': '截图（Steam + R1）', 'Guide + North': '屏幕键盘（Steam + X）',
              'Guide': 'Steam 菜单', 'QuickAccess': '快捷侧栏', 'Screenshot': '截图',
              'LeftPaddle1': '左背键', 'RightPaddle1': '右背键', '': '无动作'}

    def describe(source):
        result = ' + '.join(routes.get(source, [source]))
        return labels.get(result, result)

    rows = []
    for rule in mapping['mapping']:
        keys = tuple(map(action, rule['source_events']))
        rows.append([names.get(keys, ' + '.join(keys)), describe(action(rule['target_event']))])
    rows.append(['实体 Menu 短按', describe(data['menu'])])
    if str(PADDLE) in data['files']:
        rows.append(['L4 左背键', '过滤额外的左 Shift'])
    button = data['button']
    if button != 'off':
        key = {'win5_menu': '实体 Menu', 'menu': 'Start/Menu', **BODY_KEYS}.get(button, button.upper())
        timing = ' 长按信号持续 3 秒' if button in BODY_KEYS else ' 长按 3 秒'
        rows.append([key + timing, '重载 Steam 界面'])
    return rows


def run(*args):
    result = subprocess.run(args, capture_output=True, text=True, timeout=40,
                            env={'PATH': '/usr/bin:/bin', 'LC_ALL': 'C.UTF-8'})
    require(result.returncode == 0, ' '.join(args) + '：' + (result.stderr or result.stdout or '执行失败').strip()[:240])
    return result.stdout.strip()


def device_id():
    devices = run('/usr/bin/inputplumber', 'devices', 'list')
    matches = re.findall(r'│\s*(\d+)\s*│\s*GPD Win5\s*│', devices)
    require(len(matches) == 1, '未找到唯一的 GPD Win5 复合设备')
    return matches[0]


def expected_profile(data):
    profile = yaml.safe_load(data['files'][str(PROFILE)])
    if data['button'] == 'win5_menu':
        rules = [rule for rule in profile['mapping'] if action(rule['source_event']) == data['menu']]
        require(data['menu'] == 'Screenshot' and len(rules) == 1 and
                list(map(action, rules[0]['target_events'])) == ['Guide', 'North'],
                'Menu 映射与按键读取服务不兼容')
        rules[0]['target_events'] = []
        profile['name'] = MENU_PROFILE
    return profile


def check_files(data):
    require(data['vendor'] == vendor(), '系统手柄定义变化，请先核实兼容性')
    for path in FILES:
        trusted(path)
        if data.get('preset') == 'default':
            require(not path.exists(), f'仍有自定义文件：{path.name}')
        elif path == PADDLE and str(path) not in data['files']:
            continue  # Older personal backups did not manage the paddle rule.
        else:
            require(path.read_bytes() == data['files'][str(path)].encode(), f'文件与目标不符：{path.name}')
    if data.get('preset') != 'default':
        require(LOADER.stat().st_mode & 0o100, '开机脚本不可执行')


def unit_state(unit):
    output = run('/usr/bin/systemctl', 'show', '-p', 'ActiveState,UnitFileState,FragmentPath,DropInPaths', unit)
    props = dict(line.split('=', 1) for line in output.splitlines())
    path = next(path for path in FILES if path.name == unit)
    require(not props.get('DropInPaths') and props.get('FragmentPath', '') in ('', str(path)),
            f'检测到其他服务配置：{unit}')
    require(props['ActiveState'] in ('active', 'inactive', 'failed') and
            props.get('UnitFileState', '') in ('enabled', 'disabled', ''), f'请检查服务状态：{unit}')
    return {'active': props['ActiveState'] == 'active', 'enabled': props.get('UnitFileState') == 'enabled'}


def check_services(default=False):
    for unit in ('inputplumber.service', 'plugin_loader.service'):
        require(run('/usr/bin/systemctl', 'is-active', unit) == 'active', f'{unit} 未运行')
    for unit in UNITS:
        state = unit_state(unit)
        require(state == {'active': not default, 'enabled': not default},
                f'{unit} ' + ('未完全停用' if default else '未运行或未启用'))


def check_profile(data):
    live = yaml.safe_load(run('/usr/bin/inputplumber', 'device', device_id(), 'profile', 'dump'))
    require(isinstance(live, dict), '无法读取实时映射')
    require(live == expected_profile(data), f'实时映射与目标不符，当前：{live.get("name")}')


def check_shortcut(data):
    button = json.loads(SHORTCUT.read_bytes())['button'] if SHORTCUT.exists() else 'off'
    require(button == data['button'], '重载快捷键与目标不符')
    if button == 'win5_menu' or button in BODY_KEYS:
        state = STATE if button == 'win5_menu' else STATE.with_name(button)
        updated, _ = map(int, state.read_text().split())
        require(0 <= time.clock_gettime_ns(time.CLOCK_BOOTTIME) - updated < 1_000_000_000,
                '机身按键服务没有新数据')


def verify(data):
    checks = []
    for name, check in [('文件及系统定义', lambda: check_files(data)),
                        ('服务与开机启动', lambda: check_services(data.get('preset') == 'default')),
                        ('实时映射', lambda: check_profile(data)), ('快捷键与机身按键服务', lambda: check_shortcut(data))]:
        try:
            check()
            checks.append([name, ''])
        except (ValueError, OSError, KeyError, TypeError, subprocess.SubprocessError, yaml.YAMLError) as error:
            checks.append([name, str(error)])
    return checks


def save(button):
    require(button in BUTTONS, '快捷键无效')
    files = {}
    for path in FILES:
        trusted(path)
        if path == PADDLE:
            if not path.exists():
                continue
            validate_paddle(path.read_bytes())
        files[str(path)] = path.read_bytes().decode()
    data = {'files': files, 'vendor': vendor(), 'button': button, 'menu': menu_button(),
            'created': datetime.datetime.now().astimezone().isoformat(timespec='seconds'),
            'version': run('/usr/bin/pacman', '-Q', 'inputplumber')}
    details(data)
    if button in BODY_KEYS:
        check_shortcut(data)
    check_files(data)
    check_services()
    check_profile(data)
    if SNAPSHOT.exists():
        atomic(STORE / 'previous.json', SNAPSHOT.read_bytes())
    atomic(SNAPSHOT, encode({'data': data, 'id': digest(encode(data))}))
    saved = read_backup()
    require(saved['data'] == data, '备份回读失败')
    return saved['id']


def validate_paddle(content):
    require(digest(content) == RESOURCE_HASHES[PADDLE.name], '发现未知的 L4 规则，未修改')


def paddle_device():
    match = {'phys': 'usb-0000:66:00.0-5.3/input0', 'id/vendor': '045e', 'id/product': '002d'}
    devices = [p for p in Path('/sys/class/input').glob('event*')
               if all((p / 'device' / key).is_file() and (p / 'device' / key).read_text().strip() == value
                      for key, value in match.items())]
    require(len(devices) == 1, '未找到唯一的 Win5 内置背键接口')
    return devices[0]


def sync_paddle(enabled):
    # Rule removal alone does not reset the running kernel's HID keymap.
    run('/usr/bin/udevadm', 'control', '--reload-rules')
    device = paddle_device()
    with (Path('/dev/input') / device.name).open('rb', buffering=0) as stream:
        require(os.fstat(stream.fileno()).st_rdev ==
                os.makedev(*map(int, (device / 'dev').read_text().split(':'))), '背键接口已变化')

        def keycode(scan):
            raw = fcntl.ioctl(stream, 0x80084504, struct.pack('II', scan, 0))  # EVIOCGKEYCODE
            return struct.unpack('II', raw)[1]

        scan = 0x700e1
        target = 0 if enabled else 42  # KEY_RESERVED / KEY_LEFTSHIFT
        current = keycode(scan)
        require(current in (0, 42) and keycode(0x70069) == 184, '内置背键扫描码不匹配')
        if current != target:
            fcntl.ioctl(stream, 0x40084504, struct.pack('II', scan, target))  # EVIOCSKEYCODE
        require(keycode(scan) == target and keycode(0x70069) == 184, 'L4 过滤状态校验失败')


def restore(record, identifier):
    require(record['id'] == identifier, '备份已经变化，请刷新后重试')
    data = record['data']
    require(data['vendor'] == vendor(), '系统手柄定义变化，未恢复')
    device_id()
    expected_profile(data)
    before = {}
    paths = [path for path in FILES if str(path) in data['files']]
    for path in paths:
        trusted(path)
        before[str(path)] = path.read_bytes().decode() if path.exists() else None
    if PADDLE in paths and PADDLE.exists():
        validate_paddle(PADDLE.read_bytes())
    atomic(STORE / 'before-restore.json', encode(before), 0o600)
    for path in paths:
        atomic(path, data['files'][str(path)].encode(), 0o755 if path == LOADER else 0o644)
    if PADDLE in paths:
        sync_paddle(True)
    run('/usr/bin/systemctl', 'daemon-reload')
    run('/usr/bin/systemctl', 'enable', *UNITS)
    run('/usr/bin/systemctl', 'reset-failed', *UNITS)
    run('/usr/bin/systemctl', 'restart', 'inputplumber.service', *UNITS)
    check_files(data)
    check_services()


def system_snapshot(button):
    require(button in BUTTONS, '快捷键无效')
    files, modes = {}, {}
    for path in FILES:
        trusted(path)
        if path.exists():
            files[str(path)] = path.read_bytes().decode()
            modes[str(path)] = path.stat().st_mode & 0o777
    return {'files': files, 'modes': modes, 'button': button,
            'units': {unit: unit_state(unit) for unit in UNITS}}


def apply_system(config):
    ctl = '/usr/bin/systemctl'
    for unit in reversed(UNITS):
        state = unit_state(unit)
        if state['active']:
            run(ctl, 'stop', unit)
        if state['enabled']:
            run(ctl, 'disable', unit)
    for path in FILES:
        trusted(path)
        if str(path) in config['files']:
            atomic(path, config['files'][str(path)].encode(), config['modes'][str(path)])
        else:
            path.unlink(missing_ok=True)
    sync_paddle(str(PADDLE) in config['files'])
    run(ctl, 'daemon-reload')
    run(ctl, 'restart', 'inputplumber.service')
    for unit, state in config['units'].items():
        if state['enabled']:
            run(ctl, 'enable', unit)
        if state['active']:
            run(ctl, 'start', unit)


def switch_preset(name, button):
    target = preset(name)
    require(target['vendor'] == vendor(), '系统手柄定义与推荐配置不兼容，未修改')
    expected_profile(target)
    device_id()
    before = system_snapshot(button)
    backup = read_backup()['data']['files'] if SNAPSHOT.exists() else {}
    for file, content in before['files'].items():
        checksum = digest(content.encode())
        legacy = Path(file).name == 'win5-menu-reader.py' and checksum == LEGACY_READER
        require(legacy or checksum == RESOURCE_HASHES[Path(file).name] or backup.get(file) == content,
                f'发现未备份的其他配置，未修改：{Path(file).name}')
    enabled = name == 'recommended'
    config = {'files': target['files'] if enabled else {},
              'modes': {str(path): 0o755 if path == LOADER else 0o644 for path in FILES},
              'units': {unit: {'active': enabled, 'enabled': enabled} for unit in UNITS}}
    atomic(STORE / 'before-preset.json', encode(before), 0o600)
    try:
        apply_system(config)
        check_files(target)
        check_services(not enabled)
        for attempt in range(10):
            try:
                check_profile({**target, 'button': button if enabled else 'off'})
                break
            except (ValueError, subprocess.SubprocessError):
                if attempt == 9:
                    raise
                time.sleep(0.5)
    except Exception as error:
        try:
            apply_system(before)
            require(system_snapshot(button) == before, '回退状态不符')
        except Exception as failure:
            raise ValueError(f'切换失败：{error}；回退失败：{failure}，请检查 before-preset.json') from failure
        raise ValueError(f'切换失败，已回退系统配置：{error}') from error


def status(target=''):
    require(target in ('', 'backup', 'restore', *PRESETS), '未知检查目标')
    record = read_backup() if SNAPSHOT.exists() else None
    present = [path for path in FILES if path.is_file()]
    complete = all(path in present for path in FILES if path != PADDLE)
    state = {'available': bool(record), 'can_backup': complete}
    state['body_keys'] = complete and digest(FILES[3].read_bytes()) == RESOURCE_HASHES['win5-menu-reader.py']
    if record:
        backup = record['data']
        state.update(id=record['id'], created=backup['created'], version=backup['version'], rows=details(backup))
    current = 'custom' if complete else 'incomplete' if present else 'default'
    if len(present) == len(FILES) and all(digest(path.read_bytes()) == RESOURCE_HASHES[path.name] for path in FILES):
        current = 'recommended'
    state['current'] = current
    if target in PRESETS or (not target and current in PRESETS):
        data = preset(target or current)
        state['target'] = data['preset']
        if not target:
            button = json.loads(SHORTCUT.read_bytes())['button'] if SHORTCUT.exists() else 'off'
            if button in BUTTONS and button != data['button']:
                state['custom_shortcut'] = True
                data['button'] = button
    elif record:
        data = backup
        state['target'] = 'backup'
    else:
        return state
    state.update(button=data['button'], checks=verify(data))
    return state


def main(command):
    require(Path('/sys/class/dmi/id/product_name').read_text().strip() == 'G1618-05' and
            Path('/sys/class/dmi/id/sys_vendor').read_text().strip() == 'GPD' and
            'ID=steamos' in Path('/etc/os-release').read_text().splitlines(), '仅支持 SteamOS 的 GPD Win 5')
    require(command in ('backup', 'restore', 'status', *PRESETS), '未知操作')
    if command == 'status':
        return status(sys.argv[2] if len(sys.argv) > 2 else '')
    require(os.geteuid() == 0, '需要本机管理员授权')
    require(len(sys.argv) == 3, '缺少按键操作参数')
    argument = sys.argv[2]
    trusted(SNAPSHOT)
    STORE.mkdir(mode=0o755, exist_ok=True)
    trusted(STORE / 'lock')
    with (STORE / 'lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if command == 'backup':
            return {'written': True, 'id': save(argument)}
        elif command in PRESETS:
            switch_preset(command, argument)
        else:
            restore(read_backup(), argument)
    return {'written': True}


if __name__ == '__main__':
    try:
        print(json.dumps(main(sys.argv[1]), ensure_ascii=False))
    except Exception as error:
        print(json.dumps({'error': str(error) or '按键操作失败'}, ensure_ascii=False))
        sys.exit(1)
