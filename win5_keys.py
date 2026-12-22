"""GPD Win 5: fixed-path snapshots and post-restore checks, run with system Python -I."""

import datetime
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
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
UNITS = ('win5-short-press-swap.service', 'umeyc-win5-menu.service')
FILES = (MAP, PROFILE, LOADER, Path('/etc/umeyc-win5-menu/win5-menu-reader.py'),
         *(Path('/etc/systemd/system') / unit for unit in UNITS))
VENDOR = tuple(Path('/usr/share/inputplumber') / name for name in (
    'devices/50-gpd_win5.yaml', 'capability_maps/gpd_menu.yaml', 'capability_maps/gpd_type4.yaml'))
STATE = Path('/run/umeyc-win5-menu/state')
SHORTCUT = Path('/home/deck/.config/UmeYc-Tools/game-shortcut.json')
BUTTONS = ('off', 'win5_menu', 'a', 'b', 'x', 'y', 'lb', 'rb', 'view', 'menu', 'l3', 'r3')
MENU_PROFILE = 'UmeYc Tools Win5 Menu'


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


def encode(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True).encode()


def read_backup():
    trusted(SNAPSHOT)
    record = json.loads(SNAPSHOT.read_bytes())
    data = record['data']
    require(record['id'] == digest(encode(data)), '备份校验失败')
    require(set(data['files']) == set(map(str, FILES)) and data['button'] in BUTTONS,
            '备份内容不完整')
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
    button = data['button']
    if button != 'off':
        key = {'win5_menu': '实体 Menu', 'menu': 'Start/Menu'}.get(button, button.upper())
        rows.append([key + ' 长按 3 秒', '重载 Steam 界面'])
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
        require(path.read_bytes() == data['files'][str(path)].encode(), f'文件与备份不符：{path.name}')
    require(LOADER.stat().st_mode & 0o100, '开机脚本不可执行')


def check_services():
    for unit in ('inputplumber.service', *UNITS, 'plugin_loader.service'):
        require(run('/usr/bin/systemctl', 'is-active', unit) == 'active', f'{unit} 未运行')
    for unit in UNITS:
        require(run('/usr/bin/systemctl', 'is-enabled', unit) == 'enabled', f'{unit} 未启用')


def check_profile(data):
    live = yaml.safe_load(run('/usr/bin/inputplumber', 'device', device_id(), 'profile', 'dump'))
    require(isinstance(live, dict), '无法读取实时映射')
    require(live == expected_profile(data), f'实时映射与备份不符，当前：{live.get("name")}')


def check_shortcut(data):
    button = json.loads(SHORTCUT.read_bytes())['button'] if SHORTCUT.exists() else 'off'
    require(button == data['button'], '重载快捷键与备份不符')
    if button == 'win5_menu':
        updated, _ = map(int, STATE.read_text().split())
        require(0 <= time.clock_gettime_ns(time.CLOCK_BOOTTIME) - updated < 1_000_000_000,
                'Menu 读取服务没有新数据')


def verify(data):
    checks = []
    for name, check in [('文件及系统定义', lambda: check_files(data)), ('服务与开机启动', check_services),
                        ('实时映射', lambda: check_profile(data)), ('快捷键与 Menu 接管', lambda: check_shortcut(data))]:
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
        files[str(path)] = path.read_bytes().decode()
    menu_map = yaml.safe_load(VENDOR[1].read_bytes())
    menu, = [action(rule['target_event']) for rule in menu_map['mapping']
             if any(event.get('evdev', {}).get('event_code') == 'BTN_MODE' for event in rule['source_events'])]
    data = {'files': files, 'vendor': vendor(), 'button': button, 'menu': menu,
            'created': datetime.datetime.now().astimezone().isoformat(timespec='seconds'),
            'version': run('/usr/bin/pacman', '-Q', 'inputplumber')}
    details(data)
    check_files(data)
    check_services()
    check_profile(data)
    if SNAPSHOT.exists():
        atomic(STORE / 'previous.json', SNAPSHOT.read_bytes())
    atomic(SNAPSHOT, encode({'data': data, 'id': digest(encode(data))}))
    saved = read_backup()
    require(saved['data'] == data, '备份回读失败')
    return saved['id']


def restore(record, identifier):
    require(record['id'] == identifier, '备份已经变化，请刷新后重试')
    data = record['data']
    require(data['vendor'] == vendor(), '系统手柄定义变化，未恢复')
    device_id()
    expected_profile(data)
    before = {}
    for path in FILES:
        trusted(path)
        before[str(path)] = path.read_bytes().decode() if path.exists() else None
    atomic(STORE / 'before-restore.json', encode(before), 0o600)
    for path in FILES:
        atomic(path, data['files'][str(path)].encode(), 0o755 if path == LOADER else 0o644)
    run('/usr/bin/systemctl', 'daemon-reload')
    run('/usr/bin/systemctl', 'enable', *UNITS)
    run('/usr/bin/systemctl', 'reset-failed', *UNITS)
    run('/usr/bin/systemctl', 'restart', 'inputplumber.service', *UNITS)
    check_files(data)
    check_services()


def main(command):
    require(Path('/sys/class/dmi/id/product_name').read_text().strip() == 'G1618-05' and
            Path('/sys/class/dmi/id/sys_vendor').read_text().strip() == 'GPD' and
            'ID=steamos' in Path('/etc/os-release').read_text().splitlines(), '仅支持 SteamOS 的 GPD Win 5')
    require(command in ('backup', 'restore', 'status'), '未知操作')
    if command == 'status':
        can_backup = all(path.is_file() for path in FILES)
        if not SNAPSHOT.exists():
            return {'available': False, 'can_backup': can_backup}
        record = read_backup()
        data = record['data']
        return {'available': True, 'can_backup': can_backup, 'id': record['id'], 'created': data['created'], 'version': data['version'],
                'button': data['button'], 'rows': details(data), 'checks': verify(data)}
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
        else:
            restore(read_backup(), argument)
    return {'written': True}


if __name__ == '__main__':
    try:
        print(json.dumps(main(sys.argv[1]), ensure_ascii=False))
    except Exception as error:
        print(json.dumps({'error': str(error) or '按键操作失败'}, ensure_ascii=False))
        sys.exit(1)
