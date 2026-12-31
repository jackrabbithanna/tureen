"""`tureen history`, `tureen settings` and `tureen rules` (WP-89), in words and in JSON, and every command of step 3
run as a command Tureen's agent started (C38), against `daemon_child.py --app --models --kit`: hosts whose decisions
and images are the fixtures', the kit's tools, the model `test`'s chat scripted by `chat.json` in the data folder,
and rules added as the window's answers add them (`test/rule`). No host, model or keyring is reached.

The commands run in this process (`cli.main`), against a daemon their own attach starts in the test's folders; a
marked command runs as a child of the daemon (`test/command`). Every folder is the module's own, temporary; every
process a test starts is ended by its exact process id at a deadline."""
from gettext import gettext as _
import io
import json
import os
import re
import shutil
import sys
import tempfile
import time
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from src import run_words, settings_file
from src.cli import history, statuses
from src.cli.output import MARK, Output
from src.cli.service import marked_words
from src.engine import records as rec
from src.settings_registry import KEEP_DAYS, default_registry
from test_cli import Terminal
from src.engine import attach as attaching
from test_cli_commands import LOCAL, WAIT, Case, setUpModule, tearDownModule  # noqa: F401
from mcp_client import McpClient
from test_mcp_tools import script_of

READ_ARGS = '{"key": "a"}'
# A heading of the program's: at the start of a line.
HEADING = re.compile(r'^(Session|Turn \d+|Run \d+)\b')


def piece(content='', thinking='', calls=None) -> dict:
    """A chunk of the fixture host's chat (Ollama's), as `test_chat_run.piece` makes one."""
    message: dict = {'content': content, 'thinking': thinking}
    if calls:
        message['tool_calls'] = calls
    return {'message': message, 'done': False}


def done() -> dict:
    return {'message': {'content': ''}, 'done': True, 'done_reason': 'stop'}


def tool_call(name, **arguments) -> dict:
    return {'function': {'name': name, 'arguments': arguments}}


class HistoryCase(Case):
    EXTRA = ('--models', '--kit')

    def setUp(self):
        super().setUp()
        self.host = self.add_host('Local', LOCAL)
        self.folder = tempfile.mkdtemp(dir=self.base)  # the test's own files

    def tureen(self, *argv, out=None):
        """`tureen ARGV` in this process, its standard input empty."""
        with patch.object(sys, 'stdin', io.TextIOWrapper(io.BytesIO(b''), encoding='utf-8')):
            return super().tureen(*argv, out=out)

    def script(self, *replies):
        """The model `test`'s next replies, each a list of chunks."""
        Path(self.data).mkdir(parents=True, exist_ok=True)
        Path(self.data, 'chat.json').write_text(json.dumps(list(replies)))

    def chat(self, *argv) -> str:
        """A chat a command runs, its replies scripted; the session's id."""
        status, _out, err = self.tureen('chat', '--host', 'Local', '--model', 'test', *argv)
        self.assertEqual(status, statuses.OK, err)
        return self.client().list_tasks({})['tasks'][0]['contextId']

    def tool(self, *argv, expected=statuses.OK) -> str:
        """A tool run a command runs; the session's id."""
        status, _out, err = self.tureen('tools', 'call', *argv)
        self.assertEqual(status, expected, err)
        return self.client().list_tasks({})['tasks'][0]['contextId']

    def window_run(self, record, text) -> str:
        """A run a window starts, followed to its end; the session's id."""
        client = self.client()
        message = rec.message(str(uuid.uuid4()), rec.ROLE_USER, [rec.text_part(text)])
        task = client.send(rec.send_params(message, record))
        end = time.monotonic() + WAIT
        while client.get_task({'id': task['id']})['status']['state'] not in rec.TERMINAL:
            self.assertLess(time.monotonic(), end, 'The run did not end')
            time.sleep(0.05)
        return task['contextId']

    def shown(self, session_id, out=None) -> list:
        status, said, err = self.tureen('history', 'show', session_id, out=out)
        self.assertEqual((status, err), (statuses.OK, ''))
        return said.splitlines()

    def assert_program_lines(self, lines):
        """Every line at the start of a line is a heading of the program's, and every line two in is a label."""
        for line in lines:
            if line and not line.startswith(' '):
                self.assertRegex(line, HEADING)


class ListTests(HistoryCase):
    def test_the_history_and_the_activity_are_listed_apart_newest_first(self):
        self.script([piece('One.'), done()], [piece('Two.'), done()])
        activity = self.chat('In the activity')
        saved = self.chat('--save', 'In the history')
        tool = self.tool('kit_read', '--args', READ_ARGS)
        status, out, err = self.tureen('history', 'list')
        self.assertEqual((status, err), (statuses.OK, ''))
        row, = [line.split('\t') for line in out.splitlines()]
        self.assertEqual((row[0], row[2], row[3]), (saved, 'chat', 'In the history'))
        self.assertRegex(row[1], r'^\d{4}-\d\d-\d\d \d\d:\d\d$')
        status, out, err = self.tureen('history', 'list', '--activity')
        self.assertEqual((status, err), (statuses.OK, ''))
        self.assertEqual([(line.split('\t')[0], line.split('\t')[2]) for line in out.splitlines()],
                         [(tool, 'tool'), (activity, 'chat')])
        status, out, err = self.tureen('history', 'list', '--activity', '--json')
        self.assertEqual(json.loads(out), self.client().list_sessions({'origin': ['cli', 'mcp'],
                                                                       'limit': history.LIMIT}))
        # A person on a terminal reads it in columns under headings.
        status, out, _err = self.tureen('history', 'list', out=Terminal())
        self.assertEqual(out.splitlines()[0].split(), ['ID', 'Started', 'Kind', 'Title'])

    def test_kind_and_limit(self):
        self.script([piece('One.'), done()])
        chat = self.chat('A chat')
        first = self.tool('kit_read', '--args', READ_ARGS)
        second = self.tool('kit_read', '--args', READ_ARGS)
        status, out, err = self.tureen('history', 'list', '--activity', '--kind', 'chat')
        self.assertEqual((status, [line.split('\t')[0] for line in out.splitlines()]), (statuses.OK, [chat]))
        status, out, err = self.tureen('history', 'list', '--activity', '--limit', '1')
        self.assertEqual((status, [line.split('\t')[0] for line in out.splitlines()]), (statuses.OK, [second]))
        self.assertEqual(err, 'tureen: Only the newest 1 are listed; there are older ones.\n')
        status, out, _err = self.tureen('history', 'list', '--activity', '--limit', '1', '--json')
        self.assertIn('nextCursor', json.loads(out))
        self.assertNotIn(first, out)
        for limit in ('0', '101'):
            with self.subTest(limit=limit):
                status, out, err = self.tureen('history', 'list', '--limit', limit)
                self.assertEqual((status, out, err), (statuses.USAGE, '', 'tureen: --limit is a number from 1 to 100.\n'))
        status, out, _err = self.tureen('history', 'list', '--kind', 'drafts')
        self.assertEqual((status, out), (statuses.USAGE, ''))

    def test_an_empty_list_is_said(self):
        status, out, err = self.tureen('history', 'list')
        self.assertEqual((status, out, err), (statuses.OK, '', 'tureen: No session is in the history.\n'))
        status, out, err = self.tureen('history', 'list', '--activity')
        self.assertEqual((status, out, err), (statuses.OK, '', 'tureen: Nothing is in the activity.\n'))


