"""The client side of the conformance suite in CI (WP-161): `tools/mcp_client_conformance.py`, the program the suite
runs as its client under test, run here as the suite runs it (the address as its last argument; the scenario, the
revision and a context in the environment) against the scripted MCP server behind a loopback listener
(`test_mcp_client_http.Harness`), for each scenario the scripted server can stand in for: what it sends, that every
message it wrote is valid by its revision's schema, how it answers a server's question, its exit statuses and its
deadline. Then `tools/mcp_conformance.py --client`: its reading of the suite's results (a client scenario's folder,
`auth/…` one below), its verdict against the expected-failures file, the file itself, and the whole chain with a
stand-in for the suite's command that runs the program as the suite does, through a shell. Node is not here: the
suite itself runs in CI alone.

Every listener is on 127.0.0.1 and stops at the end of its test or at its life; every program run here ends by
itself at its deadline, and is waited for with a time limit."""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import mcp_schema
from test_mcp_client_forms import check_written
from test_mcp_client_http import Harness, decoded

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
import mcp_client_conformance as program  # noqa: E402
import mcp_conformance as runner  # noqa: E402

PROGRAM = ROOT / 'tools' / 'mcp_client_conformance.py'
SECOND, FIRST = mcp_schema.MODERN, mcp_schema.LATEST
WAIT = 60.0
DEFAULTS_SCHEMA = {'type': 'object', 'required': [], 'properties': {
    'name': {'type': 'string', 'description': 'User name', 'default': 'John Doe'},
    'age': {'type': 'integer', 'description': 'User age', 'default': 30},
    'score': {'type': 'number', 'description': 'User score', 'default': 95.5},
    'status': {'type': 'string', 'enum': ['active', 'inactive', 'pending'], 'default': 'active'},
    'verified': {'type': 'boolean', 'default': True}}}
CONFIRM = {'message': 'Please confirm to continue',
           'requestedSchema': {'type': 'object', 'properties': {'confirmed': {'type': 'boolean'}}}}
FOCAL_SCHEMA = {
    '$schema': 'https://json-schema.org/draft/2020-12/schema', 'type': 'object',
    '$defs': {'address': {'$anchor': 'addressDef', 'type': 'object',
                          'properties': {'street': {'type': 'string'}, 'city': {'type': 'string'}}}},
    'properties': {'name': {'type': 'string'}, 'address': {'$ref': '#/$defs/address'},
                   'contactMethod': {'type': 'string', 'enum': ['phone', 'email']},
                   'phone': {'type': 'string'}, 'email': {'type': 'string'}},
    'allOf': [{'anyOf': [{'required': ['phone']}, {'required': ['email']}]}],
    'if': {'properties': {'contactMethod': {'const': 'phone'}}, 'required': ['contactMethod']},
    'then': {'required': ['phone']}, 'else': {'required': ['email']}, 'additionalProperties': False}
CUSTOM_SCHEMA = {'type': 'object', 'required': ['region', 'priority', 'query'], 'properties': {
    'region': {'type': 'string', 'x-mcp-header': 'Region'},
    'priority': {'type': 'integer', 'x-mcp-header': 'Priority'},
    'verbose': {'type': 'boolean', 'x-mcp-header': 'Verbose'},
    'empty_val': {'type': 'string', 'x-mcp-header': 'EmptyVal'},
    'method_val': {'type': 'string', 'x-mcp-header': 'Method'},
    'float_val': {'type': 'number'},
    'non_ascii_val': {'type': 'string', 'x-mcp-header': 'NonAscii'},
    'tab_val': {'type': 'string', 'x-mcp-header': 'Tab'},
    'query': {'type': 'string'}}}
CUSTOM_CALLS = [
    {'name': 'test_custom_headers', 'arguments': {
        'region': 'us-west1', 'priority': 42, 'verbose': False, 'empty_val': '', 'method_val': 'test-method',
        'float_val': 3.14159, 'non_ascii_val': 'Hello, 世界', 'tab_val': '\tindented', 'query': 'SELECT 1'}},
    {'name': 'test_custom_headers_null', 'arguments': {'region': 'us-east1', 'priority': 1, 'verbose': None,
                                                       'query': 'SELECT 1'}}]


