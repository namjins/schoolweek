import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


class GuidedSetupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.dir = Path(self.temp.name)
        shutil.copy(Path(__file__).resolve().parent.parent / 'setup.sh', self.dir / 'setup.sh')
        self.bin = self.dir / 'bin'
        self.bin.mkdir()
        self.make_script(self.bin / 'docker', '#!/bin/sh\nexit 0\n')
        self.make_script(self.dir / 'setup-docker-token.sh', '#!/bin/sh\nprintf synthetic > "$SCHOOLWEEK_SECRET_PATH"\n')
        self.make_script(self.dir / 'setup-parent-password.sh', '#!/bin/sh\nexit 0\n')
        self.env = dict(os.environ, PATH=str(self.bin) + os.pathsep + os.environ['PATH'], SCHOOLWEEK_SECRET_PATH=str(self.dir / 'token'))
        for name in ('SCHOOLWEEK_CANVAS_URL', 'SCHOOLWEEK_LAN_IP', 'SCHOOLWEEK_TIMEZONE', 'SCHOOLWEEK_PORT',
                     'COMPOSE_FILE', 'COMPOSE_PROJECT_NAME', 'COMPOSE_ENV_FILES', 'COMPOSE_DISABLE_ENV_FILE'):
            self.env.pop(name, None)

    def tearDown(self): self.temp.cleanup()

    @staticmethod
    def make_script(path, text):
        path.write_text(text)
        path.chmod(0o700)

    def run_setup(self, answers):
        return subprocess.run(['sh', str(self.dir / 'setup.sh')], input=answers, text=True, capture_output=True, env=self.env)

    def test_setup_writes_settings_without_secret(self):
        result = self.run_setup('https://school.example.edu\n192.168.1.12\nAmerica/New_York\n')
        self.assertEqual(result.returncode, 0, result.stderr)
        config = (self.dir / '.env').read_text()
        self.assertRegex(config, r'COMPOSE_PROJECT_NAME=schoolweek-[0-9a-f]{24}\n')
        self.assertIn('SCHOOLWEEK_CANVAS_URL=https://school.example.edu', config)
        self.assertIn('SCHOOLWEEK_TIMEZONE=America/New_York', config)
        self.assertNotIn('synthetic', config)
        self.assertEqual((self.dir / 'token').read_text(), 'synthetic')

    def test_does_not_overwrite_existing_configuration_or_secret(self):
        (self.dir / '.env').write_text('existing configuration')
        (self.dir / 'token').write_text('existing token')
        result = self.run_setup('')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual((self.dir / '.env').read_text(), 'existing configuration')
        self.assertEqual((self.dir / 'token').read_text(), 'existing token')

    def test_requires_confirmation_before_reusing_existing_token(self):
        (self.dir / 'token').write_text('existing token')
        result = self.run_setup('https://school.example.edu\n192.168.1.12\nAmerica/New_York\nNO\n')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual((self.dir / 'token').read_text(), 'existing token')
        self.assertFalse((self.dir / '.env').exists())

    def test_rejects_invalid_timezone_before_creating_secret(self):
        result = self.run_setup('https://school.example.edu\n192.168.1.12\nNot_A_Real/Timezone\n')
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.dir / 'token').exists())
        self.assertFalse((self.dir / '.env').exists())

    def test_rejects_environment_overrides(self):
        for name in ('SCHOOLWEEK_CANVAS_URL', 'COMPOSE_FILE', 'COMPOSE_PROJECT_NAME', 'COMPOSE_ENV_FILES', 'COMPOSE_DISABLE_ENV_FILE'):
            with self.subTest(name=name):
                self.env[name] = 'override'
                result = self.run_setup('')
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(name, result.stderr)
                self.assertFalse((self.dir / 'token').exists())
                self.env.pop(name)

    def test_reuses_matching_existing_token_only_after_confirmation(self):
        (self.dir / 'token').write_text('existing token')
        result = self.run_setup('https://school.example.edu\n192.168.1.12\nAmerica/New_York\nYES\n')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.dir / 'token').read_text(), 'existing token')
        config = (self.dir / '.env').read_text()
        copied, = self.dir.glob('install.*/canvas_token')
        self.assertIn(f"SCHOOLWEEK_SECRET_PATH='{copied}'", config)
        self.assertEqual(copied.read_text(), 'existing token')

    def test_rejects_invalid_canvas_host_before_creating_secret(self):
        result = self.run_setup('https://school..example.edu\n')
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.dir / 'token').exists())
        self.assertFalse((self.dir / '.env').exists())

    def test_rejects_public_or_invalid_ip_before_creating_secret(self):
        result = self.run_setup('https://school.example.edu\n8.8.8.8\n')
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.dir / '.env').exists())
        self.assertFalse((self.dir / 'token').exists())

if __name__ == '__main__': unittest.main()