class ShowTests(HistoryCase):
    def test_a_chat_with_reasoning_and_a_tool_call(self):
        self.script([piece(thinking='Thinking it over.'), piece(calls=[tool_call('kit_read', key='a')]), done()],
                    [piece('The answer\nis a.'), done()])
        session = self.chat('--tool', 'kit_read', 'Look up a.')
        lines = self.shown(session)
        self.assertEqual(lines[0], f'Session {session}')
        self.assertIn('  Title: Look up a.', lines)
        self.assertIn('  In the activity: made by a command', lines)
        self.assertRegex(lines[6], r'^Turn 1 · \d{4}-\d\d-\d\d \d\d:\d\d · completed$')
        body = lines[7:]
        self.assertEqual(body, ['  Model: test on Local', '  Prompt:', '    Look up a.',
                                '  Reasoning: Thinking it over.', '  Tool call kit_read (done): {"key": "a"}',
                                '    Result: kit_read ran {"tool":"kit_read","arguments":{"key":"a"}}', '  Reply:', '    The answer', '    is a.'])
        self.assert_program_lines(lines)
        # As JSON: the session's record and its runs as the calls give them.
        status, out, err = self.tureen('history', 'show', session, '--json')
        found = json.loads(out)
        self.assertEqual((status, err, found['session']), (statuses.OK, '', self.client().get_session(
            {'contextId': session})))
        # But for what each run keeps of its hosts (`sentFor`, WP-445), which holds their addresses and is a window's alone to read.
        runs = self.client().read_session({'contextId': session})['runs']
        self.assertTrue(all('sentFor' in run['request'] for run in runs))
        self.assertEqual(found['runs'], [{**run, 'request': {name: value for name, value in run['request'].items() if name != 'sentFor'}}
                                         for run in runs])

    def test_a_decision_its_questions_and_answers(self):
        questions = {'billing': {'type': 'noul'},
                     'tone': {'type': 'choice', 'criteria': {'angry': None, 'calm': None, 'excited': None}},
                     'urgency': {'type': 'score', 'criteria': ['low', 'middle', 'high']}}
        record = rec.request_record('decision', target=rec.target(self.host['id'], 'seeing'), questions=questions,
                                    state_mode='text')
        session = self.window_run(record, 'Charged twice.')
        lines = self.shown(session)
        self.assertIn('  In the history', lines)
        self.assertRegex(lines[6], r'^Run 1 · .* · completed$')
        self.assertEqual(lines[7:], ['  Model: seeing on Local', '  State:', '    Charged twice.', '  Answers:',
                                     '    billing: 0.99', '    tone: calm', '    urgency: 1.54'])

    def test_an_image_its_prompt_and_its_files_by_size_never_their_bytes(self):
        record = rec.request_record('image', target=rec.target(self.host['id'], 'painter'))
        session = self.window_run(record, 'A lighthouse')
        lines = self.shown(session)
        self.assertEqual(lines[7:10], ['  Model: painter on Local', '  Prompt:', '    A lighthouse'])
        image, = [line for line in lines if line.startswith('  Image: ')]
        self.assertRegex(image, r'^  Image: [0-9a-f-]+ · image/png · \d+(\.\d)? (bytes|KiB)$')

    def test_a_tool_run_a_failed_one_and_a_refused_one(self):
        session = self.tool('kit_read', '--args', READ_ARGS)
        lines = self.shown(session)
        self.assertRegex(lines[6], r'^Run 1 · .* · completed$')
        self.assertEqual(lines[7:], ['  Tool: kit_read', '  Arguments: {"key": "a"}', '  Ending: done', '  Result:',
                                     '    kit_read ran', '    {"tool":"kit_read","arguments":{"key":"a"}}'])
        session = self.tool('kit_raise', expected=statuses.FAILED)
        lines = self.shown(session)
        self.assertRegex(lines[6], r'^Run 1 · .* · failed$')
        self.assertIn('  Ending: failed', lines)
        self.assertIn('  Why: The tool kit_raise failed: The kit tool failed on purpose', lines)
        self.client().connection.call('test/rule', {'args': ['tool', 'deny'], 'named': {'tool': 'kit_read'}}, WAIT)
        session = self.tool('kit_read', '--args', READ_ARGS, expected=statuses.REFUSED)
        lines = self.shown(session)
        self.assertRegex(lines[6], r'^Run 1 · .* · refused$')
        self.assertIn('  Why: A rule the user set refuses this call to kit_read.', lines)
        session = self.tool('kit_none', expected=statuses.USAGE)
        lines = self.shown(session)
        self.assertRegex(lines[6], r'^Run 1 · .* · refused before it started$')
        self.assertIn('  Why: There is no tool named kit_none.', lines)

    def test_hostile_text_is_cleaned_and_can_forge_no_heading(self):
        forged = '\x1b[31mred\x1b[0m\nTurn 2 · 2026-01-01 00:00 · completed\n  Reply:\rSession x\u2028Run 9 · forged'
        self.script([piece(thinking='Thought\x1b[2J\nTurn 3 · x'), piece(forged), done()])
        session = self.chat('Evil\x1b]0;title\x07 prompt\nTurn 4 · x')
        for out in (None, Terminal()):
            with self.subTest(terminal=out is not None):
                lines = self.shown(session, out)
                self.assert_program_lines(lines)
                self.assertEqual([line for line in lines if HEADING.match(line)][1:], [lines[6]])
                self.assertIn('    Turn 2 · 2026-01-01 00:00 · completed', lines)
                self.assertIn('      Reply:', lines)  # the forged label, two in like the rest
                self.assertIn('    Session x', lines)
                self.assertIn('    Run 9 · forged', lines)
                self.assertTrue(any(line.startswith('  Reasoning: Thought') for line in lines))
        lines = self.shown(session, Terminal())
        self.assertNotIn('\x1b', '\n'.join(lines))
        self.assertIn(f'    {MARK}[31mred{MARK}[0m', lines)
        self.assertTrue(lines[1].startswith(f'  Title: Evil{MARK}]0;title{MARK} prompt'), lines[1])

    def test_a_long_line_on_a_terminal_is_broken_and_goes_on_indented(self):
        self.script([piece('word ' * 40 + 'Turn 5 · x'), done()])
        session = self.chat('Hello')
        os.environ['COLUMNS'] = '40'
        try:
            lines = self.shown(session, Terminal())
        finally:
            os.environ.pop('COLUMNS', None)
        self.assert_program_lines(lines)
        for line in lines:
            self.assertLessEqual(len(line), 40)
        self.assertTrue(lines[-1].startswith('      '), lines)  # a reply's line broken goes on further in

    def test_an_unknown_session_is_bad_arguments(self):
        for argv in (('show', 'no-such-session'), ('export', 'no-such-session')):
            with self.subTest(argv=argv):
                status, out, err = self.tureen('history', *argv)
                self.assertEqual((status, out, err),
                                 (statuses.USAGE, '', 'tureen: There is no session no-such-session.\n'))


