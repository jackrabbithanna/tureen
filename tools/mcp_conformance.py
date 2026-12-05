"""The protocol's conformance suite (`@modelcontextprotocol/conformance`, pinned in `tools/conformance/package.json`)
against Tureen's MCP listener over HTTP, at each revision Tureen serves, as CI's `conformance` job runs it (WP-141).

    python3 tools/mcp_conformance.py [--suite BIN] [--expected FILE] [--results FOLDER] [--revision REVISION ...]

It starts a daemon of the application's kinds with the test kit's tools (`tests/daemon_child.py --app --kit`) on
temporary folders, with a token of its own (`--http-token`) and MCP over HTTP on, on a free port of 127.0.0.1, and
stays attached to it, so the listener stays open. Once `daemon/http` says `open` it runs the suite's server scenarios
for each revision (`--suite all --spec-version REVISION`), with `tools/conformance/bearer.mjs` loaded into the suite's
Node to send the token, reads each scenario's `checks.json`, and holds them against the expected failures
(`tools/conformance/expected-failures.json`). It ends the daemon by its PID, and exits 1 when a check failed that is
not listed, or a listed one did not fail, so the file stays true; 2 when the daemon or the suite could not be run.

Each entry of the expected-failures file is keyed by revision, then by `SCENARIO` (the whole scenario fails) or
`SCENARIO:CHECK-ID` (that check alone), and gives its reason. A scenario that ended without writing its checks is
read as one failed check named after the scenario, as the suite itself counts it.

It needs Node and the suite (`npm ci` in `tools/conformance`), Python 3.11 with PyGObject and the requirements; no
display, no keyring, no model and no network beyond the loopback port.
"""
import argparse
import json
import os
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT)]

from src.engine import attach as attaching  # noqa: E402
from src.engine.connection import Connection, hello  # noqa: E402

HERE = ROOT / 'tools' / 'conformance'
SUITE = HERE / 'node_modules' / '.bin' / 'conformance'
EXPECTED = HERE / 'expected-failures.json'
BEARER = HERE / 'bearer.mjs'
REVISIONS = ('2025-11-25', '2026-07-28')
# The daemon ends itself after this long whatever happens (daemon_child's alarm); the suite's run of one revision
# is ended after SUITE_SECONDS; the daemon is given STOP_SECONDS to end on SIGTERM before SIGKILL.
LIFE_SECONDS, START_SECONDS, SUITE_SECONDS, STOP_SECONDS = 1200, 60.0, 900, 15.0
SCENARIO_MS = 30000
FAILED = 'FAILURE'
# How severe a check's status is when its id repeats: the most severe wins, as in the suite; one unknown is a failure.
SEVERITY = {'FAILURE': 0, 'WARNING': 1, 'SUCCESS': 2, 'INFO': 3, 'SKIPPED': 4}
RESULT_DIR = re.compile(r'^server-(?P<scenario>.+)-\d{4}-\d{2}-\d{2}T[\d-]+Z$')


def free_port() -> int:
    """A port of 127.0.0.1 nobody listens on now, never Tureen's own default."""
    while True:
        with socket.socket() as probe:
            probe.bind(('127.0.0.1', 0))
            port = probe.getsockname()[1]
        if port != 7750:
            return port


