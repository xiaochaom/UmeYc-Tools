"""User-scoped SteamOS MangoApp temperature and power presets."""

import asyncio
import base64
import importlib.util
import json
import logging
import os
from pathlib import Path
import pwd
import subprocess
import tempfile
import time

_shortcut_spec = importlib.util.spec_from_file_location('umeyc_steam_ui_shortcut', Path(__file__).with_name('steam_ui_shortcut.py'))
steam_ui_shortcut = importlib.util.module_from_spec(_shortcut_spec)
_shortcut_spec.loader.exec_module(steam_ui_shortcut)

SERVICE = 'gamescope-mangoapp.service'
DROPIN = '[Service]\nEnvironment=MANGOHUD_PRESETSFILE=%h/.config/UmeYc-Tools/presets.conf\n'
HEADER = '# Managed by UmeYc-Tools\n'
DEFAULT_FONT_SIZE = 24
FONT_SIZES = range(16, 33)
KEY_HELPER = Path(__file__).resolve().with_name('win5_keys.py')
SYSTEM_ENV = {'PATH': '/usr/bin:/bin', 'LC_ALL': 'C.UTF-8'}
PRESET_BUTTONS = {'default': 'off', 'recommended': 'win5_menu'}
KEY_WRITES = ('backup', 'restore', *PRESET_BUTTONS)


def auth_keys():
    private = subprocess.check_output(['/usr/bin/openssl', 'genpkey', '-algorithm', 'RSA',
                                       '-pkeyopt', 'rsa_keygen_bits:2048'], env=SYSTEM_ENV, stderr=subprocess.DEVNULL, timeout=10)
    public = subprocess.check_output(['/usr/bin/openssl', 'pkey', '-pubout', '-outform', 'DER'],
                                     input=private, env=SYSTEM_ENV, stderr=subprocess.DEVNULL, timeout=5)
    return private, base64.b64encode(public).decode('ascii')


def open_authorization(private, sealed):
    if not isinstance(sealed, str) or len(sealed) != 344:
        raise ValueError('授权数据无效，请重新输入')
    try:
        payload = base64.b64decode(sealed, validate=True)
        reader, writer = os.pipe()
        with os.fdopen(reader, 'rb') as source:
            with os.fdopen(writer, 'wb') as target:
                target.write(private)
            password = subprocess.check_output([
                '/usr/bin/openssl', 'pkeyutl', '-decrypt', '-inkey', f'/dev/fd/{reader}',
                '-pkeyopt', 'rsa_padding_mode:oaep', '-pkeyopt', 'rsa_oaep_md:sha256',
                '-pkeyopt', 'rsa_mgf1_md:sha256'], input=payload, pass_fds=(source.fileno(),),
                env=SYSTEM_ENV, stderr=subprocess.DEVNULL, timeout=5)
    except (OSError, ValueError, subprocess.SubprocessError):
        raise ValueError('本次授权无效，请重新输入') from None
    if not password or any(char in password for char in (b'\r', b'\n', b'\0')):
        raise ValueError('请输入有效的本机密码')
    return password


def key_command(action, argument='', authorization=None):
    if action not in ('status', *KEY_WRITES):
        raise ValueError('未知按键操作')
    command = ['/usr/bin/python3', '-I', '-B', str(KEY_HELPER), action]
    data = b''
    if action == 'status':
        if argument:
            command.append(argument)
    else:
        if not authorization:
            raise ValueError('请在插件弹窗中授权本次操作')
        data = open_authorization(*authorization) + b'\n'
        command = ['/usr/bin/sudo', '-k', '-S', '-p', '', '--', *command, argument]
    try:
        result = subprocess.run(command, input=data, capture_output=True, timeout=120,
                                env=SYSTEM_ENV)
    except subprocess.TimeoutExpired:
        raise ValueError('等待按键操作超时，请先重新检查，不要重复执行') from None
    finally:
        data = b''
    if not result.stdout.strip():
        raise ValueError('系统未授权，请检查本机密码和管理员权限'
                         if action != 'status' else '无法读取按键配置，请检查系统 Python 和 PyYAML')
    response = json.loads(result.stdout)
    if result.returncode or response.get('error'):
        raise ValueError(response.get('error') or '按键助手执行失败')
    if action != 'status' and response.get('written') is not True:
        raise ValueError('未确认写入结果，请重新检查')
    return response