class ExportTests(HistoryCase):
    def test_markdown_and_json_to_standard_output_and_to_a_file_never_replaced(self):
        self.script([piece('Exported answer.'), done()])
        session = self.chat('--save', 'Export me')
        status, out, err = self.tureen('history', 'export', session)
        self.assertEqual((status, err), (statuses.OK, ''))
        self.assertIn('Export me', out)
        self.assertIn('Exported answer.', out)
        status, out, err = self.tureen('history', 'export', session, '--format', 'json')
        self.assertEqual((status, err), (statuses.OK, ''))
        self.assertEqual(json.loads(out)['conversation']['title'], 'Export me')
        path = os.path.join(self.folder, 'chat.md')
        Path(path).write_text('kept')
        status, out, err = self.tureen('history', 'export', session, '-o', path)
        self.assertEqual((status, out, err), (statuses.OK, os.path.join(self.folder, 'chat-2.md') + '\n', ''))
        self.assertEqual(Path(path).read_text(), 'kept')
        self.assertIn('Exported answer.', Path(self.folder, 'chat-2.md').read_text())
        status, out, err = self.tureen('history', 'export', session, '--format', 'json', '-o', self.folder + '/')
        self.assertEqual((status, err), (statuses.OK, ''))
        self.assertRegex(out, r'/tureen-session-\d{8}-\d{6}\.json\n$')
        self.assertEqual(json.loads(Path(out.strip()).read_text())['conversation']['title'], 'Export me')

    def test_a_link_is_not_written_through(self):
        self.script([piece('Answer.'), done()])
        session = self.chat('--save', 'Linked')
        aim = os.path.join(self.folder, 'aim.md')
        Path(aim).write_text('untouched')
        link = os.path.join(self.folder, 'link.md')
        os.symlink(aim, link)
        status, out, err = self.tureen('history', 'export', session, '-o', link)
        self.assertEqual((status, out, err), (statuses.OK, os.path.join(self.folder, 'link-2.md') + '\n', ''))
        self.assertEqual(Path(aim).read_text(), 'untouched')

    def test_a_tool_run_is_not_exported(self):
        session = self.tool('kit_read', '--args', READ_ARGS)
        status, out, err = self.tureen('history', 'export', session)
        self.assertEqual((status, out), (statuses.USAGE, ''))
        self.assertEqual(err, f'tureen: A session of the kind tool cannot be exported. tureen history show {session} '
                              '--json gives it whole.\n')


class OutsideClientTests(HistoryCase):
    """An outside MCP client's session (WP-138), made by a scripted client's calls through the door: listed with the
    activity, shown in its own words, and not exported, as a command's tool run."""

    def outside(self, *keys) -> str:
        """A session of the client 'Editor', a call of `kit_read` for each key; its id."""
        self.client()  # the daemon, started by attaching
        client = McpClient(attaching.socket_path(self.runtime), name='Editor')
        try:
            client.initialize(name='Editor')
            for key in keys:
                self.assertFalse(client.tool('kit_read', {'key': key})['result']['isError'])
        finally:
            client.close()
        found, = self.client().list_sessions({'origin': 'mcp'})['sessions']
        return found['contextId']

    def test_it_is_listed_with_the_activity_newest_first(self):
        tool = self.tool('kit_read', '--args', READ_ARGS)
        outside = self.outside('a', 'b')
        status, out, err = self.tureen('history', 'list', '--activity')
        self.assertEqual((status, err), (statuses.OK, ''))
        rows = [line.split('\t') for line in out.splitlines()]
        self.assertEqual([(row[0], row[2]) for row in rows], [(outside, 'tool'), (tool, 'tool')])
        self.assertEqual(rows[0][3], 'MCP: Editor')
        status, out, err = self.tureen('history', 'list', '--activity', '--kind', 'tool', '--json')
        self.assertEqual([session['origin'] for session in json.loads(out)['sessions']], ['mcp', 'cli'])
        status, out, err = self.tureen('history', 'list')
        self.assertEqual((status, out, err), (statuses.OK, '', 'tureen: No session is in the history.\n'))

    def test_it_is_shown_as_an_mcp_client_s_with_each_call_and_not_exported(self):
        outside = self.outside('a', 'b')
        lines = self.shown(outside)
        self.assertEqual(lines[:4], [f'Session {outside}', '  Title: MCP: Editor', '  Kind: tool',
                                     '  In the activity: made by an MCP client'])
        self.assertRegex(lines[6], r'^Run 1 · .* · completed$')
        self.assertIn('  Arguments: {"key": "a"}', lines)
        self.assertIn('  Arguments: {"key": "b"}', lines)
        self.assertTrue(any(re.match(r'^Run 2 · .* · completed$', line) for line in lines))
        self.assert_program_lines(lines)
        status, out, err = self.tureen('history', 'export', outside)
        self.assertEqual((status, out), (statuses.USAGE, ''))
        self.assertEqual(err, f'tureen: A session of the kind tool cannot be exported. tureen history show {outside} '
                              '--json gives it whole.\n')


