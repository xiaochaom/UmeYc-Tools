import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from main import GUARD_SERVICE, GuardSettings, Plugin, guard


class DetectionTests(unittest.TestCase):
    def setUp(self):
        self.target = (42, 500)
        self.detector = guard.Detector(0)
        self.cfg = dict(guard.DEFAULT, enabled=True)
        for now in range(0, 61, 3):
            self.assertIsNone(self.tick(now, now))

    def tick(self, now, pulse=60, key=None, cpu=None):
        return self.detector.update(now, {key or self.target: now if cpu is None else cpu},
                                    pulse, self.cfg)[1]

    def test_ten_seconds_only_once_until_response(self):
        for now in range(63, 70):
            self.assertIsNone(self.tick(now))
        self.assertEqual(self.tick(70), self.target)
        self.assertIsNone(self.tick(71))
        self.assertIsNone(self.tick(72, 72))
        self.assertIsNone(self.detector.start)

    def test_heartbeat_or_low_load_prevents_recovery(self):
        for now in range(61, 85):
            self.assertIsNone(self.tick(now, now))
        for now in range(85, 105):
            self.assertIsNone(self.tick(now, 84, cpu=84))

    def test_wake_and_pid_reuse_reset_detection(self):
        for now in range(63, 70):
            self.assertIsNone(self.tick(now))
        self.assertIsNone(self.tick(70, key=(42, 501)))
        self.assertIsNone(self.tick(120, key=(42, 501)))
        self.assertGreaterEqual(self.detector.until, 150)

    def test_no_signal_with_ambiguous_or_changed_target(self):
        with patch.object(guard.os, 'pidfd_open', create=True, return_value=123), \
             patch.object(guard.os, 'close'), \
             patch.object(guard.signal, 'pidfd_send_signal', create=True) as send, \
             patch.object(guard, 'sample', return_value=(self.target, 100)) as sample, \
             patch.object(guard, 'candidates', return_value=[42, 43]) as candidates:
            self.assertFalse(guard.recover(self.target, lambda: True))
            candidates.return_value = [42]
            self.assertFalse(guard.recover(self.target, lambda: False))
            sample.return_value = ((42, 501), 100)
            self.assertFalse(guard.recover(self.target, lambda: True))
            send.assert_not_called()
            sample.return_value = (self.target, 100)
            self.assertTrue(guard.recover(self.target, lambda: True))
            send.assert_called_once_with(123, guard.signal.SIGKILL)

    def test_cooldown_and_limit(self):
        events = [{'time': t, 'attempt': True} for t in [0, 300, 600]]
        self.assertFalse(guard.eligible(events[:1], 299, 5))
        self.assertTrue(guard.eligible(events[:1], 300, 5))
        self.assertFalse(guard.eligible(events, 900, 5))
        self.assertTrue(guard.eligible(events, 1800, 5))


class GuardTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        home = Path(temp.name)
        self.settings = GuardSettings(home, home / 'run')
        ctl = patch('main.systemctl', return_value='active')
        self.ctl = ctl.start()
        self.addCleanup(ctl.stop)

    def test_off_by_default_and_disable_disarms(self):
        s = self.settings
        self.assertEqual(s.status()['config'], guard.DEFAULT)
        self.assertFalse(s.heartbeat(True))
        self.ctl.assert_not_called()
        self.assertTrue(s.change({'enabled': True})['config']['enabled'])
        self.assertNotIn('recover', s.config())
        self.assertTrue(s.heartbeat(True))
        self.ctl.assert_any_call('restart', GUARD_SERVICE)
        s.change({'seconds': 5})
        self.assertFalse(s.change({'enabled': False})['config']['enabled'])
        self.ctl.assert_any_call('disable', '--now', GUARD_SERVICE)
        for path in [s.unit, s.script, s.runtime / 'heartbeat', s.runtime / 'backend']:
            self.assertFalse(path.exists())
        self.assertEqual(s.config()['seconds'], 5)
        self.assertFalse(s.heartbeat(True))

    def test_invalid_patch_and_foreign_service_are_preserved(self):
        s = self.settings
        for patch_value in [{'seconds': 4}, {'seconds': 31}, {'enabled': 1}, {'recover': '1'}, {'pid': 42}]:
            self.assertIn('error', s.change(patch_value))
        s.unit.parent.mkdir(parents=True)
        s.unit.write_text('other')
        self.assertIn('error', s.change({'enabled': True}))
        self.assertEqual(s.unit.read_text(), 'other')
        self.ctl.assert_not_called()

    def test_pause_survives_reload_and_requires_rearm(self):
        s = self.settings
        s.change({'enabled': True})
        guard.save(s.paused, True)
        self.assertTrue(s.change({}, startup=True)['paused'])
        self.assertTrue(s.change({'seconds': 20})['paused'])
        s.change({'enabled': False})
        self.assertTrue(s.change({'enabled': True})['config']['enabled'])
        self.assertFalse(s.paused.exists())

    def test_migrate_legacy_switches_only_when_both_enabled(self):
        s = self.settings
        for enabled, recover in [(True, True), (True, False), (False, True), (False, False)]:
            with self.subTest(enabled=enabled, recover=recover):
                guard.save(s.settings, dict(guard.DEFAULT, enabled=enabled, recover=recover, seconds=17))
                s.startup()
                self.assertEqual(guard.read_json(s.settings, {}),
                                 dict(guard.DEFAULT, enabled=enabled and recover, seconds=17))
                self.assertEqual(s.unit.exists(), enabled and recover)
                self.assertEqual(s.script.exists(), enabled and recover)

    def test_uninstall_stops_guard(self):
        async def exercise():
            plugin = Plugin()
            plugin._guard = self.settings
            with patch.object(plugin, 'set_temperature_overlay', return_value={}):
                await plugin.set_guard({'enabled': True})
                await plugin.guard_heartbeat(True)
                await plugin._unload()
                self.assertFalse((self.settings.runtime / 'heartbeat').exists())
                await plugin._uninstall()
                self.assertFalse((await plugin.get_guard())['config']['enabled'])
        asyncio.run(exercise())
