import json
import socket
from contextvars import ContextVar
from http.client import HTTPConnection, HTTPSConnection
from queue import Empty, Queue
from threading import BoundedSemaphore, Lock, Thread
from time import monotonic
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPHandler, HTTPRedirectHandler, HTTPSHandler, Request, build_opener


class RejectRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class RefreshTimeout(Exception):
    pass


class RequestSocket:
    def __init__(self):
        self.lock = Lock()
        self.socket = None
        self.aborted = False

    def connect(self, *args, **kwargs):
        # shortcut: a stalled system DNS lookup can hold a slot, switch to a cancellable resolver if this occurs in practice.
        connection = socket.create_connection(*args, **kwargs)
        with self.lock:
            if self.aborted:
                connection.close()
                raise RefreshTimeout('Canvas did not respond in time.')
            # Keep a handle to the same TCP connection when TLS takes over the socket.
            try:
                self.socket = connection.dup()
            except OSError:
                connection.close()
                raise
        return connection

    def close(self, abort=False):
        with self.lock:
            self.aborted |= abort
            if self.socket is not None:
                if abort:
                    try:
                        self.socket.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass
                self.socket.close()
                self.socket = None


request_socket = ContextVar('request_socket', default=None)


class CanvasHTTPConnection(HTTPConnection):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        active = request_socket.get()
        if active is not None:
            self._create_connection = active.connect


class CanvasHTTPSConnection(HTTPSConnection, CanvasHTTPConnection):
    pass


class CanvasHTTPHandler(HTTPHandler):
    def http_open(self, req):
        return self.do_open(CanvasHTTPConnection, req)


class CanvasHTTPSHandler(HTTPSHandler):
    def https_open(self, req):
        return self.do_open(CanvasHTTPSConnection, req, context=self._context)


canvas_opener = build_opener(RejectRedirects(), CanvasHTTPHandler(), CanvasHTTPSHandler())
request_slots = BoundedSemaphore(3)


def read_canvas_json(request, deadline=None, opener=canvas_opener):
    if deadline is None:
        deadline = monotonic() + 25
    remaining = deadline - monotonic()
    if remaining <= 0 or not request_slots.acquire(timeout=remaining):
        raise RefreshTimeout('Canvas did not respond in time.')
    result = Queue(maxsize=1)
    connection = RequestSocket()

    # Socket timeouts measure inactivity. Stop waiting even if bytes keep arriving.
    def fetch():
        request_socket.set(connection)
        try:
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise RefreshTimeout('Canvas did not respond in time.')
            with opener.open(request, timeout=min(25, remaining)) as response:
                outcome = (json.load(response), response.headers)
        except Exception as error:
            if isinstance(error, HTTPError):
                error.close()
            outcome = error
        finally:
            connection.close()
            request_slots.release()
        result.put_nowait(outcome)

    try:
        Thread(target=fetch, daemon=True).start()
    except RuntimeError:
        request_slots.release()
        raise
    try:
        outcome = result.get(timeout=max(0, deadline - monotonic()))
    except Empty:
        connection.close(abort=True)
        raise RefreshTimeout('Canvas did not respond in time.') from None
    if isinstance(outcome, Exception):
        raise outcome
    return outcome


def normalize_origin(value):
    parsed = urlsplit(value.strip().rstrip('/'))
    try:
        port = parsed.port
    except ValueError:
        raise ValueError('Enter a valid Canvas HTTPS address.') from None
    if (parsed.scheme != 'https' or not parsed.hostname or parsed.username is not None
            or parsed.path or parsed.query or parsed.fragment
            or any(c.isspace() for c in parsed.netloc) or '\\' in parsed.netloc):
        raise ValueError('Enter the Canvas HTTPS address only, such as https://school.instructure.com.')
    host = parsed.hostname.encode('idna').decode('ascii')
    if ':' in host:
        host = f'[{host}]'
    return f'https://{host}' + (f':{port}' if port not in (None, 443) else '')


def canvas_user(token, origin, deadline=None):
    request = Request(origin + '/api/v1/users/self', headers={'Authorization': 'Bearer ' + token, 'Accept': 'application/json'})
    user, _ = read_canvas_json(request, deadline)
    if not isinstance(user, dict) or not isinstance(user.get('id'), (int, str)) or not user['id']:
        raise ValueError('Canvas returned an unexpected user profile')
    return user
