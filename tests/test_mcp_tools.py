"""Outside MCP servers' tools in the registry (step 6, WP-154), against the scripted server (`mcp_server_script.py`):
the registry replacing and removing a source and leaving one unfit tool out by itself; `server__tool` names, rewritten,
cut and made unique, called by the server's own name; a model's `server.tool` read as `server__tool`; only the tools
of a server that is on, accepted as they are now and not switched off registered, from the kept list as the engine
opens; a call through the engine whose text, image and error come back as Tureen's, its progress in the run's log, its
cancel sent as the protocol's; an idle connection ended and opened again by the next call; a server switched off or
removed ended, its waiting call failing in words; the typed calls run unasked under the policy (decision 6 of step 6,
`test_mcp_policy` has the rest). In process, over a holder of connections of the test's own; and, in a daemon of
the tests' own, `tureen tools list` and a typed `tureen tools call` over stdio in each form and over HTTP, a tool not
marked read-only among them, while an MCP client of Tureen's own lists and calls none of them.

The waits are generous where a slow machine must start Python in time. Every server ends by itself at its script's
`life`; the tests end their connections and look at the end that no process of theirs is left. Every listener is on
127.0.0.1."""
import base64
import json
import os
import re
import sys
import tempfile
import time
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

import test_daemon
from engine_kind import until
from mcp_client import McpClient
from src import flatpak, tool_run
from src.database import DatabaseManager
from src.engine import events as ev
from src.engine import records as rec
from src.engine import servers as server_calls
from src.engine.errors import ClientNotPermittedError, EngineError
from src.mcp import client
from src.tools import ToolRegistry, ToolResult, contain
from src.tools.types import RESULT_BYTES, how_to_read
from src.tools import mcp as outside
from src.tools.registry import InvalidTool
from src.tools.types import NETWORK, WRITE, ToolContext
from test_mcp_client_forms import tool
from test_mcp_client_http import Harness
from test_cli import run as run_main
from test_mcp_client_stdio import ENDING, LIFE, SCRIPT, STARTED, gone
from test_tool_run import ToolCase, in_process, ours
from skill_kit import BUILT_IN
from tool_kit import KitTool
from host_kit import MemoryKeys

WAIT = 30.0
PNG = b'\x89PNG\r\n\x1a\n' + bytes(24)
READ_ONLY = {'readOnlyHint': True}
LONG = 'a_very_long_tool_name_that_a_server_may_well_give_' * 2  # 100 characters
TOOLS = [tool('echo', 'Says it back.', annotations=READ_ONLY),
         tool('picture', 'Draws.', annotations=READ_ONLY),
         tool('fail', 'Fails.', annotations=READ_ONLY),
         tool('files.read', 'Reads a file.', annotations=READ_ONLY),
         tool(LONG, 'Has a long name.', annotations=READ_ONLY),
         tool('change', 'Changes something.'),
         tool('wait', 'Waits.', annotations=READ_ONLY),
         tool('slow', 'Says how far it is.', annotations=READ_ONLY),
         dict(tool('bad', 'Its schema points nowhere.', annotations=READ_ONLY),
              inputSchema={'type': 'object', 'properties': {'x': {'$ref': '#/$defs/nowhere'}}})]
CALLS = {'echo': {'result': {'content': [{'type': 'text', 'text': 'echoed'}], 'structuredContent': {'said': 'echoed'}}},
         'picture': {'result': {'content': [{'type': 'image', 'data': base64.b64encode(PNG).decode(),
                                             'mimeType': 'image/png'},
                                            {'type': 'text', 'text': 'A picture.'}]}},
         'fail': {'result': {'content': [{'type': 'text', 'text': 'Nothing is there.'}], 'isError': True}},
         'files.read': {'result': {'content': [{'type': 'text', 'text': 'read by its real name'}]}},
         LONG: {'result': {'content': [{'type': 'text', 'text': 'long, by its real name'}]}},
         'change': {'result': {'content': [{'type': 'text', 'text': 'changed'}]}},
         'wait': {'hang': True},
         'slow': {'progress': [{'progress': 1, 'total': 2, 'message': 'half way'}], 'delay': 0.2,
                  'result': {'content': [{'type': 'text', 'text': 'done'}]}}}
# A page as text and as data, the text written with another order of keys and other white space.
PAGE = {'title': 'Heron', 'rows': [{'id': 1, 'on': True, 'note': None}, {'id': 2.5, 'on': False, 'note': 'reeds'}]}
PAGE_TEXT = json.dumps({key: PAGE[key] for key in ('rows', 'title')}, indent=4)
ACCEPTED = ['echo', 'picture', 'fail', 'files.read', LONG, 'change', 'wait', 'slow', 'bad']
LONG_NAME = 'scripted__' + LONG[:54]


def tearDownModule():
    end = time.monotonic() + LIFE + 5
    while time.monotonic() < end and not all(gone(pid) for pid in STARTED):
        time.sleep(0.1)
    left = [pid for pid in STARTED if not gone(pid)]
    assert not left, f'Processes left running: {left}'
    test_daemon.tearDownModule()


