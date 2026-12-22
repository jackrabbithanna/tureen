"""A scripted GitHub for the tests of a skill's import from there (step 13, WP-308): one server on 127.0.0.1, on a port the
system gives, that answers for the three names `skills.github` connects to, over TLS with a certificate for them from a
throwaway authority made in this process. It is put in GitHub's place (`skills.github.REACH`) for as long as a test runs; and
without it nothing is connected to at all (`runner_home`). **No test ever reaches GitHub.**

It answers as the module says GitHub does, from what a test gives it (`Repository`), small and made here. Every request is
kept (`seen`), and at the test's end each is held to the three names and to the headers that may be sent, word for word: so
that every test that uses it proves nothing else leaves.

A daemon in a process of its own is pointed at it by `daemon_child.py --github PORT:CERTIFICATE` (`option`), which `aim`
reads."""
import atexit
import hashlib
import http.server
import json
import os
import shutil
import ssl
import stat
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass, field
from typing import Optional
from unittest.mock import patch
from urllib.parse import unquote

from gi.repository import Gio

from archive_kit import Entry, archive, skill
from src.skills import github
from src.tools.types import ToolError

COMMIT = 'c0ffee' + '0' * 34
OTHER = 'beef' + '1' * 36
PUBLIC = '93.184.216.34'  # what each name is looked up as; the server's own address is dialled in its place
# What may be sent, whole: to every name, and to the API beside it.
SENT = {'user-agent': {'Tureen'}, 'connection': {'Keep-Alive'}}
ASKED = {'accept': {'application/vnd.github+json', 'application/vnd.github.sha'}, 'x-github-api-version': {'2022-11-28'}}
HELD = 20  # the longest a held answer waits

_made: dict = {}


def _openssl(*args, cwd):
    subprocess.run(['openssl', *args], cwd=cwd, check=True, capture_output=True, timeout=30)


def certificate() -> str:
    """The folder of this process's authority (`ca.pem`) and of the certificate it gave the three names."""
    if 'folder' not in _made:
        folder = tempfile.mkdtemp(prefix='github')
        atexit.register(shutil.rmtree, folder, True)
        key = ('-newkey', 'ec', '-pkeyopt', 'ec_paramgen_curve:prime256v1', '-nodes')
        _openssl('req', '-x509', *key, '-keyout', 'ca.key', '-out', 'ca.pem', '-days', '2', '-subj',
                 '/CN=Throwaway test authority', '-addext', 'basicConstraints=critical,CA:TRUE',
                 '-addext', 'keyUsage=critical,keyCertSign', cwd=folder)
        _openssl('req', *key, '-keyout', 'leaf.key', '-out', 'leaf.csr', '-subj', '/CN=scripted', cwd=folder)
        with open(os.path.join(folder, 'leaf.ext'), 'w') as made:
            names = ','.join(f'DNS:{name}' for name in sorted(github.NAMES))
            made.write(f'subjectAltName={names}\nbasicConstraints=CA:FALSE\n')
        _openssl('x509', '-req', '-in', 'leaf.csr', '-CA', 'ca.pem', '-CAkey', 'ca.key', '-CAcreateserial', '-out',
                 'leaf.pem', '-days', '2', '-extfile', 'leaf.ext', cwd=folder)
        _made['folder'] = folder
    return _made['folder']


class Aimed(github.Reach):
    """The three names at a test's own server, and no other name at all."""

    def __init__(self, port: int, authority: str):
        self.port, self.trust = port, Gio.TlsFileDatabase.new(authority)
        self.found = (PUBLIC,)

    def lookup(self, name):
        if name not in github.NAMES or not self.found:
            raise ToolError('no such name')
        return self.found

    def dial(self, _address):
        return '127.0.0.1'


def aim(option: str) -> None:
    """Point this process, a test's daemon, at the server a test's `option` names."""
    port, _colon, authority = option.partition(':')
    github.REACH = Aimed(int(port), authority)


@dataclass
class Repository:
    """What the scripted GitHub has of one: `files`, of each commit, as `archive_kit.Entry`s (a mode of a link or a script
    kept); `submodules`, paths; `cut`, that its whole list is cut short."""
    files: dict
    branches: dict = field(default_factory=lambda: {'main': COMMIT})
    tags: dict = field(default_factory=dict)
    default: str = 'main'
    private: bool = False
    submodules: tuple = ()
    cut: bool = False
    top: str = 'repo-c0ffee0'


def repository(*entries, **more) -> Repository:
    return Repository({COMMIT: list(entries)}, **more)


def several() -> Repository:
    """One of three skills, a file outside them, and a branch and a tag named with a slash."""
    return repository(*skill('skills/sums', more={'scripts/add.py': b'print(1 + 1)\n', 'data/a b#?.txt': b'x'}),
                      *skill('skills/other', 'other'), *skill('deep/er/third', 'third'), Entry('README.md', b'# Read me\n'),
                      branches={'main': COMMIT, 'feature/one': COMMIT, 'feature': OTHER, 'feature/one-more': OTHER},
                      tags={'v1.0': COMMIT, 'release/v2': COMMIT})


