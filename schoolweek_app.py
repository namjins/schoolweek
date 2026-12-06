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
from schoolweek_desktop import create_tray, login_at_sign_in, watch_for_windows_uninstall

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


def main(start_in_tray=False):
    root = tk.Tk()
    root.title('Schoolweek')
    if sys.platform == 'win32':
        root.iconbitmap(str(Path(__file__).with_name('assets') / 'schoolweek.ico'))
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
    folder = local.data_directory()
    first_setup = not (folder / 'config.json').exists()
    needs_pin = not (folder / 'parent.enc').exists()
    background_launch = start_in_tray and not (first_setup or needs_pin)
    desktop_platform = sys.platform in ('win32', 'darwin')
    packaged = getattr(sys, 'frozen', False)
    tray_cleanup = None
    active_dialog = None
    ttk.Label(frame, text='✳  SCHOOLWEEK', style='Brand.TLabel').grid(row=0, columnspan=2, sticky='w')
    heading = ttk.Label(frame, text='Set up Schoolweek' if first_setup or needs_pin else 'Your dashboard', style='Title.TLabel')
    heading.grid(row=1, columnspan=2, sticky='w', pady=(14, 0))
    description = ttk.Label(frame, text='Your dashboard runs on this computer only.', style='Muted.TLabel', wraplength=440)
    description.grid(row=2, columnspan=2, sticky='w', pady=(8, 18))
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

    def show_window():
        if not background_launch and tray_cleanup is None:
            return
        if sys.platform == 'darwin' and tray_cleanup is not None:
            from schoolweek_mac_menu import set_menu_bar_mode

            set_menu_bar_mode(False)
        root.deiconify()
        root.lift()

    def close():
        if active_dialog is not None and active_dialog.poll() is None:
            active_dialog.terminate()
        root.destroy()

    def reset_setup():
        if not messagebox.askyesno('Reset Schoolweek setup',
                                   'Move your saved Canvas setup, PIN, and assignments to a private backup?', parent=root):
            return
        try:
            with local.personal_lock(folder):
                backup = local.archive_personal_data(folder)
        except (OSError, RuntimeError) as error:
            messagebox.showerror('Could not reset setup', str(error), parent=root)
            return
        messagebox.showinfo('Setup reset', f'Schoolweek will reopen for setup.\n\nBackup saved to\n{backup}', parent=root)
        command = [sys.executable]
        if not packaged:
            command.append(str(Path(__file__).resolve()))
        try:
            subprocess.Popen(command, env={**os.environ, 'PYINSTALLER_RESET_ENVIRONMENT': '1'})
        except OSError:
            messagebox.showerror('Could not reopen Schoolweek', 'Your backup was saved. Open Schoolweek again to set up from scratch.', parent=root)
        close()

    def change_sign_in():
        try:
            login_at_sign_in(sign_in.get())
        except OSError as error:
            sign_in.set(not sign_in.get())
            messagebox.showerror('Could not update sign-in setting', str(error), parent=root)

    def start():
        values = {key: entry.get() for key, entry in fields.items()}
        if not (folder / 'config.json').exists():
            values['timezone'] = TIME_ZONES.get(values['timezone'], '')
            if not values['timezone']:
                show_window()
                messagebox.showerror('Choose a time zone', 'Select your time zone from the list.', parent=root)
                return
        if not (folder / 'parent.enc').exists() and (len(values.get('pin', '')) != 4 or values.get('pin') != values.get('confirm')):
            show_window()
            messagebox.showerror('Check your PIN', 'Enter the same four-character PIN twice.', parent=root)
            return
        button.config(state='disabled')
        reset_button.grid_remove()
        if sys.platform == 'darwin':
            setup_menu.entryconfig(0, state='disabled')
        status.config(text='Checking your settings and starting Schoolweek…')

        def serve():
            import server
            port = int(os.environ.get('SCHOOLWEEK_PORT', '8765'))
            address = f'http://127.0.0.1:{port}'
            dashboard = server.ThreadingHTTPServer(('127.0.0.1', port), server.Handler)

            def open_dashboard():
                webbrowser.open(address)

            def recover_tray():
                nonlocal tray_cleanup
                show_window()
                tray_cleanup()
                tray_cleanup = None

            def minimize():
                nonlocal tray_cleanup
                try:
                    if tray_cleanup is None:
                        tray_cleanup = create_tray(root, show_window, open_dashboard, close, recover_tray)
                    if sys.platform == 'darwin':
                        from schoolweek_mac_menu import set_menu_bar_mode

                        set_menu_bar_mode(True)
                except (ImportError, OSError, RuntimeError):
                    show_window()
                    messagebox.showerror('Could not minimize Schoolweek', 'Schoolweek is still running. The system tray or menu bar could not be opened.', parent=root)
                    return
                root.withdraw()

            try:
                with server.state_lock:
                    server.state['status'] = 'loading'
                threading.Thread(target=server.load_secret_and_connect, daemon=True).start()
                threading.Thread(target=server.run_schedule, daemon=True).start()
                if not background_launch:
                    open_dashboard()
                def ready():
                    for widget in setup_widgets + pin_widgets:
                        widget.grid_remove()
                    heading.config(text='Schoolweek is running')
                    description.config(text='Close this window to stop Schoolweek.')
                    status.grid_remove()
                    button.config(text='Open dashboard', command=open_dashboard, state='normal')
                    if desktop_platform:
                        minimize_button.config(command=minimize)
                        minimize_button.grid()
                    if packaged and desktop_platform:
                        try:
                            sign_in.set(login_at_sign_in())
                        except OSError:
                            sign_in.set(False)
                        sign_in_button.grid()
                    button.focus_set()
                    if background_launch:
                        minimize()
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
                    if folder.is_dir() and any(folder.iterdir()):
                        reset_button.grid()
                    if sys.platform == 'darwin':
                        setup_menu.entryconfig(0, state='normal')
                    show_window()
                    messagebox.showerror('Schoolweek', message, parent=root)
                root.after(0, failed)

        threading.Thread(target=work, daemon=True).start()
        for key in ('token', 'pin', 'confirm'):
            if key in fields:
                fields[key].delete(0, 'end')

    if sys.platform == 'darwin':
        def accessible_setup():
            setup_menu.entryconfig(0, state='disabled')
            button.config(state='disabled')
            def prompt(script):
                nonlocal active_dialog
                process = subprocess.Popen(['/usr/bin/osascript', '-e', script], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
                active_dialog = process
                try:
                    output, _ = process.communicate()
                    if process.returncode:
                        raise RuntimeError('Setup cancelled or a dialog could not be opened.')
                    return output.rstrip('\n')
                finally:
                    active_dialog = None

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
    reset_button = ttk.Button(frame, text='Reset setup…', style='Link.TButton', command=reset_setup)
    reset_button.grid(row=row+1, columnspan=2, sticky='w', pady=(10, 0))
    if not folder.is_dir() or not any(folder.iterdir()):
        reset_button.grid_remove()
    if desktop_platform:
        minimize_text = 'Minimize to tray' if sys.platform == 'win32' else 'Minimize to menu bar'
        minimize_button = ttk.Button(frame, text=minimize_text, style='Link.TButton')
        minimize_button.grid(row=row+1, columnspan=2, sticky='w', pady=(10, 0))
        minimize_button.grid_remove()
    if packaged and desktop_platform:
        sign_in = tk.BooleanVar(root, value=False)
        sign_in_button = ttk.Checkbutton(frame, text='Start minimized when I sign in', variable=sign_in, command=change_sign_in)
        sign_in_button.grid(row=row+2, columnspan=2, sticky='w', pady=(10, 0))
        sign_in_button.grid_remove()
    root.protocol('WM_DELETE_WINDOW', close)
    if sys.platform == 'darwin':
        root.createcommand('::tk::mac::Quit', close)
    elif sys.platform == 'win32' and packaged:
        watch_for_windows_uninstall(root, close)
    if background_launch:
        root.withdraw()
        root.after(0, start)
    try:
        root.mainloop()
    finally:
        if tray_cleanup is not None:
            tray_cleanup()


if __name__ == '__main__':
    main(start_in_tray='--tray' in sys.argv[1:])
