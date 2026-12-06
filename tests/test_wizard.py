import importlib.util
from contextlib import nullcontext
import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from zoneinfo import ZoneInfo

import schoolweek_app

spec = importlib.util.spec_from_file_location('local_wizard_test', Path(__file__).resolve().parent.parent / 'run-local.py')
local = importlib.util.module_from_spec(spec)
spec.loader.exec_module(local)


class WizardTests(unittest.TestCase):
    def test_reset_archives_setup_and_reopens_the_launcher(self):
        for packaged in (False, True):
            with self.subTest(packaged=packaged), tempfile.TemporaryDirectory() as directory:
                folder = Path(directory) / 'Schoolweek'
                folder.mkdir()
                (folder / 'config.json').write_text('{}')
                root, widgets = Mock(), Mock()
                app_sys = types.SimpleNamespace(platform='win32', frozen=packaged, executable=sys.executable)

                def reopen(command, *, env):
                    # The new wizard must be able to acquire the old process's lock.
                    with schoolweek_app.local.personal_lock(folder):
                        self.assertFalse(folder.exists())
                    expected = [sys.executable] if packaged else [sys.executable, str(Path(schoolweek_app.__file__).resolve())]
                    self.assertEqual(command, expected)
                    self.assertEqual(env['PYINSTALLER_RESET_ENVIRONMENT'], '1')

                with patch.object(schoolweek_app.tk, 'Tk', return_value=root), \
                     patch.object(schoolweek_app.tk, 'BooleanVar'), \
                     patch.object(schoolweek_app, 'ttk', widgets), \
                     patch.object(schoolweek_app, 'sys', app_sys), \
                     patch.object(schoolweek_app, 'watch_for_windows_uninstall'), \
                     patch.object(schoolweek_app.local, 'data_directory', return_value=folder), \
                     patch.object(schoolweek_app.messagebox, 'askyesno', side_effect=[False, True]), \
                     patch.object(schoolweek_app.messagebox, 'showinfo') as notice, \
                     patch.object(schoolweek_app.subprocess, 'Popen', side_effect=reopen) as launch:
                    schoolweek_app.main()
                    reset = next(call.kwargs['command'] for call in widgets.Button.call_args_list
                                 if call.kwargs.get('text') == 'Reset setup…')
                    reset()
                    self.assertTrue((folder / 'config.json').exists())
                    launch.assert_not_called()
                    root.destroy.assert_not_called()
                    reset()
                    launch.assert_called_once()
                    root.destroy.assert_called_once()
                    backup, = folder.parent.glob('Schoolweek-backup-*')
                    self.assertTrue((backup / 'config.json').exists())
                    self.assertIn(str(backup), notice.call_args.args[1])

    def test_running_view_hides_setup_even_after_a_retry(self):
        class Widget:
            widgets = []
            def __init__(self, *args, **kwargs):
                self.options = kwargs
                self.value = ''
                self.hidden = False
                self.widgets.append(self)
            def grid(self, **kwargs): self.hidden = False
            def grid_remove(self): self.hidden = True
            def configure(self, *args, **kwargs): self.options.update(kwargs)
            config = configure
            def map(self, *args, **kwargs): pass
            def theme_use(self, *args): pass
            def title(self, *args): pass
            def iconbitmap(self, icon): self.icon = Path(icon)
            def resizable(self, *args): pass
            def get(self): return self.value
            def delete(self, *args): self.value = ''
            def after(self, delay, callback): callback()
            def focus_set(self): pass
            def protocol(self, *args): pass
            def withdraw(self): self.hidden = True
            def mainloop(self): pass

        class Thread:
            def __init__(self, target, **kwargs): self.target = target
            def start(self): self.target()

        for retry, start_in_tray in ((False, False), (True, False), (False, True)):
            with self.subTest(retry=retry, start_in_tray=start_in_tray), tempfile.TemporaryDirectory() as directory:
                Widget.widgets.clear()
                folder = Path(directory)
                if start_in_tray:
                    (folder / 'config.json').write_text('{}')
                    (folder / 'parent.enc').write_text('saved PIN')
                def run(folder, values):
                    if not (folder / 'parent.enc').exists():
                        (folder / 'config.json').write_text('{}')
                        (folder / 'parent.enc').write_text('saved PIN')
                        if retry:
                            raise OSError('Port is occupied')
                    values['serve']()
                widgets = types.SimpleNamespace(Frame=Widget, Label=Widget, Button=Widget, Entry=Widget, Combobox=Widget, Style=Widget)
                fake_server = Mock(state_lock=nullcontext(), state={})
                with patch.object(schoolweek_app.tk, 'Tk', Widget), patch.object(schoolweek_app, 'ttk', widgets), \
                     patch.object(schoolweek_app, 'sys', types.SimpleNamespace(platform='win32')), \
                     patch.object(schoolweek_app.local, 'data_directory', return_value=folder), \
                     patch.object(schoolweek_app.local, 'personal_lock', return_value=nullcontext()), \
                     patch.object(schoolweek_app.local, 'run_personal', side_effect=run) as run_personal, \
                     patch.object(schoolweek_app.threading, 'Thread', Thread), \
                     patch.dict(schoolweek_app.os.environ, SCHOOLWEEK_PORT='8765'), \
                     patch.dict(sys.modules, {'server': fake_server}), \
                     patch.object(schoolweek_app, 'create_tray') as tray, \
                     patch.object(schoolweek_app.webbrowser, 'open') as open_dashboard, \
                     patch.object(schoolweek_app.messagebox, 'showerror') as error:
                    schoolweek_app.main(start_in_tray=start_in_tray)
                    icon = Widget.widgets[0].icon
                    self.assertEqual(icon.name, 'schoolweek.ico')
                    self.assertTrue(icon.is_file())
                    entries = [w for w in Widget.widgets if 'width' in w.options]
                    if not start_in_tray:
                        for entry, value in zip(entries, ['https://school.example.edu', 'Mountain', 'token', '1234', '1234']):
                            entry.value = value
                        button = next(w for w in Widget.widgets if w.options.get('text') == 'Start Schoolweek')
                        button.options['command']()
                    if retry:
                        self.assertTrue(all(w.hidden for w in entries))
                        error.assert_called_once()
                        error.reset_mock()
                        button.options['command']()
                    error.assert_not_called()
                    self.assertEqual(run_personal.call_count, 2 if retry else 1)
                    self.assertEqual((folder / 'parent.enc').read_text(), 'saved PIN')
                    self.assertTrue(all(w.hidden for w in entries))
                    visible_text = {w.options.get('text') for w in Widget.widgets if not w.hidden}
                    self.assertIn('Schoolweek is running', visible_text)
                    self.assertIn('Close this window to stop Schoolweek.', visible_text)
                    self.assertNotIn('How to create a Canvas token', visible_text)
                    button = next(w for w in Widget.widgets if w.options.get('text') == 'Open dashboard')
                    self.assertEqual(button.options['state'], 'normal')
                    if start_in_tray:
                        open_dashboard.assert_not_called()
                        tray.assert_called_once()
                        tray.return_value.assert_called_once()
                        self.assertTrue(Widget.widgets[0].hidden)
                    else:
                        open_dashboard.assert_called_once_with('http://127.0.0.1:8765')
                        tray.assert_not_called()
                    button.options['command']()
                    open_dashboard.assert_called_with('http://127.0.0.1:8765')

    def test_accessible_setup_submits_masked_dialog_answers(self):
        class Widget:
            all = []
            def __init__(self, *args, **kwargs):
                self.options, self.value = kwargs, ''
                self.all.append(self)
            def grid(self, **kwargs): pass
            def grid_remove(self): pass
            def configure(self, *args, **kwargs): self.options.update(kwargs)
            config = configure
            def map(self, *args, **kwargs): pass
            def theme_use(self, *args): pass
            def title(self, *args): pass
            def resizable(self, *args): pass
            def get(self): return self.value
            def delete(self, *args): self.value = ''
            def insert(self, index, value): self.value = value
            def set(self, value): self.value = value
            def after(self, delay, callback): callback()
            def mainloop(self): pass
            def protocol(self, *args): pass
            def createcommand(self, *args): pass
            def add_command(self, **kwargs): self.options.update(kwargs)
            def add_cascade(self, **kwargs): pass
            def entryconfig(self, *args, **kwargs): pass

        class Thread:
            def __init__(self, target, **kwargs): self.target = target
            def start(self): self.target()

        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            widgets = types.SimpleNamespace(Frame=Widget, Label=Widget, Button=Widget, Entry=Widget, Combobox=Widget, Style=Widget)
            answers = [types.SimpleNamespace(returncode=0, communicate=Mock(return_value=(x + '\n', None))) for x in ('https://school.example.edu', 'Mountain', 'token', '1234', '1234')]
            with patch.object(schoolweek_app.tk, 'Tk', Widget), patch.object(schoolweek_app.tk, 'Menu', Widget), \
                 patch.object(schoolweek_app, 'ttk', widgets), patch.object(schoolweek_app, 'sys', types.SimpleNamespace(platform='darwin')), \
                 patch.object(schoolweek_app.local, 'data_directory', return_value=folder), \
                 patch.object(schoolweek_app.local, 'personal_lock', return_value=nullcontext()), \
                 patch.object(schoolweek_app.local, 'run_personal') as run, \
                 patch.object(schoolweek_app.threading, 'Thread', Thread), \
                 patch.object(schoolweek_app.subprocess, 'Popen', side_effect=answers) as dialogs:
                schoolweek_app.main()
                menu = next(w for w in Widget.all if w.options.get('label') == 'Accessible setup…')
                menu.options['command']()
                values = run.call_args.args[1]
                self.assertEqual(values['timezone'], 'America/Denver')
                self.assertEqual(values['token'], 'token')
                self.assertEqual(values['pin'], '1234')
                self.assertEqual(dialogs.call_count, 5)
                for call in dialogs.call_args_list[2:]:
                    self.assertIn('with hidden answer', call.args[0][2])

    def test_time_zone_choices_are_valid_and_cover_arizona(self):
        self.assertEqual(schoolweek_app.TIME_ZONES['Arizona (no daylight saving)'], 'America/Phoenix')
        for zone in schoolweek_app.TIME_ZONES.values():
            ZoneInfo(zone)

    def test_setup_saves_verified_data_and_initializes_pin(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            fake_server = types.SimpleNamespace(setup_parent_password=Mock(), hidden_input=None)
            serve = Mock()
            values = {'canvas_url': 'https://school.example.edu', 'timezone': 'America/Denver', 'token': 'secret', 'pin': '1234', 'serve': serve}
            with patch.object(local, 'canvas_user', return_value={'id': 7}), patch.object(local, 'verify_saved_data'), patch.dict(sys.modules, {'server': fake_server}), patch.dict(local.os.environ, {}, clear=False):
                local.run_personal(folder, values)
            self.assertEqual(json.loads((folder / 'config.json').read_text())['canvas_url'], values['canvas_url'])
            self.assertEqual((folder / 'canvas_token').read_text(), 'secret')
            fake_server.setup_parent_password.assert_called_once()
            self.assertIsNone(fake_server.hidden_input)
            self.assertNotIn('token', values)
            self.assertNotIn('pin', values)
            serve.assert_called_once()

    def test_existing_orphan_token_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            (folder / 'canvas_token').write_text('existing')
            with self.assertRaises(RuntimeError):
                local.run_personal(folder, {'token': 'replacement'})
            self.assertEqual((folder / 'canvas_token').read_text(), 'existing')

    def test_invalid_token_is_not_saved(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            with self.assertRaises(ValueError):
                local.run_personal(folder, {'canvas_url': 'https://school.example.edu', 'timezone': 'America/Denver', 'token': 'bad\ntoken'})
            self.assertFalse((folder / 'canvas_token').exists())

if __name__ == '__main__':
    unittest.main()
