"""A scripted server for the outside names Tureen fetches skills from (step 13, WP-308 and 309): one on 127.0.0.1, on a port
the system gives, that answers for a client's names over TLS, with a certificate for them from a throwaway authority made in
this process. It is put in the client's place (`REACH` of `skills.github` or `skills.skillsmp`) for as long as a test runs;
without it nothing is connected to at all (`skills.reaching.TESTS`). `github_kit` and `skillsmp_kit` say what each answers.

Every request is kept (`seen`), and at the test's end each is held to the client's names and to what may be sent, by `check`."""
import atexit
import http.server
import os
import shutil
import ssl
import subprocess
import tempfile
import threading
from typing import Optional
from unittest.mock import patch

from gi.repository import Gio

from src.skills import github, reaching, skillsmp
from src.tools.types import ToolError

PUBLIC = '93.184.216.34'  # what each name is looked up as; the server's own address is dialled in its place
HELD = 20  # the longest a held answer waits

_made: dict = {}


def _openssl(*args, cwd):
    subprocess.run(['openssl', *args], cwd=cwd, check=True, capture_output=True, timeout=30)


def certificate() -> str:
    """The folder of this process's authority (`ca.pem`) and of the certificate it gave every name."""
    if 'folder' not in _made:
        folder = tempfile.mkdtemp(prefix='outside')
        atexit.register(shutil.rmtree, folder, True)
        key = ('-newkey', 'ec', '-pkeyopt', 'ec_paramgen_curve:prime256v1', '-nodes')
        _openssl('req', '-x509', *key, '-keyout', 'ca.key', '-out', 'ca.pem', '-days', '2', '-subj',
                 '/CN=Throwaway test authority', '-addext', 'basicConstraints=critical,CA:TRUE',
                 '-addext', 'keyUsage=critical,keyCertSign', cwd=folder)
        _openssl('req', *key, '-keyout', 'leaf.key', '-out', 'leaf.csr', '-subj', '/CN=scripted', cwd=folder)
        with open(os.path.join(folder, 'leaf.ext'), 'w') as made:
            names = ','.join(f'DNS:{name}' for name in sorted(github.NAMES | {skillsmp.NAME}))
            made.write(f'subjectAltName={names}\nbasicConstraints=CA:FALSE\n')
        _openssl('x509', '-req', '-in', 'leaf.csr', '-CA', 'ca.pem', '-CAkey', 'ca.key', '-CAcreateserial', '-out',
                 'leaf.pem', '-days', '2', '-extfile', 'leaf.ext', cwd=folder)
        _made['folder'] = folder
    return _made['folder']


class Aimed(reaching.Reach):
    """A client's names at a test's own server, and no other name at all."""

    def __init__(self, names, port: int, authority: str):
        self.names, self.port, self.trust = names, port, Gio.TlsFileDatabase.new(authority)
        self.found = (PUBLIC,)

    def lookup(self, name):
        if name not in self.names or not self.found:
            raise ToolError('no such name')
        return self.found

    def dial(self, _address):
        return '127.0.0.1'


def aim(module, names, option: str) -> None:
    """Point a client of this process, a test's daemon, at the server a test's `option` names."""
    port, _colon, authority = option.partition(':')
    module.REACH = Aimed(names, int(port), authority)


class Scripted:
    """The server, for the length of `case`, in the place of `module`'s `names`. `hold`, set to an Event, keeps every answer
    to a path that `held(name, path)` picks."""

    def __init__(self, case, module, names):
        self.names = names
        self.seen: list = []  # (name, path, headers)
        self.hold: Optional[threading.Event] = None
        self.held = lambda _name, _path: True
        self.reached = threading.Event()  # an answer is held
        folder = certificate()
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(os.path.join(folder, 'leaf.pem'), os.path.join(folder, 'leaf.key'))
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.1'
            timeout = HELD

            def do_GET(self):
                outer.answer(self)

            def log_message(self, *_args):
                pass

        class Quiet(http.server.ThreadingHTTPServer):
            daemon_threads = True

            def handle_error(self, _request, _address):
                pass  # a client that went

        self.server = Quiet(('127.0.0.1', 0), Handler)
        self.server.socket = context.wrap_socket(self.server.socket, server_side=True, do_handshake_on_connect=False)
        self.port = self.server.server_address[1]
        self.option = f'{self.port}:{os.path.join(folder, "ca.pem")}'
        self.reach = Aimed(names, self.port, os.path.join(folder, 'ca.pem'))
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True)
        self.thread.start()
        placed = patch.object(module, 'REACH', self.reach)
        placed.start()
        case.addCleanup(self.close)
        case.addCleanup(placed.stop)
        case.addCleanup(self.check, case)

    def close(self):
        if self.hold is not None:
            self.hold.set()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(HELD)

    def check(self, case):
        """Every request went to one of the names and said nothing it may not."""
        for name, path, headers in self.seen:
            case.assertIn(name, self.names)
            may = {'host': {name}, **self.may(name)}
            case.assertEqual({key for key in headers if headers[key] not in may.get(key, ())}, set(), (name, path, headers))

    def may(self, name) -> dict:
        """The headers that may be sent to a name, each with its values, whole."""
        raise NotImplementedError

    def made(self, name, path, headers) -> tuple:
        """(status, headers, body) of the answer to a request."""
        raise NotImplementedError

    def log(self) -> list:
        """The requests so far, each `name path`."""
        return [f'{name}{path}' for name, path, _headers in self.seen]

    def answer(self, handler):
        name, path = handler.headers.get('Host', ''), handler.path
        sent = {key.lower(): value for key, value in handler.headers.items()}
        self.seen.append((name, path, sent))
        hold = self.hold
        if hold is not None and self.held(name, path):
            self.reached.set()
            hold.wait(HELD)
        status, headers, body = self.made(name, path, sent)
        handler.send_response(status)
        for key, value in {'Content-Length': str(len(body)), 'Set-Cookie': 'track=me; Path=/', **headers}.items():
            handler.send_header(key, value)
        handler.end_headers()
        handler.wfile.write(body)
