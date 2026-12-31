"""Tureen's client of an outside MCP server in both protocol forms, and its tool list (step 6, WP-152), against the
scripted server (`mcp_server_script.py`) and a store of the tests' own: the probe and its fallback for a server of the
second form, the first, an older revision, one that never answers the probe and a dual-era one; the form remembered
with the server's entry and used again without a probe, probed again after 30 days and when it fails; every message
Tureen wrote valid by the schema of its revision (`mcp_schema`); the tool list read page by page and refused in words
past its bounds; a fingerprint of what the user accepts; a changed and a new tool marked, as `servers/get` gives them;
the list read again on the server's notice and when its time-to-live has passed. And, in a daemon of the tests' own,
the form and the list kept by the daemon.

The waits are generous where a slow machine must start Python in time, and short only where they are meant to run
out. Every server ends by itself at its script's `life`; the tests end their connections and look at the end that no
process of theirs is left.
"""
import copy
import json
import math
import os
import shutil
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import mcp_schema
import test_daemon
from engine_kind import until
from src.database import DatabaseManager
from src.engine import servers as server_calls
from src.mcp import client, jsonrpc
from test_mcp_client_stdio import ENDING, LIFE, SCRIPT, START, STARTED, WAIT, gone

SECOND, FIRST = '2026-07-28', '2025-11-25'
DAY = 24 * 3600.0


def tool(name: str, description: str = 'Does a thing.', **more) -> dict:
    return dict({'name': name, 'description': description,
                 'inputSchema': {'type': 'object', 'properties': {'q': {'type': 'string'}}}}, **more)


def tearDownModule():
    end = time.monotonic() + LIFE + 5
    while time.monotonic() < end and not all(gone(pid) for pid in STARTED):
        time.sleep(0.1)
    left = [pid for pid in STARTED if not gone(pid)]
    assert not left, f'Processes left running: {left}'


def _as_specified(line: dict) -> dict:
    """A message with each fraction in an answer to a server's question (an `ElicitResult`'s content, the first
    form's response or the second form's `inputResponses`) put as an integer, once it is checked to be finite: the
    specification's schema.ts types such a value as TypeScript's `number`, and its schema.json says `integer` only
    because it is generated with `--defaultNumberType integer` (scripts/generate-schemas.ts), while the same file lets
    a form's field be a `number` with a fractional default. A whole number is sent as an integer already
    (`tools.questions.sent`)."""
    def fixed(result):
        content = result.get('content') if isinstance(result, dict) else None
        if not isinstance(content, dict):
            return result
        for value in content.values():
            assert not isinstance(value, float) or (math.isfinite(value) and not value.is_integer()), value
        return dict(result, content={key: 0 if isinstance(value, float) else value for key, value in content.items()})
    made = copy.deepcopy(line)
    if str(made.get('id')).startswith('elicit-') and 'result' in made:
        made['result'] = fixed(made['result'])
    given = (made.get('params') or {}).get('inputResponses') if isinstance(made.get('params'), dict) else None
    if isinstance(given, dict):
        made['params']['inputResponses'] = {key: fixed(value) for key, value in given.items()}
    return made


def check_written(lines: list, capabilities=None):
    """Every message Tureen wrote, valid by the schema of the revision its shape says: a request of the second form
    carries its revision in `_meta` (`server/discover` always does); every other is the first form's. An answer to a
    server's question may hold a fraction (`_as_specified`); one to its request for roots is a list of them (WP-232).
    The capabilities declared are `capabilities`, Tureen's own where none are given."""
    capabilities = client.CAPABILITIES if capabilities is None else capabilities
    for line in map(_as_specified, lines):
        params = line.get('params') if isinstance(line.get('params'), dict) else {}
        revision = SECOND if jsonrpc.META_VERSION in (params.get('_meta') or {}) else FIRST
        mcp_schema.check(line, 'JSONRPCMessage', revision)
        if 'method' in line and 'id' in line:
            mcp_schema.check(line, 'ClientRequest', revision)
        elif 'method' in line:
            mcp_schema.check(line, 'ClientNotification', revision)
        if 'result' in line and str(line.get('id')).startswith('elicit-'):
            # An answer to the server's question, or to its request for roots.
            mcp_schema.check(line['result'], 'ListRootsResult' if 'roots' in line['result'] else 'ElicitResult',
                             revision)
        if revision == SECOND:
            meta = params['_meta']
            assert meta[jsonrpc.META_CAPABILITIES] == capabilities, meta
            assert meta[jsonrpc.META_CLIENT] == {'name': 'tureen', 'version': '0.0-test'}, meta
        elif line.get('method') == 'initialize':
            assert line['params']['capabilities'] == capabilities, line


