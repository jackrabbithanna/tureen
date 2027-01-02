"""No result is a count alone (WP-277): what a model reads of every built-in tool's largest answer, through the
executor of a real engine with a scripted run, holds part of the answer or the handle and a way to read it that the
run has; `read_result`, which pages a stored result or reads one part of a stored JSON, alone and in a run with no
folder, a chat and a sub-agent; the executor storing a structured result too large to read that its tool did not
store; and `read` a file's alone. The file tools' rows run at a small context, the one of before, a large one and none
(WP-279): what each gives is within its own figure and its note. Hosts, stores and outputs are scripted in memory; no
provider is called, no process is started and nothing large is written to disk."""
import contextlib
import json
import os
import re
import tempfile
import unittest
import uuid
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from pdf_kit import pdf
from provider_fixture import provider_patch
from skill_kit import rows_of, write_skill
from src.agent import ask_user as asks
from src.agent import context as contexts
from src.agent import plan as plans
from src.agent import plan_document as documents
from src.agent import draw_diagram as drawing
from src.agent import create_skill, presets, skill_list, skill_tools
from src.agent import recipe as recipes
from src.agent import subagents
from src.diagrams import files
from src.engine import events as ev
from src.engine import records as rec
from src.mcp.client import Listed
from src.notes_store import EVERYWHERE, in_folder
from src.tools import Caller, ToolContext, ToolRegistry, ToolResult
from src.tools import executor as executor_module
from src.tools import finding, memory, notify, project_diagram, project_plans
from src.tools import project_plan_changes as changing
from src.tools import os as os_tools
from src.tools import git as git_tools
from src.tools import os_shell, runner, web
from src.tools import tureen as tureen_module
from src.tools.os import files_alone
from src.tools.registry import ToolSet
from src.tools.tureen import ReadResult
from src.tools.types import READ, READ_RESULT, Risk, how_to_read, result_bytes
from test_agent_subagents import RecipeChildCase, SubagentCase, recipe_doc, spawn, spawn_recipe, wait
from test_chat_run import LoopCase, answering, call as chat_call, done, piece
from test_model_tools import Patched
from test_tool_executor import ExecutorCase, call
from test_tureen_tools import BIG_HOSTS, add_collection, store
from tool_kit import KitTool, _object, handle_tools

ROOT = Path(__file__).resolve().parents[1]
MEGABYTE = 1024 * 1024
# What a note must never say without a handle after it, and the tools a note may name as a way to read.
UNREAD = ('cannot be read', 'not stored', 'too large to give here')
NAMED = (READ_RESULT, 'view_image', 'wait_agent')
HANDLE = re.compile(r'\b[a-z]+#[0-9]+\b')
CALLER = Caller('a41d', 'one', True)
# The contexts the file tools' rows run at (WP-279): a small model's, the one every model read as before, a large one's,
# and one not known; and the room a result's head and note may take beside what its tool gives of the answer.
CONTEXTS = (8192, 32768, 131072, None)
NOTE_ROOM = 1024


def caller(context):
    return Caller('a41d', 'one', True, context)


def figure(context, today, twice=False):
    """The most bytes a file tool gives of an answer at `context`, `today` its cap where the context is not known, by
    the arithmetic of WP-279 and not by its helper: the round's figure, doubled for `read` and `fetch_url`."""
    if context is None:
        return today
    return contexts.RESULT_BYTES_PER_TOKEN * contexts.result_tokens(None, None, context) * (2 if twice else 1)


def lines(size, width=60):
    """A text of numbered lines, `size` characters at least."""
    made, number = [], 0
    while sum(map(len, made)) < size:
        made.append(f'line {number} '.ljust(width, '.') + '\n')
        number += 1
    return ''.join(made)


def wide(size):
    """One line of `size` characters, with a character of four bytes as UTF-8 every so often."""
    return ''.join('😀' if number % 7 == 0 else 'x' for number in range(size))


