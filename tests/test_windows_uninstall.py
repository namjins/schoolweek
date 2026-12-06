"""Exercise the compiled uninstaller against a disposable Windows installation."""

import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4


ROOT = Path(__file__).resolve().parent.parent
SILENT = ['/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART']


@unittest.skipUnless(sys.platform == 'win32', 'Windows installer tests')
class WindowsUninstallTests(unittest.TestCase):
    def test_rejected_tray_icon_never_reports_ready(self):
        try:
            from infi.systray import traybar
        except ImportError:
            self.skipTest('The Windows tray library is not installed')
        from schoolweek_desktop import create_tray

        root = Mock()
        with patch.object(traybar, 'Shell_NotifyIcon', return_value=0) as notify:
            with self.assertRaisesRegex(RuntimeError, 'did not create the tray icon'):
                create_tray(root, Mock(), Mock(), Mock(), Mock())
        self.assertEqual(notify.call_args_list[0].args[0], traybar.NIM_ADD)
        root.after.assert_not_called()

    def test_active_window_and_tray_quit_and_busy_data_aborts(self):
        compiler = os.environ.get('SCHOOLWEEK_ISCC') or shutil.which('ISCC.exe')
        if not compiler:
            self.skipTest('Set SCHOOLWEEK_ISCC to the Inno Setup compiler')
        for mode in ('window', 'tray', 'busy'):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory(prefix='schoolweek-uninstall-test-') as directory:
                self.check_uninstall(compiler, Path(directory), mode)

    def check_uninstall(self, compiler, fixture, mode):
        installed = fixture / 'installed'
        app_data = fixture / 'user-data'
        schoolweek_data = app_data / 'Schoolweek'
        backup = app_data / 'Schoolweek-backup-0123fedcba98'
        unrelated = app_data / 'Schoolweek-backup-keep-0123fedcba98'
        for folder in (schoolweek_data, backup, unrelated):
            folder.mkdir(parents=True)
            (folder / 'synthetic.txt').write_text('fixture', encoding='utf-8')
        payload = fixture / 'payload'
        (payload / '_internal').mkdir(parents=True)
        (payload / 'Schoolweek.exe').write_bytes(b'test')
        (payload / '_internal' / 'test.dll').write_bytes(b'test')

        # Give every fixture its own paths, registry names, and quit signals.
        identifier = uuid4().hex
        running = rf'Local\Schoolweek.Test.Running.{identifier}'
        quit_event = rf'Local\Schoolweek.Test.Quit.{identifier}'
        script = (ROOT / 'packaging/windows.iss').read_text(encoding='utf-8')
        script = re.sub(r'(?ms)^\[Icons\][^\[]*', '', script)
        replacements = {
            'AppId=org.schoolweek.desktop': f'AppId=org.schoolweek.test.{identifier}',
            r'DefaultDirName={localappdata}\Programs\Schoolweek': f'DefaultDirName={installed}',
            r'SetupIconFile=..\assets\schoolweek.ico': f'SetupIconFile={ROOT / "assets/schoolweek.ico"}',
            '{localappdata}\\': str(app_data) + '\\',
            r'Local\Schoolweek.Desktop.Running': running,
            r'Local\Schoolweek.Desktop.Quit': quit_event,
            "RunKey, 'Schoolweek'": f"RunKey, 'SchoolweekTest{identifier}'",
            'DeleteData := False;': f'DeleteData := {mode != "window"};',
        }
        for before, after in replacements.items():
            self.assertIn(before, script)
            script = script.replace(before, after)
        iss = fixture / 'fixture.iss'
        iss.write_text(script, encoding='utf-8-sig')

        subprocess.run([compiler, '/Qp', f'/DBuildDir={payload}', f'/O{fixture}', iss], check=True, timeout=30)
        setup = fixture / 'Schoolweek-Windows-Setup.exe'
        subprocess.run([setup, *SILENT], check=True, timeout=30)
        uninstaller = installed / 'unins000.exe'
        locked = installed / '_internal' / 'test.dll'
        ready = fixture / 'ready'
        env = {**os.environ, 'PYTHONPATH': str(ROOT), 'PYTHONDONTWRITEBYTECODE': '1'}
        child = subprocess.Popen([sys.executable, __file__, '--fixture', mode, schoolweek_data,
                                  locked, ready, running, quit_event], env=env)
        try:
            deadline = time.monotonic() + 10
            while not ready.exists() and child.poll() is None and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertTrue(ready.exists(), 'fixture failed to start')
            result = subprocess.run([uninstaller, *SILENT], timeout=20)
            if mode == 'busy':
                self.assertNotEqual(result.returncode, 0)
                self.assertTrue((schoolweek_data / 'synthetic.txt').exists())
                self.assertTrue((backup / 'synthetic.txt').exists())
                self.assertTrue(locked.exists())
                self.assertTrue(uninstaller.exists())
                self.assertIsNone(child.poll())
                child.terminate()
                child.wait(timeout=5)
                subprocess.run([uninstaller, *SILENT], check=True, timeout=20)
            else:
                self.assertEqual(result.returncode, 0)
                self.assertEqual(child.wait(timeout=5), 0)
            self.assertFalse((installed / 'Schoolweek.exe').exists())
            self.assertFalse((installed / '_internal').exists())
            self.assertEqual(schoolweek_data.exists(), mode == 'window')
            self.assertEqual(backup.exists(), mode == 'window')
            self.assertTrue((unrelated / 'synthetic.txt').exists())
            if mode != 'window':
                # Inno's first process returns before its worker closes the data lock.
                lock = app_data / '.Schoolweek.lock'
                deadline = time.monotonic() + 10
                while lock.exists() and time.monotonic() < deadline:
                    time.sleep(0.05)
                self.assertFalse(lock.exists(), 'uninstaller did not release the data lock')
        finally:
            if child.poll() is None:
                child.terminate()
                child.wait(timeout=5)


def run_fixture(mode, data, locked, ready, running, quit_event):
    if mode == 'busy':
        from schoolweek_app import local

        with local.personal_lock(Path(data)):
            Path(ready).touch()
            time.sleep(60)
        return

    import tkinter as tk
    import schoolweek_desktop as desktop

    desktop.WINDOWS_RUNNING_MUTEX = running
    desktop.WINDOWS_QUIT_EVENT = quit_event
    root = tk.Tk()
    root.title('Schoolweek uninstall test')
    root.geometry('1x1+0+0')
    desktop.watch_for_windows_uninstall(root, root.destroy)
    cleanup = None
    if mode == 'tray':
        from infi.systray import traybar

        # Hosted runners may have no Explorer taskbar. Keep the native window
        # and shutdown signal while standing in for successful icon registration.
        with patch.object(traybar, 'Shell_NotifyIcon', return_value=1):
            cleanup = desktop.create_tray(root, root.deiconify, lambda: None, root.destroy, root.deiconify)
        root.withdraw()
    try:
        # A normal Windows file handle excludes deletion while the app is open.
        with open(locked, 'rb'):
            root.after(50, Path(ready).touch)
            root.mainloop()
    finally:
        if cleanup:
            cleanup()


if __name__ == '__main__':
    if sys.argv[1:2] == ['--fixture']:
        run_fixture(*sys.argv[2:])
    else:
        unittest.main()
