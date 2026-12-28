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
    def test_body_keys_leave_menu_profile_intact(self):
        for button, name in [('win5_home', 'Home'), ('win5_keyboard', '键盘图标')]:
            data = {**sample(), 'button': button}
            self.assertIn(button, keys.BUTTONS)
            self.assertEqual(dict(keys.details(data))[name + ' 长按信号持续 3 秒'], '重载 Steam 界面')
            self.assertEqual(keys.expected_profile(data), yaml.safe_load(data['files'][str(keys.PROFILE)]))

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


class PresetTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        files = tuple(root / path.name for path in keys.FILES)
        self.units = {unit: {'active': False, 'enabled': False} for unit in keys.UNITS}
        default = root / 'default.yaml'
        default.write_text('kind: DeviceProfile\nname: Default\nmapping: []\n')
        changes = patch.multiple(keys, FILES=files, MAP=files[0], PROFILE=files[1], LOADER=files[2], PADDLE=files[-1],
                                 STORE=root, SNAPSHOT=root / 'current.json', SHORTCUT=root / 'shortcut.json',
                                 DEFAULT_PROFILE=default, VENDOR=(root / 'device', root / 'menu', root / 'map'))
        changes.start()
        self.addCleanup(changes.stop)
        keys.VENDOR[2].write_text('id: gpd4\nmapping: []\n')
        for name, options in [('trusted', {}), ('device_id', {'return_value': '1'}),
                              ('menu_button', {'return_value': 'Screenshot'}),
                              ('vendor', {'return_value': dict(zip(map(str, keys.VENDOR), keys.KNOWN_VENDOR))}),
                              ('run', {'side_effect': self.command}), ('check_profile', {}), ('sync_paddle', {})]:
            mock = patch.object(keys, name, **options)
            mock.start()
            self.addCleanup(mock.stop)

    def command(self, executable, operation, *args):
        if executable == '/usr/bin/pacman':
            return 'inputplumber test'
        self.assertEqual(executable, '/usr/bin/systemctl')
        if operation == 'is-active':
            return 'active'
        if operation in ('daemon-reload', 'restart', 'reset-failed'):
            return ''
        unit = args[-1]
        state = self.units[unit]
        if operation == 'show':
            return 'ActiveState={}\nUnitFileState={}'.format(
                'active' if state['active'] else 'inactive', 'enabled' if state['enabled'] else 'disabled')
        if operation in ('enable', 'disable'):
            state['enabled'] = operation == 'enable'
        else:
            self.assertIn(operation, ('start', 'stop'))
            state['active'] = operation == 'start'
        return ''

    def test_new_device_then_return_to_default_preserves_personal_backup(self):
        self.assertEqual(keys.status()['current'], 'default')
        keys.switch_preset('recommended', 'off')
        keys.sync_paddle.assert_called_once_with(True)
        self.assertIn('KEYBOARD_KEY_700e1', keys.PADDLE.read_text())
        self.assertFalse(keys.SNAPSHOT.exists())
        self.assertTrue(keys.status()['body_keys'])
        target = keys.preset('recommended')
        self.assertEqual(dict(keys.details(target))['实体 Menu 短按'], '屏幕键盘（Steam + X）')
        self.assertEqual(keys.status()['current'], 'recommended')
        target.update(created='now', version='test')
        original = keys.encode({'id': keys.digest(keys.encode(target)), 'data': target})
        keys.SNAPSHOT.write_bytes(original)
        previous = keys.STORE / 'previous.json'
        previous.write_bytes(b'older')
        keys.switch_preset('default', 'win5_menu')
        keys.sync_paddle.assert_called_with(False)
        self.assertTrue(all(not path.exists() for path in keys.FILES))
        self.assertEqual(keys.SNAPSHOT.read_bytes(), original)
        self.assertEqual(previous.read_bytes(), b'older')
        self.assertEqual(json.loads((keys.STORE / 'before-preset.json').read_bytes())['button'], 'win5_menu')
        state = keys.status('default')
        self.assertEqual(state['button'], 'off')
        self.assertTrue(all(not issue for _, issue in state['checks']))
        self.assertEqual(keys.status('restore')['button'], 'win5_menu')

    def test_paddle_snapshot_restore_and_legacy_compatibility(self):
        keys.switch_preset('recommended', 'off')
        rule = keys.PADDLE.read_bytes()
        keys.PADDLE.unlink()
        self.assertTrue(keys.status()['can_backup'])
        old_id = keys.save('win5_menu')
        old = keys.read_backup()
        self.assertNotIn(str(keys.PADDLE), old['data']['files'])
        keys.PADDLE.write_bytes(rule)
        keys.sync_paddle.reset_mock()
        keys.restore(old, old_id)
        keys.sync_paddle.assert_not_called()
        self.assertEqual(keys.PADDLE.read_bytes(), rule)
        new_id = keys.save('win5_menu')
        self.assertIn('L4 左背键', dict(keys.status('backup')['rows']))
        keys.PADDLE.unlink()
        keys.restore(keys.read_backup(), new_id)
        keys.sync_paddle.assert_called_once_with(True)
        self.assertEqual(keys.PADDLE.read_bytes(), rule)
        self.assertIsNone(json.loads((keys.STORE / 'before-restore.json').read_bytes())[str(keys.PADDLE)])

    def test_unrecognized_paddle_rule_cannot_replace_backup(self):
        keys.switch_preset('recommended', 'off')
        original = keys.save('win5_menu')
        keys.PADDLE.write_text('unknown')
        with self.assertRaisesRegex(ValueError, '未知的 L4'):
            keys.save('win5_menu')
        self.assertEqual(keys.read_backup()['id'], original)
        with self.assertRaisesRegex(ValueError, '未知的 L4'):
            keys.restore(keys.read_backup(), original)
        self.assertEqual(keys.PADDLE.read_text(), 'unknown')

    def test_unknown_file_aborts_without_writes(self):
        keys.MAP.write_text('other mapping')
        for name in keys.PRESETS:
            with self.assertRaisesRegex(ValueError, '未备份'):
                keys.switch_preset(name, 'off')
        self.assertEqual(keys.MAP.read_text(), 'other mapping')
        self.assertFalse((keys.STORE / 'before-preset.json').exists())

    def test_partial_known_config_can_be_repaired(self):
        keys.MAP.write_text(keys.recommended_files()[str(keys.MAP)])
        self.assertEqual(keys.status()['current'], 'incomplete')
        keys.switch_preset('recommended', 'off')
        self.assertTrue(keys.status()['can_backup'])

    def test_failed_validation_rolls_back_modes_files_and_units(self):
        keys.switch_preset('recommended', 'off')
        keys.LOADER.chmod(0o750)
        before = keys.system_snapshot('win5_menu')
        with patch.object(keys, 'check_services', side_effect=ValueError('bad service')), \
                self.assertRaisesRegex(ValueError, '已回退'):
            keys.switch_preset('default', 'win5_menu')
        self.assertEqual(keys.system_snapshot('win5_menu'), before)

    def test_incompatible_vendor_and_corrupt_resources_block_install(self):
        with patch.object(keys, 'vendor', return_value={}), self.assertRaisesRegex(ValueError, '不兼容'):
            keys.switch_preset('recommended', 'off')
        with patch.dict(keys.RESOURCE_HASHES, {keys.MAP.name: 'bad'}), self.assertRaisesRegex(ValueError, '校验失败'):
            keys.switch_preset('recommended', 'off')
        self.assertFalse(any(path.exists() for path in keys.FILES))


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

    def test_all_writes_request_fresh_system_auth(self):
        with patch('main.open_authorization', return_value=b'test-only') as auth, patch('main.subprocess.run') as run:
            run.return_value.stdout = '{"written":true}'
            run.return_value.returncode = 0
            for action, argument in [('backup', 'win5_menu'), ('restore', 'snapshot'),
                                     ('default', 'win5_menu'), ('recommended', 'off')]:
                self.assertTrue(key_command(action, argument, (b'key', 'sealed'))['written'])
                command = run.call_args.args[0]
                self.assertEqual(command[:3], ['/usr/bin/sudo', '-k', '-S'])
                self.assertEqual(command[-2:], [action, argument])
                self.assertEqual(run.call_args.kwargs['input'], b'test-only\n')
                self.assertNotIn('test-only', repr((command, run.call_args.kwargs['env'])))
            self.assertEqual(auth.call_count, 4)

    def test_cancel_does_not_retry_or_expose_stderr(self):
        with patch('main.open_authorization', return_value=b'test-only'), patch('main.subprocess.run') as run:
            run.return_value.stdout = ''
            run.return_value.stderr = 'private diagnostic'
            with self.assertRaisesRegex(ValueError, '系统未授权') as error:
                key_command('restore', 'snapshot', (b'key', 'sealed'))
            self.assertNotIn('private diagnostic', str(error.exception))
            run.assert_called_once()