def tool(name: str, schema=None) -> dict:
    return {'name': name, 'description': f'The tool {name}.',
            'inputSchema': schema or {'type': 'object', 'properties': {}, 'required': []}}


def done(text: str = 'done') -> dict:
    return {'result': {'content': [{'type': 'text', 'text': text}]}}


def run(url: str, scenario=None, revision=None, context=None, args=(), timeout=WAIT):
    """The program as the suite runs it: (exit status, standard output, standard error)."""
    env = {name: value for name, value in os.environ.items() if not name.startswith('MCP_CONFORMANCE_')}
    env['PYTHONDONTWRITEBYTECODE'] = '1'
    for name, value in (('SCENARIO', scenario), ('PROTOCOL_VERSION', revision), ('CONTEXT', context)):
        if value is not None:
            env[f'MCP_CONFORMANCE_{name}'] = value if isinstance(value, str) else json.dumps(value)
    made = subprocess.run([sys.executable, str(PROGRAM), *args, *([url] if url else [])], env=env, cwd=ROOT,
                          stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout)
    return made.returncode, made.stdout, made.stderr


class ProgramCase(unittest.TestCase):
    def harness(self, script: dict) -> Harness:
        made = Harness(script)
        self.addCleanup(made.stop)
        return made

    def ran(self, harness: Harness, scenario: str, revision: str, context=None) -> str:
        """Run a scenario that should succeed: its standard output; every message the client wrote is valid."""
        status, out, err = run(harness.url, scenario, revision, context)
        self.assertEqual(status, 0, f'{out}\n{err}')
        self.assertIn('done', out)
        check_written([self.as_tests_own(body) for body in harness.bodies()])
        self.assertEqual(harness.mismatches, [])
        return out

    def as_tests_own(self, body: dict) -> dict:
        """A message as `check_written` takes it: the program names Tureen's own version, the tests' client theirs."""
        meta = (body.get('params') or {}).get('_meta') if isinstance(body.get('params'), dict) else None
        if not isinstance(meta, dict) or 'io.modelcontextprotocol/clientInfo' not in meta:
            return body
        self.assertEqual(meta['io.modelcontextprotocol/clientInfo'], {'name': 'tureen', 'version': program.version()})
        made = json.loads(json.dumps(body))
        made['params']['_meta']['io.modelcontextprotocol/clientInfo']['version'] = '0.0-test'
        return made

    def calls(self, harness: Harness) -> list:
        return [body for body in harness.bodies() if body.get('method') == 'tools/call']

    @staticmethod
    def headers_of_call(harness: Harness, name: str) -> dict:
        found = [headers for verb, headers, body in harness.posts
                 if body is not None and body.get('method') == 'tools/call' and body['params']['name'] == name]
        return {key.lower(): value for key, value in found[0].items()}