def saved_font_size(data):
    if data is None:
        return DEFAULT_FONT_SIZE
    if len(data) == 3 and data.endswith(b'\n') and data[:2].isdigit() and int(data) in FONT_SIZES:
        return int(data)
    return None


# MangoApp runs this fixed command in its existing shell. Resolve hwmon by name
# on each sample because the kernel may renumber sensors after sleep.
def temperature_reader(sensor, unit='°C'):
    return " ".join(f"""
for d in /sys/class/hwmon/hwmon*; do
    read -r n < "$d/name" && [ "$n" = {sensor} ] || continue;
    read -r v < "$d/temp1_input" && [ "$v" -gt 0 ] || continue;
    printf '%s{unit}' "$(( (v + 500) / 1000 ))";
    break;
done
""".split())

CPU_READER = temperature_reader('k10temp')
CPU_COMPACT = temperature_reader('k10temp', '°')

# AMD gpu_metrics v3.0 stores APU and GFX power in mW at offsets 120 and
# 124. Read one snapshot. Match MangoApp's max(0, APU - GFX) calculation.
POWER_READER = " ".join("""
for f in /sys/class/drm/card[0-9]*/device/gpu_metrics; do
    [ -r "$f" ] || continue;
    set -- $(od -An -v -tu4 -N128 "$f");
    [ -n "${32}" ] && [ "$(( $1 >> 16 ))" -eq 3 ] || continue;
    [ "${31}" -lt 4294967295 ] && [ "${32}" -lt 4294967295 ] || continue;
    w=$(( (${31} - ${32} + 50) / 100 ));
    [ "$w" -ge 0 ] || w=0;
    printf '%d.%dW' "$((w / 10))" "$((w % 10))";
    break;
done
""".split())

# The amdgpu PPT sensor reports package power in microwatts. Use the kernel
# attribute directly so adding this field doesn't spawn another od process.
TDP_READER = " ".join("""
tdp=--;
for d in /sys/class/hwmon/hwmon*; do
    [ -r "$d/power1_label" ] || continue;
    read -r n < "$d/name" && [ "$n" = amdgpu ] || continue;
    read -r label < "$d/power1_label" && [ "$label" = PPT ] || continue;
    p="$d/power1_average";
    [ -r "$p" ] || p="$d/power1_input";
    [ -r "$p" ] && read -r v < "$p" && [ "$v" -gt 0 ] || continue;
    w=$(( (v + 50000) / 100000 ));
    tdp="$((w / 10)).$((w % 10))W";
    break;
done;
printf '%s' "$tdp"
""".split())


# Compact MangoApp places native remaining time over FPS. Give it a separate
# item after the native battery and use matching energy/power or charge/current.
TIME_READER = ' '.join("""
for d in /sys/class/power_supply/*; do
    [ -r "$d/type" ] && read -r kind < "$d/type" && [ "$kind" = Battery ] || continue;
    if [ -r "$d/scope" ]; then read -r scope < "$d/scope" && [ "$scope" = Device ] && continue; fi;
    read -r state < "$d/status" && [ "$state" = Discharging ] || continue;
    if [ -r "$d/energy_now" ] && [ -r "$d/power_now" ]; then
        read -r left < "$d/energy_now" && read -r rate < "$d/power_now" || continue;
    elif [ -r "$d/charge_now" ] && [ -r "$d/current_now" ]; then
        read -r left < "$d/charge_now" && read -r rate < "$d/current_now" || continue;
    else
        continue;
    fi;
    [ "$rate" -gt 0 ] && [ "$left" -ge 0 ] || continue;
    minutes=$((left * 60 / rate));
    printf '%02d:%02d' "$((minutes / 60))" "$((minutes % 60))";
    break;
done
""".split())


