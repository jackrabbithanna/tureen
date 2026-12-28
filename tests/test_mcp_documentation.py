"""The MCP server's page for users (`documentation/mcp-server.md`, WP-142), read back against Tureen.

The stdio configuration the page shows is run as a client runs it: its `command` found on the PATH, where the test
put the real launcher built from `tureen.in` (`test_cli.Launcher`), whose `@bindir@/tureen` starts
`daemon_child.py --app` as an installed launcher starts `tureen daemon`, all on the test's own temporary folders.
The client's lines of the page's example exchange are sent to it, and Tureen's answers are held to the answers the
page shows: every member the page shows is there with the same value (the protocol's revision, the server's name,
the tools' names and titles in their order, the call's result), the server's version excepted, which is the
launcher's; each answer is also checked against the specification's schema (`mcp_schema`). The Flatpak's and HTTP's
configurations are held to the manifest and to the listener's address, and the page's tables of tools to the tools
listed, with no agent allowed and with one; the exchange that starts an agent is run in process (`AgentPageTests`). The daemon ends by itself once the bridge has gone; `test_cli`'s folders end anything left by its own
process id."""
import json
import os
import queue
import re
import shutil
import subprocess
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import mcp_schema
import test_cli
from src.artifact_ids import COLLECTION, DOCUMENT, library_url
from src.cli import statuses
from src.mcp import agent_runs, http, jsonrpc, resources
from src.settings_registry import DEFAULT_HTTP_PORT
from src.tools.types import READ_DOCUMENT
from engine_kind import until
from test_chat_run import answering, call, done, piece
from test_cli import CHILD, ROOT, VERSION, WAIT, Launcher
from test_mcp_agent_runs import Case

PAGE = ROOT / 'documentation' / 'mcp-server.md'
MANIFEST = ROOT / 'io.github.jackrabbithanna.Tureen.json'
# A fenced block's first line: ```json, or ```json client / ```json server for the example exchange.
BLOCK = re.compile(r'^```(\w+)(?: (\w+))?\n(.*?)^```$', re.M | re.S)
# Where the page shows a version that is the reader's own Tureen's.
OWN_VERSION = ('result', 'serverInfo', 'version')


def setUpModule():
    test_cli.BASES.clear()  # a base `test_cli` removed, when it ran first
    test_cli.setUpModule()


def tearDownModule():
    try:
        test_cli.tearDownModule()
    finally:
        test_cli.BASES.clear()


def blocks(language: str, role=None) -> list:
    """The text of each fenced block of the page in `language`, with `role` after it or none."""
    return [text for found, said, text in BLOCK.findall(PAGE.read_text(encoding='utf-8'))
            if found == language and (said or None) == role]


def json_lines(text: str) -> list:
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def section(heading: str) -> str:
    """The page from `heading` to the next heading of any level."""
    return re.split(r'^#+ .*$', PAGE.read_text(encoding='utf-8').split(f'\n{heading}\n', 1)[1], maxsplit=1, flags=re.M)[0]


def tabled(heading: str) -> list:
    """The tools the table under `heading` names, in its order."""
    return re.findall(r'^\| `([a-z_]+)` \|', section(heading), re.M)


def shown_in(case, shown, real, where=(), own=()):
    """Everything the page shows of an answer is in Tureen's, with the same value, but what is at `own`, a member that is
    the reader's own."""
    if where in own:
        case.assertIsInstance(shown, str)
        case.assertIsInstance(real, str)
    elif isinstance(shown, dict):
        case.assertIsInstance(real, dict, where)
        for key, value in shown.items():
            case.assertIn(key, real, where)
            shown_in(case, value, real[key], where + (key,), own)
    elif isinstance(shown, list):
        case.assertIsInstance(real, list, where)
        case.assertEqual(len(shown), len(real), where)
        for number, (value, held) in enumerate(zip(shown, real)):
            shown_in(case, value, held, where + (number,), own)
    else:
        case.assertEqual(shown, real, where)