class AgentTests(HistoryCase):
    def test_an_agent_session_is_listed_shown_and_exported(self):
        self.script([piece(calls=[tool_call('kit_read', key='a')]), done()], [piece('It is a.'), done()])
        record = rec.request_record('agent', target=rec.target(self.host['id'], 'test'), tools=['kit_read'])
        session = self.window_run(record, 'Look up a.')
        status, out, err = self.tureen('history', 'list', '--kind', 'agent')
        self.assertEqual((status, err), (statuses.OK, ''))
        row, = [line.split('\t') for line in out.splitlines()]
        self.assertEqual((row[0], row[2], row[3]), (session, 'agent', 'Look up a.'))
        lines = self.shown(session)
        self.assertIn('  Kind: agent', lines)
        self.assertRegex(lines[6], r'^Run 1 · \d{4}-\d\d-\d\d \d\d:\d\d · completed$')
        self.assertEqual(lines[7:], ['  Model: test on Local', '  Prompt:', '    Look up a.',
                                     '  Tool call kit_read (done): {"key": "a"}',
                                     '    Result: kit_read ran {"tool":"kit_read","arguments":{"key":"a"}}',
                                     '  Reply:', '    It is a.'])
        self.assert_program_lines(lines)
        status, out, err = self.tureen('history', 'export', session)
        self.assertEqual((status, err), (statuses.OK, ''))
        for line in ('# Look up a.', 'Tools: kit_read', '## User\n\nLook up a.', '## test\n\nIt is a.'):
            self.assertIn(line, out)
        self.assertNotIn('Preset:', out)
        status, out, err = self.tureen('history', 'export', session, '--format', 'json')
        self.assertEqual((status, err), (statuses.OK, ''))
        conversation = json.loads(out)['conversation']
        self.assertEqual((conversation['kind'], conversation['tools']), ('agent', ['kit_read']))

    def test_an_outside_server_s_start_and_its_tool_s_call_are_named(self):
        # The scripted MCP server, kept and its `echo` accepted through the daemon's holder, never asking, then
        # ended so that the run starts it as a step of its own.
        server_id, client = str(uuid.uuid4()), self.client()
        script = script_of(os.path.join(self.folder, 'record'))
        client.connection.call('test/mcpStart', {'id': server_id, 'stored': True, 'script': script,
                                                 'ending': [5, 5]}, WAIT)
        client.connection.call('test/mcpAccept', {'id': server_id, 'tools': ['echo']}, WAIT)
        client.update_server({'id': server_id, 'trust': 'never_ask'})
        client.connection.call('test/mcpEnd', {'id': server_id}, WAIT)
        self.script([piece(calls=[tool_call('scripted__echo', q='hi')]), done()], [piece('Echoed.'), done()])
        record = rec.request_record('agent', target=rec.target(self.host['id'], 'test'), tools=['scripted__echo'])
        lines = self.shown(self.window_run(record, 'Echo it.'))
        self.assertEqual(lines[7:], ['  Model: test on Local', '  Prompt:', '    Echo it.',
                                     '  Starting the MCP server scripted',
                                     '  Tool call scripted__echo (done): {"q": "hi"}',
                                     '    From outside Tureen: the server scripted, its tool echo',
                                     '    Result: echoed (stored as text#1) {"said":"echoed"}', '  Reply:', '    Echoed.'])
        self.assert_program_lines(lines)


class EndingWordsTests(unittest.TestCase):
    """The words of a run's ending and of a question's answer, which `history show` and the Activity window say."""

    def test_a_completed_run_says_what_its_closing_s_figures_say_ended_it(self):
        def words(**figures):
            return run_words.state_words({'state': 'finished', 'figures': figures or None})
        self.assertEqual(words(), _('completed'))
        self.assertEqual(words(cost={'amount': 0.1}), _('completed'))
        self.assertEqual(words(unanswered=True, note='Stopped.'), _('stopped: a question was not answered'))
        self.assertEqual(words(limit={'key': 'limits.max_turns', 'value': 2}), _('stopped at a limit'))
        self.assertEqual(words(stuck='repeated_error'), _('stopped: stuck in a loop'))
        self.assertEqual(words(contextFull={'tokens': 9000}), _('stopped: its context was full'))
        # Read in the order the command's exit status reads them: a question not answered first.
        self.assertEqual(words(unanswered=True, limit={'value': 2}), _('stopped: a question was not answered'))
        self.assertEqual(run_words.state_words({'state': 'waiting', 'figures': {'unanswered': True}}),
                         _('waiting for an answer'))

    def test_an_answer_is_said_by_its_option_s_name(self):
        shown = history.Shown({'kind': 'agent'}, lambda artifact_id: artifact_id)
        options = [{'optionId': 'allow_once', 'name': 'Allow Once', 'kind': 'allow_once'},
                   {'optionId': 'reject_once', 'name': 'No', 'kind': 'reject_once'}]
        asked = {'message': 'Allow Fetch to run?', 'state': 'resolved', 'options': options}
        self.assertEqual(shown.question({**asked, 'payload': {'optionId': 'reject_once'}}, history.INDENT),
                         ['  Asked: Allow Fetch to run?', '    Answer: No'])
        # An option the question did not name, or one with no name: by its id.
        self.assertEqual(shown.question({**asked, 'payload': {'optionId': 'allow_run'}}, history.INDENT)[1],
                         '    Answer: allow_run')
        self.assertEqual(shown.question({**asked, 'options': None, 'payload': {'optionId': 'allow_once'}},
                                        history.INDENT)[1], '    Answer: allow_once')


class SettingsTests(HistoryCase):
    def test_list_and_get_in_words_and_in_json(self):
        status, out, err = self.tureen('settings', 'list')
        self.assertEqual((status, err), (statuses.OK, ''))
        rows = {line.split('\t')[0]: line.split('\t')[1:] for line in out.splitlines()}
        # Every setting there is, and none is a secret: a host's key is the keyring's, never a setting.
        self.assertEqual(set(rows), {descriptor.key for descriptor in default_registry()})
        self.assertEqual(rows[KEEP_DAYS], ['30', 'Built in', 'Keep activity for (days)'])
        self.assertEqual(rows['activity.record_commands'], ['On', 'Built in', 'Record commands'])
        self.assertEqual(rows['approval.paid'], ['Ask Every Time', 'Built in for this profile', 'Paid hosts'])
        self.assertEqual(rows['default_model'], ['Not set', 'Built in', 'Default model'])
        self.client().set_setting({'key': KEEP_DAYS, 'value': 7})
        status, out, err = self.tureen('settings', 'get', KEEP_DAYS)
        self.assertEqual((status, out, err),
                         (statuses.OK, f'{KEEP_DAYS}\t7\tSet for every profile\tKeep activity for (days)\n', ''))
        status, out, err = self.tureen('settings', 'get', 'limits.max_tool_calls', '--profile', 'mcp', '--json')
        self.assertEqual((status, err), (statuses.OK, ''))
        self.assertEqual(json.loads(out), {'values': {'limits.max_tool_calls': {'value': 50,
                                                                               'layer': 'profile_default'}}})
        # WP-325: no limit is said in the setting's word, and is null in JSON.
        self.client().set_setting({'key': 'limits.max_turns', 'value': None})
        status, out, err = self.tureen('settings', 'get', 'limits.max_turns')
        self.assertEqual((status, out, err),
                         (statuses.OK, 'limits.max_turns\tUnlimited\tSet for every profile\tMaximum turns\n', ''))
        status, out, _err = self.tureen('settings', 'get', 'limits.max_turns', '--json')
        self.assertEqual(json.loads(out), {'values': {'limits.max_turns': {'value': None, 'layer': 'global'}}})
        status, out, _err = self.tureen('settings', 'list', '--json')
        self.assertEqual(json.loads(out), self.client().get_settings({'profile': 'cli'}))

    def test_an_unknown_key_is_bad_arguments(self):
        status, out, err = self.tureen('settings', 'get', 'no.such.key')
        self.assertEqual((status, out, err), (statuses.USAGE, '', 'tureen: There is no setting “no.such.key”. Run '
                                                                   'tureen settings list for the settings there are.\n'))


