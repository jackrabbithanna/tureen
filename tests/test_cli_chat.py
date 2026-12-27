"""`tureen chat` (`cli.chat`): a run of kind `chat` a command starts, the call that names its model
(`models/resolve`), and the code a refusal before the run carries (a model not allowed: status 3).

Most tests call `cli.main(argv)` in this process against an engine in this process (`test_chat_run.LoopCase`: its
model's replies scripted, the kit's tools registered), reached over a socket by a client of kind `command`, which
the command's service is given in place of attaching. A tool the model calls is asked about on a pseudo-terminal the
test opens (`test_cli_approval.Screen`), never the test's own. Standard input is always the test's own text.
Ctrl+C runs a command as a child against `daemon_child.py --app`, whose model `test` says `Partial` and waits at its
gate; the child is signalled by its own process id alone, and every process a test starts ends at a deadline."""
import base64
import io
import json
import os
import select
import shutil
import signal
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import Future
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import test_chat_run
import test_tool_run
from engine_kind import until
from pdf_kit import BROKEN, TWO_PAGES, encoded, locked, pdf
from provider_fixture import READING, provider_patch
from src.cli import approver, chat, files, runner, statuses
from src.cli import main as cli
from src.cli.service import Service
from src.engine import events as ev
from src.engine import records as rec
from src.engine.client import attached
from src.engine.errors import InvalidParamsError
from src.engine.reader import RunReader, SessionReader
from src.engine.schema import validate_event
from src.providers import PROVIDERS, OllamaProvider
from src.providers.openai_platform import describe
from src.tools import policy
from test_chat_run import call, done, piece
from test_cli_approval import AT_PROMPT, Screen, resumed, within
from test_cli_run import RUN_ID, Terminal
from test_cli_run import Child as CommandChild
from test_daemon import cmdline, ours, signal_exactly
from test_documents import GATEWAYS, GatewayHost
from test_openai_search import NANO, Host, ended
from test_openai_search import said as answered

