import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import yaml

import win5_keys as keys
from main import Plugin, auth_keys, key_command, open_authorization


def event(button):
    return {'gamepad': {'button': button}}


def sample():
    mapping = {'id': 'gpd4', 'mapping': [
        {'source_events': [{'keyboard': 'KeyF13'}], 'target_event': event('Keyboard')},
        {'source_events': [{'keyboard': 'KeyDelete'}], 'target_event': {}}]}
    profile = {'kind': 'DeviceProfile', 'name': 'Test', 'mapping': [
        {'source_event': event('Keyboard'), 'target_events': [event('Guide'), event('RightBumper')]},
        {'source_event': event('Screenshot'), 'target_events': [event('Guide'), event('North')]}]}
    return {'files': {str(keys.MAP): yaml.safe_dump(mapping), str(keys.PROFILE): yaml.safe_dump(profile)},
            'menu': 'Screenshot', 'button': 'win5_menu', 'vendor': {}}


class SnapshotTests(unittest.TestCase):
    def test_details_use_saved_rules(self):
        data = sample()
        rows = dict(keys.details(data))
        self.assertEqual(rows['实体 Menu 长按 3 秒'], '重载 Steam 界面')
        self.assertEqual(rows['F13'], '截图（Steam + R1）')
        self.assertEqual(rows['键盘图标长按'], '无动作')
        data['files'][str(keys.MAP)] = data['files'][str(keys.MAP)].replace('Keyboard', 'QuickAccess')
        self.assertEqual(dict(keys.details(data))['F13'], '快捷侧栏')

    def test_profile_checks_full_mapping_not_only_name(self):
        data = sample()
        live = keys.expected_profile(data)
        self.assertEqual(live['mapping'][1]['target_events'], [])
        with patch.object(keys, 'run', side_effect=['│ 7 │ GPD Win5 │', yaml.safe_dump(live)]) as command:
            keys.check_profile(data)
            command.assert_called_with('/usr/bin/inputplumber', 'device', '7', 'profile', 'dump')
        for wrong in ({'name': 'Default'}, {**live, 'mapping': []}):
            with patch.object(keys, 'run', side_effect=['│ 7 │ GPD Win5 │', yaml.safe_dump(wrong)]):
                with self.assertRaisesRegex(ValueError, '实时映射'):
                    keys.check_profile(data)

    def test_bad_snapshot_or_vendor_never_writes(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(keys, 'trusted'), patch.object(keys, 'atomic') as write:
            snapshot = Path(directory) / 'test.json'
            snapshot.write_text(json.dumps({'data': sample(), 'id': 'invalid'}))
            with patch.object(keys, 'SNAPSHOT', snapshot), self.assertRaisesRegex(ValueError, '校验失败'):
                keys.read_backup()
            with patch.object(keys, 'vendor', return_value={'changed': True}), self.assertRaisesRegex(ValueError, '系统手柄'):
                keys.restore({'data': sample(), 'id': 'original'}, 'original')
            write.assert_not_called()

    def test_failed_services_do_not_skip_remaining_checks(self):
        with patch.object(keys, 'check_files'), patch.object(keys, 'check_services', side_effect=ValueError('failed')), \
                patch.object(keys, 'check_profile'), patch.object(keys, 'check_shortcut', side_effect=ValueError('stale')):
            self.assertEqual([error for _, error in keys.verify(sample())], ['', 'failed', '', 'stale'])


class AuthTests(unittest.TestCase):
    def test_openssl_does_not_inherit_decky_libraries(self):
        with patch.dict('os.environ', {'LD_LIBRARY_PATH': '/tmp/Decky', 'LD_PRELOAD': 'libcrypto.so.3'}), \
                patch('main.subprocess.check_output', side_effect=[b'private', b'public', b'test-only']) as openssl:
            private, _ = auth_keys()
            self.assertEqual(open_authorization(private, 'A' * 344), b'test-only')
        self.assertEqual([call.args[0][1] for call in openssl.call_args_list], ['genpkey', 'pkey', 'pkeyutl'])
        for call in openssl.call_args_list:
            self.assertEqual(call.kwargs['env'], {'PATH': '/usr/bin:/bin', 'LC_ALL': 'C.UTF-8'})

    def test_missing_or_invalid_authorization_does_not_execute(self):
        with patch('main.subprocess.run') as run:
            with self.assertRaises(ValueError):
                key_command('backup', 'win5_menu')
            with self.assertRaises(ValueError):
                open_authorization(b'test', 'invalid')
            run.assert_not_called()

    def test_status_never_asks_for_auth(self):
        with patch('main.open_authorization') as auth, patch('main.subprocess.run') as run:
            run.return_value.stdout = '{"available":false}'
            run.return_value.returncode = 0
            self.assertFalse(key_command('status')['available'])
            self.assertEqual(run.call_args.args[0][0], '/usr/bin/python3')
            auth.assert_not_called()

    def test_both_writes_request_fresh_system_auth(self):
        with patch('main.open_authorization', return_value=b'test-only') as auth, patch('main.subprocess.run') as run:
            run.return_value.stdout = '{"written":true}'
            run.return_value.returncode = 0
            for action, argument in [('backup', 'win5_menu'), ('restore', 'snapshot')]:
                self.assertTrue(key_command(action, argument, (b'key', 'sealed'))['written'])
                command = run.call_args.args[0]
                self.assertEqual(command[:3], ['/usr/bin/sudo', '-k', '-S'])
                self.assertEqual(command[-2:], [action, argument])
                self.assertEqual(run.call_args.kwargs['input'], b'test-only\n')
                self.assertNotIn('test-only', repr((command, run.call_args.kwargs['env'])))
            self.assertEqual(auth.call_count, 2)

    def test_cancel_does_not_retry_or_expose_stderr(self):
        with patch('main.open_authorization', return_value=b'test-only'), patch('main.subprocess.run') as run:
            run.return_value.stdout = ''
            run.return_value.stderr = 'private diagnostic'
            with self.assertRaisesRegex(ValueError, '系统未授权') as error:
                key_command('restore', 'snapshot', (b'key', 'sealed'))
            self.assertNotIn('private diagnostic', str(error.exception))
            run.assert_called_once()


class RestoreTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.plugin = Plugin()
        self.plugin._set_shortcut = AsyncMock(return_value={})
        self.plugin._shortcut.button = 'win5_menu'
        self.plugin._shortcut.status = lambda: {'connected': True, 'registered': True}
        self.calls = []

    async def submit(self, action, identifier=''):
        with patch('main.auth_keys', return_value=(b'key', 'public')):
            await self.plugin.prepare_win5_keys(action, identifier)
        return await self.plugin.win5_keys(action, identifier, 'sealed')

    async def test_authorization_is_single_use_and_bound_to_action(self):
        with patch('main.auth_keys', return_value=(b'key', 'public')), patch('main.key_command') as command:
            await self.plugin.prepare_win5_keys('backup', 'snapshot')
            wrong = await self.plugin.win5_keys('restore', 'snapshot', 'sealed')
            retry = await self.plugin.win5_keys('backup', 'snapshot', 'sealed')
            self.assertIn('失效', wrong['error'])
            self.assertIn('失效', retry['error'])
            command.assert_not_called()

    def status(self, error=''):
        return {'available': True, 'id': 'snapshot', 'button': 'win5_menu',
                'checks': [['files', ''], ['services', ''], ['live', error], ['shortcut', '']]}

    async def test_missing_source_stops_before_auth(self):
        with patch('main.key_command', return_value={'available': False, 'can_backup': False}) as command:
            result = await self.submit('backup')
        self.assertIn('缺少', result['error'])
        command.assert_called_once_with('status')

    async def test_backup_verifies_id_after_write(self):
        for saved_id in ('snapshot', 'other'):
            with self.subTest(saved_id=saved_id), patch('main.key_command', side_effect=[
                {'can_backup': True}, {'written': True, 'id': saved_id}, self.status(),
            ]) as command:
                result = await self.submit('backup')
                self.assertEqual([call.args[0] for call in command.call_args_list], ['status', 'backup', 'status'])
                if saved_id == 'snapshot':
                    self.assertTrue(result['verified'])
                else:
                    self.assertIn('回读校验失败', result['error'])

    async def restore(self, after):
        def command(action, argument='', authorization=None):
            self.calls.append(action)
            if action == 'restore':
                return {'written': True}
            return self.status() if len(self.calls) == 1 else after()
        with patch('main.key_command', side_effect=command), patch('main.asyncio.sleep', new_callable=AsyncMock):
            return await self.submit('restore', 'snapshot')

    async def test_rechecks_after_write_and_waits_for_takeover(self):
        results = iter([self.status('Default'), self.status()])
        result = await self.restore(lambda: next(results))
        self.assertTrue(result['verified'])
        self.assertEqual(self.calls, ['status', 'restore', 'status', 'status'])
        self.plugin._set_shortcut.assert_awaited_once_with('win5_menu')

    async def test_wrong_live_profile_is_not_success(self):
        result = await self.restore(lambda: self.status('Default'))
        self.assertIn('未通过', result['error'])
        self.assertFalse(result['verified'])

    async def test_interrupted_restore_reads_live_state_and_keeps_error(self):
        with patch('main.key_command', side_effect=[self.status(), ValueError('启动失败'), self.status('Default')]) as command:
            result = await self.submit('restore', 'snapshot')
        self.assertEqual([call.args[0] for call in command.call_args_list], ['status', 'restore', 'status'])
        self.assertIn('启动失败', result['error'])
        self.assertIn(['live', 'Default'], result['checks'])
        self.assertFalse(result['verified'])
        self.plugin._set_shortcut.assert_not_awaited()

    async def test_interrupted_restore_and_check_preserve_both_errors(self):
        with patch('main.key_command', side_effect=[self.status(), ValueError('启动失败'), OSError('设备离线')]):
            result = await self.submit('restore', 'snapshot')
        self.assertIn('启动失败', result['error'])
        self.assertIn('设备离线', result['error'])
        self.assertFalse(result['verified'])

    async def test_missing_check_is_not_success(self):
        result = await self.restore(lambda: {**self.status(), 'checks': [['files', '']]})
        self.assertIn('不完整', result['error'])

    async def test_unregistered_menu_is_not_success(self):
        self.plugin._shortcut.status = lambda: {'registered': False, 'connected': True}
        result = await self.restore(self.status)
        self.assertFalse(result['verified'])
        self.assertIn('登记', result['checks'][-1][1])
