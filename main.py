"""User-scoped SteamOS MangoApp temperature and power presets."""

import asyncio
import importlib.util
import os
from pathlib import Path
import pwd
import subprocess
import tempfile
import time

_guard_spec = importlib.util.spec_from_file_location('umeyc_guard', Path(__file__).with_name('steam_guard.py'))
guard = importlib.util.module_from_spec(_guard_spec)
_guard_spec.loader.exec_module(guard)

_shortcut_spec = importlib.util.spec_from_file_location('umeyc_game_shortcut', Path(__file__).with_name('game_shortcut.py'))
game_shortcut = importlib.util.module_from_spec(_shortcut_spec)
_shortcut_spec.loader.exec_module(game_shortcut)

SERVICE = 'gamescope-mangoapp.service'
DROPIN = '[Service]\nEnvironment=MANGOHUD_PRESETSFILE=%h/.config/UmeYc-Tools/presets.conf\n'
HEADER = '# Managed by UmeYc-Tools\n'
DEFAULT_FONT_SIZE = 24
FONT_SIZES = range(16, 33)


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


GUARD_SERVICE = 'umeyc-steam-guard.service'
GUARD_UNIT = HEADER + '''[Unit]
Description=UmeYc Steam UI guard
After=graphical-session.target

[Service]
Type=exec
ExecStart=/usr/bin/python3 -I -B %h/.config/UmeYc-Tools/steam_guard.py
Restart=on-failure
RestartSec=10
NoNewPrivileges=yes
UMask=0077

[Install]
WantedBy=default.target
'''


class GuardSettings:
    def __init__(self, home=None, runtime=None):
        config = (home or Path(pwd.getpwuid(os.getuid()).pw_dir)) / '.config'
        self.unit = config / 'systemd/user' / GUARD_SERVICE
        self.directory = config / 'UmeYc-Tools'
        self.settings = self.directory / 'guard.json'
        self.script = self.directory / 'steam_guard.py'
        self.runtime = (runtime or Path(f'/run/user/{os.getuid()}')) / 'umeyc-guard'
        self.history = self.directory / 'guard-events.json'
        self.paused = self.directory / 'guard-paused'

    def config(self):
        value = guard.read_json(self.settings, {})
        # A legacy monitor-only selection did not authorize automatic recovery.
        if 'recover' in value:
            recover = value.pop('recover')
            value['enabled'] = value.get('enabled') is True and recover is True
        return value if guard.valid_config(value) else guard.DEFAULT.copy()

    def startup(self):
        if self.config()['enabled'] or 'recover' in guard.read_json(self.settings, {}):
            self.change({}, startup=True)

    def status(self):
        cfg = self.config()
        status = guard.read_json(self.runtime / 'status', {}) if cfg['enabled'] else {}
        paused = cfg['enabled'] and self.paused.exists()
        active = cfg['enabled'] and 0 <= guard.clock() - status.get('time', -100) < 10
        return {'config': cfg, 'active': active, 'paused': paused,
                'state': status['state'] if active else ('等待服务启动' if cfg['enabled'] else '已关闭'),
                'count': status.get('count', 0) if active else 0,
                'events': guard.read_json(self.history, [])[-10:][::-1]}

    def heartbeat(self, visible):
        if type(visible) is not bool or not self.config()['enabled']:
            return False
        guard.save(self.runtime / 'heartbeat', {'time': guard.clock(), 'visible': visible})
        return True

    def disarm(self):
        for name in ('backend', 'heartbeat'):
            (self.runtime / name).unlink(missing_ok=True)

    def change(self, patch, startup=False):
        old = self.config()
        if not isinstance(patch, dict):
            return {**self.status(), 'error': '设置格式无效'}
        cfg = {**old, **patch}
        if not guard.valid_config(cfg):
            return {**self.status(), 'error': '请检查守护设置范围'}
        try:
            if self.unit.is_symlink() or (self.unit.exists() and not self.unit.read_text().startswith(HEADER)):
                return {**self.status(), 'error': '同名用户服务已被占用'}
            if not cfg['enabled']:
                self.disarm()
                guard.save(self.settings, cfg)
                if self.unit.exists():
                    systemctl('disable', '--now', GUARD_SERVICE)
                    self.unit.unlink()
                    systemctl('daemon-reload')
                self.script.unlink(missing_ok=True)
                (self.runtime / 'status').unlink(missing_ok=True)
                self.paused.unlink(missing_ok=True)
            else:
                if startup or not old['enabled'] or not self.unit.exists():
                    self.disarm()
                    write_file(self.script, Path(guard.__file__).read_bytes())
                    write_file(self.unit, GUARD_UNIT.encode())
                    systemctl('daemon-reload')
                    guard.save(self.settings, cfg)
                    systemctl('enable', GUARD_SERVICE)
                    systemctl('restart', GUARD_SERVICE)
                    systemctl('is-active', GUARD_SERVICE)
                elif cfg != old:
                    guard.save(self.settings, cfg)
                guard.save(self.runtime / 'backend', {'pid': os.getpid()})
            return self.status()
        except (OSError, subprocess.SubprocessError):
            self.disarm()
            if cfg['enabled'] and not old['enabled']:
                guard.save(self.settings, old)
                if self.unit.exists():
                    try:
                        systemctl('disable', '--now', GUARD_SERVICE)
                    except (OSError, subprocess.SubprocessError):
                        pass
            return {**self.status(), 'error': '守护服务配置失败，请检查用户服务后重试'}