def make_presets(compact=False, font_size=DEFAULT_FONT_SIZE):
    fonts = f'font_size={font_size}\nfont_size_secondary={font_size}'
    remaining = 'battery_time=0\nexec=' + TIME_READER if compact else 'battery_time=1'
    # Native CPU watts are attached to cpu_stats, ahead of the custom sensor.
    cpu = 'cpu_stats=1\ncpu_temp=0\ncpu_power=0\nexec=' + CPU_READER + '\nexec=' + POWER_READER
    sections = [
        f'''[preset 2]
horizontal=1
hud_compact={int(compact)}
legacy_layout=0
{fonts}
table_columns=20
fps=1
frame_timing=1
frametime=0
cpu_stats=1
cpu_temp=0
cpu_power=1
exec={CPU_COMPACT if compact else CPU_READER}
gpu_stats=1
gpu_temp=1
gpu_power=1
ram=1
vram=1
exec=printf "TDP "; {TDP_READER}
battery=1
battery_watt=1
{remaining}
hud_no_margin=1''',
    ]
    for level in (3, 4):
        cores = 'core_load=1\n' if level == 4 else ''
        details = 'network=1\nrefresh_rate=1\nframe_timing_detailed=1\ndebug=1' if level == 4 else 'debug=0'
        sections.append(f'''[preset {level}]
legacy_layout=0
{fonts}
gpu_stats=1
gpu_temp=1
gpu_power=1
gpu_mem_clock=1
gpu_core_clock=1
{cpu}
cpu_mhz=1
{cores}ram=1
vram=1
custom_text=TDP
exec={TDP_READER}
battery=1
battery_watt=1
hdr=1
fps=1
frame_timing=1
{details}''')
    return HEADER + '\n\n'.join(sections) + '\n'


def read_sensors(hwmon):
    values = {'cpu': None, 'gpu': None}
    for directory in hwmon.glob('hwmon*'):
        try:
            name = (directory / 'name').read_text().strip()
            key = {'k10temp': 'cpu', 'amdgpu': 'gpu'}.get(name)
            if not key or values[key] is not None:
                continue
            value = int((directory / 'temp1_input').read_text())
            if 0 < value < 200000:
                values[key] = round(value / 1000, 1)
        except (OSError, ValueError):
            continue
    return values


def write_file(path, data):
    if data is None:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as file:
        temporary = Path(file.name)
        try:
            file.write(data)
            file.flush()
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def systemctl(*args):
    runtime = f'/run/user/{os.getuid()}'
    env = dict(os.environ, XDG_RUNTIME_DIR=runtime, DBUS_SESSION_BUS_ADDRESS=f'unix:path={runtime}/bus')
    return subprocess.run(['/usr/bin/systemctl', '--user', *args], env=env, timeout=12,
                          check=True, capture_output=True, text=True).stdout.strip()


