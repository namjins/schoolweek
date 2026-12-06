#!/usr/bin/env python3
"""Run one person's Schoolweek dashboard on this computer only, without Docker."""
import getpass
import hashlib
from http.client import HTTPException
import json
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import warnings
from contextlib import contextmanager
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from canvas_connection import RefreshTimeout, canvas_user, normalize_origin

try:
    import fcntl
except ImportError:
    fcntl = None
    import msvcrt

ROOT = Path(__file__).resolve().parent


def data_directory():
    override = os.environ.get('SCHOOLWEEK_LOCAL_DATA_DIR')
    if override:
        return Path(override).expanduser()
    if os.name == 'nt':
        return Path(os.environ.get('LOCALAPPDATA') or Path.home() / 'AppData' / 'Local') / 'Schoolweek'
    return Path.home() / '.config' / 'schoolweek-local'


def validate_config(config):
    if not isinstance(config, dict) or not isinstance(config.get('canvas_url'), str) or not isinstance(config.get('timezone'), str):
        raise ValueError('The local configuration is invalid. See the README for recovery.')
    origin = normalize_origin(config['canvas_url'])
    try:
        ZoneInfo(config['timezone'])
    except (ZoneInfoNotFoundError, ValueError):
        raise ValueError('The local time zone is invalid. See the README for recovery.') from None
    return {'canvas_url': origin, 'timezone': config['timezone']}


def create_private_file(path, contents):
    # O_EXCL prevents overwriting an existing token or configuration.
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as output:
            output.write(contents)
            output.flush()
            os.fsync(output.fileno())
    except BaseException:
        path.unlink(missing_ok=True)
        raise


def replace_private_file(path, contents):
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, prefix='.schoolweek-', delete=False) as output:
            temporary = output.name
            output.write(contents)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
        if os.name != 'nt':
            directory_fd = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
    finally:
        if temporary and os.path.exists(temporary):
            os.unlink(temporary)


def prompt_secret(prompt):
    try:
        with warnings.catch_warnings():
            # getpass otherwise falls back to visible input on unsupported terminals.
            warnings.simplefilter('error', getpass.GetPassWarning)
            value = getpass.getpass(prompt).strip()
    except getpass.GetPassWarning:
        raise RuntimeError('Cannot hide token input in this terminal. Open a normal terminal window and try again.') from None
    if not value or len(value) > 4096 or '\n' in value or '\r' in value:
        raise ValueError('Invalid Canvas token.')
    return value


def verify_saved_data(folder, key):
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    for name, magic in (('parent.enc', b'SWP1'), ('snapshot.enc', b'SWK1')):
        path = folder / name
        if not path.exists():
            continue
        raw = path.read_bytes()
        try:
            if len(raw) < 48 or raw[:4] != magic:
                raise ValueError('Invalid encrypted file')
            derived = HKDF(algorithm=hashes.SHA256(), length=32, salt=raw[4:20], info=b'schoolweek-cache-v1').derive(key.encode('utf-8'))
            value = json.loads(AESGCM(derived).decrypt(raw[20:32], raw[32:], magic))
            if not isinstance(value, dict):
                raise ValueError('Invalid saved data')
            if magic == b'SWP1' and not isinstance(value.get('hidden'), dict):
                raise ValueError('Invalid saved settings')
            if magic == b'SWK1' and (not isinstance(value.get('children'), list) or not value.get('fetched_at')):
                raise ValueError('Invalid saved snapshot')
        except (InvalidTag, ValueError, UnicodeError):
            raise ValueError('Saved data could not be opened. Nothing was changed. Restore the original token and files from a backup, or see the recovery instructions.') from None


@contextmanager
def dashboard_stopped():
    # Holding the port also prevents a new local dashboard starting during changes.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        try:
            if hasattr(socket, 'SO_EXCLUSIVEADDRUSE'):
                listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            else:
                listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            listener.bind(('127.0.0.1', int(os.environ.get('SCHOOLWEEK_PORT', '8765'))))
            listener.listen(1)
        except OSError:
            raise RuntimeError('Stop the dashboard first, then run this command again. Its port is already in use.') from None
        yield


