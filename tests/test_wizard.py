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
    def test_window_retry_reuses_saved_pin_without_asking_again(self):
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
            def resizable(self, *args): pass
            def get(self): return self.value
            def delete(self, *args): self.value = ''
            def after(self, delay, callback): callback()
            def mainloop(self): pass

        class Thread:
            def __init__(self, target, **kwargs): self.target = target
            def start(self): self.target()

        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            calls = []
            def run(folder, values):
                calls.append(dict(values))
                if len(calls) == 1:
                    (folder / 'config.json').write_text('{}')
                    (folder / 'parent.enc').write_text('saved PIN')
                    raise OSError('Port is occupied')
            widgets = types.SimpleNamespace(Frame=Widget, Label=Widget, Button=Widget, Entry=Widget, Combobox=Widget, Style=Widget)
            with patch.object(schoolweek_app.tk, 'Tk', Widget), patch.object(schoolweek_app, 'ttk', widgets), \
                 patch.object(schoolweek_app, 'sys', types.SimpleNamespace(platform='test')), \
                 patch.object(schoolweek_app.local, 'data_directory', return_value=folder), \
                 patch.object(schoolweek_app.local, 'personal_lock', return_value=nullcontext()), \
                 patch.object(schoolweek_app.local, 'run_personal', side_effect=run), \
                 patch.object(schoolweek_app.threading, 'Thread', Thread), \
                 patch.object(schoolweek_app.messagebox, 'showerror') as error:
                schoolweek_app.main()
                entries = [w for w in Widget.widgets if 'width' in w.options]
                for entry, value in zip(entries, ['https://school.example.edu', 'Mountain', 'token', '1234', '1234']):
                    entry.value = value
                button = next(w for w in Widget.widgets if w.options.get('text') == 'Start Schoolweek')
                button.options['command']()
                self.assertTrue(all(w.hidden for w in entries))
                error.reset_mock()
                button.options['command']()
                self.assertEqual(len(calls), 2)
                error.assert_not_called()
                self.assertEqual((folder / 'parent.enc').read_text(), 'saved PIN')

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