class SettingsFileTests(HistoryCase):
    """`tureen settings export` and `tureen settings import` (step 9, WP-229)."""

    def exported(self) -> dict:
        status, out, err = self.tureen('settings', 'export')
        self.assertEqual((status, err), (statuses.OK, ''))
        return json.loads(out)

    def file(self, document, name='carried.json') -> str:
        path = os.path.join(self.folder, name)
        Path(path).write_bytes(document if isinstance(document, bytes) else json.dumps(document).encode('utf-8'))
        return path

    def test_export_to_standard_output_and_to_a_new_file_never_replaced_with_no_secret(self):
        self.client().set_setting({'key': 'limits.max_turns', 'value': 6})
        self.client().add_server({'name': 'local-files', 'transport': 'stdio', 'command': 'not-run',
                                  'environment': {'API_TOKEN': {'secret': 'cli-planted-secret-31d'}},
                                  'isEnabled': False})
        made = self.exported()
        settings_file.check(made)
        self.assertIn({'key': 'limits.max_turns', 'profile': '', 'value': 6}, made['settings'])
        self.assertEqual(made['mcpServers'][0]['environment'], {'API_TOKEN': {'secret': True}})
        status, out, err = self.tureen('settings', 'export', '-o', self.folder)
        written = os.path.join(self.folder, 'tureen-settings.json')
        self.assertEqual((status, out, err), (statuses.OK, '', f'tureen: Written: {written}\n'
                                                              'tureen: No key or other secret is in the file.\n'))
        Path(written).write_text('kept')
        status, out, err = self.tureen('settings', 'export', '--output', written)
        again = os.path.join(self.folder, 'tureen-settings-2.json')
        self.assertEqual((status, out, err), (statuses.OK, '', f'tureen: Written: {again}\n'
                                                              'tureen: No key or other secret is in the file.\n'))
        self.assertEqual(Path(written).read_text(), 'kept')
        data = Path(again).read_bytes()
        self.assertNotIn(b'cli-planted-secret-31d', data)
        self.assertEqual(json.loads(data)['settings'], made['settings'])

    def test_export_says_how_many_rules_of_projects_it_left_out(self):
        real = type(self.client()).export_settings
        with patch.object(type(self.client()), 'export_settings', lambda client: {**real(client), 'projectRules': 2}):
            status, _out, err = self.tureen('settings', 'export', '-o', self.folder)
        self.assertEqual((status, err.split('\n')[1:]), (statuses.OK, ['tureen: No key or other secret is in the file.',
                                                                       'tureen: 2 approval rules of projects are not in the file.', '']))

    def test_import_says_what_it_set_what_waits_or_that_nothing_changes_and_ends_with_0(self):
        document = dict(self.exported(), settings=[{'key': 'notify.approval', 'profile': '', 'value': False},
                                                   {'key': 'limits.max_turns', 'profile': '', 'value': 7}],
                        rules=[{'kind': 'tool', 'effect': 'allow', 'profile': '', 'tool': 'kit_read', 'host': None,
                                'model': None}])
        status, out, err = self.tureen('settings', 'import', self.file(document))
        self.assertEqual((status, err), (statuses.OK, ''))
        self.assertEqual(out, 'Applied\n'
                              '  A run waits for an answer (notify.approval): Off\n'
                              '2 changes wait for confirmation in Tureen’s window\n'
                              'Set Maximum turns (limits.max_turns)\n'
                              '  7, was Unlimited\n'
                              'Add a rule: Always allow Look\n')
        listed = self.client().waiting_imports()['imports']
        self.assertEqual([(found['filename'], len(found['waiting'])) for found in listed], [('carried.json', 2)])
        # The same file again: nothing to set, the same changes wait, in JSON the call's answer.
        status, out, err = self.tureen('settings', 'import', '--json', self.file(document))
        self.assertEqual((status, err), (statuses.OK, ''))
        answer = json.loads(out)
        self.assertEqual((answer['applied'], [change['id'] for change in answer['waiting']]),
                         ([], ['settings[2]', 'rules[1]']))
        self.assertTrue(answer['importId'])
        status, out, err = self.tureen('settings', 'import', self.file(dict(document, settings=[], rules=[]),
                                                                       'same.json'))
        self.assertEqual((status, out, err), (statuses.OK, 'The file changes nothing here.\n', ''))

    def test_a_value_holding_a_newline_is_printed_on_one_line(self):
        document = dict(self.exported(), settings=[{'key': 'agent.system_prompt', 'profile': '',
                                                    'value': 'Be brief.\nSwitched on: Yes'}])
        status, out, err = self.tureen('settings', 'import', self.file(document))
        self.assertEqual((status, err), (statuses.OK, ''))
        lines = out.splitlines()
        # How many wait, the change's title, and its one detail line, the value's two lines as one.
        self.assertEqual(lines[:2], ['1 change waits for confirmation in Tureen’s window',
                                     'Set Agent instructions (agent.system_prompt)'])
        self.assertEqual(len(lines), 3)
        self.assertTrue(lines[2].startswith('  Be brief. Switched on: Yes, was '), lines[2])

    def test_a_refused_file_a_large_one_and_no_room_end_with_2_and_change_nothing(self):
        before = self.exported()
        status, out, err = self.tureen('settings', 'import', self.file(dict(before, format='other')))
        self.assertEqual((status, out, err),
                         (statuses.USAGE, '', 'tureen: format: this is not a Tureen settings file.\n'))
        large = self.file(b' ' * (1024 * 1024 + 1), 'large.json')
        status, out, err = self.tureen('settings', 'import', large)
        self.assertEqual((status, out, err),
                         (statuses.USAGE, '', f'tureen: {large}: a settings file is at most 1 MiB; this one is '
                                              'larger.\n'))
        for number in range(1, 9):
            status, _out, err = self.tureen('settings', 'import', self.file(dict(before, settings=[
                {'key': 'limits.max_turns', 'profile': '', 'value': number}])))
            self.assertEqual((status, err), (statuses.OK, ''))
        status, out, err = self.tureen('settings', 'import', self.file(dict(before, settings=[
            {'key': 'limits.max_turns', 'profile': '', 'value': 20}])))
        self.assertEqual((status, out, err), (statuses.USAGE, '', 'tureen: As many imports as Tureen keeps wait to be '
                                                                  'confirmed already: confirm or dismiss one in '
                                                                  'Tureen’s window first.\n'))
        self.assertEqual(len(self.client().waiting_imports()['imports']), 8)
        self.assertEqual(self.exported()['settings'], before['settings'])