class KeySettingsTests(unittest.IsolatedAsyncioTestCase):
    async def test_other_handheld_keeps_shortcut_without_win5_helper(self):
        plugin = Plugin()
        plugin._shortcut.button = 'l3'
        with patch.object(Path, 'read_text', return_value='Other handheld'), patch('main.key_command') as helper:
            self.assertEqual(await plugin.win5_keys(), {'supported': False})
            helper.assert_not_called()
        self.assertEqual((await plugin.get_steam_ui_shortcut())['button'], 'l3')

    async def test_win5_without_backup_keeps_menu_shortcut(self):
        plugin = Plugin()
        plugin._shortcut.button = 'win5_menu'
        with patch.object(Path, 'read_text', side_effect=['G1618-05\n', 'GPD\n', 'ID=steamos\n']), \
                patch('main.key_command', return_value={'available': False, 'can_backup': True}) as helper:
            self.assertTrue((await plugin.win5_keys())['can_backup'])
            helper.assert_called_once_with('status')
        self.assertEqual((await plugin.get_steam_ui_shortcut())['button'], 'win5_menu')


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

    async def test_preset_verifies_target_without_personal_backup(self):
        for name, button in [('default', 'off'), ('recommended', 'win5_menu')]:
            self.plugin._shortcut.button = button
            state = {**self.status(), 'available': False, 'target': name, 'button': button}
            with patch('main.key_command', side_effect=[{'written': True}, state]) as command:
                result = await self.submit(name)
            self.assertTrue(result['verified'])
            self.plugin._set_shortcut.assert_awaited_with(button)
            command.assert_called_with('status', name)

    async def test_preset_cannot_pass_by_matching_personal_backup(self):
        with patch('main.key_command', side_effect=[{'written': True}, self.status()]):
            result = await self.submit('recommended')
        self.assertIn('目标', result['error'])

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