class OverlaySettings:
    def __init__(self, home=None, hwmon=Path('/sys/class/hwmon')):
        config = (home or Path(pwd.getpwuid(os.getuid()).pw_dir)) / '.config'
        self.presets = config / 'UmeYc-Tools/presets.conf'
        self.layout = self.presets.with_name('level2-layout')
        self.font = self.presets.with_name('font-size')
        self.dropin = config / 'systemd/user' / (SERVICE + '.d') / '75-umeyc-temperatures.conf'
        self.hwmon = hwmon

    def status(self):
        try:
            enabled = self.dropin.exists() and self.dropin.read_text() == DROPIN
            compact = self.layout.exists() and self.layout.read_bytes() == b'compact\n'
            data = self.font.read_bytes() if not self.font.is_symlink() and self.font.exists() else None
            return {'enabled': enabled, 'compact': compact, 'font_size': saved_font_size(data) or DEFAULT_FONT_SIZE,
                    'sensors': read_sensors(self.hwmon)}
        except OSError:
            return {'enabled': None, 'error': '无法读取监控层配置'}

    def reload(self):
        systemctl('daemon-reload')
        if systemctl('show', '-p', 'ActiveState', '--value', SERVICE) in ('active', 'activating', 'reloading'):
            systemctl('restart', SERVICE)
            systemctl('is-active', SERVICE)

    def change(self, enabled, compact=None, font_size=None):
        if type(enabled) is not bool or (compact is not None and type(compact) is not bool):
            return {**self.status(), 'error': '无效的开关状态'}
        if font_size is not None and (type(font_size) is not int or font_size not in FONT_SIZES):
            return {**self.status(), 'error': '字号需为 16–32 px 的整数'}
        if enabled and None in read_sensors(self.hwmon).values():
            return {**self.status(), 'error': '需要可用的 k10temp 和 amdgpu 温度传感器'}
        desired = {self.presets: None, self.dropin: None}
        if enabled:
            desired[self.layout] = None
            desired[self.font] = None
        old = {}
        try:
            for path in desired:
                if path.is_symlink():
                    return {**self.status(), 'error': '插件配置路径已有符号链接'}
                old[path] = path.read_bytes() if path.exists() else None
            if (old[self.dropin] not in (None, DROPIN.encode()) or
                    (old[self.presets] is not None and not old[self.presets].startswith(HEADER.encode()))):
                return {**self.status(), 'error': '同名配置已被其他程序使用'}
            if enabled:
                if old[self.layout] not in (None, b'compact\n'):
                    return {**self.status(), 'error': '布局配置文件已被其他程序使用'}
                if compact is None:
                    compact = old[self.layout] is not None
                previous_size = saved_font_size(old[self.font])
                if previous_size is None:
                    return {**self.status(), 'error': '字号配置文件已被其他程序使用'}
                if font_size is None:
                    font_size = previous_size
                desired[self.layout] = b'compact\n' if compact else None
                if font_size != DEFAULT_FONT_SIZE:
                    desired[self.font] = f'{font_size}\n'.encode()
                desired[self.presets] = make_presets(compact, font_size).encode()
                desired[self.dropin] = DROPIN.encode()
            if desired == old:
                return self.status()
            if systemctl('show', '-p', 'LoadState', '--value', SERVICE) == 'not-found' and enabled:
                return {**self.status(), 'error': '找不到 SteamOS MangoApp 服务'}
        except (OSError, subprocess.SubprocessError):
            return {**self.status(), 'error': '无法读取 MangoApp 用户服务或预设'}
        changed = []
        try:
            for path, data in desired.items():
                if old[path] == data:
                    continue
                write_file(path, data)
                changed.append(path)
            self.reload()
        except (OSError, subprocess.SubprocessError):
            try:
                for path in reversed(changed):
                    write_file(path, old[path])
                self.reload()
            except (OSError, subprocess.SubprocessError):
                return {**self.status(), 'error': 'MangoApp 恢复失败，请检查用户服务'}
            return {**self.status(), 'error': '应用失败，已恢复原配置'}
        return self.status()


def remove_legacy_guard(config, runtime):
    service = 'umeyc-steam-guard.service'
    unit = config / 'systemd/user' / service
    directory = config / 'UmeYc-Tools'
    try:
        for name in ('backend', 'heartbeat'):
            (runtime / 'umeyc-guard' / name).unlink(missing_ok=True)
        (directory / 'guard.json').unlink(missing_ok=True)
        if not unit.is_symlink() and unit.is_file() and unit.read_bytes().startswith(HEADER.encode()):
            systemctl('disable', '--now', service)
            unit.unlink()
            systemctl('daemon-reload')
        for name in ('steam_guard.py', 'guard-events.json', 'guard-paused'):
            (directory / name).unlink(missing_ok=True)
        (runtime / 'umeyc-guard/status').unlink(missing_ok=True)
    except (OSError, subprocess.SubprocessError):
        logging.getLogger(__name__).exception('Could not remove the old Steam UI guard')


