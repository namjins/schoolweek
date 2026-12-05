#!/usr/bin/env python3
"""Home-network Canvas dashboard with an optional encrypted snapshot."""
import json
import hashlib
import hmac
import time
import sys
import getpass
import warnings
import errno
try:
    import fcntl
except ImportError:  # Windows
    fcntl = None
    import msvcrt
from contextlib import contextmanager
from email.message import Message
import os
import ipaddress
import socket
import threading
import tempfile
import re
from http.client import HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from pathlib import Path
from urllib.parse import urlencode, urljoin, urlparse
from urllib.request import Request
from urllib.error import HTTPError, URLError
from uuid import uuid4
from canvas_connection import RefreshTimeout, canvas_opener, canvas_user, normalize_origin, read_canvas_json

BASE = normalize_origin(os.environ.get('SCHOOLWEEK_CANVAS_URL', 'https://canvas.instructure.com'))
_canvas_url = urlparse(BASE)
_canvas_port = _canvas_url.port
CANVAS_ENDPOINT = (_canvas_url.hostname, 443 if _canvas_port is None else _canvas_port)
ROOT = Path(__file__).resolve().parent / 'static'
state_lock = threading.Lock()
refresh_lock = threading.Lock()
refresh_deadline = None
state = {'token': '', 'data': None, 'status': 'disconnected', 'error': '', 'cache_warning': '', 'cache_backup': '', 'account_session': ''}
TOKEN_FILE = os.environ.get('SCHOOLWEEK_TOKEN_FILE', '')
ORIGIN_FILE = os.environ.get('SCHOOLWEEK_CANVAS_ORIGIN_FILE', '')
ENCRYPTION_KEY_FILE = os.environ.get('SCHOOLWEEK_ENCRYPTION_KEY_FILE', '')
CACHE_FILE = os.environ.get('SCHOOLWEEK_CACHE_FILE', '')
PRIVATE_FILE = os.environ.get('SCHOOLWEEK_PRIVATE_FILE', '')
private_lock = threading.Lock()
failed_attempts = []
MAX_HIDE_KEYS = 500
REFRESH_TIMES = frozenset(('06:30', '12:00', '15:00', '20:00'))
LOCAL_TIMEZONE = ZoneInfo(os.environ.get('SCHOOLWEEK_TIMEZONE', 'America/Denver'))



def on_canvas_origin(url):
    try:
        parsed = urlparse(url)
        port = parsed.port
        return (parsed.scheme == 'https' and parsed.username is None
                and (parsed.hostname, 443 if port is None else port) == CANVAS_ENDPOINT)
    except ValueError:
        return False


class CanvasNotReached(URLError):
    pass


class CanvasDiscoveryOffline(OSError):
    pass


def next_canvas_page(headers, url):
    for header in headers.get_all('Link', []):
        for match in re.finditer(r'<([^<>]+)>((?:[^,"<>]|"(?:[^"\\]|\\.)*")*)', header):
            parameters = Message()
            parameters['Content-Type'] = 'application/octet-stream' + match[2]
            relation = parameters.get_param('rel')
            if isinstance(relation, str) and 'next' in relation.lower().split():
                return urljoin(url, match[1])
    return None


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
        if not on_canvas_origin(url):
            raise ValueError('Canvas returned an unsafe pagination link')
        request = Request(url, headers={'Authorization': 'Bearer ' + token, 'Accept': 'application/json'})
        try:
            data, headers = read_canvas_json(request, refresh_deadline, canvas_opener)
        except URLError as error:
            reason = error.reason
            if len(visited) == 1 and (isinstance(reason, (socket.gaierror, ConnectionRefusedError))
                    or isinstance(reason, OSError) and reason.errno in (errno.ENETUNREACH, errno.EHOSTUNREACH, errno.ENETDOWN)):
                raise CanvasNotReached(reason) from error
            raise
        if list_key and isinstance(data, dict):
            data = data.get(list_key)
        if not isinstance(data, list) or any(not isinstance(item, dict) for item in data):
            raise ValueError('Canvas returned an unexpected response')
        result.extend(data)
        url = next_canvas_page(headers, url)
    return result



def assignment_url(course_id, assignment):
    # Canvas may omit html_url in embedded assignment data. Only construct a
    # fallback for numeric Canvas IDs; never link to an arbitrary host.
    url = assignment.get('html_url')
    if isinstance(url, str) and on_canvas_origin(url):
        return url
    assignment_id = str(assignment.get('id', ''))
    course_id = str(course_id)
    if course_id.isascii() and course_id.isdigit() and assignment_id.isascii() and assignment_id.isdigit():
        return f'{BASE}/courses/{course_id}/assignments/{assignment_id}'
    return ''