class ArgumentTests(ProgramCase):
    def test_a_scenario_and_an_address_are_needed(self):
        status, _out, err = run('http://127.0.0.1:9/mcp')
        self.assertEqual(status, 2)
        self.assertIn('no scenario', err)
        status, _out, err = run('', 'initialize', FIRST)
        self.assertEqual(status, 2)
        self.assertIn('url', err)

    def test_an_unknown_scenario_revision_or_context_is_refused_before_connecting(self):
        harness = self.harness({'form': 'first'})
        for scenario, revision, context, words in (('no-such-scenario', FIRST, None, 'no such scenario'),
                                                   ('initialize', '2099-01-01', None, 'does not speak'),
                                                   ('http-custom-headers', SECOND, '{not json', 'not JSON'),
                                                   ('http-custom-headers', SECOND, '[1]', 'not a JSON object')):
            with self.subTest(scenario=scenario, revision=revision):
                status, _out, err = run(harness.url, scenario, revision, context)
                self.assertEqual(status, 2)
                self.assertIn(words, err)
        self.assertEqual(harness.posts, [])

    def test_options_win_over_the_environment(self):
        harness = self.harness({'form': 'first', 'tools': [tool('anything')]})
        status, out, err = run(harness.url, 'no-such-scenario', SECOND,
                               args=('--scenario', 'initialize', '--revision', FIRST))
        self.assertEqual(status, 0, err)
        self.assertIn(f'initialize at {FIRST}', out)
        self.assertEqual(harness.methods()[0], 'initialize')

    def test_the_revision_is_the_suites_default_when_none_is_given(self):
        harness = self.harness({'form': 'first'})
        status, out, err = run(harness.url, 'initialize')
        self.assertEqual(status, 0, err)
        self.assertIn(f'at {FIRST}', out)

    def test_it_ends_itself_at_its_deadline(self):
        harness = self.harness({'form': 'first', 'answers': {'initialize': {'hang': True}}})
        status, _out, _err = run(harness.url, 'initialize', FIRST, args=('--deadline', '2'), timeout=20)
        self.assertEqual(status, 3)

    def test_a_scenario_of_oauth_fails_in_words_where_the_server_does_not_say_where_to_sign_in(self):
        for revision in (FIRST, SECOND):
            with self.subTest(revision=revision):
                harness = self.harness({'form': 'first' if revision == FIRST else 'second', 'token': 'a-token',
                                        'challenge': 'oauth'})
                status, _out, err = run(harness.url, 'auth/metadata-default', revision)
                self.assertEqual(status, 1)
                self.assertIn('does not say where to sign in to it', err)
                self.assertIn('the connection\'s log', err)


class FirstFormTests(ProgramCase):
    def test_initialize_opens_at_once_in_the_remembered_form(self):
        harness = self.harness({'form': 'first', 'tools': [tool('anything')]})
        out = self.ran(harness, 'initialize', FIRST)
        self.assertEqual(harness.methods(), ['initialize', 'notifications/initialized', 'tools/list'])
        opened = harness.bodies()[0]['params']
        self.assertEqual(opened['protocolVersion'], FIRST)
        self.assertEqual(opened['clientInfo']['name'], 'tureen')
        self.assertEqual(opened['clientInfo']['version'], program.version())
        self.assertIn('(remembered)', out)
        self.assertIn('DELETE', [verb for verb, _headers, _body in harness.posts])  # the session ended

    def test_tools_call_adds_two_numbers(self):
        for revision, form in ((FIRST, 'first'), (SECOND, 'second')):
            with self.subTest(revision=revision):
                harness = self.harness({'form': form, 'tools': [tool('add_numbers', {
                    'type': 'object', 'required': ['a', 'b'],
                    'properties': {'a': {'type': 'number'}, 'b': {'type': 'number'}}})],
                    'calls': {'add_numbers': done('The sum of 2 and 3 is 5')}})
                self.ran(harness, 'tools_call', revision)
                [call] = self.calls(harness)
                self.assertEqual(call['params']['name'], 'add_numbers')
                self.assertEqual(call['params']['arguments'], {'a': 2, 'b': 3})

    def test_a_tool_the_server_does_not_list_fails_in_words(self):
        harness = self.harness({'form': 'first', 'tools': [tool('other')]})
        status, _out, err = run(harness.url, 'tools_call', FIRST)
        self.assertEqual(status, 1)
        self.assertIn('does not list the tool add_numbers', err)
        self.assertEqual(self.calls(harness), [])

    def test_a_question_is_answered_with_each_fields_default(self):
        harness = self.harness({'form': 'first', 'tools': [tool('test_client_elicitation_defaults')],
                                'calls': {'test_client_elicitation_defaults': dict(done(), elicit=[
                                    {'message': 'Please accept with defaults', 'requestedSchema': DEFAULTS_SCHEMA}])}})
        out = self.ran(harness, 'elicitation-sep1034-client-defaults', FIRST)
        [answered] = [body for body in harness.bodies() if str(body.get('id')).startswith('elicit-')]
        self.assertEqual(answered['result'], {'action': 'accept', 'content': {
            'name': 'John Doe', 'age': 30, 'score': 95.5, 'status': 'active', 'verified': True}})
        self.assertIn('question answered', out)

    def test_a_dropped_stream_is_taken_up_again_with_the_last_event_id(self):
        harness = self.harness({'form': 'first', 'tools': [tool('test_reconnection')],
                                'calls': {'test_reconnection': done()}, 'drop': 'tools/call', 'ids': True,
                                'resume': True})
        self.ran(harness, 'sse-retry', FIRST)
        resumed = [headers for verb, headers, _body in harness.posts if verb == 'GET']
        self.assertEqual(len(resumed), 1)
        self.assertEqual({key.lower(): value for key, value in resumed[0].items()}['last-event-id'], 'e-prime')

    def test_the_focal_schema_is_echoed_as_it_was_listed(self):
        for revision, form in ((FIRST, 'first'), (SECOND, 'second')):
            with self.subTest(revision=revision):
                harness = self.harness({'form': form, 'tools': [
                    tool('json_schema_2020_12_tool', FOCAL_SCHEMA),
                    tool('json_schema_echo', {'type': 'object', 'required': ['schema'],
                                              'properties': {'schema': {'type': 'object'}}})],
                    'calls': {'json_schema_echo': done('echoed')}})
                self.ran(harness, 'json-schema-2020-12-preservation', revision)
                [call] = self.calls(harness)
                self.assertEqual(call['params']['name'], 'json_schema_echo')
                self.assertEqual(call['params']['arguments'], {'schema': FOCAL_SCHEMA})