class Daemon:
    """A test daemon on folders of its own, ended by its PID."""

    def __init__(self, base: str, token: str):
        self.runtime, self.data = os.path.join(base, 'r'), os.path.join(base, 'd')
        home = os.path.join(base, 'home')
        for folder in (self.runtime, self.data, home):
            os.makedirs(folder, mode=0o700)
        env = {name: value for name, value in os.environ.items()
               if name not in ('DBUS_SESSION_BUS_ADDRESS', 'XDG_RUNTIME_DIR', 'DISPLAY', 'WAYLAND_DISPLAY')}
        env.update(HOME=home, XDG_DATA_HOME=os.path.join(home, 'data'), XDG_CONFIG_HOME=os.path.join(home, 'config'),
                   XDG_CACHE_HOME=os.path.join(home, 'cache'), XDG_STATE_HOME=os.path.join(home, 'state'),
                   GSETTINGS_BACKEND='memory', PYTHONDONTWRITEBYTECODE='1')
        self.log = open(os.path.join(base, 'daemon.out'), 'w+', encoding='utf-8')
        self.process = subprocess.Popen(
            [sys.executable, str(ROOT / 'tests' / 'daemon_child.py'), '--app', '--kit', '--http-token', token,
             '--life', str(LIFE_SECONDS), '--grace', '1', '--runtime', self.runtime, '--data', self.data],
            stdin=subprocess.DEVNULL, stdout=self.log, stderr=self.log, cwd=ROOT, env=env)
        self.client: Optional[Connection] = None

    def attach(self) -> Connection:
        path, end = attaching.socket_path(self.runtime), time.monotonic() + START_SECONDS
        while True:
            if self.process.poll() is not None:
                raise RuntimeError(f'The daemon ended with {self.process.returncode}:\n{self.said()}')
            try:
                self.client = Connection.open(path, hello('conformance', '0', 'command'))
                return self.client
            except OSError:
                if time.monotonic() > end:
                    raise
                time.sleep(0.1)

    def serve_http(self, port: int):
        """MCP over HTTP on, on `port`, once `daemon/http` says it is open."""
        assert self.client is not None
        self.client.call('test/setting', {'key': 'mcp_server.http_port', 'value': port}, 30)
        self.client.call('test/setting', {'key': 'mcp_server.http', 'value': True}, 30)
        end, found = time.monotonic() + START_SECONDS, None
        while time.monotonic() < end:
            found = self.client.call(attaching.HTTP, {}, 30)
            if found == {'state': 'open', 'port': port}:
                return
            time.sleep(0.1)
        raise RuntimeError(f'MCP over HTTP did not open: {found}')

    def said(self) -> str:
        self.log.flush()
        self.log.seek(0)
        return self.log.read()

    def stop(self):
        if self.client is not None:
            self.client.close()
        if self.process.poll() is None:
            self.process.send_signal(signal.SIGTERM)
            try:
                self.process.wait(STOP_SECONDS)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(STOP_SECONDS)
        self.log.close()


def run_suite(suite: str, url: str, token: str, revision: str, results: str) -> int:
    """The suite's server scenarios at `revision`, their checks written under `results`; its exit code."""
    env = dict(os.environ, TUREEN_CONFORMANCE_ORIGIN=url.rsplit('/', 1)[0], TUREEN_CONFORMANCE_TOKEN=token,
               TUREEN_CONFORMANCE_SUITE=os.path.realpath(shutil.which(suite) or suite))
    env['NODE_OPTIONS'] = f'{env.get("NODE_OPTIONS", "")} --import={BEARER.as_uri()}'.strip()
    command = [suite, 'server', '--url', url, '--suite', 'all', '--spec-version', revision,
               '--timeout', str(SCENARIO_MS), '-o', results]
    print(f'\n##### {revision}: {" ".join(command)}', flush=True)
    return subprocess.run(command, stdin=subprocess.DEVNULL, env=env, timeout=SUITE_SECONDS).returncode


def checks_of(results: str) -> dict:
    """{scenario: {check id: (status, message)}} from the suite's results, a repeated id at its most severe."""
    found: dict = {}
    for entry in sorted(os.listdir(results)):
        named = RESULT_DIR.match(entry)
        if not named:
            continue
        scenario = named['scenario']
        checks = found.setdefault(scenario, {})
        path = os.path.join(results, entry, 'checks.json')
        if not os.path.exists(path):
            checks[scenario] = (FAILED, 'the scenario ended without writing its checks')
            continue
        with open(path, encoding='utf-8') as file:
            for check in json.load(file):
                status = check.get('status') if check.get('status') in SEVERITY else FAILED
                message = check.get('errorMessage') or check.get('name') or ''
                before = checks.get(check['id'])
                if before is None or SEVERITY[status] < SEVERITY[before[0]]:
                    checks[check['id']] = (status, message)
    return found


