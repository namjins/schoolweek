#!/usr/bin/env python3
"""Home-network Canvas dashboard with an optional encrypted snapshot."""
import json
import hashlib
import hmac
import time
import sys
import getpass
try:
    import fcntl
except ImportError:  # Windows
    fcntl = None
    import msvcrt
from contextlib import contextmanager
import os
import ipaddress
import socket
import threading
import tempfile
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from pathlib import Path
from urllib.parse import urlencode, urljoin, urlparse
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.error import HTTPError, URLError

BASE = os.environ.get('SCHOOLWEEK_CANVAS_URL', 'https://canvas.instructure.com').rstrip('/')
_canvas_url = urlparse(BASE)
if _canvas_url.scheme != 'https' or not _canvas_url.hostname or _canvas_url.username or _canvas_url.password or _canvas_url.path or _canvas_url.query or _canvas_url.fragment:
    raise ValueError('SCHOOLWEEK_CANVAS_URL must be an HTTPS origin without credentials or a path')
CANVAS_NETLOC = _canvas_url.netloc
ROOT = Path(__file__).resolve().parent / 'static'
state_lock = threading.Lock()
refresh_lock = threading.Lock()
state = {'token': '', 'data': None, 'status': 'disconnected', 'error': '', 'cache_warning': ''}
TOKEN_FILE = os.environ.get('SCHOOLWEEK_TOKEN_FILE', '')
ENCRYPTION_KEY_FILE = os.environ.get('SCHOOLWEEK_ENCRYPTION_KEY_FILE', '')
CACHE_FILE = os.environ.get('SCHOOLWEEK_CACHE_FILE', '')
PRIVATE_FILE = os.environ.get('SCHOOLWEEK_PRIVATE_FILE', '')
private_lock = threading.Lock()
failed_attempts = []
REFRESH_TIMES = frozenset(('06:30', '12:00', '15:00', '20:00'))
LOCAL_TIMEZONE = ZoneInfo(os.environ.get('SCHOOLWEEK_TIMEZONE', 'America/Denver'))



class RejectRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


canvas_opener = build_opener(RejectRedirects())


def canvas(path, token, params=None, list_key=None):
    url = BASE + '/api/v1/' + path
    if params:
        url += '?' + urlencode(params, doseq=True)
    result = []
    visited = set()
    while url:
        if url in visited or len(visited) >= 1000:
            raise ValueError('Canvas pagination repeated or exceeded its limit')
        visited.add(url)
        parsed = urlparse(url)
        if parsed.scheme != 'https' or parsed.netloc != CANVAS_NETLOC:
            raise ValueError('Canvas returned an unsafe pagination link')
        request = Request(url, headers={'Authorization': 'Bearer ' + token, 'Accept': 'application/json'})
        with canvas_opener.open(request, timeout=25) as response:
            data = json.load(response)
            if list_key and isinstance(data, dict):
                data = data.get(list_key)
            if not isinstance(data, list):
                raise ValueError('Canvas returned an unexpected response')
            result.extend(data)
            link = response.headers.get('Link', '')
            match = re.search(r'<([^>]+)>;\s*rel="next"', link)
            url = urljoin(url, match.group(1)) if match else None
    return result



def canvas_user(token):
    """Read the signed-in account without exposing its token to redirects."""
    request = Request(BASE + '/api/v1/users/self', headers={'Authorization': 'Bearer ' + token, 'Accept': 'application/json'})
    with canvas_opener.open(request, timeout=25) as response:
        user = json.load(response)
    if not isinstance(user, dict) or user.get('id') is None:
        raise ValueError('Canvas returned an unexpected user profile')
    return user