ROOT = Path(__file__).resolve().parents[1]
CHILD = ROOT / 'tests' / 'daemon_child.py'
VERSION = '0.0-test'
WAIT = 30.0
FOLDERS = ('XDG_RUNTIME_DIR', 'XDG_DATA_HOME', 'XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'HOME')
BASES: list = []
saved: dict = {}
PNG = base64.b64decode(json.loads((ROOT / 'tests' / 'fixtures' / 'images_openrouter.json').read_text())
                       ['answer']['data'][0]['b64_json'])
MODEL = ('--host', 'Local', '--model', 'one')
SCHEMA = {'type': 'object', 'properties': {'a': {'type': 'integer'}}, 'required': ['a']}


def setUpModule():
    base = tempfile.mkdtemp(prefix='tch')
    BASES.append(base)
    for name in FOLDERS + ('FLATPAK_ID',):
        saved[name] = os.environ.get(name)
    os.environ.pop('FLATPAK_ID', None)
    for name in FOLDERS:
        folder = os.path.join(base, name.lower())
        os.makedirs(folder, 0o700)
        os.environ[name] = folder
    # No test reaches the process's own terminal: a device nobody can open, unless a test names its own.
    saved['device'] = approver.DEVICE
    approver.DEVICE = os.path.join(base, 'no-terminal')


def tearDownModule():
    approver.DEVICE = saved.pop('device')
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
    BASES.clear()
    if left:
        raise AssertionError(f'Processes were left: {left}')


class Piped(io.TextIOWrapper):
    """Standard input as a pipe holding `data`."""

    def __init__(self, data: bytes):
        super().__init__(io.BytesIO(data), encoding='utf-8')


class TypedIn(io.StringIO):
    """Standard input as a terminal: never to be read."""

    def isatty(self):
        return True

    def read(self, *args):
        raise AssertionError('A terminal was read for the prompt')


class Case(test_chat_run.LoopCase):
    """A chat a command starts in this process, against the engine of `LoopCase` reached over a socket by a client of
    kind `command`."""

    def setUp(self):
        super().setUp()
        self.folder_of_files = tempfile.mkdtemp(dir=BASES[0])
        self.command_client = test_tool_run.ToolCase.client_of(self, 'command')

    def file(self, name, data) -> str:
        path = os.path.join(self.folder_of_files, name)
        Path(path).write_bytes(data if isinstance(data, bytes) else data.encode())
        return path

    def tureen(self, *argv, stdin=None, screen=None, steps=(), out=None):
        """`tureen ARGV` in this process: (status, standard output, standard error). Standard input is `stdin` (a
        stream, or text piped); with `screen`, standard error is a terminal and the device is `screen`, each of
        `steps` typed once the prompt has appeared one more time."""
        out = out if out is not None else io.StringIO()
        err = Terminal() if screen is not None else io.StringIO()
        stdin = stdin if not isinstance(stdin, (str, bytes, type(None))) else Piped(
            stdin.encode() if isinstance(stdin, str) else stdin or b'')
        failures: list = []

        def drive():
            try:
                for number, step in enumerate(steps, 1):
                    screen.wait_for(AT_PROMPT, number)
                    screen.type(step)
            except BaseException as error:
                failures.append(error)
        thread = threading.Thread(target=drive, daemon=True)
        thread.start()
        device = screen.path if screen is not None else approver.DEVICE
        with patch.object(Service, 'engine', lambda _self: self.command_client), \
                patch.object(approver, 'DEVICE', device), patch.object(sys, 'stdin', stdin), \
                patch.object(sys, 'stdout', out), patch.object(sys, 'stderr', err):
            status = within(self, lambda: cli.main(list(argv), VERSION), screen or Quiet())
        thread.join(WAIT)
        if failures:
            raise failures[0]
        return status, out.getvalue(), err.getvalue()

    def tasks(self) -> list:
        return self.engine.list_tasks({})['tasks']

    def last(self) -> dict:
        tasks = self.tasks()
        self.assertTrue(tasks)
        return tasks[0]

    def request(self, task_id=None) -> dict:
        return self.db.runs.get_run(task_id or self.last()['id'])['request']

    def sent(self, index=-1) -> dict:
        """The last message the host was sent, by the call `index`."""
        return self.calls[index]['messages'][-1]

    def replies(self, *replies):
        self.script += [test_chat_run.answering(*chunks) for chunks in replies]


class Quiet:
    def text(self):
        return ''


class AnswerTests(Case):
    def test_the_answer_streams_to_standard_output_as_it_comes(self):
        gate, seen = threading.Event(), []

        def held(_kwargs):
            yield piece('Partial')
            gate.wait(WAIT)
            yield piece(' answer')
            yield done()
        self.script.append(held)
        out = io.StringIO()

        def watch():
            until(lambda: 'Partial' in out.getvalue(), WAIT, 'The answer did not stream')
            seen.append(out.getvalue())
            gate.set()
        threading.Thread(target=watch, daemon=True).start()
        status, text, err = self.tureen('chat', *MODEL, 'Why is the sky blue?', out=out)
        self.assertEqual((status, text, err), (statuses.OK, 'Partial answer\n', ''))
        self.assertEqual(seen, ['Partial'])
        request = self.request()
        self.assertEqual((request['kind'], request['target']), ('chat', rec.target('a41d', 'one')))
        self.assertEqual(self.engine.get_session({'contextId': self.last()['contextId']})['origin'], 'cli')
        self.assertEqual(self.sent()['content'], 'Why is the sky blue?')

    def test_with_no_stream_the_answer_is_printed_whole_at_the_end(self):
        gate, seen = threading.Event(), []

        def held(_kwargs):
            yield piece('Partial')
            gate.wait(WAIT)
            yield piece(' answer')
            yield done()
        self.script.append(held)
        out, taken = io.StringIO(), threading.Event()
        show = runner.Printer._show

        def shown(printer, kind, event):
            show(printer, kind, event)
            if kind == ev.TEXT_MESSAGE_CONTENT and event.get('delta') == 'Partial':
                taken.set()  # the command has `Partial`, and has done with it what it does

        def watch():
            try:
                if taken.wait(WAIT):
                    seen.append(out.getvalue())
            finally:
                gate.set()
        threading.Thread(target=watch, daemon=True).start()
        with patch.object(runner.Printer, '_show', shown):
            status, text, err = self.tureen('chat', *MODEL, '--no-stream', 'Why?', out=out)
        self.assertEqual((status, text, err), (statuses.OK, 'Partial answer\n', ''))
        self.assertEqual(seen, [''])

    def test_json_prints_the_events_one_a_line(self):
        self.replies([piece('Blue.'), done(3, 2)])
        status, out, err = self.tureen('chat', *MODEL, '--json', 'Why?')
        self.assertEqual(status, statuses.OK)
        events = [json.loads(line) for line in out.splitlines()]
        for event in events:
            validate_event(event)
        self.assertEqual(events[0]['type'], ev.RUN_STARTED)
        self.assertEqual(events[-1]['type'], ev.RUN_FINISHED)
        self.assertIn({'type': ev.TEXT_MESSAGE_CONTENT, 'delta': 'Blue.'},
                      [{key: event[key] for key in ('type', 'delta')} for event in events
                       if event['type'] == ev.TEXT_MESSAGE_CONTENT])
        self.assertEqual(RUN_ID.match(err.splitlines()[0]).group(1), self.last()['id'])

    def test_the_system_prompt_goes_with_the_request(self):
        self.replies([piece('Yes.'), done()])
        status, _out, _err = self.tureen('chat', *MODEL, '--system', 'Be brief.', 'Why?')
        self.assertEqual(status, statuses.OK)
        self.assertEqual(self.request()['system'], 'Be brief.')
        self.assertEqual(self.calls[-1]['messages'][0]['content'], 'Be brief.')


    def test_a_reply_cut_off_as_it_reasoned_is_said_and_ends_with_1(self):
        # WP-241: the chat fails at once, in words, with nothing on standard output; not asked again.
        self.replies(test_chat_run.cut_reply())
        status, out, err = self.tureen('chat', *MODEL, 'Make it executable.')
        words = test_chat_run.HOST_CUT_WORDS + test_chat_run.AS_TEXT
        self.assertEqual((status, out, err), (statuses.FAILED, '', f'tureen: {words}\n'))
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.last()['status']['state'], rec.FAILED)

    def test_a_request_refused_as_too_long_says_the_size_gone_by_and_the_command_that_gives_one(self):
        # WP-324: after the host's own words; none of it with --json; the status as before.
        words = "This model's maximum context length is 8192 tokens. However, you requested 9000 tokens"
        self.engine.update_host({'id': 'a41d', 'name': 'My Host'})
        named = ('--host', 'My Host', '--model', 'one')
        for refusal, size in ((words, '8192'), ('Your input exceeds the context window of this model.', 'N')):
            self.script.append(test_chat_run.broken(message=refusal))
            with patch.object(OllamaProvider, 'capabilities', replace(OllamaProvider.capabilities, context_size=False,
                                                                      running_models=False)):
                status, out, err = self.tureen('chat', *named, 'Tell me.')
            self.assertEqual((status, out, err), (statuses.FAILED, '', f'tureen: {refusal}\n'
                             'tureen: Tureen went by a context of 128000 tokens, which is assumed: the host does not '
                             'say.\ntureen: Set the model’s context size with: tureen settings model --host '
                             f"'My Host' --model one --context-size {size}\n"))
        self.script.append(test_chat_run.broken(message=words))
        status, out, err = self.tureen('chat', *named, '--json', 'Tell me.')
        self.assertEqual(status, statuses.FAILED)
        self.assertNotIn('context size', out + err)
        self.assertNotIn('went by', out + err)
        # Another failure has no such lines.
        self.script.append(test_chat_run.broken(message='The server is on fire.'))
        self.assertEqual(self.tureen('chat', *named, 'Tell me.'),
                         (statuses.FAILED, '', 'tureen: The server is on fire.\n'))

    def test_a_request_the_model_declined_is_said_and_ends_with_1(self):
        # WP-245: what it said before is printed as it came; the words on standard error; not asked again.
        self.script.append(test_chat_run.declined(piece('Part of it')))
        status, out, err = self.tureen('chat', *MODEL, 'Tell me.')
        self.assertEqual((status, out, err),
                         (statuses.FAILED, 'Part of it\n', f'tureen: {test_chat_run.DECLINED}\n'))
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.last()['status']['state'], rec.FAILED)


