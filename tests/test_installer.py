import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import installer
from config import rpfs_to_install_static
from main import _close_handler


class InstallerOperationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        package = Path(temporary.name)
        self.game = package / 'game'
        (self.game / 'x64').mkdir(parents=True)
        (self.game / 'update').mkdir()
        (self.game / 'GTA5.exe').touch()
        self.original = self.game / 'x64d.rpf'
        self.original.write_bytes(b'original')
        self.target = self.game / 'mods' / 'x64d.rpf'

        mod = package / installer.cn_dub_mod / 'x64d.rpf' / 'movies'
        mod.mkdir(parents=True)
        (mod / 'sample.bik').write_bytes(b'BIK')
        for name in (installer.modloader_path_legacy, installer.hook_path_legacy):
            loader = package / name
            loader.parent.mkdir(exist_ok=True)
            loader.write_bytes(b'loader')

        self.bridge = SimpleNamespace(import2rpf=self.import_successfully)
        self.patch_attributes(
            PACKAGE_DIR=package,
            LOG_PATH=package / 'installer.log',
            _state={'status': 'idle', 'progress': 0, 'message': ''},
            _shutdown_requested=threading.Event(),
            _operation_thread=None,
            _log_error='',
            rpfs_to_install_static={'x64d.rpf': ['x64d.rpf/movies']},
        )
        patcher = patch.dict(sys.modules, {'gta_utils': self.bridge})
        patcher.start()
        self.addCleanup(patcher.stop)

    def patch_attributes(self, **attributes):
        patcher = patch.multiple(installer, **attributes)
        patcher.start()
        self.addCleanup(patcher.stop)

    @staticmethod
    def import_successfully(source, archive, enhanced, game, *, check_cancelled):
        Path(archive).write_bytes(b'patched')
        return 'imported'

    def start_install(self):
        self.assertTrue(installer.install_main(str(self.game), ['周边汉化']))

    def completed(self, expected):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            state = installer.get_operation_status()
            if state['status'] != 'running':
                self.assertEqual(state['status'], expected, state)
                return state
            time.sleep(0.01)
        self.fail('Installer operation did not complete')

    def test_install_uninstall_and_reinstall_in_same_process(self):
        self.start_install()
        self.assertEqual(self.completed('succeeded')['progress'], 100)
        self.assertEqual(self.target.read_bytes(), b'patched')
        self.assertTrue(installer.uninstall_main(str(self.game)))
        self.completed('succeeded')
        self.assertFalse(self.target.exists())
        self.start_install()
        self.completed('succeeded')
        self.assertEqual(self.target.read_bytes(), b'patched')

    @unittest.skipUnless(os.name == 'nt', 'Requires Windows ACLs')
    def test_install_inherits_game_acl_and_repairs_legacy_install(self):
        users_sid = 'S-1-5-32-545'
        subprocess.run(
            ['icacls.exe', str(self.game), '/grant', f'*{users_sid}:(OI)(CI)(RX)'],
            check=True, capture_output=True,
        )

        def users_can_read_and_execute(path):
            script = (
                "$ErrorActionPreference = 'Stop'; "
                "$rx = [System.Security.AccessControl.FileSystemRights]::ReadAndExecute; "
                "[System.IO.File]::GetAccessControl($env:CNDUB_TEST_FILE).GetAccessRules("
                "$true, $true, [System.Security.Principal.SecurityIdentifier]) | "
                f"Where-Object {{ $_.IdentityReference.Value -eq '{users_sid}' "
                "-and $_.AccessControlType -eq 'Allow' "
                "-and ($_.FileSystemRights -band $rx) -eq $rx } | "
                "ForEach-Object { 'RX' }"
            )
            result = subprocess.run(
                ['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', script],
                env=dict(os.environ, CNDUB_TEST_FILE=str(path)),
                capture_output=True, text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            return 'RX' in result.stdout.splitlines()

        self.target.parent.mkdir()
        hook = self.game / 'dinput8.dll'
        custom = self.game / 'OpenIV.asi'
        custom.write_bytes(b'custom loader')
        for path, data in ((hook, b'loader'), (self.target, b'previous mods')):
            with tempfile.TemporaryDirectory(dir=path.parent) as directory:
                private = Path(directory) / path.name
                private.write_bytes(data)
                os.replace(private, path)

        self.start_install()
        self.completed('succeeded')
        self.assertTrue(users_can_read_and_execute(hook))
        self.assertTrue(users_can_read_and_execute(self.target))
        self.assertEqual(hook.read_bytes(), b'loader')
        self.assertEqual(custom.read_bytes(), b'custom loader')
        self.assertEqual(self.target.read_bytes(), b'patched')

        (self.game / 'GTA5_Enhanced.exe').touch()
        # setUp creates the mock game and mock package inside the same temp root.
        mock_package = self.game.parent
        for relative in (installer.modloader_path_enhanced, installer.hook_path_enhanced):
            (mock_package / relative).write_bytes(b'enhanced loader')
        self.start_install()
        self.completed('succeeded')
        self.assertTrue(users_can_read_and_execute(self.game / 'OpenRPF.asi'))
        self.assertTrue(users_can_read_and_execute(self.game / 'xinput1_4.dll'))

    def test_uninstall_error_does_not_block_next_operation(self):
        self.target.mkdir(parents=True)
        self.assertTrue(installer.uninstall_main(str(self.game)))
        self.assertIn('x64d.rpf', self.completed('failed')['message'])
        self.target.rmdir()
        self.start_install()
        self.completed('succeeded')

    def test_failed_import_leaves_preexisting_archive_intact(self):
        self.target.parent.mkdir(parents=True)
        self.target.write_bytes(b'previous mods')

        def fail_after_writing(source, archive, enhanced, game, *, check_cancelled):
            Path(archive).write_bytes(b'incomplete')
            raise RuntimeError('import failed')

        self.bridge.import2rpf = fail_after_writing
        self.start_install()
        self.assertIn('import failed', self.completed('failed')['message'])
        self.assertEqual(self.target.read_bytes(), b'previous mods')
        self.assertEqual(self.original.read_bytes(), b'original')
        self.assertEqual(list(self.target.parent.iterdir()), [self.target])

    def test_running_install_rejects_concurrent_uninstall(self):
        entered = threading.Event()
        release = threading.Event()

        def wait_for_test(*args, **kwargs):
            entered.set()
            if not release.wait(5):
                raise TimeoutError('test did not release the import')
            return self.import_successfully(*args, **kwargs)

        self.bridge.import2rpf = wait_for_test
        self.start_install()
        try:
            self.assertTrue(entered.wait(5))
            self.assertFalse(installer.uninstall_main(str(self.game)))
        finally:
            release.set()
        self.completed('succeeded')

    def test_invalid_game_directory_and_log_failure_do_not_lock_installer(self):
        self.patch_attributes(LOG_PATH=self.game)
        self.assertTrue(installer.uninstall_main(''))
        message = self.completed('failed')['message']
        self.assertIn('请先选择游戏目录', message)
        self.assertIn('日志文件写入失败', message)
        self.start_install()
        self.completed('succeeded')

    def test_no_applicable_archive_does_not_install_a_loader(self):
        self.original.unlink()
        self.start_install()
        self.assertIn('没有可安装的模组归档', self.completed('failed')['message'])
        self.assertFalse((self.game / 'OpenIV.asi').exists())

    def test_update_archives_route_subtitles_separately_from_movies_and_textures(self):
        update = 'update/update.rpf'
        update2 = 'update/update2.rpf'
        self.patch_attributes(rpfs_to_install_static={
            name: rpfs_to_install_static[name] for name in (update, update2)
        })
        for name in (update, update2):
            (self.game / name).write_bytes(b'archive')
        root = installer.PACKAGE_DIR / installer.cn_dub_mod / update / 'x64'
        for path in ('movies', 'textures', 'data/lang/chinesesimp_rel.rpf'):
            directory = root / path
            directory.mkdir(parents=True)
            (directory / 'sample').write_bytes(b'data')

        imports = []

        def record_import(source, archive, enhanced, game, *, check_cancelled):
            imports.append((Path(source).name, Path(archive).name))
            return self.import_successfully(source, archive, enhanced, game, check_cancelled=check_cancelled)

        self.bridge.import2rpf = record_import
        self.bridge.has_rpf_directory = lambda source, archive, enhanced, game: True
        modules = ['主角配音', '周边汉化', '配套字幕']
        self.assertTrue(installer.install_main(str(self.game), modules))
        self.completed('succeeded')
        self.assertCountEqual(imports, [
            ('movies', 'update.rpf'),
            ('textures', 'update.rpf'),
            ('chinesesimp_rel.rpf', 'update2.rpf'),
        ])

        imports.clear()
        self.bridge.has_rpf_directory = (
            lambda source, archive, enhanced, game: Path(archive).name == 'update.rpf'
        )
        self.assertTrue(installer.install_main(str(self.game), modules))
        self.completed('succeeded')
        self.assertCountEqual(imports, [
            ('movies', 'update.rpf'),
            ('textures', 'update.rpf'),
            ('chinesesimp_rel.rpf', 'update.rpf'),
        ])

        imports.clear()
        self.bridge.has_rpf_directory = lambda source, archive, enhanced, game: False
        self.assertTrue(installer.install_main(str(self.game), modules))
        self.assertIn('跳过配套字幕', self.completed('succeeded')['message'])
        self.assertCountEqual(imports, [
            ('movies', 'update.rpf'),
            ('textures', 'update.rpf'),
        ])

        imports.clear()
        (self.game / 'GTA5_Enhanced.exe').touch()
        for name in (installer.modloader_path_enhanced, installer.hook_path_enhanced):
            (installer.PACKAGE_DIR / name).write_bytes(b'loader')
        self.assertTrue(installer.install_main(str(self.game), modules))
        self.completed('succeeded')
        self.assertCountEqual(imports, [
            ('movies', 'update.rpf'),
            ('textures', 'update.rpf'),
        ])

    def test_closing_waits_for_active_import_and_discards_uncommitted_archive(self):
        entered = threading.Event()
        release = threading.Event()
        destroyed = threading.Event()
        closure_log = []
        calls = []
        self.target.parent.mkdir()
        self.target.write_bytes(b'previous mods')
        second_path = 'update/update.rpf'
        second_input = self.game.parent / installer.cn_dub_mod / second_path / 'x64' / 'movies'
        second_input.mkdir(parents=True)
        (second_input / 'sample.bik').touch()
        (self.game / second_path).write_bytes(b'second archive')
        self.patch_attributes(rpfs_to_install_static={
            'x64d.rpf': ['x64d.rpf/movies'],
            second_path: [second_path + '/x64/movies'],
        })

        def import_waiting(source, archive, enhanced, game, *, check_cancelled):
            calls.append(Path(archive).name)
            Path(archive).write_bytes(b'staged but incomplete')
            entered.set()
            if not release.wait(5):
                raise TimeoutError('test did not release the import')
            return 'imported'

        def destroy():
            closure_log.append(installer.LOG_PATH.read_bytes())
            destroyed.set()

        self.bridge.import2rpf = import_waiting
        close = _close_handler(SimpleNamespace(destroy=destroy))
        with patch.object(installer.os, 'cpu_count', return_value=1):
            self.assertTrue(installer.install_main(str(self.game), ['主角配音', '周边汉化']))
            try:
                self.assertTrue(entered.wait(5))
                self.assertFalse(close())
                self.assertFalse(close())
                self.assertFalse(destroyed.is_set())
                self.assertFalse(installer.uninstall_main(str(self.game)))
            finally:
                release.set()
            self.assertTrue(destroyed.wait(5))

        self.assertTrue(close())
        self.assertEqual(calls, ['x64d.rpf'])
        self.assertEqual(self.target.read_bytes(), b'previous mods')
        self.assertFalse((self.game / 'mods' / second_path).exists())
        self.assertEqual(list(self.target.parent.glob('.cndub-*')), [])
        self.assertIn('已取消安装', self.completed('cancelled')['message'])
        self.assertEqual(closure_log, [installer.LOG_PATH.read_bytes()])

    def test_idle_close_does_not_create_log_or_accept_another_operation(self):
        def destroy():
            self.fail('Idle close should be handled by the window backend')

        close = _close_handler(SimpleNamespace(destroy=destroy))
        self.assertTrue(close())
        self.assertFalse(installer.install_main(str(self.game)))
        self.assertFalse(installer.LOG_PATH.exists())
