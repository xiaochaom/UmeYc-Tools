import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from main import HEADER, Plugin, remove_legacy_guard


class LegacyCleanupTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.config = root / '.config'
        self.runtime = root / 'run'
        self.directory = self.config / 'UmeYc-Tools'
        self.directory.mkdir(parents=True)
        self.unit = self.config / 'systemd/user/umeyc-steam-guard.service'
        self.unit.parent.mkdir(parents=True)

    def test_upgrade_removes_old_service_and_restores_existing_button(self):
        paths = [self.directory / name for name in ('guard.json', 'guard-events.json', 'guard-paused', 'steam_guard.py')]
        legacy_runtime = self.runtime / 'umeyc-guard'
        legacy_runtime.mkdir(parents=True)
        paths += [legacy_runtime / name for name in ('backend', 'heartbeat', 'status')]
        for path in paths:
            path.touch()
        self.unit.write_text(HEADER)
        button_file = self.directory / 'game-shortcut.json'
        button_file.write_text('{"button": "win5_menu"}')
        preset = self.directory / 'presets.conf'
        preset.write_text('overlay preset')

        async def exercise():
            plugin = Plugin()
            plugin._config = self.config
            plugin._runtime = self.runtime
            plugin._shortcut_file = button_file
            with (patch('main.systemctl') as ctl,
                  patch.object(plugin, 'get_temperature_overlay', return_value={'enabled': False}),
                  patch.object(plugin, '_apply_steam_ui_shortcut') as apply):
                await plugin._main()
                ctl.assert_any_call('disable', '--now', self.unit.name)
                ctl.assert_any_call('daemon-reload')
                apply.assert_called_once_with('win5_menu')

        asyncio.run(exercise())
        for path in [self.unit, *paths]:
            self.assertFalse(path.exists())
        self.assertEqual(preset.read_text(), 'overlay preset')
        self.assertEqual(button_file.read_text(), '{"button": "win5_menu"}')

    def test_does_not_touch_unmanaged_service(self):
        self.unit.write_text('unmanaged')
        with patch('main.systemctl') as ctl:
            remove_legacy_guard(self.config, self.runtime)
            ctl.assert_not_called()
        self.assertEqual(self.unit.read_text(), 'unmanaged')