def configurations() -> list:
    """Each server the page's plain JSON blocks configure, as `mcpServers.tureen`."""
    return [json.loads(text)['mcpServers']['tureen'] for text in blocks('json')]


class Client:
    """A program started as an MCP client starts a stdio server: pipes on its three streams, its standard output
    read as it comes on a thread of its own."""

    def __init__(self, case, argv, env, cwd):
        self.process = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                        env=env, cwd=cwd)
        case.addCleanup(self.end)
        self.out: queue.Queue = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        assert self.process.stdout is not None
        for line in self.process.stdout:
            self.out.put(line)
        self.out.put(None)

    def send(self, message: dict):
        assert self.process.stdin is not None
        self.process.stdin.write((json.dumps(message, ensure_ascii=False) + '\n').encode())
        self.process.stdin.flush()

    def answers(self, count: int) -> list:
        found, end = [], time.monotonic() + WAIT
        while len(found) < count:
            line = self.out.get(timeout=max(0.0, end - time.monotonic()))
            if line is None:
                break
            found.append(json.loads(line))
        return found

    def ended(self) -> tuple:
        """Its status once standard input is closed, and what it said on standard error."""
        assert self.process.stdin is not None and self.process.stderr is not None
        self.process.stdin.close()
        status = self.process.wait(WAIT)
        return status, self.process.stderr.read()

    def end(self):
        if self.process.poll() is None:
            self.process.kill()  # this test's own child, by its own process id
        self.process.wait(WAIT)
        for stream in (self.process.stdin, self.process.stdout, self.process.stderr):
            if stream is not None:
                try:
                    stream.close()
                except OSError:
                    pass


class PageTests(Launcher):
    """The page's stdio configuration, run through the real launcher, and its example exchange read back."""

    def setUp(self):
        super().setUp()
        # `@bindir@/tureen`: what the launcher starts as `tureen daemon`, here the test's daemon at its version.
        bindir = os.path.join(self.base, 'no-bin')
        os.makedirs(bindir)
        Path(bindir, 'tureen').write_text(
            'import os, sys\n'
            f'os.execv(sys.executable, [sys.executable, {str(CHILD)!r}, "--app", "--version", {VERSION!r}, '
            '"--life", "120", "--grace", "0.5", *sys.argv[2:]])\n')
        # `tureen` on the PATH: the launcher itself, as a native install puts it.
        self.path = os.path.join(self.base, 'bin')
        os.makedirs(self.path)
        shutil.copy(self.launcher, os.path.join(self.path, 'tureen'))
        os.chmod(os.path.join(self.path, 'tureen'), 0o755)
        self.env['PATH'] = self.path + os.pathsep + self.env.get('PATH', os.defpath)
        self.env.pop('LANGUAGE', None)  # the tools' titles in English, as the page shows them

    def test_the_stdio_configuration_runs_and_answers_as_the_page_shows(self):
        native = [each for each in configurations() if each.get('command') == 'tureen']
        self.assertEqual(native, [{'command': 'tureen', 'args': ['mcp']}])
        sent_blocks, answer_blocks = blocks('json', 'client'), blocks('json', 'server')
        self.assertEqual((len(sent_blocks), len(answer_blocks)), (1, 1))
        sent, shown = json_lines(sent_blocks[0]), json_lines(answer_blocks[0])
        methods = {message['id']: message['method'] for message in sent if 'id' in message}
        self.assertEqual(sorted(methods), sorted(answer['id'] for answer in shown))
        self.assertIn('tools/list', methods.values())

        command = shutil.which(native[0]['command'], path=self.env['PATH'])
        self.assertEqual(command, os.path.join(self.path, 'tureen'))
        client = Client(self, [command, *native[0]['args']], self.env, self.base)
        for message in sent:
            client.send(message)
        # Standard input is kept open until every answer has come: closed, the bridge would end at once.
        real = {answer['id']: answer for answer in client.answers(len(shown))}
        self.assertEqual(sorted(real), sorted(methods), real)
        for answer in real.values():
            mcp_schema.check_answer(answer, methods[answer['id']])
        for answer in shown:
            with self.subTest(method=methods[answer['id']]):
                shown_in(self, answer, real[answer['id']], own=(OWN_VERSION,))
        opened = next(answer for answer in real.values() if methods[answer['id']] == 'initialize')
        self.assertEqual(opened['result']['serverInfo']['version'], VERSION)
        self.assertEqual(client.ended(), (statuses.OK, b''))

        listed = next(answer for answer in real.values() if methods[answer['id']] == 'tools/list')
        names = [tool['name'] for tool in listed['result']['tools']]
        self.assertEqual(len(names), 10)
        self.assertEqual(sorted(tabled('### The tools')), sorted(names))

    def test_the_lines_to_try_by_hand_are_the_protocol_s(self):
        trying = [text for text in blocks('sh') if '| tureen mcp' in text]  # piped into it, not added to a client
        self.assertEqual(len(trying), 1)
        lines = [json.loads(each) for each in re.findall(r"'(\{.*?\})'", trying[0])]
        self.assertEqual([line['method'] for line in lines], ['initialize', 'notifications/initialized', 'tools/list'])
        self.assertIn('sleep', trying[0])  # the input kept open until the answers have come


