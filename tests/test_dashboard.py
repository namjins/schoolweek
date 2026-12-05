import json
import subprocess
import sys
import unittest
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.client import IncompleteRead
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from email.message import Message
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.request import Request

import server
from canvas_connection import RejectRedirects, read_canvas_json


class Response:
    def __init__(self, body, link=''):
        self.body = body
        self.headers = Message()
        self.headers['Link'] = link
    def __enter__(self):
        return self
    def __exit__(self, *args):
        pass
    def read(self, *args):
        return json.dumps(self.body).encode()


class CanvasTests(unittest.TestCase):
    def test_assignment_links_use_canvas_host_and_safe_id_fallback(self):
        self.assertEqual(server.assignment_url(8, {'id': 9}), 'https://canvas.instructure.com/courses/8/assignments/9')
        self.assertEqual(server.assignment_url(8, {'id': 9, 'html_url': 'https://evil.example/x'}), 'https://canvas.instructure.com/courses/8/assignments/9')
        self.assertEqual(server.assignment_url('../8', {'id': 9}), '')
        self.assertEqual(server.assignment_url(8, {'id': 9, 'html_url': 'https://canvas.instructure.com/courses/8/assignments/9'}), 'https://canvas.instructure.com/courses/8/assignments/9')

    def test_rejects_redirect_with_credentials(self):
        request = Request('https://canvas.instructure.com/api/v1/courses', headers={'Authorization': 'Bearer secret'})
        self.assertIsNone(RejectRedirects().redirect_request(request, None, 302, 'Found', {}, 'https://other.example/'))

    def test_rejects_cross_origin_and_repeated_pagination(self):
        with patch.object(server.canvas_opener, 'open', return_value=Response([], '<https://evil.example/api>; rel="next"')) as call:
            with self.assertRaises(ValueError):
                server.canvas('courses', 'secret')
            self.assertEqual(call.call_count, 1)
        with patch.object(server.canvas_opener, 'open', return_value=Response([], '<https://canvas.instructure.com/api/v1/courses>; rel="next"')):
            with self.assertRaises(ValueError):
                server.canvas('courses', 'secret')

    def test_wrapped_periods_and_paginated_submissions(self):
        responses = [Response({'grading_periods':[{'id': 1}]}, '<https://CANVAS.instructure.com:443/api/v1/courses/1/grading_periods?page=2>; rel="next"'), Response({'grading_periods':[{'id': 2}]})]
        with patch.object(server.canvas_opener, 'open', side_effect=responses):
            self.assertEqual([x['id'] for x in server.canvas('courses/1/grading_periods', 'secret', list_key='grading_periods')], [1, 2])

    def test_next_link_in_separate_header(self):
        first = Response([{'id': 1}], '<https://canvas.instructure.com/api/v1/courses>; rel="first"')
        first.headers['Link'] = '</api/v1/courses?page=2>; title="Page 2, continued"; rel="next"'
        with patch.object(server.canvas_opener, 'open', side_effect=[first, Response([{'id': 2}])]):
            self.assertEqual([row['id'] for row in server.canvas('courses', 'secret')], [1, 2])

    def test_distinguishes_zero_unknown_and_ambiguous_period(self):
        def fake(path, token, params=None, list_key=None):
            if path == 'users/self/observees': return [{'id': 1, 'name': 'Student'}]
            if path == 'courses' and params.get('enrollment_type') == 'student': return []
            if path == 'courses': return [{'id': 8, 'name': 'Math', 'observed_users':[{'id': 1}]}]
            if path.endswith('/grading_periods'): return [{'id': i, 'title': str(i), 'start_date':'2026-01-01T00:00:00Z', 'end_date':'2026-02-01T00:00:00Z'} for i in (1,2,3)]
            if params.get('grading_period_id'): return [{'assignment_id': 9}]
            return [{'assignment_id': 9, 'assignment': {'id': 9, 'name': 'Work', 'points_possible': 20}, 'score': 0, 'grade_matches_current_submission': False}, {'assignment_id': 10, 'assignment': {'id': 10, 'name': 'Ungraded'}, 'score': None}]
        with patch.object(server, 'canvas', side_effect=fake):
            result = server.get_dashboard('token')
        a, b = result['children'][0]['assignments']
        self.assertIsNone(a['period_id'])
        self.assertEqual(a['score'], 0)
        self.assertFalse(a['grade_matches_current_submission'])
        self.assertIsNone(b['score'])
        self.assertIn('fetched_at', result)

    def test_period_access_failure_warns_without_dropping_assignments(self):
        def fake(path, token, params=None, list_key=None):
            if path == 'users/self/observees': return [{'id': 1, 'name': 'Student'}]
            if path == 'courses' and params.get('enrollment_type') == 'student': return []
            if path == 'courses': return [{'id': 8, 'name': 'Math', 'observed_users':[{'id': 1}]}]
            if path.endswith('/grading_periods'): raise URLError('grading periods unavailable')
            return [{'assignment': {'id': 9, 'name': 'Work'}, 'missing': True}]
        with patch.object(server, 'canvas', side_effect=fake): result = server.get_dashboard('token')
        self.assertTrue(result['warnings'])
        self.assertEqual(len(result['children'][0]['assignments']), 1)
        self.assertIsNone(result['children'][0]['assignments'][0]['period_id'])

    def test_failed_or_incomplete_periods_leave_period_unknown(self):
        def fake(path, token, params=None, list_key=None):
            if path == 'users/self/observees': return [{'id': 1, 'name': 'Student'}]
            if path == 'courses' and params.get('enrollment_type') == 'student': return []
            if path == 'courses': return [{'id': 8, 'name': 'Math', 'observed_users': [{'id': 1}]}]
            if path.endswith('/grading_periods'):
                periods = [{'id': i, 'start_date': '2026-01-01T00:00:00Z', 'end_date': '2026-02-01T00:00:00Z'} for i in (1, 2)]
                if case == 'dates': del periods[1]['end_date']
                return periods
            if params.get('grading_period_id') == '1': return [{'assignment_id': 9}]
            if params.get('grading_period_id') == '2':
                if case == 'request': raise URLError('unavailable')
                return [{}]
            return [{'assignment': {'id': 9, 'name': 'Work'}, 'missing': True}]
        for case in ('request', 'membership', 'dates'):
            with self.subTest(case=case), patch.object(server, 'canvas', side_effect=fake):
                result = server.get_dashboard('token')
                self.assertIsNone(result['children'][0]['assignments'][0]['period_id'])
                self.assertTrue(result['warnings'])

    def test_student_account_loads_own_courses_even_if_observees_forbidden(self):
        from urllib.error import HTTPError
        calls = []
        def fake(path, token, params=None, list_key=None):
            params = params or {}
            calls.append((path, params))
            if path == 'users/self/observees': raise HTTPError('https://canvas.instructure.com', 403, 'Forbidden', {}, None)
            if path == 'courses': return [{'id': 8, 'name': 'Math'}]
            if path.endswith('/grading_periods'): return []
            return [{'assignment': {'id': 9, 'name': 'Practice'}, 'missing': True}]
        with patch.object(server, 'canvas', side_effect=fake), patch.object(server, 'canvas_user', return_value={'id': 17, 'name': 'Student'}):
            result = server.get_dashboard('token')
        self.assertEqual([c['id'] for c in result['children']], ['17'])
        self.assertEqual(result['children'][0]['assignments'][0]['id'], '9')
        self.assertTrue(any(p.get('student_ids[]') == ['17'] for _, p in calls))

    def test_observer_supports_more_than_two_students(self):
        def fake(path, token, params=None, list_key=None):
            params = params or {}
            if path == 'users/self/observees': return [{'id': i, 'name': f'Student {i}'} for i in (1,2,3,4)]
            if path == 'courses' and params.get('enrollment_type') == 'student': return []
            if path == 'courses': return [{'id': 8, 'name': 'Math', 'observed_users': [{'id': i} for i in (1,2,3,4)]}]
            if path.endswith('/grading_periods'): return []
            return [{'assignment': {'id': 9, 'name': 'Practice'}, 'missing': True}]
        with patch.object(server, 'canvas', side_effect=fake): result = server.get_dashboard('token')
        self.assertEqual(len(result['children']), 4)
        self.assertTrue(all(len(child['assignments']) == 1 for child in result['children']))

    def test_failed_student_lookup_preserves_observer_data(self):
        def fake(path, token, params=None, list_key=None):
            params = params or {}
            if path == 'users/self/observees': return [{'id': 1, 'name': 'Student'}]
            if path == 'courses' and params.get('enrollment_type') == 'student': raise URLError('unavailable')
            if path == 'courses': return [{'id': 8, 'name': 'Math', 'observed_users': [{'id': 1}]}]
            if path.endswith('/grading_periods'): return []
            return [{'assignment': {'id': 9, 'name': 'Practice'}, 'missing': True}]
        with patch.object(server, 'canvas', side_effect=fake): result = server.get_dashboard('token')
        self.assertEqual(result['children'][0]['assignments'][0]['id'], '9')
        self.assertTrue(any('own student courses' in warning for warning in result['warnings']))

    def test_student_lookup_failure_without_observer_data_fails_refresh(self):
        def fake(path, token, params=None, list_key=None):
            params = params or {}
            if path == 'users/self/observees': return []
            if path == 'courses' and params.get('enrollment_type') == 'student': raise URLError('unavailable')
            if path == 'courses': return []
            raise AssertionError(path)
        with patch.object(server, 'canvas', side_effect=fake):
            with self.assertRaises(URLError): server.get_dashboard('token')

    def test_student_lookup_failure_keeps_existing_snapshot(self):
        def fake(path, token, params=None, list_key=None):
            if path == 'users/self/observees': return [{'id': 1, 'name': 'Observed'}]
            if path == 'courses' and params.get('enrollment_type') == 'student': raise URLError('unavailable')
            if path == 'courses': return [{'id': 8, 'observed_users': [{'id': 1}]}]
            if path.endswith('/grading_periods'): return []
            return [{'assignment': {'id': 10, 'name': 'New work'}}]
        old = {'fetched_at': '2026-01-01', 'self_id': 'self', 'children': [
            {'id': 'self', 'name': 'Student', 'courses': [{'id': '9', 'name': 'Old course'}], 'assignments': [{'id': '9', 'course_id': '9'}]},
            {'id': '2', 'name': 'Former observee', 'courses': [], 'assignments': []},
        ]}
        with patch.dict(server.state, {'token': 'test-token', 'data': old, 'status': 'connected'}), patch.object(server, 'canvas', side_effect=fake), patch.object(server, 'write_cache') as write:
            self.assertTrue(server.scheduled_refresh())
            children = {child['id']: child for child in server.state['data']['children']}
            self.assertEqual(children['1']['assignments'][0]['id'], '10')
            self.assertEqual(children['self']['assignments'][0]['id'], '9')
            self.assertEqual(children['self']['courses'][0]['stale_since'], '2026-01-01')
            self.assertNotIn('2', children)
            self.assertTrue(any('Old course' in w and 'earlier sync' in w for w in server.state['data']['warnings']))
            write.assert_called_once()
            with patch.object(server, 'TOKEN_FILE', ''):
                new = server.get_dashboard('different-token')
            self.assertEqual([child['id'] for child in new['children']], ['1'])
            self.assertNotIn('Old course', json.dumps(new))
            old.pop('self_id')  # Snapshots saved before this field was added.
            server.state['data'] = old
            rejected = HTTPError(server.BASE, 401, 'Unauthorized', {}, None)
            with patch.object(server, 'canvas_user', side_effect=rejected):
                self.assertFalse(server.scheduled_refresh())
            self.assertIsNone(server.state['data'])

    def test_denied_student_lookup_does_not_restore_saved_courses(self):
        old = {'fetched_at': '2026-01-01', 'self_id': '1', 'children': [
            {'id': '1', 'name': 'Student', 'courses': [{'id': '7', 'name': 'Old'}],
             'assignments': [{'id': '9', 'course_id': '7'}]}]}
        def fake(path, token, params=None, list_key=None):
            if path == 'users/self/observees': return [{'id': 2, 'name': 'Observed'}]
            if path == 'courses' and params.get('enrollment_type') == 'student':
                raise HTTPError(server.BASE, 403, 'Forbidden', {}, None)
            if path == 'courses': return []
            raise AssertionError(path)
        with patch.dict(server.state, token='test-token', data=old), patch.object(server, 'canvas', side_effect=fake):
            result = server.get_dashboard('test-token')
        self.assertNotIn('Old', json.dumps(result))

    def test_student_course_missing_from_general_list_is_included(self):
        def fake(path, token, params=None, list_key=None):
            params = params or {}
            if path == 'users/self/observees': return []
            if path == 'courses': return [{'id': 8, 'name': 'Math'}] if params.get('enrollment_type') == 'student' else []
            if path.endswith('/grading_periods'): return []
            return [{'assignment': {'id': 9, 'name': 'Practice'}, 'missing': True}]
        with patch.object(server, 'canvas', side_effect=fake), patch.object(server, 'canvas_user', return_value={'id': 17, 'name': 'Student'}):
            result = server.get_dashboard('token')
        self.assertEqual(result['children'][0]['assignments'][0]['id'], '9')

    def test_missing_assignment_details_are_not_silently_dropped(self):
        def fake(path, token, params=None, list_key=None):
            if path == 'users/self/observees': return [{'id': 1, 'name': 'Student'}]
            if path == 'courses' and params.get('enrollment_type') == 'student': return []
            if path == 'courses': return [{'id': 8, 'name': 'Course', 'observed_users': [{'id': 1}]}]
            if path.endswith('/grading_periods'): return []
            return [{'assignment_id': 9, 'assignment': None}]
        with patch.object(server, 'canvas', side_effect=fake): result = server.get_dashboard('token')
        self.assertTrue(any('omitted assignment details' in warning for warning in result['warnings']))

    def test_warns_if_course_observer_student_not_in_linked_profiles(self):
        def fake(path, token, params=None, list_key=None):
            if path == 'users/self/observees': return [{'id': 1, 'name': 'Student'}]
            if path == 'courses' and params.get('enrollment_type') == 'student': return []
            if path == 'courses': return [{'id': 8, 'name': 'Course', 'enrollments': [{'associated_user_id': 99}]}]
            if path.endswith('/grading_periods'): return []
            return []
        with patch.object(server, 'canvas', side_effect=fake): result = server.get_dashboard('token')
        self.assertTrue(any('linked student profile' in warning for warning in result['warnings']))

    def test_incomplete_courses_preserve_existing_snapshot(self):
        for case in ('details', 'anonymous', 'unidentified', 'unlinked', 'request failed'):
            with self.subTest(case=case):
                partial_details = case in ('details', 'anonymous')
                recovered = False
                def fake(path, token, params=None, list_key=None):
                    if path == 'users/self/observees': return [{'id': 1, 'name': 'Student'}]
                    if path == 'courses' and params.get('enrollment_type') == 'student': return []
                    if path == 'courses':
                        course = {'id': 8, 'name': 'Course', 'teachers': None, 'enrollments': None}
                        if partial_details or case == 'request failed':
                            course['observed_users'] = [{'id': 1}, {'id': 2}]
                        elif case == 'unlinked':
                            course['enrollments'] = [{'associated_user_id': 99}]
                        return [course, {'id': 9, 'name': 'Fresh', 'observed_users': [{'id': 1}]}]
                    if path.endswith('/grading_periods'): return []
                    if path.startswith('courses/9/'): return [{'assignment': {'id': 10, 'name': 'Updated'}}]
                    if params['student_ids[]'] == ['2']: return [{'assignment': {'id': 12, 'name': 'Other student updated'}}]
                    if recovered: return [{'assignment': {'id': 11, 'name': 'Recovered'}}]
                    if case == 'request failed': raise IncompleteRead(b'')
                    return [
                        {'assignment_id': None if case == 'anonymous' else 9, 'assignment': None},
                        {'assignment': {'id': 14, 'name': 'New in same course'}},
                        {'assignment_id': 15, 'excused': True},
                    ]
                old = {'fetched_at': '2026-01-01', 'children': [{'id': '1', 'name': 'Student', 'courses': [{'id': '8', 'name': 'Course'}], 'assignments': [{'id': '9', 'course_id': '8'}]}]}
                if case == 'anonymous':
                    old['children'][0]['assignments'].append({'id': '15', 'course_id': '8'})
                if case == 'request failed':
                    old['children'][0]['assignments'][0]['stale_since'] = '2025-12-01'
                old['children'].append({'id': '2', 'name': 'Other student', 'courses': [{'id': '8', 'name': 'Course'}], 'assignments': [{'id': '13', 'course_id': '8'}]})
                with patch.dict(server.state, {'token': 'test-token', 'data': old}), patch.object(server, 'canvas', side_effect=fake), patch.object(server, 'write_cache') as write:
                    self.assertTrue(server.scheduled_refresh())
                    result = server.state['data']
                    student = result['children'][0]
                    expected = {'10', '14'} if case == 'anonymous' else {'9', '10', '14'} if partial_details else {'10'} if case == 'unlinked' else {'9', '10'}
                    self.assertEqual({a['id'] for a in student['assignments']}, expected)
                    cached = student['assignments'] if partial_details else student['courses']
                    stale_since = None if case in ('anonymous', 'unlinked') else '2026-01-01'
                    self.assertEqual(next((row['stale_since'] for row in cached if 'stale_since' in row), None),
                                     stale_since)
                    if case == 'request failed':
                        self.assertEqual(student['assignments'][0]['stale_since'], '2025-12-01')
                    self.assertEqual(any('earlier sync' in w for w in result['warnings']), stale_since is not None)
                    if partial_details or case == 'request failed':
                        self.assertEqual([a['id'] for a in result['children'][1]['assignments']], ['12'])
                    write.assert_called_once()
                    self.assertTrue(server.scheduled_refresh())
                    student = server.state['data']['children'][0]
                    cached = student['assignments'] if partial_details else student['courses']
                    self.assertEqual(next((row['stale_since'] for row in cached if 'stale_since' in row), None),
                                     stale_since)
                    if partial_details:
                        recovered = True
                        self.assertTrue(server.scheduled_refresh())
                        self.assertEqual({a['id'] for a in server.state['data']['children'][0]['assignments']}, {'10', '11'})
                        self.assertNotIn('stale_since', server.state['data']['children'][0]['courses'][0])

    def test_access_denied_drops_cached_course_even_without_other_results(self):
        old = {'self_id':'1', 'fetched_at':'2026-01-01', 'children':[
            {'id':'1', 'name':'Student', 'courses':[{'id':'8', 'name':'Course'}],
             'assignments':[{'id':'9', 'course_id':'8'}]}]}
        def fake(path, token, params=None, list_key=None):
            if path == 'users/self/observees': return [{'id':1, 'name':'Student'}]
            if path == 'courses' and params.get('enrollment_type') == 'student': raise URLError('unavailable')
            if path == 'courses': return [{'id':8, 'name':'Course', 'observed_users':[{'id':1}]}]
            if path.endswith('/grading_periods'): return []
            raise HTTPError('https://canvas.instructure.com', 403, 'Forbidden', {}, None)
        with patch.dict(server.state, {'token':'test-token', 'data':old}), patch.object(server, 'canvas', side_effect=fake), patch.object(server, 'write_cache') as write:
            self.assertTrue(server.scheduled_refresh())
            saved = write.call_args.args[1]
            self.assertEqual(saved['children'][0]['courses'], [])
            self.assertEqual(saved['children'][0]['assignments'], [])
            self.assertTrue(any('no longer provides access' in w for w in saved['warnings']))

    def test_access_denial_still_applies_when_another_result_aborts_refresh(self):
        old = {'fetched_at':'2026-01-01', 'children':[
            {'id':'1', 'name':'Student', 'courses':[{'id':'8'}, {'id':'9'}],
             'assignments':[{'id':'A', 'course_id':'8'}, {'id':'B', 'course_id':'9'}]}]}
        def fake(path, token, params=None, list_key=None):
            if path == 'users/self/observees': return [{'id':1, 'name':'Student'}]
            if path == 'courses':
                if auth_rejected == 'courses':
                    raise HTTPError('https://canvas.instructure.com', 403, 'Forbidden', {}, None)
                if params.get('enrollment_type') == 'student': return []
                return [{'id':i, 'observed_users':[{'id':1}]} for i in (8, 9)]
            if path.endswith('/grading_periods'): return []
            if path.startswith('courses/8/'):
                raise HTTPError('https://canvas.instructure.com', 403, 'Forbidden', {}, None)
            if auth_rejected:
                raise HTTPError('https://canvas.instructure.com', 401, 'Unauthorized', {}, None)
            raise URLError('course temporarily unavailable')
        for auth_rejected in (False, 'submissions', 'courses'):
            with self.subTest(auth_rejected=auth_rejected), patch.dict(server.state, token='test-token', data=old), patch.object(server, 'canvas', side_effect=fake):
                self.assertFalse(server.scheduled_refresh())
                if auth_rejected:
                    self.assertIsNone(server.state['data'])
                else:
                    self.assertEqual([a['id'] for a in server.state['data']['children'][0]['assignments']], ['B'])
                    self.assertEqual(server.state['data']['fetched_at'], old['fetched_at'])