def read_account(folder):
    # Keep the verified origin independent of the configuration it protects.
    try:
        account = json.loads((folder / 'canvas-account.json').read_text(encoding='utf-8'))
    except FileNotFoundError:
        return None
    if not isinstance(account, dict) or not all(isinstance(account.get(field), str) and account[field] for field in ('origin', 'id', 'token_sha256')):
        raise ValueError('Canvas account information is invalid. Restore it from a backup before continuing.')
    return account


def verify_account(origin, token, expected=None):
    fingerprint = hashlib.sha256(token.encode()).hexdigest()
    if expected and expected['origin'] != origin:
        raise ValueError('The Canvas address belongs to a different installation. Use --start-fresh to switch schools.')
    if expected and expected['token_sha256'] == fingerprint:
        return expected
    try:
        account_id = str(canvas_user(token, origin)['id'])
    except (OSError, ValueError, HTTPException, RefreshTimeout):
        raise RuntimeError('Could not verify the Canvas account. Check the address, token, and connection. Saved data was kept.') from None
    if expected and expected['id'] != account_id:
        raise ValueError('This token belongs to another Canvas account. Use --start-fresh to switch accounts.')
    return {'origin': origin, 'id': account_id, 'token_sha256': fingerprint}


def replace_token(folder):
    token_path, key_path = folder / 'canvas_token', folder / 'encryption_key'
    if not (folder / 'config.json').is_file():
        raise RuntimeError('Personal setup has no configuration. Run --recover-config first.')
    origin = validate_config(json.loads((folder / 'config.json').read_text(encoding='utf-8')))['canvas_url']
    key_source = key_path if key_path.exists() else token_path
    key = key_source.read_text(encoding='utf-8').strip() if key_source.is_file() else None
    if key is None and any((folder / name).exists() for name in ('parent.enc', 'snapshot.enc')):
        raise RuntimeError('The original token is missing. Run --restore-token first; see the recovery instructions.')
    if key == '':
        raise ValueError('The existing encryption secret is empty. Nothing was changed.')
    if key is not None:
        verify_saved_data(folder, key)
    print('Use a new token for the same Canvas account. Your PIN, hidden work, and saved data will be kept.')
    new_token = prompt_secret('New Canvas token (input is hidden): ')
    account = read_account(folder)
    if not account and any((folder / name).exists() for name in ('parent.enc', 'snapshot.enc', 'encryption_key')):
        if not token_path.is_file():
            raise RuntimeError('Restore the original token and verify its Canvas account before replacing it.')
        account = verify_account(origin, token_path.read_text(encoding='utf-8').strip())
    account = verify_account(origin, new_token, account)
    if key is not None and not key_path.exists():
        # Install the old encryption secret before changing the token. If interrupted,
        # either the old or new token works with this key on the next start.
        replace_private_file(key_path, key)
    replace_private_file(token_path, new_token)
    replace_private_file(folder / 'canvas-account.json', json.dumps(account))
    print('Token saved. Start Schoolweek normally and check that it refreshes successfully.')


def restore_token(folder):
    path = folder / 'canvas_token'
    if path.exists():
        raise RuntimeError('A token file already exists. Nothing was changed; use --replace-token instead.')
    if (folder / 'encryption_key').exists():
        raise RuntimeError('Your encryption key is present. Use --replace-token to save a new Canvas token.')
    if not ((folder / 'parent.enc').exists() or (folder / 'snapshot.enc').exists()):
        raise RuntimeError('No saved encrypted data found. Use --replace-token to save a new token, or restore a backup.')
    token = prompt_secret('Original Canvas token used for saved data (input is hidden): ')
    verify_saved_data(folder, token)
    create_private_file(path, token)
    print('Original token restored. You can now use --replace-token to save a new one.')


def restore_key(folder):
    if not ((folder / 'parent.enc').exists() or (folder / 'snapshot.enc').exists()):
        raise RuntimeError('No encrypted data found to verify. Nothing was changed.')
    key = prompt_secret('Original Canvas token used to encrypt saved data (input is hidden): ')
    verify_saved_data(folder, key)
    replace_private_file(folder / 'encryption_key', key)
    print('Encryption secret restored. Your current Canvas token was not changed.')


