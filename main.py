"""User-scoped SteamOS MangoApp temperature and power presets."""

import asyncio
import hashlib
import os
from pathlib import Path
import pwd
import subprocess
import tempfile

SERVICE = 'gamescope-mangoapp.service'
DROPIN = '[Service]\nEnvironment=MANGOHUD_PRESETSFILE=%h/.config/UmeYc-Tools/presets.conf\n'
HEADER = '# Managed by UmeYc-Tools\n'
LYRIC_READER = 'file="$XDG_RUNTIME_DIR/umeyc-music-line"; if [ -f "$file" ] && IFS= read -r line < "$file"; then printf "%s" "$line"; fi'
# MangoApp runs this fixed command in its existing shell. Resolve hwmon by name
# on each sample because the kernel may renumber sensors after sleep.
def temperature_reader(sensor):
    return " ".join(f"""
for d in /sys/class/hwmon/hwmon*; do
    read -r n < "$d/name" && [ "$n" = {sensor} ] || continue;
    read -r v < "$d/temp1_input" && [ "$v" -gt 0 ] || continue;
    printf '%s°C' "$(( (v + 500) / 1000 ))";
    break;
done
""".split())

CPU_READER = temperature_reader('k10temp')
GPU_READER = temperature_reader('amdgpu')

# AMD gpu_metrics v3.0 stores APU and GFX power in mW at offsets 120 and
# 124. Read one snapshot. Match MangoApp's max(0, APU - GFX) calculation.
POWER_READER = " ".join("""
umeyc_gfx=--;
for f in /sys/class/drm/card[0-9]*/device/gpu_metrics; do
    [ -r "$f" ] || continue;
    set -- $(od -An -v -tu4 -N128 "$f");
    [ -n "${32}" ] && [ "$(( $1 >> 16 ))" -eq 3 ] || continue;
    [ "${31}" -lt 4294967295 ] && [ "${32}" -lt 4294967295 ] || continue;
    gfx=$(( (${32} + 50) / 100 ));
    umeyc_gfx="$((gfx / 10)).$((gfx % 10))W";
    w=$(( (${31} - ${32} + 50) / 100 ));
    [ "$w" -ge 0 ] || w=0;
    printf '%d.%dW' "$((w / 10))" "$((w % 10))";
    break;
done
""".split())

# MangoApp runs exec items in order in one shell. Reuse this sample for the bar.
GPU_POWER_READER = 'printf "%s" "${umeyc_gfx:---}"'

# Each exec is one MangoApp item. Group the three readings so only the
# category boundaries receive horizontal separators. The shell persists
# between samples, so CPU load can use deltas without a sleep or a new process.
CPU_LOAD = ' '.join('''
load=--;
if read -r tag user nice system idle wait irq softirq steal rest < /proc/stat && [ "$tag" = cpu ]; then
    total=$((user + nice + system + idle + wait + irq + softirq + steal));
    busy=$((total - idle - wait));
    delta=$((total - ${umeyc_total:-$total}));
    used=$((busy - ${umeyc_busy:-$busy}));
    if [ "$delta" -gt 0 ] && [ "$used" -ge 0 ] && [ "$used" -le "$delta" ]; then
        load="$(((used * 100 + delta / 2) / delta))%";
    fi;
    umeyc_total=$total; umeyc_busy=$busy;
fi
'''.split())
GPU_LOAD = ' '.join('''
load=--;
for path in /sys/class/drm/card[0-9]*/device/gpu_busy_percent; do
    [ -r "$path" ] && read -r percent < "$path" || continue;
    [ "$percent" -ge 0 ] && [ "$percent" -le 100 ] || continue;
    load="$percent%"; break;
done
'''.split())


def bar_reader(label, usage, temperature, power):
    return f'''{usage}; printf '{label} %s ' "$load"; {temperature}; printf ' '; {power}'''


CPU_BAR = bar_reader('CPU', CPU_LOAD, CPU_READER, POWER_READER)
GPU_BAR = bar_reader('GPU', GPU_LOAD, GPU_READER, GPU_POWER_READER)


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

# Estimate system draw only when the battery is the sole power source.
SYS_READER = " ".join("""
sys=--; ac=0;
for d in /sys/class/power_supply/*; do
    [ -r "$d/online" ] || continue;
    read -r online < "$d/online" && [ "$online" = 0 ] || ac=1;
done;
if [ "$ac" = 0 ]; then
    for d in /sys/class/power_supply/*; do
        read -r kind < "$d/type" && [ "$kind" = Battery ] || continue;
        if [ -r "$d/scope" ]; then read -r scope < "$d/scope" && [ "$scope" = Device ] && continue; fi;
        read -r state < "$d/status" && [ "$state" = Discharging ] || continue;
        [ -r "$d/power_now" ] && read -r v < "$d/power_now" && [ "$v" -gt 0 ] || continue;
        w=$(( (v + 50000) / 100000 ));
        sys="$((w / 10)).$((w % 10))W";
        break;
    done;
fi;
printf '%s' "$sys"
""".split())


FONT_ASSET = Path(__file__).resolve().parent / 'assets/Lyrics26.otf'
FONT_SHA256 = '532a95d0b54285c6ddc919449e9ec361df363e712247c5096c0d4b41914c42e3'
WIN5_FONT_SHA256 = '898ee777dabc1e028f903ba8ecb845825a4918dd10ec1cd969580e2cb5c9e904'