def assignment_url(course_id, assignment):
    # Canvas may omit html_url in embedded assignment data. Only construct a
    # fallback for numeric Canvas IDs; never link to an arbitrary host.
    url = assignment.get('html_url')
    if isinstance(url, str):
        parsed = urlparse(url)
        if parsed.scheme == 'https' and parsed.netloc == CANVAS_NETLOC:
            return url
    assignment_id = str(assignment.get('id', ''))
    course_id = str(course_id)
    if course_id.isascii() and course_id.isdigit() and assignment_id.isascii() and assignment_id.isdigit():
        return f'{BASE}/courses/{course_id}/assignments/{assignment_id}'
    return ''


def get_dashboard(token):
    observer_error = None
    try:
        children = canvas('users/self/observees', token, {'per_page': 100})
    except HTTPError as error:
        if error.code not in (403, 404):
            raise
        error.close()
        observer_error = error
        children = []
    courses = canvas('courses', token, {'enrollment_state': 'active', 'include[]': ['observed_users', 'teachers'], 'per_page': 100})
    # A failed optional student lookup must not hide an observer's existing
    # children. If neither account type can be determined, fail the refresh so
    # the last successful snapshot remains available.
    discovery_warnings = []
    observer_available = bool(children) or any(course.get('observed_users') for course in courses)
    student_course_ids = set()
    self_id = None
    try:
        student_courses = canvas('courses', token, {'enrollment_state': 'active', 'enrollment_type': 'student', 'per_page': 100})
        student_course_ids = {str(course['id']) for course in student_courses}
        if student_course_ids:
            user = canvas_user(token)
            self_id = str(user['id'])
            if not any(str(child['id']) == self_id for child in children):
                children.append({'id': self_id, 'name': user.get('name') or user.get('short_name') or 'Student'})
            known_courses = {str(course['id']) for course in courses}
            courses.extend(course for course in student_courses if str(course['id']) not in known_courses)
        elif observer_error and not observer_available:
            raise observer_error
    except (HTTPError, URLError, ValueError, TimeoutError, json.JSONDecodeError):
        if not observer_available:
            raise
        discovery_warnings.append('Could not check whether this account also has its own student courses. Observer assignments are shown.')
        self_id = None
        student_course_ids = set()
    by_id = {str(c['id']): {'id': str(c['id']), 'name': c.get('name', 'Student'), 'assignments': [], 'courses': []} for c in children}
    # Populate observed students before parallel work; workers return results
    # without mutating shared dashboard data, preserving Canvas course order.
    for course in courses:
        for user in course.get('observed_users') or []:
            if user.get('id') is not None:
                by_id.setdefault(str(user['id']), {'id': str(user['id']), 'name': user.get('name', 'Student'), 'assignments': [], 'courses': []})

    def load_course(course):
        warnings = []
        observed = course.get('observed_users') or []
        ids = {str(u['id']) for u in observed if u.get('id') is not None}
        if self_id is not None and str(course['id']) in student_course_ids:
            ids.add(self_id)
        ids.update(str(e['associated_user_id']) for e in course.get('enrollments', []) if e.get('associated_user_id'))
        try:
            periods = canvas(f"courses/{course['id']}/grading_periods", token, {'per_page': 100}, list_key='grading_periods')
            periods = [{'id': str(p['id']), 'title': p.get('title', 'Grading period'), 'start': p.get('start_date'), 'end': p.get('end_date')} for p in periods if p.get('id') is not None and p.get('start_date') and p.get('end_date')]
        except (HTTPError, URLError, ValueError, TimeoutError, json.JSONDecodeError):
            periods = []
            warnings.append(f"Grading periods are unavailable for {course.get('name', 'a course')}. Missing and late work from this course appears under Period unknown.")
        entries = []
        for child_id in ids & by_id.keys():
            teachers = [{'name': t.get('display_name') or t.get('name') or 'Teacher', 'email': t.get('email') or ''} for t in course.get('teachers', [])]
            course_info = {'id': str(course['id']), 'name': course.get('name', 'Course'), 'teachers': teachers, 'periods': periods}
            assignments = []
            try:
                submissions = canvas(f"courses/{course['id']}/students/submissions", token, {'student_ids[]': [child_id], 'include[]': ['assignment'], 'per_page': 100})
                period_by_assignment = {}
                ambiguous_periods = set()
                for period in periods:
                    try:
                        period_subs = canvas(f"courses/{course['id']}/students/submissions", token, {'student_ids[]': [child_id], 'grading_period_id': period['id'], 'per_page': 100})
                        for item in period_subs:
                            if item.get('assignment_id') is not None:
                                assignment_id = str(item['assignment_id'])
                                if assignment_id in period_by_assignment and period_by_assignment[assignment_id] != period['id']:
                                    ambiguous_periods.add(assignment_id)
                                else:
                                    period_by_assignment[assignment_id] = period['id']
                    except (HTTPError, URLError, ValueError, TimeoutError, json.JSONDecodeError):
                        warnings.append(f"Could not determine all grading periods for {course.get('name', 'a course')} for {by_id[child_id]['name']}.")
                missing_details = 0
                for sub in submissions:
                    a = sub.get('assignment') or {}
                    if not a or a.get('id') is None:
                        missing_details += 1
                        continue
                    if a.get('published') is False or sub.get('excused'):
                        continue
                    assignments.append({'id': str(a.get('id', '')), 'name': a.get('name', 'Untitled assignment'), 'course': course.get('name', 'Course'), 'course_id': str(course['id']), 'period_id': None if str(a.get('id', '')) in ambiguous_periods else period_by_assignment.get(str(a.get('id', ''))), 'score': sub.get('score'), 'grade_matches_current_submission': sub.get('grade_matches_current_submission'), 'points_possible': a.get('points_possible'), 'due': sub.get('cached_due_date') or a.get('due_at'), 'url': assignment_url(course['id'], a), 'missing': bool(sub.get('missing')), 'late': bool(sub.get('late')), 'state': sub.get('workflow_state', ''), 'submitted_at': sub.get('submitted_at'), 'submission_types': a.get('submission_types', [])})
                if missing_details:
                    warnings.append(f"Canvas omitted details for {missing_details} assignment(s) in {course.get('name', 'a course')} for {by_id[child_id]['name']}.")
            except (HTTPError, URLError, ValueError, TimeoutError, json.JSONDecodeError):
                warnings.append(f"Could not load {course.get('name', 'a course')} for {by_id[child_id]['name']}.")
            entries.append((child_id, course_info, assignments))
        if not ids and by_id:
            warnings.append(f"Canvas did not identify the observed student for {course.get('name', 'a course')}; that course was skipped.")
        elif ids - by_id.keys():
            warnings.append(f"Canvas did not return a linked student profile for {course.get('name', 'a course')}; some assignments may be missing.")
        return entries, warnings

    warnings = discovery_warnings
    # A small fixed limit avoids flooding Canvas while reducing long serial waits.
    with ThreadPoolExecutor(max_workers=3) as executor:
        for entries, course_warnings in executor.map(load_course, courses):
            warnings.extend(course_warnings)
            for child_id, course_info, assignments in entries:
                by_id[child_id]['courses'].append(course_info)
                by_id[child_id]['assignments'].extend(assignments)
    return {'children': list(by_id.values()), 'warnings': warnings, 'fetched_at': datetime.now(timezone.utc).isoformat()}