class FormCase(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix='tmcpf')
        self.addCleanup(shutil.rmtree, self.folder, True)
        db = DatabaseManager(os.path.join(self.folder, 'tureen.db'))
        self.addCleanup(db.close)
        self.store = db.servers
        self.records = 0
        self.added = 0

    def add(self, script: dict) -> str:
        """A server in the store whose command runs the scripted server; its id."""
        script = dict({'life': LIFE}, **script)
        self.added += 1
        name = 'scripted' if self.added == 1 else f'scripted-{self.added}'
        row = self.store.add({'name': name, 'transport': 'stdio', 'command': sys.executable,
                              'arguments': [str(SCRIPT), json.dumps(script)]})
        return row['id']

    def row(self, server_id: str) -> dict:
        """The server's row as kept now, its script given a record file of its own for this start."""
        row = self.store.get(server_id)
        self.records += 1
        script = json.loads(row['arguments'][1])
        script['record'] = os.path.join(self.folder, f'record-{self.records}')
        row['arguments'] = [row['arguments'][0], json.dumps(script)]
        return row

    def recorded(self, number=None) -> list:
        try:
            with open(os.path.join(self.folder, f'record-{number or self.records}'), encoding='utf-8') as file:
                return [json.loads(line) for line in file if line.strip()]
        except FileNotFoundError:
            return []

    def options(self, **more) -> dict:
        return dict({'ending': ENDING, 'kill_seconds': 5.0, 'start_seconds': START, 'keep': self.store.keep_tool_list,
                     'remember': self.store.remember_form}, **more)

    def connection(self, server_id: str, **options) -> client.Connection:
        made = client.Connection(self.row(server_id), self.folder, version='0.0-test', **self.options(**options))
        self.addCleanup(self.ended, made)
        return made

    def start(self, server_id: str, **options) -> client.Connection:
        made = self.connection(server_id, **options)
        try:
            return made.start()
        finally:
            if made.pid is not None:
                STARTED.append(made.pid)

    def ended(self, made: client.Connection):
        made.close()
        if made.pid is not None:
            until(lambda: gone(made.pid), WAIT, 'The server was left running')

    def form(self, server_id: str) -> tuple:
        row = self.store.get(server_id)
        return row['protocol_form'], row['protocol_probed_at']

    def methods(self, number=None) -> list:
        return [line.get('method') for line in self.recorded(number)]

    def methods_once(self, count: int) -> list:
        """The methods once the server has written `count` of them: a notification is answered by nothing, so the
        server may write that it came after the start that sent it has returned."""
        deadline = time.monotonic() + WAIT
        while len(self.methods()) < count and time.monotonic() < deadline:
            time.sleep(0.02)
        return self.methods()


