import json
import tempfile
import threading
import unittest
import subprocess
import sys
import time
from pathlib import Path
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from unittest.mock import patch

import server

try:
    import cryptography  # noqa: F401
except ImportError:
    cryptography = None


@unittest.skipUnless(cryptography, 'cryptography is required')
class ParentControlsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.private = Path(self.tmp.name) / 'parent.enc'
        self.patchers = [patch.object(server, 'PRIVATE_FILE', str(self.private)), patch.object(server, 'TOKEN_FILE', '/test/token'), patch.object(server, 'read_secret', return_value='test-secret')]
        for p in self.patchers: p.start()
        self.old_state = dict(server.state)
        server.state['data'] = {'children': [{'id': '1', 'assignments': [{'course_id': '2', 'id': '3'}]}, {'id': '4', 'assignments': [{'course_id': '2', 'id': '3'}]}]}
        salt = bytes(range(16))
        server.write_private({'hidden': {}, 'password': {'salt': salt.hex(), 'hash': server.password_hash('correct-password', salt)}})
        server.failed_attempts.clear()
        self.http = ThreadingHTTPServer(('127.0.0.1', 0), server.Handler)
        self.thread = threading.Thread(target=self.http.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.http.shutdown()
        self.http.server_close()
        self.thread.join()
        server.state.clear()
        server.state.update(self.old_state)
        for p in reversed(self.patchers): p.stop()
        self.tmp.cleanup()

    def request(self, method, path, body=None, origin=True):
        port = self.http.server_port
        conn = HTTPConnection('127.0.0.1', port)
        headers = {'Origin': f'http://127.0.0.1:{port}' if origin else 'http://evil.example'}
        conn.request(method, path, json.dumps(body) if body is not None else None, headers)
        response = conn.getresponse()
        raw = response.read()
        self.assertEqual(response.getheader('Content-Length'), str(len(raw)))
        try: parsed = json.loads(raw)
        except json.JSONDecodeError: parsed = raw.decode()
        result = response.status, parsed
        conn.close()
        return result

    def test_authentication_persistence_student_isolation_and_restore(self):
        key = '["2","3"]'
        body = {'student': '1', 'keys': [key], 'action': 'hide', 'password': 'wrong-password'}
        self.assertEqual(self.request('POST', '/api/hidden', body)[0], 403)
        hidden_settings = self.request('GET', '/api/hidden')[1]
        self.assertEqual(hidden_settings['hidden'], {})
        self.assertEqual(hidden_settings['max_keys'], server.MAX_HIDE_KEYS)
        body['password'] = 'correct-password'
        self.assertEqual(self.request('POST', '/api/hidden', body, False)[0], 403)
        self.assertEqual(self.request('POST', '/api/hidden', body)[0], 200)
        self.assertEqual(server.read_private()['hidden'], {'1': [key]})
        self.assertNotIn(b'correct-password', self.private.read_bytes())
        self.assertNotIn(key.encode(), self.private.read_bytes())
        self.assertEqual(self.request('GET', '/api/hidden')[1]['hidden'], {'1': [key]})
        body['action'] = 'unhide'
        self.assertEqual(self.request('POST', '/api/hidden', body)[0], 200)
        self.assertEqual(server.read_private()['hidden']['1'], [])

    def test_set_four_character_pin_preserves_hidden_items(self):
        settings = server.read_private()
        settings['hidden'] = {'1': ['[\"2\",\"3\"]']}
        server.write_private(settings)
        with patch.object(server.getpass, 'getpass', side_effect=['a123', 'a123']):
            server.setup_parent_password()
        settings = server.read_private()
        self.assertEqual(settings['hidden']['1'], ['[\"2\",\"3\"]'])
        self.assertEqual(settings['password']['hash'], server.password_hash('a123', bytes.fromhex(settings['password']['salt'])))

    def test_docker_rotation_can_recover_choices_or_archive_them_and_reset(self):
        former = server.read_private()
        former['hidden'] = {'1': ['example']}
        server.write_private(former)
        with patch.object(server, 'ORIGIN_FILE', str(self.private.with_name('canvas-origin'))), \
                patch.object(server, 'canvas_user', return_value={'id': 1}) as profile, \
                patch.object(server, 'read_secret', return_value='new-key'):
            with self.assertRaisesRegex(server.CanvasOriginError, 'original token'):
                server.verify_docker_account('new-key')
            profile.assert_not_called()
            self.assertFalse(self.private.with_name('canvas-account.json').exists())
            server.verify_docker_account('test-secret')
            with patch('builtins.input', return_value='RECOVER'), patch.object(server, 'hidden_input', return_value='wrong'):
                with self.assertRaises(ValueError):
                    server.recover_parent_settings()
            self.assertEqual(list(self.private.parent.glob('parent-backup-*')), [])
            with patch('builtins.input', return_value='RECOVER'), patch.object(server, 'hidden_input', return_value='test-secret'):
                server.recover_parent_settings()
            self.assertEqual(server.read_private(), former)
            backup, = self.private.parent.glob('parent-backup-*')
            with patch('builtins.input', return_value='RESET'), patch.object(server, 'hidden_input', side_effect=['5678', '5678']):
                server.recover_parent_settings()
            self.assertEqual(server.read_private()['hidden'], {})
            self.assertNotEqual(server.read_private()['password'], former['password'])
            self.assertEqual(len(list(self.private.parent.glob('parent-backup-*'))), 2)
            self.private.unlink()
            self.assertEqual(self.request('GET', '/api/hidden')[0], 503)
            with patch('builtins.input', return_value='RECOVER'), patch.object(server, 'hidden_input', return_value='test-secret'):
                server.recover_parent_settings(backup.name)
            self.assertEqual(server.read_private(), former)

    def test_rejects_assignments_not_belonging_to_student(self):
        body = {'student': '1', 'keys': ['["2","999"]'], 'action': 'hide', 'password': 'correct-password'}
        self.assertEqual(self.request('POST', '/api/hidden', body)[0], 400)
        self.assertEqual(server.read_private()['hidden'], {})

    @unittest.skipIf(server.fcntl is None, 'This cross-process test uses Unix flock')
    def test_parent_settings_lock_is_shared_between_processes(self):
        lock = str(self.private.with_suffix('.lock'))
        code = ("import fcntl,sys,time; f=open(sys.argv[1], 'a+b'); "
                "fcntl.flock(f, fcntl.LOCK_EX); print('locked', flush=True); time.sleep(0.6)")
        proc = subprocess.Popen([sys.executable, '-c', code, lock], stdout=subprocess.PIPE, text=True)
        try:
            self.assertEqual(proc.stdout.readline().strip(), 'locked')
            start = time.monotonic()
            with server.locked_private():
                elapsed = time.monotonic() - start
            self.assertGreater(elapsed, 0.25)
        finally:
            proc.wait(timeout=5)
            proc.stdout.close()

    def test_windows_lock_branch_locks_and_unlocks_one_byte(self):
        class FakeMsvcrt:
            LK_LOCK = 1
            LK_UNLCK = 2
            def __init__(self): self.calls = []
            def locking(self, fd, mode, length): self.calls.append((mode, length))
        fake = FakeMsvcrt()
        with patch.object(server, 'fcntl', None), patch.object(server, 'msvcrt', fake, create=True):
            with server.locked_private():
                pass
        self.assertEqual(fake.calls, [(fake.LK_LOCK, 1), (fake.LK_UNLCK, 1)])

    def test_invalid_hidden_request_does_not_change_canvas_state(self):
        server.state.update(status='connected', error='')
        self.assertEqual(self.request('POST', '/api/hidden', {'action': 'hide'})[0], 400)
        self.assertEqual(server.state['status'], 'connected')
        self.assertEqual(server.state['error'], '')

    def test_rate_limit_and_corrupted_data_are_not_overwritten(self):
        body = {'student': '1', 'keys': ['["2","3"]'], 'action': 'hide', 'password': 'wrong'}
        for _ in range(5): self.assertEqual(self.request('POST', '/api/hidden', body)[0], 403)
        self.assertEqual(self.request('POST', '/api/hidden', body)[0], 429)
        self.private.write_bytes(b'corrupted')
        self.assertEqual(self.request('GET', '/api/hidden')[0], 503)
        self.assertEqual(self.private.read_bytes(), b'corrupted')

if __name__ == '__main__': unittest.main()
