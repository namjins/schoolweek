import importlib.util
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch
from urllib.error import URLError

import server


@unittest.skipUnless(importlib.util.find_spec('cryptography'), 'cryptography is installed in Docker')
class EncryptedCacheTests(unittest.TestCase):
    def test_round_trip_tampering_and_token_change(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'snapshot.enc'
            data = {'children': [{'name': 'private-name'}], 'fetched_at': '2026-12-03T00:00:00Z'}
            with patch.object(server, 'CACHE_FILE', str(path)):
                self.assertIsNone(server.read_cache('token-a'))
                server.write_cache('token-a', data)
                raw = path.read_bytes()
                self.assertNotIn(b'private-name', raw)
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                self.assertEqual(server.read_cache('token-a'), data)
                with self.assertRaises(ValueError): server.read_cache('token-b')
                path.write_bytes(raw[:-1] + bytes([raw[-1] ^ 1]))
                with self.assertRaises(ValueError): server.read_cache('token-a')

    def test_token_change_archives_old_snapshot_before_fresh_sync(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'snapshot.enc'
            old = {'children': [{'name': 'old student'}], 'fetched_at': '2026-12-02'}
            original = dict(server.state)
            try:
                with patch.object(server, 'CACHE_FILE', str(path)), patch.object(server, 'read_secret', return_value='token'), patch.object(server, 'get_dashboard', return_value={'children': [], 'fetched_at': '2026-12-03'}):
                    server.write_cache('old-token', old)
                    server.load_secret_and_connect()
                    self.assertEqual(server.state['status'], 'connected')
                    self.assertEqual(server.read_cache('token')['children'], [])
                    archive, = Path(directory).glob('snapshot-backup-*.enc')
                    self.assertIn(archive.name, server.state['cache_warning'])
                    with patch.object(server, 'CACHE_FILE', str(archive)):
                        self.assertEqual(server.read_cache('old-token'), old)
                    active_bytes = path.read_bytes()
                    archive_bytes = archive.read_bytes()
                    with patch.object(server.getpass, 'getpass', return_value='old-token'), redirect_stdout(io.StringIO()) as recovered:
                        server.recover_snapshot(archive.name)
                    self.assertEqual(json.loads(recovered.getvalue()), old)
                    self.assertEqual(path.read_bytes(), active_bytes)
                    self.assertEqual(archive.read_bytes(), archive_bytes)
            finally:
                server.state.clear()
                server.state.update(original)

    def test_archive_failure_keeps_the_original_snapshot(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'snapshot.enc'
            path.write_bytes(b'old snapshot')
            with patch.dict(server.state), patch.object(server, 'CACHE_FILE', str(path)), \
                    patch.object(Path, 'rename', side_effect=PermissionError('unavailable')), \
                    patch.object(server, 'write_cache') as write:
                server.save_snapshot('token', {'children': []})
                write.assert_not_called()
                self.assertEqual(path.read_bytes(), b'old snapshot')
                self.assertIn('Could not save', server.state['cache_warning'])

    def test_uncommitted_refresh_cannot_reload_the_old_snapshot(self):
        old = {'children': [{'name': 'Old student'}], 'fetched_at': '2026-12-02'}
        updated = {'children': [], 'fetched_at': '2026-12-03'}
        with tempfile.TemporaryDirectory() as directory, patch.dict(server.state, token='', data=None), \
                patch.object(server, 'CACHE_FILE', str(Path(directory) / 'snapshot.enc')), \
                patch.object(server, 'read_secret', return_value='test-token'):
            server.write_cache('test-token', old)
            with patch.object(server, 'get_dashboard', return_value=updated), patch.object(server, 'write_cache', side_effect=OSError('disk full')):
                server.refresh_dashboard('test-token')
            self.assertEqual(server.read_cache('test-token'), old)
            self.assertEqual(server.state['data'], updated)
            self.assertTrue(server.snapshot_pending().exists())
            server.state.update(token='', data=None)
            with patch.object(server, 'get_dashboard', side_effect=OSError('offline')):
                server.load_secret_and_connect()
            self.assertIsNone(server.state['data'])
            with patch.object(server, 'get_dashboard', return_value=updated):
                server.load_secret_and_connect()
            self.assertFalse(server.snapshot_pending().exists())
            self.assertEqual(server.read_cache('test-token'), updated)

    def test_refused_first_connection_leaves_the_old_snapshot_available_after_restart(self):
        old = {'children': [{'id': '1', 'assignments': []}], 'fetched_at': '2026-12-02'}
        with tempfile.TemporaryDirectory() as directory, patch.dict(server.state, token='', data=None), \
                patch.object(server, 'CACHE_FILE', str(Path(directory) / 'snapshot.enc')), \
                patch.object(server, 'read_secret', return_value='test-token'), \
                patch.object(server.canvas_opener, 'open', side_effect=URLError(ConnectionRefusedError())):
            server.write_cache('test-token', old)
            for _ in range(2):
                server.state.update(token='', data=None)
                server.load_secret_and_connect()
                self.assertEqual(server.state['data'], old)
                self.assertFalse(server.snapshot_pending().exists())


if __name__ == '__main__':
    unittest.main()