def read_secret():
    with open(TOKEN_FILE, 'r', encoding='utf-8') as secret:
        token = secret.read(4097).strip()
    if not token or len(token) > 4096 or '\n' in token or '\r' in token:
        raise ValueError('Invalid secret')
    return token


def read_encryption_secret():
    if not ENCRYPTION_KEY_FILE:
        return read_secret()
    with open(ENCRYPTION_KEY_FILE, 'r', encoding='utf-8') as secret:
        value = secret.read(4097).strip()
    if not value or len(value) > 4096 or '\n' in value or '\r' in value:
        raise ValueError('Invalid encryption secret')
    return value



CACHE_MAGIC = b'SWK1'


def cache_key(token, salt):
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=salt, info=b'schoolweek-cache-v1').derive(token.encode('utf-8'))


def write_cache(token, dashboard):
    if not CACHE_FILE:
        return
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    salt, nonce = os.urandom(16), os.urandom(12)
    payload = json.dumps(dashboard, separators=(',', ':')).encode('utf-8')
    encrypted = CACHE_MAGIC + salt + nonce + AESGCM(cache_key(token, salt)).encrypt(nonce, payload, CACHE_MAGIC)
    target = Path(CACHE_FILE)
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(dir=target.parent, prefix='.snapshot-', delete=False) as tmp:
            tmp_path = tmp.name
            if hasattr(os, 'fchmod'):
                os.fchmod(tmp.fileno(), 0o600)
            tmp.write(encrypted)
            tmp.flush()
            os.fsync(tmp.fileno())
        os.replace(tmp_path, target)
    finally:
        if tmp_path and os.path.exists(tmp_path):
            os.unlink(tmp_path)