class ManagedSecretTests(unittest.TestCase):
    def setUp(self):
        self.original = dict(server.state)
    def tearDown(self):
        server.state.clear()
        server.state.update(self.original)

    def test_observer_denial_removes_saved_observees_before_course_list_fails(self):
        old = {'self_id': '1', 'fetched_at': '2026-01-01', 'children': [{'id': '1'}, {'id': '2'}]}
        denied = HTTPError(server.BASE, 403, 'Forbidden', {}, None)
        with patch.dict(server.state, token='test-token', data=old), \
                patch.object(server, 'canvas', side_effect=[denied, URLError('Could not load courses')]):
            self.assertFalse(server.scheduled_refresh())
            self.assertEqual(server.state['data']['children'], [{'id': '1'}])

    def test_parallel_account_rejection_takes_priority_over_course_timeout(self):
        release = threading.Event()
        cleared = threading.Event()
        clear_account = server.clear_current_account

        def clear(token):
            clear_account(token)
            cleared.set()

        def fetch(path, token, params=None, list_key=None):
            if path == 'users/self/observees':
                return [{'id': 1}]
            if path == 'courses' and params.get('enrollment_type') == 'student':
                return []
            if path == 'courses':
                return [{'id': i, 'observed_users': [{'id': 1}]} for i in (7, 8)]
            if path.endswith('/grading_periods'):
                return []
            if path.startswith('courses/7/'):
                release.wait(2)
                raise server.RefreshTimeout('Course timed out.')
            raise HTTPError(server.BASE, 401, 'Unauthorized', {}, None)

        with patch.dict(server.state, token='test-token', account_session='current', data={'children': []}), \
                patch.object(server, 'canvas', side_effect=fetch), patch.object(server, 'clear_current_account', side_effect=clear), \
                ThreadPoolExecutor(max_workers=1) as caller:
            refresh = caller.submit(server.get_dashboard, 'test-token')
            try:
                self.assertTrue(cleared.wait(1))
                self.assertFalse(refresh.done())
                self.assertIsNone(server.state['data'])
                self.assertEqual(server.state['account_session'], '')
            finally:
                release.set()
            self.assertEqual(refresh.exception(timeout=1).code, 401)

    def test_recovery_rejects_extra_arguments(self):
        command = [sys.executable, server.__file__, '--recover-parent-settings', 'backup.enc', 'extra']
        result = subprocess.run(command, capture_output=True, text=True, timeout=3)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Usage:', result.stderr)

    def test_docker_replacement_must_belong_to_same_account(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(server, 'ORIGIN_FILE', str(Path(folder) / 'canvas-origin')):
            with patch.object(server, 'canvas_user', return_value={'id': 1}):
                with self.assertRaisesRegex(server.CanvasOriginError, 'Confirm the original'):
                    server.verify_docker_account('old')
                server.verify_docker_account('old', allow_new=True)
                server.verify_docker_account('new')
            with patch.object(server, 'canvas_user', return_value={'id': 2}):
                with self.assertRaises(server.CanvasOriginError):
                    server.verify_docker_account('different')
            saved = json.loads((Path(folder) / 'canvas-account.json').read_text())
            self.assertEqual(saved['id'], '1')
            self.assertEqual(saved['token_sha256'], server.hashlib.sha256(b'new').hexdigest())

    def test_replacement_check_keeps_live_token_and_record_unchanged(self):
        with tempfile.TemporaryDirectory() as folder:
            origin = Path(folder) / 'canvas-origin'
            origin.write_text(server.BASE)
            token = Path(folder) / 'canvas_token'
            token.write_text('original')
            with patch.object(server, 'ORIGIN_FILE', str(origin)), patch.object(server, 'TOKEN_FILE', str(token)), \
                    patch.object(server, 'canvas_user', side_effect=[{'id': 1}, {'id': 2}, {'id': 1}]):
                server.verify_docker_account('original', allow_new=True)
                record = origin.with_name('canvas-account.json')
                before = record.read_bytes()
                with self.assertRaisesRegex(ValueError, 'another Canvas account'):
                    server.check_docker_token('wrong-account')
                server.check_docker_token('replacement')
                self.assertEqual(record.read_bytes(), before)
                self.assertEqual(token.read_text(), 'original')

    def test_canvas_refresh_deadline_stops_before_request(self):
        with patch.object(server, 'refresh_deadline', 0), patch.object(server.canvas_opener, 'open') as request:
            with self.assertRaises(server.RefreshTimeout):
                server.canvas('courses', 'token')
            request.assert_not_called()

    def test_refresh_does_not_wait_for_a_response_that_keeps_dripping_bytes(self):
        reading = threading.Event()
        release = threading.Event()
        finished = threading.Event()

        class SlowResponse(Response):
            def read(self):
                reading.set()
                release.wait(2)
                return super().read()

            def __exit__(self, *args):
                finished.set()

        try:
            with patch.object(server.canvas_opener, 'open', return_value=SlowResponse([])), \
                    patch.object(server, 'refresh_deadline', time.monotonic() + 0.1):
                with self.assertRaises(server.RefreshTimeout):
                    server.canvas('courses', 'token')
                self.assertTrue(reading.is_set())
                self.assertFalse(finished.is_set())
        finally:
            release.set()
        self.assertTrue(finished.wait(1))

    def test_timed_out_connection_closes_before_retry(self):
        disconnected = threading.Event()

        class CanvasResponse(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_GET(self):
                self.send_response(200)
                self.send_header('Content-Length', '10000' if self.path == '/slow' else '2')
                self.end_headers()
                self.wfile.write(b'[')
                if self.path == '/slow':
                    self.connection.settimeout(0.02)
                    for _ in range(100):
                        try:
                            if not self.connection.recv(1):
                                disconnected.set()
                                return
                        except TimeoutError:
                            try:
                                self.wfile.write(b' ')
                            except OSError:
                                disconnected.set()
                                return
                else:
                    self.wfile.write(b']')

        with ThreadingHTTPServer(('127.0.0.1', 0), CanvasResponse) as http:
            listener = threading.Thread(target=http.serve_forever, daemon=True)
            listener.start()
            base = f'http://127.0.0.1:{http.server_port}'
            try:
                with self.assertRaises(server.RefreshTimeout):
                    read_canvas_json(Request(base + '/slow'), time.monotonic() + 0.3)
                self.assertTrue(disconnected.wait(1))
                self.assertEqual(read_canvas_json(Request(base + '/retry'), time.monotonic() + 1)[0], [])
            finally:
                http.shutdown()
                listener.join()
    def test_startup_reads_secret_and_connects(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'token'
            path.write_text('test-token', encoding='utf-8')
            with patch.object(server, 'TOKEN_FILE', str(path)), patch.object(server, 'get_dashboard', return_value={'children': []}) as fetch:
                server.load_secret_and_connect()
        fetch.assert_called_once_with('test-token')
        self.assertEqual(server.state['status'], 'connected')
        self.assertEqual(server.state['data'], {'children': []})

    def test_docker_origin_must_match_before_token_use_or_cache_load(self):
        server.state.update(token='', data=None)
        with tempfile.TemporaryDirectory() as folder, patch.object(server, 'get_dashboard') as fetch, patch.object(server, 'read_cache') as cache:
            binding = Path(folder) / 'canvas-origin'
            token = Path(folder) / 'canvas_token'
            token.write_text('test-token')
            with patch.object(server, 'ORIGIN_FILE', str(binding)), patch.object(server, 'TOKEN_FILE', str(token)), \
                    patch.object(server, 'canvas_user', return_value={'id': 1}):
                server.load_secret_and_connect()
                self.assertIn('Confirm the original', server.state['error'])
                binding.touch()  # A setup interrupted before the old code saved the address.
                server.bind_canvas_origin('https://CANVAS.instructure.com:443')
                self.assertEqual(server.read_secret(), 'test-token')
                with patch.object(server, 'BASE', 'https://another-school.example.edu'):
                    server.load_secret_and_connect()
                    self.assertIn('address changed', server.state['error'])
                    with self.assertRaises(server.CanvasOriginError):
                        server.bind_canvas_origin('https://another-school.example.edu')
                self.assertEqual(binding.read_text().strip(), 'https://canvas.instructure.com')
            fetch.assert_not_called()
            cache.assert_not_called()

    def test_pin_setup_rejects_a_terminal_that_cannot_hide_input(self):
        with patch.object(server.getpass, 'getpass', side_effect=server.getpass.GetPassWarning), patch.object(server, 'write_private') as write:
            with self.assertRaisesRegex(ValueError, 'cannot hide'):
                server.setup_parent_password()
            write.assert_not_called()
    def test_unreadable_secret_fails_without_leaking_contents(self):
        server.state.update(token='', data=None)
        with patch.object(server, 'TOKEN_FILE', '/missing/secret'):
            server.load_secret_and_connect()
        self.assertEqual(server.state['status'], 'error')
        self.assertNotIn('/missing/secret', server.state['error'])
    def test_scheduled_refresh_preserves_last_snapshot_on_error(self):
        old = {'children': [{'name': 'Existing'}]}
        server.state.update(token='test-token', data=old, status='connected')
        with patch.object(server, 'get_dashboard', side_effect=URLError('network unavailable')):
            self.assertFalse(server.scheduled_refresh())
        self.assertIs(server.state['data'], old)
        self.assertEqual(server.state['status'], 'error')

    def test_course_failure_preserves_last_successful_snapshot(self):
        failed = False
        def fake(path, token, params=None, list_key=None):
            if path == 'users/self/observees': return [{'id': 1, 'name': 'Student'}]
            if path == 'courses' and params.get('enrollment_type') == 'student': return []
            if path == 'courses': return [{'id': 8, 'name': 'Math', 'observed_users': [{'id': 1}]}]
            if path.endswith('/grading_periods'): return []
            if failed: raise URLError('unavailable')
            return [{'assignment': {'id': 9, 'name': 'Work'}, 'missing': True}]
        server.state.update(token='test-token', data=None, status='connected')
        with patch.object(server, 'canvas', side_effect=fake), patch.object(server, 'write_cache') as write:
            self.assertTrue(server.scheduled_refresh())
            previous = server.state['data']
            self.assertEqual(previous['children'][0]['assignments'][0]['id'], '9')
            failed = True
            self.assertFalse(server.scheduled_refresh())
            self.assertIs(server.state['data'], previous)
            self.assertEqual(server.state['status'], 'error')
            self.assertEqual(write.call_count, 1)

    def test_scheduled_refresh_replaces_snapshot_on_success(self):
        server.state.update(token='test-token', data={'children': []}, status='connected')
        with patch.object(server, 'get_dashboard', return_value={'children': [{'name': 'Updated'}]}):
            self.assertTrue(server.scheduled_refresh())
        self.assertEqual(server.state['status'], 'connected')
        self.assertEqual(server.state['data']['children'][0]['name'], 'Updated')

    def test_unexpected_startup_error_does_not_leave_connecting(self):
        server.state.update(token='', data=None, status='loading')
        with patch.object(server, 'read_secret', return_value='test-token'), patch.object(server, 'read_cache', return_value=None), patch.object(server, 'get_dashboard', side_effect=KeyError('private account detail')):
            server.load_secret_and_connect()
        self.assertEqual(server.state['status'], 'error')
        self.assertNotIn('private account detail', server.state['error'])

    def test_busy_refresh_does_not_queue_another_sync(self):
        handler = server.Handler.__new__(server.Handler)
        handler.path = '/api/refresh'
        handler.headers = {'Origin': 'http://localhost:8765', 'Host': 'localhost:8765'}
        replies = []
        handler.send = lambda code, body, kind: replies.append((code, body))
        server.refresh_lock.acquire()
        try:
            with patch.object(server, 'TOKEN_FILE', '/managed/token'), patch.object(server, 'get_dashboard') as fetch:
                handler.do_POST()
        finally:
            server.refresh_lock.release()
        self.assertEqual(replies[0][0], 409)
        fetch.assert_not_called()

    def test_manual_refresh_records_error_before_unlocking(self):
        handler = server.Handler.__new__(server.Handler)
        handler.path = '/api/refresh'
        handler.headers = {'Origin': 'http://localhost:8765', 'Host': 'localhost:8765'}
        handler.send = lambda *args: None
        server.state['token'] = 'test-token'
        real_lock = server.refresh_lock
        def release():
            try:
                self.assertEqual(server.state['status'], 'error')
            finally:
                real_lock.release()
        with patch.object(server, 'refresh_lock', wraps=real_lock) as lock, patch.object(server, 'get_dashboard', side_effect=URLError('unavailable')):
            lock.release.side_effect = release
            handler.do_POST()
            lock.release.assert_called_once_with()

    def test_schedule_uses_requested_times_and_timezone(self):
        self.assertEqual(server.REFRESH_TIMES, {'06:30', '12:00', '15:00', '20:00'})
        self.assertEqual(str(server.LOCAL_TIMEZONE), __import__('os').environ.get('SCHOOLWEEK_TIMEZONE', 'America/Denver'))

    def test_scheduled_refresh_waits_for_running_refresh(self):
        started = threading.Event()
        server.state.update(token='test-token')
        server.refresh_lock.acquire()
        try:
            with patch.object(server, 'get_dashboard', side_effect=lambda token: (started.set() or {'children': []})):
                worker = threading.Thread(target=server.scheduled_refresh)
                worker.start()
                self.assertFalse(started.wait(0.05))
                server.refresh_lock.release()
                worker.join(timeout=2)
                self.assertFalse(worker.is_alive())
                self.assertTrue(started.is_set())
        finally:
            if server.refresh_lock.locked(): server.refresh_lock.release()

    def test_rejects_multiline_secret(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'token'
            path.write_text('first\nsecond', encoding='utf-8')
            with patch.object(server, 'TOKEN_FILE', str(path)):
                with self.assertRaises(ValueError): server.read_secret()


if __name__ == '__main__':
    unittest.main()
