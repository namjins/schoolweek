"""System tray and sign-in controls for the packaged desktop app."""

import plistlib
import sys
from pathlib import Path
from queue import Empty, SimpleQueue
from threading import Event


ASSETS = Path(__file__).with_name('assets')
LOGIN_ID = 'org.schoolweek.desktop'
WINDOWS_RUN_KEY = r'Software\Microsoft\Windows\CurrentVersion\Run'
WINDOWS_RUN_NAME = 'Schoolweek'
WINDOWS_RUNNING_MUTEX = r'Local\Schoolweek.Desktop.Running'
WINDOWS_QUIT_EVENT = r'Local\Schoolweek.Desktop.Quit'


def watch_for_windows_uninstall(root, quit_app):
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateMutexW.argtypes = (ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR)
    kernel.CreateMutexW.restype = wintypes.HANDLE
    kernel.CreateEventW.argtypes = (ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR)
    kernel.CreateEventW.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel.CloseHandle.restype = wintypes.BOOL

    running = kernel.CreateMutexW(None, False, WINDOWS_RUNNING_MUTEX)
    if not running:
        raise ctypes.WinError(ctypes.get_last_error())
    request = kernel.CreateEventW(None, True, False, WINDOWS_QUIT_EVENT)
    if not request:
        error = ctypes.get_last_error()
        kernel.CloseHandle(running)
        raise ctypes.WinError(error)

    def check():
        if kernel.WaitForSingleObject(request, 0) == 0:
            quit_app()
        else:
            root.after(100, check)

    # The OS releases both handles at process exit. The installer must wait for
    # the executable and bundled DLLs to be released, not just for Tk to close.
    root.after(0, check)


def login_at_sign_in(enabled=None):
    """Read or update this user's Schoolweek sign-in entry."""
    executable = Path(sys.executable)
    if sys.platform == 'win32':
        import winreg

        command = f'"{executable}" --tray'
        if enabled is True:
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, WINDOWS_RUN_KEY) as key:
                winreg.SetValueEx(key, WINDOWS_RUN_NAME, 0, winreg.REG_SZ, command)
        else:
            try:
                access = winreg.KEY_SET_VALUE if enabled is False else winreg.KEY_QUERY_VALUE
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, WINDOWS_RUN_KEY, access=access) as key:
                    if enabled is False:
                        winreg.DeleteValue(key, WINDOWS_RUN_NAME)
                    else:
                        return winreg.QueryValueEx(key, WINDOWS_RUN_NAME)[0] == command
            except FileNotFoundError:
                return False
        return bool(enabled)

    agent = Path.home() / 'Library' / 'LaunchAgents' / f'{LOGIN_ID}.plist'
    bundle = executable.parents[2]
    arguments = ['/usr/bin/open', '-g', '-a', str(bundle), '--args', '--tray']
    if enabled is True:
        agent.parent.mkdir(parents=True, exist_ok=True)
        record = {'Label': LOGIN_ID, 'ProgramArguments': arguments, 'RunAtLoad': True,
                  'LimitLoadToSessionType': 'Aqua'}
        temporary = agent.with_suffix('.tmp')
        try:
            temporary.write_bytes(plistlib.dumps(record))
            temporary.replace(agent)
        finally:
            temporary.unlink(missing_ok=True)
    elif enabled is False:
        agent.unlink(missing_ok=True)
    else:
        try:
            return plistlib.loads(agent.read_bytes()).get('ProgramArguments') == arguments
        except (FileNotFoundError, plistlib.InvalidFileException, AttributeError, ValueError):
            return False
    return enabled


def create_tray(root, show, open_dashboard, quit_app, tray_lost):
    if sys.platform == 'darwin':
        from schoolweek_mac_menu import create_menu_bar_item

        actions = SimpleQueue()
        callbacks = tuple(lambda action=action: actions.put(action) for action in (show, open_dashboard, quit_app))
        remove = create_menu_bar_item(ASSETS / 'schoolweek.png', callbacks)
        stopped = False

        def dispatch():
            if stopped:
                return
            root.after(100, dispatch)
            try:
                action = actions.get_nowait()
            except Empty:
                return
            action()

        def shutdown():
            nonlocal stopped
            stopped = True
            remove()

        root.after(100, dispatch)
        return shutdown

    from ctypes import byref
    from infi.systray import traybar

    actions = SimpleQueue()
    ready = Event()

    class SchoolweekTray(traybar.SysTrayIcon):
        def _create_window(self):
            try:
                super()._create_window()
            finally:
                ready.set()

        def _refresh_icon(self):
            if not self._hwnd:
                return
            if not self._hicon:
                self._load_icon()
            data = traybar.NotifyData(self._hwnd, 0, traybar.NIF_ICON | traybar.NIF_MESSAGE | traybar.NIF_TIP,
                                      traybar.WM_USER + 20, self._hicon, self._hover_text)
            operation = traybar.NIM_MODIFY if self._notify_id else traybar.NIM_ADD
            self._notify_id = data if traybar.Shell_NotifyIcon(operation, byref(data)) else None

        def _restart(self, *args):
            self._notify_id = None
            self._refresh_icon()
            if not self._notify_id:
                actions.put(tray_lost)

    tray = SchoolweekTray(str(ASSETS / 'schoolweek.ico'), 'Schoolweek', (
        ('Show Schoolweek', None, lambda _: actions.put(show)),
        ('Open dashboard', None, lambda _: actions.put(open_dashboard)),
    ), on_quit=lambda _: actions.put(quit_app))
    tray.start()
    ready.wait()
    if not tray._notify_id:
        tray.shutdown()
        raise RuntimeError('Windows did not create the tray icon.')

    stopped = False

    def shutdown():
        nonlocal stopped
        stopped = True
        tray.shutdown()

    def dispatch():
        if stopped:
            return
        root.after(100, dispatch)
        try:
            action = actions.get_nowait()
        except Empty:
            return
        action()

    root.after(100, dispatch)
    return shutdown