def recover_config(folder):
    account = read_account(folder)
    origin = account['origin'] if account else None
    if not origin:
        try:
            origin = normalize_origin(json.loads((folder / 'config.json').read_text(encoding='utf-8'))['canvas_url'])
        except (FileNotFoundError, ValueError, KeyError, TypeError, AttributeError):
            if any((folder / name).exists() for name in ('canvas_token', 'parent.enc', 'snapshot.enc', 'encryption_key')):
                raise RuntimeError('The original Canvas address could not be established. Restore the configuration from a backup or use --start-fresh.') from None
    canvas_url = normalize_origin(input('Canvas address (example https://school.instructure.com): '))
    if origin and canvas_url != origin:
        raise ValueError('The Canvas address belongs to a different installation. Use --start-fresh to switch schools.')
    timezone = input('Time zone (example America/Denver): ').strip()
    config = validate_config({'canvas_url': canvas_url, 'timezone': timezone})
    replace_private_file(folder / 'config.json', json.dumps(config, indent=2) + '\n')
    print('Configuration saved. Your token and encrypted data were not changed.')


def set_aside_cache(folder):
    path = folder / 'snapshot.enc'
    if not path.is_file():
        raise RuntimeError('No saved assignment snapshot found. Nothing was changed.')
    print('The saved assignment snapshot will be moved to a backup, not deleted.')
    print('Your PIN and hidden choices will not be changed. A fresh sync will be needed.')
    if input('Type SET ASIDE to continue, or press Enter to cancel: ') != 'SET ASIDE':
        print('Cancelled. Nothing was changed.')
        return
    backup = folder / ('snapshot-backup-' + secrets.token_hex(6) + '.enc')
    if backup.exists():
        raise RuntimeError('Backup destination already exists. Nothing was changed; try again.')
    path.rename(backup)
    print(f'Snapshot saved in {backup}. Continue with the recovery instructions.')


def start_fresh(folder):
    print('This starts a new personal setup. Your PIN, hidden choices, and cached assignments will not carry over.')
    print('The current data folder, which may contain private information and a token, will be kept as a backup.')
    if input('Type START FRESH to continue, or press Enter to cancel: ') != 'START FRESH':
        print('Cancelled. Nothing was changed.')
        return
    backup = archive_personal_data(folder)
    print(f'Old data saved in {backup}. Run the normal start command to set up again.')


def archive_personal_data(folder):
    backup = folder.with_name(folder.name + '-backup-' + secrets.token_hex(6))
    if backup.exists():
        raise RuntimeError('Backup destination already exists. Nothing was changed; try again.')
    folder.rename(backup)
    return backup


@contextmanager
def personal_lock(folder):
    folder.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    lock_path = folder.parent / ('.' + folder.name + '.lock')
    with open(lock_path, 'a+b') as lock:
        os.chmod(lock_path, 0o600)
        try:
            if fcntl:
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            else:
                lock.seek(0, os.SEEK_END)
                if lock.tell() == 0:
                    lock.write(b'\0')
                    lock.flush()
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            raise RuntimeError('Schoolweek is already running or being changed. Stop it first, then try again.') from None
        try:
            yield
        finally:
            if fcntl:
                fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
            else:
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)


def main():
    try:
        import cryptography  # noqa: F401
    except ImportError:
        raise RuntimeError('Required packages are missing. Follow the non-Docker setup steps in README.md.') from None
    folder = data_directory()
    with personal_lock(folder):
        return run_personal(folder)