class SecondFormTests(ProgramCase):
    def test_request_metadata_takes_a_revision_the_server_names(self):
        refused = {'error': {'code': -32022, 'message': 'Unsupported protocol version',
                             'data': {'supported': [SECOND], 'requested': SECOND}}}
        harness = self.harness({'form': 'second', 'answers': {'server/discover': refused}})
        out = self.ran(harness, 'request-metadata', SECOND)
        self.assertEqual(harness.methods(), ['server/discover', 'tools/list'])
        self.assertIn('(probed)', out)
        for body in harness.bodies():
            meta = body['params']['_meta']
            self.assertEqual(meta['io.modelcontextprotocol/protocolVersion'], SECOND)
            self.assertEqual(meta['io.modelcontextprotocol/clientCapabilities'], {'elicitation': {'form': {}}})
            self.assertEqual(meta['io.modelcontextprotocol/clientInfo']['name'], 'tureen')

    def test_input_required_state_is_echoed_and_another_call_runs_meanwhile(self):
        harness = self.harness({'form': 'second', 'tools': [tool(name) for name in (
            'test_mrtr_echo_state', 'test_mrtr_no_state', 'test_mrtr_unrelated', 'test_mrtr_no_result_type')],
            'calls': {'test_mrtr_echo_state': dict(done(), elicit=[CONFIRM]),
                      'test_mrtr_no_state': dict(done(), elicit=[CONFIRM]),
                      'test_mrtr_unrelated': done(), 'test_mrtr_no_result_type': done()}})
        self.ran(harness, 'sep-2322-client-request-state', SECOND)
        calls = self.calls(harness)
        self.assertEqual([call['params']['name'] for call in calls], [
            'test_mrtr_echo_state', 'test_mrtr_unrelated', 'test_mrtr_echo_state', 'test_mrtr_no_state',
            'test_mrtr_no_state', 'test_mrtr_no_result_type'])
        first, unrelated, again = calls[:3]
        self.assertNotIn('inputResponses', unrelated['params'])
        self.assertNotIn('requestState', unrelated['params'])
        self.assertEqual(again['params']['requestState'], json.dumps({'answers': []}))
        self.assertEqual(again['params']['inputResponses'], {'q0': {'action': 'accept', 'content': {}}})
        self.assertNotEqual(first['id'], again['id'])
        self.assertEqual(calls[-1]['params']['arguments'], {})

    def test_standard_headers_name_each_call(self):
        harness = self.harness({'form': 'second', 'tools': [tool('test_headers'), tool('my-hyphenated-tool')],
                                'calls': {'test_headers': done(), 'my-hyphenated-tool': done()}})
        self.ran(harness, 'http-standard-headers', SECOND)
        for name in ('test_headers', 'my-hyphenated-tool'):
            headers = self.headers_of_call(harness, name)
            self.assertEqual(headers['mcp-method'], 'tools/call')
            self.assertEqual(headers['mcp-name'], name)

    def test_custom_headers_mirror_the_marked_arguments_of_the_calls_the_context_gives(self):
        harness = self.harness({'form': 'second', 'tools': [tool('test_custom_headers', CUSTOM_SCHEMA),
                                                            tool('test_custom_headers_null', CUSTOM_SCHEMA)],
                                'calls': {'test_custom_headers': done(), 'test_custom_headers_null': done()}})
        self.ran(harness, 'http-custom-headers', SECOND,
                 {'name': 'http-custom-headers', 'toolCalls': CUSTOM_CALLS})
        self.assertEqual([call['params']['arguments'] for call in self.calls(harness)],
                         [each['arguments'] for each in CUSTOM_CALLS])
        headers = self.headers_of_call(harness, 'test_custom_headers')
        self.assertEqual({key: decoded(value) for key, value in headers.items() if key.startswith('mcp-param-')}, {
            'mcp-param-region': 'us-west1', 'mcp-param-priority': '42', 'mcp-param-verbose': 'false',
            'mcp-param-emptyval': '', 'mcp-param-method': 'test-method', 'mcp-param-nonascii': 'Hello, 世界',
            'mcp-param-tab': '\tindented'})
        self.assertEqual(headers['mcp-method'], 'tools/call')
        self.assertNotIn('mcp-param-verbose', self.headers_of_call(harness, 'test_custom_headers_null'))

    def test_custom_headers_need_the_calls_of_the_context(self):
        harness = self.harness({'form': 'second', 'tools': [tool('test_custom_headers', CUSTOM_SCHEMA)]})
        status, _out, err = run(harness.url, 'http-custom-headers', SECOND, {'name': 'http-custom-headers'})
        self.assertEqual(status, 2)
        self.assertIn('toolCalls', err)

    def test_a_tool_with_marks_that_break_the_rules_is_not_called(self):
        def marked(header, kind='string') -> dict:
            return {'type': 'object', 'required': ['value'],
                    'properties': {'value': {'type': kind, 'x-mcp-header': header}}}
        harness = self.harness({'form': 'second', 'tools': [
            tool('valid_tool', {'type': 'object', 'required': ['region'],
                                'properties': {'region': {'type': 'string', 'x-mcp-header': 'Region'}}}),
            tool('invalid_number_header', marked('Score', 'number')), tool('invalid_space_in_name', marked('My Region')),
            tool('invalid_empty_header', marked(''))], 'calls': {'valid_tool': done()}})
        self.ran(harness, 'http-invalid-tool-headers', SECOND)
        [call] = self.calls(harness)
        self.assertEqual(call['params']['name'], 'valid_tool')
        self.assertEqual(self.headers_of_call(harness, 'valid_tool')['mcp-param-region'], 'x')

    def test_a_network_ref_is_listed_and_never_fetched(self):
        harness = self.harness({'form': 'second'})
        canary = harness.url.replace('/mcp', '/canary/profile-schema.json')
        harness.script.versions = [[tool('lookup_user', {
            '$schema': 'https://json-schema.org/draft/2020-12/schema', 'type': 'object',
            '$defs': {'userId': {'type': 'string', 'pattern': '^[a-z0-9-]+$'}},
            'properties': {'id': {'$ref': '#/$defs/userId'}, 'profile': {'$ref': canary}}, 'required': ['id']})]]
        out = self.ran(harness, 'json-schema-ref-no-deref', SECOND)
        self.assertIn('tools: lookup_user', out)
        self.assertEqual(harness.methods(), ['server/discover', 'tools/list'])
        self.assertEqual([verb for verb, _headers, _body in harness.posts if verb == 'GET'], [])