class PromptTests(Case):
    def test_piped_text_comes_first_then_a_blank_line_then_the_argument(self):
        self.replies([piece('Done.'), done()])
        status, out, _err = self.tureen('chat', *MODEL, 'Summarise it.', stdin='Text from a pipe.\nIts second line.\n')
        self.assertEqual((status, out), (statuses.OK, 'Done.\n'))
        self.assertEqual(self.sent()['content'], 'Text from a pipe.\nIts second line.\n\nSummarise it.')

    def test_piped_text_alone_is_the_prompt(self):
        self.replies([piece('Done.'), done()])
        status, _out, _err = self.tureen('chat', *MODEL, stdin='Only piped.\n')
        self.assertEqual(status, statuses.OK)
        self.assertEqual(self.sent()['content'], 'Only piped.')

    def test_a_terminal_on_standard_input_is_not_read(self):
        self.replies([piece('Done.'), done()])
        status, _out, _err = self.tureen('chat', *MODEL, 'Argument alone.', stdin=TypedIn())
        self.assertEqual(status, statuses.OK)
        self.assertEqual(self.sent()['content'], 'Argument alone.')
        status, out, err = self.tureen('chat', *MODEL, stdin=TypedIn())
        self.assertEqual((status, out, err), (statuses.USAGE, '', 'tureen: Give a prompt: as an argument, on '
                                                                  'standard input, or both.\n'))

    def test_no_prompt_and_input_that_is_not_utf8_are_bad_arguments_and_nothing_is_sent(self):
        status, _out, err = self.tureen('chat', *MODEL, stdin='  \n')
        self.assertEqual((status, err), (statuses.USAGE, 'tureen: Give a prompt: as an argument, on standard input, '
                                                         'or both.\n'))
        status, _out, err = self.tureen('chat', *MODEL, 'Hi', stdin=b'\xff\xfe')
        self.assertEqual(status, statuses.USAGE)
        self.assertTrue(err.startswith('tureen: Standard input is not UTF-8 text: '), err)
        self.assertEqual((self.tasks(), self.chat.call_count), ([], 0))

    def test_a_text_file_goes_after_the_prompt_under_its_name(self):
        self.replies([piece('Read.'), done()])
        path = self.file('notes.txt', 'First note.\n')
        status, _out, _err = self.tureen('chat', *MODEL, '--file', path, 'Read this.')
        self.assertEqual(status, statuses.OK)
        self.assertEqual(self.sent()['content'], 'Read this.\n\nnotes.txt:\nFirst note.\n')

    def test_a_file_that_is_not_text_and_an_image_that_is_not_one_are_refused_before_sending(self):
        binary = self.file('data.bin', b'\x00\xff\xfe\x80')
        status, _out, err = self.tureen('chat', *MODEL, '--file', binary, 'Read this.')
        self.assertEqual((status, err), (statuses.USAGE, f'tureen: {binary} is not UTF-8 text. --file takes text '
                                                         'files; an image goes with --image.\n'))
        # An image is known by its first bytes, never its name.
        for text in (self.file('notes.txt', 'Words.'), self.file('fake.png', 'Words, not a picture.')):
            with self.subTest(path=text):
                status, _out, err = self.tureen('chat', *MODEL, '--image', text, 'Look.')
                self.assertEqual((status, err), (statuses.USAGE, f'tureen: {text} is not a PNG, JPEG, GIF or WebP '
                                                                 'image. --image takes those; a text file goes with '
                                                                 '--file.\n'))
        self.assertEqual((self.tasks(), self.chat.call_count), ([], 0))

    def test_an_image_is_known_by_its_first_bytes(self):
        self.assertEqual(chat.image_type(PNG), 'image/png')
        self.assertEqual(chat.image_type(b'\xff\xd8\xff\xe0rest'), 'image/jpeg')
        self.assertEqual(chat.image_type(b'GIF89a...'), 'image/gif')
        self.assertEqual(chat.image_type(b'RIFF\x00\x00\x00\x00WEBPVP8 '), 'image/webp')
        for data in (b'%PDF-1.7', b'', b'BM', b'RIFF\x00\x00\x00\x00WAVE'):
            self.assertIsNone(chat.image_type(data))
        # A PNG named as text is sent as the PNG it is.
        self.replies([piece('A picture.'), done()])
        path = self.file('picture.txt', PNG)
        status, _out, _err = self.tureen('chat', *MODEL, '--image', path, 'What is this?')
        self.assertEqual(status, statuses.OK)
        message = next(event for _s, event in self.stored(self.last()['id']) if event['type'] == ev.RUN_STARTED)
        sources = [part for part in message['input']['messages'][-1]['content'] if part['type'] != 'text']
        self.assertEqual([part['source']['mimeType'] for part in sources], ['image/png'])

    def test_a_message_over_what_a_request_carries_is_bad_arguments_and_nothing_is_stored(self):
        limit = 4096
        with patch.object(chat, 'send_limit', lambda: limit):
            status, out, err = self.tureen('chat', *MODEL, 'x' * 2000, stdin='y' * 2000)
            self.assertEqual((status, out), (statuses.USAGE, ''))
            self.assertEqual(err, f'tureen: The message is larger than {files.size_words(limit)}, the most one '
                                  'request can carry. Send less text, or fewer or smaller images.\n')
            # Each image's bytes count as they are encoded.
            path = self.file('picture.png', PNG + bytes(3000))
            status, _out, _err = self.tureen('chat', *MODEL, '--image', path, 'Hi')
            self.assertEqual(status, statuses.USAGE)
            self.replies([piece('Short.'), done()])
            status, _out, _err = self.tureen('chat', *MODEL, 'x' * 1000)
            self.assertEqual(status, statuses.OK)
        self.assertEqual(len(self.tasks()), 1)
        self.assertEqual(chat.send_limit(), 16 * 1024 * 1024 - chat.ENVELOPE)

    def test_an_option_given_empty_is_bad_arguments(self):
        for argv, flag in ((('--host', '', '--model', 'one'), '--host'), (('--host', 'Local', '--model', ' '), '--model'),
                           (('--role', ''), '--role'), ((*MODEL, '--continue', ''), '--continue'),
                           ((*MODEL, '--tool', ''), '--tool')):
            with self.subTest(argv=argv):
                status, out, err = self.tureen('chat', *argv, 'Hi')
                self.assertEqual((status, out, err), (statuses.USAGE, '', f'tureen: {flag} cannot be empty.\n'))
        self.replies([piece('Yes.'), done()])
        status, _out, _err = self.tureen('chat', *MODEL, '--system', '', 'Hi')
        self.assertEqual(status, statuses.OK)
        self.assertEqual((self.tasks()[0]['status']['state'], len(self.tasks())), (rec.COMPLETED, 1))

    def test_images_small_and_large_are_sent_with_the_message(self):
        self.replies([piece('Two pictures.'), done()])
        small, large = PNG, PNG + bytes(70_000 * 4)  # the second over the size that rides in the request
        paths = [self.file('small.png', small), self.file('large.png', large)]
        status, out, _err = self.tureen('chat', *MODEL, '--image', paths[0], '--image', paths[1], 'What is this?')
        self.assertEqual((status, out), (statuses.OK, 'Two pictures.\n'))
        sent = self.sent()
        self.assertEqual(sent['content'], 'What is this?')
        self.assertEqual([base64.b64decode(image) for image in sent['images']], [small, large])
        message = next(event for _s, event in self.stored(self.last()['id']) if event['type'] == ev.RUN_STARTED)
        sources = [part for part in message['input']['messages'][-1]['content'] if part['type'] != 'text']
        self.assertEqual([part['source']['mimeType'] for part in sources], ['image/png', 'image/png'])


def answer_details(case):
    """Have the hosts of `case` answer for one model's details with those of its list, as a real one does."""
    catalog = case.context.services.catalog

    def details(connection, name, cancel=None):
        future = Future()
        future.set_result(dict(catalog.models(connection)).get(name))
        return future
    patched = patch.object(catalog, 'request_details', side_effect=details)
    patched.start()
    case.addCleanup(patched.stop)