def remove_course_from_current_view(token, child_id, course_id):
    with state_lock:
        dashboard = state['data']
        if dashboard is None or token != state['token']:
            return
        children = [
            dict(child, courses=[c for c in child.get('courses', []) if str(c.get('id')) != course_id],
                 assignments=[a for a in child.get('assignments', []) if str(a.get('course_id')) != course_id])
            if str(child['id']) == child_id else child
            for child in dashboard['children']
        ]
        state['data'] = dict(dashboard, children=children, view_revision=uuid4().hex)


def clear_current_account(token):
    with state_lock:
        if token == state['token']:
            state.update(data=None, account_session='')


def keep_current_students(token, keep):
    with state_lock:
        current = state['data'] if token == state['token'] else None
        if current is not None:
            children = [child for child in current['children'] if keep(str(child['id']), current)]
            if len(children) != len(current['children']):
                state['data'] = dict(current, children=children, view_revision=uuid4().hex)


def get_dashboard(token):
    with state_lock:
        previous = (state['data'] or {}) if token == state['token'] else {}
    old_children = {str(child['id']): child for child in previous.get('children', [])}
    observer_error = None
    try:
        children = canvas('users/self/observees', token, {'per_page': 100})
    except CanvasNotReached as error:
        raise CanvasDiscoveryOffline('Could not reach Canvas to start the refresh.') from error
    except HTTPError as error:
        if error.code not in (403, 404):
            raise
        error.close()
        observer_error = error
        children = []
        keep_current_students(token, lambda child_id, dashboard: child_id == dashboard.get('self_id'))
        old_children = {child_id: child for child_id, child in old_children.items() if child_id == previous.get('self_id')}
    courses = canvas('courses', token, {'enrollment_state': 'active', 'include[]': ['observed_users', 'teachers'], 'per_page': 100})
    discovery_warnings = []
    student_lookup_failed = False
    observer_available = bool(children) or any(course.get('observed_users') for course in courses)
    student_course_ids = set()
    self_id = None
    try:
        student_courses = canvas('courses', token, {'enrollment_state': 'active', 'enrollment_type': 'student', 'per_page': 100})
        student_course_ids = {str(course['id']) for course in student_courses}
        if student_course_ids:
            user = canvas_user(token, BASE, refresh_deadline)
            self_id = str(user['id'])
            if not any(str(child['id']) == self_id for child in children):
                children.append({'id': self_id, 'name': user.get('name') or user.get('short_name') or 'Student'})
            known_courses = {str(course['id']) for course in courses}
            courses.extend(course for course in student_courses if str(course['id']) not in known_courses)
        elif observer_error and not observer_available:
            raise observer_error
    except (OSError, ValueError, HTTPException) as error:
        if not observer_available or isinstance(error, HTTPError) and error.code == 401:
            raise
        if isinstance(error, HTTPError):
            error.close()
        student_lookup_failed = not isinstance(error, HTTPError) or error.code not in (403, 404)
        if not student_lookup_failed:
            keep_current_students(token, lambda child_id, dashboard: 'self_id' in dashboard and child_id != dashboard['self_id'])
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
        incomplete_students = set()
        denied_students = set()
        course_id = str(course['id'])
        submission_error = None
        observed = course.get('observed_users') or []
        ids = {str(u['id']) for u in observed if u.get('id') is not None}
        if self_id is not None and str(course['id']) in student_course_ids:
            ids.add(self_id)
        ids.update(str(e['associated_user_id']) for e in (course.get('enrollments') or []) if e.get('associated_user_id'))
        try:
            periods = []
            for period in canvas(f"courses/{course['id']}/grading_periods", token, {'per_page': 100}, list_key='grading_periods'):
                start, end = period.get('start_date'), period.get('end_date')
                if period.get('id') is None or not isinstance(start, str) or not isinstance(end, str):
                    raise ValueError('Incomplete grading period')
                start_date, end_date = (datetime.fromisoformat(value.replace('Z', '+00:00')) for value in (start, end))
                if start_date.tzinfo is None or end_date.tzinfo is None or start_date > end_date:
                    raise ValueError('Invalid grading period dates')
                periods.append({'id': str(period['id']), 'title': period.get('title', 'Grading period'), 'start': start, 'end': end})
        except (OSError, ValueError, HTTPException) as error:
            if isinstance(error, HTTPError):
                error.close()
                if error.code == 401:
                    raise
            periods = []
            warnings.append(f"Grading periods are unavailable for {course.get('name', 'a course')}. Missing and late work from this course appears under Period unknown.")
        entries = []
        for child_id in ids & by_id.keys():
            teachers = [{'name': t.get('display_name') or t.get('name') or 'Teacher', 'email': t.get('email') or ''} for t in (course.get('teachers') or [])]
            course_info = {'id': course_id, 'name': course.get('name', 'Course'), 'teachers': teachers, 'periods': periods}
            assignments = []
            try:
                submissions = canvas(f"courses/{course['id']}/students/submissions", token, {'student_ids[]': [child_id], 'include[]': ['assignment'], 'per_page': 100})
            except (OSError, ValueError, HTTPException) as error:
                if isinstance(error, HTTPError):
                    error.close()
                    if error.code == 401:
                        raise
                    if error.code in (403, 404):
                        remove_course_from_current_view(token, child_id, course_id)
                        denied_students.add(child_id)
                        warnings.append(f"Canvas no longer provides access to submissions for {course_info['name']} for {by_id[child_id]['name']}.")
                        continue
                submission_error = error
                incomplete_students.add(child_id)
                warnings.append(f"Canvas did not return submissions for {course_info['name']} for {by_id[child_id]['name']}.")
                continue
            period_by_assignment = {}
            ambiguous_periods = set()
            for period in periods:
                try:
                    period_subs = canvas(f"courses/{course['id']}/students/submissions", token, {'student_ids[]': [child_id], 'grading_period_id': period['id'], 'per_page': 100})
                    for item in period_subs:
                        if item.get('assignment_id') is None:
                            raise ValueError('Incomplete grading-period membership')
                        assignment_id = str(item['assignment_id'])
                        if assignment_id in period_by_assignment and period_by_assignment[assignment_id] != period['id']:
                            ambiguous_periods.add(assignment_id)
                        else:
                            period_by_assignment[assignment_id] = period['id']
                except (OSError, ValueError, HTTPException) as error:
                    if isinstance(error, HTTPError):
                        error.close()
                        if error.code == 401:
                            raise
                    warnings.append(f"Could not determine all grading periods for {course.get('name', 'a course')} for {by_id[child_id]['name']}.")
                    period_by_assignment.clear()
                    break
            missing_details = set()
            resolved_ids = set()
            for sub in submissions:
                a = sub.get('assignment')
                assignment_id = (a.get('id') if isinstance(a, dict) else None) or sub.get('assignment_id')
                assignment_id = str(assignment_id) if isinstance(assignment_id, (str, int)) and assignment_id else None
                if sub.get('excused') or isinstance(a, dict) and a.get('published') is False:
                    if assignment_id is not None:
                        resolved_ids.add(assignment_id)
                    continue
                if not isinstance(a, dict) or a.get('id') is None:
                    missing_details.add(assignment_id)
                    continue
                resolved_ids.add(str(a['id']))
                assignments.append({'id': str(a.get('id', '')), 'name': a.get('name', 'Untitled assignment'), 'course': course.get('name', 'Course'), 'course_id': str(course['id']), 'period_id': None if str(a.get('id', '')) in ambiguous_periods else period_by_assignment.get(str(a.get('id', ''))), 'score': sub.get('score'), 'grade_matches_current_submission': sub.get('grade_matches_current_submission'), 'points_possible': a.get('points_possible'), 'due': sub.get('cached_due_date') or a.get('due_at'), 'url': assignment_url(course['id'], a), 'missing': bool(sub.get('missing')), 'late': bool(sub.get('late')), 'state': sub.get('workflow_state', ''), 'submitted_at': sub.get('submitted_at'), 'submission_types': a.get('submission_types', [])})
            if missing_details:
                warnings.append(f"Canvas omitted assignment details in {course_info['name']} for {by_id[child_id]['name']}.")
                for old in old_children.get(child_id, {}).get('assignments', []):
                    assignment_id = str(old['id'])
                    if (str(old['course_id']) != course_id or assignment_id in resolved_ids
                            or assignment_id not in missing_details):
                        continue
                    stale_since = old.get('stale_since') or previous['fetched_at']
                    if assignment_id in ambiguous_periods:
                        period_id = None
                    else:
                        period_id = period_by_assignment.get(assignment_id)
                    assignments.append(dict(old, period_id=period_id, stale_since=stale_since))
                    warnings.append(f"{old.get('name', 'An assignment')} in {course_info['name']} for {by_id[child_id]['name']} is from an earlier sync ({stale_since}). Canvas did not supply its details.")
            entries.append((child_id, course_info, assignments))
        uncertain_students = by_id.keys() if not ids else set()
        if not ids and by_id:
            warnings.append(f"Canvas did not identify the observed student for {course.get('name', 'a course')}; that course was skipped.")
        elif ids - by_id.keys():
            warnings.append(f"Canvas did not return a linked student profile for {course.get('name', 'a course')}; some assignments may be missing.")
        return course_id, entries, warnings, incomplete_students | uncertain_students, denied_students, submission_error

    warnings = discovery_warnings

    def retain_course(child_id, course):
        old_child = old_children[child_id]
        child = by_id.setdefault(child_id, {'id': child_id, 'name': old_child['name'], 'courses': [], 'assignments': []})
        stale_since = course.get('stale_since') or previous['fetched_at']
        child['courses'].append(dict(course, stale_since=stale_since))
        child['assignments'].extend(
            dict(a, stale_since=a.get('stale_since') or stale_since)
            for a in old_child['assignments'] if str(a.get('course_id')) == str(course['id'])
        )
        warnings.append(f"{course['name']} for {child['name']} is from an earlier sync ({stale_since}). Individual assignments may have older dates.")

    # A small fixed limit avoids flooding Canvas while reducing long serial waits.
    def load_course_result(course):
        try:
            return load_course(course)
        except Exception as error:
            if isinstance(error, HTTPError) and error.code == 401:
                clear_current_account(token)
            return error

    with ThreadPoolExecutor(max_workers=3) as executor:
        course_results = list(executor.map(load_course_result, courses))
    failures = [result for result in course_results if isinstance(result, Exception)]
    if failures:
        raise next((error for error in failures if isinstance(error, HTTPError) and error.code == 401), failures[0])
    if not any(entries for _, entries, _, _, _, _ in course_results):
        error = next((error for _, _, _, _, _, error in course_results if error is not None), None)
        if error is not None:
            raise error
    denied_courses = {}
    for course_id, entries, course_warnings, incomplete, denied, _ in course_results:
        denied_courses[course_id] = denied
        warnings.extend(course_warnings)
        retained = set()
        for child_id in incomplete & old_children.keys():
            old_course = next((c for c in old_children[child_id].get('courses', []) if str(c['id']) == course_id), None)
            if old_course:
                retain_course(child_id, old_course)
                retained.add(child_id)
        for child_id, course_info, assignments in entries:
            if child_id not in retained:
                by_id[child_id]['courses'].append(course_info)
                by_id[child_id]['assignments'].extend(assignments)
    if student_lookup_failed:
        self_id = previous.get('self_id')
        if 'self_id' not in previous and old_children:
            try:
                self_id = str(canvas_user(token, BASE, refresh_deadline)['id'])
            except HTTPError as error:
                if error.code == 401:
                    raise
                error.close()
            except (OSError, ValueError, HTTPException):
                pass
        if self_id in old_children:
            known = {str(c['id']) for c in by_id.get(self_id, {}).get('courses', [])}
            for course in old_children[self_id].get('courses', []):
                course_id = str(course['id'])
                if course_id not in known and self_id not in denied_courses.get(course_id, ()):
                    retain_course(self_id, course)
    return {'children': list(by_id.values()), 'self_id': self_id, 'warnings': warnings, 'fetched_at': datetime.now(timezone.utc).isoformat()}