class Plugin:
    def __init__(self):
        self._overlay = OverlaySettings()
        self._lock = asyncio.Lock()
        self._config = Path(pwd.getpwuid(os.getuid()).pw_dir) / '.config'
        self._runtime = Path(f'/run/user/{os.getuid()}')
        self._shortcut_file = self._config / 'UmeYc-Tools/game-shortcut.json'
        self._shortcut = steam_ui_shortcut.SteamUIShortcut(os.getuid(), steam_ui_shortcut.boot_time)
        self._shortcut_lock = asyncio.Lock()
        self._keys_lock = asyncio.Lock()
        self._key_auth = None
        self._shortcut_task = None
        self._win5_lease = self._runtime / 'umeyc-win5-menu'
        self._win5_lease_at = 0

    def _refresh_win5_lease(self):
        now = time.clock_gettime_ns(time.CLOCK_BOOTTIME)
        if now < self._win5_lease_at:
            return
        try:
            button = self._shortcut.button
            lease = str(now) if button == 'win5_menu' else f'{now} {button}'
            write_file(self._win5_lease, lease.encode())
        except OSError:
            return
        self._win5_lease_at = now + 500_000_000

    async def _watch_steam_ui_shortcut(self):
        while True:
            async with self._shortcut_lock:
                if self._shortcut.button in steam_ui_shortcut.WIN5_STATES:
                    self._refresh_win5_lease()
                await asyncio.to_thread(self._shortcut.poll)
            await asyncio.sleep(0.1)

    def _apply_steam_ui_shortcut(self, button):
        if button == self._shortcut.button:
            return
        if self._shortcut.button in steam_ui_shortcut.WIN5_STATES:
            try:
                self._win5_lease.unlink(missing_ok=True)
            except OSError:
                pass
            self._win5_lease_at = 0
        self._shortcut.set_button(button)
        if button == 'off':
            if self._shortcut_task:
                self._shortcut_task.cancel()
                self._shortcut_task = None
        elif self._shortcut_task is None:
            self._shortcut_task = asyncio.create_task(self._watch_steam_ui_shortcut())

    async def register_steam_ui(self, step):
        if type(step) is not int or not 0 <= step <= 3:
            return False
        async with self._shortcut_lock:
            try:
                snapshot = await asyncio.to_thread(steam_ui_shortcut.worker_snapshot, os.getuid())
            except (OSError, UnicodeError):
                snapshot = {}
            return self._shortcut.registration.record(step, snapshot, steam_ui_shortcut.boot_time())

    async def get_steam_ui_shortcut(self):
        async with self._shortcut_lock:
            return {'button': self._shortcut.button, **self._shortcut.status()}

    async def prepare_win5_keys(self, action, identifier):
        if action not in KEY_WRITES or not isinstance(identifier, str) or len(identifier) > 64:
            return {'error': '无效的按键操作'}
        async with self._keys_lock:
            try:
                private, public = await asyncio.to_thread(auth_keys)
            except (OSError, subprocess.SubprocessError):
                return {'error': '无法初始化本机授权，请检查 OpenSSL'}
            loop = asyncio.get_running_loop()
            if self._key_auth:
                self._key_auth[3].cancel()
            timer = loop.call_later(30, setattr, self, '_key_auth', None)
            self._key_auth = (action, identifier, private, timer)
            return {'publicKey': public}

    async def win5_keys(self, action='status', identifier='', sealed=''):
        if action == 'status':
            try:
                if (Path('/sys/class/dmi/id/product_name').read_text().strip() != 'G1618-05' or
                        Path('/sys/class/dmi/id/sys_vendor').read_text().strip() != 'GPD' or
                        'ID=steamos' not in Path('/etc/os-release').read_text().splitlines()):
                    return {'supported': False}
            except OSError:
                return {'supported': False}
        async with self._keys_lock:
            restore_error = ''
            try:
                if action not in ('status', *KEY_WRITES):
                    raise ValueError('未知操作')
                if action != 'status':
                    pending, self._key_auth = self._key_auth, None
                    if pending:
                        pending[3].cancel()
                    if not pending or pending[:2] != (action, identifier) or not sealed:
                        raise ValueError('授权已失效，请重新输入')
                    authorization = (pending[2], sealed)
                if action == 'backup':
                    before = await asyncio.to_thread(key_command, 'status')
                    if not before.get('can_backup'):
                        raise ValueError('缺少 WIN5 自定义按键配置，不能创建备份。已有备份可直接恢复。')
                    written = await asyncio.to_thread(key_command, action, self._shortcut.button, authorization)
                restoring = action == 'restore' or action in PRESET_BUTTONS
                if restoring:
                    if action == 'restore':
                        previous = await asyncio.to_thread(key_command, 'status', 'restore')
                        if not identifier or identifier != previous.get('id'):
                            raise ValueError('备份已经变化，请刷新后重试')
                        argument, button = identifier, previous['button']
                    else:
                        argument, button = self._shortcut.button, PRESET_BUTTONS[action]
                    try:
                        await asyncio.to_thread(key_command, action, argument, authorization)
                        saved = await self._set_shortcut(button)
                        restore_error = saved.get('error', '')
                    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
                        restore_error = str(error) or '按键助手执行失败'
                for attempt in range(10 if restoring and not restore_error else 1):
                    if attempt:
                        await asyncio.sleep(0.6)
                    if action == 'status' or restore_error:
                        state = await asyncio.to_thread(key_command, 'status')
                    else:
                        state = await asyncio.to_thread(key_command, 'status', action)
                    if restore_error:
                        state.update(verified=False, error=f'恢复中断，已重新检查：{restore_error}')
                        return state
                    if action in PRESET_BUTTONS and (state.get('target') != action or state.get('button') != button):
                        raise ValueError('复查目标与预设不一致，请重新检查')
                    if action == 'restore' and state.get('id') != identifier:
                        raise ValueError('复查时备份已更换，无法确认恢复结果')
                    if action == 'backup' and (not written.get('id') or state.get('id') != written['id']):
                        raise ValueError('新备份回读校验失败，请重新检查')
                    if not state.get('available') and not state.get('target'):
                        if action != 'status':
                            raise ValueError('未能回读备份')
                        return state
                    checks = state.get('checks') or []
                    if len(checks) != 4 or len({name for name, _ in checks}) != 4:
                        raise ValueError('复查结果不完整，请重新检查')
                    if state['button'] != self._shortcut.button:
                        state['checks'].append(['插件快捷键', '当前选择与目标不符'])
                    elif state['button'] != 'off':
                        status = self._shortcut.status()
                        issue = '' if status['registered'] and status['connected'] else '请检查手柄连接和 Steam 界面登记'
                        state['checks'].append(['长按快捷键就绪', issue])
                    state['verified'] = all(error == '' for _, error in state['checks'])
                    if state['verified']:
                        return state
                if restoring:
                    state['error'] = '已写入，但恢复后复查未通过，请查看下方详情'
                return state
            except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
                if restore_error:
                    return {'verified': False, 'error': f'恢复中断：{restore_error}；复查失败：{error}'}
                return {'error': str(error)}

    async def set_steam_ui_shortcut(self, button):
        async with self._keys_lock:
            return await self._set_shortcut(button)

    async def _set_shortcut(self, button):
        async with self._shortcut_lock:
            if not isinstance(button, str) or (button != 'off' and button not in steam_ui_shortcut.BUTTONS):
                return {'button': self._shortcut.button, **self._shortcut.status(), 'error': '无效的手柄按键'}
            try:
                write_file(self._shortcut_file, json.dumps({'button': button}).encode())
            except OSError:
                return {'button': self._shortcut.button, **self._shortcut.status(), 'error': '无法保存手柄快捷键'}
            self._apply_steam_ui_shortcut(button)
            return {'button': self._shortcut.button, **self._shortcut.status()}

    async def get_temperature_overlay(self):
        async with self._lock:
            return await asyncio.to_thread(self._overlay.status)

    async def _main(self):
        await asyncio.to_thread(remove_legacy_guard, self._config, self._runtime)
        async with self._shortcut_lock:
            try:
                config = json.loads(self._shortcut_file.read_bytes())
            except (OSError, ValueError):
                config = None
            button = config.get('button') if isinstance(config, dict) else None
            if isinstance(button, str) and button in steam_ui_shortcut.BUTTONS:
                self._apply_steam_ui_shortcut(button)
        # Refresh an enabled preset after a Decky plugin upgrade.
        if (await self.get_temperature_overlay()).get('enabled'):
            await self.set_temperature_overlay(True)

    async def set_temperature_overlay(self, enabled, compact=None, font_size=None):
        async with self._lock:
            return await asyncio.to_thread(self._overlay.change, enabled, compact, font_size)

    async def _unload(self):
        if self._key_auth:
            self._key_auth[3].cancel()
            self._key_auth = None
        async with self._shortcut_lock:
            self._apply_steam_ui_shortcut('off')

    async def _uninstall(self):
        await self.set_steam_ui_shortcut('off')
        await self.set_temperature_overlay(False)