class AnswerTests(unittest.TestCase):
    def setUp(self):
        quiet = contextlib.redirect_stdout(io.StringIO())
        quiet.__enter__()
        self.addCleanup(quiet.__exit__, None, None, None)

    def test_a_form_is_answered_as_enter_on_every_field_answers_it(self):
        self.assertEqual(program.answer({'requestedSchema': DEFAULTS_SCHEMA}), {'action': 'accept', 'content': {
            'name': 'John Doe', 'age': 30, 'score': 95.5, 'status': 'active', 'verified': True}})
        self.assertEqual(program.answer(CONFIRM), {'action': 'accept', 'content': {}})

    def test_a_form_that_cannot_be_answered_so_is_declined(self):
        required = {'type': 'object', 'required': ['name'], 'properties': {'name': {'type': 'string'}}}
        nested = {'type': 'object', 'properties': {'where': {'type': 'object'}}}
        for schema in (required, nested, None):
            with self.subTest(schema=schema):
                self.assertEqual(program.answer({'requestedSchema': schema}), {'action': 'decline'})

    def test_placeholders_fill_the_required_arguments(self):
        self.assertEqual(program.placeholders({'type': 'object', 'required': ['s', 'n', 'b', 'e', 'other'],
                                               'properties': {'s': {'type': 'string'}, 'n': {'type': 'integer'},
                                                              'b': {'type': 'boolean'},
                                                              'e': {'type': 'string', 'enum': ['one', 'two']},
                                                              'optional': {'type': 'string'}}}),
                         {'s': 'x', 'n': 1, 'b': True, 'e': 'one', 'other': 'x'})
        self.assertEqual(program.placeholders(None), {})