class CanvasOriginError(ValueError):
    pass


def require_bound_origin():
    if not ORIGIN_FILE:
        return
    try:
        origin = Path(ORIGIN_FILE).read_text(encoding='utf-8').strip()
    except FileNotFoundError:
        raise CanvasOriginError('Confirm the original Canvas address on the host before Schoolweek can connect. See the README.') from None
    if origin != BASE:
        raise CanvasOriginError('The Canvas address changed. Restore the original address or set up a separate installation.')


def write_docker_binding(path, value, *, replace=False):
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, prefix='.binding-', delete=False) as output:
            temporary = Path(output.name)
            output.write(value)
            output.flush()
            os.fsync(output.fileno())
        if replace:
            os.replace(temporary, path)
        else:
            os.link(temporary, path)
        sync_parent(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def bind_canvas_origin(address):
    if not ORIGIN_FILE or normalize_origin(address) != BASE:
        raise ValueError('The confirmed Canvas address must match this Docker installation.')
    target = Path(ORIGIN_FILE)
    try:
        write_docker_binding(target, BASE + '\n')
    except FileExistsError:
        with target.open('rb') as record:
            if fcntl:
                fcntl.flock(record.fileno(), fcntl.LOCK_EX)
            if target.stat().st_size == 0:
                write_docker_binding(target, BASE + '\n', replace=True)
            else:
                require_bound_origin()
    verify_docker_account(read_secret(), allow_new=True)


def read_secret():
    require_bound_origin()
    with open(TOKEN_FILE, 'r', encoding='utf-8') as secret:
        return validate_canvas_token(secret.read(4097))


def validate_canvas_token(value):
    token = value.strip()
    if not token or len(token) > 4096 or '\n' in token or '\r' in token:
        raise ValueError('Invalid secret')
    return token


def check_legacy_docker_token(token):
    for filename, read in ((PRIVATE_FILE, read_private), (CACHE_FILE, read_cache)):
        if filename and Path(filename).is_file():
            try:
                read(token)
                return True
            except ValueError:
                break
    else:
        # Keep the account check in place if only encrypted backups remain.
        for filename, read in ((PRIVATE_FILE, read_private), (CACHE_FILE, read_cache)):
            if not filename:
                continue
            target = Path(filename)
            backups = list(target.parent.glob(f'{target.stem}-backup-*{target.suffix}'))
            for backup in backups:
                try:
                    if read(token, backup) is not None:
                        return True
                except ValueError:
                    pass
            if backups:
                break
        else:
            return False
    raise CanvasOriginError('Use the original token that opens the saved Docker data to verify this installation. See the README.')


def read_docker_account(path):
    try:
        saved = json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        return None
    if not isinstance(saved, dict) or not isinstance(saved.get('id'), str) or not saved['id'] or not re.fullmatch('[0-9a-f]{64}', str(saved.get('token_sha256', ''))):
        raise CanvasOriginError('The saved Canvas account record is invalid. Restore it from a backup.')
    return saved


def verify_docker_account(token, *, allow_new=False):
    if not ORIGIN_FILE:
        return
    path = Path(ORIGIN_FILE).with_name('canvas-account.json')
    saved = read_docker_account(path)
    fingerprint = hashlib.sha256(token.encode()).hexdigest()
    if saved and saved.get('token_sha256') == fingerprint:
        return
    if saved is None and not check_legacy_docker_token(token) and not allow_new:
        raise CanvasOriginError('Confirm the original Canvas address and account on the host. See the README.')
    try:
        account_id = str(canvas_user(token, BASE, refresh_deadline)['id'])
    except URLError as error:
        reason = error.reason
        if isinstance(reason, (socket.gaierror, ConnectionRefusedError)) or isinstance(reason, OSError) and reason.errno in (errno.ENETUNREACH, errno.EHOSTUNREACH, errno.ENETDOWN):
            raise CanvasDiscoveryOffline('Could not reach Canvas to verify the account.') from error
        raise
    if saved and saved.get('id') != account_id:
        raise CanvasOriginError('The token belongs to another Canvas account. Restore the original account token.')
    value = json.dumps({'id': account_id, 'token_sha256': fingerprint})
    try:
        write_docker_binding(path, value, replace=saved is not None)
    except FileExistsError:
        return verify_docker_account(token)


def check_docker_token(candidate):
    if not ORIGIN_FILE:
        raise ValueError('Use Docker Compose to verify the replacement token.')
    require_bound_origin()
    path = Path(ORIGIN_FILE).with_name('canvas-account.json')
    saved = read_docker_account(path)
    if saved is None:
        verify_docker_account(read_secret())
        saved = read_docker_account(path)
    try:
        account_id = str(canvas_user(candidate, BASE)['id'])
    except (OSError, ValueError, HTTPException, RefreshTimeout):
        raise ValueError('Could not verify the new Canvas token. Check the token and your connection.') from None
    if account_id != saved['id']:
        raise ValueError('The replacement token belongs to another Canvas account.')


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


def read_cache(token, filename=None):
    filename = CACHE_FILE if filename is None else filename
    if not filename:
        return None
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.exceptions import InvalidTag
    try:
        raw = Path(filename).read_bytes()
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


def read_private(key=None, filename=None, *, missing_ok=False):
    if not PRIVATE_FILE or not TOKEN_FILE:
        raise ValueError('Parent controls are not configured on this installation.')
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.exceptions import InvalidTag
    try:
        raw = Path(filename or PRIVATE_FILE).read_bytes()
    except FileNotFoundError:
        if missing_ok:
            return {'hidden': {}}
        raise ValueError('Saved parent settings were not found.') from None
    try:
        if len(raw) < 48 or raw[:4] != b'SWP1':
            raise ValueError('Invalid settings')
        secret = read_encryption_secret() if key is None else key
        value = json.loads(AESGCM(cache_key(secret, raw[4:20])).decrypt(raw[20:32], raw[32:], b'SWP1'))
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


def prompt_parent_password():
    password = hidden_input('New 4-character dashboard PIN: ')
    confirm = hidden_input('Confirm dashboard PIN: ')
    if len(password) != 4 or password != confirm:
        raise ValueError('PINs must match and be exactly 4 characters.')
    salt = os.urandom(16)
    return {'salt': salt.hex(), 'hash': password_hash(password, salt)}


def setup_parent_password():
    password = prompt_parent_password()
    with locked_private():
        if ORIGIN_FILE:
            verify_docker_account(read_secret())
        settings = read_private(missing_ok=True)
        settings['password'] = password
        write_private(settings)
    print('Dashboard PIN saved. Existing hidden assignments were preserved.')


def recover_parent_settings(backup_name=None):
    if not ORIGIN_FILE or not PRIVATE_FILE:
        raise ValueError('Use the personal recovery commands for this installation.')
    token = read_secret()
    target = Path(PRIVATE_FILE)
    source = target
    if backup_name:
        pattern = re.escape(target.stem) + r'-backup-[0-9a-f]{32}' + re.escape(target.suffix)
        if not re.fullmatch(pattern, backup_name):
            raise ValueError('Enter the exact parent backup filename.')
        source = target.with_name(backup_name)
        if not source.is_file():
            raise ValueError('The parent backup was not found.')
    action = input('Type RECOVER to use the original token, or RESET to archive the old settings and choose a new PIN: ')
    if action not in ('RECOVER', 'RESET'):
        raise ValueError('Cancelled. Settings were not changed.')
    if backup_name and action != 'RECOVER':
        raise ValueError('Choose RECOVER when opening a backup.')
    if action == 'RECOVER':
        old_key = hidden_input('Original Canvas token (input is hidden): ').strip()
    else:
        password = prompt_parent_password()
    with locked_private():
        verify_docker_account(token)
        has_current = target.is_file()
        if not has_current and not backup_name:
            raise ValueError('No saved parent settings were found. Use --set-parent-password to choose a PIN.')
        settings = read_private(old_key, source) if action == 'RECOVER' else {'hidden': {}, 'password': password}
        if has_current:
            archive = target.with_name(f'{target.stem}-backup-{uuid4().hex}{target.suffix}')
            os.link(target, archive)
            sync_parent(archive)
        write_private(settings)
    if has_current:
        print(f'Parent settings saved. The previous encrypted file was kept as {archive.name}.')
    else:
        print('Parent settings restored from backup.')


def hidden_input(prompt):
    try:
        with warnings.catch_warnings():
            warnings.simplefilter('error', getpass.GetPassWarning)
            return getpass.getpass(prompt)
    except getpass.GetPassWarning:
        raise ValueError('This terminal cannot hide what you type. Open an interactive terminal and try again.') from None


def snapshot_pending():
    return Path(CACHE_FILE).with_name(Path(CACHE_FILE).name + '.pending')


def sync_parent(path):
    if os.name != 'nt':
        fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def refresh_dashboard(token):
    require_bound_origin()
    # Mark the old cache before checking access so a failed write cannot revive it.
    marker_existed = CACHE_FILE and snapshot_pending().exists()
    if CACHE_FILE:
        try:
            with snapshot_pending().open('ab') as marker:
                os.fsync(marker.fileno())
            sync_parent(snapshot_pending())
        except OSError:
            with state_lock:
                state['cache_warning'] = 'Schoolweek could not prepare the cache for a refresh. Check the folder or volume permissions.'
            raise
    global refresh_deadline
    try:
        refresh_deadline = time.monotonic() + 120
        verify_docker_account(token)
        dashboard = get_dashboard(token)
        if time.monotonic() >= refresh_deadline:
            raise RefreshTimeout('Canvas refresh timed out.')
    except (CanvasDiscoveryOffline, CanvasOriginError):
        if CACHE_FILE and not marker_existed:
            snapshot_pending().unlink(missing_ok=True)
            sync_parent(snapshot_pending())
        raise
    except HTTPError as error:
        error.close()
        if error.code in (401, 403):
            clear_current_account(token)
        raise
    finally:
        refresh_deadline = None
    save_snapshot(token, dashboard)
    return dashboard


def save_snapshot(token, dashboard):
    with state_lock:
        backup = state['cache_backup']
    try:
        key = read_encryption_secret() if ENCRYPTION_KEY_FILE else token
        if CACHE_FILE:
            try:
                read_cache(key)
            except ValueError:
                target = Path(CACHE_FILE)
                archive = target.with_name(f'{target.stem}-backup-{uuid4().hex}{target.suffix}')
                target.rename(archive)
                backup = f'The previous encrypted snapshot was preserved as {archive.name}.'
        write_cache(key, dashboard)
        if CACHE_FILE:
            sync_parent(Path(CACHE_FILE))
            snapshot_pending().unlink(missing_ok=True)
        warning = backup
    except (OSError, ValueError):
        warning = 'Could not save the encrypted cache; this data is available only until restart.'
        if backup:
            warning += ' ' + backup
    with state_lock:
        if token != state['token'] or not state['account_session']:
            state['account_session'] = uuid4().hex
        state.update(token=token, data=dashboard, status='connected', error='', cache_warning=warning, cache_backup=backup)

def load_secret_and_connect():
    with refresh_lock:
        try:
            with state_lock:
                if state['data'] is not None:
                    return
            try:
                token = read_secret()
            except CanvasOriginError as error:
                with state_lock:
                    state.update(status='error', error=str(error))
                return
            try:
                pending = CACHE_FILE and snapshot_pending().exists()
                cached = None if pending else read_cache(read_encryption_secret() if ENCRYPTION_KEY_FILE else token)
            except ValueError:
                cached = None
                with state_lock:
                    state['cache_warning'] = 'The previous encrypted cache could not be opened; a fresh sync is required.'
            with state_lock:
                state.update(token=token, data=cached, status='loading', error='', account_session=uuid4().hex if cached else '')
            refresh_dashboard(token)
        except Exception as error:
            # Do not log exception text: upstream errors can contain account data.
            with state_lock:
                message = str(error) if isinstance(error, (CanvasOriginError, RefreshTimeout)) else 'Automatic connection failed. Check the token, Canvas access, and network; then retry.'
                state.update(status='error', error=message)


def scheduled_refresh():
    # Keep the last successful snapshot on failures; only one sync runs at a time.
    refresh_lock.acquire()
    try:
        with state_lock:
            token = state['token']
        if not token:
            token = read_secret()
        with state_lock:
            state.update(status='loading', error='')
        refresh_dashboard(token)
        return True
    except Exception as error:
        # Do not log exception text: upstream errors can contain account data.
        with state_lock:
            message = str(error) if isinstance(error, (CanvasOriginError, RefreshTimeout)) else 'Scheduled refresh failed. Check Canvas access and your network.'
            state.update(status='error', error=message)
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
        self.send_header('Content-Length', str(len(data)))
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
                account_session = state['account_session']
            return self.send(200, json.dumps({'connected': data is not None, 'data': data, 'status': status, 'error': error, 'cache_warning': cache_warning, 'managed': bool(TOKEN_FILE), 'canvas_origin': BASE, 'account_session': account_session}).encode(), 'application/json')
        if self.path == '/api/hidden':
            try:
                with locked_private():
                    settings = read_private()
                return self.send(200, json.dumps({'hidden': settings['hidden'], 'configured': bool(settings.get('password')), 'max_keys': MAX_HIDE_KEYS}).encode(), 'application/json')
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
            self.send(403, b'Forbidden', 'text/plain')
            # Let the response reach the client even if it already sent a body.
            try:
                self.connection.shutdown(socket.SHUT_WR)
                length = min(int(self.headers.get('Content-Length', '0')), 65536)
                deadline = time.monotonic() + 0.25
                while length > 0 and (remaining := deadline - time.monotonic()) > 0:
                    self.connection.settimeout(remaining)
                    chunk = self.rfile.read1(length)
                    if not chunk:
                        break
                    length -= len(chunk)
            except (OSError, ValueError):
                pass
            return
        try:
            if self.path == '/api/hidden':
                length = int(self.headers.get('Content-Length', '0'))
                if length <= 0 or length > 65536:
                    raise ValueError('Invalid request')
                body = json.loads(self.rfile.read(length))
                if not isinstance(body, dict) or not isinstance(body.get('password'), str) or len(body['password']) > 256 or not isinstance(body.get('student'), str) or not isinstance(body.get('keys'), list) or not 1 <= len(body['keys']) <= MAX_HIDE_KEYS or body.get('action') not in ('hide', 'unhide'):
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
                data = refresh_dashboard(token)
                with state_lock:
                    data = dict(data, account_session=state['account_session'])
                status = 200
            except Exception as error:
                message = 'Could not connect to Canvas. Check your connection and token.'
                if isinstance(error, HTTPError):
                    message = 'Canvas rejected the token or access to this account.' if error.code in (401, 403) else f'Canvas returned an error (HTTP {error.code}).'
                elif isinstance(error, (CanvasOriginError, RefreshTimeout)):
                    message = str(error)
                with state_lock:
                    state.update(status='error', error=message)
                status, data = 502, {'error': message}
            finally:
                refresh_lock.release()
        except (ValueError, OSError, TypeError, KeyError) as e:
            if self.path == '/api/hidden':
                status = 400 if isinstance(e, (ValueError, TypeError, KeyError)) else 503
                return self.send(status, json.dumps({'error': 'Could not update hidden assignments. Check the selection and parent settings.'}).encode(), 'application/json')
            return self.send(400, b'{"error":"Invalid dashboard request."}', 'application/json')
        self.send(status, json.dumps(data).encode(), 'application/json')

def recover_snapshot(name):
    if not CACHE_FILE:
        raise ValueError('Snapshot storage is not configured.')
    target = Path(CACHE_FILE)
    pattern = re.escape(target.stem) + r'-backup-[0-9a-f]{32}' + re.escape(target.suffix)
    if not re.fullmatch(pattern, name):
        raise ValueError('Enter the exact snapshot-backup filename shown on the dashboard.')
    archive = target.with_name(name)
    if not archive.is_file():
        raise ValueError('That archived snapshot was not found.')
    token = hidden_input('Original Canvas token (input is hidden): ').strip()
    data = read_cache(token, archive)
    if data is None:
        raise ValueError('That archived snapshot was not found.')
    print(json.dumps(data, indent=2))


if __name__ == '__main__':
    if sys.argv[1:] == ['--check-docker-token']:
        try:
            check_docker_token(validate_canvas_token(sys.stdin.read(4098)))
        except (OSError, ValueError, HTTPException, RefreshTimeout) as error:
            sys.exit(str(error))
        sys.exit(0)
    if sys.argv[1:2] == ['--bind-canvas-origin']:
        if len(sys.argv) != 3:
            sys.exit('Usage: python server.py --bind-canvas-origin ORIGINAL_CANVAS_ADDRESS')
        try:
            bind_canvas_origin(sys.argv[2])
        except (OSError, ValueError, RefreshTimeout) as error:
            sys.exit(str(error))
        sys.exit(0)
    if sys.argv[1:2] == ['--recover-snapshot']:
        if len(sys.argv) != 3:
            sys.exit('Usage: python server.py --recover-snapshot BACKUP_FILENAME')
        try:
            recover_snapshot(sys.argv[2])
        except (OSError, ValueError, EOFError, getpass.GetPassWarning):
            sys.exit('Could not recover the snapshot. Check the backup filename and original token, and run from an interactive terminal.')
        sys.exit(0)
    if sys.argv[1:] == ['--set-parent-password']:
        try:
            setup_parent_password()
        except (OSError, ValueError, RefreshTimeout) as error:
            print(str(error), file=sys.stderr)
            sys.exit(1)
        sys.exit(0)
    if sys.argv[1:2] == ['--recover-parent-settings']:
        if len(sys.argv) > 3:
            sys.exit('Usage: python server.py --recover-parent-settings [BACKUP_FILENAME]')
        try:
            recover_parent_settings(sys.argv[2] if len(sys.argv) == 3 else None)
        except (OSError, ValueError, EOFError, RefreshTimeout) as error:
            sys.exit(str(error))
        sys.exit(0)
    if len(sys.argv) != 1:
        sys.exit('Unknown Schoolweek command. See the README for setup and recovery commands.')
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