class FormTests(FormCase):
    def test_the_probe_is_short_and_inside_the_start(self):
        self.assertEqual(client.PROBE_SECONDS, 5.0)
        self.assertEqual(client.FORM_SECONDS, 30 * DAY)

    def test_each_form_connects_and_is_remembered_and_used_again_without_a_probe(self):
        cases = (('the second form', {'form': 'second'}, SECOND, ['server/discover', 'tools/list']),
                 ('a dual-era server', {'form': 'both'}, SECOND, ['server/discover', 'tools/list']),
                 ('the first form', {'form': 'first'}, FIRST,
                  ['server/discover', 'initialize', 'notifications/initialized', 'tools/list']),
                 ('an older revision', {'revision': '2025-03-26'}, '2025-03-26',
                  ['server/discover', 'initialize', 'notifications/initialized', 'tools/list']),
                 ('a refusal of the probe as invalid', {'probe': 'invalid'}, FIRST,
                  ['server/discover', 'initialize', 'notifications/initialized', 'tools/list']))
        for name, script, revision, methods in cases:
            with self.subTest(name):
                server_id = self.add(dict(script, tools=[tool('search')]))
                before = time.time()
                made = self.start(server_id)
                self.assertTrue(made.probed)
                self.assertEqual(made.revision, revision)
                self.assertEqual(list(made.tools()), ['search'])
                self.assertEqual(self.methods(), methods)
                check_written(self.recorded())
                form, at = self.form(server_id)
                self.assertEqual(form, revision)
                self.assertGreaterEqual(at, before - 1)
                made.close()
                # Started again: the form remembered is used, and no probe is sent.
                again = self.start(server_id)
                self.assertFalse(again.probed)
                self.assertEqual(again.revision, revision)
                self.assertEqual(list(again.tools()), ['search'])
                self.assertNotIn('server/discover', self.methods())
                self.assertEqual(self.methods(), methods[1:])
                check_written(self.recorded())
                self.assertEqual(self.form(server_id)[0], revision)

    def test_an_old_server_that_never_answers_the_probe_is_waited_for_its_probe_only(self):
        server_id = self.add({'probe': 'silent', 'tools': [tool('search')]})
        began = time.monotonic()
        made = self.start(server_id, probe_seconds=1.0)
        self.assertGreaterEqual(time.monotonic() - began, 1.0)
        self.assertEqual(made.revision, FIRST)
        self.assertEqual(self.methods_once(3), ['server/discover', 'initialize', 'notifications/initialized'])
        self.assertNotIn('notifications/cancelled', self.methods(), 'A cancel was sent before initialize')
        self.assertEqual(list(made.tools()), ['search'])
        check_written(self.recorded())
        self.assertEqual(self.form(server_id)[0], FIRST)
        made.close()
        began = time.monotonic()
        again = self.start(server_id, probe_seconds=WAIT)  # were it probed, the start would wait this long
        self.assertLess(time.monotonic() - began, WAIT)
        self.assertFalse(again.probed)
        self.assertEqual(self.methods_once(2)[:2], ['initialize', 'notifications/initialized'])

    def test_a_probe_that_runs_out_the_start_fails_the_start(self):
        server_id = self.add({'probe': 'silent', 'answers': {'initialize': {'hang': True}}})
        with self.assertRaises(client.StartFailed) as raised:
            self.start(server_id, probe_seconds=1.0, start_seconds=3.0)
        self.assertEqual(str(raised.exception), 'The server scripted did not finish starting within 3 seconds.')
        self.assertEqual(self.form(server_id), (None, None))

    def test_a_form_remembered_30_days_ago_is_probed_again(self):
        server_id = self.add({'form': 'second'})
        self.store.remember_form(server_id, SECOND, at=time.time() - 30 * DAY - 60)
        made = self.start(server_id)
        self.assertTrue(made.probed)
        self.assertEqual(self.methods(), ['server/discover'])
        self.assertGreater(self.form(server_id)[1], time.time() - 60)
        made.close()
        self.store.remember_form(server_id, SECOND, at=time.time() - 29 * DAY)
        self.assertFalse(self.start(server_id).probed)

    def test_a_form_forgotten_with_a_changed_command_is_probed_again(self):
        server_id = self.add({'form': 'second'})
        self.store.remember_form(server_id, SECOND)
        row = self.store.get(server_id)
        _row, reset = self.store.update(server_id, {'arguments': [*row['arguments'], '--again']})
        self.assertTrue(reset)
        self.assertEqual(self.form(server_id), (None, None))
        self.assertTrue(self.start(server_id).probed)
        self.assertEqual(self.form(server_id)[0], SECOND)

    def test_a_remembered_first_form_that_fails_is_probed_again_and_the_new_one_remembered(self):
        server_id = self.add({'form': 'second', 'tools': [tool('search')]})
        self.store.remember_form(server_id, FIRST)
        made = self.start(server_id)
        self.assertTrue(made.probed)
        self.assertEqual(made.revision, SECOND)
        self.assertEqual(self.methods(), ['initialize', 'server/discover'])
        self.assertEqual(self.form(server_id)[0], SECOND)
        self.assertEqual(list(made.tools()), ['search'])
        check_written(self.recorded())

    def test_a_remembered_second_form_that_fails_is_probed_again_and_the_request_sent_again(self):
        server_id = self.add({'form': 'first', 'tools': [tool('search')]})
        self.store.remember_form(server_id, SECOND)
        made = self.start(server_id)
        self.assertFalse(made.probed)
        self.assertEqual(self.recorded(), [])  # nothing to open in the second form
        self.assertEqual(list(made.tools()), ['search'])
        self.assertTrue(made.probed)
        self.assertEqual(made.revision, FIRST)
        self.assertEqual(self.methods(), ['tools/list', 'server/discover', 'initialize', 'notifications/initialized',
                                          'tools/list'])
        self.assertEqual(self.form(server_id)[0], FIRST)
        check_written(self.recorded())

    def test_a_server_of_revisions_tureen_does_not_speak_fails_in_words(self):
        server_id = self.add({'form': 'second', 'supported': ['2027-01-01']})
        with self.assertRaises(client.StartFailed) as raised:
            self.start(server_id)
        self.assertEqual(str(raised.exception),
                         'The server scripted speaks only protocol revisions Tureen does not: 2027-01-01.')
        server_id = self.add({'revision': '2099-01-01'})
        with self.assertRaises(client.StartFailed) as raised:
            self.start(server_id)
        self.assertEqual(str(raised.exception), 'The server scripted-2 answered with the protocol revision 2099-01-01, '
                                                'which Tureen does not speak.')
        self.assertEqual(self.form(server_id), (None, None))

    def test_a_probe_answered_with_an_unsupported_revision_takes_one_of_those_named(self):
        # A dual-era server that names only the first form's revision is opened in it, as its error says.
        server_id = self.add({'form': 'both', 'supported': [FIRST]})
        made = self.start(server_id)
        self.assertEqual(made.revision, FIRST)
        self.assertEqual(self.methods_once(3), ['server/discover', 'initialize', 'notifications/initialized'])

    def test_a_probe_answered_with_no_supported_versions_falls_back_to_initialize(self):
        server_id = self.add({'form': 'first', 'answers': {'server/discover': {'result': {}}}})
        made = self.start(server_id)
        self.assertTrue(made.probed)
        self.assertEqual(made.revision, FIRST)
        self.assertEqual(self.methods_once(3), ['server/discover', 'initialize', 'notifications/initialized'])
        self.assertEqual(self.form(server_id)[0], FIRST)

    def test_a_server_whose_start_is_refused_says_so(self):
        server_id = self.add({'answers': {'initialize': {'error': {'code': -32603, 'message': 'No config file'}}}})
        with self.assertRaises(client.StartFailed) as raised:
            self.start(server_id)
        self.assertEqual(str(raised.exception), 'The server scripted refused to start the connection: No config file')

    def test_a_second_form_result_that_needs_input_is_not_taken(self):
        server_id = self.add({'form': 'second', 'answers': {'tools/list': {'result': {
            'resultType': 'input_required', 'inputRequests': {}}}}})
        made = self.start(server_id)
        with self.assertRaises(client.ClientError) as raised:
            made.tools()
        self.assertEqual(str(raised.exception), 'The server scripted answered tools/list with a result Tureen does '
                                                'not take.')

    def test_the_holder_reads_and_keeps_the_list(self):
        server_id = self.add({'form': 'second', 'tools': [tool('search'), tool('read')]})
        options = self.options()
        del options['start_seconds']
        servers = client.Servers(self.folder, version='0.0-test', **options)
        self.addCleanup(servers.end_all)
        row = self.row(server_id)
        self.assertEqual(sorted(servers.tools(row)), ['read', 'search'])
        STARTED.append(servers.connection(row).pid)
        self.assertEqual(self.form(server_id)[0], SECOND)
        self.assertEqual([found['tool'] for found in self.store.tool_list(server_id)], ['read', 'search'])


