"""Where the browser brings the answer of one sign-in (step 16, WP-357): a listener on 127.0.0.1, at the first of the
ports given that is free, opened for that sign-in and closed as it ends. Headless, and only the standard library.

It takes GET of its path (`PATH` for MCP) alone, from a request whose head comes whole within `HEAD_SECONDS` and `HEAD_MOST` bytes and
whose `Host` is the listener's own; at most `MOST_CONNECTIONS` at once. What the query holds is given to `take`, which
says which `PAGES` to answer with, and is in no log, no error and no page: a page is one translated sentence, with no
script, no address and nothing of the request."""
import html
import logging
import socket
import threading
import time
from gettext import gettext as _
from typing import Callable, Optional
from urllib.parse import parse_qs

from .client_http import _shut
from .oauth_http import SignInFailed

log = logging.getLogger(__name__)

ADDRESS = '127.0.0.1'
PATH = '/callback'
HEAD_MOST = 16 * 1024
HEAD_SECONDS = 5.0
MOST_CONNECTIONS = 8
MOST_FIELDS = 32
LOOK_SECONDS = 0.1
# How long the closing waits for a page being written.
CLOSE_SECONDS = 2.0
# What a request is answered with: signed in; not; the answer taken and its end not yet known; no answer of this sign-in.
DONE, FAILED, TAKEN, WRONG = 'done', 'failed', 'taken', 'wrong'


def words(page: str) -> str:
    return {DONE: _('Tureen is signed in. You can close this tab.'),
            FAILED: _('The sign-in failed, and Tureen says why. You can close this tab.'),
            TAKEN: _('Tureen has the answer and is finishing the sign-in. You can close this tab.'),
            WRONG: _('This is not the answer of a sign-in Tureen is waiting for. You can close this tab.')}[page]


def _page(page: str) -> bytes:
    body = (f'<!DOCTYPE html><html><head><meta charset="utf-8"><title>Tureen</title></head>'
            f'<body><p>{html.escape(words(page))}</p></body></html>').encode()
    return _response('200 OK' if page in (DONE, TAKEN) else '400 Bad Request', body)


def _response(status: str, body: bytes = b'', more: str = '') -> bytes:
    return (f'HTTP/1.1 {status}\r\nContent-Type: text/html; charset=utf-8\r\nContent-Length: {len(body)}\r\n'
            f'Cache-Control: no-store\r\nReferrer-Policy: no-referrer\r\nX-Content-Type-Options: nosniff\r\n'
            f"Content-Security-Policy: default-src 'none'\r\n{more}Connection: close\r\n\r\n").encode('ascii') + body


class Listener:
    """The listener: open once made (SignInFailed where none of `ports` is free), until `close`. `take(query)` is
    called for each answer, on a thread of its own, with the query's fields, each a list."""

    def __init__(self, ports: tuple, take: Callable[[dict], str], path: str = PATH):
        self.take = take
        self.path = path
        self._sock = self._bound(ports)
        self.port: int = self._sock.getsockname()[1]
        self._closed = threading.Event()
        self._lock = threading.Lock()
        self._open: set = set()
        self._answering = 0  # the requests read whole, whose page is being made or written
        self._thread = threading.Thread(target=self._serve, name='TureenMcpSignInListener', daemon=True)
        self._thread.start()

    @staticmethod
    def _bound(ports: tuple) -> socket.socket:
        for port in ports:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            try:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)  # a port just left, never one listened at
                sock.bind((ADDRESS, port))
                sock.listen(MOST_CONNECTIONS)
                sock.settimeout(LOOK_SECONDS)
                return sock
            except OSError:
                sock.close()
        raise SignInFailed(_('The answer of a sign-in comes to one of the ports {ports} of this computer, and other '
                             'programs hold them all; close one of them and try again.')
                           .format(ports=', '.join(str(port) for port in ports)), SignInFailed.PORTS)

    @property
    def url(self) -> str:
        return way_back(self.port, self.path)

    def _serve(self):
        while not self._closed.is_set():
            try:
                sock, _where = self._sock.accept()
            except TimeoutError:
                continue
            except OSError:
                if self._closed.wait(LOOK_SECONDS):
                    return
                continue
            with self._lock:
                if self._closed.is_set() or len(self._open) >= MOST_CONNECTIONS:
                    sock.close()
                    continue
                self._open.add(sock)
            threading.Thread(target=self._answer, args=(sock,), name='TureenMcpSignInAnswer', daemon=True).start()

    def _answer(self, sock: socket.socket):
        try:
            head = self._head(sock)
            if head is None:
                return
            with self._lock:
                self._answering += 1
            try:
                page = self._answered(head)
                sock.settimeout(HEAD_SECONDS)
                sock.sendall(page)
            finally:
                with self._lock:
                    self._answering -= 1
        except OSError:
            pass
        except Exception as error:  # never with what the request held
            log.error('An answer of a sign-in could not be read: %s', type(error).__name__)
        finally:
            with self._lock:
                self._open.discard(sock)
            sock.close()

    @staticmethod
    def _head(sock: socket.socket) -> Optional[bytes]:
        """A request's line and headers, or None for one that did not come whole in time, or is too large."""
        until = time.monotonic() + HEAD_SECONDS
        data = b''
        while b'\r\n\r\n' not in data:
            left = until - time.monotonic()
            if left <= 0 or len(data) > HEAD_MOST:
                return None
            sock.settimeout(left)
            piece = sock.recv(4096)
            if not piece:
                return None
            data += piece
        head = data.partition(b'\r\n\r\n')[0]
        return head if len(head) <= HEAD_MOST else None

    def _answered(self, head: bytes) -> bytes:
        line, *headers = head.decode('latin-1').split('\r\n')
        hosts = [value.strip() for name, _colon, value in (each.partition(':') for each in headers)
                 if name.lower() == 'host']
        verb, _space, rest = line.partition(' ')
        target, _space, version = rest.rpartition(' ')
        if version not in ('HTTP/1.1', 'HTTP/1.0') or hosts != [f'{ADDRESS}:{self.port}']:
            return _response('400 Bad Request')
        path, _mark, query = target.partition('?')
        if path != self.path:
            return _response('404 Not Found')
        if verb != 'GET':
            return _response('405 Method Not Allowed', more='Allow: GET\r\n')
        try:
            fields = parse_qs(query, keep_blank_values=True, max_num_fields=MOST_FIELDS)
        except ValueError:
            return _page(WRONG)
        return _page(self.take(fields))

    def close(self):
        """Take no more: closed once each page being written is, or `CLOSE_SECONDS` have passed."""
        self._closed.set()
        self._thread.join(CLOSE_SECONDS)  # it looks every `LOOK_SECONDS`
        self._sock.close()
        until = time.monotonic() + CLOSE_SECONDS
        while self._answering and time.monotonic() < until:
            time.sleep(0.01)
        with self._lock:
            left = list(self._open)
        for sock in left:
            _shut(sock)


def way_back(port: int, path: str = PATH) -> str:
    """The address the browser is sent back to, as the client document lists it."""
    return f'http://{ADDRESS}:{port}{path}'