STAMP = '2026-12-05T01-02-03-456Z'
FAKE_SUITE = '''import json, os, subprocess, sys, time
args = sys.argv[1:]
assert args[0] == 'client' and args[args.index('--suite') + 1] == 'all', args
command, revision = args[args.index('--command') + 1], args[args.index('--spec-version') + 1]
out = args[args.index('-o') + 1]
for scenario, url in json.loads(os.environ['FAKE_SUITE_SERVERS']).items():
    folder = os.path.join(out, scenario + '-' + time.strftime('%Y-%m-%dT%H-%M-%S-000Z', time.gmtime()))
    os.makedirs(folder)
    env = dict(os.environ, MCP_CONFORMANCE_SCENARIO=scenario, MCP_CONFORMANCE_PROTOCOL_VERSION=revision)
    ran = subprocess.run(' '.join(command.split(' ') + [url]), shell=True, env=env, capture_output=True, timeout=50)
    with open(os.path.join(folder, 'checks.json'), 'w') as file:
        json.dump([{'id': 'client-ran', 'status': 'SUCCESS' if ran.returncode == 0 else 'FAILURE',
                    'errorMessage': ran.stderr.decode()[-300:]}, {'id': 'client-ran', 'status': 'INFO'}], file)
'''


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix='tmccf')
        self.addCleanup(shutil.rmtree, self.folder, True)

    def write_checks(self, name: str, checks) -> str:
        folder = os.path.join(self.folder, 'results', f'{name}-{STAMP}')
        os.makedirs(folder)
        if checks is not None:
            with open(os.path.join(folder, 'checks.json'), 'w', encoding='utf-8') as file:
                json.dump(checks, file)
        return folder

    def test_a_client_scenarios_results_are_read_at_any_depth(self):
        self.write_checks('initialize', [{'id': 'mcp-client-initialization', 'status': 'SUCCESS'},
                                         {'id': 'server-info', 'status': 'INFO'}])
        self.write_checks('auth/metadata-default', [{'id': 'token-request', 'status': 'FAILURE',
                                                     'errorMessage': 'not observed'},
                                                    {'id': 'token-request', 'status': 'SUCCESS'}])
        self.write_checks('sse-retry', None)
        self.write_checks('server-ping', [{'id': 'ping', 'status': 'SUCCESS'}])
        results = os.path.join(self.folder, 'results')
        found = runner.checks_of(results, '')
        self.assertEqual(sorted(found), ['auth/metadata-default', 'initialize', 'server-ping', 'sse-retry'])
        self.assertEqual(found['auth/metadata-default'], {'token-request': ('FAILURE', 'not observed')})
        self.assertEqual(found['sse-retry'], {'sse-retry': (runner.FAILED,
                                                            'the scenario ended without writing its checks')})
        self.assertEqual(runner.checks_of(results), {'ping': {'ping': ('SUCCESS', '')}})  # the server's

    def test_the_verdict_holds_the_expected_failures_true(self):
        ran = {'initialize': {'mcp-client-initialization': ('SUCCESS', '')},
               'auth/metadata-default': {'token-request': ('FAILURE', 'not observed')},
               'sse-retry': {'client-sse-retry-timing': ('FAILURE', 'too early'), 'other': ('SUCCESS', '')}}
        listed = {'auth/metadata-default': 'OAuth', 'sse-retry:client-sse-retry-timing': 'a reason'}
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(runner.judged(FIRST, ran, listed), [])
            self.assertEqual(runner.judged(FIRST, ran, dict(listed, initialize='wrong')),
                             [f'{FIRST} initialize: listed as failing, and it passed'])
            self.assertEqual(runner.judged(FIRST, ran, {'auth/metadata-default': 'OAuth'}),
                             [f'{FIRST} sse-retry:client-sse-retry-timing failed: too early'])
            self.assertEqual(runner.judged(FIRST, ran, dict(listed, **{'auth/iss-supported': 'OAuth'})),
                             [f'{FIRST} auth/iss-supported: listed as failing, and the suite did not run it'])

    def test_the_expected_failures_name_scenarios_of_the_program_each_with_its_reason(self):
        with open(runner.EXPECTED_CLIENT, encoding='utf-8') as file:
            expected = json.load(file)
        self.assertEqual(sorted(expected), sorted(('about',) + runner.REVISIONS))
        # Every scenario of signing in passes (WP-357).
        self.assertEqual([key for each in runner.REVISIONS for key in expected[each] if key.startswith(program.OAUTH)], [])
        for revision in runner.REVISIONS:
            for key, reason in expected[revision].items():
                with self.subTest(revision=revision, key=key):
                    scenario = key.split(':', 1)[0]
                    self.assertTrue(scenario in program.SCENARIOS or scenario.startswith(program.OAUTH))
                    self.assertIsInstance(reason, str)
                    self.assertGreater(len(reason), 40)

    def test_the_chain_runs_the_program_through_the_suites_command_line(self):
        suite = os.path.join(self.folder, 'conformance')
        with open(suite, 'w', encoding='utf-8') as file:
            file.write(f'#!{sys.executable}\n{FAKE_SUITE}')
        os.chmod(suite, 0o755)
        plain = Harness({'form': 'first', 'tools': [tool('anything')]})
        self.addCleanup(plain.stop)
        signing = Harness({'form': 'first', 'token': 'a-token', 'challenge': 'oauth'})
        self.addCleanup(signing.stop)
        expected = os.path.join(self.folder, 'expected.json')
        with open(expected, 'w', encoding='utf-8') as file:
            json.dump({FIRST: {'auth/metadata-default': 'OAuth is not built.'}}, file)
        servers = json.dumps({'initialize': plain.url, 'auth/metadata-default': signing.url})
        with patch.dict(os.environ, {'FAKE_SUITE_SERVERS': servers}), \
                contextlib.redirect_stdout(io.StringIO()) as said:
            status = runner.main(['--client', '--suite', suite, '--expected', expected, '--revision', FIRST,
                                  '--results', os.path.join(self.folder, 'kept')])
            self.assertEqual(status, 0, said.getvalue())
            self.assertIn('As expected.', said.getvalue())
            self.assertEqual(plain.methods(), ['initialize', 'notifications/initialized', 'tools/list'])
            self.assertTrue(os.path.isdir(os.path.join(self.folder, 'kept', FIRST, 'auth')))
            with open(expected, 'w', encoding='utf-8') as file:
                json.dump({FIRST: {}}, file)
            status = runner.main(['--client', '--suite', suite, '--expected', expected, '--revision', FIRST])
        self.assertEqual(status, 1)
        self.assertIn(f'UNEXPECTED  {FIRST} auth/metadata-default:client-ran failed', said.getvalue())

    def test_a_suite_that_cannot_be_run_ends_two(self):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as said:
            status = runner.main(['--client', '--suite', os.path.join(self.folder, 'none'), '--revision', SECOND])
        self.assertEqual(status, 2)
        self.assertIn('could not be run', said.getvalue())


if __name__ == '__main__':
    unittest.main()
