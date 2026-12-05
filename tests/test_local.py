import importlib.util
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import server

spec = importlib.util.spec_from_file_location('schoolweek_local', Path(__file__).resolve().parent.parent / 'run-local.py')
local = importlib.util.module_from_spec(spec)
spec.loader.exec_module(local)


class LocalSetupTests(unittest.TestCase):
    def setUp(self):
        profile = patch.object(local, 'canvas_user', return_value={'id': 7})
        self.profile = profile.start()
        self.addCleanup(profile.stop)

    def test_accepts_https_origin_and_rejects_unsafe_values(self):
        self.assertEqual(local.normalize_origin(' https://school.example.edu/ '), 'https://school.example.edu')
        for value in ('http://school.example.edu', 'https://user:secret@localhost', 'https://school.example.edu/path', 'https://school.example.edu:bad', 'https://school.example.edu/?x=1'):
            with self.subTest(value=value), self.assertRaises(ValueError): local.normalize_origin(value)

    def test_invalid_timezone_is_rejected(self):
        with self.assertRaises(ValueError):
            local.validate_config({'canvas_url':'https://school.example.edu', 'timezone':'Not_A_Real/Timezone'})

    def test_private_file_never_overwrites(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'token'
            local.create_private_file(path, 'synthetic-token')
            with self.assertRaises(FileExistsError): local.create_private_file(path, 'replacement')
            self.assertEqual(path.read_text(), 'synthetic-token')
            if os.name != 'nt': self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    @unittest.skipUnless(importlib.util.find_spec('cryptography'), 'cryptography is required')
    def test_token_rotation_preserves_encrypted_data_and_second_rotation(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            (folder / 'config.json').write_text(json.dumps({'canvas_url':'https://school.example.edu', 'timezone':'America/Denver'}))
            local.create_private_file(folder / 'canvas_token', 'old-token')
            private = folder / 'parent.enc'
            cache = folder / 'snapshot.enc'
            data = {'children': [], 'fetched_at': '2026-12-04'}
            settings = {'hidden': {'child': ['assignment']}, 'password': {'example':'value'}}
            with patch.object(server, 'TOKEN_FILE', str(folder / 'canvas_token')), patch.object(server, 'PRIVATE_FILE', str(private)), patch.object(server, 'CACHE_FILE', str(cache)), patch.object(server, 'ENCRYPTION_KEY_FILE', ''):
                server.write_private(settings)
                server.write_cache('old-token', data)
                with patch.object(local.getpass, 'getpass', return_value='new-token'):
                    local.replace_token(folder)
                self.assertEqual((folder / 'canvas_token').read_text(), 'new-token')
                self.assertEqual((folder / 'encryption_key').read_text(), 'old-token')
                with patch.object(server, 'ENCRYPTION_KEY_FILE', str(folder / 'encryption_key')):
                    self.assertEqual(server.read_private(), settings)
                    self.assertEqual(server.read_cache(server.read_encryption_secret()), data)
                    server.write_private(settings)
                    server.save_snapshot('new-token', data)
                    with patch.object(local.getpass, 'getpass', return_value='another-token'):
                        local.replace_token(folder)
                    self.assertEqual(server.read_private(), settings)
                    self.assertEqual(server.read_cache(server.read_encryption_secret()), data)

    @unittest.skipUnless(importlib.util.find_spec('cryptography'), 'cryptography is required')
    def test_bad_or_missing_original_token_does_not_change_data(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            (folder / 'config.json').write_text(json.dumps({'canvas_url':'https://school.example.edu', 'timezone':'America/Denver'}))
            token = folder / 'canvas_token'
            local.create_private_file(token, 'original')
            with patch.object(server, 'TOKEN_FILE', str(token)), patch.object(server, 'PRIVATE_FILE', str(folder / 'parent.enc')), patch.object(server, 'ENCRYPTION_KEY_FILE', ''):
                server.write_private({'hidden': {'child': ['item']}})
            token.unlink()
            with self.assertRaises(RuntimeError): local.replace_token(folder)
            with patch.object(local.getpass, 'getpass', return_value='wrong'):
                with self.assertRaises(ValueError): local.restore_token(folder)
            self.assertFalse(token.exists())
            with patch.object(local.getpass, 'getpass', return_value='original'):
                local.restore_token(folder)
            with patch.object(local.getpass, 'getpass', return_value='replacement'):
                local.replace_token(folder)
            self.assertEqual(token.read_text(), 'replacement')
            self.assertEqual((folder / 'encryption_key').read_text(), 'original')

    @unittest.skipUnless(importlib.util.find_spec('cryptography'), 'cryptography is required')
    def test_interrupted_replacement_keeps_old_token_and_usable_key(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            (folder / 'config.json').write_text(json.dumps({'canvas_url':'https://school.example.edu', 'timezone':'America/Denver'}))
            token = folder / 'canvas_token'
            local.create_private_file(token, 'original')
            with patch.object(server, 'TOKEN_FILE', str(token)), patch.object(server, 'PRIVATE_FILE', str(folder / 'parent.enc')), patch.object(server, 'ENCRYPTION_KEY_FILE', ''):
                server.write_private({'hidden': {'child': ['item']}})
            real_replace = local.replace_private_file
            def fail_token_write(path, contents):
                if path == token:
                    raise OSError('simulated interruption')
                real_replace(path, contents)
            with patch.object(local.getpass, 'getpass', return_value='replacement'), patch.object(local, 'replace_private_file', side_effect=fail_token_write):
                with self.assertRaises(OSError): local.replace_token(folder)
            self.assertEqual(token.read_text(), 'original')
            self.assertEqual((folder / 'encryption_key').read_text(), 'original')
            with patch.object(server, 'TOKEN_FILE', str(token)), patch.object(server, 'PRIVATE_FILE', str(folder / 'parent.enc')), patch.object(server, 'ENCRYPTION_KEY_FILE', str(folder / 'encryption_key')):
                self.assertEqual(server.read_private()['hidden'], {'child': ['item']})

    @unittest.skipUnless(importlib.util.find_spec('cryptography'), 'cryptography is required')
    def test_restore_lost_key_checks_original_before_writing(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            token = folder / 'canvas_token'
            token.write_text('original')
            with patch.object(server, 'TOKEN_FILE', str(token)), patch.object(server, 'PRIVATE_FILE', str(folder / 'parent.enc')), patch.object(server, 'ENCRYPTION_KEY_FILE', ''):
                server.write_private({'hidden': {'child': ['item']}})
            token.write_text('replacement')
            with patch.object(local.getpass, 'getpass', return_value='incorrect'):
                with self.assertRaises(ValueError): local.restore_key(folder)
            self.assertFalse((folder / 'encryption_key').exists())
            with patch.object(local.getpass, 'getpass', return_value='original'):
                local.restore_key(folder)
            self.assertEqual(token.read_text(), 'replacement')
            with patch.object(server, 'TOKEN_FILE', str(token)), patch.object(server, 'PRIVATE_FILE', str(folder / 'parent.enc')), patch.object(server, 'ENCRYPTION_KEY_FILE', str(folder / 'encryption_key')):
                self.assertEqual(server.read_private()['hidden'], {'child': ['item']})

    @unittest.skipUnless(importlib.util.find_spec('cryptography'), 'cryptography is required')
    def test_startup_cannot_overwrite_data_after_key_loss(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            token = folder / 'canvas_token'
            token.write_text('original')
            (folder / 'config.json').write_text(json.dumps({'canvas_url':'https://school.example.edu', 'timezone':'America/Denver'}))
            with patch.object(server, 'TOKEN_FILE', str(token)), patch.object(server, 'PRIVATE_FILE', str(folder / 'parent.enc')), patch.object(server, 'CACHE_FILE', str(folder / 'snapshot.enc')), patch.object(server, 'ENCRYPTION_KEY_FILE', ''):
                server.write_private({'hidden': {'child': ['item']}})
                server.write_cache('original', {'children': [], 'fetched_at':'2026-12-04'})
            before = {name: (folder / name).read_bytes() for name in ('parent.enc', 'snapshot.enc')}
            token.write_text('replacement')  # Simulates a lost encryption_key after rotation.
            with patch.object(sys, 'argv', ['run-local.py']), patch.object(local.subprocess, 'call') as start:
                with self.assertRaisesRegex(ValueError, 'Saved data could not be opened'):
                    local.run_personal(folder)
                start.assert_not_called()
            for name, contents in before.items(): self.assertEqual((folder / name).read_bytes(), contents)

    def test_incomplete_setup_does_not_prompt_over_existing_saved_data(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            (folder / 'parent.enc').write_bytes(b'preserve')
            with patch.object(sys, 'argv', ['run-local.py']), patch('builtins.input') as prompt:
                with self.assertRaisesRegex(RuntimeError, 'Saved personal data exists'):
                    local.run_personal(folder)
                prompt.assert_not_called()
            self.assertEqual((folder / 'parent.enc').read_bytes(), b'preserve')

    @unittest.skipUnless(importlib.util.find_spec('cryptography'), 'cryptography is required')
    def test_invalid_snapshot_is_preserved_and_can_be_set_aside(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            token = folder / 'canvas_token'
            token.write_text('original')
            (folder / 'config.json').write_text(json.dumps({'canvas_url':'https://school.example.edu', 'timezone':'America/Denver'}))
            with patch.object(server, 'CACHE_FILE', str(folder / 'snapshot.enc')):
                server.write_cache('original', {'wrong_shape': True})
            original = (folder / 'snapshot.enc').read_bytes()
            with patch.object(sys, 'argv', ['run-local.py']), patch.object(local.subprocess, 'call') as start:
                with self.assertRaisesRegex(ValueError, 'Saved data could not be opened'):
                    local.run_personal(folder)
                start.assert_not_called()
            with patch('builtins.input', return_value=''):
                local.set_aside_cache(folder)
            self.assertEqual((folder / 'snapshot.enc').read_bytes(), original)
            with patch('builtins.input', return_value='SET ASIDE'):
                local.set_aside_cache(folder)
            self.assertFalse((folder / 'snapshot.enc').exists())
            backups = list(folder.glob('snapshot-backup-*.enc'))
            self.assertEqual(len(backups), 1)
            self.assertEqual(backups[0].read_bytes(), original)

    def test_config_recovery_validates_before_overwrite(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            config = folder / 'config.json'
            config.write_text('original config')
            with patch('builtins.input', side_effect=['https://school.example.edu', 'bad zone']):
                with self.assertRaises(ValueError): local.recover_config(folder)
            self.assertEqual(config.read_text(), 'original config')
            with patch('builtins.input', side_effect=['https://school.example.edu', 'America/Denver']):
                local.recover_config(folder)
            self.assertEqual(json.loads(config.read_text())['timezone'], 'America/Denver')

    def test_recovery_and_replacement_keep_bound_origin_and_account(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            origin = 'https://school.example.edu'
            token = folder / 'canvas_token'
            token.write_text('original')
            binding = local.verify_account(origin, 'original')
            (folder / 'canvas-account.json').write_text(json.dumps(binding))
            self.profile.reset_mock()
            with patch('builtins.input', return_value='https://other.example.edu'), self.assertRaisesRegex(ValueError, 'different installation'):
                local.recover_config(folder)
            self.profile.assert_not_called()
            with patch('builtins.input', side_effect=['https://SCHOOL.example.edu:443', 'America/Denver']):
                local.recover_config(folder)
            self.profile.return_value = {'id': 8}
            with patch.object(local.getpass, 'getpass', return_value='replacement'), self.assertRaisesRegex(ValueError, 'another Canvas account'):
                local.replace_token(folder)
            self.assertEqual(token.read_text(), 'original')
            self.assertEqual(local.read_account(folder), binding)
            self.assertFalse((folder / 'encryption_key').exists())

    def test_start_fresh_keeps_backup_and_requires_confirmation(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory) / 'schoolweek'
            folder.mkdir()
            (folder / 'canvas_token').write_text('synthetic-token')
            with patch('builtins.input', return_value=''):
                local.start_fresh(folder)
            self.assertTrue(folder.exists())
            with patch('builtins.input', return_value='START FRESH'):
                local.start_fresh(folder)
            self.assertFalse(folder.exists())
            backups = list(Path(directory).glob('schoolweek-backup-*'))
            self.assertEqual(len(backups), 1)
            self.assertEqual((backups[0] / 'canvas_token').read_text(), 'synthetic-token')

    def test_refuses_recovery_while_dashboard_port_in_use(self):
        with socket.socket() as occupied:
            occupied.bind(('127.0.0.1', 0))
            occupied.listen()
            port = str(occupied.getsockname()[1])
            with patch.dict(os.environ, {'SCHOOLWEEK_PORT': port}), self.assertRaises(RuntimeError):
                with local.dashboard_stopped():
                    self.fail('Should not acquire an occupied port')

    def test_personal_installation_cannot_be_opened_twice(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory) / 'schoolweek'
            with local.personal_lock(folder):
                with self.assertRaises(RuntimeError):
                    with local.personal_lock(folder):
                        self.fail('Should not acquire an occupied installation lock')
            with local.personal_lock(folder):
                pass

    @unittest.skipUnless(importlib.util.find_spec('cryptography'), 'cryptography is required')
    def test_replacement_command_refuses_insecure_non_terminal_input(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory) / 'personal'
            folder.mkdir()
            (folder / 'config.json').write_text(json.dumps({'canvas_url':'https://school.example.edu', 'timezone':'America/Denver'}))
            local.create_private_file(folder / 'canvas_token', 'old-synthetic-secret')
            env = dict(os.environ, SCHOOLWEEK_LOCAL_DATA_DIR=str(folder), SCHOOLWEEK_PORT='0')
            result = subprocess.run([sys.executable, str(Path(__file__).resolve().parent.parent / 'run-local.py'), '--replace-token'], input='new-synthetic-secret\n', text=True, capture_output=True, env=env, timeout=10)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('Cannot hide token input', result.stderr)
            self.assertNotIn('new-synthetic-secret', result.stdout + result.stderr)
            self.assertEqual((folder / 'canvas_token').read_text(), 'old-synthetic-secret')
            self.assertFalse((folder / 'encryption_key').exists())

    @unittest.skipIf(os.name == 'nt', 'PTY test requires a Unix terminal')
    @unittest.skipUnless(importlib.util.find_spec('cryptography'), 'cryptography is required')
    def test_interactive_replacement_keeps_saved_settings_and_hides_input(self):
        import pty
        import select
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory) / 'personal'
            folder.mkdir()
            token = folder / 'canvas_token'
            local.create_private_file(token, 'old-synthetic-secret')
            (folder / 'config.json').write_text(json.dumps({'canvas_url':'https://school.example.edu', 'timezone':'America/Denver'}))
            with patch.object(server, 'TOKEN_FILE', str(token)), patch.object(server, 'PRIVATE_FILE', str(folder / 'parent.enc')), patch.object(server, 'ENCRYPTION_KEY_FILE', ''):
                server.write_private({'hidden': {'child': ['item']}})
            pid, terminal = pty.fork()
            if pid == 0:
                env = dict(os.environ, SCHOOLWEEK_LOCAL_DATA_DIR=str(folder), SCHOOLWEEK_PORT='0')
                launcher = str(Path(__file__).resolve().parent.parent / 'run-local.py')
                code = "import runpy, canvas_connection, sys; canvas_connection.canvas_user = lambda *args: {'id': 7}; sys.argv.pop(0); runpy.run_path(sys.argv[0], run_name='__main__')"
                os.execve(sys.executable, [sys.executable, '-c', code, launcher, '--replace-token'], env)
            output = b''
            sent = False
            status = None
            try:
                deadline = time.monotonic() + 10
                while time.monotonic() < deadline:
                    if select.select([terminal], [], [], 0.1)[0]:
                        try:
                            output += os.read(terminal, 8192)
                        except OSError:
                            pass
                    if not sent and b'New Canvas token' in output:
                        os.write(terminal, b'new-synthetic-secret\n')
                        sent = True
                    finished, child_status = os.waitpid(pid, os.WNOHANG)
                    if finished:
                        status = child_status
                        break
                if status is None:
                    os.kill(pid, 9)
                    os.waitpid(pid, 0)
                    self.fail('Interactive replacement timed out')
            finally:
                os.close(terminal)
            self.assertTrue(sent)
            self.assertEqual(os.waitstatus_to_exitcode(status), 0, output.decode(errors='replace'))
            self.assertNotIn(b'new-synthetic-secret', output)
            self.assertEqual(token.read_text(), 'new-synthetic-secret')
            with patch.object(server, 'TOKEN_FILE', str(token)), patch.object(server, 'PRIVATE_FILE', str(folder / 'parent.enc')), patch.object(server, 'ENCRYPTION_KEY_FILE', str(folder / 'encryption_key')):
                self.assertEqual(server.read_private()['hidden'], {'child': ['item']})

if __name__ == '__main__': unittest.main()
