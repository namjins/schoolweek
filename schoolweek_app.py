"""Schoolweek's personal desktop setup and launcher."""
import importlib.util
import os
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import messagebox, ttk
import webbrowser
from pathlib import Path

spec = importlib.util.spec_from_file_location('schoolweek_local', Path(__file__).with_name('run-local.py'))
local = importlib.util.module_from_spec(spec)
spec.loader.exec_module(local)

TIME_ZONES = {
    'Eastern': 'America/New_York',
    'Central': 'America/Chicago',
    'Mountain': 'America/Denver',
    'Arizona (no daylight saving)': 'America/Phoenix',
    'Pacific': 'America/Los_Angeles',
    'Alaska': 'America/Anchorage',
    'Aleutian Islands': 'America/Adak',
    'Hawaii': 'Pacific/Honolulu',
    'Atlantic (Puerto Rico and U.S. Virgin Islands)': 'America/Puerto_Rico',
    'Samoa': 'Pacific/Pago_Pago',
    'Chamorro (Guam and Northern Mariana Islands)': 'Pacific/Guam',
}


def main():
    root = tk.Tk()
    root.title('Schoolweek')
    root.resizable(False, False)
    root.configure(background='#f4f7f5')
    style = ttk.Style(root)
    style.theme_use('clam')
    style.configure('.', font=('Helvetica', 12), background='#f4f7f5', foreground='#213b30')
    style.configure('Brand.TLabel', font=('Helvetica', 13, 'bold'), foreground='#28745c')
    style.configure('Title.TLabel', font=('Helvetica', 22, 'bold'))
    style.configure('Muted.TLabel', foreground='#526a5d')
    style.configure('TButton', padding=(12, 8), background='#296e55', foreground='white', borderwidth=0)
    style.map('TButton', background=[('disabled', '#a5b9ad'), ('active', '#1c5942')], foreground=[('disabled', '#f4f7f5')])
    style.configure('Link.TButton', padding=(0, 4), background='#f4f7f5', foreground='#28745c', font=('Helvetica', 12, 'underline'))
    style.map('Link.TButton', background=[('active', '#e7f0e9')], foreground=[('active', '#1c5942')])
    frame = ttk.Frame(root, padding=28)
    frame.grid(sticky='nsew')
    ttk.Label(frame, text='✳  SCHOOLWEEK', style='Brand.TLabel').grid(row=0, columnspan=2, sticky='w')
    ttk.Label(frame, text='Schoolwork, sorted.', style='Title.TLabel').grid(row=1, columnspan=2, sticky='w', pady=(14, 0))
    ttk.Label(frame, text='Your dashboard runs on this computer only. Keep this window open while using it.', style='Muted.TLabel', wraplength=440).grid(row=2, columnspan=2, sticky='w', pady=(8, 18))
    folder = local.data_directory()
    first_setup = not (folder / 'config.json').exists()
    needs_pin = not (folder / 'parent.enc').exists()
    fields = {}
    setup_widgets = []
    pin_widgets = []
    row = 3
    if first_setup:
        setup_widgets.append(ttk.Label(frame, text='Sign in to Canvas, then create an access token under Account → Settings.', wraplength=440))
        setup_widgets[-1].grid(row=row, columnspan=2, sticky='w')
        row += 1
        setup_widgets.append(ttk.Button(frame, text='How to create a Canvas token', style='Link.TButton', command=lambda: webbrowser.open('https://community.instructure.com/en/kb/articles/662901-how-do-i-manage-api-access-tokens-in-my-user-account')))
        setup_widgets[-1].grid(row=row, columnspan=2, sticky='w', pady=4)
        row += 1
        for key, label, secret in [('canvas_url', 'School Canvas address (https://...)', False), ('timezone', 'Time zone', False), ('token', 'Canvas access token', True)]:
            setup_widgets.append(ttk.Label(frame, text=label))
            setup_widgets[-1].grid(row=row, column=0, sticky='w', pady=4)
            if key == 'timezone':
                entry = ttk.Combobox(frame, width=34, values=list(TIME_ZONES), state='readonly')
            else:
                entry = ttk.Entry(frame, width=36, show='•' if secret else '')
            entry.grid(row=row, column=1, sticky='ew', padx=(12, 0))
            fields[key] = entry
            setup_widgets.append(entry)
            row += 1
    if needs_pin:
        for key, label in [('pin', 'Choose a 4-character PIN'), ('confirm', 'Confirm PIN')]:
            pin_widgets.append(ttk.Label(frame, text=label))
            pin_widgets[-1].grid(row=row, column=0, sticky='w', pady=4)
            entry = ttk.Entry(frame, width=36, show='•')
            entry.grid(row=row, column=1, sticky='ew', padx=(12, 0))
            fields[key] = entry
            pin_widgets.append(entry)
            row += 1
    status = ttk.Label(frame, text='', wraplength=440)
    status.grid(row=row, columnspan=2, sticky='w', pady=10)
    row += 1
    link = ttk.Button(frame, style='Link.TButton')
    link.grid(row=row, columnspan=2, sticky='w')
    link.grid_remove()
    row += 1

    def start():
        values = {key: entry.get() for key, entry in fields.items()}
        if not (folder / 'config.json').exists():
            values['timezone'] = TIME_ZONES.get(values['timezone'], '')
            if not values['timezone']:
                messagebox.showerror('Choose a time zone', 'Select your time zone from the list.', parent=root)
                return
        if not (folder / 'parent.enc').exists() and (len(values.get('pin', '')) != 4 or values.get('pin') != values.get('confirm')):
            messagebox.showerror('Check your PIN', 'Enter the same four-character PIN twice.', parent=root)
            return
        button.config(state='disabled')
        status.config(text='Checking your settings and starting Schoolweek…')

        def serve():
            import server
            port = int(os.environ.get('SCHOOLWEEK_PORT', '8765'))
            address = f'http://127.0.0.1:{port}'
            dashboard = server.ThreadingHTTPServer(('127.0.0.1', port), server.Handler)
            try:
                with server.state_lock:
                    server.state['status'] = 'loading'
                threading.Thread(target=server.load_secret_and_connect, daemon=True).start()
                threading.Thread(target=server.run_schedule, daemon=True).start()
                webbrowser.open(address)
                def ready():
                    status.config(text='Schoolweek is running. Open your dashboard:')
                    link.config(text=address, command=lambda: webbrowser.open(address))
                    link.grid()
                root.after(0, ready)
                dashboard.serve_forever()
            finally:
                dashboard.server_close()

        def work():
            try:
                values['serve'] = serve
                with local.personal_lock(folder):
                    local.run_personal(folder, values)
            except Exception as error:
                def failed(message=str(error)):
                    if (folder / 'config.json').exists():
                        for widget in setup_widgets:
                            widget.grid_remove()
                    if (folder / 'parent.enc').exists():
                        for widget in pin_widgets:
                            widget.grid_remove()
                    status.config(text='Schoolweek could not start. Saved setup will be reused.')
                    button.config(state='normal')
                    messagebox.showerror('Schoolweek', message, parent=root)
                root.after(0, failed)

        threading.Thread(target=work, daemon=True).start()
        for key in ('token', 'pin', 'confirm'):
            if key in fields:
                fields[key].delete(0, 'end')

    if sys.platform == 'darwin':
        active_dialog = [None]
        def close():
            if active_dialog[0] is not None:
                active_dialog[0].terminate()
            root.destroy()
        root.protocol('WM_DELETE_WINDOW', close)

        def accessible_setup():
            setup_menu.entryconfig(0, state='disabled')
            button.config(state='disabled')
            def prompt(script):
                process = subprocess.Popen(['/usr/bin/osascript', '-e', script], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
                active_dialog[0] = process
                try:
                    output, _ = process.communicate()
                    if process.returncode:
                        raise RuntimeError('Setup cancelled or a dialog could not be opened.')
                    return output.rstrip('\n')
                finally:
                    active_dialog[0] = None

            def ask():
                try:
                    values = {}
                    if not (folder / 'config.json').exists():
                        values['canvas_url'] = prompt('text returned of (display dialog "Enter your school Canvas address:" default answer "" with title "Schoolweek")')
                        choices = ', '.join('"' + name + '"' for name in TIME_ZONES)
                        values['timezone'] = prompt('set answer to choose from list {' + choices + '} with title "Schoolweek" with prompt "Choose your time zone:" without multiple selections allowed\nif answer is false then error number -128\nreturn item 1 of answer')
                        values['token'] = prompt('text returned of (display dialog "Paste your Canvas access token:" default answer "" with hidden answer with title "Schoolweek")')
                    if not (folder / 'parent.enc').exists():
                        values['pin'] = prompt('text returned of (display dialog "Choose a four-character PIN:" default answer "" with hidden answer with title "Schoolweek")')
                        values['confirm'] = prompt('text returned of (display dialog "Confirm your PIN:" default answer "" with hidden answer with title "Schoolweek")')
                    def submit():
                        setup_menu.entryconfig(0, state='normal')
                        button.config(state='normal')
                        for key, value in values.items():
                            if key == 'timezone':
                                fields[key].set(value)
                            else:
                                fields[key].delete(0, 'end')
                                fields[key].insert(0, value)
                        start()
                    root.after(0, submit)
                except (OSError, RuntimeError) as error:
                    def cancelled(message=str(error)):
                        setup_menu.entryconfig(0, state='normal')
                        button.config(state='normal')
                        messagebox.showerror('Schoolweek', message, parent=root)
                    root.after(0, cancelled)
            threading.Thread(target=ask, daemon=True).start()

        menu = tk.Menu(root)
        setup_menu = tk.Menu(menu, tearoff=False)
        setup_menu.add_command(label='Accessible setup…', command=accessible_setup)
        menu.add_cascade(label='Setup', menu=setup_menu)
        root.config(menu=menu)

    button = ttk.Button(frame, text='Start Schoolweek', command=start)
    button.grid(row=row, columnspan=2, sticky='w')
    ttk.Label(frame, text='Close this window to stop Schoolweek.', style='Muted.TLabel', wraplength=440).grid(row=row+1, columnspan=2, sticky='w', pady=(10, 0))
    root.mainloop()


if __name__ == '__main__':
    main()