def read_cache(token):
    if not CACHE_FILE:
        return None
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.exceptions import InvalidTag
    try:
        raw = Path(CACHE_FILE).read_bytes()
        if len(raw) < 48 or raw[:4] != CACHE_MAGIC:
            raise ValueError('Invalid cache')
        salt, nonce, ciphertext = raw[4:20], raw[20:32], raw[32:]
        payload = AESGCM(cache_key(token, salt)).decrypt(nonce, ciphertext, CACHE_MAGIC)
        result = json.loads(payload)
        if not isinstance(result, dict) or not isinstance(result.get('children'), list) or not result.get('fetched_at'):
            raise ValueError('Invalid cache data')
        return result
    except FileNotFoundError:
        return None
    except (OSError, ValueError, InvalidTag, UnicodeError, json.JSONDecodeError):
        raise ValueError('Cache unavailable') from None


# Parent settings and hidden IDs share the encrypted volume, separate from the
# replaceable Canvas snapshot. Never silently overwrite unreadable settings.
@contextmanager
def locked_private():
    # Coordinate both request threads and the separate PIN-setup process.
    with private_lock:
        if not PRIVATE_FILE:
            raise ValueError('Parent controls are not configured on this installation.')
        lock_path = Path(PRIVATE_FILE).with_suffix('.lock')
        with open(lock_path, 'a+b') as lock:
            os.chmod(lock_path, 0o600)
            if fcntl:
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            else:
                lock.seek(0, os.SEEK_END)
                if lock.tell() == 0:
                    lock.write(b'\0')
                    lock.flush()
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
            try:
                yield
            finally:
                if fcntl:
                    fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
                else:
                    lock.seek(0)
                    msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)


def read_private():
    if not PRIVATE_FILE or not TOKEN_FILE:
        raise ValueError('Parent controls are not configured on this installation.')
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.exceptions import InvalidTag
    try:
        raw = Path(PRIVATE_FILE).read_bytes()
    except FileNotFoundError:
        return {'hidden': {}}
    try:
        if len(raw) < 48 or raw[:4] != b'SWP1':
            raise ValueError('Invalid settings')
        value = json.loads(AESGCM(cache_key(read_encryption_secret(), raw[4:20])).decrypt(raw[20:32], raw[32:], b'SWP1'))
        if not isinstance(value, dict) or not isinstance(value.get('hidden'), dict):
            raise ValueError('Invalid settings')
        return value
    except (InvalidTag, ValueError, UnicodeError, json.JSONDecodeError):
        raise ValueError('Parent settings cannot be opened. Check the Canvas token.') from None