class DocumentTests(Case):
    """`--document` (WP-253): a PDF, known by its first bytes, read and counted before anything is sent, and sent to
    a model that reads one, as its text to any other (WP-321); a host of `ReadingProvider` whose `reader` does."""

    def setUp(self):
        registered = patch.dict(PROVIDERS, READING)
        registered.start()
        self.addCleanup(registered.stop)
        super().setUp()
        self.db.hosts.add_host('c63f', 'Reading', 'http://127.0.0.1:9', False, provider='reading')
        listed = self.context.services.catalog.models.side_effect
        catalog = patch.object(self.context.services.catalog, 'models', side_effect=lambda connection, cancel=None,
                               refresh=False: [*listed(connection, cancel, refresh),
                                               ('reader', {'capabilities': ['completion', 'vision', 'documents']})])
        catalog.start()
        self.addCleanup(catalog.stop)

    def test_a_pdf_is_sent_with_the_message_as_a_document_beside_an_image(self):
        self.replies([piece('Grey.'), done()])
        paths = [self.file('notes.txt', TWO_PAGES), self.file('picture.png', PNG)]  # a PDF named as text
        status, out, _err = self.tureen('chat', '--host', 'Reading', '--model', 'reader', '--document', paths[0],
                                        '--image', paths[1], 'What colour is the heron?')
        self.assertEqual((status, out), (statuses.OK, 'Grey.\n'))
        sent = self.sent()
        self.assertEqual((sent['content'], sent['documents'], [base64.b64decode(image) for image in sent['images']]),
                         ('What colour is the heron?', [{'data': encoded(), 'pages': 2}], [PNG]))
        message = next(event for _s, event in self.stored(self.last()['id']) if event['type'] == ev.RUN_STARTED)
        sources = [part for part in message['input']['messages'][-1]['content'] if part['type'] != 'text']
        self.assertEqual([part['source']['mimeType'] for part in sources], ['image/png', 'application/pdf'])

    def test_a_file_that_is_no_pdf_a_broken_one_and_one_with_a_password_are_refused_before_sending(self):
        cases = [(self.file('picture.pdf', PNG), '{0} is not a PDF. --document takes PDFs; an image goes with --image.'),
                 (self.file('broken.pdf', BROKEN), '“{0}” cannot be read as a PDF.'),
                 (self.file('locked.pdf', locked()), '“{0}” has a password. Attach a copy without one.')]
        for path, words in cases:
            with self.subTest(path=path):
                status, out, err = self.tureen('chat', '--host', 'Reading', '--model', 'reader', '--document', path,
                                               'Read this.')
                self.assertEqual((status, out, err), (statuses.USAGE, '', 'tureen: ' + words.format(path) + '\n'))
        self.assertEqual((self.tasks(), self.chat.call_count), ([], 0))

    def test_a_turn_on_a_model_that_reads_none_says_once_that_an_earlier_pdf_with_no_text_was_left_out(self):
        self.replies([piece('Grey.'), done()], [piece('Fine.'), done()], [piece('Still.'), done()])
        status, _out, err = self.tureen('chat', '--host', 'Reading', '--model', 'reader', '--document',
                                        self.file('scan.pdf', pdf('')), 'What colour is the heron?')
        self.assertEqual((status, err), (statuses.OK, ''))
        context_id = self.last()['contextId']
        words = 'tureen: Earlier PDFs were left out: this model does not read documents.\n'
        status, out, err = self.tureen('chat', '--continue', context_id, *MODEL, 'And now?')
        self.assertEqual((status, out, err), (statuses.OK, 'Fine.\n', words))
        self.assertFalse(any('documents' in message for message in self.calls[-1]['messages']))
        # A model that reads them is sent them again, and nothing is said.
        status, out, err = self.tureen('chat', '--continue', context_id, '--host', 'Reading', '--model', 'reader',
                                       'Again?')
        self.assertEqual((status, out, err), (statuses.OK, 'Still.\n', ''))

    def test_a_model_that_reads_none_is_sent_the_text_which_standard_error_says(self):
        answer_details(self)
        path = self.file('notes.pdf', TWO_PAGES)
        for argv in (MODEL, ('--host', 'Reading', '--model', 'one')):
            with self.subTest(argv=argv):
                self.replies([piece('Grey.'), done()])
                status, out, err = self.tureen('chat', *argv, '--document', path, 'Read this.')
                self.assertEqual((status, out, err), (
                    statuses.OK, 'Grey.\n', f'tureen: Sending the text of {path}: one reads PDFs as text only.\n'))
                content = self.sent()['content']
                self.assertTrue(content.startswith('[The text of the attached PDF, 2 pages.'), content)
                self.assertTrue(content.endswith('[End of the attached PDF]\n\nRead this.'), content)
                self.assertNotIn('notes', content)

    def test_a_scan_for_a_model_that_reads_none_is_refused_before_anything_is_sent(self):
        answer_details(self)
        good, scan = self.file('notes.pdf', TWO_PAGES), self.file('scan.pdf', pdf('', ''))
        status, out, err = self.tureen('chat', *MODEL, '--document', good, '--document', scan, 'Read these.')
        self.assertEqual((status, out, err), (statuses.USAGE, '', (
            f'tureen: {scan}: This PDF has no text that can be read: it may be a scan. The model one reads PDFs as text '
            'only.\n')))
        self.assertEqual((self.tasks(), self.chat.call_count), ([], 0))


class OpenAIDocumentTests(Host, Case):
    """`--document` on a scripted OpenAI host (WP-319), whose chat models read a PDF."""

    def test_a_pdf_is_sent_as_a_file_under_no_name_of_the_person_s(self):
        self.db.hosts.add_host('f0a1', 'OpenAI', self.url, False, provider='openai_official')
        self.server.replies.append([*answered(0, 'Grey.'), ended()])
        with patch.object(self.context.services.catalog, 'models',
                          side_effect=lambda *_args, **_named: [(NANO, describe({'id': NANO}))]):
            status, out, err = self.tureen('chat', '--host', 'OpenAI', '--model', NANO, '--document',
                                           self.file('birds.pdf', TWO_PAGES), 'What colour is the heron?')
        self.assertEqual((status, out, err), (statuses.OK, 'Grey.\n', ''))
        body, = self.bodies()
        self.assertEqual(body['input'], [{'role': 'user', 'content': [
            {'type': 'input_file', 'filename': 'document.pdf', 'file_data': 'data:application/pdf;base64,' + encoded()},
            {'type': 'input_text', 'text': 'What colour is the heron?'}]}])
        self.assertNotIn('birds', json.dumps(body))


