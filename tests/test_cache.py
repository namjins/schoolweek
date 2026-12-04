import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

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

    def test_bad_cache_does_not_prevent_fresh_sync(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'snapshot.enc'
            path.write_bytes(b'bad data')
            original = dict(server.state)
            try:
                with patch.object(server, 'CACHE_FILE', str(path)), patch.object(server, 'read_secret', return_value='token'), patch.object(server, 'get_dashboard', return_value={'children': [], 'fetched_at': '2026-12-03'}):
                    server.load_secret_and_connect()
                    self.assertEqual(server.state['status'], 'connected')
                    self.assertEqual(server.read_cache('token')['children'], [])
            finally:
                server.state.clear()
                server.state.update(original)


if __name__ == '__main__':
    unittest.main()