class RulesTests(HistoryCase):
    def test_an_allow_and_a_deny_rule_in_preferences_words(self):
        status, out, err = self.tureen('rules', 'list')
        self.assertEqual((status, out, err), (statuses.OK, '', 'tureen: No answer to an approval is remembered.\n'))
        call = self.client().connection.call
        call('test/rule', {'args': ['tool', 'allow'], 'named': {'tool': 'kit_read'}}, WAIT)
        call('test/rule', {'args': ['site', 'deny'], 'named': {'tool': 'kit_network', 'site': 'example.com',
                                                                'profile': 'mcp'}}, WAIT)
        status, out, err = self.tureen('rules', 'list')
        self.assertEqual((status, err), (statuses.OK, ''))
        self.assertEqual(sorted(out.splitlines()),
                         ['Never used\tFor MCP clients only\tEverywhere\tNever allow Fetch to reach example.com',
                          'Never used\tTabs, commands and agent runs\tEverywhere\tAlways allow Look'])
        status, out, _err = self.tureen('rules', 'list', '--json')
        self.assertEqual(json.loads(out), self.client().list_rules())

    def test_a_project_s_rules_are_listed_under_its_name_with_the_folders_each_holds_in(self):
        window = self.client()
        kept, gone = (tempfile.mkdtemp(prefix='tureen-rules-') for _number in range(2))
        for folder in (kept, gone):
            self.addCleanup(os.rmdir, folder)
        kept, gone = os.path.realpath(kept), os.path.realpath(gone)
        for folder in (kept, gone):
            window.add_folder({'path': folder, 'trust': 'ask'})
        heron, old = (window.put_project({'name': name, 'folder': kept})['project']['id'] for name in ('<b>Heron</b>', 'Everywhere'))
        window.put_project({'name': 'Bare'})
        call = window.connection.call
        window.add_never({'project': old, 'from': {'command': ['rm']}})
        window.put_project({'id': old, 'archived': True})
        status, out, err = self.tureen('rules', 'list')  # with none for everywhere
        self.assertEqual((status, err), (statuses.OK, ''))
        self.assertEqual(out.splitlines(), ['Never used\tTabs, commands and agent runs\tProject: Everywhere (archived)\t'
                                            'Never allow commands starting with rm'])
        call('test/rule', {'args': ['tool', 'allow'], 'named': {'tool': 'kit_read'}}, WAIT)
        for prefix, folders in ((['make'], [kept, gone]), (['npm', 'test'], [gone])):
            call('test/rule', {'args': ['command', 'allow'], 'named': {'prefix': prefix, 'project_id': heron, 'folders': folders}}, WAIT)
        status, out, err = self.tureen('rules', 'list')
        self.assertEqual((status, err), (statuses.OK, ''))
        lines = out.splitlines()
        every = 'Never used\tTabs, commands and agent runs\t'
        no_more = f'{gone}: No longer a folder of the project'
        self.assertEqual(lines[0], f'{every}Everywhere\tAlways allow Look')
        self.assertEqual(lines[1:3], [
            f'{every}Project: <b>Heron</b>\tAlways allow commands starting with make; Holds in {kept}; {no_more}',
            f'{every}Project: <b>Heron</b>\tAlways allow commands starting with npm test; Holds nowhere: none of its folders is a folder of '
            f'the project now; {no_more}'])
        self.assertEqual(len(lines), 4)
        status, out, _err = self.tureen('rules', 'list', '--json')
        found = json.loads(out)
        self.assertEqual(found['rules'], window.list_rules()['rules'])  # those for everywhere, as before
        self.assertEqual([(each['id'], each['name'], each['archived'], each['rules']) for each in found['projects']],
                         [(each, name, archived, window.list_rules({'project': each})['rules'])
                          for each, name, archived in ((heron, '<b>Heron</b>', False), (old, 'Everywhere', True))])

    def test_a_folder_is_printed_whole_and_what_works_a_terminal_in_it_as_its_code_point(self):
        window = self.client()
        root = os.path.realpath(tempfile.mkdtemp(prefix='tureen-rules-'))
        self.addCleanup(shutil.rmtree, root)
        dotted, odd = os.path.join(root, 'v1.'), os.path.join(root, 'a\x1b[31m\nb')
        for folder in (dotted, odd):
            os.mkdir(folder)
        heron = window.put_project({'name': 'He\x1bron', 'folder': dotted, 'folders': [odd]})['project']['id']
        window.connection.call('test/rule', {'args': ['command', 'allow'], 'named': {
            'prefix': ['make'], 'project_id': heron, 'folders': [dotted, odd]}}, WAIT)
        shown = os.path.join(root, 'a⟨U+001B⟩[31m⟨U+000A⟩b')
        for folders, said in ((None, f'Holds in {dotted}; Holds in {shown}'), ([], f'Holds in {dotted}; {shown}: No longer a folder of the project')):
            if folders is not None:
                window.put_project({'id': heron, 'folders': folders})
            status, out, err = self.tureen('rules', 'list')
            self.assertEqual((status, err), (statuses.OK, ''))
            self.assertEqual(out, 'Never used\tTabs, commands and agent runs\tProject: He⟨U+001B⟩ron\t'
                                  f'Always allow commands starting with make; {said}\n')

    def test_a_rule_for_an_outside_tool_names_its_server(self):
        server = self.client().add_server({'name': 'files', 'transport': 'stdio', 'command': 'not-run'})
        self.client().connection.call('test/rule', {'args': ['mcp_tool', 'allow'],
                                                    'named': {'tool': 'look.up', 'server_id': server['id']}}, WAIT)
        status, out, err = self.tureen('rules', 'list')
        self.assertEqual((status, err), (statuses.OK, ''))
        self.assertEqual(out.splitlines(),
                         ['Never used\tTabs, commands and agent runs\tEverywhere\tAlways allow look.up of the server files'])