class GatewayDocumentTests(GatewayHost, Case):
    """`--document` on each scripted gateway (WP-320): sent to a model whose list entry says it reads files, and as its
    text to one whose entry does not."""

    def test_a_pdf_is_sent_to_a_model_that_lists_files_and_as_text_to_one_that_does_not(self):
        path = self.file('birds.pdf', TWO_PAGES)
        for kind in GATEWAYS:
            host = self.gateway(kind)
            answer_details(self)
            reader, *others = self.MODELS[kind]
            with self.subTest(kind=kind):
                self.server.replies[:] = [self.answer_of()]
                self.assertEqual(self.tureen('chat', '--host', host, '--model', reader, '--document', path,
                                             'What colour is the heron?'), (statuses.OK, 'Grey.\n', ''))
                body, = self.bodies()
                self.assertEqual(body['messages'], [
                    {'role': 'user', 'content': self.content('What colour is the heron?', TWO_PAGES)}])
                self.assertNotIn('birds', json.dumps(body))
            for model in others:
                with self.subTest(kind=kind, model=model):
                    self.server.replies[:] = [self.answer_of()]
                    status, out, err = self.tureen('chat', '--host', host, '--model', model, '--document', path, 'Read.')
                    self.assertEqual((status, out, err), (
                        statuses.OK, 'Grey.\n', f'tureen: Sending the text of {path}: {model} reads PDFs as text only.\n'))
                    message, = self.bodies()[-1]['messages']
                    self.assertTrue(message['content'].endswith('[End of the attached PDF]\n\nRead.'), message)


class SchemaTests(Case):
    def schema(self, value=SCHEMA) -> str:
        return self.file('schema.json', json.dumps(value))

    def test_a_reply_that_fits_is_printed_and_ends_with_0(self):
        self.replies([piece('{"a": 1}'), done()])
        status, out, err = self.tureen('chat', *MODEL, '--schema', self.schema(), 'A number.')
        self.assertEqual((status, out, err), (statuses.OK, '{"a": 1}\n', ''))
        self.assertEqual(self.calls[-1]['format'], SCHEMA)
        self.assertEqual(self.request()['format'], SCHEMA)

    def test_a_reply_that_does_not_fit_is_printed_and_ends_with_1(self):
        self.replies([piece('{"a": "x"}'), done()])
        status, out, err = self.tureen('chat', *MODEL, '--schema', self.schema(), 'A number.')
        self.assertEqual((status, out), (statuses.FAILED, '{"a": "x"}\n'))
        self.assertEqual(err, "tureen: The reply does not fit the schema at /a: 'x' is not of type 'integer'\n")
        self.replies([piece('Not JSON at all'), done()])
        status, out, err = self.tureen('chat', *MODEL, '--schema', self.schema(), 'A number.')
        self.assertEqual((status, out), (statuses.FAILED, 'Not JSON at all\n'))
        self.assertTrue(err.startswith('tureen: The reply is not JSON: '), err)

    def test_a_schema_that_is_not_a_json_object_is_bad_arguments_and_nothing_is_sent(self):
        for text, said in (('{"type": ', 'is not JSON: '), ('[1, 2]', 'is not a JSON object.')):
            with self.subTest(text=text):
                path = self.file('bad.json', text)
                status, _out, err = self.tureen('chat', *MODEL, '--schema', path, 'A number.')
                self.assertEqual(status, statuses.USAGE)
                self.assertTrue(err.startswith(f'tureen: The schema in {path} {said}'), err)
        self.assertEqual((self.tasks(), self.chat.call_count), ([], 0))

    def test_a_schema_nested_too_deep_is_bad_arguments(self):
        deep: dict = {'type': 'object'}
        for _level in range(chat.SCHEMA_DEPTH):
            deep = {'type': 'object', 'properties': {'a': deep}}
        path = self.schema(deep)
        status, _out, err = self.tureen('chat', *MODEL, '--schema', path, 'A number.')
        self.assertEqual((status, err), (statuses.USAGE, f'tureen: The schema in {path} nests too deep.\n'))
        self.assertFalse(chat.too_deep({'a': [[{}]]}, 4))
        self.assertTrue(chat.too_deep({'a': [[{}]]}, 3))
        self.assertEqual((self.tasks(), self.chat.call_count), ([], 0))

    def test_a_schema_that_is_no_json_schema_is_refused_by_the_daemon_before_any_host_is_asked(self):
        path = self.schema({'type': 'no such type'})
        status, out, err = self.tureen('chat', *MODEL, '--schema', path, 'A number.')
        self.assertEqual((status, out), (statuses.USAGE, ''))
        self.assertTrue(err.startswith('tureen: Invalid schema: '), err)
        said = self.last()['status']
        self.assertEqual((said['state'], said['message'].get('metadata')), (rec.REJECTED, None))
        self.assertEqual(self.chat.call_count, 0)
        path = self.schema({'$ref': '#/$defs/missing'})
        status, _out, err = self.tureen('chat', *MODEL, '--schema', path, 'A number.')
        self.assertEqual(status, statuses.USAGE)
        self.assertTrue(err.startswith('tureen: Unresolved schema reference: '), err)
        self.assertEqual(self.chat.call_count, 0)

    def test_without_no_stream_and_with_json_the_reply_is_checked(self):
        for argv in (('--no-stream',), ('--json',)):
            with self.subTest(argv=argv):
                self.replies([piece('{"a": 1}'), done()], [piece('{"a": "x"}'), done()])
                status, _out, err = self.tureen('chat', *MODEL, *argv, '--schema', self.schema(), 'A number.')
                self.assertEqual(status, statuses.OK, err)
                status, _out, err = self.tureen('chat', *MODEL, *argv, '--schema', self.schema(), 'A number.')
                self.assertEqual(status, statuses.FAILED)
                self.assertEqual(err.splitlines()[-1], "tureen: The reply does not fit the schema at /a: 'x' is not "
                                                       "of type 'integer'")

    def test_a_chat_that_completes_with_no_reply_checked_ends_with_1(self):
        self.db.settings.set('limits.chat_tool_rounds', 1)
        # Both replies call tools: the chat completes at the limit with no reply checked.
        self.replies([piece(calls=[call('kit_read', key='a')]), done()],
                     [piece(calls=[call('kit_read', key='b')]), done()])
        status, _out, err = self.tureen('chat', *MODEL, '--tool', 'kit_read', '--yes', 'read', '--schema',
                                        self.schema(), 'Read twice.')
        self.assertEqual(status, statuses.FAILED, err)
        self.assertIn('tureen: Stopped after 1 round of tool calls.\n', err)
        self.assertEqual(err.splitlines()[-1], 'tureen: The chat ended with no reply to check against the schema.')
        self.assertEqual(self.last()['status']['state'], rec.COMPLETED)

    def test_a_subagent_s_reply_and_an_earlier_reply_leave_no_check(self):
        made = runner.Runner.__new__(runner.Runner)
        printer = runner.Printer.__new__(runner.Printer)
        printer.validation, printer._replies, printer.calls, printer.refusal = None, set(), {}, None
        made.printer = printer
        valid = {ev.TUREEN: {'validation': {'status': 'valid'}}}

        def end(message_id, **extra):
            printer._track(ev.TEXT_MESSAGE_END, {'type': ev.TEXT_MESSAGE_END, 'messageId': message_id,
                                                 'metadata': valid, **extra})
        printer._track(ev.TEXT_MESSAGE_START, {'type': ev.TEXT_MESSAGE_START, 'messageId': 'm1', 'role': 'assistant'})
        end('m1')
        self.assertEqual(made.validation, {'status': 'valid'})
        # A subagent's message neither clears nor gives the check.
        printer._track(ev.TEXT_MESSAGE_START, {'type': ev.TEXT_MESSAGE_START, 'messageId': 's1', 'role': 'assistant',
                                               'subagentRunId': 'x'})
        printer.validation = None
        end('s1', subagentRunId='x')
        self.assertIsNone(made.validation)
        # The agent's next message clears the last one's: an end with none leaves none.
        printer.validation = {'status': 'valid'}
        printer._track(ev.TEXT_MESSAGE_START, {'type': ev.TEXT_MESSAGE_START, 'messageId': 'm2', 'role': 'assistant'})
        self.assertIsNone(made.validation)
        printer._track(ev.TEXT_MESSAGE_END, {'type': ev.TEXT_MESSAGE_END, 'messageId': 'm2'})
        self.assertIsNone(made.validation)


