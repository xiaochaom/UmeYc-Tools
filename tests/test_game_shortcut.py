from pathlib import Path
import unittest
from unittest.mock import patch

from main import game_shortcut as shortcut


class ShortcutTests(unittest.TestCase):
    target = (':0', 42, 256, 1234, 500)

    def setUp(self):
        self.now = 0
        self.buttons = {3: False, 4: False}
        self.shortcut = shortcut.GameShortcut(1000, lambda: self.now)
        self.shortcut.set_button('menu')
        self.shortcut.scan_at = float('inf')
        self.shortcut.devices = {Path(str(fd)): (fd, None) for fd in self.buttons}
        self.release = self.mock('button_released', return_value=False)
        self.mock('key_mask', side_effect=self.key_mask)
        self.mock('foreground_game', return_value=self.target)
        self.end = self.mock('end_game', return_value=True)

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
        self.end.assert_not_called()

    def test_long_press_fires_once_with_a_virtual_duplicate(self):
        self.tick()
        self.buttons[3] = self.buttons[4] = True
        self.tick(13)
        self.end.assert_called_once_with(self.target, 1000)
        self.tick(30)
        self.assertEqual(self.end.call_count, 1)
        self.buttons[3] = self.buttons[4] = False
        self.tick()
        self.buttons[3] = True
        self.tick(13)
        self.assertEqual(self.end.call_count, 2)

    def test_initial_hold_and_resume_do_not_fire(self):
        self.buttons[3] = True
        self.tick(20)
        self.end.assert_not_called()
        self.buttons[3] = False
        self.tick()
        self.buttons[3] = True
        self.tick(10)
        self.now += 2
        self.tick(20)
        self.end.assert_not_called()

    def test_release_between_polls_cancels_hold(self):
        self.tick()
        self.buttons[3] = True
        self.tick(10)
        self.release.side_effect = lambda fd, code: fd == 3
        self.tick()
        self.release.side_effect = None
        self.tick(20)
        self.end.assert_not_called()


    def test_win5_menu_requires_a_new_continuous_press(self):
        state = self.mock('win5_menu_press', return_value=100)
        with patch.object(shortcut.os, 'close'):
            self.shortcut.set_button('win5_menu')
        self.tick(16)
        self.end.assert_not_called()
        state.return_value = 0
        self.tick()
        self.assertTrue(self.shortcut.status()['connected'])
        state.return_value = 200
        self.tick(10)
        state.return_value = 300
        self.tick(10)
        self.end.assert_not_called()
        self.tick(3)
        self.end.assert_called_once_with(self.target, 1000)
        self.tick(20)
        self.end.assert_called_once()
        state.return_value = None
        self.tick()
        self.assertFalse(self.shortcut.status()['connected'])


class ForegroundTests(unittest.TestCase):
    def test_steam_keyboard_can_own_input_over_the_foreground_game(self):
        result = '\n'.join([
            'GAMESCOPE_FOCUSED_APP(CARDINAL) = 769',
            'GAMESCOPE_FOCUSED_APP_GFX(CARDINAL) = 42',
            'GAMESCOPE_FOCUSED_WINDOW(CARDINAL) = 256',
            'GAMESCOPE_FOCUSABLE_WINDOWS(CARDINAL) = 256, 42, 1234, 512, 769, 2267',
        ])
        with patch.object(shortcut.subprocess, 'check_output', return_value=result) as xprop:
            self.assertEqual(shortcut.focused_window(':0'), (':0', 42, 256, 1234))
            xprop.return_value = result.replace('APP_GFX(CARDINAL) = 42', 'APP_GFX(CARDINAL) = 769')
            self.assertIsNone(shortcut.focused_window(':0'))
            xprop.return_value = result.replace('WINDOW(CARDINAL) = 256', 'WINDOW(CARDINAL) = 512')
            self.assertIsNone(shortcut.focused_window(':0'))

    def test_rechecks_process_identity_before_sending_signal(self):
        target = ShortcutTests.target
        with (
            patch.object(shortcut.os, 'pidfd_open', create=True, return_value=5) as open_pid,
            patch.object(shortcut.os, 'close') as close,
            patch.object(shortcut.signal, 'pidfd_send_signal', create=True) as send,
            patch.object(shortcut, 'foreground_game', return_value=(*target[:-1], 501)) as focus,
        ):
            self.assertFalse(shortcut.end_game(target, 1000))
            send.assert_not_called()
            close.assert_called_once_with(5)
            focus.return_value = target
            self.assertTrue(shortcut.end_game(target, 1000))
            open_pid.assert_called_with(1234)
            send.assert_called_once_with(5, shortcut.signal.SIGKILL)
