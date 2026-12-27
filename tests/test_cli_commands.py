"""`tureen search`, `tureen models` and `tureen hosts`, and the model options every command that asks a model shares
(`cli.model_options`), in words and in JSON, against `daemon_child.py --app`: hosts the test adds through a window's
calls, told apart by their addresses (one that is down, one whose model's name is hostile), a collection over a
patched embedding (`test/collection`), the allowed models set by `test/allowed`, and a keyring said to be locked or
absent (`--keyring`); no host, model or keyring is reached. The model options are run as WP-86's commands will run
them, through `generate_text`, whose chat is the fixture's.

Most tests call `cli.main(argv)` in this process with its output caught, against a daemon the command's own attach
starts in the test's folders. Every folder a daemon or a command finds by itself is the module's own, temporary;
every process a test starts is ended by its exact process id at a deadline."""
import io
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path

from src.cli import approver, hosts, main as cli, model_options, search, statuses
from src.cli import options as run_options
from src.cli.output import MARK, Output, width_of
from src.cli.service import Failed, Service
from src.engine import events as ev
from src.engine import records as rec
from src.engine.client import attached
from src.engine.schema import validate_event
from test_cli import Terminal
from test_cli import run as run_main
from test_daemon import cmdline, ours, signal_exactly

ROOT = Path(__file__).resolve().parents[1]
CHILD = ROOT / 'tests' / 'daemon_child.py'
VERSION = '0.0-test'
WAIT = 30.0
FOLDERS = ('XDG_RUNTIME_DIR', 'XDG_DATA_HOME', 'XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'HOME')
BASES: list = []
saved: dict = {}
LOCAL = 'http://127.0.0.1:11434'
DOWN = 'http://down.test:11434'
HOSTILE = 'http://hostile.test:11434'
HOSTILE_NAME = 'Evil\x1b[31m\nInjected\tname'
# What `daemon_child` lists on a host whose address holds `hostile`.
HOSTILE_MODEL = 'evil\x1b[2J\nforged\tmodel'
# The embedding host of `daemon_child` (`EMBED_HOST`), which lists `embed:latest`.
EMBED_HOST = 'http://embed:11434'


def setUpModule():
    base = tempfile.mkdtemp(prefix='tcc')
    BASES.append(base)
    for name in FOLDERS + ('FLATPAK_ID',):
        saved[name] = os.environ.get(name)
    os.environ.pop('FLATPAK_ID', None)
    for name in FOLDERS:
        folder = os.path.join(base, name.lower())
        os.makedirs(folder, 0o700)
        os.environ[name] = folder


def tearDownModule():
    end = time.monotonic() + WAIT
    while any(ours(base) for base in BASES) and time.monotonic() < end:
        time.sleep(0.1)
    left = [(pid, cmdline(pid)) for base in BASES for pid in ours(base)]
    for pid, _line in left:
        signal_exactly(pid, BASES[0])
    for name, value in saved.items():
        if value is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = value
    for base in BASES:
        shutil.rmtree(base, True)
    BASES.clear()  # another test file runs these two as its own: its base is then the first again
    if left:
        raise AssertionError(f'Processes were left: {left}')


def events_of(out: str) -> list:
    """`--json`'s lines, each an AG-UI event that passes its schema."""
    found = [json.loads(line) for line in out.splitlines()]
    for event in found:
        validate_event(event)
    return found


class Case(unittest.TestCase):
    """A test's own folders, a daemon of the application's kinds started there by the first command or client, and
    every process that names the folders ended by the end of the test."""
    EXTRA: tuple = ()

    def setUp(self):
        self.base = tempfile.mkdtemp(dir=BASES[0])
        self.runtime = os.path.join(self.base, 'r')
        self.data = os.path.join(self.base, 'd')
        self.addCleanup(self.end_processes)
        # A new store has a default host, `localhost`: each test adds the hosts it needs.
        client = self.client()
        for host in client.list_hosts()['hosts']:
            client.delete_host({'id': host['id']})

    def end_processes(self):
        end = time.monotonic() + WAIT
        while ours(self.base) and time.monotonic() < end:
            time.sleep(0.1)
        left = ours(self.base)
        for pid in left:
            signal_exactly(pid, self.base)
        self.assertEqual(left, [], 'processes were left')

    def command(self):
        return [sys.executable, str(CHILD), '--app', *self.EXTRA, '--grace', '2']

    def options(self):
        return {'runtime': self.runtime, 'data': self.data, 'command': self.command()}

    def client(self, kind='window'):
        """The test's own client of `kind`, made once (it keeps the daemon serving until the test ends)."""
        made = self.__dict__.setdefault('clients', {}).get(kind)
        if made is None or made.stopped:
            made = self.clients[kind] = attached(VERSION, self.runtime, self.data, self.command(), kind=kind)
            self.addCleanup(made.close)
        return made

    def tureen(self, *argv, out=None):
        """`tureen ARGV` in this process: (status, standard output, standard error)."""
        return run_main(list(argv), out, **self.options())

    def add_host(self, name, url=LOCAL, **named) -> dict:
        return self.client().add_host({'name': name, 'url': url, 'provider': 'ollama', **named})


class ModelOptionTests(Case):
    """The model options as a command that asks a model uses them: a `generate_text` run with their arguments."""

    def ask(self, *argv):
        """`generate_text` with the model the options choose: (status, standard output, standard error); the
        output is the result's host and model."""
        made = cli.Parser(prog='tureen-test')
        model_options.add(made)
        run_options.add(made)
        arguments = made.parse_args(list(argv))
        out, err = io.StringIO(), io.StringIO()
        output = Output(out, err)
        service = Service(VERSION, output, self.options())
        Path(self.data).mkdir(parents=True, exist_ok=True)
        Path(self.data, 'open').touch()  # the fixture's chat answers at once
        try:
            chosen = model_options.read(arguments, service)
            if chosen is None:
                status = statuses.USAGE
            else:
                record = rec.request_record('tool', name='generate_text',
                                            arguments={'prompt': 'Hello', **chosen.arguments()})
                status = approver.run(service, record, [rec.text_part('generate_text')],
                                      run_options.read(arguments, output),
                                      answer=lambda result: f'{result.get("host")} {result.get("model")}')
        except Failed as failed:
            status = failed.status
        finally:
            service.close()
        return status, out.getvalue(), err.getvalue()

    def test_a_host_by_its_short_name_by_its_name_and_by_its_id(self):
        self.add_host('Other')
        host = self.add_host('Work Station', shortName='ws')
        for named in ('ws', 'work station', host['id']):
            with self.subTest(named=named):
                self.assertEqual(self.ask('--host', named, '--model', 'test'), (0, f'{host["id"]} test\n', ''))

    def test_an_unknown_host_is_the_tools_error(self):
        self.add_host('Local')
        status, out, err = self.ask('--host', 'nowhere', '--model', 'test')
        self.assertEqual((status, out), (statuses.FAILED, ''))
        self.assertIn('There is no host named nowhere.', err)

    def test_a_role_with_no_binding_is_the_tools_error(self):
        self.add_host('Local')
        status, out, err = self.ask('--role', 'writer')
        self.assertEqual((status, out), (statuses.FAILED, ''))
        self.assertIn('The role writer is not bound to a model this run may use.', err)

    def test_no_default_model_says_how_to_name_one_and_starts_nothing(self):
        status, out, err = self.ask()
        self.assertEqual((status, out), (statuses.USAGE, ''))
        self.assertIn('There is no default model. Name one with --host and --model, or a role with --role', err)
        status, out, err = self.ask('--model', 'test')
        self.assertEqual((status, out), (statuses.USAGE, ''))
        self.assertIn('There is no default host for --model alone.', err)
        host = self.add_host('Local', isDefault=True)
        self.assertTrue(host['isDefault'])
        status, out, err = self.ask()
        self.assertEqual((status, out), (statuses.USAGE, ''))
        self.assertIn('There is no default model.', err)
        self.assertEqual(self.client().list_tasks({})['tasks'], [])
        # With the setting, the default model on the default host; --model alone is that host.
        self.client().set_setting({'key': 'default_model', 'value': 'test'})
        self.assertEqual(self.ask(), (0, f'{host["id"]} test\n', ''))
        self.assertEqual(self.ask('--model', 'test'), (0, f'{host["id"]} test\n', ''))

    def test_options_that_do_not_go_together_are_bad_arguments(self):
        for argv, words in ((('--role', 'writer', '--host', 'a', '--model', 'b'), '--role cannot be given with'),
                            (('--host', 'a'), '--host needs --model')):
            with self.subTest(argv=argv):
                status, out, err = self.ask(*argv)
                self.assertEqual((status, out), (statuses.USAGE, ''))
                self.assertIn(words, err)

    def test_the_arguments_a_tool_takes(self):
        self.assertEqual(model_options.Chosen(role='judge').arguments(), {'role': 'judge'})
        self.assertEqual(model_options.Chosen('ws', 'test').arguments(), {'model': {'host': 'ws', 'name': 'test'}})


class SearchTests(Case):
    def setUp(self):
        super().setUp()
        self.client().connection.call('test/collection', {'name': 'Notes'}, WAIT)

    def test_passages_are_printed_with_their_sources(self):
        status, out, err = self.tureen('search', 'Notes', 'Alpha?')
        self.assertEqual((status, err), (statuses.OK, ''))
        self.assertEqual(out, '[1] Reference · page 1\n  Alpha reference.\n\n[2] Reference · page 1\n'
                              '  Beta reference.\n')
        status, out, err = self.tureen('search', 'notes', 'Alpha?', '--count', '1')
        self.assertEqual((status, out.count('[')), (statuses.OK, 1))

    def test_json_is_the_runs_events(self):
        status, out, err = self.tureen('search', 'Notes', 'Alpha?', '--json')
        self.assertEqual(status, statuses.OK)
        self.assertRegex(err, r'^tureen: run [0-9a-f-]+\n$')
        found = events_of(out)
        self.assertEqual((found[0]['type'], found[-1]['type']), (ev.RUN_STARTED, ev.RUN_FINISHED))
        result = found[-1]['result']
        self.assertEqual(result['tool'], 'search_collection')
        self.assertEqual([hit['text'] for hit in result['structured']['hits']],
                         ['Alpha reference.', '\n\nBeta reference.'])

    def test_an_unknown_collection_is_the_tools_error(self):
        status, out, err = self.tureen('search', 'Nope', 'x')
        self.assertEqual((status, out), (statuses.FAILED, ''))
        self.assertIn('There is no collection named Nope.', err)

    def test_arguments_the_tool_does_not_take_are_bad_arguments(self):
        status, out, err = self.tureen('search', 'Notes', 'x', '--count', '99')
        self.assertEqual((status, out), (statuses.USAGE, ''))
        self.assertTrue(err)


class SearchWordsTests(unittest.TestCase):
    def test_a_source_is_one_clean_line(self):
        line = search.source(3, {'title': 'Bad\x1b[2J\ntitle‮', 'pages': [2, 5], 'media': {'type': 'image'}})
        self.assertEqual(line, f'[3] Bad{MARK}[2J title{MARK} · pages 2, 5 · an image’s caption')

    def test_a_passages_lines_are_indented_whatever_breaks_them(self):
        text = search.passages({'structured': {'hits': [
            {'title': 'T', 'text': 'one\rtwo [9] forged\nthree', 'pages': [],
             'web_source': {'final_url': 'https://example.test/\x1b'}}]}}, Output(io.StringIO(), io.StringIO()))
        self.assertEqual(text, f'[1] T\n  https://example.test/{MARK}\n  one\n  two\n  [9] forged\n  three\n')

    def test_nothing_found_is_said_on_standard_error(self):
        err = io.StringIO()
        self.assertEqual(search.passages({'structured': {'hits': []}}, Output(io.StringIO(), err)), '')
        self.assertEqual(err.getvalue(), 'tureen: No passage of the collection was near enough to the query.\n')


class ModelsTests(Case):
    def test_the_allowed_models_grouped_by_host_in_words(self):
        first, second = self.add_host('First'), self.add_host('Second', 'http://127.0.0.2:11434')
        status, out, err = self.tureen('models')
        self.assertEqual((status, err), (statuses.OK, ''))
        self.assertEqual(out.splitlines(), ['First\ttest\tNo\t\ttools, JSON', 'Second\ttest\tNo\t\ttools, JSON'])
        # Only what the cli profile allows.
        self.client().connection.call('test/allowed', {'rows': [{'hostId': second['id'], 'model': 'test'}]}, WAIT)
        status, out, err = self.tureen('models')
        self.assertEqual((status, out, err), (statuses.OK, 'Second\ttest\tNo\t\ttools, JSON\n', ''))
        self.client().connection.call('test/allowed', {'rows': []}, WAIT)
        status, out, err = self.tureen('models')
        self.assertEqual((status, out), (statuses.OK, ''))
        self.assertIn('No model of this kind may be used', err)
        self.assertTrue(first['id'])

    def test_a_host_that_does_not_answer_is_said(self):
        self.add_host('Local')
        self.add_host('Down', DOWN)
        status, out, err = self.tureen('models')
        self.assertEqual((status, out), (statuses.OK, 'Local\ttest\tNo\t\ttools, JSON\n'))
        self.assertEqual(err, 'tureen: These hosts did not answer: Down\n')

    def test_kind_is_the_tools_and_json_is_the_runs_events(self):
        self.add_host('Local')
        status, out, err = self.tureen('models', '--kind', 'image', '--json')
        self.assertEqual(status, statuses.OK)
        found = events_of(out)
        self.assertEqual(found[-1]['type'], ev.RUN_FINISHED)
        self.assertEqual(found[-1]['result']['structured'], {'kind': 'image', 'count': 0, 'listed': 0, 'hosts': []})
        status, out, err = self.tureen('models', '--kind', 'image')
        self.assertEqual((status, out), (statuses.OK, ''))
        self.assertIn('No model of this kind may be used', err)

    def test_host_query_and_limit_are_the_tool_s_arguments(self):
        self.add_host('First')
        second = self.add_host('Second', 'http://127.0.0.2:11434', shortName='sec')
        for argv, printed in ((('--host', 'sec'), 'Second\ttest\tNo\t\ttools, JSON\n'),
                              (('--host', second['id'], '--query', 'TE'), 'Second\ttest\tNo\t\ttools, JSON\n'),
                              (('--query', 'nothing'), '')):
            with self.subTest(argv=argv):
                status, out, err = self.tureen('models', *argv)
                self.assertEqual((status, out), (statuses.OK, printed), err)
        status, out, err = self.tureen('models', '--limit', '1')
        self.assertEqual((status, out), (statuses.OK, 'First\ttest\tNo\t\ttools, JSON\n'))
        self.assertEqual(err, 'tureen: 1 of 2 models are listed. To list a part, give --host or --query; --limit lists '
                              'the first of them.\n')
        status, out, err = self.tureen('models', '--host', 'First', '--query', 'test', '--limit', '1', '--json')
        self.assertEqual(status, statuses.OK)
        found = events_of(out)
        arguments = [event for event in found if event['type'] == ev.TOOL_CALL_ARGS]
        self.assertEqual([json.loads(event['delta']) for event in arguments],
                         [{'kind': 'chat', 'host': 'First', 'query': 'test', 'limit': 1}])
        self.assertEqual(found[-1]['result']['structured']['listed'], 1)
        status, out, err = self.tureen('models', '--host', 'Nowhere')
        self.assertNotEqual(status, statuses.OK)
        self.assertIn('There is no host named Nowhere.', err)

    def test_a_list_too_long_prints_each_host_s_count_and_how_to_narrow_it(self):
        self.add_host('Local')
        self.add_host('Many', 'http://many.test:11434')
        status, out, err = self.tureen('models')
        self.assertEqual((status, out), (statuses.OK, ''))
        self.assertEqual(err, 'Local\t1\nMany\t300\ntureen: 0 of 301 models are listed. To list a part, give --host '
                              'or --query; --limit lists the first of them.\n')
        status, out, err = self.tureen('models', '--host', 'Many', '--limit', '3')
        self.assertEqual((status, out.splitlines()), (statuses.OK, [f'Many\tmany-00{number}\tNo\t\ttools, JSON'
                                                                    for number in range(3)]))
        self.assertEqual(err, 'tureen: 3 of 300 models are listed. To list a part, give --host or --query; --limit '
                              'lists the first of them.\n')
        status, out, err = self.tureen('models', '--query', 'many-29')
        self.assertEqual((status, len(out.splitlines()), err), (statuses.OK, 10, ''))

    def test_a_limit_out_of_range_and_the_tool_s_options_with_embedding_are_bad_arguments(self):
        self.add_host('Local')
        from src.cli import models
        from src.tools import tureen as tools
        self.assertEqual(models.LIMIT_MOST, tools.LIMIT_MOST)  # the command's bound is the tool's
        for given in ('0', '501'):
            with self.subTest(given=given):
                status, out, err = self.tureen('models', '--limit', given)
                self.assertEqual((status, out, err), (statuses.USAGE, '', 'tureen: --limit is a number from 1 to '
                                                                          '500.\n'))
        for given in (['--query', 'x'], ['--host', 'Local'], ['--limit', '3']):
            with self.subTest(given=given):
                status, out, err = self.tureen('models', '--kind', 'embedding', *given)
                self.assertEqual((status, out), (statuses.USAGE, ''))
                self.assertEqual(err, f'tureen: {given[0]} does not apply to --kind embedding, which starts no run.\n')

    def test_hostile_names_forge_no_line_and_work_no_terminal(self):
        self.add_host(HOSTILE_NAME, HOSTILE)
        self.add_host('Plain')
        status, out, err = self.tureen('models')
        self.assertEqual((status, err), (statuses.OK, ''))
        self.assertEqual(len(out.splitlines()), 2)
        self.assertNotIn('\x1b', out)
        for columns in (100, 30):
            with self.subTest(columns=columns):
                os.environ['COLUMNS'] = str(columns)
                try:
                    status, out, err = self.tureen('models', out=Terminal())
                finally:
                    os.environ.pop('COLUMNS', None)
                self.assertEqual(status, statuses.OK)
                self.assertNotIn('\x1b', out)
                for line in out.splitlines():
                    self.assertLessEqual(width_of(line), columns)
                    self.assertFalse(line.startswith('forged'), out)
                    self.assertFalse(line.startswith('Injected'), out)


class HostsTests(Case):
    def test_the_hosts_in_words_and_as_the_calls_result(self):
        self.add_host('Local', isDefault=True)
        self.add_host('Work Station', 'http://user:secret@127.0.0.2:11434', shortName='ws', paid=True)
        status, out, err = self.tureen('hosts', 'list')
        self.assertEqual((status, err), (statuses.OK, ''))
        self.assertEqual(out.splitlines(), ['Local\tlocal\tOllama Server\tYes\tNo\tNo\thttp://127.0.0.1:11434',
                                            'Work Station\tws\tOllama Server\tNo\tYes\tNo\thttp://127.0.0.2:11434'])
        self.assertNotIn('secret', out)
        status, out, err = self.tureen('hosts', 'list', '--json')
        self.assertEqual((status, err), (statuses.OK, ''))
        self.assertEqual(len(out.splitlines()), 1)
        self.assertEqual(json.loads(out), self.client('command').list_hosts())

    def test_no_host_is_said(self):
        status, out, err = self.tureen('hosts', 'list')
        self.assertEqual((status, out), (statuses.OK, ''))
        self.assertEqual(err, 'tureen: No host is set up. Add one in Tureen’s window.\n')

    def test_hosts_are_tested_and_the_status_says_whether_each_answered(self):
        local = self.add_host('Local')
        down = self.add_host('Down', DOWN, shortName='dn')
        status, out, err = self.tureen('hosts', 'test')
        self.assertEqual((status, err), (statuses.FAILED, ''))
        self.assertEqual(out.splitlines(), ['Local\tYes\tConnected Ollama Version: 0.0',
                                            'Down\tNo\tThe host is down.'])
        self.assertEqual(self.tureen('hosts', 'test', 'local')[:2], (statuses.OK, 'Local\tYes\tConnected Ollama '
                                                                                  'Version: 0.0\n'))
        status, out, err = self.tureen('hosts', 'test', 'dn', '--json')
        self.assertEqual((status, err), (statuses.FAILED, ''))
        self.assertEqual(json.loads(out), {'results': [{'id': down['id'], 'name': 'Down', 'ok': False,
                                                        'error': 'The host is down.'}]})
        status, out, err = self.tureen('hosts', 'test', local['id'], '--json')
        self.assertEqual(json.loads(out)['results'][0]['ok'], True)

    def test_an_unknown_or_ambiguous_name_is_bad_arguments(self):
        self.add_host('Twin')
        self.add_host('twin', 'http://127.0.0.2:11434', shortName='twin-b')
        status, out, err = self.tureen('hosts', 'test', 'nowhere')
        self.assertEqual((status, out), (statuses.USAGE, ''))
        self.assertEqual(err, 'tureen: There is no host “nowhere”. Run tureen hosts list for the hosts there are.\n')
        status, out, err = self.tureen('hosts', 'test', 'TWIN')
        self.assertEqual((status, out), (statuses.USAGE, ''))
        self.assertIn('More than one host is named “TWIN”.', err)
        self.assertIn('twin-b', err)
        self.assertEqual(self.tureen('hosts', 'test', 'twin-b')[0], statuses.OK)

    def test_a_hostile_name_forges_no_line(self):
        self.add_host(HOSTILE_NAME, HOSTILE)
        status, out, err = self.tureen('hosts', 'list')
        self.assertEqual(status, statuses.OK)
        self.assertEqual(len(out.splitlines()), 1)
        self.assertNotIn('\x1b', out)
        for argv in (('hosts', 'test'), ('hosts', 'list')):
            for columns in (100, 40):
                with self.subTest(argv=argv, columns=columns):
                    os.environ['COLUMNS'] = str(columns)
                    try:
                        status, out, err = self.tureen(*argv, out=Terminal())
                    finally:
                        os.environ.pop('COLUMNS', None)
                    self.assertEqual(status, statuses.OK)
                    self.assertNotIn('\x1b', out)
                    self.assertIn(f'Evil{MARK}[31m Injected name', out)
                    for line in out.splitlines():
                        self.assertLessEqual(width_of(line), columns)
                        self.assertFalse(line.startswith('Injected'), out)

    def test_a_model_s_context_size_is_printed_set_and_removed(self):
        self.add_host('Local')
        self.add_host('Down', DOWN)  # not asked, so it may be off
        for host in ('Local', 'Down'):
            named = ('settings', 'model', '--host', host, '--model', 'test:latest')
            with self.subTest(host=host):
                self.assertEqual(self.tureen(*named), (
                    statuses.OK, 'Context Size (tokens)\tNone given\nEdit Format\tEdit tool\nFallback Models\tNone given\n', ''))
                self.assertEqual(self.tureen(*named, '--context-size', '32768'), (
                    statuses.OK, 'Context Size (tokens)\t32768\nEdit Format\tEdit tool\nFallback Models\tNone given\n', ''))
                status, out, _err = self.tureen(*named, '--json')
                self.assertEqual((status, json.loads(out)), (
                    statuses.OK, {'editFormat': 'tool', 'layer': None, 'contextSize': 32768, 'fallbacks': []}))
                for size in ('512', '100000001', 'large', '-1', '4096.5', ''):
                    status, out, err = self.tureen(*named, f'--context-size={size}')
                    self.assertEqual((status, out, err), (statuses.USAGE, '', (
                        'tureen: The context size must be a whole number of tokens from 1024 to 100000000.\n')))
                self.assertIn('\t32768\n', self.tureen(*named)[1])
                self.assertIn('(tokens)\tNone given\n', self.tureen(*named, '--context-size', 'none')[1])
                # WP-353: fallbacks are a gateway's alone, said in the engine's words.
                status, out, err = self.tureen(*named, '--fallback', 'one', '--fallback', 'two')
                self.assertEqual((status, out), (statuses.USAGE, ''))
                self.assertIn('takes no fallback models.', err)
                self.assertEqual(self.tureen(*named, '--fallback', 'none')[0], statuses.OK)
        status, out, _err = self.tureen('settings', 'model', '--host', 'Nowhere', '--model', 'm')
        self.assertEqual((status, out), (statuses.USAGE, ''))

    def test_a_marked_command_reads_a_model_s_size_and_sets_none(self):
        self.add_host('Local')
        named = ['settings', 'model', '--host', 'Local', '--model', 'test:latest']
        call = self.client().connection.call
        found = call('test/command', {'version': VERSION, 'argv': [*named, '--context-size', '4096']}, WAIT)
        self.assertEqual((found['status'], found['out']), (statuses.REFUSED, ''))
        self.assertTrue(found['err'])
        found = call('test/command', {'version': VERSION, 'argv': [*named, '--fallback', 'none']}, WAIT)
        self.assertEqual((found['status'], found['out']), (statuses.REFUSED, ''))
        found = call('test/command', {'version': VERSION, 'argv': named}, WAIT)
        self.assertEqual((found['status'], found['out'].splitlines()[0]),
                         (statuses.OK, 'Context Size (tokens)\tNone given'))

    def test_marked_commands_may_read_and_start_no_run(self):
        self.add_host('Local')
        found = self.client().connection.call('test/command', {'version': VERSION, 'argv': ['hosts', 'list']}, WAIT)
        self.assertEqual((found['status'], found['out'].split('\t')[0]), (statuses.OK, 'Local'))
        found = self.client().connection.call('test/command', {'version': VERSION, 'argv': ['models']}, WAIT)
        self.assertEqual((found['status'], found['out']), (statuses.REFUSED, ''))
        self.assertTrue(found['err'])


class KeyringTests(Case):
    EXTRA = ('--keyring', 'locked')

    def test_a_locked_keyring_is_said_with_that_hosts_without_keys_still_work(self):
        self.add_host('Local')
        words = ('tureen: The keyring is locked, so the keys saved in it cannot be read. Hosts that need no key '
                 'still work.\n')
        for argv in (('hosts', 'list'), ('hosts', 'list', '--json'), ('hosts', 'test')):
            with self.subTest(argv=argv):
                status, out, err = self.tureen(*argv)
                self.assertEqual((status, err), (statuses.OK, words))
        self.assertEqual(json.loads(self.tureen('hosts', 'list', '--json')[1])['keyring'], 'locked')


class AbsentKeyringTests(Case):
    EXTRA = ('--keyring', 'absent')

    def test_an_absent_keyring_is_said(self):
        self.add_host('Local')
        status, out, err = self.tureen('hosts', 'list')
        self.assertEqual(status, statuses.OK)
        self.assertEqual(err, 'tureen: No keyring could be reached, so the keys saved in it cannot be read. Hosts '
                              'that need no key still work.\n')


class KeyringWordsTests(unittest.TestCase):
    def test_a_keyring_that_answered_is_not_spoken_of(self):
        self.assertIsNone(hosts.keyring_words('available'))
        self.assertNotEqual(hosts.keyring_words('locked'), hosts.keyring_words('absent'))


if __name__ == '__main__':
    unittest.main()


class EmbeddingModelsTests(Case):
    """`models --kind embedding`: plain calls, `models/list` of each host whose type can embed, no run."""

    def test_in_words_and_as_one_json_object(self):
        host = self.add_host('Embedding host', EMBED_HOST)
        status, out, err = self.tureen('models', '--kind', 'embedding')
        self.assertEqual((status, out, err), (statuses.OK, 'Embedding host\tembed:latest\tNo\n', ''))
        status, out, err = self.tureen('models', '--kind', 'embedding', '--json')
        self.assertEqual((status, err), (statuses.OK, ''))
        self.assertEqual(len(out.splitlines()), 1)
        found = json.loads(out)
        listed = self.client().list_models({'hostId': host['id'], 'kind': 'embedding'})['models']
        self.assertEqual(found, {'hosts': [{'id': host['id'], 'name': 'Embedding host', 'paid': False,
                                            'models': listed}], 'unavailable': []})
        self.assertEqual(self.client().list_tasks({})['tasks'], [])  # no run

    def test_a_host_that_does_not_answer_is_said(self):
        self.add_host('Embedding host', EMBED_HOST)
        self.add_host('Down', DOWN)
        status, out, err = self.tureen('models', '--kind', 'embedding')
        self.assertEqual((status, out), (statuses.OK, 'Embedding host\tembed:latest\tNo\n'))
        self.assertEqual(err, 'tureen: These hosts did not answer: Down\n')
        status, out, _err = self.tureen('models', '--kind', 'embedding', '--json')
        self.assertEqual(json.loads(out)['unavailable'], ['Down'])

    def test_no_embedding_host_is_said_in_words(self):
        status, out, err = self.tureen('models', '--kind', 'embedding')
        self.assertEqual((status, out), (statuses.OK, ''))
        self.assertEqual(err, 'tureen: No host that can embed documents listed an embedding model.\n')
        status, out, err = self.tureen('models', '--kind', 'embedding', '--json')
        self.assertEqual((status, json.loads(out), err), (statuses.OK, {'hosts': [], 'unavailable': []}, ''))

    def test_a_run_option_is_bad_arguments(self):
        self.add_host('Embedding host', EMBED_HOST)
        for given in (['--trace'], ['--no-stream'], ['--yes', 'read'], ['--ask-window'], ['--save'], ['--no-log']):
            with self.subTest(given=given):
                status, out, err = self.tureen('models', '--kind', 'embedding', *given)
                self.assertEqual((status, out), (statuses.USAGE, ''))
                self.assertEqual(err, f'tureen: {given[0]} does not apply to --kind embedding, which starts no '
                                      'run.\n')

    def test_the_name_printed_is_what_collections_create_takes(self):
        self.add_host('Embedding host', EMBED_HOST)
        _status, out, _err = self.tureen('models', '--kind', 'embedding')
        host, model, _paid = out.splitlines()[0].split('\t')
        status, out, err = self.tureen('collections', 'create', 'Notes', '--host', host, '--model', model)
        self.assertEqual((status, err), (statuses.OK, ''), err)
        self.assertTrue(out.strip())