class ContinueTests(Case):
    def test_a_new_turn_in_a_session_a_command_made(self):
        self.replies([piece('Blue.'), done()], [piece('Because of the air.'), done()])
        status, _out, _err = self.tureen('chat', *MODEL, '--system', 'Be brief.', 'What colour is the sky?')
        self.assertEqual(status, statuses.OK)
        first = self.last()
        status, out, _err = self.tureen('chat', '--continue', first['contextId'], 'Why?')
        self.assertEqual((status, out), (statuses.OK, 'Because of the air.\n'))
        second = self.last()
        self.assertEqual(second['contextId'], first['contextId'])
        self.assertNotEqual(second['id'], first['id'])
        # The session's model and system prompt, and what was said before, go with the new turn.
        self.assertEqual((self.request()['target'], self.request()['system']), (rec.target('a41d', 'one'), 'Be brief.'))
        self.assertEqual([message['content'] for message in self.calls[-1]['messages']],
                         ['Be brief.', 'What colour is the sky?', 'Blue.', 'Why?'])

    def test_a_new_turn_in_a_session_the_window_made(self):
        self.replies([piece('Blue.'), done()], [piece('Air.'), done()])
        task = self.made('What colour is the sky?', settings=self.settings(model='two'))
        context_id = task['contextId']
        self.assertEqual(self.engine.get_session({'contextId': context_id})['origin'], 'window')
        status, out, _err = self.tureen('chat', '--continue', context_id, 'Why?')
        self.assertEqual((status, out), (statuses.OK, 'Air.\n'))
        self.assertEqual(self.last()['contextId'], context_id)
        self.assertEqual(self.request()['target'], rec.target('a41d', 'two'))
        self.assertEqual(self.engine.get_session({'contextId': context_id})['origin'], 'window')
        # A model option names the turn's model in place of the session's.
        self.replies([piece('Still air.'), done()])
        status, _out, _err = self.tureen('chat', *MODEL, '--continue', context_id, 'Sure?')
        self.assertEqual((status, self.request()['target']), (statuses.OK, rec.target('a41d', 'one')))

    def test_a_new_turn_in_a_chat_compacted_goes_by_the_last_turn_and_from_the_summary(self):
        filled = 'lorem ipsum ' * 300
        settings = self.settings(model='two', system='Be brief.')
        self.replies([piece('Blue. ' + filled), done()], [piece('Air. ' + filled), done()], [piece('No.'), done()],
                     [piece('The sky is blue.'), done()], [piece('At night.'), done()])
        first = self.made('What colour is the sky? ' + filled, settings=settings)
        context_id = first['contextId']
        self.made('Why?', context_id, settings)
        self.made('Always?', context_id, settings)
        made = self.engine.compact_session({'contextId': context_id})
        self.reach(made['taskId'], *rec.TERMINAL)
        self.assertEqual(self.last()['id'], made['taskId'])
        status, out, err = self.tureen('chat', '--continue', context_id, 'When not?')
        self.assertEqual((status, out), (statuses.OK, 'At night.\n'), err)
        self.assertEqual((self.request()['kind'], self.request()['target'], self.request()['system']),
                         ('chat', rec.target('a41d', 'two'), 'Be brief.'))
        sent = [message['content'] for message in self.calls[-1]['messages']]
        self.assertEqual((sent[0], sent[2:]), ('Be brief.', ['Always?', 'No.', 'When not?']))
        self.assertIn('The sky is blue.', sent[1])

    def test_an_unknown_session_and_one_that_is_no_chat_are_bad_arguments(self):
        status, out, err = self.tureen('chat', '--continue', 'no-such-session', 'Why?')
        self.assertEqual((status, out, err), (statuses.USAGE, '', 'tureen: There is no session no-such-session.\n'))
        status, _out, _err = self.tureen('tools', 'call', 'kit_read', '--args', '{"key": "k"}')
        self.assertEqual(status, statuses.OK)
        context_id = self.last()['contextId']
        status, _out, err = self.tureen('chat', '--continue', context_id, 'Why?')
        self.assertEqual((status, err), (statuses.USAGE, f'tureen: The session {context_id} is not a chat, so a '
                                                         'chat turn cannot be added to it.\n'))
        self.assertEqual(self.chat.call_count, 0)

    def test_a_session_whose_run_has_not_ended_is_refused_with_1(self):
        gate = threading.Event()

        def held(_kwargs):
            yield piece('Partial')
            gate.wait(WAIT)
            yield done()
        self.script.append(held)
        task = self.send('Hold on.')
        self.addCleanup(gate.set)
        until(lambda: self.state(task['id']) == rec.WORKING, WAIT)
        status, out, err = self.tureen('chat', '--continue', task['contextId'], 'And?')
        self.assertEqual((status, out), (statuses.FAILED, ''))
        self.assertEqual(err, f'tureen: The session {task["contextId"]} has a run that has not ended. Wait for it to '
                              'end, or stop it, then try again.\n')
        self.assertEqual(len(self.tasks()), 1)
        gate.set()
        self.reach(task['id'], *rec.TERMINAL)

    def test_a_session_that_changed_after_the_check_is_said_in_the_same_words(self):
        """The check before sending found the session free; by the request, a run had started, or the session was
        deleted: the daemon's refusal (its `data.reason`) is said as the check says it, with its status."""
        gate = threading.Event()

        def held(_kwargs):
            yield piece('Partial')
            gate.wait(WAIT)
            yield done()
        self.script.append(held)
        task = self.send('Hold on.')
        self.addCleanup(gate.set)
        until(lambda: self.state(task['id']) == rec.WORKING, WAIT)
        context_id = task['contextId']
        with patch.object(chat, 'last_turn', lambda _service, _id: {}):
            status, out, err = self.tureen('chat', *MODEL, '--continue', context_id, 'And?')
        self.assertEqual((status, out), (statuses.FAILED, ''))
        self.assertEqual(err, f'tureen: The session {context_id} has a run that has not ended. Wait for it to end, '
                              'or stop it, then try again.\n')
        gate.set()
        self.reach(task['id'], *rec.TERMINAL)
        self.engine.delete_session({'contextId': context_id})
        with patch.object(chat, 'last_turn', lambda _service, _id: {}):
            status, out, err = self.tureen('chat', *MODEL, '--continue', context_id, 'And?')
        self.assertEqual((status, out, err), (statuses.USAGE, '', f'tureen: There is no session {context_id}.\n'))
        self.assertEqual(self.tasks(), [])


