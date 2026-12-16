import struct
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from main import (CPU_BAR, CPU_READER, GPU_BAR, POWER_READER, SYS_READER,
                  TDP_READER, DROPIN, SERVICE, OverlaySettings, make_presets)


class OverlayTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name)
        self.hwmon = self.home / 'hwmon'
        self.overlay = OverlaySettings(self.home, self.hwmon)
        self.sensor('hwmon4', 'k10temp', 53125)
        self.sensor('hwmon7', 'amdgpu', 48500)
        control = patch('main.systemctl', return_value='active')
        self.systemctl = control.start()
        self.addCleanup(control.stop)

    def sensor(self, number, name, value):
        directory = self.hwmon / number
        directory.mkdir(parents=True)
        (directory / 'name').write_text(name + '\n')
        (directory / 'temp1_input').write_text(f'{value}\n')

    def test_live_cpu_reading_after_renumbering(self):
        command = CPU_READER.replace('/sys/class/hwmon', str(self.hwmon))
        self.assertEqual(self.overlay.status()['sensors'], {'cpu': 53.1, 'gpu': 48.5})
        (self.hwmon / 'hwmon4').rename(self.hwmon / 'hwmon9')
        (self.hwmon / 'hwmon9/temp1_input').write_text('56750\n')
        self.assertEqual(subprocess.check_output(['/bin/sh', '-c', command], text=True).strip(), '57°C')

    def test_power_output(self):
        metrics = self.home / 'card0/device/gpu_metrics'
        metrics.parent.mkdir(parents=True)
        command = POWER_READER.replace('/sys/class/drm', str(self.home))
        for version, apu, gpu, expected in [(3, 25025, 12326, '12.7W'), (3, 10, 99, '0.0W'), (2, 11, 12, '')]:
            metrics.write_bytes(struct.pack('<HBB116xII136x', 264, version, 0, apu, gpu))
            self.assertEqual(subprocess.check_output(['/bin/sh', '-c', command], text=True), expected)

    def test_apu_ppt_power(self):
        gpu = self.hwmon / 'hwmon7'
        command = TDP_READER.replace('/sys/class/hwmon', str(self.hwmon))
        (gpu / 'power1_label').write_text('PPT\n')
        (gpu / 'power1_average').write_text('7594000\n')
        (gpu / 'power1_input').write_text('25025000\n')
        self.assertEqual(subprocess.check_output(['/bin/sh', '-c', command], text=True), '7.6W')
        (gpu / 'power1_average').unlink()
        self.assertEqual(subprocess.check_output(['/bin/sh', '-c', command], text=True), '25.0W')
        (gpu / 'power1_input').unlink()
        self.assertEqual(subprocess.check_output(['/bin/sh', '-c', command], text=True), '--')

    def test_bar_shares_one_power_sample_and_clears_stale_gpu_watts(self):
        metrics = self.home / 'card0/device/gpu_metrics'
        metrics.parent.mkdir(parents=True)
        metrics.write_bytes(struct.pack('<HBB116xII136x', 264, 3, 0, 25025, 12326))
        (metrics.parent / 'gpu_busy_percent').write_text('7\n')
        (self.home / 'first').write_text('cpu 10 0 10 80 0 0 0 0 0 0\n')
        (self.home / 'second').write_text('cpu 12 0 11 177 0 0 0 0 0 0\n')
        cpu = CPU_BAR.replace('/sys/class/drm', str(self.home)).replace('/sys/class/hwmon', str(self.hwmon))
        gpu = GPU_BAR.replace('/sys/class/drm', str(self.home)).replace('/sys/class/hwmon', str(self.hwmon))
        first = cpu.replace('/proc/stat', str(self.home / 'first'))
        second = cpu.replace('/proc/stat', str(self.home / 'second'))
        missing = second.replace(str(self.home / 'card'), str(self.home / 'missing/card'))
        script = '\necho\n'.join([first, second, gpu, missing, gpu])
        lines = subprocess.check_output(['/bin/sh', '-c', script], text=True).splitlines()
        self.assertEqual(lines[1:3], ['CPU 3% 53°C 12.7W', 'GPU 7% 49°C 12.3W'])
        self.assertEqual(lines[-1], 'GPU 7% 49°C --')

    def test_system_power_only_during_battery_discharge(self):
        supplies = self.home / 'power_supply'
        battery = supplies / 'BATT'
        battery.mkdir(parents=True)
        (supplies / 'ACAD').mkdir()
        (supplies / 'ACAD/type').write_text('Mains\n')
        (battery / 'type').write_text('Battery\n')
        (battery / 'power_now').write_text('20572000\n')
        command = SYS_READER.replace('/sys/class/power_supply', str(supplies))
        for online, state, expected in [(1, 'Charging', '--'), (1, 'Discharging', '--'),
                                        (0, 'Discharging', '20.6W'), (0, 'Full', '--')]:
            (supplies / 'ACAD/online').write_text(f'{online}\n')
            (battery / 'status').write_text(state + '\n')
            self.assertEqual(subprocess.check_output(['/bin/sh', '-c', command], text=True), expected)

    def test_preset_order_and_temperature_source(self):
        config = make_presets()
        self.assertEqual(config.count('[preset '), 3)
        for level in (2, 3, 4):
            section = config.split(f'[preset {level}]\n')[1].split('[preset ')[0].splitlines()
            self.assertIn('legacy_layout=0', section)
            self.assertIn('font_size_secondary=24', section)
            self.assertEqual('hud_compact=1' in section, level == 2)
            start = section.index('vram=1')
            power = section[start + 1:section.index('battery=1')]
            if level == 2:
                self.assertEqual(section[section.index('frametime=0') + 1:section.index('ram=1')],
                                 ['exec=' + CPU_BAR, 'exec=' + GPU_BAR])
                self.assertEqual(power, ['exec=printf "TDP "; ' + TDP_READER,
                                         'exec=printf "SYS "; ' + SYS_READER])
            else:
                self.assertIn('cpu_temp=0', section)
                self.assertIn('cpu_power=0', section)
                self.assertLess(section.index('exec=' + CPU_READER), section.index('exec=' + POWER_READER))
                self.assertLess(section.index('gpu_temp=1'), section.index('gpu_power=1'))
                self.assertEqual(power, [
                    'custom_text=TDP', 'exec=' + TDP_READER,
                    'custom_text=SYS', 'exec=' + SYS_READER,
                ])
            self.assertEqual('horizontal=1' in section, level == 2)

    def test_toggle_round_trip_preserves_user_files(self):
        original = self.home / '.config/MangoHud/presets.conf'
        other = self.overlay.dropin.parent / 'override.conf'
        for file in [original, other]:
            file.parent.mkdir(parents=True)
            file.write_text('personal settings')
        self.assertTrue(self.overlay.change(True)['enabled'])
        self.assertEqual(self.overlay.dropin.read_text(), DROPIN)
        self.assertEqual(self.overlay.presets.read_text(), make_presets())
        self.systemctl.assert_any_call('restart', SERVICE)
        self.systemctl.reset_mock()
        self.overlay.change(True)
        self.systemctl.assert_not_called()
        self.assertFalse(self.overlay.change(False)['enabled'])
        self.assertFalse(self.overlay.dropin.exists())
        self.assertFalse(self.overlay.presets.exists())
        for file in [original, other]:
            self.assertEqual(file.read_text(), 'personal settings')

    def test_service_failure_restores_files(self):
        with patch.object(self.overlay, 'reload', side_effect=[OSError(), None]) as reload:
            self.assertIn('error', self.overlay.change(True))
            self.assertEqual(reload.call_count, 2)
        self.assertFalse(self.overlay.dropin.exists())
        self.assertFalse(self.overlay.presets.exists())

    def test_missing_sensor_does_not_prevent_disable(self):
        self.overlay.change(True)
        (self.hwmon / 'hwmon4/temp1_input').unlink()
        self.assertFalse(self.overlay.change(False)['enabled'])
        self.assertIn('error', self.overlay.change(True))
        self.assertFalse(self.overlay.dropin.exists())

    def test_conflicting_file_is_preserved(self):
        self.overlay.dropin.parent.mkdir(parents=True)
        self.overlay.dropin.write_text('external settings')
        for state in (True, False):
            self.assertIn('error', self.overlay.change(state))
            self.assertEqual(self.overlay.dropin.read_text(), 'external settings')
        self.systemctl.assert_not_called()