def run_personal(folder, wizard=None):
    config_path = folder / 'config.json'
    token_path = folder / 'canvas_token'
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    if wizard is None and len(sys.argv) > 1:
        actions = {'--replace-token': replace_token, '--restore-token': restore_token, '--restore-key': restore_key, '--recover-config': recover_config, '--set-aside-cache': set_aside_cache, '--start-fresh': start_fresh}
        if len(sys.argv) != 2 or sys.argv[1] not in actions:
            raise ValueError('See the README for personal replacement and recovery options.')
        with dashboard_stopped():
            actions[sys.argv[1]](folder)
        return 0
    if config_path.exists():
        try:
            config = validate_config(json.loads(config_path.read_text(encoding='utf-8')))
        except json.JSONDecodeError:
            raise ValueError('The local configuration is invalid. See the README recovery steps.') from None
        if not token_path.is_file():
            raise RuntimeError('The saved Canvas token is missing. See the README for recovery.')
    else:
        if token_path.exists():
            raise RuntimeError('A token file already exists without its configuration. See the README; it was not overwritten.')
        if any((folder / name).exists() for name in ('parent.enc', 'snapshot.enc', 'encryption_key', 'canvas-account.json')):
            raise RuntimeError('Saved personal data exists without its configuration and token. See the README recovery steps; nothing was changed.')
        print('First-time local setup. This dashboard will only be reachable on this computer.')
        canvas_url = normalize_origin(wizard['canvas_url'] if wizard else input('Canvas address (example https://school.instructure.com): '))
        timezone = (wizard['timezone'] if wizard else input('IANA time zone (example America/Denver): ')).strip()
        config = validate_config({'canvas_url': canvas_url, 'timezone': timezone})
        token = wizard['token'].strip() if wizard else prompt_secret('Canvas access token (input is hidden): ')
        if not token or len(token) > 4096 or '\n' in token or '\r' in token:
            raise ValueError('Invalid Canvas token.')
        account = verify_account(config['canvas_url'], token)
        create_private_file(token_path, token)
        try:
            create_private_file(folder / 'canvas-account.json', json.dumps(account))
            create_private_file(config_path, json.dumps(config, indent=2) + '\n')
        except BaseException:
            (folder / 'canvas-account.json').unlink(missing_ok=True)
            token_path.unlink(missing_ok=True)
            raise
        finally:
            token = None
    env = os.environ.copy()
    env.update(SCHOOLWEEK_CANVAS_URL=config['canvas_url'], SCHOOLWEEK_TIMEZONE=config['timezone'],
               SCHOOLWEEK_TOKEN_FILE=str(token_path), SCHOOLWEEK_CACHE_FILE=str(folder / 'snapshot.enc'),
               SCHOOLWEEK_PRIVATE_FILE=str(folder / 'parent.enc'), SCHOOLWEEK_BIND='127.0.0.1')
    # Ignore inherited overrides: only use the key associated with this installation.
    env.pop('SCHOOLWEEK_ENCRYPTION_KEY_FILE', None)
    if (folder / 'encryption_key').exists():
        env['SCHOOLWEEK_ENCRYPTION_KEY_FILE'] = str(folder / 'encryption_key')
    # Fail closed before either PIN setup or background refresh can overwrite
    # encrypted files with the wrong key, including after a key is lost.
    key_path = folder / 'encryption_key'
    encryption_secret = (key_path if key_path.exists() else token_path).read_text(encoding='utf-8').strip()
    if not encryption_secret:
        raise ValueError('The encryption secret is empty. See the README recovery steps; nothing was changed.')
    verify_saved_data(folder, encryption_secret)
    binding = read_account(folder)
    account = verify_account(config['canvas_url'], token_path.read_text(encoding='utf-8').strip(), binding)
    if account != binding:
        replace_private_file(folder / 'canvas-account.json', json.dumps(account))
    if wizard is not None:
        os.environ.update(env)
        if 'SCHOOLWEEK_ENCRYPTION_KEY_FILE' not in env:
            os.environ.pop('SCHOOLWEEK_ENCRYPTION_KEY_FILE', None)
        import server
        if not (folder / 'parent.enc').exists():
            if len(wizard.get('pin', '')) != 4:
                raise ValueError('PIN must be exactly 4 characters.')
            original_input = server.hidden_input
            try:
                server.hidden_input = lambda prompt: wizard['pin']
                server.setup_parent_password()
            finally:
                server.hidden_input = original_input
        wizard.pop('token', None)
        wizard.pop('pin', None)
        wizard.pop('confirm', None)
        wizard['serve']()
        return 0
    if not (folder / 'parent.enc').exists():
        print('Choose a four-character dashboard PIN for hiding assignments.')
        result = subprocess.run([sys.executable, str(ROOT / 'server.py'), '--set-parent-password'], env=env)
        if result.returncode:
            raise RuntimeError('PIN setup failed. Run this command again to retry.')
    print('Starting Schoolweek. Keep this window open; press Ctrl+C to stop.', flush=True)
    try:
        return subprocess.call([sys.executable, str(ROOT / 'server.py')], env=env)
    except KeyboardInterrupt:
        print('\nSchoolweek stopped.')
        return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print('\nSetup cancelled.')
        sys.exit(0)
    except (OSError, ValueError, RuntimeError, EOFError, json.JSONDecodeError) as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)
