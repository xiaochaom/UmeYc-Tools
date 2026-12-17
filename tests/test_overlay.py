import struct
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from main import (CPU_READER, CPU_COMPACT, TIME_READER, POWER_READER,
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
        compact = CPU_COMPACT.replace('/sys/class/hwmon', str(self.hwmon))
        self.assertEqual(subprocess.check_output(['/bin/sh', '-c', compact], text=True), '57°')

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

    def test_bar_remaining_time_only_on_discharge(self):
        battery = self.home / 'supplies/BATT'
        battery.mkdir(parents=True)
        command = TIME_READER.replace('/sys/class/power_supply', str(battery.parent))
        (battery / 'type').write_text('Battery\n')
        (battery / 'energy_now').write_text('69200000\n')
        for state, rate, expected in [('Discharging', 8000000, '08:39'),
                                      ('Discharging', 0, ''), ('Charging', 8000000, '')]:
            (battery / 'status').write_text(state + '\n')
            (battery / 'power_now').write_text(str(rate) + '\n')
            self.assertEqual(subprocess.check_output(['/bin/sh', '-c', command], text=True), expected)
        (battery / 'status').write_text('Discharging\n')
        (battery / 'power_now').unlink()
        (battery / 'charge_now').write_text('1100000\n')
        (battery / 'current_now').write_text('1000000\n')
        self.assertEqual(subprocess.check_output(['/bin/sh', '-c', command], text=True), '01:06')

    def test_preset_order_and_temperature_source(self):
        config = make_presets(compact=True)
        self.assertEqual(config.count('[preset '), 3)
        for level in (2, 3, 4):
            section = config.split(f'[preset {level}]\n')[1].split('[preset ')[0].splitlines()
            self.assertIn('legacy_layout=0', section)
            self.assertIn('font_size=24', section)
            self.assertIn('font_size_secondary=24', section)
            self.assertEqual('hud_compact=1' in section, level == 2)
            self.assertIn('battery_watt=1', section)
            start = section.index('vram=1')
            power = section[start + 1:section.index('battery=1')]
            if level == 2:
                self.assertEqual(section[section.index('frametime=0') + 1:section.index('ram=1')],
                                 ['cpu_stats=1', 'cpu_temp=0', 'cpu_power=1', 'exec=' + CPU_COMPACT,
                                  'gpu_stats=1', 'gpu_temp=1', 'gpu_power=1'])
                self.assertIn('battery_time=0', section)
                self.assertLess(section.index('battery=1'), section.index('exec=' + TIME_READER))
                self.assertEqual(power, ['exec=printf "TDP "; ' + TDP_READER])
            else:
                self.assertIn('cpu_temp=0', section)
                self.assertIn('cpu_power=0', section)
                self.assertLess(section.index('exec=' + CPU_READER), section.index('exec=' + POWER_READER))
                self.assertLess(section.index('gpu_temp=1'), section.index('gpu_power=1'))
                self.assertEqual(power, ['custom_text=TDP', 'exec=' + TDP_READER])
            self.assertEqual('horizontal=1' in section, level == 2)

    def test_standard_by_default_and_compact_only_changes_level_two(self):
        standard, details = make_presets().split('[preset 3]')
        self.assertIn('hud_compact=0', standard)
        self.assertIn('exec=' + CPU_READER, standard)
        self.assertIn('battery_time=1', standard)
        self.assertNotIn(TIME_READER, standard)
        self.assertEqual(details, make_presets(True).split('[preset 3]')[1])
        self.assertNotIn('[preset 1]', standard)

    def test_compact_choice_survives_disable_and_restart(self):
        self.assertFalse(self.overlay.change(True)['compact'])
        self.assertTrue(self.overlay.change(True, True)['compact'])
        self.assertEqual(self.overlay.presets.read_text(), make_presets(True))
        self.overlay.change(False)
        restarted = OverlaySettings(self.home, self.hwmon)
        self.assertTrue(restarted.change(True)['compact'])
        self.assertEqual(restarted.presets.read_text(), make_presets(True))
        self.assertFalse(restarted.change(True, False)['compact'])
        self.assertEqual(restarted.presets.read_text(), make_presets())
        self.assertNotIn('error', restarted.change(False))

    def test_layout_failure_restores_previous_choice(self):
        self.overlay.change(True, True)
        with patch.object(self.overlay, 'reload', side_effect=[OSError(), None]):
            result = self.overlay.change(True, False)
        self.assertIn('error', result)
        self.assertTrue(result['compact'])
        self.assertEqual(self.overlay.presets.read_text(), make_presets(True))
        self.assertIn('error', self.overlay.change(True, 'false'))

    def test_font_size_applies_to_all_presets_and_survives_layout_and_restart(self):
        self.assertEqual(self.overlay.status()['font_size'], 24)
        for size in (16, 27, 32):
            self.assertEqual(self.overlay.change(True, None, size)['font_size'], size)
            for section in self.overlay.presets.read_text().split('[preset ')[1:]:
                self.assertIn(f'font_size={size}', section.splitlines())
                self.assertIn(f'font_size_secondary={size}', section.splitlines())
        self.overlay.change(True, True)
        self.overlay.change(False)
        restarted = OverlaySettings(self.home, self.hwmon)
        self.assertEqual(restarted.change(True)['font_size'], 32)
        self.assertEqual(restarted.presets.read_text(), make_presets(True, 32))
        self.systemctl.reset_mock()
        restarted.change(True, None, 32)
        self.systemctl.assert_not_called()
        self.assertEqual(restarted.change(True, None, 24)['font_size'], 24)
        self.assertEqual(restarted.presets.read_text(), make_presets(True))
        self.assertFalse(restarted.font.exists())

    def test_invalid_font_size_and_failed_reload_preserve_previous_size(self):
        self.overlay.change(True, True, 26)
        self.systemctl.reset_mock()
        for size in (15, 33, False, 22.5, '24'):
            self.assertIn('error', self.overlay.change(True, None, size))
        self.systemctl.assert_not_called()
        with patch.object(self.overlay, 'reload', side_effect=[OSError(), None]):
            result = self.overlay.change(True, None, 28)
        self.assertIn('error', result)
        self.assertEqual(result['font_size'], 26)
        self.assertEqual(self.overlay.presets.read_text(), make_presets(True, 26))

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