def judged(revision: str, found: dict, expected: dict) -> list:
    """What does not match the expected failures, as lines; each expected failure seen is told too."""
    wrong, listed = [], dict(expected)
    for scenario, checks in sorted(found.items()):
        failed = sorted(check for check, (status, _) in checks.items() if status == FAILED)
        whole = listed.pop(scenario, None)
        if whole is not None:
            if failed:
                print(f'  expected  {revision} {scenario}: {whole}')
            else:
                wrong.append(f'{revision} {scenario}: listed as failing, and it passed')
            continue
        for check in failed:
            reason = listed.pop(f'{scenario}:{check}', None)
            if reason is None:
                wrong.append(f'{revision} {scenario}:{check} failed: {checks[check][1]}')
            else:
                print(f'  expected  {revision} {scenario}:{check}: {reason}')
        for key in [key for key in listed if key.startswith(f'{scenario}:')]:
            listed.pop(key)
            status = checks.get(key.split(':', 1)[1], ('absent',))[0]
            wrong.append(f'{revision} {key}: listed as failing, and it was {status}')
    wrong.extend(f'{revision} {key}: listed as failing, and the suite did not run it' for key in listed)
    return wrong


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--suite', default=str(SUITE), help='the conformance command (default: %(default)s)')
    parser.add_argument('--expected', default=str(EXPECTED), help='the expected failures (default: %(default)s)')
    parser.add_argument('--results', help='keep the suite\'s results in this folder, not there yet')
    parser.add_argument('--revision', action='append', choices=REVISIONS, help='a revision (default: both)')
    options = parser.parse_args(argv)
    with open(options.expected, encoding='utf-8') as file:
        expected = json.load(file)
    revisions = options.revision or list(REVISIONS)
    with tempfile.TemporaryDirectory(prefix='tureen-conformance-') as base:
        results = os.path.abspath(options.results or os.path.join(base, 'results'))
        token, port = secrets.token_urlsafe(32), free_port()
        url = f'http://127.0.0.1:{port}/mcp'
        daemon = Daemon(base, token)
        try:
            daemon.attach()
            daemon.serve_http(port)
            print(f'Tureen serves MCP at {url} (daemon {daemon.process.pid})', flush=True)
            found = {}
            for revision in revisions:
                folder = os.path.join(results, revision)
                os.makedirs(folder)  # a folder of its own: the checks of an earlier run would be read too
                run_suite(options.suite, url, token, revision, folder)
                found[revision] = checks_of(folder)
                if daemon.process.poll() is not None:
                    raise RuntimeError(f'The daemon ended during the run:\n{daemon.said()}')
                if not found[revision]:
                    raise RuntimeError(f'The suite ran no scenario at {revision}')
        except (OSError, RuntimeError, subprocess.SubprocessError) as error:
            print(f'The suite could not be run: {error}', file=sys.stderr)
            return 2
        finally:
            daemon.stop()
            if daemon.process.returncode not in (0, -signal.SIGTERM):
                print(f'The daemon ended with {daemon.process.returncode}', file=sys.stderr)
        wrong = []
        print('\n##### Against the expected failures')
        for revision in revisions:
            ran = found[revision]
            failing = sum(1 for checks in ran.values() if any(status == FAILED for status, _ in checks.values()))
            print(f'{revision}: {len(ran)} scenarios, {len(ran) - failing} passed, {failing} failed')
            wrong.extend(judged(revision, ran, expected.get(revision, {})))
        for line in wrong:
            print(f'  UNEXPECTED  {line}')
        print('As expected.' if not wrong else f'{len(wrong)} unexpected.')
        return 1 if wrong else 0


if __name__ == '__main__':
    sys.exit(main())