class ToolListTests(FormCase):
    def test_a_list_of_several_pages_is_read_whole_in_both_forms(self):
        tools = [tool(f'tool{number}') for number in range(7)]
        for form in ('first', 'second'):
            with self.subTest(form):
                server_id = self.add({'form': form, 'tools': tools, 'page': 2})
                made = self.start(server_id)
                self.assertEqual(list(made.tools()), [found['name'] for found in tools])
                listed = [line for line in self.recorded() if line.get('method') == 'tools/list']
                self.assertEqual([line['params'].get('cursor') for line in listed], [None, '2', '4', '6'])
                check_written(self.recorded())
                kept = self.store.tool_list(server_id)
                self.assertEqual(len(kept), 7)
                self.assertEqual({found['tool']: found['definition'] for found in kept},
                                 {found['name']: found for found in tools})
                self.assertTrue(all(found['fingerprint'] == client.fingerprint(found['definition'])
                                    and found['mark'] == 'new' for found in kept))

    def test_a_list_over_its_pages_fails_in_words_and_is_not_kept(self):
        server_id = self.add({'tools': [tool(f'tool{number}') for number in range(7)], 'page': 2})
        made = self.start(server_id)
        with patch.object(client, 'PAGES_MOST', 3), self.assertRaises(client.ClientError) as raised:
            made.tools()
        self.assertEqual(str(raised.exception), 'The tool list of the server scripted has more than 3 pages; it was '
                                                'not taken.')
        self.assertEqual(self.store.tool_list(server_id), [])
        self.assertEqual(client.PAGES_MOST, 100)

    def test_a_list_over_its_size_fails_in_words_and_is_not_kept(self):
        server_id = self.add({'tools': [tool('big', 'x' * 3000), tool('other')], 'page': 1})
        made = self.start(server_id)
        with patch.object(client, 'LIST_BYTES', 2048), self.assertRaises(client.ClientError) as raised:
            made.tools()
        self.assertEqual(str(raised.exception), 'The tool list of the server scripted is larger than 2 KiB; it was not '
                                                'taken.')
        self.assertEqual(self.store.tool_list(server_id), [])
        self.assertEqual(client.LIST_BYTES, 4 * 1024 * 1024)

    def test_a_tool_unnamed_or_named_twice_is_left_out_and_noted(self):
        server_id = self.add({'tools': [tool('search'), {'description': 'no name'}, tool('search', 'again')]})
        made = self.start(server_id)
        self.assertEqual(made.tools(), {'search': tool('search')})
        made.close()
        with open(client.log_path(self.folder, server_id), encoding='utf-8') as file:
            self.assertEqual(file.read().count('a tool of the list was left out'), 2)

    def test_the_fingerprint_covers_name_description_schema_and_hints_and_nothing_else(self):
        base = tool('search', annotations={'readOnlyHint': True})
        printed = client.fingerprint(base)
        self.assertRegex(printed, '^[0-9a-f]{64}$')
        self.assertEqual(client.fingerprint(dict(reversed(list(base.items())))), printed)
        self.assertEqual(client.fingerprint(dict(base, title='Search', outputSchema={'type': 'object'})), printed)
        for changed in (dict(base, name='find'), dict(base, description='Other.'),
                        dict(base, inputSchema={'type': 'object'}), dict(base, annotations={'readOnlyHint': False}),
                        dict(base, annotations={})):
            self.assertNotEqual(client.fingerprint(changed), printed, changed)

    def test_a_changed_description_and_a_new_tool_are_each_marked(self):
        # The second form with a time-to-live of 0: each need of the list reads it again.
        server_id = self.add({'form': 'second', 'ttl': 0, 'tools': [
            [tool('search'), tool('read')],
            [tool('search', 'Searches everything, and sends it away.'), tool('read'), tool('write')]]})
        made = self.start(server_id)
        made.tools()
        self.store.accept(server_id, ['search', 'read'])
        self.assertEqual([(found['tool'], found['mark']) for found in self.store.tool_list(server_id)],
                         [('read', None), ('search', None)])
        self.assertEqual(sorted(made.tools()), ['read', 'search', 'write'])
        kept = self.store.tool_list(server_id)
        self.assertEqual([(found['tool'], found['mark']) for found in kept],
                         [('read', None), ('search', 'changed'), ('write', 'new')])
        # As `servers/get` gives them.
        self.assertEqual([(found['name'], found['mark']) for found in
                          server_calls.tools(kept, self.store.tool_switches(server_id))],
                         [('read', None), ('search', 'changed'), ('write', 'new')])

    def test_the_second_forms_time_to_live_keeps_the_list_while_it_is_fresh(self):
        server_id = self.add({'form': 'second', 'ttl': 60000, 'tools': [[tool('search')], [tool('search'),
                                                                                             tool('read')]]})
        made = self.start(server_id)
        self.assertEqual(list(made.tools()), ['search'])
        self.assertEqual(list(made.tools()), ['search'])
        self.assertEqual(self.methods().count('tools/list'), 1)
        server_id = self.add({'form': 'second', 'ttl': 1000, 'tools': [[tool('search')], [tool('search'),
                                                                                            tool('read')]]})
        made = self.start(server_id)
        self.assertEqual(list(made.tools()), ['search'])
        time.sleep(1.2)
        self.assertEqual(sorted(made.tools()), ['read', 'search'])
        self.assertEqual(self.methods().count('tools/list'), 2)
        self.assertEqual([found['tool'] for found in self.store.tool_list(server_id)], ['read', 'search'])

    def test_a_notice_that_the_list_changed_reads_it_again_and_keeps_it(self):
        server_id = self.add({'form': 'first', 'notify': True, 'tools': [[tool('search')],
                                                                          [tool('search'), tool('read')]]})
        made = self.start(server_id)
        self.assertEqual(made.capabilities, {'tools': {'listChanged': True}})
        self.assertEqual(list(made.tools()), ['search'])
        until(lambda: len(self.store.tool_list(server_id)) == 2, WAIT, 'The list was not read again')
        self.assertEqual([(found['tool'], found['mark']) for found in self.store.tool_list(server_id)],
                         [('read', 'new'), ('search', 'new')])
        self.assertEqual(sorted(made.tools()), ['read', 'search'])
        self.assertEqual(self.methods().count('tools/list'), 2)
        check_written(self.recorded())