def write_private(value):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    salt, nonce = os.urandom(16), os.urandom(12)
    raw = b'SWP1' + salt + nonce + AESGCM(cache_key(read_encryption_secret(), salt)).encrypt(nonce, json.dumps(value).encode(), b'SWP1')
    target = Path(PRIVATE_FILE)
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(dir=target.parent, prefix='.parent-', delete=False) as tmp:
            tmp_path = tmp.name
            if hasattr(os, 'fchmod'):
                os.fchmod(tmp.fileno(), 0o600)
            tmp.write(raw)
            tmp.flush()
            os.fsync(tmp.fileno())
        os.replace(tmp_path, target)
    finally:
        if tmp_path and os.path.exists(tmp_path):
            os.unlink(tmp_path)


def password_hash(password, salt):
    return hashlib.pbkdf2_hmac('sha256', password.encode('utf-8'), salt, 600000).hex()


def setup_parent_password():
    password = getpass.getpass('New 4-character dashboard PIN: ')
    confirm = getpass.getpass('Confirm dashboard PIN: ')
    if len(password) != 4 or password != confirm:
        raise ValueError('PINs must match and be exactly 4 characters.')
    with locked_private():
        settings = read_private()
        salt = os.urandom(16)
        settings['password'] = {'salt': salt.hex(), 'hash': password_hash(password, salt)}
        write_private(settings)
    print('Dashboard PIN saved. Existing hidden assignments were preserved.')


def save_snapshot(token, dashboard):
    try:
        write_cache(read_encryption_secret() if ENCRYPTION_KEY_FILE else token, dashboard)
        warning = ''
    except (OSError, ValueError):
        warning = 'Could not save the encrypted cache; this data is available only until restart.'
    with state_lock:
        state.update(token=token, data=dashboard, status='connected', error='', cache_warning=warning)

def load_secret_and_connect():
    try:
        token = read_secret()
        try:
            cached = read_cache(read_encryption_secret() if ENCRYPTION_KEY_FILE else token)
        except ValueError:
            cached = None
            with state_lock:
                state['cache_warning'] = 'The previous encrypted cache could not be opened; a fresh sync is required.'
        with state_lock:
            state.update(token=token, data=cached, status='loading', error='')
        with refresh_lock:
            dashboard = get_dashboard(token)
            save_snapshot(token, dashboard)
    except Exception:
        # Do not log exception text: upstream errors can contain account data.
        with state_lock:
            state.update(status='error', error='Automatic connection failed. Check the token, Canvas access, and network; then retry.')


def scheduled_refresh():
    # Keep the last successful snapshot on failures; only one sync runs at a time.
    if not refresh_lock.acquire(blocking=False):
        return False
    try:
        with state_lock:
            token = state['token']
        if not token:
            token = read_secret()
        with state_lock:
            state.update(status='loading', error='')
        dashboard = get_dashboard(token)
        save_snapshot(token, dashboard)
        return True
    except Exception:
        # Do not log exception text: upstream errors can contain account data.
        with state_lock:
            state.update(status='error', error='Scheduled refresh failed. Check Canvas access and your network.')
        return False
    finally:
        refresh_lock.release()