NETWORK_CALL = call('kit_network', url='https://a.example/')


class ToolTests(Case):
    def fetch_replies(self):
        self.replies([piece(calls=[NETWORK_CALL]), done()], [piece('Fetched.'), done()])

    def test_a_call_the_model_makes_is_asked_about_on_the_terminal(self):
        self.fetch_replies()
        screen = Screen(self)
        status, out, err = self.tureen('chat', *MODEL, '--tool', 'kit_network', 'Fetch it.', screen=screen,
                                       steps=(b'y\n',))
        self.assertEqual((status, out, err), (statuses.OK, 'Fetched.\n', ''))
        self.assertIn('Tool: kit_network', screen.text())
        self.assertIn('Answered: yes, once.', screen.text())
        self.assertEqual(resumed([{'event': event} for _s, event in self.stored(self.last()['id'])]),
                         [[policy.ALLOW_ONCE]])
        self.assertEqual(len(self.kit['kit_network'].calls), 1)
        self.assertEqual((self.request()['toolNames'], self.request()['canAnswer']), (['kit_network'], True))

    def test_with_no_terminal_the_call_is_refused_the_chat_completes_and_the_yes_class_is_named(self):
        self.fetch_replies()
        status, out, err = self.tureen('chat', *MODEL, '--tool', 'kit_network', 'Fetch it.')
        self.assertEqual((status, out), (statuses.OK, 'Fetched.\n'))
        self.assertEqual(self.kit['kit_network'].calls, [])
        last = err.splitlines()[-1]
        self.assertTrue(last.startswith('tureen: kit_network'), err)
        self.assertIn('needs to be asked about, and there is no terminal here to ask on. --yes network would allow '
                      'it for this command', last)
        self.assertNotIn('canAnswer', self.request())

    def test_with_yes_the_call_runs_unasked(self):
        self.fetch_replies()
        status, out, err = self.tureen('chat', *MODEL, '--tool', 'kit_network', '--yes', 'network', 'Fetch it.')
        self.assertEqual((status, out, err), (statuses.OK, 'Fetched.\n', ''))
        self.assertEqual(len(self.kit['kit_network'].calls), 1)
        self.assertEqual(self.request()['yes'], ['network'])

    def test_the_round_limit_s_note_is_said_on_standard_error(self):
        self.db.settings.set('limits.chat_tool_rounds', 1)
        self.replies([piece(calls=[call('kit_read', key='a')]), done()],
                     [piece(calls=[call('kit_read', key='b')]), done()])
        status, _out, err = self.tureen('chat', *MODEL, '--tool', 'kit_read', '--yes', 'read', 'Read twice.')
        self.assertEqual(status, statuses.OK, err)
        self.assertIn('tureen: Stopped after 1 round of tool calls.\n', err)
        self.assertEqual(self.kit['kit_read'].calls, [{'key': 'a'}])

    def test_an_unknown_tool_and_a_model_that_cannot_call_tools_are_refused_before_sending(self):
        status, out, err = self.tureen('chat', *MODEL, '--tool', 'no_such_tool', 'Hi')
        self.assertEqual((status, out, err), (statuses.USAGE, '', 'tureen: There is no tool named no_such_tool. '
                                                                  'tureen tools list gives the tools.\n'))
        with patch.object(OllamaProvider, 'capabilities', replace(OllamaProvider.capabilities, tools=False)), \
                provider_patch('show_model', return_value={'capabilities': ['completion']}):
            status, out, err = self.tureen('chat', *MODEL, '--tool', 'kit_read', 'Hi')
        self.assertEqual((status, out, err), (statuses.USAGE, '', 'tureen: one cannot call tools, so --tool cannot '
                                                                  'be given for it.\n'))
        self.assertEqual((self.tasks(), self.chat.call_count), ([], 0))