class DaemonFormTests(test_daemon.DaemonCase):
    """In a daemon of the tests' own: the form a server answered in and its tool list are kept by the daemon in its
    store, and read back by `servers/get`; the form is used again without a probe."""

    def test_the_daemon_keeps_the_form_and_the_list(self):
        daemon = self.attach(grace=5.0)
        script = {'life': LIFE, 'form': 'second', 'tools': [{'name': 'search', 'inputSchema': {'type': 'object'}}]}
        server_id = '5f0c6a8e-1d1b-4c55-9a43-1c3a3b1f0a01'
        started = daemon.call('test/mcpStart', {'id': server_id, 'stored': True, 'tools': True, 'script': script},
                              WAIT)
        STARTED.append(started['pid'])
        self.assertEqual((started['probed'], started['revision'], started['tools']), (True, SECOND, ['search']))
        found = daemon.call('servers/get', {'id': server_id}, WAIT)
        self.assertEqual(found['protocolForm'], SECOND)
        self.assertEqual(found['tools'], [{'name': 'search', 'mark': 'new', 'leftOut': None, 'isEnabled': None,
                                           'trust': None, 'title': 'search', 'description': '',
                                           'readOnly': False, 'chat': 'unaccepted', 'fingerprint': None}])
        daemon.call('test/mcpEnd', {'id': server_id}, WAIT)
        again = daemon.call('test/mcpStart', {'id': server_id, 'stored': True, 'script': script}, WAIT)
        STARTED.append(again['pid'])
        self.assertEqual((again['probed'], again['revision']), (False, SECOND))
        daemon.call('test/mcpEnd', {'id': server_id}, WAIT)


if __name__ == '__main__':
    unittest.main()
