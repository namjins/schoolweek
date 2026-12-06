"""Check the macOS data-removal helper without touching the real home folder."""

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest


class MacUninstallDataTests(unittest.TestCase):
    def test_busy_data_is_kept_and_unlocked_data_can_be_removed(self):
        perl = os.environ.get('SCHOOLWEEK_MAC_TEST_PERL')
        if not perl:
            if sys.platform != 'darwin':
                self.skipTest('Requires macOS system Perl or SCHOOLWEEK_MAC_TEST_PERL')
            perl = '/usr/bin/perl'

        with tempfile.TemporaryDirectory(prefix='schoolweek-mac-uninstall-') as directory:
            home = Path(directory).resolve()
            config = home / '.config'
            active = config / 'schoolweek-local'
            backup = config / 'schoolweek-local-backup-0123fedcba98'
            unrelated = config / 'schoolweek-local-backup-keep-0123fedcba98'
            for folder in (active, backup, unrelated):
                folder.mkdir(parents=True)
                (folder / 'synthetic.txt').write_text('fixture', encoding='utf-8')

            def perl_path(path):
                if sys.platform == 'win32':
                    # Git for Windows Perl uses MSYS paths.
                    return '/' + path.drive[0].lower() + path.as_posix()[2:]
                return str(path)

            lock = config / '.schoolweek-local.lock'
            ready = home / 'ready'
            if sys.platform == 'win32':
                locker = 'open my $f, ">>", $ARGV[0] or die $!; flock($f, LOCK_EX) or die $!; open my $r, ">", $ARGV[1] or die $!; close $r; sleep 60;'
                hold_command = [perl, '-MFcntl=LOCK_EX', '-e', locker, perl_path(lock), perl_path(ready)]
            else:
                locker = 'import fcntl, pathlib, sys, time\nwith open(sys.argv[1], "a+b") as lock:\n fcntl.flock(lock, fcntl.LOCK_EX)\n pathlib.Path(sys.argv[2]).touch()\n time.sleep(60)'
                hold_command = [sys.executable, '-c', locker, str(lock), str(ready)]
            holder = subprocess.Popen(hold_command)
            helper = Path(__file__).resolve().parent.parent / 'packaging/macos-uninstall-data.pl'
            command = [perl, perl_path(helper), perl_path(home)]
            try:
                deadline = time.monotonic() + 5
                while not ready.exists() and holder.poll() is None and time.monotonic() < deadline:
                    time.sleep(0.05)
                self.assertTrue(ready.exists(), 'test data lock was not acquired')
                held = subprocess.run(command, capture_output=True, text=True, timeout=10)
                self.assertNotEqual(held.returncode, 0)
                self.assertIn('Schoolweek data is in use', held.stderr)
                self.assertTrue((active / 'synthetic.txt').exists())
                self.assertTrue((backup / 'synthetic.txt').exists())
            finally:
                if holder.poll() is None:
                    holder.terminate()
                holder.wait(timeout=5)

            subprocess.run(command, check=True, timeout=10)
            self.assertFalse(active.exists())
            self.assertFalse(backup.exists())
            self.assertTrue((unrelated / 'synthetic.txt').exists())
            self.assertTrue(lock.exists())
