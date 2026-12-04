import json
import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch
from urllib.error import URLError
from urllib.request import Request

import server


class Response:
    def __init__(self, body, link=''):
        self.body = body
        self.headers = {'Link': link}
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
        self.assertIsNone(server.RejectRedirects().redirect_request(request, None, 302, 'Found', {}, 'https://other.example/'))

    def test_rejects_cross_origin_and_repeated_pagination(self):
        with patch.object(server.canvas_opener, 'open', return_value=Response([], '<https://evil.example/api>; rel="next"')) as call:
            with self.assertRaises(ValueError):
                server.canvas('courses', 'secret')
            self.assertEqual(call.call_count, 1)
        with patch.object(server.canvas_opener, 'open', return_value=Response([], '<https://canvas.instructure.com/api/v1/courses>; rel="next"')):
            with self.assertRaises(ValueError):
                server.canvas('courses', 'secret')

    def test_wrapped_periods_and_paginated_submissions(self):
        responses = [Response({'grading_periods':[{'id': 1}]}, '<https://canvas.instructure.com/api/v1/courses/1/grading_periods?page=2>; rel="next"'), Response({'grading_periods':[{'id': 2}]})]
        with patch.object(server.canvas_opener, 'open', side_effect=responses):
            self.assertEqual([x['id'] for x in server.canvas('courses/1/grading_periods', 'secret', list_key='grading_periods')], [1, 2])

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
        self.assertTrue(any('omitted details' in warning for warning in result['warnings']))

    def test_warns_if_course_observer_student_not_in_linked_profiles(self):
        def fake(path, token, params=None, list_key=None):
            if path == 'users/self/observees': return [{'id': 1, 'name': 'Student'}]
            if path == 'courses' and params.get('enrollment_type') == 'student': return []
            if path == 'courses': return [{'id': 8, 'name': 'Course', 'enrollments': [{'associated_user_id': 99}]}]
            if path.endswith('/grading_periods'): return []
            return []
        with patch.object(server, 'canvas', side_effect=fake): result = server.get_dashboard('token')
        self.assertTrue(any('linked student profile' in warning for warning in result['warnings']))


class ManagedSecretTests(unittest.TestCase):
    def setUp(self):
        self.original = dict(server.state)
    def tearDown(self):
        server.state.clear()
        server.state.update(self.original)
    def test_startup_reads_secret_and_connects(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'token'
            path.write_text('test-token', encoding='utf-8')
            with patch.object(server, 'TOKEN_FILE', str(path)), patch.object(server, 'get_dashboard', return_value={'children': []}) as fetch:
                server.load_secret_and_connect()
        fetch.assert_called_once_with('test-token')
        self.assertEqual(server.state['status'], 'connected')
        self.assertEqual(server.state['data'], {'children': []})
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

    def test_schedule_uses_requested_times_and_timezone(self):
        self.assertEqual(server.REFRESH_TIMES, {'06:30', '12:00', '15:00', '20:00'})
        self.assertEqual(str(server.LOCAL_TIMEZONE), __import__('os').environ.get('SCHOOLWEEK_TIMEZONE', 'America/Denver'))

    def test_rejects_multiline_secret(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'token'
            path.write_text('first\nsecond', encoding='utf-8')
            with patch.object(server, 'TOKEN_FILE', str(path)):
                with self.assertRaises(ValueError): server.read_secret()


if __name__ == '__main__':
    unittest.main()