class MarkedTests(HistoryCase):
    """Every command of step 3, run by a process the daemon started (a command Tureen's agent started): those that
    only read work; the others end with 3 and one sentence."""

    def marked(self, argv) -> dict:
        return self.client().connection.call('test/command', {'version': '0.0-test', 'argv': list(argv)}, WAIT)

    def test_every_command_as_a_marked_client(self):
        Path(self.data, 'open').touch()  # the fixture's chat answers at once
        status, _out, err = self.tureen('chat', '--host', 'Local', '--model', 'test', '--save', 'Kept')
        self.assertEqual(status, statuses.OK, err)
        session = self.client().list_tasks({})['tasks'][0]['contextId']
        before = len(self.client().list_tasks({})['tasks'])
        self.client().connection.call('test/rule', {'args': ['tool', 'allow'], 'named': {'tool': 'kit_read'}}, WAIT)
        self.client().connection.call('test/collection', {'name': 'Notes'}, WAIT)
        added = os.path.join(self.base, 'added.md')
        Path(added).write_text('Alpha.\n')
        status, carried, err = self.tureen('settings', 'export')
        self.assertEqual(status, statuses.OK, err)
        imported = os.path.join(self.base, 'carried.json')
        Path(imported).write_text(json.dumps(dict(json.loads(carried), settings=[
            {'key': 'notify.approval', 'profile': '', 'value': False}])))
        reads =[('tools', 'list'), ('tools', 'list', '--json'), ('hosts', 'list'), ('hosts', 'list', '--json'),
                 ('hosts', 'test'), ('history', 'list'), ('history', 'list', '--activity', '--json'),
                 ('history', 'show', session), ('history', 'show', session, '--json'), ('settings', 'list'),
                 ('settings', 'get', KEEP_DAYS, '--json'), ('rules', 'list'), ('rules', 'list', '--json'),
                 ('collections', 'list'), ('collections', 'list', '--json'),
                 ('settings', 'export'),  # a read: the file written to standard output
                 # Plain calls, which have the daemon ask each host that can embed, as hosts test does.
                 ('models', '--kind', 'embedding'), ('models', '--kind', 'embedding', '--json')]
        writes = [('tools', 'call', 'kit_read', '--args', READ_ARGS),
                  ('tools', 'call', 'kit_write', '--args', '{"key": "k", "lines": ["x"]}', '--yes', 'write'),
                  ('search', 'Notes', 'lighthouses'), ('models',), ('models', '--json'),
                  ('decide', '--state', 'Charged twice.', '--question', 'billing=noul', '--host', 'Local', '--model',
                   'seeing'),
                  ('image', 'A lighthouse', '-o', self.folder, '--host', 'Local', '--model', 'painter'),
                  ('chat', '--host', 'Local', '--model', 'test', 'Hello'),
                  ('chat', '--continue', session, 'Again'),
                  ('history', 'export', session), ('history', 'export', session, '-o', self.folder),
                  ('history', 'compact', session), ('history', 'compact', session, '--undo'),
                  ('collections', 'create', 'New', '--host', 'Embedding host', '--model', 'embed:latest'),
                  ('collections', 'add', 'Notes', added), ('collections', 'build', 'Notes'),
                  ('collections', 'delete', 'Notes', '--yes-delete'),
                  ('settings', 'import', imported)]
        for argv in reads:
            with self.subTest(argv=argv):
                found = self.marked(argv)
                self.assertEqual(found['status'], statuses.OK, found)
                self.assertTrue(found['out'])
        for argv in writes:
            with self.subTest(argv=argv):
                found = self.marked(argv)
                self.assertEqual((found['status'], found['out'], found['err']),
                                 (statuses.REFUSED, '', f'tureen: {marked_words()}\n'))
        self.assertEqual(len(self.client().list_tasks({})['tasks']), before)  # no run was started
        self.assertEqual(os.listdir(self.folder), [])  # and no file written
        self.assertEqual([c['name'] for c in self.client().list_collections()['collections']], ['Notes'])
        self.assertEqual([d['title'] for d in self.client().list_documents()['documents']], ['Reference'])
        self.assertEqual(self.client().list_jobs()['jobs'], [])  # no job was begun
        # Nothing of the settings file was imported: the setting it would have set at once is as it was.
        self.assertEqual(self.client().get_settings({})['values']['notify.approval']['layer'], 'default')


class OsStepTests(HistoryCase):
    """An agent's file steps and a typed command's step (step 7, WP-184), in words and in JSON, in a folder the
    test granted under its own temporary folder; commands in "ask by rule", harmless and short."""

    def setUp(self):
        super().setUp()
        self.work = os.path.realpath(os.path.join(self.folder, 'work'))
        os.makedirs(self.work)
        Path(self.work, 'notes.txt').write_text('one\ntwo\nthree\n')
        self.client().set_setting({'key': 'agent.contain', 'value': False})
        self.client().add_folder({'path': self.work, 'trust': 'trusted'})

    def test_a_run_s_file_steps_show_their_path_and_counts_as_the_run_said_them(self):
        self.script([piece(calls=[tool_call('write', path='new.txt', content='a\nb\n')]), done()],
                    [piece(calls=[tool_call('edit', path='notes.txt', old_text='two', new_text='TWO')]), done()],
                    [piece('Done.'), done()])
        status, out, err = self.tureen('run', '--host', 'Local', '--model', 'test', '--folder', self.work, 'Do it.')
        self.assertEqual((status, out), (statuses.OK, 'Done.\n'), err)
        new, notes = os.path.join(self.work, 'new.txt'), os.path.join(self.work, 'notes.txt')
        # As it ran: on the call's line.
        self.assertIn(f': done · {new}: 2 lines added, 0 lines removed\n', err)
        self.assertIn(f': done · {notes}: 1 line added, 1 line removed\n', err)
        session = self.client().list_tasks({})['tasks'][0]['contextId']
        lines = self.shown(session)
        # On a line of its own under the call's.
        at = lines.index(f'    Step: {new}: 2 lines added, 0 lines removed')
        self.assertTrue(lines[at - 1].startswith('  Tool call write (done): '), lines)
        self.assertIn(f'    Step: {notes}: 1 line added, 1 line removed', lines)
        status, said, _err = self.tureen('history', 'show', session, '--json')
        facts: list = []  # every call's facts, wherever the record holds them

        def gather(part):
            if isinstance(part, dict):
                if isinstance(part.get('facts'), dict):
                    facts.append(part['facts'])
                for each in part.values():
                    gather(each)
            elif isinstance(part, list):
                for each in part:
                    gather(each)
        gather(json.loads(said))
        # What the call changed, beside what its agent saw of the file after (`saw`, WP-440).
        wanted = {'path': new, 'created': True, 'added': 2, 'removed': 0}
        self.assertTrue(any(all(found.get(key) == value for key, value in wanted.items()) for found in facts), facts)

    def test_a_typed_command_s_step_shows_the_command_and_its_exit_code(self):
        session = self.tool('shell', '--folder', self.work, '--args', json.dumps({'command': 'cat notes.txt'}))
        lines = self.shown(session)
        self.assertIn('  Step: cat notes.txt · Exit code 0', lines)
        session = self.tool('shell', '--folder', self.work, '--args', json.dumps({'command': 'exit 3'}),
                            expected=statuses.FAILED)
        self.assertIn('  Step: exit 3 · Exit code 3', self.shown(session))