def lyric_font(directory=None):
    try:
        if directory is None:
            directory = Path(pwd.getpwuid(os.getuid()).pw_dir) / '.config/UmeYc-Tools'
        target = directory / 'Lyrics26.otf'
        if directory.is_symlink() or target.is_symlink():
            return None
        if target.is_file() and target.stat().st_size <= 10 * 1024 * 1024:
            digest = hashlib.sha256(target.read_bytes()).hexdigest()
            if digest in (WIN5_FONT_SHA256, FONT_SHA256):
                return target
        data = FONT_ASSET.read_bytes()
        if hashlib.sha256(data).hexdigest() != FONT_SHA256:
            return None
        write_file(target, data)
        return target
    except (OSError, KeyError):
        return None


def with_lyrics(presets, directory=None):
    font = lyric_font(directory)
    if not font:
        return presets
    typography = f'font_file={font}\nfont_glyph_ranges=chinese\nfps_sampling_period=200\n'
    first = (f'[preset 1]\nhorizontal=1\nlegacy_layout=0\nfont_size_secondary=24\n'
             f'{typography}table_columns=3\nfps=1\nframetime=0\nhud_no_margin=1\n'
             f'exec={LYRIC_READER}\n\n')
    prefix, second = presets.split('[preset 2]\n', 1)
    bar, details = second.split('[preset 3]', 1)
    if 'umeyc-music-line' in bar:
        return presets
    return (prefix + first + '[preset 2]\n' + typography + bar.rstrip() +
            f'\nexec={LYRIC_READER}\n\n[preset 3]' + details)


def make_presets(directory=None):
    # Native CPU watts are attached to cpu_stats, ahead of the custom sensor.
    cpu = 'cpu_stats=1\ncpu_temp=0\ncpu_power=0\nexec=' + CPU_READER + '\nexec=' + POWER_READER
    # A custom_text label starts a new row in the detailed layouts. Keep its
    # right-aligned reading in the next cell to avoid clipping the label.
    power = [('TDP', TDP_READER), ('SYS', SYS_READER)]
    bar = '\n'.join(f'exec=printf "{label} "; {reader}' for label, reader in power)
    rows = '\n'.join(f'custom_text={label}\nexec={reader}' for label, reader in power)
    sections = [
        f'''[preset 2]
horizontal=1
hud_compact=1
legacy_layout=0
font_size_secondary=24
table_columns=20
fps=1
frame_timing=1
frametime=0
exec={CPU_BAR}
exec={GPU_BAR}
ram=1
vram=1
{bar}
battery=1
hud_no_margin=1
battery_watt=0
battery_time=1''',
    ]
    for level in (3, 4):
        cores = 'core_load=1\n' if level == 4 else ''
        details = 'network=1\nrefresh_rate=1\nframe_timing_detailed=1\ndebug=1' if level == 4 else 'debug=0'
        sections.append(f'''[preset {level}]
legacy_layout=0
font_size_secondary=24
gpu_stats=1
gpu_temp=1
gpu_power=1
gpu_mem_clock=1
gpu_core_clock=1
{cpu}
cpu_mhz=1
{cores}ram=1
vram=1
{rows}
battery=1
hdr=1
fps=1
frame_timing=1
{details}''')
    return with_lyrics(HEADER + '\n\n'.join(sections) + '\n', directory)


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
        self.dropin = config / 'systemd/user' / (SERVICE + '.d') / '75-umeyc-temperatures.conf'
        self.hwmon = hwmon

    def status(self):
        try:
            enabled = self.dropin.exists() and self.dropin.read_text() == DROPIN
            return {'enabled': enabled, 'sensors': read_sensors(self.hwmon)}
        except OSError:
            return {'enabled': None, 'error': '无法读取监控层配置'}

    def reload(self):
        systemctl('daemon-reload')
        if systemctl('show', '-p', 'ActiveState', '--value', SERVICE) in ('active', 'activating', 'reloading'):
            systemctl('restart', SERVICE)
            systemctl('is-active', SERVICE)

    def change(self, enabled):
        if type(enabled) is not bool:
            return {**self.status(), 'error': '无效的开关状态'}
        if enabled and None in read_sensors(self.hwmon).values():
            return {**self.status(), 'error': '需要可用的 k10temp 和 amdgpu 温度传感器'}
        desired = {self.presets: make_presets(self.presets.parent).encode() if enabled else None,
                   self.dropin: DROPIN.encode() if enabled else None}
        old = {}
        try:
            for path in desired:
                if path.is_symlink():
                    return {**self.status(), 'error': '插件配置路径已有符号链接'}
                old[path] = path.read_bytes() if path.exists() else None
            if (old[self.dropin] not in (None, DROPIN.encode()) or
                    (old[self.presets] is not None and not old[self.presets].startswith(HEADER.encode()))):
                return {**self.status(), 'error': '同名配置已被其他程序使用'}
            if not enabled:
                desired = {self.dropin: None, self.presets: None}
            if desired == old:
                return self.status()
            if systemctl('show', '-p', 'LoadState', '--value', SERVICE) == 'not-found' and enabled:
                return {**self.status(), 'error': '找不到 SteamOS MangoApp 服务'}
        except (OSError, subprocess.SubprocessError):
            return {**self.status(), 'error': '无法读取 MangoApp 用户服务或预设'}
        changed = []
        try:
            for path, data in desired.items():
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


class Plugin:
    def __init__(self):
        self._overlay = OverlaySettings()
        self._lock = asyncio.Lock()

    async def get_temperature_overlay(self):
        async with self._lock:
            return await asyncio.to_thread(self._overlay.status)

    async def _main(self):
        # Refresh an enabled preset after a Decky plugin upgrade.
        if (await self.get_temperature_overlay()).get('enabled'):
            await self.set_temperature_overlay(True)
        else:
            async with self._lock:
                await asyncio.to_thread(lyric_font, self._overlay.presets.parent)

    async def set_temperature_overlay(self, enabled):
        async with self._lock:
            return await asyncio.to_thread(self._overlay.change, enabled)

    async def _uninstall(self):
        await self.set_temperature_overlay(False)