def rows(size):
    """A JSON value of about `size` bytes as compact JSON: rows of words."""
    return {'rows': [{'number': number, 'words': 'word ' * 40} for number in range(size // 220 + 1)]}


TEXTS = {'lines': lines, 'wide': wide, 'line': lambda size: 'y' * size}


class Make(KitTool):
    """Makes in memory, and stores as `kind`: a text (`what`, of `size` characters, `TEXTS`), or a structured value
    (`rows`). With `keep` false it stores nothing, and gives the structured value back as its result's."""
    name, title, risk_class, kind = 'kit_make', 'Make', READ, 'text'
    description = 'Make something large.'
    input_schema = _object({'what': {'type': 'string'}, 'size': {'type': 'integer'}, 'keep': {'type': 'boolean'},
                            'kind': {'type': 'string'}, 'bad': {'type': 'boolean'}})

    def run(self, args, ctx, cancel):
        size = args.get('size', MEGABYTE)
        if args.get('what') == 'rows':
            value = rows(size)
            if args.get('bad'):  # a host that is not a string: the executor refuses the result
                return ToolResult(summary='Done.', structured=value, host=5)  # type: ignore[arg-type]
            if args.get('keep') is False:
                return ToolResult(summary='Done.', structured=value)
            handle = ctx.store_artifact(args.get('kind', 'text'), structured=value)
        else:
            handle = ctx.store_artifact('text', text=TEXTS[args.get('what', 'lines')](size))
        return ToolResult(artifact=handle, summary=f'made {handle}')


class Stand(KitTool):
    """A tool of a registry of the test's own under a built-in tool's name, whose answer is made by the code that
    makes that tool's (`made(args, ctx)`): where the tool itself cannot run here (a command, a sub-agent)."""

    def __init__(self, name, made, kind=None):
        super().__init__()
        self.name, self.title, self.kind = name, name, kind
        self.description = f'Stands for {name}.'
        self.input_schema = {'type': 'object', 'properties': {}}
        self.made = made

    def run(self, args, ctx, cancel):
        return self.made(args, ctx)


def page_of(content):
    """The text of a page as `read_result` gives it: what is between its head and its note."""
    body = content.split('\n\n', 1)[1]
    return body.rsplit('\n\n[', 1)[0] if body.endswith(']') and '\n\n[' in body else body


def next_offset(content):
    found = re.search(r'read_result again with offset ([0-9]+) to go on', content)
    return int(found.group(1)) if found else None


class Fake:
    """`ToolContext.read_artifact` over artifacts in memory, and `{"ref"}` values as the executor puts them in."""

    def __init__(self):
        self.held = {}
        self.reads = 0

    def add(self, handle, data, media):
        made = str(uuid.uuid4())  # as a store's: `read_result` keeps the text last read by its artifact's id
        self.held[made] = (data.encode('utf-8') if isinstance(data, str) else data, media)
        return {'ref': handle, 'artifactId': made, 'mediaType': media, 'size': len(self.held[made][0])}

    def read(self, artifact_id):
        self.reads += 1
        return self.held[artifact_id]


def fetching(text):
    """`fetch_url` with its fetch, resolving and extracting scripted, the page's text `text`: a context's patches."""
    def confirm(tool, args, ctx, risk):
        return replace(risk, carried=web.Checked(web.target_of(args['url']), ('93.184.216.34',)))
    page = SimpleNamespace(content_type='text/plain', body=b'plain', url='https://example.org/big')
    stack = contextlib.ExitStack()
    for patched in (patch.object(web.FetchUrl, 'confirm', confirm), patch.object(web, 'fetch', return_value=page),
                    patch.object(web, 'extract', return_value=({'text': text, 'title': 'Big'}, 'text/plain'))):
        stack.enter_context(patched)
    return stack


class ReadResultTests(unittest.TestCase):
    """`read_result` alone, over artifacts in memory."""

    def setUp(self):
        self.fake = Fake()
        self.ctx = ToolContext(read_artifact=self.fake.read, reads_results=True)
        self.tool = ReadResult()

    def read(self, ref, **args):
        return self.tool.run({'result': ref, **args}, self.ctx, None)

    def pages(self, ref, **args):
        """Every page from the start, as a model would go on: their texts, and the last page's words."""
        found, offset = [], 0
        for _turn in range(1000):
            made = self.read(ref, offset=offset, **args)
            self.assertIsNone(made.error, made.error)
            self.assertLessEqual(len(made.summary.encode('utf-8')), result_bytes(self.ctx))
            self.assertEqual(made.content, [{'type': 'text', 'text': page_of(made.summary)}])
            found.append(page_of(made.summary))
            offset = next_offset(made.summary)
            if offset is None:
                return found, made.summary
        self.fail('The pages never ended')

    def test_a_megabyte_of_lines_pages_to_its_end_whole_and_the_last_page_says_so(self):
        text = lines(MEGABYTE)
        found, last = self.pages(self.fake.add('text#3', text, 'text/plain'))
        self.assertEqual(''.join(found), text)
        self.assertGreater(len(found), 60)
        self.assertTrue(all(page.endswith('\n') for page in found))  # each ends at a line break where it can
        self.assertTrue(last.endswith('\n\n[That is the end of text#3.]'), last[-80:])
        first = self.read(self.fake.add('text#3', text, 'text/plain'))
        self.assertTrue(first.summary.startswith(f'text#3 — characters 0 to {len(found[0])} of {len(text)}:\n\n'))
        self.assertIn(f'[More follows: read_result again with offset {len(found[0])} to go on.]', first.summary)

    def test_one_line_of_a_megabyte_and_four_byte_characters_at_the_edges_page_to_their_end_whole(self):
        for name, text in (('line', 'y' * MEGABYTE), ('wide', wide(200_000))):
            with self.subTest(name):
                found, _last = self.pages(self.fake.add(f'text#{len(name)}', text, 'text/plain'))
                self.assertEqual(''.join(found), text)
                self.assertGreater(len(found), 2)

    def test_a_small_text_is_given_whole_and_a_limit_gives_fewer_characters(self):
        ref = self.fake.add('text#1', 'Hello there.', 'text/plain')
        self.assertEqual(self.read(ref).summary, 'text#1 — all 12 characters:\n\nHello there.')
        self.assertEqual(self.read(ref, offset=6, limit=3).summary,
                         'text#1 — characters 6 to 9 of 12:\n\nthe\n\n[More follows: read_result again with offset 9 to '
                         'go on.]')

    def test_a_path_reaches_one_hit_of_stored_passages_and_a_stored_json_reads_as_indented_json(self):
        value = {'hits': [{'title': f'Doc {number}', 'text': f'Passage {number}.'} for number in range(6)]}
        ref = self.fake.add('passages#1', json.dumps(value), 'application/json')
        fourth = self.read(ref, path='hits[3]')
        shown = json.dumps(value['hits'][3], ensure_ascii=False, indent=1)
        self.assertEqual(fourth.summary, f'passages#1 hits[3] — all {len(shown)} characters:\n\n{shown}')
        self.assertEqual(self.read(ref, path='.hits[3].text').summary,
                         'passages#1 hits[3].text — all 10 characters:\n\nPassage 3.')
        whole = self.read(ref, limit=100000).summary
        self.assertEqual(page_of(whole), json.dumps(value, ensure_ascii=False, indent=1))

    def test_what_cannot_be_read_is_said_in_words(self):
        image = self.fake.add('image#2', b'\x89PNG', 'image/png')
        self.assertEqual(self.read(image).error, 'image#2 is an image (image/png), not text: look at it with view_image '
                                                 '{"image": {"ref": "image#2"}}.')
        audio = self.fake.add('text#9', b'RIFF', 'audio/wav')
        self.assertEqual(self.read(audio).error, 'text#9 is audio/wav, 4 bytes, not text, so read_result does not '
                                                 'read it.')
        value = self.fake.add('decision#1', json.dumps({'answers': {'age': 3}}), 'application/json')
        self.assertEqual(self.read(value, path='answers.size').error,
                         'The path .answers.size leads nowhere in decision#1: there is no .size in '
                         'decision#1.answers.')
        self.assertEqual(self.read(value, path='answers[').error,
                         'answers[ is not a path: write one as hits[3], hits[3].text or title.')
        plain = self.fake.add('text#2', 'just words', 'text/plain')
        self.assertIn('holds plain text, not structured data', self.read(plain, path='hits').error)
        self.assertEqual(self.read(plain, offset=10).error, 'text#2 has 10 characters; offset 10 is past its end.')
        empty = self.fake.add('text#4', '', 'text/plain')
        self.assertEqual(self.read(empty).summary, 'text#4 is empty: it holds no characters.')
        self.assertEqual(self.read({'ref': 'text#5'}).error, 'There is no stored result text#5 in this session.')


class BoundTests(unittest.TestCase):
    """A page with its head and note within the measure whatever the path and the measure (WP-277's fix round); the
    most a stored result may be to be paged; one parse for the pages of one result."""

    def setUp(self):
        self.fake = Fake()
        self.ctx = ToolContext(read_artifact=self.fake.read, reads_results=True)
        self.tool = ReadResult()

    def read(self, ref, **args):
        return self.tool.run({'result': ref, **args}, self.ctx, None)

    def test_a_last_page_under_a_long_path_of_four_byte_characters_fills_the_room_and_stays_within_the_measure(self):
        key = '😀' * tureen_module.PATH_CHARACTERS
        first_text = 'a' * 100_000
        ref = self.fake.add('decision#1', json.dumps({key: first_text}), 'application/json')
        first = self.read(ref, path=key)
        self.assertIsNone(first.error, first.error)
        shown = '😀' * (tureen_module.PATH_SHOWN - 1) + '…'
        self.assertTrue(first.summary.startswith(f'decision#1 {shown} — characters 0 to '), first.summary[:300])
        room = len(page_of(first.summary))
        # A text whose last page is as long as the first: it fills the room, and carries the end's note.
        ref = self.fake.add('decision#2', json.dumps({key: 'b' * (2 * room)}), 'application/json')
        last = self.read(ref, path=key, offset=room)
        self.assertEqual(len(page_of(last.summary)), room)
        self.assertTrue(last.summary.endswith(f'\n\n[That is the end of decision#2 {shown}.]'), last.summary[-300:])
        for made in (first, last):
            self.assertLessEqual(len(made.summary.encode('utf-8')), result_bytes(self.ctx))

    def test_at_a_measure_of_one_kib_every_page_of_four_byte_characters_fits_and_the_pages_join_whole(self):
        text = ''.join('😀' if number % 3 else 'x\n'[number % 2] for number in range(6000))
        name = 'text#12 ' + '😀' * (tureen_module.PATH_SHOWN - 1) + '…'
        for offset in range(0, len(text), 37):
            made = tureen_module._page_of(name, text, offset, None, 1024)
            self.assertLessEqual(len(made.summary.encode('utf-8')), 1024, offset)
        joined, offset = [], 0
        while offset < len(text):
            made = tureen_module._page_of(name, text, offset, None, 1024)
            page = made.content[0]['text']
            self.assertTrue(page)
            joined.append(page)
            offset += len(page)
        self.assertEqual(''.join(joined), text)

    def test_a_stored_result_past_the_most_read_is_not_read_and_says_how_to_put_a_part_in(self):
        big = tureen_module.READ_MOST + 1
        made = self.read({'ref': 'decision#4', 'artifactId': 'nowhere', 'mediaType': 'application/json',
                          'size': big})
        self.assertEqual(made.error, f'decision#4 is {big} bytes, more than the {tureen_module.READ_MOST} bytes read_result '
                                     'pages, so it is not read here; {{decision#4.path}} puts one part of it into a '
                                     'later call\'s text, such as {{decision#4.hits[3].text}}.')
        made = self.read({'ref': 'text#4', 'artifactId': 'nowhere', 'mediaType': 'text/plain', 'size': big})
        self.assertEqual(made.error, f'text#4 is {big} bytes, more than the {tureen_module.READ_MOST} bytes read_result '
                                     'pages, so it is not read here; {{text#4}} puts it into a later call\'s text.')
        self.assertEqual(self.fake.reads, 0)

    def test_the_pages_of_one_stored_json_read_and_parse_it_once(self):
        ref = self.fake.add('text#2', json.dumps(rows(200_000)), 'application/json')
        with patch.object(tureen_module, '_as_text', wraps=tureen_module._as_text) as made:
            first = self.read(ref)
            second = self.read(ref, offset=next_offset(first.summary))
            self.assertIsNone(second.error)
            self.assertEqual(made.call_count, 1)
            self.assertEqual(self.fake.reads, 1)
            # Another value read is read anew, and the first again after it.
            other = self.fake.add('text#3', 'words', 'text/plain')
            self.read(other)
            self.read(ref, offset=10)
        self.assertEqual(self.fake.reads, 3)
        self.assertEqual(made.call_count, 2)


class PassageWordsTests(unittest.TestCase):
    """What a search too long to read whole says of the passages that follow, in each form, with read_result and
    without it."""

    def heading(self, texts, reads):
        made = tureen_module._passages_shown('6 passages found, stored as passages#1.', texts, 'passages#1',
                                             ToolContext(reads_results=reads))
        self.assertLessEqual(len(made.encode('utf-8')), result_bytes(None))
        return made.split('\n\n', 1)[0]

    def test_each_form_is_whole_sentences(self):
        small, large, huge = 'p' * 100, 'q' * 6000, 'r' * 40_000
        found = {(name, reads): self.heading(texts, reads)
                 for name, texts in (('all', [small] * 3), ('some', [large] * 4), ('cut', [huge, small]),
                                     ('one', [small]))
                 for reads in (True, False)}
        start = '6 passages found, stored as passages#1. '
        self.assertEqual(found['all', True], start + 'All 3 follow. read_result {"result": {"ref": "passages#1"}} '
                                                     'reads it a page at a time, and {{passages#1}} puts it into a '
                                                     'later call\'s text.')
        self.assertEqual(found['all', False], start + 'All 3 follow. Write {{passages#1}} in a later call to put it '
                                                      'into text.')
        self.assertEqual(found['one', False], start + 'It follows. Write {{passages#1}} in a later call to put it into '
                                                      'text.')
        self.assertEqual(found['some', True], start + 'Passages 1 to 2 follow. read_result {"result": {"ref": '
                                                      '"passages#1"}, "path": "hits[2]"} reads one part of it, and '
                                                      '{{passages#1.hits[2]}} puts that part into a later call\'s text.')
        self.assertEqual(found['some', False], start + 'Passages 1 to 2 follow. Write {{passages#1.hits[2]}} in a '
                                                       'later call to put that part of it into text.')
        self.assertEqual(found['cut', True], start + 'The first passage follows, cut to fit. read_result {"result": '
                                                     '{"ref": "passages#1"}, "path": "hits[0]"} reads one part of it, '
                                                     'and {{passages#1.hits[0]}} puts that part into a later call\'s '
                                                     'text.')
        self.assertEqual(found['cut', False], start + 'The first passage follows, cut to fit. Write '
                                                      '{{passages#1.hits[0]}} in a later call to put that part of it '
                                                      'into text.')


class QuietTests(unittest.TestCase):
    def test_a_failed_quiet_git_names_no_handle(self):
        # Git's runs for its own sake keep their output under a name of their own: its words name no handle.
        def through(argv, shown, working, seconds=None, cancel=None, store=None):
            text = lines(MEGABYTE)
            kept = store('text', text=text)
            return runner.Ran(command=shown, where='on this computer', folder=working, code=1, signal=None,
                              timed_out=False, cancelled=False, stage=None, tail=text[-runner.TAIL_BYTES:], cut=True,
                              artifact=kept, size=len(text), left_out=0, seconds=1.0, waited=0.0, limit=60.0, left=(),
                              held_open=False)
        code, text, ran = git_tools._quietly(['git', 'status'], 'git status', '/', [], 60.0, None, through=through)
        self.assertEqual((code, len(text)), (1, len(lines(MEGABYTE))))
        words = ran.words()
        self.assertIn(f'The end of its output ({len(text)} bytes in all).', words)
        self.assertNotIn('kept as', words)
        self.assertNotIn('{{', words)


class KeepTests(unittest.TestCase):
    def test_nothing_is_stored_for_a_stopped_call_or_an_ill_typed_result(self):
        stored = []
        ctx = ToolContext(store_artifact=lambda *args, **kwargs: stored.append(kwargs) or 'text#1')
        stopped = SimpleNamespace(is_cancelled=lambda: True)
        result = ToolResult(summary='Done.', structured=rows(MEGABYTE))
        executor_module._keep_whole(result, ctx, stopped)
        bad = ToolResult(summary='Done.', structured=rows(MEGABYTE), host=5)
        executor_module._keep_whole(bad, ctx, None)
        self.assertEqual((stored, result.artifact, bad.artifact), ([], None, None))
        executor_module._keep_whole(result, ctx, SimpleNamespace(is_cancelled=lambda: False))
        self.assertEqual((len(stored), result.artifact), (1, 'text#1'))


class NoteTests(unittest.TestCase):
    def test_how_to_read_names_read_result_only_where_the_run_has_it(self):
        reads, plain = ToolContext(reads_results=True), ToolContext()
        self.assertEqual(how_to_read('text#3', reads, offset=24000),
                         'read_result {"result": {"ref": "text#3"}, "offset": 24000} reads on, and {{text#3}} puts it '
                         'whole into a later call\'s text.')
        self.assertEqual(how_to_read('text#3', reads),
                         'read_result {"result": {"ref": "text#3"}} reads it a page at a time, and {{text#3}} puts it '
                         'into a later call\'s text.')
        self.assertEqual(how_to_read('passages#1', reads, path='hits[3]'),
                         'read_result {"result": {"ref": "passages#1"}, "path": "hits[3]"} reads one part of it, and '
                         '{{passages#1.hits[3]}} puts that part into a later call\'s text.')
        for ctx in (plain, None):
            self.assertEqual(how_to_read('text#3', ctx, offset=5), 'Write {{text#3}} in a later call to put it into '
                                                                   'text.')
            self.assertEqual(how_to_read('passages#1', ctx, path='hits[3]'),
                             'Write {{passages#1.hits[3]}} in a later call to put that part of it into text.')
        # A call with no figure of its own reads the fixed 16 KiB; the log keeps as much of a result, whatever the model.
        self.assertEqual((result_bytes(None), result_bytes(ToolContext()), executor_module.LOG_BYTES), (16384,) * 3)

    def test_no_note_in_the_source_says_a_result_cannot_be_read_here(self):
        found = [str(path.relative_to(ROOT)) for path in (ROOT / 'src').rglob('*.py')
                 if 'cannot be read here' in path.read_text(encoding='utf-8')]
        self.assertEqual(found, [])

    def test_read_reads_files_alone_in_words_that_name_the_way_the_run_has(self):
        self.assertEqual(files_alone({'ref': 'text#3'}, ToolContext(reads_results=True)),
                         'read reads files alone. Read a stored result with read_result {"result": {"ref": '
                         '"text#3"}}.')
        self.assertEqual(files_alone({'ref': 'text#3'}, ToolContext()),
                         'read reads files alone. Write {{text#3}} in a later call to put it into text.')


class RecipeTests(unittest.TestCase):
    def test_a_recipe_whose_step_reads_a_handle_with_read_fails_its_check(self):
        # `read` is a tool for files: a recipe whose step names it works in a folder, and such a recipe has a prompt,
        # not steps; it is refused before any step's arguments are looked at, a handle among them.
        document = {'format': 1, 'name': 'Replay', 'steps': [
            {'tool': 'kit_make', 'args': {}}, {'tool': 'read', 'args': {'path': {'ref': 'text#1'}}}]}
        self.assertEqual(recipes.check(document), [{
            'field': 'steps', 'message': 'steps: a recipe that works in a folder, with tools for files and commands, '
                                         'has a prompt, not steps: a recipe’s fixed steps write no file and run no '
                                         'command.'}])


class FitsCase(ExecutorCase):
    """The engine's executor with the product's tools, the kit's and `kit_make`, a folder the test made granted
    trusted, and the run's replies scripted: each call of `reply` is one reply's calls in a run of its own of the
    session `session`."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='tureen-fits-')
        self.addCleanup(temp.cleanup)
        root = os.path.realpath(temp.name)
        self.work, home = os.path.join(root, 'work'), os.path.join(root, 'home')
        os.makedirs(self.work)
        os.makedirs(home)
        self.session = str(uuid.uuid4())
        super().setUp()
        self.db.folders.environ = {'HOME': home}
        self.db.folders.add(self.work, trust='trusted')
        self.db.settings.set('approval.network', 'never')

    def open(self):
        self.kit.update((tool.name, tool) for tool in self.__dict__.setdefault('extra', [*handle_tools(), Make()]))
        runtime = super().open()
        if not runtime.context.storage.db.knowledge.knowledge_collections():
            add_collection(runtime.context.storage)
        return runtime

    def tools(self, names, stands=()):
        """The set a run has: the product's and the kit's `names`, or, with `stands`, a registry of the test's own
        that holds them in place of the product's of the same name."""
        if not stands:
            return self.runtime.context.tools.tool_set(names)
        registry = ToolRegistry()
        given = {stand.name: stand for stand in stands}
        registry.register('kit', [given.get(name) or self.runtime.context.tools.get(name) for name in names])
        return registry.tool_set(names)

    def replies(self, tools, *replies, folder=False, by=CALLER):
        """Run each reply's calls in turn, in one run of the session, with the tool set `tools`, the model `by` calling:
        what each settled."""
        made = []

        def action(calls):
            def run(context):
                found = self.executor.run_calls(context, tools, calls, caller=by)
                made.append(found.settled)
                return found.ask
            return run
        record = {'kind': 'agent', 'folder': self.work} if folder else {'kind': 'agent'}
        self.run_script([[action(calls) for calls in replies]], record, context_id=self.session)
        return made

    def assert_fits(self, content, names, part, most=None):
        """What a model reads holds `part`, is within what its tool may give (`most`, the measure where None) and its
        note's room, says nothing cannot be read without a handle after it, and names no way to read that the run does
        not have."""
        self.assertIn(part, content)
        most = result_bytes(None) if most is None else most
        self.assertLessEqual(len(content.encode('utf-8')), most + NOTE_ROOM, 'past what its tool may give')
        lowered = content.lower()
        for word in UNREAD:
            for found in re.finditer(re.escape(word), lowered):
                self.assertRegex(content[found.end():found.end() + 400], HANDLE, f'"{word}" with no handle after it')
        for name in NAMED:
            if name in content:
                self.assertIn(name, names, f'{name} is named but the run does not have it')


# One row for every tool the app registers that is not an outside server's, `find_tools`, `call_tool` and the tools of skills,
# which no registry holds: the class whose test drives it to its largest answer, and what that is.
TABLE = {
    'search_collection': ('ProductRows', 'a search at its default budget, 8,000 tokens of passages'),
    'list_models': ('ProductRows', 'a catalogue of 5,000 chat models over eight hosts (WP-275 fits it)'),
    'view_image': ('ProductRows', 'an image of the session'),
    'read_result': ('ProductRows', 'a stored text of 1 MB, its first page'),
    'read_document': ('ProductRows', 'a document of 1 MB, its first page'),
    'create_collection': ('ProductRows', 'a collection of the longest name; and, refused, the models of 5,000 on a host'),
    'add_to_collection': ('ProductRows', 'a stored text of 1 MB, the longest title, its embeddings scripted'),
    'read_resource': ('ProductRows', 'a resource of 1 MB of an outside server, scripted; and a list of 2,000'),
    'render_diagram': ('ProductRows', 'a diagram with a title of 20,000 characters and a text form of 1 MB, scripted (WP-400)'),
    'fetch_url': ('ProductRows', 'a page of 1 MB of text, its fetch and resolving scripted'),
    'generate_text': ('ModelRows', 'a reply of 1 MB from a scripted host'),
    'decide': ('ModelRows', 'a decision of every question of the fixture, stored as decision#n'),
    'generate_image': ('ModelRows', 'two images from a scripted host, stored as image#n'),
    'web_search': (None, 'the model\'s host runs it as it answers (`tools.host_search`): a call of it is never run, '
                         'so it has no result here'),
    'ls': ('FileRows', 'a folder of 50,000 entries, listed from memory'),
    'find': ('FileRows', '50,000 matches, walked from memory'),
    'grep': ('FileRows', '50,000 matching lines, searched from memory'),
    'read': ('FileRows', 'a file past its cap of lines and bytes'),
    'write': ('FileRows', 'a new file of 5,000 lines: a diff too long to show'),
    'edit': ('FileRows', 'an edit that adds 5,000 lines: a diff too long to show'),
    'export_diagram': ('FileRows', 'a new picture of a diagram with a title of 20,000 characters (WP-399)'),
    'shell': ('FileRows', 'an output of 1 MB, its command scripted (the sandbox is not here): `os_shell`\'s result'),
    'command': ('FileRows', 'a kept command\'s report of an output of 1 MB, scripted: the same result as `shell`\'s'),
    'git': ('FileRows', 'an output of 1 MB, git scripted: the runner\'s words as the git tool gives them'),
    'update_plan': ('AgentRows', 'its one sentence (`plan.UPDATED`): a plan is not given back'),
    'write_plan': ('AgentRows', 'its one sentence (`plan_document.KEPT`) for a document with no faulty diagram: the document is not given back'),
    'draw_diagram': ('AgentRows', 'a diagram read by its name whose source is at its bound (WP-401)'),
    'notify': ('AgentRows', 'the longest of its five sentences (WP-372): the message is not given back'),
    'remember': ('AgentRows', 'its longest sentence (WP-374): the note is not given back'),
    'recall': ('AgentRows', 'four hundred notes at their longest, all of which hold the word (WP-374)'),
    'forget': ('AgentRows', 'its longest sentence (WP-374)'),
    'project_plans': ('AgentRows', 'a list of 300 sections and a page of 100 tasks at their longest (WP-466)'),
    'write_project_plan': ('AgentRows', 'the tasks and the links at their longest that a version leaves with none (WP-466)'),
    'update_project_tasks': ('AgentRows', 'a hundred tasks at their longest taken in one call (WP-466)'),
    'draw_project_diagram': ('AgentRows', 'a page of a diagram whose source is at its bound, its title at its longest (WP-468)'),
    'ask_user': ('AgentRows', 'four questions at their longest, each answered in words at their longest (WP-290)'),
    'create_skill': ('AgentRows', 'what the check noted of a skill, 50 findings at their longest (WP-312)'),
    'spawn_agent': ('AgentRows', 'its id and name, and the note on a recipe\'s skills, the most it gives'),
    'wait_agent': ('AgentRows', '200 sub-agents ended with answers of 20,000 characters, each with a plan whose step in '
                                'progress is 500 characters (WP-284)'),
    'send_input': ('AgentRows', 'its state, the most it gives'),
    'close_agent': ('AgentRows', 'its state, the most it gives'),
    'list_agents': ('AgentRows', '200 sub-agents, each with a plan whose step in progress is 500 characters'),
    'find_tools': ('AgentRows', 'matches among 200 outside tools with long descriptions'),
    'call_tool': ('AgentRows', 'arguments that do not fit, with a schema of 100 KB: the tool\'s own result is its row'),
    'load_skill': ('SkillRows', 'a SKILL.md of 256 KiB with a compatibility line at its longest, and a folder of 20,000 '
                                'names beside it'),
    'read_skill_resource': ('SkillRows', 'the pages of that SKILL.md, and the folder\'s 20,000 names'),
    'search_skills': ('SkillRows', 'a list of 2,000 skills with long descriptions, all of which match'),
}


class GuardTests(FitsCase):
    def test_every_tool_the_app_registers_has_a_row(self):
        registry = self.runtime.context.tools
        built_in = [name for name in registry.names() if registry.source(name) != 'kit'
                    and not finding.is_outside(registry.get(name))]
        # This case's kit holds a `shell` of its own (`test_tool_executor.Push`) in place of the app's.
        self.assertEqual(registry.source('shell'), 'kit')
        self.assertEqual(sorted(TABLE), sorted([*built_in, 'shell', finding.NAME, finding.CALL, *presets.SKILL_TOOLS]))
        for name, (case, why) in TABLE.items():
            self.assertTrue(why)
            if case is not None:
                self.assertTrue(hasattr(globals()[case], f'test_{name}'), name)


class Rows(FitsCase):
    """Each row twice: with `read_result` in the run's set and without it."""

    def both(self, name, before, calls, part, names=(), stands=(), folder=False, reader=True, by=CALLER, most=None):
        """Run `before` then `calls` in a run whose set is `name`, `names`, `view_image` and the kit's maker, with and
        without `read_result`, the model `by` calling: the last result as the model read it, each time held to
        `assert_fits` with `most`; where `reader`, the note names `read_result` when the run has it. The contents, with
        and without."""
        made = []
        for reads in (True, False):
            self.session = str(uuid.uuid4())
            every = [name, *names, 'view_image', 'kit_make', 'kit_store', *([READ_RESULT] if reads else [])]
            every = list(dict.fromkeys(every))
            given = calls(reads) if callable(calls) else calls
            replies = [[*before], given] if before else [given]
            settled = self.replies(self.tools(every, stands), *replies, folder=folder, by=by)
            last = settled[-1][-1]
            self.assertEqual(last.ending, 'ok', last.content[:500])
            self.assert_fits(last.content, every, part, most)
            if not reads:
                self.assertNotIn(READ_RESULT, last.content)
            elif reader:
                self.assertIn(READ_RESULT, last.content)
            made.append(last)
        return made


def allowed():
    """What asks is let run: a row is about what a call gives, and these are asked about each time."""
    check = executor_module.policy.check

    def without(facts):
        verdict = check(facts)
        return executor_module.policy.Allow('typed') if isinstance(verdict, executor_module.policy.Ask) else verdict
    return patch.object(executor_module.policy, 'check', without)


class ProductRows(Rows):
    def test_search_collection(self):
        hits = [{'title': f'Doc {number}', 'text': f'Passage {number}. ' + 'words ' * 700, 'score': 0.9,
                 'document_id': f'd{number}', 'pages': []} for number in range(6)]
        with patch.object(tureen_module, 'search', return_value={'hits': hits}):
            given, _without = self.both('search_collection', [], [call('search_collection', {
                'collection': 'Notes', 'query': 'Alpha?'})], 'Passage 0. words')
        self.assertEqual(given.metadata['artifact'], 'passages#1')
        self.assertIn('6 passages found in the collection Notes, stored as passages#1. Passages 1 to ', given.content)

    def test_list_models(self):
        for host_id, name in BIG_HOSTS:
            if self.db.hosts.get_host(host_id) is None:
                self.db.hosts.add_host(host_id, name, f'http://127.0.0.{len(name)}:9', False)
        lists = store(5000)
        self.runtime.context.services.catalog.invalidate()

        def listing(*args, host=None, **_kwargs):
            return [{'name': name} for name in lists.get((args[0] if args else host).host_id, [])]
        with provider_patch('list_models', side_effect=listing):
            given, _without = self.both('list_models', [], [call('list_models', {})], '"host":"OpenAI"',
                                        reader=False)
        self.assertLessEqual(len(given.content.encode('utf-8')), result_bytes(None))

    def test_view_image(self):
        png = b'\x89PNG\r\n\x1a\n' + bytes(range(64))
        import base64
        store_image = call('kit_store', {'kind': 'image', 'data': base64.b64encode(png).decode(),
                                         'media_type': 'image/png'})
        self.both('view_image', [store_image], [call('view_image', {'image': {'ref': 'image#1'}})], 'image#1',
                  reader=False)

    def test_render_diagram(self):
        drawn = {'type': 'made', 'width': 40.0, 'height': 20.0, 'svg': '<svg/>', 'title': 'é' * 20_000, 'text': lines(MEGABYTE)}
        engine = getattr(self.engine, 'inner', self.engine)
        with patch.object(engine, 'draw_diagram', return_value=drawn), \
                patch('src.tools.diagram.picture', return_value=files.File(b'\x89PNG\r\n\x1a\n', 80, 40)):
            given, _without = self.both('render_diagram', [], [call('render_diagram', {'source': 'x'})], 'line 0 ')
        self.assertIn('(cut here; the whole is text#', given.content)

    def test_read_result(self):
        # The tool reads only where the run has it: once, with it.
        self.session = str(uuid.uuid4())
        every = [READ_RESULT, 'kit_make']
        settled = self.replies(self.tools(every), [call('kit_make', {'what': 'lines'})],
                               [call(READ_RESULT, {'result': {'ref': 'text#1'}})])
        first = settled[-1][0]
        self.assert_fits(first.content, every, 'line 0 ')
        self.assertIn('[More follows: read_result again with offset ', first.content)

    def test_read_document(self):
        text = lines(MEGABYTE)
        self.db.knowledge.import_collection_document(
            {'id': 'long', 'title': 'Long', 'filename': 'long.txt', 'text': text, 'pages': [], 'content_hash': 'long',
             'file_hash': None, 'created_at': 2.0}, self.db.knowledge.knowledge_collections()[0]['id'])
        given, _without = self.both('read_document', [], [call('read_document', {'document': 'long'})], text[:100],
                                    reader=False)
        self.assertLessEqual(len(given.content.encode('utf-8')), result_bytes(None))

    def test_create_collection(self):
        name = 'é' * 200
        with allowed():
            last = self.replies(self.tools(['create_collection']), [call('create_collection', {'name': name})])[-1][-1]
            self.assertEqual(last.ending, 'ok', last.content[:500])
            self.assert_fits(last.content, ['create_collection'], name)
            with patch.object(self.runtime.context.engine, 'list_models', return_value={'models': [
                    {'name': f'embed-{number:05}', 'digest': 'd'} for number in range(5000)]}):
                every = ['create_collection']
                last = self.replies(self.tools(every), [call('create_collection', {'name': 'x', 'embedding_model': 'no'})])[-1][-1]
        self.assertIn('embed-00000, embed-00001', last.content)
        self.assertRegex(last.content, r'; and \d+ more\.$')
        self.assertLessEqual(len(last.content.encode('utf-8')), result_bytes(None))

    def test_add_to_collection(self):
        title = 'é' * 300
        with allowed(), provider_patch('list_models', return_value=[{'name': 'embed:latest', 'digest': 'digest-one'}]), \
                provider_patch('embed', side_effect=lambda host, model, inputs, **kwargs: {
                    'embeddings': [[1.0, 0.0] for _ in inputs]}):
            given, _without = self.both('add_to_collection', [call('kit_make', {'what': 'lines'})], [call(
                'add_to_collection', {'collection': 'Notes', 'title': title, 'result': {'ref': 'text#1'}})], title,
                reader=False)
        self.assertLessEqual(len(given.content.encode('utf-8')), result_bytes(None))

    def test_read_resource(self):
        text = lines(MEGABYTE)
        entries = tuple({'uri': f'doc://{number}', 'name': f'Page {number}', 'description': 'Words. ' * 40}
                        for number in range(2000))
        row = {'id': 'docs', 'name': 'docs', 'trust': 'never_ask', 'is_enabled': True, 'resources': True}
        with patch.multiple(self.runtime.context.outside_tools, readable=lambda: [row],
                            resources=lambda row, stop=None: Listed(entries, True),
                            resource_templates=lambda row, stop=None: Listed((), False),
                            read_resource=lambda row, uri, stop=None: [{'uri': uri, 'text': text}]):
            self.both('read_resource', [], [call('read_resource', {'server': 'docs', 'uri': 'doc://7'})], text[:100])
            given, _without = self.both('read_resource', [], [call('read_resource', {'server': 'docs'})], 'Page 0',
                                        reader=False)
        self.assertIn('lists 2000 resources and more, which were not read: ', given.content)

    def test_fetch_url(self):
        text = lines(MEGABYTE)
        with fetching(text):
            given, without = self.both('fetch_url', [], [call('fetch_url', {'url': 'https://example.org/big',
                                                                             'max_chars': 1000})], text[:900])
            self.assertIn('(cut at 1000 of', given.content)
            self.assertIn('"offset": 1000} reads on', given.content)
            self.assertIn('Write {{text#1}} in a later call', without.content)
            # The call that gives no max_chars, at each context: the page's start, up to twice the figure in bytes
            # (50,000 characters where the context is not known), and how to read on from where it was cut.
            for context in CONTEXTS:
                with self.subTest(context=context):
                    most = figure(context, web.DEFAULT_CHARS, twice=True)
                    given, without = self.both('fetch_url', [], [call('fetch_url', {
                        'url': 'https://example.org/big'})], text[:900], by=caller(context), most=most)
                    shown = given.content.split('\n\n', 1)[1].split('\n… (cut at ', 1)[0]
                    self.assertTrue(text.startswith(shown))
                    self.assertGreater(len(shown), most - 100)
                    self.assertLessEqual(len(shown.encode('utf-8')), most)
                    self.assertIn(f'(cut at {len(shown)} of {len(text)} characters; the whole text is text#1) '
                                  f'read_result {{"result": {{"ref": "text#1"}}, "offset": {len(shown)}}} reads on',
                                  given.content)
                    self.assertIn('Write {{text#1}} in a later call', without.content)


class ModelRows(Patched, Rows):
    def open(self):
        runtime = super().open()
        settings = self.db.settings
        if settings.role('writer')['host_id'] is None:
            settings.bind_role('writer', 'a41d', 'one')
            settings.bind_role('judge', 'a41d', 'seeing')
            settings.bind_role('illustrator', 'a41d', 'painter')
        return runtime

    def test_generate_text(self):
        text = lines(MEGABYTE)
        self.script += [lambda kwargs: iter([{'message': {'content': text}, 'done': False},
                                             dict(message={'content': ''}, done=True, done_reason='stop')])] * 2
        given, _without = self.both('generate_text', [], [call('generate_text', {'prompt': 'Write.'})], text[:900])
        self.assertIn(f'the whole reply is text#1) read_result {{"result": {{"ref": "text#1"}}, "offset": '
                      f'{tureen_module.SHOWN}}} reads on', given.content)

    def test_decide(self):
        from test_model_tools import QUESTIONS
        self.both('decide', [], [call('decide', {'state': 'A bill.', 'questions': QUESTIONS})], 'decision#1',
                  reader=False)

    def test_generate_image(self):
        self.both('generate_image', [], [call('generate_image', {'prompt': 'A bird.'})], 'image#1', reader=False)


class FileRows(Rows):
    """Each file tool's row at each context (`CONTEXTS`, WP-279): within its own figure and its note, the answer's
    own lines up to the cut, how to go on; at 32,768 tokens `read` and a command give what they gave before, which is
    what a model whose context is not known still reads."""

    def entries(self, count):
        """`_entries` giving `count` files from memory, wherever a folder is listed."""
        made = [os_tools._Entry(f'f{number:06d}.txt', 'file') for number in range(count)]
        return patch.object(os_tools, '_entries', lambda fd, most: (made[:most], len(made) > most))

    def assert_listed(self, given, without, whole, count, room, what):
        """A list's result: its first lines in order, `count` of them or as many as fit `room` bytes, the sentence on
        the rest, and how the run reads the whole."""
        listed = given.content.split('\n\n')[0].splitlines()[1:]
        self.assertEqual(listed, whole[:len(listed)])
        size = sum(len(line.encode('utf-8')) + 1 for line in listed)
        self.assertLessEqual(size, room)
        self.assertTrue(len(listed) == count or size + len(whole[len(listed)]) + 1 > room, (len(listed), count))
        offset = sum(len(line) + 1 for line in listed)
        self.assertIn(f'Showing {len(listed)} of {len(whole)} {what}. The whole list is kept as text#1. read_result '
                      f'{{"result": {{"ref": "text#1"}}, "offset": {offset}}} reads on', given.content)
        self.assertIn(f'Showing {len(listed)} of {len(whole)} {what}. The whole list is kept as text#1. Write '
                      '{{text#1}} in a later call', without.content)
        return len(listed)

    def test_ls(self):
        names = [f'f{number:06d}.txt' for number in range(5000)]
        shown = {}
        with self.entries(5000):
            for context in CONTEXTS:
                with self.subTest(context=context):
                    room = figure(context, os_tools.SHOWN_BYTES)
                    given, without = self.both('ls', [], [call('ls', {'path': self.work})], 'f000000.txt',
                                               folder=True, by=caller(context), most=room)
                    shown[context] = self.assert_listed(given, without, names, os_tools.LIST_ENTRIES * room
                                                        // os_tools.SHOWN_BYTES, room, 'entries')
        self.assertEqual(shown, {8192: 125, 32768: 500, 131072: 2000, None: 1000})

    def test_find(self):
        names = [f'{self.work}/f{number:06d}.txt' for number in range(5000)]
        with self.entries(5000):
            for context in CONTEXTS:
                with self.subTest(context=context):
                    room = figure(context, os_tools.SHOWN_BYTES)
                    given, without = self.both('find', [], [call('find', {'path': self.work, 'name': '*.txt'})],
                                               'f000000.txt', folder=True, by=caller(context), most=room)
                    self.assert_listed(given, without, names, os_tools.LIST_ENTRIES * room // os_tools.SHOWN_BYTES,
                                       room, 'matches')

    def test_grep(self):
        def opened(search, name, parent, shown, real):
            search.found.append(f'{shown}:1: a match')
            search.full = len(search.found) >= os_tools.KEPT_LINES
        found = [f'{self.work}/f{number:06d}.txt:1: a match' for number in range(5000)]
        with self.entries(5000), patch.object(os_tools._Search, 'opened', opened):
            for context in CONTEXTS:
                with self.subTest(context=context):
                    room = figure(context, os_tools.SHOWN_BYTES)
                    given, without = self.both('grep', [], [call('grep', {'pattern': 'match', 'paths': [self.work]})],
                                               'f000000.txt:1: a match', folder=True, by=caller(context), most=room)
                    self.assert_listed(given, without, found, os_tools.GREP_LINES * room // os_tools.SHOWN_BYTES,
                                       room, 'matching lines')

    def test_read(self):
        text = lines(5000 * 61)
        whole = text.splitlines()
        self.assertEqual(len(whole), 5000)
        Path(self.work, 'long.txt').write_text(text, encoding='utf-8')
        contents = {}
        for context in CONTEXTS:
            with self.subTest(context=context):
                most = figure(context, os_tools.READ_BYTES, twice=True)
                count = os_tools.READ_LINES * most // os_tools.READ_BYTES
                given, without = self.both('read', [], [call('read', {'path': 'long.txt'})], 'line 0 ', folder=True,
                                           reader=False, by=caller(context), most=most)
                self.assertEqual(given.content, without.content)
                body = given.content.split('\n\n')[1].splitlines()
                self.assertEqual(body, whole[:len(body)])
                self.assertEqual(len(body), min(count, most // 61))
                size = f'{most // 1024} KiB'
                self.assertIn(f'[More follows: read again with offset {len(body) + 1} to go on. A call gives at most '
                              f'{count} lines or {size}.]', given.content)
                contents[context] = given.content
        self.assertEqual(contents[32768], contents[None])

    def test_read_of_a_pdf(self):
        """Whole pages within the same figure, and the pages to go on with (WP-321)."""
        words = [f'Page {number:03d}. ' + 'heron ' * 330 for number in range(1, 101)]
        Path(self.work, 'long.pdf').write_bytes(pdf(*words))
        given_pages = {}
        for context in CONTEXTS:
            with self.subTest(context=context):
                most = figure(context, os_tools.READ_BYTES, twice=True)
                given, without = self.both('read', [], [call('read', {'path': 'long.pdf'})], 'Page 001. heron', folder=True,
                                           reader=False, by=caller(context), most=most)
                self.assertEqual(given.content, without.content)
                shown = len(re.findall(r'^\[Page [0-9]+\]$', given.content, re.M))
                self.assertIn(f'[More follows: read again with pages "{shown + 1}-100" to go on. A call gives at most 100 '
                              f'pages or {most // 1024} KiB.]', given.content)
                body = given.content.split('\n\n', 1)[1].rsplit('\n\n[More follows', 1)[0]
                self.assertLessEqual(len(body.encode('utf-8')), most)
                self.assertGreater(len(body.encode('utf-8')) + 2100, most)
                given_pages[context] = shown
        self.assertEqual(given_pages[32768], given_pages[None])

    def test_write(self):
        text = lines(300_000, 50)
        self.both('write', [], lambda reads: [call('write', {'path': f'new-{reads}.txt', 'content': text})],
                  'a new file of 5883 lines', folder=True)

    def test_edit(self):
        Path(self.work, 'small.txt').write_text('first\nsecond\n', encoding='utf-8')
        self.both('edit', [call('read', {'path': 'small.txt'})],
                  [call('edit', {'path': 'small.txt', 'old_text': 'first', 'new_text': 'first\n' + lines(300_000, 50)})],
                  'Edited', names=('read',), folder=True)

    def test_export_diagram(self):
        given = {'type': 'pie', 'width': 40, 'height': 20, 'title': 'word ' * 4000,
                 'svg': '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 40 20"/>'}
        with patch.object(self.engine, 'draw_diagram', return_value=given):
            self.both('export_diagram', [], lambda reads: [call('export_diagram', {'path': f'new-{reads}.svg', 'source': 'pie'})],
                      'This line shows it', folder=True, reader=False)

    def ran(self, ctx, size=MEGABYTE):
        """How a command of an output of `size` went, its whole kept as the run's artifact, its tail and end as the
        runner makes them (`runner._result`)."""
        text = lines(size)
        handle = ctx.store_artifact('text', text=text)
        data = text.encode('utf-8')
        tail, _cut = runner._lines(data[-runner.TAIL_BYTES:], runner.TAIL_LINES, runner.TAIL_BYTES)
        return runner.Ran(command='make', where='in a sandbox', folder=self.work, code=0, signal=None, timed_out=False,
                          cancelled=False, stage=None, tail=tail, cut=True, artifact=handle, size=len(text),
                          left_out=0, seconds=1.0, waited=0.0, limit=60.0, left=(), held_open=False,
                          end=data[-runner.END_BYTES:])

    def tails(self, name, stand):
        """The row of a command's output at each context: its end, its own lines, within its figure; what a model of
        32,768 tokens reads is what one whose context is not known reads, as before."""
        text = lines(MEGABYTE)
        contents = {}
        for context in CONTEXTS:
            with self.subTest(context=context):
                room = figure(context, runner.TAIL_BYTES)
                count = runner.TAIL_LINES * room // runner.TAIL_BYTES
                given, without = self.both(name, [], [call(name)], 'line 17', stands=[stand], by=caller(context),
                                           most=room)
                tail = given.content.split('The end of its output', 1)[1].split('\n', 1)[1]
                tail = tail.split('\n' + os_shell.NOT_STOPPABLE, 1)[0]
                self.assertTrue(text.endswith(tail + '\n'), tail[-200:])
                self.assertLessEqual(len(tail.encode('utf-8')) + 1, room)
                self.assertEqual(len(tail.splitlines()), count)
                self.assertIn(f'The end of its output ({len(text)} bytes in all). The whole is kept as text#1. '
                              'read_result', given.content)
                self.assertIn('The whole is kept as text#1. Write {{text#1}} in a later call', without.content)
                contents[context] = given.content
        self.assertEqual(contents[32768], contents[None])

    def test_shell(self):
        self.tails('shell', Stand('shell', lambda args, ctx: os_shell._result(self.ran(ctx), True, False, ctx=ctx)))

    def test_command(self):
        self.tails('command', Stand('command', lambda args, ctx: os_shell._result(self.ran(ctx), True, False,
                                                                                 ctx=ctx)))

    def test_git(self):
        def made(args, ctx):
            ran = self.ran(ctx)
            return ToolResult(summary='git log: ' + ran.words(ctx), artifact=ran.artifact)
        self.tails('git', Stand('git', made))


class PagingTests(FitsCase):
    """A small model reads a file to its end with `read`, and a web page with `fetch_url` and then `read_result`, by
    the offsets the notes give (WP-279); the calls a file of 2,000 lines and 80 KB takes at each context."""

    def setUp(self):
        super().setUp()
        self.db.settings.set('limits.max_tool_calls', 1000)  # the pages are many

    def read_through(self, name, context):
        """Every page `read` gives of the file `name` from its start, read on as each says, by a model of `context`."""
        self.session = str(uuid.uuid4())
        tools = self.tools(['read'])
        pages: list = []

        def paging(run):
            offset = 1
            while offset is not None:
                (made,) = self.executor.run_calls(run, tools, [call('read', {'path': name, 'offset': offset})],
                                                  caller=caller(context)).settled
                self.assertEqual(made.ending, 'ok', made.content[:300])
                pages.append(made.content)
                found = re.search(r'read again with offset ([0-9]+) to go on', made.content)
                offset = int(found.group(1)) if found else None
        self.run_script([[paging]], {'kind': 'agent', 'folder': self.work}, context_id=self.session)
        return pages

    def test_a_small_model_reads_a_file_to_its_end_in_pages_that_join_to_the_file(self):
        text = lines(5000 * 61)
        Path(self.work, 'long.txt').write_text(text, encoding='utf-8')
        pages = self.read_through('long.txt', 8192)
        self.assertEqual(len(pages), 40)
        self.assertEqual('\n'.join(page.split('\n\n')[1] for page in pages) + '\n', text)
        self.assertTrue(all(len(page.encode('utf-8')) <= 8192 + NOTE_ROOM for page in pages))
        self.assertIn('— lines 4876 to 5000 of 5000:', pages[-1])

    def test_the_calls_a_file_of_2000_lines_and_80_kb_takes_at_each_context(self):
        text = lines(80_000, 39)
        self.assertEqual((len(text), len(text.splitlines())), (80_000, 2000))
        Path(self.work, 'eighty.txt').write_text(text, encoding='utf-8')
        calls = {context: len(self.read_through('eighty.txt', context)) for context in CONTEXTS}
        self.assertEqual(calls, {8192: 16, 32768: 4, 131072: 1, None: 4})

    def test_a_small_model_reads_a_web_page_to_its_end_with_fetch_url_then_read_result(self):
        text = lines(100_000)
        tools = self.tools(['fetch_url', READ_RESULT])
        small = caller(8192)
        fetched: list = []
        pages: list = []

        def reading(run):
            (made,) = self.executor.run_calls(run, tools, [call('fetch_url', {'url': 'https://example.org/big'})],
                                              caller=small).settled
            fetched.append(made.content)
            found = re.search(r'"offset": ([0-9]+)\} reads on', made.content)
            offset = int(found.group(1)) if found else None
            while offset is not None:
                (made,) = self.executor.run_calls(run, tools, [call(READ_RESULT, {
                    'result': {'ref': 'text#1'}, 'offset': offset})], caller=small).settled
                self.assertEqual(made.ending, 'ok', made.content[:300])
                self.assertLessEqual(len(made.content.encode('utf-8')), 4096)
                pages.append(page_of(made.content))
                offset = next_offset(made.content)
        with fetching(text):
            self.run_script([[reading]], {'kind': 'agent'}, context_id=self.session)
        first, = fetched
        shown = first.split('\n\n', 1)[1].split('\n… (cut at ', 1)[0]
        self.assertEqual(len(shown), 8192)
        self.assertEqual(shown + ''.join(pages), text)
        self.assertGreater(len(pages), 20)


class FetchBytesTests(FitsCase):
    """`fetch_url` cuts by bytes as UTF-8, whole characters (WP-279): a page of characters of three bytes stays within
    its bytes; `max_chars` past the most is given the most, and said."""

    def test_a_page_of_three_byte_characters_stays_within_its_bytes_and_max_chars_past_the_most_is_said(self):
        text = '日' * 300_000
        rows = ((None, 8192, 8192 // 3, ''), (200_000, 8192, 16384 // 3, 'max_chars 200000 is more than a call gives '
                                                                       'here: it gives at most 16 KiB of text, the '
                                                                       'most there is room for.'),
                (1000, 131072, 1000, ''), (None, None, web.DEFAULT_CHARS, ''), (200_000, None, web.MOST_CHARS, ''))
        with fetching(text):
            for asked, context, count, said in rows:
                with self.subTest(asked=asked, context=context):
                    self.session = str(uuid.uuid4())
                    arguments = {'url': 'https://example.org/big', **({'max_chars': asked} if asked else {})}
                    (made,), = self.replies(self.tools(['fetch_url', READ_RESULT]), [call('fetch_url', arguments)],
                                            by=caller(context))
                    shown = made.content.split('\n\n', 1)[1].split('\n… (cut at ', 1)[0]
                    self.assertEqual(shown, '日' * count)
                    self.assertIn(f'(cut at {count} of 300000 characters; the whole text is text#1)', made.content)
                    if said:
                        self.assertIn(' reads on, and {{text#1}} puts it whole into a later call\'s text. ' + said,
                                      made.content)
                    else:
                        self.assertNotIn('max_chars', made.content)


class DescriptionTests(unittest.TestCase):
    """No description of the file tools states a figure the call does not keep (WP-279)."""
    OLD = ('500', '32 KiB', '1000', '1,000', '200 lines', '16 KiB', '50000', '50,000')

    def described(self, value):
        """Every description in a schema."""
        if isinstance(value, dict):
            found = [value['description']] if isinstance(value.get('description'), str) else []
            return found + [one for part in value.values() for one in self.described(part)]
        if isinstance(value, list):
            return [one for part in value for one in self.described(part)]
        return []

    def test_no_description_names_an_old_cap_and_fetch_url_gives_no_default(self):
        tools = [*os_tools.os_tools(), *os_shell.shell_tools(), *web.web_tools(), *git_tools.git_tools()]
        self.assertEqual(sorted(tool.name for tool in tools), ['command', 'fetch_url', 'find', 'git', 'grep', 'ls',
                                                               'read', 'shell'])
        for tool in tools:
            for words in [tool.description, *self.described(tool.input_schema)]:
                for old in self.OLD:
                    with self.subTest(tool=tool.name, old=old):
                        self.assertNotIn(old, words)
        fetch, = web.web_tools()
        self.assertNotIn('default', fetch.input_schema['properties']['max_chars'])
        self.assertEqual((fetch.input_schema['properties']['max_chars']['minimum'],
                          fetch.input_schema['properties']['max_chars']['maximum']), (1000, 200_000))


def children(count, answer=None):
    """`count` sub-agents of a run, as `Agents` holds them, each ended with `answer`."""
    return {f'id{number}': SimpleNamespace(id=f'id{number}', name=f'agent-{number}', state=subagents.ENDED,
                                           record={}, result={'handle': f'text#{number + 1}'}, figures={},
                                           answer=answer, told=False)
            for number in range(count)}


# A plan on every sub-agent (WP-284): one step of three done, and the one in progress of the most characters a step
# may have, in characters of four bytes.
LONG_STEP = '😀' * plans.STEP_CHARS
PROGRESS = {'done': 1, 'steps': 3, 'inProgress': LONG_STEP}
# A plan of the most steps of the most characters, half completed: as `wait_agent` gives one that ended with steps not
# completed, whole (`list`).
WHOLE = {'done': plans.MOST_STEPS // 2, 'steps': plans.MOST_STEPS, 'inProgress': LONG_STEP,
         'list': [{'step': f'{number:02d}' + LONG_STEP[2:], 'status': plans.COMPLETED if number % 2 else plans.PENDING}
                  for number in range(plans.MOST_STEPS)]}


def planned_log(held):
    """A run's log in which each of `held` wrote that plan."""
    steps = [{'step': 'Look', 'status': plans.COMPLETED}, {'step': LONG_STEP, 'status': plans.IN_PROGRESS},
             {'step': 'Tell', 'status': plans.PENDING}]
    return SimpleNamespace(history=lambda: [
        (number, ev.activity_snapshot(plans.activity_id(child.id), plans.TYPE, {'steps': steps},
                                      subagent_run_id=child.id))
        for number, child in enumerate(held.values(), 1)])


class AgentRows(Rows):
    def test_write_plan(self):
        said = documents.KEPT.format(10 ** 6)
        stand = Stand('write_plan', lambda args, ctx: ToolResult(summary=said))
        self.both('write_plan', [], [call('write_plan')], said, stands=[stand], reader=False)

    def test_draw_diagram(self):
        found = {'version': 10 ** 6, 'title': 'x' * 120, 'source': lines(drawing.MOST_BYTES)}
        tool = drawing.DrawDiagram(SimpleNamespace(named_diagram=lambda name: found))
        self.both('draw_diagram', [], [call('draw_diagram', {'name': 'flow'})], 'line 0 ', stands=[tool])

    def test_update_plan(self):
        stand = Stand('update_plan', lambda args, ctx: ToolResult(summary=plans.UPDATED))
        self.both('update_plan', [], [call('update_plan')], plans.UPDATED, stands=[stand], reader=False)

    def test_project_plans(self):
        db = self.runtime.context.storage.db
        project = self.runtime.engine.put_project({'name': 'Heron'})['project']['id']
        plan = db.project_plans.make(project, 'é' * 100)
        db.project_plans.write(plan, lambda _newest: ''.join(f'## Part {n}\n\n{lines(700)}\n\n' for n in range(300)), 'person')
        db.project_tasks.change(plan, [{'text': 'ü' * 500}] * 100)

        class Reads(project_plans.ReadProjectPlans):
            def risk(self, args, ctx):  # these rows' runs are of no kind and in no project
                return Risk(READ, unasked=True, carried={'id': project, 'name': 'Heron'})
        self.both('project_plans', [], [call('project_plans', {'plan': 1})], '- "Part 0": ~', stands=[Reads(self.runtime.context)], reader=False)

    def changed_plan(self):
        """The parts a change of a project's plan at its longest is told from: its question, the tasks, those a version left without a section."""
        db, app = self.runtime.context.storage.db, self.runtime.context
        project = {'id': self.runtime.engine.put_project({'name': 'Heron'})['project']['id'], 'name': 'Heron'}
        plan = db.project_plans.make(project['id'], 'é' * 100)
        text = ''.join(f'## {n} {"ü" * 300}\n\nText.\n\n' for n in range(100))
        db.project_plans.write(plan, lambda _newest: text, 'person')
        db.project_tasks.change(plan, [{'text': 'ü' * 500, 'section': {'version': 1, 'name': section.name}} for section in db.project_tasks.reading(plan).sections.all if section.level])
        tasks = db.project_tasks.tasks(plan)
        _row, _written, left = db.project_plans.write(plan, lambda _newest: 'None of them.\n', 'person')
        db.project_plans.write(plan, lambda _newest: text, 'person')

        def asked(ctx):
            answer = project_plans.Answer(app, ctx, project)
            answer.take(1, None, None)
            return changing.Asked(project, answer, answer.plan['name'], None, {})
        return app, asked, text, tasks, left

    def test_write_project_plan(self):
        app, asked, text, _tasks, left = self.changed_plan()
        change = changing.Written('whole', text, ' '.join(f'[{n}](plan:{n + 2}#{"x" * 300})' for n in range(100)), '')

        def wrote(args, ctx):
            return ToolResult(summary=changing.WriteProjectPlan(app)._said(asked(ctx), {'number': 1, 'name': 'é' * 100}, {'version': 2, 'size': 9}, change, left, ctx, None))
        self.both('write_project_plan', [], [call('write_project_plan')], 'kept as version 2', stands=[Stand('write_project_plan', wrote)], reader=False)

    def test_draw_project_diagram(self):
        found = {'id': 'd', 'version': 10 ** 6, 'title': 'é' * 120, 'size': drawing.MOST_BYTES, 'source': lines(drawing.MOST_CHARACTERS)}

        class Reads(project_diagram.DrawProjectDiagram):
            def risk(self, args, ctx):  # as in `test_project_plans`
                return Risk(READ, unasked=True, carried=changing.Asked({'id': 'p', 'name': 'Heron'}, None, 'flow', None, args))

            def _newest(self, project, name):
                return found
        self.both('draw_project_diagram', [], [call('draw_project_diagram', {'name': 'flow'})], 'line 0 ', stands=[Reads(self.runtime.context)], reader=False)

    def test_update_project_tasks(self):
        app, asked, _text, tasks, _left = self.changed_plan()

        def took(args, ctx):
            found = asked(ctx)
            return ToolResult(summary=changing.UpdateProjectTasks(app)._told(found, [({'number': task['number'], 'status': 'in_progress'}, task) for task in tasks], tasks,
                                                                             'Plan 1, tasks: 0 of 100 done.', {}, ctx, found.answer))
        self.both('update_project_tasks', [], [call('update_project_tasks')], 'tasks: 0 of 100 done.', stands=[Stand('update_project_tasks', took)], reader=False)

    def test_notify(self):
        said = max((notify.WAS_SENT, notify.TOO_SOON, notify.TOO_MANY, notify.IN_VIEW, notify.NO_SERVICE), key=len)
        stand = Stand('notify', lambda args, ctx: ToolResult(summary=said))
        self.both('notify', [], [call('notify')], said, stands=[stand], reader=False)

    def kept(self, name):
        """The longest `remember` and `forget` say: the note is not given back."""
        said = max((memory.CHANGED.format(id=10 ** 6), memory.NOT_HERE.format(id=10 ** 6), memory.Remember._full(in_folder('/work')),
                    f'Note #{10 ** 6} has the new words. Later sessions are sent them.'), key=len)
        stand = Stand(name, lambda args, ctx: ToolResult(summary=said))
        self.both(name, [], [call(name)], said, stands=[stand], reader=False)

    def test_remember(self):
        self.kept('remember')

    def test_forget(self):
        self.kept('forget')

    def test_recall(self):
        words = 'heron ' + 'é' * 494
        db = self.runtime.context.storage.db
        for where in (EVERYWHERE, in_folder('/work')):
            for _number in range(200):
                db.notes.add(words, where, 'agent')

        class Recall(memory.Recall):
            def risk(self, args, ctx):  # these rows' runs are of no kind and work in no folder
                return Risk(READ, unasked=True, carried=memory._Finding('/work', [in_folder('/work'), EVERYWHERE]))
        tool = Recall(self.runtime.context, db.notes, db.runs, db.folders, db.projects)
        given, _without = self.both('recall', [], [call('recall', {'query': 'HERON'})], '400 notes hold these words', stands=[tool],
                                    reader=False)
        found = json.loads(given.content.split('\n', 1)[1])
        self.assertEqual(len(found['notes']) + found['more'], 400)
        self.assertGreater(found['more'], 0)

    def test_ask_user(self):
        option = {'label': 'o' * asks.LABEL_CHARS, 'description': 'd' * asks.DESCRIPTION_CHARS}
        questions = asks.checked({'questions': [
            {'question': f'{number}' + 'q' * (asks.QUESTION_CHARS - 1),
             'options': [{**option, 'label': f'{at}' + option['label'][1:]} for at in range(asks.MOST_OPTIONS)]}
            for number in range(asks.MOST_QUESTIONS)]})
        written = {'answers': [{'words': 'w' * asks.WORDS_CHARS} for _one in questions]}
        reply = {'asked': {'id': 'i-1', 'reason': ev.QUESTION},
                 'entry': ev.resume_entry('i-1', payload=written)}
        stand = Stand(asks.NAME, lambda args, ctx: asks.result(questions, reply))
        self.both(asks.NAME, [], [call(asks.NAME)], asks.ANSWERED, stands=[stand], reader=False)

    def test_create_skill(self):
        # Fifty findings, each naming as much as one may (WP-312).
        finding = {'code': 'unused_fields', 'level': 'note', 'file': 'f' * 200, 'line': 4000,
                   'facts': {'count': 5000, 'fields': ['k' * 200] * 20}}
        shown = {'findings': [finding] * 50, 'moreFindings': 5000}
        done = {'skill': {'on': False, 'hasScripts': True, 'scriptsAllowed': False}}
        words = create_skill.result_words('n' * 64, done, shown)
        stand = Stand(create_skill.NAME, lambda args, ctx: ToolResult(summary=words))
        self.both(create_skill.NAME, [], [call(create_skill.NAME)], 'is installed in Tureen', stands=[stand], reader=False)

    def test_spawn_agent(self):
        stand = Stand('spawn_agent', lambda args, ctx: ToolResult(structured={'agent': str(uuid.uuid4()),
                                                                              'name': 'agent-200',
                                                                              'note': subagents.SKILLS_NOTE}))
        self.both('spawn_agent', [], [call('spawn_agent')], 'agent-200', stands=[stand], reader=False)

    def test_wait_agent(self):
        # The most at once (`limits.agents_at_once`, 8), each ended with an answer of 20,000 characters: each answer
        # cut, with its handle and how to read on; and 200 that ended in one run, too many for that: the executor
        # stores the whole and says how to read it. Each with a plan whose step in progress is as long as a step may
        # be (WP-284); and the 8 again at a small model's figure, each ended with a whole plan of 50 steps of 500
        # characters, where that step and the plan are cut with the answers.
        small = figure(CONTEXTS[0], None)
        for count, part, by, most in ((8, '"name":"agent-7"', CALLER, None),
                                      (200, 'It is stored whole as text#1', CALLER, None),
                                      (8, '"name":"agent-7"', caller(CONTEXTS[0]), small)):
            held = children(count, 'z' * 20_000)
            plan = PROGRESS if most is None else WHOLE
            states = [dict(agent=child.id, name=child.name, state=subagents.ENDED, turns=3, plan=dict(plan),
                           answer=child.answer, handle=child.result['handle']) for child in held.values()]
            stand = Stand('wait_agent', lambda args, ctx, states=states: ToolResult(structured={
                'agents': subagents.Agents._shown([dict(state) for state in states], ctx)}))
            given, _without = self.both('wait_agent', [], [call('wait_agent')], part, stands=[stand], by=by,
                                        most=most)
            if count == 8:
                self.assertIn('(cut here; the whole answer is text#8) read_result', given.content)
                shown = json.loads(given.content)['agents']
                self.assertEqual(len(shown), 8)
                for one in shown:
                    self.assertEqual((one['plan']['done'], one['plan']['steps']), (plan['done'], plan['steps']))
                    self.assertTrue(LONG_STEP.startswith(one['plan']['inProgress'].rstrip('…')))
                if most is not None:  # a step in progress too long for the small figure is cut, marked
                    self.assertTrue(all(one['plan']['inProgress'].endswith('…') for one in shown))
                    self.assertLessEqual(len(given.content.encode('utf-8')), small)
                    # The whole plan cut to its steps not completed, the first that fit, and how many are left out.
                    left = [step for step in WHOLE['list'] if step['status'] == plans.PENDING]
                    for one in shown:
                        self.assertEqual(one['plan']['list'], left[:len(one['plan']['list'])])
                        self.assertEqual(one['plan']['leftOut'], plans.MOST_STEPS - len(one['plan']['list']))

    def test_send_input(self):
        stand = Stand('send_input', lambda args, ctx: ToolResult(structured={'agent': 'id1', 'name': 'agent-1',
                                                                             'state': subagents.WORKING}))
        self.both('send_input', [], [call('send_input')], 'agent-1', stands=[stand], reader=False)

    def test_close_agent(self):
        stand = Stand('close_agent', lambda args, ctx: ToolResult(structured={'agent': 'id1', 'name': 'agent-1',
                                                                              'state': subagents.CLOSED}))
        self.both('close_agent', [], [call('close_agent')], 'agent-1', stands=[stand], reader=False)

    def test_list_agents(self):
        import threading
        # Each with a plan whose step in progress is as long as a step may be (WP-284), at the figure of before and at
        # a small model's: the first that fit, each entry whole.
        for by, most in ((CALLER, None), (caller(CONTEXTS[0]), figure(CONTEXTS[0], None))):
            held = children(400)
            hub = SimpleNamespace(start_again=lambda: None, lock=threading.Lock(), children=held,
                                  context=planned_log(held))
            stands = [Stand('list_agents', lambda args, ctx, hub=hub: subagents.Agents.listed(hub, ctx)),
                      Stand('wait_agent', lambda args, ctx: ToolResult(summary='waited'))]
            with patch('src.agent.loop.turns', lambda context, owner=None: 4):
                given, _without = self.both('list_agents', [], [call('list_agents')], '"name":"agent-0"',
                                            stands=stands, names=('wait_agent',), reader=False, by=by, most=most)
            listed = json.loads(given.content.split('\n', 1)[1])
            self.assertEqual((listed['count'], listed['listed']), (400, len(listed['agents'])))
            self.assertLess(listed['listed'], 400)
            self.assertGreater(listed['listed'], 0)
            self.assertTrue(all(one['plan'] == PROGRESS for one in listed['agents']))
            self.assertTrue(given.content.startswith(f'400 sub-agents in this run, too many to list at once: the first '
                                                     f'{listed["listed"]} are listed. wait_agent with one\'s name'))
            if most is not None:
                self.assertLessEqual(len(given.content.encode('utf-8')), most)

    def test_find_tools(self):
        pool = [Stand(f'server__tool{number}', None) for number in range(200)]
        for number, tool in enumerate(pool):
            tool.server_id = 'server'
            tool.description = f'Tool {number} finds words. ' + 'Long words here. ' * 200
        self.both(finding.NAME, [], [call(finding.NAME, {'query': 'finds words'})], '"name":"server__tool',
                  stands=[finding.FindTools(pool)], reader=False)

    def test_call_tool(self):
        schema = {'type': 'object', 'required': ['x'], 'properties': {'x': {'type': 'string', 'description': 'd' * 100_000}}}
        tool = Stand('server__tool', None)
        tool.server_id, tool.server_name, tool.real_name = 'server', 'server', 'tool'
        tool.input_schema = schema
        for reads in (True, False):
            self.session = str(uuid.uuid4())
            every = [finding.CALL, *([READ_RESULT] if reads else [])]
            tools = self.tools([*every, tool.name], [finding.CallTool(finding.FindTools([tool])), tool])
            (one,), = self.replies(tools, [call(finding.CALL, {'name': 'server__tool', 'arguments': {}})])
            self.assertEqual(one.ending, 'invalid', one.content[:500])
            self.assert_fits(one.content, every, 'of server__tool is too long to give here')


class SkillRows(Rows):
    """The tools of skills (WP-299), over a skill and a list made as large as they come, at each context: a load and a
    page within twice the figure, as `read`, and a search within the figure, each with all that stands around it. They
    name no stored result, so nothing names `read_result`."""

    def setUp(self):
        super().setUp()
        temp = tempfile.TemporaryDirectory(prefix='tureen-fits-skill-')
        self.addCleanup(temp.cleanup)
        header = {'name': 'sums', 'description': 'Adds.', 'compatibility': '😀' * 500}
        self.folder = write_skill(temp.name, 'sums', header, '')
        with open(self.folder / 'SKILL.md', 'a', encoding='utf-8') as stream:
            stream.write(lines(256 * 1024 - stream.tell()))
        (self.folder / 'many').mkdir()
        for number in range(20_000):
            (self.folder / 'many' / f'{number:05d}-{"n" * 40}').touch()
        self.log = []
        # Where the list has the folder: its own path, a long one, and one of control characters, three bytes each shown.
        self.at = [str(self.folder)]
        for part in ('d' * 220, '\x01' * 130):
            deep = os.path.join(temp.name, *[part] * 4)
            os.makedirs(deep)
            os.symlink(self.folder, os.path.join(deep, 'sums'))
            self.at.append(os.path.join(deep, 'sums'))

    def stands(self, form=skill_list.WHOLE, more=(), folder=None):
        value = {'form': form, 'skills': [{'name': 'sums', 'description': 'Adds.', 'place': 'library',
                                           'folder': folder or self.at[0]}, *more]}
        context = SimpleNamespace(task_id='run', context_details=lambda: {
            'messages': [], 'runs': {}, 'given': {}, 'events': rows_of(self.log)})
        made = skill_tools.offering(ToolSet([], {}), value, context, self.db.skills)
        return [made.get(name) for name in made.names()]

    def loaded(self):
        ours = ev.tureen_metadata(ending=ev.ENDED_OK, facts={'skill': 'sums', skill_tools.LOADED: True})
        return [ev.tool_call_start('c1', skill_tools.LOAD), ev.tool_call_result('m1', 'c1', '', metadata=ours)]

    def rows(self, name, args, part, twice=True, **given):
        for context in CONTEXTS:
            with self.subTest(context=context):
                most = figure(context, os_tools.READ_BYTES if twice else result_bytes(None), twice)
                made = self.both(name, [], lambda _reads: [call(name, args)], part, by=caller(context), most=most,
                                 reader=False, stands=self.stands(**given)) if name != skill_tools.LOAD else [
                    self.both_loads(args, part, context, most, given)]
                for one in made:
                    self.assertLessEqual(len(one.content.encode('utf-8')), most)
                yield context, made[0].content

    def both_loads(self, args, part, context, most, given):
        """One run with a stretch's own tools: a second run of the same set would find the skill loaded."""
        self.session = str(uuid.uuid4())
        tools = self.tools([skill_tools.LOAD], self.stands(**given))
        (one,), = self.replies(tools, [call(skill_tools.LOAD, args)], by=caller(context))
        self.assertEqual(one.ending, 'ok', one.content[:500])
        self.assert_fits(one.content, [skill_tools.LOAD], part, most)
        return one

    def test_load_skill(self):
        for folder in self.at:
            for _context, content in self.rows('load_skill', {'name': 'sums'}, 'line 0 ', folder=folder):
                self.assertIn('\n[Its text goes on: call read_skill_resource with skill "sums", path "SKILL.md" and '
                              'offset ', content)
                self.assertIn('\nIts author says of what it needs: 😀', content)
                self.assertRegex(content, r'\nand (at least )?\d+ more$')

    def test_read_skill_resource(self):
        self.log = self.loaded()
        for _context, content in self.rows('read_skill_resource', {'skill': 'sums', 'path': 'SKILL.md'}, 'line 0 '):
            self.assertRegex(content, r'\n\[More follows: call read_skill_resource again with offset \d+ to go on\.\]$')
        for _context, content in self.rows('read_skill_resource', {'skill': 'sums', 'path': 'many'}, '- many/00000-'):
            self.assertRegex(content, r'\nand (at least )?\d+ more$')

    def test_search_skills(self):
        more = [{'name': f's{number:04d}', 'description': 'finds words ' + 'long ' * 200, 'place': 'library',
                 'folder': '/none'} for number in range(1999)]
        for _context, content in self.rows('search_skills', {'query': 'finds long words'}, '- s0000: finds words',
                                           twice=False, form=skill_list.COUNT, more=more):
            self.assertIn('1999 skills match, the best first. The best ', content)


class StoringTests(FitsCase):
    """The executor stores a structured result too large to read that its tool did not store (WP-277)."""

    def test_a_megabyte_unstored_is_stored_as_the_next_text_and_its_note_names_it(self):
        every = ['kit_make', READ_RESULT]
        settled = self.replies(self.tools(every), [call('kit_make', {'what': 'line', 'size': 10})],
                               [call('kit_make', {'what': 'rows', 'keep': False})])
        (made,), (done_,) = settled
        self.assertEqual(made.metadata['artifact'], 'text#1')
        self.assertEqual(done_.metadata['artifact'], 'text#2')  # the next of its kind in the session
        row = self.db.artifacts.find(self.session, 'text#2')
        self.assertEqual(row['media_type'], 'application/json')
        self.assertEqual(json.loads(self.db.artifacts.read(row['id'])), rows(MEGABYTE))
        self.assertEqual(done_.metadata['artifactUrl'], f'tureen:artifact/{row["id"]}')
        self.assertEqual(done_.metadata['artifactUrls'], [done_.metadata['artifactUrl']])
        self.assertNotIn('structured', done_.metadata)  # the log keeps its own bound
        size = len(json.dumps(rows(MEGABYTE), separators=(',', ':')))
        self.assertEqual(done_.content, f'Done.\nThe structured result ({size} bytes as JSON) is too large to give '
                                        'here. It is stored whole as text#2. read_result {"result": {"ref": "text#2"}} '
                                        'reads it a page at a time, and {{text#2}} puts it into a later call\'s text. '
                                        'read_result {"result": {"ref": "text#2"}, "path": "rows"} reads one part of '
                                        'it, and {{text#2.rows}} puts that part into a later call\'s text.')

    def test_an_ill_typed_large_result_takes_no_handle_and_the_next_stored_takes_the_next_number(self):
        settled = self.replies(self.tools(['kit_make', READ_RESULT]),
                               [call('kit_make', {'what': 'rows', 'bad': True})],
                               [call('kit_make', {'what': 'rows', 'keep': False})])
        (bad,), (made,) = settled
        self.assertEqual(bad.ending, 'error')
        self.assertNotIn('artifact', bad.metadata)
        self.assertEqual(made.metadata['artifact'], 'text#1')
        self.assertIsNone(self.db.artifacts.find(self.session, 'text#2'))

    def test_a_result_within_the_measure_reads_as_it_did(self):
        settled = self.replies(self.tools(['kit_make', READ_RESULT]),
                               [call('kit_make', {'what': 'rows', 'keep': False, 'size': 2000})])
        (made,), = settled
        self.assertNotIn('artifact', made.metadata)
        self.assertEqual(made.content, 'Done.\n' + json.dumps(rows(2000), ensure_ascii=False, separators=(',', ':')))

    def test_a_result_that_cannot_be_kept_gives_its_beginning_in_words(self):
        with patch.object(executor_module, '_storer', lambda context, kept=None: (
                lambda *args, **kwargs: (_ for _ in ()).throw(ValueError('full')))), \
                self.assertLogs('src.tools.executor', 'WARNING'):
            (made,), = self.replies(self.tools(['kit_make']), [call('kit_make', {'what': 'rows', 'keep': False})])
        self.assertNotIn('artifact', made.metadata)
        self.assertTrue(made.content.startswith('Done.\nThe structured result ('), made.content[:100])
        self.assertIn('could not be kept, and is too long to give whole: its beginning follows.\n{"rows":[',
                      made.content)
        self.assertNotIn('cannot be read', made.content)
        self.assertLessEqual(len(made.content.encode('utf-8')), result_bytes(None))

    def test_a_run_with_no_folder_pages_the_stored_result_to_its_end_and_reads_one_hit_by_its_path(self):
        self.db.settings.set('limits.max_tool_calls', 1000)  # the pages are many
        tools = self.tools(['kit_make', READ_RESULT, 'search_collection'])
        hits = [{'title': f'Doc {number}', 'text': f'Passage {number}. ' + 'words ' * 1300, 'score': 0.9,
                 'document_id': f'd{number}', 'pages': []} for number in range(6)]
        pages: list = []
        found: list = []

        def paging(context):
            """A scripted model reading on from where each page says, to the end."""
            offset = 0
            while offset is not None:
                (made,) = self.executor.run_calls(context, tools, [call(READ_RESULT, {
                    'result': {'ref': 'text#1'}, 'offset': offset})], caller=CALLER).settled
                self.assertEqual(made.ending, 'ok', made.content)
                pages.append(made.content)
                offset = next_offset(made.content)

        def searching(context):
            with patch.object(tureen_module, 'search', return_value={'hits': hits}):
                found.extend(self.executor.run_calls(context, tools, [call('search_collection', {
                    'collection': 'Notes', 'query': 'Alpha?'})], caller=CALLER).settled)
            found.extend(self.executor.run_calls(context, tools, [call(READ_RESULT, {
                'result': {'ref': 'passages#1'}, 'path': 'hits[3]'})], caller=CALLER).settled)

        def making(context):
            self.executor.run_calls(context, tools, [call('kit_make', {'what': 'rows', 'keep': False})],
                                    caller=CALLER)
        self.run_script([[making, paging, searching]], {'kind': 'agent'}, context_id=self.session)
        whole = json.dumps(rows(MEGABYTE), ensure_ascii=False, indent=1)
        self.assertEqual(''.join(page_of(page) for page in pages), whole)
        self.assertTrue(pages[-1].endswith('[That is the end of text#1.]'))
        searched, fourth = found
        # The search at its default budget gives the model passages and the handle; the fourth by its path.
        self.assertIn('stored as passages#1. Passages 1 to ', searched.content)
        self.assertIn('Passage 0. words', searched.content)
        self.assertLessEqual(len(searched.content.encode('utf-8')), result_bytes(None))
        self.assertEqual(fourth.ending, 'ok', fourth.content)
        self.assertIn('"text": "Passage 3. words', fourth.content)
        self.assertTrue(fourth.content.startswith('passages#1 hits[3] — '))

    def test_read_with_a_handle_fails_in_words_that_name_read_result(self):
        Path(self.work, 'a.txt').write_text('a', encoding='utf-8')
        settled = self.replies(self.tools(['kit_make', 'read', READ_RESULT]),
                               [call('kit_make', {'what': 'line', 'size': 10})],
                               [call('read', {'path': {'ref': 'text#1'}})], folder=True)
        failed = settled[-1][0]
        self.assertEqual((failed.ending, failed.content), ('error', 'read reads files alone. Read a stored result with '
                                                                    'read_result {"result": {"ref": "text#1"}}.'))
        self.session = str(uuid.uuid4())
        settled = self.replies(self.tools(['kit_make', 'read']), [call('kit_make', {'what': 'line', 'size': 10})],
                               [call('read', {'path': {'ref': 'text#1'}})], folder=True)
        self.assertEqual(settled[-1][0].content, 'read reads files alone. Write {{text#1}} in a later call to put it '
                                                 'into text.')

    def test_with_read_result_switched_off_no_note_names_it(self):
        tools = self.runtime.context.tools.tool_set(['kit_make'], off=[READ_RESULT])
        (made,), = self.replies(tools, [call('kit_make', {'what': 'rows', 'keep': False})])
        self.assertIn('It is stored whole as text#1: write {{text#1}}', made.content)
        self.assertNotIn(READ_RESULT, made.content)


def pager(handle, read, script):
    """A scripted model's reply that reads `handle` with `read_result` from where the last page said to go on, and
    answers once a page says it is the end; it puts itself back in `script` while it reads. Each page read is kept in
    `read`."""
    def reply(kwargs):
        said = [message for message in kwargs['messages'] if message.get('role') == 'tool']
        last = said[-1]['content'] if said else ''
        if last.startswith(f'{handle} — characters '):
            read.append(last)
        offset = next_offset(last) if read else 0
        if offset is None:
            return iter([piece('Read it all.'), done()])
        script.insert(0, reply)
        return iter([piece(calls=[chat_call(READ_RESULT, result={'ref': handle}, offset=offset)]), done()])
    return reply


class ChatTests(LoopCase):
    def test_a_chat_with_tools_pages_a_stored_text_with_read_result(self):
        text = lines(40_000)
        read: list = []
        self.script += [answering(piece(calls=[chat_call('kit_store', kind='text', text=text)]), done()),
                        pager('text#1', read, self.script)]
        task = self.turn(prompt='Read it.', names=('kit_store', READ_RESULT))
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertGreater(len(read), 1)
        self.assertEqual(''.join(page_of(page) for page in read), text)
        offered = [tool['function']['name'] for tool in self.calls[0]['tools']]
        self.assertIn(READ_RESULT, offered)


class SubagentTests(SubagentCase):
    def test_a_sub_agent_given_a_narrowed_list_keeps_read_result_and_pages_with_it(self):
        text = lines(40_000)
        read: list = []
        replies = self.tasks.setdefault('Read the notes.', [])
        replies += [answering(piece(calls=[chat_call('kit_store', kind='text', text=text)]), done()),
                    pager('text#1', read, replies)]
        task = self.go([piece(calls=[spawn('Read the notes.', name='reader', tools=['kit_store'])]), done()],
                       [piece(calls=[{'function': {'name': subagents.WAIT, 'arguments': {'seconds': 60}}}]), done()],
                       [piece('Done.'), done()], tools=[*subagents.NAMES, 'kit_store', READ_RESULT])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        asked = self.asked['Read the notes.']
        self.assertEqual(self.offered(asked[0]), sorted(['kit_store', READ_RESULT]))
        self.assertEqual(''.join(page_of(page) for page in read), text)
        started, = self.started(task['id'])
        self.assertEqual(started['metadata'][ev.TUREEN][subagents.KEY]['tools'], ['kit_store', READ_RESULT])


class RecipeChildTests(RecipeChildCase):
    """A recipe run as a sub-agent keeps its own tools, and `read_result` beside them where its parent has it."""

    def recipe(self):
        row = self.keep(recipe_doc('Read', prompt='Read {{source}}.', tools=['kit_store'],
                                   variables=[{'name': 'source', 'type': 'file', 'label': 'The text'}]))
        self.chosen = [row['id']]

    def test_a_recipe_child_given_a_handle_pages_it_with_read_result_where_its_parent_has_it(self):
        self.recipe()
        text = lines(40_000)
        read: list = []
        replies = self.tasks.setdefault('Read text#1.', [])
        replies.append(pager('text#1', read, replies))
        task = self.go([piece(calls=[chat_call('kit_store', kind='text', text=text)]), done()],
                       [piece(calls=[spawn_recipe('Read', {'source': {'ref': 'text#1'}}, name='r')]), done()],
                       [piece(calls=[wait('r', seconds=60)]), done()], [piece('Done.'), done()],
                       tools=['kit_store', READ_RESULT, *subagents.NAMES])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.ours_of(task['id'], 'r')['tools'], ['kit_store', READ_RESULT])
        self.assertEqual(self.ours_of(task['id'], 'r')['document']['tools'], ['kit_store'])
        self.assertEqual(self.offered(self.asked['Read text#1.'][0]), ['kit_store', READ_RESULT])
        self.assertGreater(len(read), 1)
        self.assertEqual(''.join(page_of(page) for page in read), text)

    def test_a_recipe_child_of_a_parent_without_read_result_does_not_get_it(self):
        self.recipe()
        self.child('Read text#1.', answering(piece(calls=[chat_call('kit_store', kind='text', text='x')]), done()),
                   answering(piece('Read.'), done()))
        task = self.go([piece(calls=[chat_call('kit_store', kind='text', text='blue')]), done()],
                       [piece(calls=[spawn_recipe('Read', {'source': {'ref': 'text#1'}}, name='r')]), done()],
                       [piece(calls=[wait('r', seconds=60)]), done()], [piece('Done.'), done()],
                       tools=['kit_store', *subagents.NAMES])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.ours_of(task['id'], 'r')['tools'], ['kit_store'])
        asked = self.asked['Read text#1.']
        self.assertEqual([self.offered(request) for request in asked], [['kit_store'], ['kit_store']])
        said = json.dumps([request['messages'] for request in asked])
        self.assertNotIn(READ_RESULT, said)


if __name__ == '__main__':
    unittest.main()