class AgentPageTests(Case):
    """What the page says of starting an agent (WP-360): its table held to the tools' definitions, its figures to the
    module's, and its exchange run with an agent allowed, over the bridge's socket and a scripted model."""

    def test_the_three_tools_are_those_offered_once_an_agent_is_allowed(self):
        client = self.client()
        before = self.names(client)
        self.allow(self.agent())
        self.assertEqual(self.names(client)[len(before):], tabled('### The three tools'))
        rows = [[cell.strip() for cell in line.split('|')[1:-1]] for line in section('### The three tools').splitlines()
                if line.startswith('| `')]
        for made, (name, takes, _gives) in zip(agent_runs.definitions([]), rows):
            with self.subTest(tool=made['name']):
                self.assertEqual(name, f"`{made['name']}`")
                self.assertEqual(re.findall('`([a-z]+)`', takes, re.I), list(made['inputSchema']['properties']))

    def test_the_figures_are_the_module_s(self):
        page = PAGE.read_text(encoding='utf-8')
        for words in (f'up to {agent_runs.MOST_TASK:,} characters',
                      f'the answer if the run ends within {agent_runs.WAIT_SECONDS} seconds',
                      f'`seconds` to wait, {agent_runs.WAIT_SECONDS} unless given and {agent_runs.MOST_WAIT_SECONDS} at most',
                      f'An answer longer than {agent_runs.SHOWN:,} characters',
                      f'have a run work past {agent_runs.MOST_MINUTES} minutes',
                      f'**{agent_runs.MOST_MINUTES} minutes of work at most,**',
                      f"an agent's run works for {agent_runs.MOST_MINUTES} minutes at most",
                      f'a run is stopped once {agent_runs.LEASE_SECONDS} seconds pass with no call waiting for it',
                      f'once the {agent_runs.LEASE_SECONDS} seconds have passed',
                      f'`{jsonrpc.TASKS}`'):
            with self.subTest(words=words):
                self.assertIn(words, page)
        self.assertEqual((agent_runs.MOST_RUNS, agent_runs.REMEMBERED_SECONDS), (2, 3600))  # "two at most", "an hour"
        self.assertLess(agent_runs.WITHDRAWN_SECONDS, 60)  # "tried again within a minute"

    def test_the_exchange_that_starts_an_agent_and_waits_is_answered_as_the_page_shows(self):
        (sent,), (shown,) = ([json_lines(text) for text in blocks('json', role)]
                             for role in ('agent_client', 'agent_server'))
        self.db.folders.update(self.granted['id'], {'trust': 'trusted'})
        self.allow(self.agent())
        entered, go_on = threading.Event(), threading.Event()

        def working(kwargs):
            entered.set()
            until(go_on.is_set)
            yield piece('Written.', calls=[call('write', path='REVIEW.md', content='One finding.')])
            yield done(5000, 400)
        self.script += [working, answering(piece(shown[1]['result']['structuredContent']['answer']), done(6250, 240))]
        client = self.client()
        with patch.object(agent_runs, 'WAIT_SECONDS', 0.05):
            client.request(sent[0]['method'], sent[0]['params'], request_id=sent[0]['id'])
            started = client.answer(sent[0]['id'])
        self.assertTrue(entered.wait(WAIT))
        found, example = started['result']['structuredContent'], shown[0]['result']['structuredContent']
        self.assertEqual(sent[1]['params']['arguments']['runId'], example['runId'])

        def as_shown(answer: dict) -> dict:
            """An answer with the page's run id, and the page's word for what the agent is doing, in place of its own."""
            text = json.dumps(answer).replace(found['runId'], example['runId'])
            return json.loads(text.replace(f"working, {found['doing']}", f"working, {example['doing']}")
                              .replace(f'"doing": "{found["doing"]}"', f'"doing": "{example["doing"]}"'))
        shown_in(self, shown[0], as_shown(started))
        params = {**sent[1]['params'], 'arguments': {**sent[1]['params']['arguments'], 'runId': found['runId']}}
        client.request(sent[1]['method'], params, request_id=sent[1]['id'])
        go_on.set()
        shown_in(self, shown[1], as_shown(client.answer(sent[1]['id'])))