class ModelTests(Case):
    def resolve(self, params, client=None):
        return (client or self.command_client).resolve_model(params)

    def test_a_host_by_its_id_name_or_short_name_and_a_role_bound_or_not(self):
        self.db.settings.set_short_name('a41d', 'loc')
        for host in ('a41d', 'Local', 'local', 'loc'):
            with self.subTest(host=host):
                self.assertEqual(self.resolve({'model': {'host': host, 'name': 'one'}}),
                                 {'hostId': 'a41d', 'model': 'one'})
        self.db.settings.bind_role('writer', 'a41d', 'two')
        self.assertEqual(self.resolve({'role': 'writer'}), {'hostId': 'a41d', 'model': 'two'})
        # A marked client may ask it: the call only reads.
        marked = test_tool_run.ToolCase.client_of(self, 'command', marked=True)
        self.assertEqual(self.resolve({'role': 'writer'}, marked), {'hostId': 'a41d', 'model': 'two'})
        refused = {'model': {'host': 'Nowhere', 'name': 'one'}}
        for params, said in ((refused, 'There is no host named Nowhere.'),
                             ({'role': 'nobody'}, 'There is no role named nobody.'),
                             ({'role': 'judge'}, 'The role judge is not a role for chatting.'),
                             ({'role': 'writer', 'kind': 'decision'}, 'The role writer is not a role for deciding.'),
                             ({'role': 'writer', 'kind': 'image'}, 'The role writer is not a role for making images.')):
            with self.subTest(params=params), self.assertRaises(InvalidParamsError) as raised:
                self.resolve(params)
            self.assertEqual(str(raised.exception), said)
        self.db.settings.unbind_role('writer')
        with self.assertRaises(InvalidParamsError) as raised:
            self.resolve({'role': 'writer'})
        self.assertEqual(str(raised.exception), 'The role writer is not bound to a model.')
        self.db.hosts.add_host('c63f', 'local', 'http://127.0.0.1:10', False)
        with self.assertRaises(InvalidParamsError) as raised:
            self.resolve({'model': {'host': 'Local', 'name': 'one'}})
        self.assertEqual(str(raised.exception), 'More than one host is named Local. Name one by its id: a41d, c63f.')

    def test_the_chat_names_its_model_by_role_and_an_unknown_host_is_bad_arguments(self):
        self.db.settings.bind_role('writer', 'a41d', 'two')
        self.replies([piece('Written.'), done()])
        status, out, _err = self.tureen('chat', '--role', 'writer', 'Write.')
        self.assertEqual((status, out, self.request()['target']), (statuses.OK, 'Written.\n', rec.target('a41d', 'two')))
        before = len(self.tasks())
        status, out, err = self.tureen('chat', '--host', 'Nowhere', '--model', 'one', 'Hi')
        self.assertEqual((status, out, err), (statuses.USAGE, '', 'tureen: There is no host named Nowhere.\n'))
        self.assertEqual(len(self.tasks()), before)

    def test_a_model_not_allowed_is_refused_with_3_and_the_rejection_says_why(self):
        settings = self.db.settings
        for row in settings.allowed_models('cli'):
            settings.remove_allowed_model('cli', row['host_id'], row['model'])
        settings.add_allowed_model('cli', 'b52e', None)
        status, out, err = self.tureen('chat', *MODEL, 'Hi')
        self.assertEqual((status, out, err), (statuses.REFUSED, '', 'tureen: This model is not allowed.\n'))
        said = self.last()['status']
        self.assertEqual(said['state'], rec.REJECTED)
        self.assertEqual(said['message']['metadata'], {rec.EXT: {'code': 'refused'}})
        self.assertEqual(self.chat.call_count, 0)

    def test_a_role_bound_to_a_model_not_allowed_is_resolved_and_the_chat_refused_with_3(self):
        settings = self.db.settings
        settings.bind_role('writer', 'a41d', 'two')
        for row in settings.allowed_models('cli'):
            settings.remove_allowed_model('cli', row['host_id'], row['model'])
        settings.add_allowed_model('cli', 'b52e', None)
        # The call answers the binding as the table has it; the run's policy refuses the model, with its code.
        self.assertEqual(self.resolve({'role': 'writer'}), {'hostId': 'a41d', 'model': 'two'})
        self.assertIsNone(settings.resolve_role('writer', 'cli').value)  # the tools' path still checks it
        status, out, err = self.tureen('chat', '--role', 'writer', 'Hi')
        self.assertEqual((status, out, err), (statuses.REFUSED, '', 'tureen: This model is not allowed.\n'))
        self.assertEqual(self.chat.call_count, 0)

    def test_a_rejection_read_back_later_still_gives_3(self):
        settings = self.db.settings
        for row in settings.allowed_models('cli'):
            settings.remove_allowed_model('cli', row['host_id'], row['model'])
        settings.add_allowed_model('cli', 'b52e', None)
        status, _out, _err = self.tureen('chat', *MODEL, 'Hi')
        self.assertEqual(status, statuses.REFUSED)
        task = self.last()
        # As a follower reads it (`GetTask`), over the socket.
        read = RunReader(task['id'])
        status_ = self.command_client.get_task({'id': task['id']})['status']
        read.know_task(status_['state'], None, status_.get('message'))
        fields = read.root.fields
        self.assertEqual((fields['taskState'], fields['statusCode']), (rec.REJECTED, 'refused'))
        self.assertEqual(runner.status_of(fields['taskState'], fields['statusCode']), statuses.REFUSED)
        # As a session's page folds it (`sessions/read`).
        runs = self.engine.read_session({'contextId': task['contextId']})['runs']
        folded = SessionReader.fold(runs)[0].root.fields
        self.assertEqual((folded['taskState'], folded['statusCode']), (rec.REJECTED, 'refused'))
        # A rejection without the code, as before it was given one, is bad arguments.
        read = RunReader(task['id'])
        read.know_task(rec.REJECTED, None, {**status_['message'], 'metadata': None})
        self.assertEqual(runner.status_of(rec.REJECTED, read.root.fields['statusCode']), statuses.USAGE)

    def test_a_rejection_without_a_refusal_s_code_stays_2(self):
        self.assertEqual(runner.status_of(rec.REJECTED), statuses.USAGE)
        self.assertEqual(runner.status_of(rec.REJECTED, 'refused'), statuses.REFUSED)


def reply_begun(child) -> str:
    """What the child printed on standard output until its reply's first words (`Partial`), within the deadline."""
    end, made = time.monotonic() + WAIT, b''
    fd = child.process.stdout.fileno()
    while b'Partial' not in made:
        left = end - time.monotonic()
        if left <= 0:
            raise AssertionError(f'The reply did not begin: {made!r}')
        if select.select([fd], [], [], left)[0]:
            piece = os.read(fd, 4096)
            if not piece:
                raise AssertionError(f'Standard output closed: {made!r}')
            made += piece
    return made.decode()


class StopTests(unittest.TestCase):
    """Ctrl+C mid-reply, sent to a command run as a child against `daemon_child.py --app`, by its process id."""

    def setUp(self):
        self.base = tempfile.mkdtemp(dir=BASES[0])
        self.runtime = os.path.join(self.base, 'r')
        self.data = os.path.join(self.base, 'd')
        self.addCleanup(self.end_processes)

    def end_processes(self):
        end = time.monotonic() + WAIT
        while ours(self.base) and time.monotonic() < end:
            time.sleep(0.1)
        left = ours(self.base)
        for pid in left:
            signal_exactly(pid, self.base)
        self.assertEqual(left, [], 'processes were left')

    def options(self):
        return {'runtime': self.runtime, 'data': self.data,
                'command': [sys.executable, str(CHILD), '--app', '--grace', '2']}

    def test_ctrl_c_mid_reply_stops_the_run_and_ends_with_130(self):
        client = attached(VERSION, self.runtime, self.data, self.options()['command'], kind='window')
        self.addCleanup(client.close)
        child = CommandChild(self, ['chat', '--model', 'test', '--json', 'Hello?'])
        task_id = RUN_ID.match(child.line()).group(1)
        before = reply_begun(child)  # its first words are printed: the model has begun, and waits at its gate
        child.signal(signal.SIGINT)
        status, out, err = child.wait()
        out = before + out
        self.assertEqual((status, err), (statuses.INTERRUPTED, 'tureen: Stopped\n'))
        self.assertEqual(client.get_task({'id': task_id})['status']['state'], rec.CANCELED)
        events = [json.loads(line) for line in out.splitlines()]
        self.assertIn('Partial', [event.get('delta') for event in events])
        self.assertEqual((events[-1]['type'], events[-1]['outcome']['type']), (ev.RUN_FINISHED, 'cancelled'))


class ParserTests(unittest.TestCase):
    def test_the_prompt_is_the_argument_and_the_files_after_a_blank_line_each(self):
        self.assertEqual(chat.prompt_of('Ask.', 'Piped.\r\n\n', ['a.txt:\nA']), 'Piped.\n\nAsk.\n\na.txt:\nA')
        self.assertEqual(chat.prompt_of(None, '', []), '')


if __name__ == '__main__':
    unittest.main()