def compact(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def script_of(record: str, **more) -> dict:
    return dict({'life': LIFE, 'record': record, 'tools': TOOLS, 'calls': CALLS}, **more)


class Holder(client.Servers):
    """The daemon's holder of connections, as the tests make it: each connection it made kept, to be seen ended."""

    def __init__(self, *args, **options):
        super().__init__(*args, **options)
        self.made: list = []

    def _made(self, server, seconds):
        made = super()._made(server, seconds)
        self.made.append(made)
        return made

    def trial(self, server, secrets=None, signs_as=None):
        made = super().trial(server, secrets, signs_as)
        self.made.append(made)
        return made

    def started(self, server_id: str):
        """The server's connection now running, or None."""
        found = self._live.get(server_id)
        return found if found is not None and found.alive else None


# The registry and the names, alone.

class Plain(KitTool):
    def __init__(self, name, schema=None):
        super().__init__()
        self.name, self.title, self.description = name, name, 'A tool.'
        self.input_schema = schema or {'type': 'object', 'properties': {}}

    def risk(self, args, ctx):
        return 'read'

    def run(self, args, ctx, cancel):
        return ToolResult(summary=self.name)


class Outside(Plain):
    """A tool as an outside server's is registered, alone."""

    def __init__(self, server, real, name):
        super().__init__(name)
        self.server_id, self.server_name, self.real_name = 'id-' + server, server, real


class RegistryTests(unittest.TestCase):
    def test_a_source_is_replaced_whole_one_unfit_tool_left_out_by_itself_and_removed(self):
        registry = ToolRegistry()
        registry.register('own', [Plain('own_tool')])
        bad = Plain('two', {'type': 'object', 'properties': {'x': {'$ref': '#/$defs/nowhere'}}})
        left = registry.replace('mcp:a', [Plain('one'), bad, Plain('one'), Plain('own_tool'), Plain('bad name')])
        self.assertEqual(sorted(left), ['bad name', 'one', 'own_tool', 'two'])
        self.assertEqual((left['one'][0], left['own_tool'][0], left['two'][0], left['bad name'][0]),
                         ('taken', 'taken', 'unfit', 'unfit'))
        self.assertIn('twice', left['one'][1])
        self.assertIn('already registered', left['own_tool'][1])
        self.assertEqual(registry.names('mcp:a'), ['one'])
        # Replaced: what it had goes, what it now gives comes.
        self.assertEqual(registry.replace('mcp:a', [Plain('three')]), {})
        self.assertEqual(registry.names(), ['own_tool', 'three'])
        self.assertIsNone(registry.get('one'))
        self.assertTrue(registry.remove('mcp:a'))
        self.assertFalse(registry.remove('mcp:a'))
        self.assertEqual(registry.names(), ['own_tool'])
        # Tureen's own sources stay all or nothing.
        with self.assertRaises(InvalidTool):
            registry.register('again', [Plain('four'), bad])
        self.assertEqual(registry.names(), ['own_tool'])

    def test_a_model_s_server_dot_tool_is_the_set_s_tool_of_that_server_and_own_name(self):
        registry = ToolRegistry()
        # One server's `a_b` and `a.b`, registered as the kept list named them; and a tool of Tureen's own.
        registry.replace('mcp:a', [Outside('srv', 'a_b', 'srv__a_b'), Outside('srv', 'a.b', 'srv__a_b_2'),
                                   Outside('srv', 'files.read', 'srv__files_read')])
        registry.register('own', [Plain('srv__other')])
        tools = registry.tool_set(['srv__a_b', 'srv__a_b_2', 'srv__files_read', 'srv__other'])
        for written, meant in (('srv.a_b', 'srv__a_b'), ('srv.a.b', 'srv__a_b_2'), ('srv.files.read', 'srv__files_read'),
                               ('srv__a_b', 'srv__a_b')):
            with self.subTest(written=written):
                checked = tools.check_call({'function': {'name': written, 'arguments': {}}})
                self.assertEqual((checked.name, checked.error), (meant, None))
                self.assertIs(checked.tool, tools.get(meant))
        for written in ('other.a_b', 'srv.a-b', 'srv.other'):  # no such server, no such own name, not an outside tool
            with self.subTest(written=written):
                checked = tools.check_call({'function': {'name': written, 'arguments': {}}})
                self.assertEqual(checked.name, written)
                self.assertIn('Unknown tool', checked.error)


class ResultTests(unittest.TestCase):
    """A `tools/call` result as Tureen's, with a store of the test's own."""

    def setUp(self):
        self.stored: list = []
        self.tool = outside.OutsideTool(None, {'id': 'x', 'name': 'srv'}, 'srv__t', tool('t'))  # type: ignore[arg-type]

    def store(self, kind, *, text=None, data=None, media_type=None, structured=None):
        if text is not None:
            text.encode('utf-8')  # as the executor's store does: a lone surrogate would fail here
        self.stored.append((kind, text, data, media_type) if structured is None else (kind, structured))
        return f'{kind}#{len(self.stored)}'

    def result(self, given: dict) -> ToolResult:
        return outside.result_of(given, self.tool, ToolContext(store_artifact=self.store))

    def test_text_images_and_text_resources_are_artifacts_and_the_rest_is_described_in_a_line(self):
        made = self.result({'content': [
            {'type': 'text', 'text': 'one'}, {'type': 'text', 'text': 'two'},
            {'type': 'image', 'data': base64.b64encode(PNG).decode(), 'mimeType': 'image/png'},
            {'type': 'audio', 'data': base64.b64encode(b'abcd').decode(), 'mimeType': 'audio/wav'},
            {'type': 'resource_link', 'uri': 'file:///a.txt', 'name': 'a.txt'},
            {'type': 'resource', 'resource': {'uri': 'file:///b.bin', 'mimeType': 'application/octet-stream',
                                              'blob': base64.b64encode(b'xyz').decode()}},
            {'type': 'resource', 'resource': {'uri': 'file:///c.txt', 'text': 'inside'}}],
            'structuredContent': {'n': 1}})
        self.assertEqual(self.stored, [('text', 'one\ntwo', None, None), ('text', 'inside', None, None),
                                       ('image', None, PNG, 'image/png')])
        self.assertEqual((made.artifact, made.structured, made.error), ('text#1', {'n': 1}, None))
        self.assertEqual(made.summary.splitlines(), [
            'one', 'two', '(stored as text#1)',
            'The server gave audio (audio/wav, 4 bytes), which is not given here nor stored.',
            'The server linked a resource, not fetched: file:///a.txt (a.txt)',
            'The server gave a resource, not given here nor stored: file:///b.bin (application/octet-stream), 3 bytes.',
            'The server gave a resource, file:///c.txt: its text is text#2.',
            'Image image#3 (image/png, 32 bytes).'])
        kinds = [part['type'] for part in made.content]
        self.assertEqual(kinds, ['text', 'text', 'audio', 'resource_link', 'resource', 'resource', 'image'])
        audio = made.content[2]
        self.assertEqual(audio, {'type': 'audio', 'mimeType': 'audio/wav', 'size': 4})  # its bytes not kept
        self.assertEqual(made.content[4]['resource'], {'uri': 'file:///b.bin', 'mimeType': 'application/octet-stream',
                                                       'size': 3})
        self.assertEqual(made.content[5]['resource'], {'uri': 'file:///c.txt'})  # its text is the artifact

    def test_a_text_over_the_bound_is_cut_with_the_handle_to_the_whole(self):
        text = 'é' * RESULT_BYTES
        made = self.result({'content': [{'type': 'text', 'text': text}]})
        self.assertEqual(self.stored, [('text', text, None, None)])
        self.assertLessEqual(len(made.summary.encode()), RESULT_BYTES)
        # How to read on is said from where it was cut, as the call's run reads it: here with {{text#1}} alone.
        # The text has what the note leaves at its longest (its offset the whole length): two bytes a character.
        note = f'\n… (cut at {RESULT_BYTES} of {RESULT_BYTES} characters; the whole text is text#1) ' \
            + how_to_read('text#1', None, offset=RESULT_BYTES)
        cut = (RESULT_BYTES - len(note.encode('utf-8'))) // 2
        self.assertTrue(made.summary.endswith(f'(cut at {cut} of {RESULT_BYTES} characters; the whole text is '
                                              'text#1) Write {{text#1}} in a later call to put it into text.'),
                        made.summary[-300:])

    def test_many_parts_are_counted_past_the_first_and_the_whole_stays_within_the_bound(self):
        links = [{'type': 'resource_link', 'uri': 'file:///' + 'u' * 5000 + str(number)} for number in range(50)]
        made = self.result({'content': [{'type': 'text', 'text': 'x' * RESULT_BYTES}, *links]})
        lines = made.summary.splitlines()
        self.assertLessEqual(len(made.summary.encode()), RESULT_BYTES)
        self.assertEqual(lines[-1], '… and 30 more parts, not described here.')
        self.assertEqual(len([line for line in lines if line.startswith('The server linked')]), outside.LINES)
        self.assertTrue(all(len(line) < 400 for line in lines[2:]))
        self.assertIn('the whole text is text#1', made.summary)

    def test_a_structured_value_too_large_to_give_is_stored_and_is_the_result_s_handle(self):
        large = {'rows': ['r' * 100] * 300}
        made = self.result({'content': [{'type': 'text', 'text': 'Rows.'}], 'structuredContent': large})
        self.assertEqual(self.stored, [('text', 'Rows.', None, None), ('text', large)])
        self.assertEqual((made.artifact, made.structured), ('text#2', large))
        self.assertIn('(stored as text#1)', made.summary)
        # Small, it is given whole and not stored.
        self.stored.clear()
        made = self.result({'content': [{'type': 'text', 'text': 'Rows.'}], 'structuredContent': {'rows': []}})
        self.assertEqual((made.artifact, len(self.stored)), ('text#1', 1))

    def test_a_lone_surrogate_from_the_server_is_written_as_the_mark(self):
        made = self.result({'content': [{'type': 'text', 'text': 'a\ud800b'},
                                        {'type': 'resource', 'resource': {'uri': 'x\udc00', 'text': '\udfff'}}],
                            'structuredContent': {'k\ud801': 'v\udbff'}})
        self.assertEqual(self.stored, [('text', 'a\ufffdb', None, None), ('text', '\ufffd', None, None)])
        self.assertEqual(made.structured, {'k\ufffd': 'v\ufffd'})
        made.summary.encode('utf-8')
        self.assertIn('x\ufffd', made.summary)
        failed = self.result({'content': [{'type': 'text', 'text': 'no\ud800'}], 'isError': True})
        failed.error.encode('utf-8')

    def both(self, text, structured, most=None, more=()) -> ToolResult:
        """The result of one text part (or of each of a list) beside a structured value, for a model that reads `most`."""
        self.stored.clear()
        texts = [text] if isinstance(text, str) else text
        return outside.result_of({'content': [*({'type': 'text', 'text': each} for each in texts), *more],
                                  'structuredContent': structured}, self.tool,
                                 ToolContext(store_artifact=self.store, result_bytes=most, reads_results=True))

    def test_a_text_that_is_the_structured_value_s_json_or_its_only_member_is_the_same(self):
        same = ((PAGE_TEXT, PAGE), (compact(PAGE), PAGE), (' \n{}\t', {}),
                ('{"n": [1, 1.0, 1e0, 100, 1e2, -0.0]}', {'n': [1.0, 1, 1, 1e2, 100, 0]}),
                ('{"s": "\\u00e9"}', {'s': 'é'}),
                ('Plain words.', {'result': 'Plain words.'}), ('Plain words.', {'any name': 'Plain words.'}),
                (' "quoted"\n', {'result': ' "quoted"\n'}), ('{"a": 1}', {'result': '{"a": 1}'}))
        for text, structured in same:
            with self.subTest(text=text, structured=structured):
                made = self.both(text, structured)
                self.assertEqual((made.once, made.summary, made.structured, made.artifact),
                                 (True, text + '\n(stored as text#1)', structured, 'text#1'))
                self.assertEqual(self.stored, [('text', text, None, None)])

    def test_a_text_that_says_anything_else_is_given_beside_the_value(self):
        infinite = float('inf')
        other = (('{"a": 1}', {'a': True}), ('{"a": true}', {'a': 1}), ('{"a": 0}', {'a': False}),
                 ('{"a": [{"b": 1}]}', {'a': [{'b': True}]}), ('{"a": null}', {'a': False}), ('{"a": null}', {}),
                 ('{"a": "1"}', {'a': 1}), ('{"a": [1, 2]}', {'a': [2, 1]}), ('{"a": [1]}', {'a': [1, 2]}),
                 ('{"a": {}}', {'a': []}), ('{"a": 1, "b": 2}', {'a': 1}), ('{"a": 1}', {'a': 1, 'b': 2}),
                 ('{"a": "Heron"}', {'a': 'heron'}), ('{"a": NaN}', {'a': float('nan')}), ('{"a": 1e999}', {'a': infinite}),
                 ('{"a": Infinity}', {'a': infinite}), ('{"a": 9007199254740993}', {'a': 9007199254740992.0}),
                 ('{"a": 1} and more', {'a': 1}), ('[1]', {'a': [1]}), ('{"a":' * 3000 + '1' + '}' * 3000, {'a': 1}),
                 ('Rows.', {'rows': []}), ('Rows.', {'result': 'Rows'}), ('Rows. ', {'result': 'Rows.'}),
                 ('rows.', {'result': 'Rows.'}), ('Rows.', {'result': 'Rows.', 'count': 1}), ('Rows.', {'result': ['Rows.']}),
                 ('1', {'result': 1}), ('', {'result': ''}), (['{"a": 1', '}'], {'a': 1}), (['one', 'two'], {'result': 'one\ntwo'}))
        for text, structured in other:
            with self.subTest(text=text[:60], structured=structured):
                made = self.both(text, structured)
                self.assertFalse(made.once)
                self.assertIs(type(made.structured), dict)
        self.assertFalse(outside.same_twice([], {'a': 1}))  # a value with no text, and a text with no value
        self.assertFalse(outside.same_twice(['{"a": 1}'], None))

    def test_a_text_is_parsed_up_to_the_bound_and_not_past_it(self):
        text = '{"é": 1}'
        size = len(text.encode())
        for bound, once in ((size, True), (size - 1, False)):
            with self.subTest(bound=bound), patch.object(outside, 'SAME_BYTES', bound):
                self.assertEqual(self.both(text, {'é': 1}).once, once)
        with patch.object(outside, 'SAME_BYTES', 1):  # a wrapped text is not parsed
            self.assertTrue(self.both('Plain words.', {'result': 'Plain words.'}).once)

    def test_an_image_beside_the_one_text_keeps_its_line(self):
        image = {'type': 'image', 'data': base64.b64encode(PNG).decode(), 'mimeType': 'image/png'}
        made = self.both(PAGE_TEXT, PAGE, more=[image])
        self.assertEqual((made.once, made.summary, made.artifact),
                         (True, PAGE_TEXT + '\n(stored as text#1)\nImage image#2 (image/png, 32 bytes).', 'text#1'))

    def test_a_small_model_reads_the_text_or_the_shorter_value_whole_and_else_the_text_cut(self):
        value = {'rows': [{'id': number, 'name': 'reed'} for number in range(40)]}
        text, short = json.dumps(value, indent=4), compact(value)
        note = '\n(stored as text#1)'
        self.assertLess(len(short) * 2, len(text))
        for most, read in ((len(text + note), text + note), (len(text + note) - 1, short + note), (len(short + note), short + note),
                           (len(short), short + note)):  # the last: the value alone fits, as it always was given then
            with self.subTest(most=most):
                made = self.both(text, value, most)
                self.assertEqual((made.once, made.summary, made.artifact), (True, read, 'text#1'))
                self.assertEqual(self.stored, [('text', text, None, None)])
        # Neither fits: the text cut, with how to read on, and one artifact.
        made = self.both(text, value, len(short) - 1)
        self.assertLess(len(made.summary.encode()), len(short))
        shown, _mark, words = made.summary.partition('\n… (cut at ')
        self.assertTrue(shown and text.startswith(shown))
        self.assertEqual(words, f'{len(shown)} of {len(text)} characters; the whole text is text#1) '
                                + how_to_read('text#1', ToolContext(reads_results=True), offset=len(shown)))
        self.assertEqual((made.once, made.artifact, self.stored), (True, 'text#1', [('text', text, None, None)]))
        # A wrapped text is shorter than its value: given whole wherever the value was.
        words = 'reed ' * 200
        wrapped = {'result': words}
        made = self.both(words, wrapped, len(compact(wrapped)))
        self.assertEqual(made.summary, words + note)
        made = self.both(words, wrapped, 600)
        self.assertIn('the whole text is text#1', made.summary)
        self.assertLessEqual(len(made.summary.encode()), 600)
        self.assertEqual(len(self.stored), 1)

    def test_a_text_that_could_not_be_stored_is_given_beside_the_value(self):
        made = outside.result_of({'content': [{'type': 'text', 'text': PAGE_TEXT}], 'structuredContent': PAGE}, self.tool,
                                 ToolContext())
        self.assertEqual((made.once, made.summary, made.structured), (False, PAGE_TEXT, PAGE))

    def test_an_error_is_the_tool_s_error_in_the_server_s_words(self):
        made = self.result({'content': [{'type': 'text', 'text': 'No such file.'}], 'isError': True})
        self.assertEqual(made.error, 'The tool t of the server srv failed: No such file.')
        self.assertEqual(self.stored, [])
        # Given as data too, it is the same words.
        made = self.result({'content': [{'type': 'text', 'text': 'No such file.'}], 'isError': True,
                            'structuredContent': {'result': 'No such file.'}})
        self.assertEqual((made.error, made.once), ('The tool t of the server srv failed: No such file.', False))
        self.assertEqual(self.stored, [])
        self.assertEqual(self.result({'isError': True}).error, 'The tool t of the server srv failed: it gave no reason')

    def test_the_risk_is_read_from_the_definition_kept(self):
        marked = outside.OutsideTool(None, {'id': 'x', 'name': 'srv'}, 'srv__a',  # type: ignore[arg-type]
                                     tool('a', annotations={'readOnlyHint': True, 'title': 'Look \x1b[2J'}))
        self.assertEqual((marked.risk({}, ToolContext()), marked.title), (NETWORK, 'Look �[2J'))
        for annotations in ({}, {'readOnlyHint': False}, {'destructiveHint': False}):
            unmarked = outside.OutsideTool(None, {'id': 'x', 'name': 'srv'}, 'srv__b',  # type: ignore[arg-type]
                                           tool('b', annotations=annotations))
            self.assertEqual(unmarked.risk({}, ToolContext()), WRITE)
        self.assertEqual(outside.OutsideTool(None, {'id': 'x', 'name': 'srv'}, 'srv__c',  # type: ignore[arg-type]
                                             tool('c\nd')).title, 'c\nd')


# In process: the engine, and a holder of connections of the test's own.

class OutsideCase(ToolCase):
    """The engine of `ToolCase` with a holder of connections (`Holder`) attached to its outside tools, which keeps a
    tool list it reads and registers it, as the daemon does."""

    def setUp(self):
        self.records = 0
        self.credentials = MemoryKeys()  # never the desktop's keyring
        super().setUp()

    def open(self):
        runtime = super().open()
        self.outside = runtime.context.outside_tools
        holder = Holder(self.folder, self.credentials, '0.0-test', start_seconds=lambda: WAIT, ending=ENDING,
                        kill_seconds=5.0, keep=self._keep, remember=self._remember)
        self.holder = holder
        self.outside.attach(holder)
        self.addCleanup(self._ended, holder)
        return runtime

    def _keep(self, server_id, tools):
        store = self.db.servers
        self.engine.write(lambda: store.keep_tool_list(server_id, tools))
        self.outside.refresh(server_id)

    def _remember(self, server_id, revision):
        store = self.db.servers
        self.engine.write(lambda: store.remember_form(server_id, revision))

    def _ended(self, holder):
        holder.end_all()
        for made in holder.made:
            if getattr(made, 'pid', None) is not None:
                STARTED.append(made.pid)
                until(lambda: gone(made.pid), WAIT, 'A server was left running')

    def record(self) -> str:
        self.records += 1
        return os.path.join(self.folder, f'record-{self.records}')

    def recorded(self, path) -> list:
        try:
            with open(path, encoding='utf-8') as file:
                return [json.loads(line) for line in file if line.strip()]
        except FileNotFoundError:
            return []

    def add(self, name='scripted', accept=ACCEPTED, **more) -> tuple:
        """A server of the scripted program, kept through the repository, its list read through the holder and the
        tools `accept` names accepted: its id and its script's record."""
        record = self.record()
        store = self.db.servers
        fields = {'name': name, 'transport': 'stdio', 'command': sys.executable,
                  'arguments': [str(SCRIPT), json.dumps(script_of(record, **more))]}
        server_id = self.engine.write(lambda: store.add(fields))['id']
        self.outside.tools(store.get(server_id), WAIT)
        if accept:
            self.engine.write(lambda: store.accept(server_id, accept))
            self.outside.refresh(server_id)
        return server_id, record

    def names(self) -> list:
        return sorted(name for name in self.runtime.context.tools.names() if name.startswith('scripted'))

    def called(self, record) -> list:
        return [line['params']['name'] for line in self.recorded(record) if line.get('method') == 'tools/call']


class RegisteredTests(OutsideCase):
    def test_only_accepted_tools_of_a_server_that_is_on_register_one_bad_schema_left_out_and_marked(self):
        server_id, _record = self.add(accept=())
        self.assertEqual(self.names(), [])  # new tools are off until looked at
        store = self.db.servers
        self.engine.write(lambda: store.accept(server_id, ACCEPTED))
        self.assertEqual(sorted(self.outside.refresh(server_id)), sorted(
            ['scripted__echo', 'scripted__picture', 'scripted__fail', 'scripted__files_read', LONG_NAME,
             'scripted__change', 'scripted__wait', 'scripted__slow']))
        self.assertEqual(len(self.names()), 8)
        listed = {row['tool']: row for row in store.tool_list(server_id)}
        self.assertEqual(listed['bad']['left_out'], 'unfit')
        got = {item['name']: item for item in self.engine.get_server({'id': server_id})['tools']}
        self.assertEqual((got['bad']['leftOut'], got['echo']['leftOut']), ('unfit', None))
        self.assertTrue(all(row['left_out'] is None for name, row in listed.items() if name != 'bad'))
        # `tools/list` gives them in MCP's shape, the server's words cleaned.
        found = {item['name']: item for item in self.engine.list_tools({})['tools']}
        self.assertEqual(found['scripted__echo']['description'], 'Says it back.')
        self.assertEqual(found['scripted__files_read']['title'], 'files.read')
        self.assertNotIn('annotations', found['scripted__echo'])  # read-only for Tureen means `read`, not this
        # A tool switched off, and a tool changed since it was accepted, leave; the rest stay.
        self.engine.write(lambda: store.set_tool(server_id, 'change', is_enabled=False))
        self.outside.refresh(server_id)
        self.assertNotIn('scripted__change', self.names())
        tools = {row['tool']: (row['definition'], row['fingerprint']) for row in store.tool_list(server_id)}
        changed = dict(tools['echo'][0], description='Says something else.')
        tools['echo'] = (changed, client.fingerprint(changed))
        self.engine.write(lambda: store.keep_tool_list(server_id, tools))
        self.outside.refresh(server_id)
        self.assertNotIn('scripted__echo', self.names())
        self.assertIn('scripted__picture', self.names())
        # A server switched off has none, and one removed none either.
        self.engine.update_server({'id': server_id, 'isEnabled': False})
        self.assertEqual(self.names(), [])
        self.engine.update_server({'id': server_id, 'isEnabled': True})
        self.assertIn('scripted__picture', self.names())
        self.engine.remove_server({'id': server_id})
        self.assertEqual(self.names(), [])

    def test_a_tool_keeps_its_registered_name_when_a_later_list_adds_one_that_would_take_it(self):
        store = self.db.servers
        server_id = self.engine.write(lambda: store.add({'name': 'fs', 'transport': 'stdio', 'command': 'not-run'}))['id']

        def kept(*tools):
            listed = {item['name']: (item, client.fingerprint(item)) for item in tools}
            self.engine.write(lambda: store.keep_tool_list(server_id, listed))
            self.engine.write(lambda: store.accept(server_id, list(listed)))
            return self.outside.refresh(server_id)
        self.assertEqual(kept(tool('read.file', 'Reads.')), ['fs__read_file'])
        first = self.runtime.context.tools.get('fs__read_file')
        self.assertEqual(sorted(kept(tool('read.file', 'Reads.'), tool('read_file', 'Reads too.'))),
                         ['fs__read_file', 'fs__read_file_2'])
        registry = self.runtime.context.tools
        self.assertIs(registry.get('fs__read_file'), first)  # the same tool, unchanged, still read.file
        self.assertEqual((first.real_name, registry.get('fs__read_file_2').real_name), ('read.file', 'read_file'))
        # A model's `fs.read_file` is the tool of that own name, whatever its registered name.
        tools = registry.tool_set(['fs__read_file', 'fs__read_file_2'])
        self.assertEqual(tools.check_call({'function': {'name': 'fs.read_file', 'arguments': {}}}).name,
                         'fs__read_file_2')
        self.assertEqual(tools.check_call({'function': {'name': 'fs.read.file', 'arguments': {}}}).name, 'fs__read_file')
        self.engine.remove_server({'id': server_id})

    def test_the_tools_register_from_the_kept_list_as_the_engine_opens_with_no_server_started(self):
        server_id, record = self.add(accept=['echo'])
        self.holder.end_all()
        self.restart()
        self.assertEqual(self.names(), ['scripted__echo'])
        self.assertIsNone(self.holder.started(server_id))
        self.assertEqual(self.holder.made, [])
        # The first call starts it.
        task = self.ran('scripted__echo', {'q': 'hi'}, profile='cli')
        self.assertEqual(self.last(task['id'])['result']['text'], 'echoed\n(stored as text#1)')
        self.assertIsNotNone(self.holder.started(server_id))


class CallTests(OutsideCase):
    def test_text_image_and_error_results_come_back_as_tureen_s(self):
        server_id, record = self.add()
        task = self.ran('scripted__echo', {'q': 'hi'}, profile='cli')
        result = self.last(task['id'])['result']
        self.assertEqual((result['tool'], result['artifact'], result['structured']),
                         ('scripted__echo', 'text#1', {'said': 'echoed'}))
        self.assertEqual(ours(self.stored(task['id'])[-2][1])['allowedBy'], 'typed')
        artifact, = task['artifacts']
        self.assertEqual(artifact['name'], 'text#1')
        # An image is an artifact with its handle; the text beside it another.
        task = self.ran('scripted__picture', {}, profile='cli')
        result = self.last(task['id'])['result']
        self.assertEqual(result['text'], 'A picture.\n(stored as text#1)\nImage image#1 (image/png, 32 bytes).')
        self.assertEqual(len(result['artifactUrls']), 2)
        image = self.engine.artifact_held(result['artifactUrls'][1].rsplit('/', 1)[-1])
        self.assertIsNotNone(image)
        # An error is the tool's, in the server's words.
        task = self.ran('scripted__fail', {}, profile='cli', state=rec.FAILED)
        self.assertEqual(self.failed(task['id'])[:2], ('The tool fail of the server scripted failed: Nothing is there.',
                                                       tool_run.ERROR))
        self.assertEqual(self.called(record), ['echo', 'picture', 'fail'])
        for line in self.recorded(record):
            if line.get('method') == 'tools/call':
                self.assertEqual(line['params']['arguments'], {'q': 'hi'} if line['params']['name'] == 'echo' else {})

    def test_a_text_that_explains_handles_arrives_byte_for_byte_with_its_braces_kept(self):
        _server_id, record = self.add()
        with open(os.path.join(BUILT_IN, 'tureen-tools', 'SKILL.md'), 'rb') as file:
            whole = file.read()
        text = whole.decode('utf-8')
        self.assertIn('{{=text#1}}', text)  # the skill names the kept form itself
        written, count = re.subn(r'\{\{(=*[a-z]+#[0-9])', r'{{=\1', text)
        self.assertGreater(count, 4)
        self.assertEqual(count, text.count('{{'))  # every pair of braces in it is a handle's
        self.ran('scripted__echo', {'q': written}, profile='cli')
        call, = [line for line in self.recorded(record) if line.get('method') == 'tools/call']
        self.assertEqual(call['params']['arguments']['q'].encode('utf-8'), whole)

    def put(self, name, context_id, state=rec.COMPLETED, q='{{text#1}}'):
        """A command's call of `name` in the session, its `q` as given: (the task, its result event)."""
        params = tool_run.send_params(name, {'q': q}, context_id=context_id)
        task = self.reach(in_process(self.engine).send(params, 'cli')['id'], state)
        result, = [event for _s, event in self.stored(task['id']) if event['type'] == ev.TOOL_CALL_RESULT]
        return task, result

    def test_what_was_put_in_is_a_line_after_a_server_s_answer_and_after_its_own_error(self):
        self.add()
        session = str(uuid.uuid4())
        _task, result = self.put('scripted__echo', session, q='hi')
        plain = result['content']
        self.assertNotIn('put in for', plain)
        _task, result = self.put('scripted__echo', session, q='{{text#1}} {{text#1}}')
        self.assertEqual(result['content'].split('\n')[-1], 'text#1 (6 characters) was put in for {{text#1}}, 2 times.')
        self.assertEqual([(entry['handle'], entry['characters'], entry['count']) for entry in ours(result)['putIn']],
                         [('text#1', 6, 2)])
        _task, result = self.put('scripted__fail', session, rec.FAILED)
        self.assertEqual(result['content'], 'The tool fail of the server scripted failed: Nothing is there.\n'
                                            'text#1 (6 characters) was put in for {{text#1}}.')

    def test_the_line_is_whole_and_the_result_stays_within_its_bound(self):
        long = {'content': [{'type': 'text', 'text': 'w' * 40_000}]}
        self.add(calls=dict(CALLS, echo={'result': long}, fail={'result': dict(long, isError=True)},
                            slow={'result': {'content': [{'type': 'text', 'text': 'x'}],
                                             'structuredContent': {'a': 'y' * (RESULT_BYTES - 40)}}}))
        session = str(uuid.uuid4())
        self.put('scripted__change', session, q='hi')
        line = 'text#1 (7 characters) was put in for {{text#1}}.'
        for name, state in (('scripted__echo', rec.COMPLETED), ('scripted__fail', rec.FAILED),
                            ('scripted__slow', rec.COMPLETED)):
            with self.subTest(name=name):
                _task, result = self.put(name, session, state)
                self.assertEqual(result['content'].split('\n')[-1], line)
                self.assertLessEqual(len(result['content'].encode()), RESULT_BYTES)

    def answers(self, name, text, structured) -> dict:
        """The scripted tools' answers, with that of `name` a text and a structured value."""
        return dict(CALLS, **{name: {'result': {'content': [{'type': 'text', 'text': text}],
                                                'structuredContent': structured}}})

    def step(self, task_id) -> dict:
        """The fields of the run's one tool call, as the timeline reads them."""
        found, = self.tool_calls(task_id)
        return found['fields']

    def test_the_same_given_as_text_and_as_data_is_read_once_and_the_record_keeps_the_value(self):
        self.add(calls=dict(self.answers('echo', PAGE_TEXT, PAGE), change=self.answers('x', 'Two rows.', PAGE)['x']))
        session = str(uuid.uuid4())
        task, result = self.put('scripted__echo', session, q='hi')
        self.assertEqual(result['content'], PAGE_TEXT + '\n(stored as text#1)')
        self.assertEqual(result['content'].count('Heron'), 1)
        self.assertEqual((ours(result)['structured'], ours(result)['artifact'], len(ours(result)['artifactUrls'])),
                         (PAGE, 'text#1', 1))
        fields = self.step(task['id'])
        self.assertEqual((fields['result'], fields['metadata'][ev.TUREEN]['structured']), (result['content'], PAGE))
        # A path into the text put into the next call, whose line comes last.
        _task, result = self.put('scripted__echo', session, q='{{text#1.title}}')
        self.assertEqual(result['content'],
                         PAGE_TEXT + '\n(stored as text#2)\ntext#1.title (5 characters) was put in for {{text#1.title}}.')
        # A text of its own is kept, and the value given after it.
        _task, result = self.put('scripted__change', session, q='hi')
        self.assertEqual(result['content'], 'Two rows.\n(stored as text#3)\n' + compact(PAGE))
        self.assertEqual(ours(result)['structured'], PAGE)

    def test_a_wrapped_text_is_read_alone(self):
        self.add(calls=self.answers('echo', 'A heron stands.', {'result': 'A heron stands.'}))
        task, result = self.put('scripted__echo', str(uuid.uuid4()), q='hi')
        self.assertEqual(result['content'], 'A heron stands.\n(stored as text#1)')
        self.assertEqual(self.step(task['id'])['metadata'][ev.TUREEN]['structured'], {'result': 'A heron stands.'})

    def test_the_same_too_large_to_give_is_one_artifact_read_on_by_its_handle_and_a_path(self):
        value = {'rows': [{'id': number, 'name': f'reed {number}'} for number in range(1500)], 'last': 'the end'}
        text = json.dumps(value)
        self.assertGreater(len(compact(value)), RESULT_BYTES)
        self.add(calls=self.answers('echo', text, value))
        session = str(uuid.uuid4())
        _task, result = self.put('scripted__echo', session, q='hi')
        self.assertLessEqual(len(result['content'].encode()), RESULT_BYTES)
        self.assertEqual((ours(result)['artifact'], len(ours(result)['artifactUrls'])), ('text#1', 1))
        self.assertEqual(self.kept(session), ['text#1'])
        self.assertNotIn('structured', ours(result))  # past the log's bound, as ever
        shown = result['content'].partition('\n… (cut at ')[0]
        self.assertTrue(text.startswith(shown))
        page = self.reads(session, offset=len(shown))
        self.assertIn(text[len(shown):len(shown) + 1000], page)
        self.assertIn('the end', self.reads(session, path='last'))

    def kept(self, session) -> list:
        """The handles of what the session stored of tools' results, in order."""
        return [name for name in (f'text#{number}' for number in range(1, 10)) if self.db.artifacts.find(session, name)]

    def reads(self, session, handle='text#1', **args) -> str:
        """What `read_result` gives of a result of the session."""
        params = tool_run.send_params('read_result', {'result': {'ref': handle}, **args}, context_id=session)
        task = self.reach(in_process(self.engine).send(params, 'cli')['id'], rec.COMPLETED)
        return self.last(task['id'])['result']['text']

    def test_a_result_of_an_old_run_that_holds_both_is_read_as_it_is(self):
        value = {'rows': ['reed'] * 4000}
        self.add(calls=dict(self.answers('echo', PAGE_TEXT, PAGE), change=self.answers('x', json.dumps(value), value)['x']))
        session = str(uuid.uuid4())
        with patch.object(outside, 'same_twice', return_value=False):  # as Tureen gave it before
            task, result = self.put('scripted__echo', session, q='hi')
            self.put('scripted__change', session, q='hi')
        old = PAGE_TEXT + '\n(stored as text#1)\n' + compact(PAGE)
        self.assertEqual(result['content'], old)
        self.assertEqual(self.kept(session), ['text#1', 'text#2', 'text#3'])
        self.restart()
        fields = self.step(task['id'])
        self.assertEqual((fields['result'], fields['metadata'][ev.TUREEN]['structured']), (old, PAGE))
        self.assertIn(PAGE_TEXT, self.reads(session))
        for handle in ('text#2', 'text#3'):
            self.assertIn('reed', self.reads(session, handle, path='rows[3999]'))

    def test_a_tool_of_tureen_s_own_still_gives_its_words_and_then_its_value(self):
        task = self.ran('list_models', {}, profile='cli')
        result = self.last(task['id'])['result']
        words, _break, value = result['text'].rpartition('\n')
        self.assertTrue(words)
        self.assertEqual(json.loads(value), result['structured'])

    def test_a_refused_call_reached_no_server_so_its_words_say_nothing_was_put_in(self):
        server_id, _record = self.add()
        session = str(uuid.uuid4())
        self.put('scripted__echo', session, q='hi')
        self.db.rules.add('mcp_tool', 'deny', tool='echo', server_id=server_id)
        _task, result = self.put('scripted__echo', session, rec.FAILED)
        self.assertEqual(ours(result)['ending'], 'refused')
        self.assertNotIn('put in for', result['content'])

    def test_a_long_name_and_a_dotted_one_are_called_by_their_real_names(self):
        _server_id, record = self.add()
        for name, said in (('scripted__files_read', 'read by its real name'), (LONG_NAME, 'long, by its real name')):
            task = self.ran(name, {}, profile='cli')
            self.assertTrue(self.last(task['id'])['result']['text'].startswith(said))
        self.assertEqual(self.called(record), ['files.read', LONG])

    def test_the_run_s_cancel_is_sent_as_the_protocol_s(self):
        _server_id, record = self.add()
        task = self.call('scripted__wait', {}, profile='cli')
        until(lambda: self.called(record) == ['wait'], WAIT, 'The call did not reach the server')
        self.engine.cancel_task({'id': task['id']})
        self.reach(task['id'], rec.CANCELED)
        call, = [line for line in self.recorded(record) if line.get('method') == 'tools/call']
        cancelled = until(lambda: [line for line in self.recorded(record)
                                   if line.get('method') == 'notifications/cancelled'], WAIT, 'No cancel was sent')
        self.assertEqual(cancelled[0]['params']['requestId'], call['id'])

    def test_progress_reaches_the_run_s_log(self):
        _server_id, record = self.add()
        task = self.ran('scripted__slow', {}, profile='cli')
        activity, = [event for _s, event in self.stored(task['id']) if event['type'] == ev.ACTIVITY_SNAPSHOT]
        self.assertEqual(activity['activityType'], 'progress')
        content = activity['content']
        self.assertEqual((content['progress'], content['total'], content['message']), (1, 2, 'half way'))
        call, = [line for line in self.recorded(record) if line.get('method') == 'tools/call']
        self.assertEqual(call['params']['_meta']['progressToken'], call['id'])

    def test_an_idle_connection_is_ended_and_the_next_call_opens_it(self):
        self.outside.idle_seconds = lambda: 0.5  # type: ignore[method-assign]
        server_id, record = self.add()
        self.holder.end(server_id)  # the one the list was read on
        made = len(self.holder.made)
        self.ran('scripted__echo', {'q': 'one'}, profile='cli')
        # The connection the call made, read from what the holder made rather than what runs now: on a slow machine
        # it may already be ended.
        self.assertEqual(len(self.holder.made), made + 1)
        first = self.holder.made[-1]
        until(lambda: self.holder.started(server_id) is None and not first.alive, WAIT * 2,
              'The idle connection was not ended')
        until(lambda: gone(first.pid), WAIT * 2, 'The idle server was left running')
        self.ran('scripted__echo', {'q': 'two'}, profile='cli')
        self.assertEqual(len(self.holder.made), made + 2)
        second = self.holder.made[-1]
        self.assertNotEqual(second.pid, first.pid)
        self.assertEqual(self.called(record), ['echo', 'echo'])
        # One opened by a list read alone is ended when idle too.
        until(lambda: not second.alive, WAIT * 2, 'The idle connection was not ended')
        self.outside.tools(self.db.servers.get(server_id), WAIT)
        third = self.holder.made[-1]
        self.assertEqual(len(self.holder.made), made + 3)
        until(lambda: self.holder.started(server_id) is None and not third.alive, WAIT * 2,
              'The connection opened by a list read was not ended')

    def test_a_server_switched_off_or_removed_is_ended_and_its_waiting_call_fails_in_words(self):
        for ending, words in (('off', 'The MCP server scripted is switched off, so scripted__wait cannot be called.'),
                              ('removed', 'The MCP server scripted was removed, so scripted__wait cannot be called.')):
            with self.subTest(ending=ending):
                server_id, record = self.add()
                task = self.call('scripted__wait', {}, profile='cli')
                until(lambda: self.called(record) == ['wait'], WAIT, 'The call did not reach the server')
                running = self.holder.started(server_id)
                if ending == 'off':
                    self.engine.update_server({'id': server_id, 'isEnabled': False})
                else:
                    self.engine.remove_server({'id': server_id})
                self.reach(task['id'], rec.FAILED)
                self.assertEqual(self.failed(task['id'])[0], words)
                until(lambda: gone(running.pid), WAIT, 'The server was left running')
                self.assertEqual(self.names(), [])
                if ending == 'off':
                    self.engine.remove_server({'id': server_id})

    def test_a_typed_call_of_a_tool_not_marked_read_only_runs_unasked(self):
        # Decision 6 of step 6: typing it is the approval, whatever its class and its server's trust level.
        _server_id, record = self.add()
        task = self.ran('scripted__change', {}, profile='cli')
        self.assertTrue(self.last(task['id'])['result']['text'].startswith('changed'))
        self.assertEqual(ours(self.stored(task['id'])[-2][1])['allowedBy'], 'typed')
        self.assertEqual(self.called(record), ['change'])


# What the server says after a change: echo described otherwise, picture no longer read-only; and a tool that moves
# its list on.
CHANGED = [dict(item, description='Says something else.') if item['name'] == 'echo' else
           dict(item, annotations={}) if item['name'] == 'picture' else item for item in TOOLS]
SHIFT = tool('shift', 'Changes the list.', annotations=READ_ONLY)
SHIFTS = dict(CALLS, shift={'result': {'content': [{'type': 'text', 'text': 'shifted'}]}, 'shift': True})


class ChangedTests(OutsideCase):
    """Decision 3 while calls run: a tool the server changed since it was accepted is not called."""

    def refused(self, server_id, record, before):
        called = self.called(record)
        for name in ('scripted__echo', 'scripted__picture'):
            with self.subTest(name=name):
                made = self.outside.call(before[name], {}, ToolContext(), None)
                self.assertIn('is no longer the one the user accepted', made.error)
                self.assertIsNone(self.runtime.context.tools.get(name))
        marks = {row['tool']: row['mark'] for row in self.db.servers.tool_list(server_id)}
        self.assertEqual((marks['echo'], marks['picture'], marks['files.read']), ('changed', 'changed', None))
        self.assertEqual(self.called(record), called)  # neither reached the server

    def test_a_list_said_changed_refuses_the_next_call_of_a_changed_tool_and_unregisters_it(self):
        server_id, record = self.add(accept=ACCEPTED + ['shift'], tools=[TOOLS + [SHIFT], CHANGED + [SHIFT]],
                                     calls=SHIFTS)
        registry = self.runtime.context.tools
        before = {name: registry.get(name) for name in ('scripted__echo', 'scripted__picture')}
        self.ran('scripted__shift', {}, profile='cli')  # the server moves its list on, and says so
        until(lambda: registry.get('scripted__echo') is None, WAIT, 'The changed list was not read again')
        # A tool set taken before the change holds the old tools: their calls are refused, in words.
        self.refused(server_id, record, before)
        # A tool that did not change is called as before.
        task = self.ran('scripted__files_read', {}, profile='cli')
        self.assertTrue(self.last(task['id'])['result']['text'].startswith('read by its real name'))
        self.assertEqual(self.called(record), ['shift', 'files.read'])

    def test_a_list_past_its_time_to_live_is_read_before_the_call_which_a_changed_tool_refuses(self):
        # The second form, its list fresh for no time: read again before every call.
        server_id, record = self.add(form='second', ttl=0, tools=[TOOLS, TOOLS, CHANGED])
        registry = self.runtime.context.tools
        before = {name: registry.get(name) for name in ('scripted__echo', 'scripted__picture')}
        self.ran('scripted__echo', {'q': 'one'}, profile='cli')  # read again, unchanged: the same tools
        self.assertIs(registry.get('scripted__echo'), before['scripted__echo'])
        task = self.ran('scripted__echo', {'q': 'two'}, profile='cli', state=rec.FAILED)  # read again: changed
        message, code, _metadata = self.failed(task['id'])
        self.assertIn('scripted__echo of the MCP server scripted is no longer the one the user accepted', message)
        self.assertEqual(code, tool_run.ERROR)
        self.assertEqual(self.called(record), ['echo'])
        self.refused(server_id, record, before)
        # Accepted again as it now is, it is called.
        self.engine.write(lambda: self.db.servers.accept(server_id, ['echo']))
        self.outside.refresh(server_id)
        task = self.ran('scripted__echo', {'q': 'three'}, profile='cli')
        self.assertEqual(self.called(record), ['echo', 'echo'])

    def test_a_run_waiting_for_approval_across_a_restart_finds_its_tool_and_starts_the_server_only_to_call(self):
        server_id, record = self.add()
        task = self.call('scripted__echo', {'q': 'later'})  # a window's run: a network tool is asked about
        self.reach(task['id'], rec.AUTH_REQUIRED)
        self.holder.end_all()
        lines = len(self.recorded(record))
        self.restart()  # the tools registered from the kept list as the engine opens, before it re-arms the run
        self.assertEqual(self.engine.get_task({'id': task['id']})['status']['state'], rec.AUTH_REQUIRED)
        self.assertIsNotNone(self.runtime.context.tools.get('scripted__echo'))
        self.assertEqual(self.holder.made, [])  # nothing started at the re-arm
        self.assertEqual(len(self.recorded(record)), lines)
        self.respond(task['id'], 'allow_once')
        self.reach(task['id'], rec.COMPLETED)
        self.assertEqual(len(self.holder.made), 1)  # started for the call alone
        self.assertEqual(self.called(record), ['echo'])


class OutsideClientTests(OutsideCase):
    def test_an_outside_client_s_run_is_refused_an_outside_tool_whatever_its_trust_level(self):
        server_id, record = self.add()
        self.engine.update_server({'id': server_id, 'trust': 'never_ask'})
        task = self.engine.send(tool_run.send_params('scripted__echo', {'q': 'hi'}), 'mcp')
        self.reach(task['id'], rec.FAILED)
        message, _code, _metadata = self.failed(task['id'])
        self.assertEqual(message, 'The tool scripted__echo is switched off.')
        self.assertEqual(self.called(record), [])


# The window's calls on a server: its state, a test, accepting, a tool's own settings and its log (WP-156).

class ServerCallsTests(OutsideCase):
    """`servers/test` as a job over the scripted server, `servers/accept` of a test's list or of tools by name,
    `servers/setTool`, `servers/log`, and each server's `state` and `toolCounts` in the list."""

    def open(self):
        runtime = super().open()
        self.told: list = []
        self.holder.moved = self.told.append
        return runtime

    def fields(self, record=None, **more) -> dict:
        return {'name': 'scripted', 'transport': 'stdio', 'command': sys.executable,
                'arguments': [str(SCRIPT), json.dumps(script_of(record or self.record(), **more))]}

    def job(self, params) -> dict:
        """The job of a test, once it has ended."""
        job_id = self.engine.test_server(params)['jobId']
        return until(lambda: (lambda job: job if job['state'] not in ('queued', 'working') else None)(
            self.engine.get_job({'id': job_id})), WAIT, 'The test did not end')

    def logs(self) -> list:
        folder = os.path.join(self.folder, client.LOG_FOLDER)
        return sorted(os.listdir(folder)) if os.path.isdir(folder) else []

    def test_a_test_lists_the_tools_keeps_nothing_and_saving_accepts_them_while_the_program_is_the_one_tried(self):
        record = self.record()
        fields = self.fields(record, stderr=['tried'])
        job = self.job(fields)
        self.assertEqual((job['state'], job['kind']), ('completed', 'serverTest'))
        found = {item['name']: item for item in job['result']['tools']}
        self.assertEqual(sorted(found), sorted(item['name'] for item in TOOLS))
        self.assertEqual(found['echo'], {'name': 'echo', 'title': 'echo', 'description': 'Says it back.',
                                         'readOnly': True, 'chat': 'marked'})
        self.assertEqual((found['change']['readOnly'], found['change']['chat']), (False, 'unmarked'))
        self.assertEqual(self.db.servers.servers(), [])  # nothing kept, and no log of a server not kept
        self.assertEqual(self.logs(), [])
        for made in self.holder.made:
            until(lambda: gone(made.pid), WAIT, 'The tested server was left running')
        server = self.engine.add_server(fields)
        self.assertEqual(server['toolCounts'], {'accepted': 0, 'marked': 0})
        self.assertEqual(self.engine.accept_server_tools({'id': server['id'], 'jobId': job['id']}),
                         {'accepted': len(TOOLS)})
        self.assertIn('scripted__echo', self.names())
        listed = self.engine.list_servers()['servers']
        self.assertEqual(listed[0]['toolCounts'], {'accepted': len(TOOLS), 'marked': 0})
        self.assertEqual(listed[0]['state'], {'state': 'notStarted'})
        self.assertIsNotNone(listed[0]['protocolForm'])  # the form the test found, kept with its list
        # A test is of what it tried (D2): not of a server given another working folder, environment value or id.
        refused = []
        for change in ({'workingFolder': self.folder}, {'environment': {'MODE': 'other'}}):
            other = self.engine.add_server(dict(fields, name=f'other{len(refused)}', **change))
            with self.assertRaises(EngineError) as raised:
                self.engine.accept_server_tools({'id': other['id'], 'jobId': job['id']})
            refused.append(str(raised.exception))
        tried = self.job(dict(fields, id=server['id']))
        twin = self.engine.add_server(dict(fields, name='twin'))
        with self.assertRaises(EngineError) as raised:
            self.engine.accept_server_tools({'id': twin['id'], 'jobId': tried['id']})
        refused.append(str(raised.exception))
        # Nor of another program.
        self.engine.update_server({'id': server['id'], 'command': '/bin/true'})
        with self.assertRaises(EngineError) as raised:
            self.engine.accept_server_tools({'id': server['id'], 'jobId': job['id']})
        refused.append(str(raised.exception))
        self.assertEqual(refused, ['The server was tested as another program; test it again to accept its tools.'] * 4)
        with self.assertRaises(EngineError):
            self.engine.accept_server_tools({'id': server['id'], 'jobId': 'not-a-test'})

    def test_a_test_that_fails_says_why_and_one_cancelled_ends_its_server(self):
        job = self.job(dict(self.fields(), command='/nonexistent/server'))
        self.assertEqual(job['state'], 'failed')
        self.assertIn('could not be started', job['error'])
        job = self.job(self.fields(exit=3))
        self.assertEqual(job['state'], 'failed')
        self.assertIn('ended before it finished starting', job['error'])
        job_id = self.engine.test_server(self.fields(hang=True))['jobId']
        until(lambda: self.holder.made and self.holder.made[-1].pid, WAIT, 'The test did not start the server')
        self.engine.cancel_job({'id': job_id})
        until(lambda: self.engine.get_job({'id': job_id})['state'] == 'canceled', WAIT, 'The test was not cancelled')
        made = self.holder.made[-1]
        until(lambda: gone(made.pid), WAIT, 'The cancelled test left its server running')

    def test_a_test_in_a_sandbox_gives_the_folders_it_lacked_and_is_accepted_for_that_sandbox_alone(self):
        """WP-460. The sandbox is a stand-in that hides nothing and runs what follows `--`."""
        outside = tempfile.TemporaryDirectory(prefix='tureen-sandbox-')  # outside Tureen's data folder
        self.addCleanup(outside.cleanup)
        top = os.path.join(os.path.realpath(outside.name), 'env')
        os.makedirs(os.path.join(top, 'bin'))
        Path(top, 'pyvenv.cfg').write_text('')
        for path, text in ((os.path.join(outside.name, 'bwrap'), 'while [ "$1" != -- ]; do shift; done\nshift\nexec "$@"'),
                           (os.path.join(top, 'bin', 'server'), f'exec {sys.executable} "$@"')):
            Path(path).write_text(f'#!/bin/sh\n{text}\n')
            os.chmod(path, 0o755)
        bwrap = patch.object(contain, 'BWRAP', os.path.join(outside.name, 'bwrap'))
        bwrap.start()
        self.addCleanup(bwrap.stop)
        self.holder.options['sandbox'] = lambda: contain.Check(contain.CONTAINED)
        fields = dict(self.fields(), command=os.path.join(top, 'bin', 'server'), contained=True)
        lacked = [{'path': top, 'write': False}]
        job = self.job(fields)
        self.assertEqual((job['state'], job['errorData']), ('failed', {'code': 'folders', 'folders': lacked}))
        self.assertIn(f'add {top} to its sandbox', job['error'])
        # Seen, and started, with its `bin` alone: what it lacks is known all the same, and none of it is read from it.
        alone = [{'path': os.path.join(top, 'bin'), 'write': False}]
        job = self.job(dict(fields, containedFolders=alone,
                            arguments=self.fields(exit=3, stderr=['No such file: /srv/elsewhere'])['arguments']))
        self.assertEqual(job['errorData'], {'code': 'folders', 'folders': lacked})
        self.assertIn(f'which hides from it what its program needs: {top}.', job['error'])
        job = self.job(dict(fields, containedFolders=lacked, arguments=self.fields(exit=3)['arguments']))
        self.assertNotIn('errorData', job)
        self.assertEqual(self.logs(), [])
        # What a test found is accepted for a server in the same sandbox alone.
        fields['containedFolders'] = lacked
        inside, without = self.job(fields), self.job(dict(fields, contained=False))
        self.assertEqual((inside['state'], without['state']), ('completed', 'completed'))
        server = self.engine.add_server(fields)
        self.assertEqual(self.engine.accept_server_tools({'id': server['id'], 'jobId': inside['id']}),
                         {'accepted': len(TOOLS)})
        for change, job in (({}, without), ({'containedNetwork': False}, inside), ({'containedFolders': alone}, inside),
                            ({'contained': False}, inside)):
            with self.subTest(change=change):
                self.engine.update_server({'id': server['id'], 'contained': True, 'containedFolders': lacked,
                                           'containedNetwork': True, **change})
                with self.assertRaises(EngineError) as raised:
                    self.engine.accept_server_tools({'id': server['id'], 'jobId': job['id']})
                self.assertIn('tested as another program', str(raised.exception))
        # Outside one, the folders a sandbox would show count for nothing.
        self.engine.update_server({'id': server['id'], 'contained': False, 'containedFolders': []})
        self.engine.accept_server_tools({'id': server['id'], 'jobId': without['id']})

    def test_a_test_of_a_kept_server_reads_its_kept_secret_and_writes_its_log(self):
        record, environ = self.record(), os.path.join(self.folder, 'environ')
        fields = dict(self.fields(record, environ=environ, stderr=['said on standard error']),
                      environment={'TOKEN': {'secret': 'hush'}})
        server = self.engine.add_server(fields)
        self.assertEqual(server['environment'], {'TOKEN': {'secret': True}})
        job = self.job(dict(fields, id=server['id'], environment={'TOKEN': {'secret': True}}))
        self.assertEqual(job['state'], 'completed', job.get('error'))
        with open(environ, encoding='utf-8') as file:
            self.assertEqual(json.load(file)['TOKEN'], 'hush')
        # The test's log was its own, and is gone: the server's is the held connection's alone.
        self.assertEqual(self.logs(), [])
        self.assertEqual(self.engine.server_log({'id': server['id']}), {'text': '', 'cut': False})
        self.outside.tools(self.db.servers.get(server['id']), WAIT)
        log = self.engine.server_log({'id': server['id']})
        self.assertIn('said on standard error', log['text'])
        self.assertFalse(log['cut'])
        self.outside.end(server['id'])
        # A kept secret is not sent to another command or address (D3): it is asked for again, in words.
        with self.assertRaises(EngineError) as raised:
            self.engine.test_server(dict(fields, id=server['id'], command='/bin/true',
                                         environment={'TOKEN': {'secret': True}}))
        self.assertIn('The secret TOKEN is kept for the server as it was saved', str(raised.exception))
        # A secret the call says is kept, for a server that keeps none, is refused in words.
        with self.assertRaises(EngineError) as raised:
            self.engine.test_server(dict(self.fields(), environment={'OTHER': {'secret': True}}))
        self.assertIn('No secret is kept for OTHER', str(raised.exception))

    def test_the_state_follows_a_start_a_failure_and_an_ending_and_each_is_told(self):
        server_id, _record = self.add(accept=['echo'])  # started to read its list
        state = lambda: self.engine.get_server({'id': server_id})['state']  # noqa: E731
        self.assertEqual(state(), {'state': 'connected'})
        self.assertIn(server_id, self.told)
        self.outside.end(server_id)
        self.assertEqual(state(), {'state': 'notStarted'})
        store = self.db.servers
        self.engine.update_server({'id': server_id, 'arguments': [str(SCRIPT), json.dumps(script_of(self.record(),
                                                                                                    exit=3))]})
        with self.assertRaises(client.ClientError):
            self.outside.tools(store.get(server_id), WAIT)
        found = state()
        self.assertEqual(found['state'], 'failed')
        self.assertIn('ended before it finished starting', found['message'])
        self.engine.update_server({'id': server_id, 'isEnabled': False})
        self.assertEqual(state(), {'state': 'off'})

    def test_changing_the_sandbox_ends_the_connection_and_keeps_what_the_server_earned(self):
        """WP-188: the folders and the switches change how the server runs, not what it is: the running connection is
        ended, and its accepted tools, rules and tool list stay (`reset` false)."""
        server_id, _record = self.add(accept=['echo'])
        store = self.db.servers
        self.db.rules.add('mcp_tool', tool='echo', server_id=server_id)
        counts = self.engine.get_server({'id': server_id})['toolCounts']
        self.assertEqual(counts['accepted'], 1)
        shown = tempfile.mkdtemp(prefix='tureen-sandbox-')  # outside Tureen's data folder, which may not be shown
        self.addCleanup(os.rmdir, shown)

        def rules() -> int:
            with self.db._get_conn() as conn:
                return conn.execute('SELECT count(*) FROM approval_rules WHERE server_id=?', (server_id,)).fetchone()[0]
        # Whether the engine asked for the connection to end, at each change (a connection may end otherwise too).
        ends: list = []
        told = self.outside.changed
        patched = patch.object(self.outside, 'changed', lambda changed_id, end=False: (ends.append(end),
                                                                                       told(changed_id, end))[1])
        patched.start()
        self.addCleanup(patched.stop)
        # WP-224: the sandbox's network switch is such a change too, and WP-232's switch for a run's folders, which
        # the client declares only as the connection begins.
        for change in ({'roots': True}, {'containedNetwork': False},
                       {'containedFolders': [{'path': shown, 'write': False}]},
                       {'contained': True}, {'contained': False, 'containedFolders': []}):
            with self.subTest(change=change):
                running = None
                if not store.get(server_id)['contained']:
                    self.outside.tools(store.get(server_id), WAIT)
                    running = self.holder.started(server_id)
                    self.assertIsNotNone(running)
                ends.clear()
                changed = self.engine.update_server(dict(change, id=server_id))
                self.assertFalse(changed['reset'])
                self.assertEqual(ends, [True])
                if running is not None:
                    until(lambda running=running: gone(running.pid), WAIT, 'The connection was not ended')
                self.assertIsNone(self.holder.started(server_id))
                self.assertEqual(self.engine.get_server({'id': server_id})['toolCounts'], counts)
                self.assertIn('scripted__echo', self.names())
                self.assertEqual(rules(), 1)
        self.assertEqual(changed['server']['containedFolders'], [])
        self.assertFalse(changed['server']['contained'])

    def test_a_contained_server_where_the_sandbox_is_not_known_is_not_started_and_says_why(self):
        server_id, _record = self.add(accept=['echo'])
        self.outside.end(server_id)
        self.engine.update_server({'id': server_id, 'contained': True})
        with self.assertRaises(client.StartFailed) as failed:
            self.outside.tools(self.db.servers.get(server_id), WAIT)
        self.assertIn('is set to run in a sandbox, so it was not started', str(failed.exception))
        found = self.engine.get_server({'id': server_id})['state']
        self.assertEqual(found['state'], 'failed')
        self.assertIn('is set to run in a sandbox', found['message'])
        self.assertIsNone(self.holder.made[-1].child)  # nothing was started
        # A test of the server as it is kept is run contained too, and so is not started either.
        job = self.job({'id': server_id, **self.fields()})
        self.assertEqual(job['state'], 'failed')
        self.assertIn('is set to run in a sandbox', job['error'])

    def test_a_tool_s_own_switch_and_trust_level_and_a_changed_one_shown_with_what_changed(self):
        server_id, _record = self.add(accept=['echo', 'picture'])
        self.engine.set_server_tool({'id': server_id, 'tool': 'echo', 'isEnabled': False, 'trust': 'never_ask'})
        self.assertNotIn('scripted__echo', self.names())
        self.engine.set_server_tool({'id': server_id, 'tool': 'picture', 'isEnabled': True, 'trust': 'never_ask'})
        self.assertEqual(self.runtime.context.tools.get('scripted__picture').trust(), 'never_ask')
        tools = {item['name']: item for item in self.engine.get_server({'id': server_id})['tools']}
        self.assertEqual((tools['echo']['isEnabled'], tools['echo']['trust']), (False, 'never_ask'))
        self.assertEqual((tools['change']['mark'], tools['change']['description']), ('new', 'Changes something.'))
        # Accepting leaves a tool switched off as it is (F1); turning a new tool on accepts it, and on with the
        # server's level, a tool's own row goes.
        self.assertEqual(self.engine.accept_server_tools({'id': server_id, 'tools': ['echo', 'change']}),
                         {'accepted': 2})
        self.assertNotIn('scripted__echo', self.names())
        self.assertIn('scripted__change', self.names())  # no switch of its own: on once accepted
        self.engine.set_server_tool({'id': server_id, 'tool': 'picture', 'isEnabled': True, 'trust': None})
        self.assertEqual([row['tool'] for row in self.db.servers.tool_switches(server_id)], ['echo'])
        # A description changed since: both are given, and what changed.
        store = self.db.servers
        listed = {row['tool']: (row['definition'], row['fingerprint']) for row in store.tool_list(server_id)}
        changed = dict(listed['echo'][0], description='Says something else.')
        listed['echo'] = (changed, client.fingerprint(changed))
        self.engine.keep_server_tools(server_id, listed)
        echo = next(item for item in self.engine.get_server({'id': server_id})['tools'] if item['name'] == 'echo')
        self.assertEqual((echo['mark'], echo['changes'], echo['acceptedDescription'], echo['description']),
                         ('changed', ['description'], 'Says it back.', 'Says something else.'))
        self.assertNotIn('scripted__echo', self.names())
        # Its switch turned on accepts it as it now is (decision 3).
        self.engine.set_server_tool({'id': server_id, 'tool': 'echo', 'isEnabled': True, 'trust': 'never_ask'})
        echo = next(item for item in self.engine.get_server({'id': server_id})['tools'] if item['name'] == 'echo')
        self.assertEqual((echo['mark'], echo['isEnabled'], echo['description']), (None, True, 'Says something else.'))
        self.assertIn('scripted__echo', self.names())

    def test_a_command_is_refused_each_of_them(self):
        server_id, _record = self.add(accept=())
        command = self.client_of('command')
        for call, params in ((command.test_server, self.fields()),
                             (command.accept_server_tools, {'id': server_id, 'tools': ['echo']}),
                             (command.set_server_tool, {'id': server_id, 'tool': 'echo', 'isEnabled': False}),
                             (command.trust_server_tool, {'id': server_id, 'tool': 'change', 'fingerprint': 'f',
                                                          'trusted': True}),
                             (command.server_log, {'id': server_id})):
            with self.subTest(call=call.__name__):
                with self.assertRaises(ClientNotPermittedError):
                    call(params)
        self.assertEqual([made for made in self.holder.made if made.server['id'] != server_id], [])

    def test_a_marked_window_is_refused_each_of_them(self):
        server_id, _record = self.add(accept=())
        window = self.client_of('window', marked=True)
        for call, params in ((window.test_server, self.fields()),
                             (window.accept_server_tools, {'id': server_id, 'tools': ['echo']}),
                             (window.set_server_tool, {'id': server_id, 'tool': 'echo', 'isEnabled': True}),
                             (window.trust_server_tool, {'id': server_id, 'tool': 'change', 'fingerprint': 'f',
                                                         'trusted': True}),
                             (window.server_log, {'id': server_id})):
            with self.subTest(call=call.__name__):
                with self.assertRaises(ClientNotPermittedError):
                    call(params)
        self.assertEqual(self.db.servers.tool_switches(server_id), [])
        self.assertEqual([made for made in self.holder.made if made.server['id'] != server_id], [])

    def test_a_connection_that_drops_by_itself_is_told_and_failed(self):
        server_id, _record = self.add(accept=['echo'], life=5)
        state = lambda: self.engine.get_server({'id': server_id})['state']  # noqa: E731
        self.assertEqual(state(), {'state': 'connected'})
        told = len(self.told)
        until(lambda: state()['state'] == 'failed' and server_id in self.told[told:], WAIT,
              'The ending of the server was not told')
        self.assertIn('ended unexpectedly', state()['message'])
        # Ended by Tureen, it is told once, by whoever ended it.
        self.outside.end(server_id)
        self.assertEqual(state(), {'state': 'notStarted'})
        told = len(self.told)
        self.outside.tools(self.db.servers.get(server_id), WAIT)
        self.engine.update_server({'id': server_id, 'isEnabled': False})
        until(lambda: not self.holder.made[-1].alive, WAIT, 'The server switched off was not ended')
        # Starting, then connected; switched off, the engine tells the change itself, and the holder adds none.
        self.assertEqual(self.told[told:].count(server_id), 2)

    def test_the_log_s_end_from_a_whole_character_when_no_line_ends_in_it(self):
        server_id, _record = self.add(accept=())
        self.outside.end(server_id)
        path = client.log_path(self.folder, server_id)
        with open(path, 'wb') as file:
            file.write('é'.encode() * (server_calls.LOG_BYTES // 2 + 1) + b'x')  # one byte past: the window starts mid-é
        log = self.engine.server_log({'id': server_id})
        self.assertTrue(log['cut'])
        self.assertEqual(log['text'], 'é' * (server_calls.LOG_BYTES // 2 - 1) + 'x')
        with open(path, 'ab') as file:
            file.write(b'\nthe last line\n')
        log = self.engine.server_log({'id': server_id})
        self.assertEqual((log['text'], log['cut']), ('the last line\n', True))

    def in_the_flatpak(self):
        info = os.path.join(self.folder, 'flatpak-info')
        with open(info, 'w', encoding='utf-8') as file:
            file.write('[Application]\n')
        sandbox = patch.object(flatpak, 'FLATPAK_INFO', info)
        sandbox.start()
        self.addCleanup(sandbox.stop)

    def test_in_the_flatpak_no_server_over_stdio_is_kept_on_tested_or_started(self):
        words = flatpak.stdio_refused()
        server_id, _record = self.add(accept=['echo'])  # kept on before, as a native install's data would be
        self.outside.end(server_id)
        made = len(self.holder.made)
        self.in_the_flatpak()
        store = self.db.servers
        self.assertEqual(self.engine.get_server({'id': server_id})['state'], {'state': 'failed', 'message': words})
        # Every start is refused in words: a run's, and a test's.
        with self.assertRaises(client.StartFailed) as raised:
            self.outside.tools(store.get(server_id), WAIT)
        self.assertEqual(str(raised.exception), words)
        with self.assertRaises(client.StartFailed):
            self.holder.trial(dict(store.get(server_id), id='trial'))
        # The engine refuses a test of one, and to keep one on, added or changed.
        for call, params in ((self.engine.test_server, self.fields()),
                             (self.engine.add_server, dict(self.fields(), name='another')),
                             (self.engine.update_server, {'id': server_id, 'name': 'renamed'})):
            with self.subTest(call=call.__name__):
                with self.assertRaises(EngineError) as raised:
                    call(params)
                self.assertEqual(str(raised.exception), words)
        # Off, one is kept and changed, and may not be turned on.
        self.engine.update_server({'id': server_id, 'isEnabled': False})
        added = self.engine.add_server(dict(self.fields(), name='another', isEnabled=False))
        with self.assertRaises(EngineError):
            self.engine.update_server({'id': added['id'], 'isEnabled': True})
        self.assertEqual(self.engine.get_server({'id': added['id']})['state'], {'state': 'off'})
        # One over HTTP is not refused.
        self.engine.add_server({'name': 'remote', 'transport': 'http', 'url': 'http://127.0.0.1:9/mcp'})
        self.assertEqual(len(self.holder.made), made)  # nothing was started


# In a daemon of the tests' own, through the command line.

class DaemonTests(test_daemon.DaemonCase):
    """A daemon of the application's kinds under the real policy, its store holding a scripted server of each form
    over stdio and one over HTTP at the trust level `ask`, their lists kept and accepted through the repository before
    it starts: it registers them as it opens."""

    def setUp(self):
        super().setUp()
        self.harness = Harness(script_of(os.path.join(self.base, 'web-record'), form='second'), life=LIFE + 30)
        self.addCleanup(self.harness.stop)
        os.makedirs(self.data, exist_ok=True)
        db = DatabaseManager(os.path.join(self.data, 'tureen.db'))
        try:
            store = db.servers
            self.ids = {}
            for name, fields in (('first', {'transport': 'stdio', 'command': sys.executable,
                                            'arguments': [str(SCRIPT), json.dumps(script_of(
                                                os.path.join(self.base, 'first-record'), form='first'))]}),
                                 ('second', {'transport': 'stdio', 'command': sys.executable,
                                             'arguments': [str(SCRIPT), json.dumps(script_of(
                                                 os.path.join(self.base, 'second-record'), form='second'))]}),
                                 ('web', {'transport': 'http', 'url': self.harness.url})):
                server_id = store.add(dict(fields, name=name))['id']
                store.keep_tool_list(server_id, {item['name']: (item, client.fingerprint(item)) for item in TOOLS})
                store.accept(server_id, ['echo', 'picture', 'change'])
                self.ids[name] = server_id
        finally:
            db.close()

    def tureen(self, *argv) -> tuple:
        """`tureen ARGV` in this process, a command that is not marked: (status, standard output, error)."""
        return run_main(list(argv), runtime=self.runtime, data=self.data, command=self.command(test_daemon.GRACE,
                                                                                               '--app'))

    def test_tools_list_and_a_typed_call_in_each_form_and_over_http_while_tureen_s_mcp_clients_get_none(self):
        self.attach(extra=('--app',))
        status, out, err = self.tureen('tools', 'list', '--json')
        self.assertEqual(status, 0, err)
        names = [item['name'] for item in json.loads(out)['tools']]
        outside_names = sorted(name for name in names if '__' in name)
        self.assertEqual(outside_names, sorted(f'{server}__{name}' for server in ('first', 'second', 'web')
                                               for name in ('echo', 'picture', 'change')))
        for server in ('first', 'second', 'web'):
            with self.subTest(server=server):
                status, out, err = self.tureen('tools', 'call', f'{server}__echo', '--args', '{"q": "hi"}')
                self.assertEqual(status, 0, err)
                self.assertIn('echoed', out)
        # A tool not marked read-only, typed, runs with no question at the trust level `ask` (decision 6).
        status, out, err = self.tureen('tools', 'call', 'first__change')
        self.assertEqual(status, 0, err)
        self.assertIn('changed', out)
        recorded = [json.loads(line) for name in ('first', 'second')
                    for line in open(os.path.join(self.base, f'{name}-record'), encoding='utf-8') if line.strip()]
        self.assertEqual([line['params']['name'] for line in recorded if line.get('method') == 'tools/call'],
                         ['echo', 'change', 'echo'])
        self.assertEqual([body['params']['name'] for body in self.harness.bodies() if body.get('method') == 'tools/call'],
                         ['echo'])
        # An MCP client of Tureen's own lists none of them, and calls none.
        mcp = McpClient(self.path)
        self.addCleanup(mcp.close)
        mcp.initialize(name='Editor')
        offered = [item['name'] for item in mcp.call('tools/list', {})['result']['tools']]
        self.assertTrue(offered)
        self.assertFalse([name for name in offered if '__' in name])
        refused = mcp.tool('first__echo', {'q': 'hi'})
        self.assertEqual(refused['error']['message'], 'Unknown tool: first__echo')
        self.assertEqual([line['params']['name'] for line in
                          (json.loads(line) for line in open(os.path.join(self.base, 'first-record'),
                                                             encoding='utf-8') if line.strip())
                          if line.get('method') == 'tools/call'], ['echo', 'change'])

    def test_in_the_flatpak_the_daemon_starts_no_server_over_stdio_and_one_over_http_is_called(self):
        self.attach(extra=('--app', '--flatpak'))
        status, out, err = self.tureen('tools', 'call', 'first__echo', '--args', '{"q": "hi"}')
        self.assertNotEqual(status, 0)
        self.assertIn('a server started over stdio would run outside the sandbox', out + err)
        self.assertFalse(os.path.exists(os.path.join(self.base, 'first-record')))  # never started
        status, out, err = self.tureen('tools', 'call', 'web__echo', '--args', '{"q": "hi"}')
        self.assertEqual(status, 0, err)
        self.assertIn('echoed', out)


if __name__ == '__main__':
    unittest.main()