class ResourcePageTests(unittest.TestCase):
    def test_the_addresses_and_the_figures_of_a_part_are_the_module_s(self):
        said = section('### Collections and documents as resources')
        for words in (f'documents\' titles and addresses, {resources.LISTED_MOST} at most',
                      f'parts of up to {resources.DOCUMENT_MOST:,} characters',
                      f"`{library_url(COLLECTION, '<id>')}`", f"`{library_url(DOCUMENT, '<id>')}`",
                      f'`{library_url(DOCUMENT, "x", 1).removeprefix(library_url(DOCUMENT, "x")).rstrip("1")}`',
                      f'`{READ_DOCUMENT}`'):
            with self.subTest(words=words):
                self.assertIn(words, said)


class ConfigurationTests(unittest.TestCase):
    """The Flatpak's configuration and HTTP's, against what is built."""

    def test_claude_code_is_given_the_same_commands(self):
        manifest = json.loads(MANIFEST.read_text(encoding='utf-8'))
        added = [text.strip() for text in blocks('sh') if text.startswith('claude mcp add')]
        self.assertIn('claude mcp add --scope user tureen -- tureen mcp', added)
        self.assertIn(f"claude mcp add --scope user tureen -- flatpak run {manifest['id']} mcp", added)
        http_line = [text for text in added if '--transport http' in text]
        self.assertEqual(len(http_line), 1)
        self.assertIn(f'http://{http.ADDRESS}:{DEFAULT_HTTP_PORT}{http.PATH}', http_line[0])

    def test_the_flatpak_s_runs_its_command_with_mcp(self):
        manifest = json.loads(MANIFEST.read_text(encoding='utf-8'))
        flatpak = [each for each in configurations() if each.get('command') == 'flatpak']
        self.assertEqual(flatpak, [{'command': 'flatpak', 'args': ['run', manifest['id'], 'mcp']}])
        self.assertEqual(manifest['command'], 'tureen')

    def test_http_s_is_the_listener_s_address_and_a_bearer_token(self):
        over_http = [each for each in configurations() if 'url' in each]
        self.assertEqual(len(over_http), 1)
        self.assertEqual(over_http[0]['url'], f'http://{http.ADDRESS}:{DEFAULT_HTTP_PORT}{http.PATH}')
        self.assertEqual(list(over_http[0]['headers']), ['Authorization'])
        self.assertRegex(over_http[0]['headers']['Authorization'], r'^Bearer \S+$')