def run_schedule():
    last_run = None
    while True:
        now = datetime.now(LOCAL_TIMEZONE)
        key = (now.date(), now.strftime('%H:%M'))
        if key[1] in REFRESH_TIMES and key != last_run:
            last_run = key
            scheduled_refresh()
        threading.Event().wait(20)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass
    def send(self, status, data, kind):
        self.send_response(status)
        self.send_header('Content-Type', kind)
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Content-Security-Policy', "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'")
        self.send_header('X-Frame-Options', 'DENY')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('Cross-Origin-Resource-Policy', 'same-origin')
        self.end_headers()
        self.wfile.write(data)
    def valid_host(self):
        host = self.headers.get('Host', '').split(':')[0]
        if host == 'localhost':
            return True
        try:
            return ipaddress.ip_address(host).version == 4 and (ipaddress.ip_address(host).is_private or ipaddress.ip_address(host).is_loopback)
        except ValueError:
            return False
    def do_GET(self):
        if not self.valid_host():
            return self.send(403, b'Forbidden', 'text/plain')
        if self.path == '/api/dashboard':
            with state_lock:
                data = state['data']
                status = state['status']
                error = state['error']
                cache_warning = state['cache_warning']
            return self.send(200, json.dumps({'connected': data is not None, 'data': data, 'status': status, 'error': error, 'cache_warning': cache_warning, 'managed': bool(TOKEN_FILE), 'canvas_origin': BASE}).encode(), 'application/json')
        if self.path == '/api/hidden':
            try:
                with locked_private():
                    settings = read_private()
                return self.send(200, json.dumps({'hidden': settings['hidden'], 'configured': bool(settings.get('password'))}).encode(), 'application/json')
            except (OSError, ValueError):
                return self.send(503, json.dumps({'error': 'Parent settings are unavailable.'}).encode(), 'application/json')
        files = {'/': ('index.html', 'text/html; charset=utf-8'), '/app.js': ('app.js', 'text/javascript; charset=utf-8'), '/style.css': ('style.css', 'text/css; charset=utf-8')}
        if self.path not in files:
            return self.send(404, b'Not found', 'text/plain')
        filename, kind = files[self.path]
        self.send(200, (ROOT / filename).read_bytes(), kind)
    def do_POST(self):
        origin = self.headers.get('Origin', '')
        if not self.valid_host() or origin != 'http://' + self.headers.get('Host', '') or self.path not in ('/api/dashboard', '/api/refresh', '/api/hidden'):
            return self.send(403, b'Forbidden', 'text/plain')
        try:
            if self.path == '/api/hidden':
                length = int(self.headers.get('Content-Length', '0'))
                if length <= 0 or length > 65536:
                    raise ValueError('Invalid request')
                body = json.loads(self.rfile.read(length))
                if not isinstance(body, dict) or not isinstance(body.get('password'), str) or len(body['password']) > 256 or not isinstance(body.get('student'), str) or not isinstance(body.get('keys'), list) or not 1 <= len(body['keys']) <= 500 or body.get('action') not in ('hide', 'unhide'):
                    raise ValueError('Invalid request')
                student, keys = body['student'], body['keys']
                if not all(isinstance(k, str) and len(k) <= 512 for k in keys):
                    raise ValueError('Invalid request')
                with locked_private():
                    now = time.monotonic()
                    failed_attempts[:] = [t for t in failed_attempts if now-t < 60]
                    if len(failed_attempts) >= 5:
                        return self.send(429, json.dumps({'error': 'Too many attempts. Try again in a minute.'}).encode(), 'application/json')
                    settings = read_private()
                    stored = settings.get('password')
                    if not stored:
                        return self.send(403, json.dumps({'error': 'Set up a dashboard PIN on the host computer first.'}).encode(), 'application/json')
                    valid = hmac.compare_digest(password_hash(body['password'], bytes.fromhex(stored['salt'])), stored['hash'])
                    if not valid:
                        failed_attempts.append(now)
                        return self.send(403, json.dumps({'error': 'Incorrect password.'}).encode(), 'application/json')
                    with state_lock:
                        dashboard = state['data'] or {}
                    child = next((c for c in dashboard.get('children', []) if str(c.get('id', c.get('name'))) == student), None)
                    available = {json.dumps([str(a.get('course_id') or a.get('course') or ''), str(a.get('id') or a.get('name'))], separators=(',', ':'), ensure_ascii=False) for a in child.get('assignments', [])} if child else set()
                    if not set(keys) <= available:
                        return self.send(400, json.dumps({'error': 'Some selected assignments are no longer available. Refresh and try again.'}).encode(), 'application/json')
                    current = set(settings['hidden'].get(student, []))
                    if body['action'] == 'hide': current.update(keys)
                    else: current.difference_update(keys)
                    settings['hidden'][student] = sorted(current)
                    write_private(settings)
                    failed_attempts.clear()
                return self.send(200, json.dumps({'hidden': settings['hidden']}).encode(), 'application/json')
            if self.path == '/api/dashboard':
                if TOKEN_FILE:
                    return self.send(403, json.dumps({'error': 'This installation uses a host-managed token. Update the secret on the host and recreate the container.'}).encode(), 'application/json')
                # Never transmit the parent token over the unencrypted home network.
                if not ipaddress.ip_address(self.client_address[0]).is_loopback:
                    return self.send(403, json.dumps({'error': 'Connect Canvas on the computer hosting the dashboard.'}).encode(), 'application/json')
                length = int(self.headers.get('Content-Length', '0'))
                if length <= 0 or length > 4096:
                    raise ValueError('Invalid request')
                body = json.loads(self.rfile.read(length))
                if not isinstance(body, dict) or not isinstance(body.get('token'), str):
                    raise ValueError('Invalid token')
                token = body['token'].strip()
                if not token or '\n' in token or '\r' in token:
                    raise ValueError('Invalid token')
            if not refresh_lock.acquire(blocking=False):
                return self.send(409, json.dumps({'error': 'A refresh is already in progress.'}).encode(), 'application/json')
            try:
                if self.path == '/api/refresh':
                    with state_lock:
                        token = state['token']
                    if not token and TOKEN_FILE:
                        token = read_secret()
                    if not token:
                        return self.send(400, json.dumps({'error': 'Connect Canvas on the host computer first.'}).encode(), 'application/json')
                with state_lock:
                    state.update(status='loading', error='')
                data = get_dashboard(token)
                save_snapshot(token, data)
            finally:
                refresh_lock.release()
            self.send(200, json.dumps(data).encode(), 'application/json')
        except HTTPError as e:
            with state_lock:
                state.update(status='error', error='Canvas rejected the connection. Check the token and account access.')
            message = 'Canvas rejected the token or access to this account.' if e.code in (401, 403) else f'Canvas returned an error (HTTP {e.code}).'
            self.send(502, json.dumps({'error': message}).encode(), 'application/json')
        except (ValueError, OSError, TypeError, KeyError) as e:
            if self.path == '/api/hidden':
                status = 400 if isinstance(e, (ValueError, TypeError, KeyError)) else 503
                return self.send(status, json.dumps({'error': 'Could not update hidden assignments. Check the selection and parent settings.'}).encode(), 'application/json')
            with state_lock:
                state.update(status='error', error='Could not connect to Canvas. Check your connection and token.')
            return self.send(502, json.dumps({'error': 'Could not connect to Canvas. Check your connection and token.'}).encode(), 'application/json')
        except Exception:
            with state_lock:
                state.update(status='error', error='Could not connect to Canvas. Check your connection and token.')
            self.send(502, json.dumps({'error': 'Could not connect to Canvas. Check your connection and token.'}).encode(), 'application/json')

if __name__ == '__main__':
    if sys.argv[1:] == ['--set-parent-password']:
        try:
            setup_parent_password()
        except (OSError, ValueError) as error:
            print(str(error), file=sys.stderr)
            sys.exit(1)
        sys.exit(0)
    bind_address = os.environ.get('SCHOOLWEEK_BIND', '127.0.0.1')
    port = int(os.environ.get('SCHOOLWEEK_PORT', '8765'))
    server = ThreadingHTTPServer((bind_address, port), Handler)
    if TOKEN_FILE:
        with state_lock:
            state['status'] = 'loading'
        threading.Thread(target=load_secret_and_connect, daemon=True).start()
        threading.Thread(target=run_schedule, daemon=True).start()
    print(f'Schoolweek dashboard: http://127.0.0.1:{port}', flush=True)
    if bind_address != '127.0.0.1':
        print('The dashboard is listening beyond localhost; restrict network access appropriately.', flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