class Plugin:
    def __init__(self):
        self._overlay = OverlaySettings()
        self._lock = asyncio.Lock()
        self._guard = GuardSettings()
        self._guard_lock = asyncio.Lock()
        self._shortcut_file = self._guard.directory / 'game-shortcut.json'
        self._shortcut = game_shortcut.GameShortcut(os.getuid(), guard.clock)
        self._shortcut_lock = asyncio.Lock()
        self._shortcut_task = None
        self._win5_lease = Path(f'/run/user/{os.getuid()}/umeyc-win5-menu')
        self._win5_lease_at = 0

    def _refresh_win5_lease(self):
        now = time.clock_gettime_ns(time.CLOCK_BOOTTIME)
        if now < self._win5_lease_at:
            return
        try:
            guard.save(self._win5_lease, now)
        except OSError:
            return
        self._win5_lease_at = now + 500_000_000

    async def _watch_game_shortcut(self):
        while True:
            async with self._shortcut_lock:
                if self._shortcut.button == 'win5_menu':
                    self._refresh_win5_lease()
                await asyncio.to_thread(self._shortcut.poll)
            await asyncio.sleep(0.1)

    def _apply_game_shortcut(self, button):
        if button == self._shortcut.button:
            return
        if self._shortcut.button == 'win5_menu':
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
            self._shortcut_task = asyncio.create_task(self._watch_game_shortcut())

    async def get_game_shortcut(self):
        async with self._shortcut_lock:
            return {'button': self._shortcut.button, **self._shortcut.status()}

    async def set_game_shortcut(self, button):
        async with self._shortcut_lock:
            if not isinstance(button, str) or (button != 'off' and button not in game_shortcut.BUTTONS):
                return {'button': self._shortcut.button, **self._shortcut.status(), 'error': '无效的手柄按键'}
            try:
                guard.save(self._shortcut_file, {'button': button})
            except OSError:
                return {'button': self._shortcut.button, **self._shortcut.status(), 'error': '无法保存手柄快捷键'}
            self._apply_game_shortcut(button)
            return {'button': self._shortcut.button, **self._shortcut.status()}

    async def get_guard(self):
        async with self._guard_lock:
            return await asyncio.to_thread(self._guard.status)

    async def set_guard(self, patch):
        async with self._guard_lock:
            return await asyncio.to_thread(self._guard.change, patch)

    async def guard_heartbeat(self, visible):
        async with self._guard_lock:
            return await asyncio.to_thread(self._guard.heartbeat, visible)

    async def get_temperature_overlay(self):
        async with self._lock:
            return await asyncio.to_thread(self._overlay.status)

    async def _main(self):
        async with self._shortcut_lock:
            button = guard.read_json(self._shortcut_file, {}).get('button')
            if isinstance(button, str) and button in game_shortcut.BUTTONS:
                self._apply_game_shortcut(button)
        async with self._guard_lock:
            await asyncio.to_thread(self._guard.startup)
        # Refresh an enabled preset after a Decky plugin upgrade.
        if (await self.get_temperature_overlay()).get('enabled'):
            await self.set_temperature_overlay(True)

    async def set_temperature_overlay(self, enabled, compact=None, font_size=None):
        async with self._lock:
            return await asyncio.to_thread(self._overlay.change, enabled, compact, font_size)

    async def _unload(self):
        async with self._shortcut_lock:
            self._apply_game_shortcut('off')
        async with self._guard_lock:
            self._guard.disarm()

    async def _uninstall(self):
        await self.set_game_shortcut('off')
        await self.set_guard({'enabled': False})
        await self.set_temperature_overlay(False)