class GitHub:
    """The server, for the length of `case`. `answers` holds (status, headers, body), by (name, path), given in place of what
    the repositories say; `hold`, set to an Event, keeps every answer to a path that `held(name, path)` picks."""

    def __init__(self, case, **repositories):
        self.repositories = {f'owner/{name}': made for name, made in repositories.items()}
        self.seen: list = []  # (name, path, headers)
        self.answers: dict = {}
        self.left, self.reset = 60, int(time.time()) + 1800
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
        self.reach = Aimed(self.port, os.path.join(folder, 'ca.pem'))
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True)
        self.thread.start()
        placed = patch.object(github, 'REACH', self.reach)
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
        """Every request went to one of the three names and said nothing it may not."""
        for name, path, headers in self.seen:
            case.assertIn(name, github.NAMES)
            may = {**SENT, **(ASKED if name == github.API else {}), 'host': {name}}
            case.assertEqual({key for key in headers if headers[key] not in may.get(key, ())}, set(), (name, path, headers))

    def log(self) -> list:
        """The requests so far, each `name path`."""
        return [f'{name}{path}' for name, path, _headers in self.seen]

    def answer(self, handler):
        name, path = handler.headers.get('Host', ''), handler.path
        self.seen.append((name, path, {key.lower(): value for key, value in handler.headers.items()}))
        hold = self.hold
        if hold is not None and self.held(name, path):
            self.reached.set()
            hold.wait(HELD)
        status, headers, body = self.answers.get((name, path)) or self.made(name, path, handler.headers.get('Accept'))
        headers = dict(headers)
        if name == github.API:
            self.left = max(0, self.left - 1)
            headers = {'x-ratelimit-limit': '60', 'x-ratelimit-remaining': str(self.left),
                       'x-ratelimit-reset': str(self.reset), **headers}
        handler.send_response(status)
        for key, value in {'Content-Length': str(len(body)), 'Set-Cookie': 'track=me; Path=/', **headers}.items():
            handler.send_header(key, value)
        handler.end_headers()
        handler.wfile.write(body)

    def made(self, name, path, accept) -> tuple:
        """What the repositories say; (status, headers, body)."""
        none = 404, {}, b'{"message": "Not Found: <raw words>"}'
        path, _mark, query = path.partition('?')
        parts = [unquote(part) for part in path.split('/')[1:]]
        if name == github.API:
            if parts[:1] != ['repos']:
                return none
            parts = parts[1:]
        found = self.repositories.get('/'.join(parts[:2]))
        if found is None or found.private:
            return none
        rest = parts[2:]
        if name == github.FILES:
            path = '/'.join(rest[1:])
            return next(((200, {}, entry.data) for entry in found.files.get(rest[0], ()) if entry.name == path), none)
        if name == github.ARCHIVES:
            files = [Entry(f'{found.top}/{entry.name}', entry.data, entry.mode) for entry in found.files[rest[1]]]
            return 200, {'Content-Type': 'application/zip'}, archive(*files)
        if not rest:
            return self.json({'full_name': '/'.join(parts[:2]), 'private': False, 'default_branch': found.default})
        if rest[0] == 'commits':
            ref = '/'.join(rest[1:])
            sha = found.branches.get(ref) or found.tags.get(ref) or next(
                (sha for sha in found.files if len(ref) >= 7 and sha.startswith(ref)), None)
            if sha is None or accept != github.SHA:
                return 422, {}, b'{"message": "No commit found"}'
            return 200, {}, sha.encode()
        if rest[:2] == ['git', 'matching-refs']:
            names = {'heads': found.branches, 'tags': found.tags}[rest[2]]
            return self.json([{'ref': f'refs/{rest[2]}/{each}', 'object': {'sha': sha, 'type': 'commit'}}
                              for each, sha in names.items() if each.startswith('/'.join(rest[3:]))])
        if rest[:2] == ['git', 'trees']:
            return self.tree(found, rest[2], query == 'recursive=1') or none
        return none

    @staticmethod
    def json(value) -> tuple:
        return 200, {'Content-Type': 'application/json'}, json.dumps(value).encode()

    def tree(self, found, sha, whole) -> Optional[tuple]:
        def named(path):
            return hashlib.sha1(path.encode()).hexdigest()
        top = ''
        files = found.files.get(sha)
        if files is None:
            files = found.files[COMMIT]
            top = next((each for each in self._folders(files) if named(each) == sha), None)
            if top is None:
                return None
            top += '/'
        tree = [{'path': each[len(top):], 'mode': '040000', 'type': 'tree', 'sha': named(each)}
                for each in self._folders(files) if each.startswith(top)]
        for entry in files:
            if entry.name.startswith(top):
                mode = '100644' if entry.mode is None else '120000' if stat.S_ISLNK(entry.mode) else f'{entry.mode:06o}'
                tree.append({'path': entry.name[len(top):], 'mode': mode, 'type': 'blob', 'sha': named(entry.name),
                             'size': len(entry.data)})
        tree += [{'path': each[len(top):], 'mode': '160000', 'type': 'commit', 'sha': OTHER} for each in found.submodules
                 if each.startswith(top)]
        if not whole:
            tree = [each for each in tree if '/' not in each['path']]
        cut = found.cut and whole and not top
        return self.json({'sha': sha, 'tree': tree[:1] if cut else tree, 'truncated': cut})

    @staticmethod
    def _folders(files) -> list:
        made: dict = {}
        for entry in files:
            parts = entry.name.split('/')
            made.update(('/'.join(parts[:length]), True) for length in range(1, len(parts)))
        return list(made)