class StepWordsTests(unittest.TestCase):
    """The one line of an OS tool's step, and a run's notes, as a run and `history` say them."""

    def test_a_fact_of_an_odd_shape_is_no_file_that_changed_since(self):
        for facts in (None, [], 'stale', {}, {'stale': None}, {'stale': []}, {'stale': 'session'}, {'stale': {}},
                      {'stale': {'contextId': 'other'}}, {'stale': {'why': 'later', 'contextId': 'other'}},
                      {'stale': {'why': None}}, {'stale': {'why': ['session']}}, {'stale': {'why': {'a': 1}}}):
            with self.subTest(facts=facts):
                self.assertIsNone(run_words.stale_words(facts, 'Tidy'))
                self.assertIsNone(run_words.stale_session(facts))
        # A known reason whose session is no id says it with no name.
        odd = {'stale': {'why': 'session', 'contextId': ['other']}}
        self.assertIsNone(run_words.stale_session(odd))
        self.assertEqual(run_words.stale_words(odd),
                         'Another session changed the file since this agent read it. Nothing was written.')

    def test_a_file_changed_by_another_session_names_it_by_its_title_now_in_a_run_s_steps_and_in_history(self):
        from src.cli import runner
        from src.engine import events as ev
        from src.engine.client import CallTimedOut
        stale = {'stale': {'path': '/w/a', 'why': 'session', 'contextId': 'other', 'runId': 'r'}}
        known = 'tureen: write: failed · “Tidy” changed the file since this agent read it. Nothing was written.'
        unknown = 'tureen: write: failed · Another session changed the file since this agent read it. Nothing was written.'

        def late(_params, timeout=None):
            raise CallTimedOut('sessions/get', timeout)
        for get_session, said in ((lambda _params, timeout=None: {'title': 'Tidy'}, known),
                                  (lambda _params, timeout=None: None, unknown), (late, unknown)):
            err = io.StringIO()
            made = runner.Runner(SimpleNamespace(output=Output(io.StringIO(), err)), runner.Options(), titles={})
            made.engine = SimpleNamespace(get_session=get_session)
            made.printer.steps.take(ev.TOOL_CALL_RESULT, {'toolCallId': 'c', 'metadata': {ev.TUREEN: {
                'ending': 'error', 'facts': stale}}}, {'c': ['write', '{}']})
            self.assertEqual(err.getvalue().strip(), said)
        fields = {'name': 'write', 'arguments': '{}', 'metadata': {ev.TUREEN: {'facts': stale}}}
        self.assertEqual(history.ran(fields, '  ', lambda session_id: {'other': 'Tidy'}[session_id]),
                         ['  Step: “Tidy” changed the file since this agent read it. Nothing was written.'])

    def test_each_step_s_line(self):
        from src.agent import presets
        from src.cli import runner
        from src.cli.runner import ran_words
        # A file that is not what its agent last saw (WP-440): the window's words, a session by its title as it is looked up.
        asked = []
        stale = {'stale': {'path': '/w/a', 'why': 'session', 'contextId': 'other', 'runId': 'r'}}
        self.assertEqual(ran_words('write', '{}', stale, lambda session_id: asked.append(session_id) or 'Tidy'),
                         '“Tidy” changed the file since this agent read it. Nothing was written.')
        self.assertEqual(asked, ['other'])
        self.assertEqual(ran_words('export_diagram', '{}', stale, lambda _id: None),
                         'Another session changed the file since this agent read it. Nothing was written.')
        self.assertEqual(ran_words('edit', '{}', {'path': '/w/a\nb', 'created': False, 'added': 3, 'removed': 1}),
                         '/w/a⟨U+000A⟩b: 3 lines added, 1 line removed')
        self.assertEqual(ran_words('export_diagram', '{}', {'path': '/w/a\nb.png', 'created': True}), '/w/a⟨U+000A⟩b.png')
        self.assertEqual(ran_words('shell', json.dumps({'command': 'make\x1b[2J check'}),
                                   {'exitCode': 2, 'where': 'here'}), 'make⟨U+001B⟩[2J check · Exit code 2')
        self.assertEqual(ran_words('shell', {'command': 'x/say.sh'}, {
            'exitCode': 0, 'skill': 'su\nms', 'script': 'x/say.sh', 'isScript': True, 'moreFiles': 0}),
                         'x/say.sh · Runs a script of the skill su⟨U+000A⟩ms · Exit code 0')
        self.assertEqual(ran_words('command', {'handle': 'c1', 'action': 'wait'}, {
            'running': True, 'skill': 'sums', 'isScript': False, 'moreFiles': 2}),
                         'Names a file of the skill sums · and 2 more files of skills')
        self.assertIsNone(ran_words('command', {'handle': 'c1', 'action': 'wait'}, {'running': True}))
        self.assertEqual(ran_words('shell', {'command': 'sleep 9'}, {'timedOut': True, 'signal': 9}),
                         'sleep 9 · Stopped at its time limit. · Ended by signal 9')
        self.assertEqual(ran_words('git', '{}', {'operation': 'commit', 'exitCode': 0}),
                         'Operation: git commit · Exit code 0')
        # The tools of skills (WP-299): never a skill's text.
        self.assertEqual(runner.SKILL_TOOLS, presets.SKILL_TOOLS)
        for name, facts, words in (
                ('load_skill', {'skill': 'sums', 'where': '~/.agents/skills', 'loaded': True}, 'sums · ~/.agents/skills'),
                ('load_skill', {'skill': 'sums', 'where': '/srv/a\u202eb', 'already': True},
                 'sums · /srv/a⟨U+202E⟩b · Already loaded.'),
                ('read_skill_resource', {'skill': 'sums', 'where': 'x', 'path': 'references/a.md'},
                 'sums: references/a.md'),
                ('search_skills', {'query': 'a\nb', 'matched': 1}, 'Search query: a⟨U+000A⟩b · Found 1 skill.'),
                ('search_skills', None, None), ('load_skill', {}, None)):
            with self.subTest(name=name, facts=facts):
                self.assertEqual(ran_words(name, '{}', facts), words)
        for name, arguments, facts in (('read', '{}', {'path': '/w/a'}), ('shell', '{}', {'exitCode': 0}),
                                       ('edit', '{}', {}), ('shell', '{"command": "ls"}', None)):
            self.assertIsNone(ran_words(name, arguments, facts))

    def test_a_run_s_notes_in_history(self):
        from src.engine import events as ev
        shown = history.Shown({'kind': 'agent'}, lambda artifact: artifact)
        items = [{'kind': 'custom', 'fields': {'name': ev.UNCOMMITTED, 'value': {
                     'folder': '/w', 'text': 'The repository in /w has uncommitted changes.'}}, 'children': []},
                 {'kind': 'custom', 'fields': {'name': ev.EDIT_FORMAT, 'value': {'text': 'Try the edit tool.'}},
                  'children': []},
                 {'kind': 'custom', 'fields': {'name': ev.INSTRUCTIONS, 'value': {
                     'folder': '/w', 'file': 'AGENTS.md', 'bytes': 9, 'cut': False, 'content': 'FILE-TEXT',
                     'text': 'Read the project’s instructions, AGENTS.md (9 bytes).'}}, 'children': []},
                 {'kind': 'custom', 'fields': {'name': 'other', 'value': {'text': 'Not ours.'}}, 'children': []}]
        shown_lines = shown.items(items, {}, '  ')
        self.assertEqual(shown_lines, ['  Note: The repository in /w has uncommitted changes.',
                                       '  Note: Try the edit tool.',
                                       '  Note: Read the project’s instructions, AGENTS.md (9 bytes).'])
        self.assertNotIn('FILE-TEXT', '\n'.join(shown_lines))


class WordsTests(unittest.TestCase):
    def test_the_kinds_are_the_history_s_and_a_tool_run_s(self):
        from src import history as kept
        self.assertEqual(history.KINDS, (*kept.LISTED, *kept.ACTIVITY_KINDS))
        self.assertEqual(history.EXPORTED, kept.LISTED)

    def test_only_the_marked_refusal_is_said_in_the_command_s_words_and_each_is_3(self):
        from src.cli.output import Output
        from src.cli.service import Service
        from src.engine.errors import ClientNotPermittedError
        from src.engine.names import MARKED
        for error, words in ((ClientNotPermittedError('Refused', {'reason': MARKED}), marked_words()),
                             (ClientNotPermittedError('Only the window may make this call'),
                              'Only the window may make this call')):
            with self.subTest(words=words):
                err = io.StringIO()
                failed = Service('0', Output(io.StringIO(), err)).failure(error)
                self.assertEqual((failed.status, err.getvalue()), (statuses.REFUSED, f'tureen: {words}\n'))


if __name__ == '__main__':
    unittest.main()
