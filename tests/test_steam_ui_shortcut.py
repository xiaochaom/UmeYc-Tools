from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from main import steam_ui_shortcut as shortcut


class ShortcutTests(unittest.TestCase):
    def setUp(self):
        self.now = 0
        self.buttons = {3: False, 4: False}
        self.shortcut = shortcut.SteamUIShortcut(1000, lambda: self.now)
        self.shortcut.registration.target = (1234, 500)
        self.shortcut.set_button('menu')
        self.shortcut.scan_at = float('inf')
        self.shortcut.devices = {Path(str(fd)): (fd, None) for fd in self.buttons}
        self.release = self.mock('button_released', return_value=False)
        self.mock('key_mask', side_effect=self.key_mask)
        self.reload = self.mock('reload_steam_ui', return_value=True)

    def mock(self, name, **kwargs):
        patcher = patch.object(shortcut, name, **kwargs)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def key_mask(self, fd, request):
        result = bytearray(shortcut.KEY_BYTES)
        code = 315
        if self.buttons[fd]:
            result[code // 8] |= 1 << (code % 8)
        return result

    def tick(self, count=1):
        for _ in range(count):
            self.now += 0.25
            self.shortcut.poll()

    def test_short_press_does_not_fire(self):
        self.tick()
        self.buttons[3] = True
        self.tick(12)
        self.buttons[3] = False
        self.tick()
        self.reload.assert_not_called()

    def test_long_press_fires_once_with_a_virtual_duplicate(self):
        self.tick()
        self.buttons[3] = self.buttons[4] = True
        self.tick(13)
        self.reload.assert_called_once_with(1000, (1234, 500))
        self.assertFalse(self.shortcut.status()['registered'])
        self.assertEqual(self.shortcut.status()['result'], '已请求重载 Steam 界面')
        self.tick(30)
        self.assertEqual(self.reload.call_count, 1)
        self.buttons[3] = self.buttons[4] = False
        self.tick()
        self.buttons[3] = True
        self.tick(13)
        self.assertEqual(self.reload.call_count, 2)

    def test_initial_hold_and_resume_do_not_fire(self):
        self.buttons[3] = True
        self.tick(20)
        self.reload.assert_not_called()
        self.buttons[3] = False
        self.tick()
        self.buttons[3] = True
        self.tick(10)
        self.now += 2
        self.tick(20)
        self.reload.assert_not_called()

    def test_release_between_polls_cancels_hold(self):
        self.tick()
        self.buttons[3] = True
        self.tick(10)
        self.release.side_effect = lambda fd, code: fd == 3
        self.tick()
        self.release.side_effect = None
        self.tick(20)
        self.reload.assert_not_called()

    def test_body_keys_require_three_continuous_seconds_and_fire_once(self):
        state = self.mock('win5_press_state')
        for button, duration in [('win5_home', 4.209), ('win5_keyboard', 4.989)]:
            with self.subTest(button=button), patch.object(shortcut.os, 'close'):
                self.shortcut.set_button(button)
                self.shortcut.registration.target = (1234, 500)
                self.reload.reset_mock()
                state.return_value = 0
                self.tick()
                state.assert_called_with(button)
                state.return_value = 100
                self.tick(12)
                state.return_value = 0
                self.tick()
                self.reload.assert_not_called()
                state.return_value = 200
                self.tick(1 + int(duration / 0.25))
                self.reload.assert_called_once_with(1000, (1234, 500))

    def test_body_keys_do_not_share_menu_or_stale_state(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(shortcut, 'WIN5_MENU_STATE', Path(directory) / 'state'), \
                patch.object(shortcut.time, 'CLOCK_BOOTTIME', 7, create=True), \
                patch.object(shortcut.time, 'clock_gettime_ns', return_value=5_000_000_000):
            shortcut.WIN5_MENU_STATE.write_text('4900000000 100')
            (Path(directory) / 'win5_home').write_text('4900000000 200')
            (Path(directory) / 'win5_keyboard').write_text('3000000000 300')
            self.assertEqual(shortcut.win5_press_state('win5_menu'), 100)
            self.assertEqual(shortcut.win5_press_state('win5_home'), 200)
            self.assertIsNone(shortcut.win5_press_state('win5_keyboard'))

    def test_win5_menu_requires_a_new_continuous_press(self):
        state = self.mock('win5_press_state', return_value=100)
        with patch.object(shortcut.os, 'close'):
            self.shortcut.set_button('win5_menu')
        self.tick(16)
        self.reload.assert_not_called()
        state.return_value = 0
        self.tick()
        self.assertTrue(self.shortcut.status()['connected'])
        state.return_value = 200
        self.tick(10)
        state.return_value = 300
        self.tick(10)
        self.reload.assert_not_called()
        self.tick(3)
        self.reload.assert_called_once_with(1000, (1234, 500))
        self.tick(20)
        self.reload.assert_called_once()
        state.return_value = None
        self.tick()
        self.assertFalse(self.shortcut.status()['connected'])


class RendererTests(unittest.TestCase):
    def test_snapshot_distinguishes_workers_with_the_same_thread_name(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for tid, name in [('1234', 'steamwebhelper'), ('1235', 'DedicatedWorker'),
                              ('1236', 'DedicatedWorker')]:
                thread = root / '1234/task' / tid
                thread.mkdir(parents=True)
                (thread / 'comm').write_text(name + '\n')
            with patch.object(shortcut, 'Path', return_value=root), \
                 patch.object(shortcut, 'renderer_target', return_value=(1234, 500)):
                self.assertEqual(shortcut.worker_snapshot(1000), {(1234, 500): {'1235', '1236'}})

    def test_registration_matches_two_new_workers_and_full_cleanup(self):
        ui = (1234, 500)
        other = (3456, 789)
        initial = {ui: {'1'}, other: {'4'}}
        first = {**initial, ui: {'1', '2'}}
        second = {**initial, ui: {'1', '2', '3'}}
        registration = shortcut.RendererRegistration()
        for step, sample in enumerate([initial, first, second, initial]):
            self.assertTrue(registration.record(step, sample, step))
        self.assertEqual(registration.target, ui)
        for samples in ([initial, first, second, second],
                        [initial, first, {**second, other: {'4', '5'}}, initial],
                        [initial, first, {ui: {'1', '2', '3'}}, initial],
                        [initial, first, first, initial]):
            for step, sample in enumerate(samples):
                result = registration.record(step, sample, step)
            self.assertFalse(result)
            self.assertIsNone(registration.target)
        self.assertTrue(registration.record(0, initial, 0))
        self.assertFalse(registration.record(1, first, 11))
        self.assertFalse(registration.record(3, initial, 12))

    def test_matches_renderer_for_same_user_but_not_other_webhelpers(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            process = root / '1234'
            process.mkdir()
            executable = root / 'steamwebhelper'
            executable.touch()
            (process / 'exe').symlink_to(executable)
            (process / 'comm').write_text('steamwebhelper\n')
            (process / 'stat').write_text('1234 (steamwebhelper) S' + ' 0' * 18 + ' 500')
            for number, name in enumerate(('Chrome_ChildIOT', 'Compositor', 'VizCompositorTh')):
                thread = process / 'task' / str(number)
                thread.mkdir(parents=True)
                (thread / 'comm').write_text(name)
            uid = process.stat().st_uid
            with patch.object(shortcut, 'Path', return_value=root):
                (process / 'cmdline').write_bytes(b'steamwebhelper\0--type=zygote\0')
                self.assertIsNone(shortcut.renderer_target(1234, uid))
                (process / 'task/2/comm').write_text('AnotherThread')
                self.assertEqual(shortcut.renderer_target(1234, uid), (1234, 500))
                self.assertIsNone(shortcut.renderer_target(1234, uid + 1))
                (process / 'comm').write_text('game\n')
                self.assertIsNone(shortcut.renderer_target(1234, uid))

    def test_rechecks_process_identity_before_sending_signal(self):
        target = (1234, 500)
        with (
            patch.object(shortcut.os, 'pidfd_open', create=True, return_value=5) as open_pid,
            patch.object(shortcut.os, 'close') as close,
            patch.object(shortcut.signal, 'pidfd_send_signal', create=True) as send,
            patch.object(shortcut, 'renderer_target') as candidate,
        ):
            self.assertFalse(shortcut.reload_steam_ui(1000, None))
            self.assertFalse(shortcut.reload_steam_ui(0, target))
            candidate.assert_not_called()
            for changed in (None, (1234, 501)):
                candidate.return_value = changed
                self.assertFalse(shortcut.reload_steam_ui(1000, target))
            open_pid.assert_not_called()
            for changed in (None, (1234, 501)):
                candidate.side_effect = [target, changed]
                self.assertFalse(shortcut.reload_steam_ui(1000, target))
                close.assert_called_with(5)
            send.assert_not_called()
            candidate.side_effect = [target, target]
            self.assertTrue(shortcut.reload_steam_ui(1000, target))
            open_pid.assert_called_with(1234)
            send.assert_called_once_with(5, shortcut.signal.SIGKILL)
