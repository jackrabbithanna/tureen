"""The OS tools that read (step 7, WP-173): `ls`, `find`, `grep` and `read`, each through the executor of a real engine
with a scripted agent run whose working folder is a folder the test made under a temporary folder (granted at `ask`;
the folder store's home folder is the test's own), its calls made as a model's whose host and model are the test's.

Each tool and each limit; a paged read of a file and of a kept list by its handle; an image, a binary file, a file
with bad bytes and a name with control characters; a secret file read (asked every time, the question naming the
model's host) and searched (skipped, named); a path outside (asked every time) and one through a link out (asked); a
relative path with no working folder (refused); a path changed into a link between the check and the open. Then where
the tools are: an agent's run with a working folder and the one default's list have them (WP-180, WP-270); no other
list of the engine's, no run without a working folder, no chat and no outside MCP client has them, and an outside
client's call of one is refused. Nothing here reaches beyond the test's own folders; no process is started."""
import base64
import os
import re
import shutil
import tempfile
import threading
import unittest
from unittest.mock import patch

from pdf_kit import BROKEN, locked, pdf
from src import sent_files, tool_run
from src.agent import presets
from src.agent.loop import AgentKind
from src.chat_run import ChatKind
from src.cli.output import MARK
from src.engine import records as rec
from src.settings_registry import SECRET_PATTERNS
from src.tools import Caller, ToolContext
from src.tools import os as os_tools
from src.tools.paths import Folders, Grant
from test_mcp_server import McpCase
from test_tool_executor import ExecutorCase, call, ours

NAMES = ['ls', 'find', 'grep', 'read']
HOST_ID, HOST_NAME, MODEL = 'b52e', 'OpenRouter', 'far-model'  # a host of the engine's test fixture
PNG = b'\x89PNG\r\n\x1a\n' + bytes(range(64))
EVERY = ['allow_once', 'reject_once']


def lines(count, width=0, word='line'):
    return ''.join(f'{word} {number}'.ljust(width) + '\n' for number in range(1, count + 1))


def found(text):
    """The matching lines of a `grep` result."""
    return [line for line in text.splitlines() if ':' in line and not line.startswith(('{', '['))
            and not line.endswith(':')]


class OsCase(ExecutorCase):
    """A scripted agent run in a working folder the test made, granted at `ask`, with the four tools."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='tureen-os-read-')
        self.addCleanup(temp.cleanup)
        self.root = os.path.realpath(temp.name)
        self.home, self.work, self.elsewhere = (self.place(name) for name in ('home', 'work', 'elsewhere'))
        super().setUp()
        self.db.folders.environ = {'HOME': self.home}
        self.db.folders.add(self.work, trust='ask')

    def place(self, name):
        path = os.path.join(self.root, name)
        os.makedirs(path, exist_ok=True)
        return path

    def write(self, relative, content, folder=None):
        path = os.path.join(folder or self.work, relative)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'wb') as stream:
            stream.write(content.encode('utf-8') if isinstance(content, str) else content)
        return path

    def tools(self):
        return self.runtime.context.tools.tool_set([*NAMES, 'read_result'])

    def calling(self, calls, parent=None):
        def action(context):
            made = self.executor.run_calls(context, self.tools(), calls, parent, caller=Caller(HOST_ID, MODEL, True))
            self.rounds.append(made)
            self.settled.append(made.settled)
            return made.ask
        return action

    def resuming(self):
        def action(context):
            made = self.executor.resume(context, self.tools(), caller=Caller(HOST_ID, MODEL, True))
            self.resumed.append(made)
            if made is not None:
                self.rounds.append(made)
            return made.ask if made is not None else None
        return action

    def record(self, folder=True):
        return {'kind': 'agent', 'folder': self.work} if folder else {'kind': 'agent'}

    def ran(self, *calls, folder=True):
        """The calls of one reply, settled: [(ending, what the model reads)]."""
        settled, _stored, _items = self.one(list(calls), self.record(folder))
        return settled

    def content(self, *calls, folder=True):
        found = self.ran(*calls, folder=folder)
        self.assertEqual([one.ending for one in found], ['ok'] * len(found), [one.content for one in found])
        return [one.content for one in found]


class ListTests(OsCase):
    def test_ls_lists_a_folder_its_hidden_entries_on_asking_and_says_a_file_is_not_one(self):
        self.write('b.txt', 'b')
        self.write('.hidden', 'h')
        self.write('src/a.py', 'a')
        os.symlink(self.elsewhere, os.path.join(self.work, 'out'))
        plain, every = self.content(call('ls', {'path': '.'}), call('ls', {'path': self.work, 'all': True}))
        of_file, missing = (one.content for one in self.ran(call('ls', {'path': 'b.txt'}),
                                                            call('ls', {'path': 'b.tx'})))
        self.assertEqual(plain.splitlines()[1:4], ['b.txt', f'out -> {self.elsewhere}', 'src/'])
        self.assertIn('1 hidden entry not shown: give all true', plain)
        self.assertIn('.hidden', every)
        self.assertIn('is a file, not a folder: read it with read', of_file)
        self.assertIn('There is no file or folder', missing)
        self.assertIn(os.path.join(self.work, 'b.txt'), missing)  # the name close by

    def test_ls_shows_its_limit_and_keeps_the_whole_list_which_read_result_pages_by_its_handle(self):
        for number in range(os_tools.LIST_ENTRIES + 5):
            self.write(f'f{number:05d}', '')
        # The list's lines joined: the first not shown begins after those shown and their line breaks.
        offset = os_tools.LIST_ENTRIES * len('f00000\n')
        self.run_script([[self.calling([call('ls', {'path': '.'})]),
                          self.calling([call('read_result', {'result': {'ref': 'text#1'}, 'offset': offset})])]],
                        self.record())
        (listed,), (paged,) = self.settled
        self.assertEqual(len(listed.content.split('\n\n')[0].splitlines()), os_tools.LIST_ENTRIES + 1)
        self.assertIn(f'Showing {os_tools.LIST_ENTRIES} of {os_tools.LIST_ENTRIES + 5} entries', listed.content)
        self.assertIn(f'read_result {{"result": {{"ref": "text#1"}}, "offset": {offset}}} reads on', listed.content)
        self.assertEqual(listed.metadata['artifact'], 'text#1')
        self.assertEqual(paged.ending, 'ok', paged.content)
        self.assertEqual(paged.content.split('\n\n')[1].splitlines(),
                         [f'f{number:05d}' for number in range(os_tools.LIST_ENTRIES, os_tools.LIST_ENTRIES + 5)])

    def test_a_name_with_control_characters_and_bytes_that_are_not_utf_8_is_shown_cleaned(self):
        os.close(os.open(os.path.join(os.fsencode(self.work), b'bad\x1b[31m\nname\xff'), os.O_CREAT | os.O_WRONLY))
        listed, = self.content(call('ls', {'path': '.'}))
        self.assertIn(f'bad{MARK}[31m{MARK}name�', listed)
        self.assertNotIn('\x1b', listed)


class FindTests(OsCase):
    def test_find_matches_names_by_kind_lists_links_and_git_without_entering_them(self):
        self.write('src/a.py', 'a')
        self.write('src/deep/b.py', 'b')
        self.write('src/c.txt', 'c')
        self.write('.git/hooks/d.py', 'd')
        self.write('inner.py', 'x', self.elsewhere)
        os.symlink(self.elsewhere, os.path.join(self.work, 'out.py'))
        python, folders = self.content(call('find', {'path': '.', 'name': '*.py'}),
                                       call('find', {'path': '.', 'name': '*', 'type': 'directory'}))
        self.assertEqual(python.split('\n\n')[0].splitlines()[1:],
                         [f'out.py -> {self.elsewhere}', 'src/a.py', 'src/deep/b.py'])
        self.assertNotIn('inner.py', python)
        self.assertNotIn('hooks', python + folders)
        self.assertEqual(folders.split('\n\n')[0].splitlines()[1:], ['.git/', 'src/', 'src/deep/'])
        self.assertIn('Not entered: .git', folders)

    def test_find_shows_its_limit(self):
        for number in range(os_tools.LIST_ENTRIES + 1):
            self.write(f'many/f{number:05d}.log', '')
        found, = self.content(call('find', {'path': 'many', 'name': '*.log'}))
        self.assertIn(f'Showing {os_tools.LIST_ENTRIES} of {os_tools.LIST_ENTRIES + 1} matches', found)
        self.assertIn('text#1', found)


class GrepTests(OsCase):
    def test_grep_finds_lines_with_case_and_include_and_skips_secret_and_binary_files(self):
        self.write('src/a.py', 'Alpha = 1\nbeta = 2\nalpha()\n')
        self.write('src/b.txt', 'alpha in text\n')
        self.write('.env', 'ALPHA=made-up\n')
        self.write('keys/server.pem', 'alpha made-up\n')
        self.write('blob.bin', b'alpha\x00\x01')
        self.write('.git/config', 'alpha\n')
        exact, folded, lone = self.content(call('grep', {'pattern': 'alpha', 'paths': ['.']}),
                                           call('grep', {'pattern': 'alpha', 'paths': ['src'], 'include': '*.py',
                                                         'ignore_case': True}),
                                           call('grep', {'pattern': 'beta', 'paths': 'src/a.py'}))
        self.assertEqual(found(exact), ['src/a.py:3: alpha()', 'src/b.txt:1: alpha in text'])
        self.assertIn('Skipped the content of 2 files whose names match a secret pattern: .env, keys/server.pem.',
                      exact)
        self.assertIn('Skipped 1 binary file.', exact)
        self.assertNotIn('made-up', exact)
        self.assertEqual(found(folded), ['src/a.py:1: Alpha = 1', 'src/a.py:3: alpha()'])
        self.assertIn('src/a.py:2: beta = 2', lone)  # a lone path for the list, as small models send it

    def test_grep_shows_its_limit_and_keeps_the_rest(self):
        self.write('many.txt', lines(os_tools.GREP_LINES + 50, word='hit'))
        found, = self.content(call('grep', {'pattern': '^hit', 'paths': ['many.txt']}))
        self.assertIn(f'Showing {os_tools.GREP_LINES} of {os_tools.GREP_LINES + 50} matching lines', found)
        self.assertIn('many.txt:200: hit 200', found)
        self.assertNotIn('many.txt:201:', found)

    def test_a_pattern_that_is_not_one_and_two_paths_outside_fail_in_words(self):
        bad, two = self.ran(call('grep', {'pattern': '(', 'paths': ['.']}),
                            call('grep', {'pattern': 'x', 'paths': [self.elsewhere, self.home]}))
        self.assertIn('not a regular expression', bad.content)
        self.assertEqual(two.ending, 'error')
        self.assertIn('at most one path outside the folders', two.content)


class ReadTests(OsCase):
    def test_a_read_is_paged_by_lines_from_one_and_says_where_to_go_on(self):
        self.write('long.txt', lines(1200))
        first, middle, end, past = self.content(call('read', {'path': 'long.txt'}),
                                                call('read', {'path': 'long.txt', 'offset': 1, 'limit': 3}),
                                                call('read', {'path': 'long.txt', 'offset': 1199}),
                                                call('read', {'path': 'long.txt', 'limit': 5000}))
        body = first.split('\n\n')[1].splitlines()
        self.assertEqual((len(body), body[0], body[-1]), (os_tools.READ_LINES, 'line 1', 'line 500'))
        self.assertIn('read again with offset 501', first)
        self.assertEqual(middle.split('\n\n')[1].splitlines(), ['line 1', 'line 2', 'line 3'])
        self.assertIn('lines 1199 to 1200 of 1200', end)
        self.assertNotIn('More follows', end)
        self.assertIn('limit 5000 is more than a call gives', past)
        beyond, = self.ran(call('read', {'path': 'long.txt', 'offset': 1300}))
        self.assertIn('has 1200 lines; offset 1300 is past its end', beyond.content)

    def test_a_read_stops_at_its_bytes_and_cuts_a_long_line(self):
        self.write('wide.txt', lines(os_tools.READ_LINES, width=200))
        self.write('one.txt', 'short\n' + 'y' * (os_tools.LINE_BYTES * 2) + '\nafter\n')
        wide, one = self.content(call('read', {'path': 'wide.txt'}), call('read', {'path': 'one.txt'}))
        shown = wide.split('\n\n')[1].splitlines()
        self.assertLess(len(shown), os_tools.READ_LINES)
        self.assertLessEqual(len('\n'.join(shown).encode()), os_tools.READ_BYTES)
        self.assertIn(f'read again with offset {len(shown) + 1}', wide)
        body = one.split('\n\n')[1].splitlines()
        self.assertEqual((body[0], body[2]), ('short', 'after'))
        self.assertTrue(body[1].endswith(f'[line cut at {os_tools.LINE_CHARS} characters]'))
        self.assertIn('1 line longer than', one)

    def test_bad_bytes_are_replaced_and_control_characters_cleaned(self):
        self.write('bad.txt', b'ok \xff\xfe end \x1b[31mred\x07\r\n')
        read, = self.content(call('read', {'path': 'bad.txt'}))
        self.assertIn(f'ok �� end {MARK}[31mred{MARK}', read)
        self.assertNotIn('\x1b', read)

    def test_an_image_comes_as_an_image_artifact_and_a_binary_file_is_described(self):
        self.write('pic.png', PNG)
        self.write('blob.bin', b'\x7fELF' + bytes(100))
        self.write('data.bin', b'a\x00b')
        picture, elf, data = self.ran(call('read', {'path': 'pic.png'}), call('read', {'path': 'blob.bin'}),
                                      call('read', {'path': 'data.bin'}))
        self.assertEqual((picture.ending, picture.metadata['artifact']), ('ok', 'image#1'))
        self.assertIn('view_image', picture.content)
        image, = [part for part in picture.result.content if part['type'] == 'image']
        self.assertEqual((base64.b64decode(image['data']), image['mimeType']), (PNG, 'image/png'))
        self.assertIn('an ELF program or library, 104 bytes', elf.content)
        self.assertIn('binary data, 3 bytes', data.content)
        with patch.object(os_tools, 'IMAGE_BYTES', 10):
            large, = self.ran(call('read', {'path': 'pic.png'}))
        self.assertIn('larger than', large.content)
        self.assertNotIn('artifact', large.metadata)

    def test_a_folder_is_not_read_and_a_handle_is_read_result_s_whose_image_is_sent_to_view_image(self):
        self.place('work/sub')
        self.write('pic.png', PNG)
        self.run_script([[self.calling([call('read', {'path': 'sub'}), call('read', {'path': 'pic.png'})]),
                          self.calling([call('read', {'path': {'ref': 'image#1'}}),
                                        call('read_result', {'result': {'ref': 'image#1'}})])]], self.record())
        (folder, _picture), (handle, image) = self.settled
        self.assertIn('is a folder, not a file: list it with ls', folder.content)
        # read reads files alone (WP-277), in words that name read_result: the run has it.
        self.assertEqual((handle.ending, handle.content), ('error', 'read reads files alone. Read a stored result with '
                                                                    'read_result {"result": {"ref": "image#1"}}.'))
        self.assertEqual((image.ending, image.content),
                         ('error', 'image#1 is an image (image/png), not text: look at it with view_image '
                                   '{"image": {"ref": "image#1"}}.'))

    def test_a_relative_path_with_no_working_folder_is_refused_in_words(self):
        self.write('a.txt', 'a')
        found, = self.ran(call('read', {'path': 'a.txt'}), folder=False)
        self.assertEqual(found.ending, 'error')
        self.assertIn('is relative, and this run has no working folder; give a full path', found.content)
        typed, = self.one([call('read', {'path': 'a.txt'})],
                          {'kind': 'tool', 'name': 'read', 'arguments': {'path': 'a.txt'}}, 'cli')[0]
        self.assertIn('has no working folder', typed.content)
        path = os.path.join(self.work, 'a.txt')
        typed, = self.one([call('read', {'path': path})], {'kind': 'tool', 'name': 'read',
                                                           'arguments': {'path': path}}, 'cli')[0]
        self.assertEqual((typed.ending, typed.metadata.get('allowedBy')), ('ok', 'typed'))

    def test_a_path_changed_into_a_link_after_its_check_is_not_opened(self):
        self.write('sub/file.txt', 'inside')
        self.write('sub/file.txt', 'OUTSIDE', self.elsewhere)
        tool = self.runtime.context.tools.get('read')
        checked = tool.risk

        def swap(args, ctx):
            risk = checked(args, ctx)
            shutil.rmtree(os.path.join(self.work, 'sub'))
            os.symlink(os.path.join(self.elsewhere, 'sub'), os.path.join(self.work, 'sub'))
            return risk
        with patch.object(tool, 'risk', side_effect=swap):
            found, = self.ran(call('read', {'path': 'sub/file.txt'}))
        self.assertEqual(found.ending, 'error')
        self.assertIn('changed after it was checked', found.content)
        self.assertNotIn('OUTSIDE', found.content)


class PdfTests(OsCase):
    """`read` of a PDF (WP-321): its text by ranges of pages, whatever its name."""

    def put(self, *pages, name='book.pdf'):
        data = pdf(*pages)
        self.assertLess(len(data), 1024 * 1024)
        self.size = len(data)
        return self.write(name, data)

    def read(self, **args):
        one, = self.ran(call('read', {'path': 'book.pdf', **args}))
        return one

    def test_a_pdf_of_many_pages_is_read_to_its_end_by_ranges_each_within_the_call_s_bytes(self):
        words = [f'Page {number} of the book. ' + f'word{number} ' * 90 for number in range(1, 131)]
        path = self.put(*words)
        got, asked, calls = [], {}, 0
        while True:
            one = self.read(**asked)
            calls += 1
            self.assertLess(calls, 20)
            self.assertEqual(one.ending, 'ok', one.content)
            head, body = one.content.split('\n\n', 1)
            body, _gap, note = body.partition('\n\n[More follows')
            self.assertLessEqual(len(body.encode()), os_tools.READ_BYTES)
            numbers = [int(number) for number in re.findall(r'^\[Page (\d+)\]$', body, re.M)]
            self.assertEqual(head, f'{path} ({self.size} bytes), a PDF of 130 pages — pages {numbers[0]}-{numbers[-1]}:')
            got += numbers
            self.assertIn(words[numbers[0] - 1].strip(), body)
            if not note:
                break
            asked = {'pages': re.match(r': read again with pages "([0-9-]+)" to go on\.', note)[1]}
        self.assertEqual(got, list(range(1, 131)))
        self.assertGreater(calls, 2)

    def test_pages_in_each_form_and_each_that_is_none(self):
        path = self.put('One.', 'Two.', '', 'Four.', 'Five.')
        about = f'{path} ({self.size} bytes), a PDF of 5 pages — '
        blank = '[Page 3: no text could be read from this page.]'
        for pages, said in ((None, 'all 5 pages, with no text on page 3:\n\n[Page 1]\nOne.\n\n[Page 2]\nTwo.\n\n'
                                   f'{blank}\n\n[Page 4]\nFour.\n\n[Page 5]\nFive.'),
                            ('1-5', 'all 5 pages, '), ('4', 'page 4:\n\n[Page 4]\nFour.\n\n[More follows: read again with '
                                                          'pages "5" to go on. A call gives at most 100 pages or 32 KiB.]'),
                            (' 4 - 9 ', 'pages 4-5:\n\n[Page 4]\nFour.\n\n[Page 5]\nFive.')):
            with self.subTest(pages=pages):
                content = self.read(**({} if pages is None else {'pages': pages})).content
                self.assertTrue(content.startswith(about + said), content)
        for pages, said in (('0', 'pages 0 is not a page or a range of pages: give one as "3" or "1-5", counting from 1.'),
                            ('5-2', 'pages 5-2 is not a page'), ('1,3', 'pages 1,3 is not a page'), ('', 'is not a page'),
                            ('all', 'pages all is not a page'),
                            ('1-101', 'pages 1-101 is 101 pages, and a call reads at most 100: read pages "1-100", then go '
                                      'on from 101.'),
                            ('6', f'{path} has 5 pages; page 6 is past its end.')):
            with self.subTest(pages=pages):
                one = self.read(pages=pages)
                self.assertEqual(one.ending, 'error')
                self.assertIn(said, one.content)

    def test_lines_are_not_asked_of_a_pdf_nor_pages_of_a_text(self):
        self.put('One.')
        self.write('notes.txt', 'text\n')
        for args in ({'offset': 2}, {'limit': 5}, {'offset': 1, 'pages': '1'}):
            one = self.read(**args)
            self.assertEqual(one.ending, 'error')
            self.assertIn('is a PDF, which is read by its pages and not by lines: give pages, as "1-5"', one.content)
        one, = self.ran(call('read', {'path': 'notes.txt', 'pages': '1'}))
        self.assertEqual((one.ending, 'pages is for a PDF alone' in one.content), ('error', True))

    def test_a_scan_is_said_in_words_and_is_no_error(self):
        path = self.put('', '', '', 'Four.')
        one = self.read(pages='1-3')
        self.assertEqual((one.ending, one.content), ('ok', (
            f'{path} ({self.size} bytes), a PDF of 4 pages, has no text that can be read on pages 1-3: it may be a scan.'
            '\n\n[More follows: read again with pages "4" to go on.]')))

    def test_a_page_longer_than_a_call_is_cut_and_said_and_the_next_is_read(self):
        self.put('a' * 3000, 'Two.')
        with patch.object(os_tools, 'READ_BYTES', 1024):
            one = self.read()
            after = self.read(pages='2')
        body, note = one.content.split('\n\n', 1)[1].split('\n\n[')
        self.assertEqual((len(body), body[:12]), (1024, '[Page 1]\naaa'))
        self.assertIn(f'Page 1 is longer than a call gives; its first {1024 - len("[Page 1]") - 1} characters are shown, '
                      'and read cannot give the rest. More follows: read again with pages "2"', note)
        self.assertIn('[Page 2]\nTwo.', after.content)

    def test_a_page_past_the_bound_a_slow_one_a_locked_and_a_broken_one_end_the_one_call(self):
        path = self.put('One.', 'word ' * 200)
        with patch.object(sent_files, 'PAGE_CONTENT', 500):  # what stops a page made to fill the memory
            whole, first = self.ran(call('read', {'path': 'book.pdf'}), call('read', {'path': 'book.pdf', 'pages': '1'}))
        self.assertEqual((whole.ending, whole.content), ('error', f'{path} is a PDF whose text was not read: its page 2 is '
                                                         'too complex to read; other pages can be read with pages.'))
        self.assertEqual(first.ending, 'ok')
        release = threading.Event()
        self.addCleanup(release.set)
        with patch.object(os_tools, '_pdf_pages', lambda *args: release.wait(5)), \
                patch.object(os_tools, 'PDF_SECONDS', 0.3):
            slow = self.read()
        self.assertEqual((slow.ending, slow.content), ('error', f'{path} took longer than 0.3 seconds to read as text, so it '
                                                       'was given up. Ask for fewer pages with pages.'))
        with patch.object(os_tools, '_pdf_pages', side_effect=MemoryError()):
            self.assertIn('is a PDF that cannot be read', self.read().content)
        for data, said in ((locked(), 'is a PDF with a password'), (BROKEN, 'is a PDF that cannot be read: it may be')):
            self.write('book.pdf', data)
            one = self.read()
            self.assertEqual(one.ending, 'error')
            self.assertIn(said, one.content)
        with patch.object(os_tools, 'MAX_FILE', 10):
            self.assertIn('so it is only described', self.read().content)

    def test_the_gate_is_the_same_before_a_byte_is_parsed(self):
        self.write('keys.pem', pdf('Secret.'))
        self.write('far.pdf', pdf('Far.'), self.elsewhere)
        with patch.object(os_tools, 'open_pdf', side_effect=AssertionError('parsed')):
            for path in ('keys.pem', os.path.join(self.elsewhere, 'far.pdf')):
                with self.subTest(path=path):
                    task_id = self.run_script([[self.calling([call('read', {'path': path})])], [self.resuming()]],
                                              self.record(), state=rec.AUTH_REQUIRED)
                    self.respond(task_id, 'reject_once')
                    self.reach(task_id, rec.COMPLETED)
                    self.assertEqual(self.results(task_id)[0][2]['ending'], 'refused')

    def test_grep_still_skips_one(self):
        self.put('The heron.')
        self.assertIn('Skipped 1 binary file', self.content(call('grep', {'pattern': 'heron', 'paths': ['.']}))[0])


class AskingTests(OsCase):
    def test_a_secret_file_is_asked_about_every_time_and_the_question_names_the_host(self):
        self.write('.env', 'KEY=made-up\n')
        task_id = self.run_script([[self.calling([call('read', {'path': '.env'})])],
                                   [self.resuming(), self.calling([call('read', {'path': '.env'})])],
                                   [self.resuming()]], self.record(), state=rec.AUTH_REQUIRED)
        item, = self.asked(task_id)
        facts = ours(item)
        self.assertEqual(([option['optionId'] for option in facts['options']], facts.get('askEvery'),
                          facts.get('outside')), (EVERY, True, False))
        self.assertIn('matches a pattern of files that hold secrets', item['message'])
        self.assertIn(f'will be sent to {MODEL} on {HOST_NAME}', item['message'])
        self.respond(task_id, 'allow_once')
        self.reach(task_id, rec.AUTH_REQUIRED)
        again, = self.asked(task_id)  # the same file in the next reply: asked again
        self.assertTrue(ours(again).get('askEvery'))
        self.respond(task_id, 'reject_once')
        self.reach(task_id, rec.COMPLETED)
        self.assertEqual([(found['ending'], found.get('allowedBy') or found.get('code'))
                          for _id, _content, found in self.results(task_id)], [('ok', 'answer'), ('refused', 'rejected')])
        self.assertIn('KEY=made-up', self.results(task_id)[0][1])

    def test_a_pattern_the_user_added_makes_a_file_secret(self):
        self.write('notes.private', 'made-up')
        self.db.settings.set(SECRET_PATTERNS, ['*.private'])
        task_id = self.run_script([[self.calling([call('read', {'path': 'notes.private'})])]], self.record(),
                                  state=rec.AUTH_REQUIRED)
        self.assertTrue(ours(self.asked(task_id)[0]).get('askEvery'))
        searched, = self.content(call('grep', {'pattern': 'made', 'paths': ['.']}))
        self.assertIn('secret pattern: notes.private', searched)

    def test_a_path_outside_and_one_through_a_link_out_are_asked_about_every_time(self):
        outside = self.write('x.txt', 'far', self.elsewhere)
        os.symlink(self.elsewhere, os.path.join(self.work, 'out'))
        task_id = self.run_script([[self.calling([call('read', {'path': outside}),
                                                  call('read', {'path': 'out/x.txt'}),
                                                  call('ls', {'path': 'out'})])],
                                   [self.resuming(), self.calling([call('read', {'path': outside})])],
                                   [self.resuming()]], self.record(), state=rec.AUTH_REQUIRED)
        asked = self.asked(task_id)
        self.assertEqual([(ours(one)['outside'], ours(one)['path'], [o['optionId'] for o in ours(one)['options']])
                          for one in asked], [(True, outside, EVERY), (True, outside, EVERY),
                                              (True, self.elsewhere, EVERY)])
        self.assertIn('outside the folders this run may use', asked[0]['message'])
        self.assertIn(HOST_NAME, asked[0]['message'])
        self.respond(task_id, 'allow_once', 'allow_once', 'reject_once')
        self.reach(task_id, rec.AUTH_REQUIRED)
        again, = self.asked(task_id)
        self.assertEqual(ours(again)['path'], outside)
        self.respond(task_id, 'reject_once')
        self.reach(task_id, rec.COMPLETED)
        self.assertEqual([found.get('allowedBy') or found.get('code') for _i, _c, found in self.results(task_id)],
                         ['answer', 'answer', 'rejected', 'rejected'])

    def test_inside_the_folder_a_read_runs_unasked_by_the_setting(self):
        self.write('a.txt', 'here')
        found, = self.ran(call('read', {'path': 'a.txt'}))
        self.assertEqual((found.ending, found.metadata.get('allowedBy')), ('ok', 'setting'))


class SecretPatternTests(unittest.TestCase):
    def test_names_and_paths_that_match(self):
        for path in ('/w/.env', '/w/.env.local', '/w/prod.env', '/w/ID_RSA', '/w/certs/site.pem', '/h/.ssh/config',
                     '/h/.ssh/keys/old', '/h/.aws/credentials', '/w/secrets.yaml', '/h/.gnupg/pubring.kbx'):
            with self.subTest(path=path):
                self.assertTrue(os_tools.secret(path))
        for path in ('/w/env.py', '/w/.ssh', '/w/credentials.txt', '/w/notes.md', '/w/aws/credentials.md'):
            with self.subTest(path=path):
                self.assertFalse(os_tools.secret(path))
        self.assertTrue(os_tools.secret('/w/a.private', ['*.private']))

    def test_an_example_environment_file_and_a_virtual_environment_s_certificates_are_not_secret(self):
        for path in ('/w/.env.example', '/w/.env.sample', '/w/.env.template', '/w/sub/.ENV.Example',
                     '/w/venv/lib/python3.11/site-packages/certifi/cacert.pem'):
            with self.subTest(path=path):
                self.assertFalse(os_tools.secret(path))
        for path in ('/w/.env.local', '/w/.env.examples', '/w/server.pem', '/w/my-cacert.pem', '/h/.ssh/cacert.pem'):
            with self.subTest(path=path):
                self.assertTrue(os_tools.secret(path))
        # A pattern the user added still covers one.
        self.assertTrue(os_tools.secret('/w/.env.example', ['.env.example']))
        self.assertTrue(os_tools.secret('/w/certifi/cacert.pem', ['*.pem']))
        self.assertTrue(os_tools.secret('/w/certifi/cacert.pem', ['certifi/*']))

    def test_a_read_s_risk_marks_a_secret_file_by_the_name_asked_for_and_the_file_it_reaches(self):
        root = tempfile.mkdtemp(prefix='tureen-os-secret-')
        self.addCleanup(shutil.rmtree, root, True)
        root = os.path.realpath(root)
        with open(os.path.join(root, 'plain.txt'), 'w') as stream:
            stream.write('x')
        os.symlink('plain.txt', os.path.join(root, '.env'))
        os.symlink('.env', os.path.join(root, 'innocent'))
        ctx = ToolContext(folders=Folders(root, (Grant(root, 'ask'),)), settings={})
        read = os_tools.Read()
        self.assertEqual([read.risk({'path': name}, ctx).ask_every for name in ('plain.txt', '.env', 'innocent')],
                         [False, True, False])


class WhereTheyAreTests(OsCase):
    def test_a_run_in_a_folder_has_them_and_no_other_list_no_run_without_one_and_no_chat_but_a_typed_call_does(self):
        registry = self.runtime.context.tools
        self.assertEqual(registry.names(os_tools.SOURCE), [*NAMES, 'write', 'edit', 'export_diagram', 'command', 'git'])
        self.assertEqual(registry.source('read'), 'os')
        for params in ({}, {'preset': presets.CONDUCTOR}):
            listed = [tool['name'] for tool in self.engine.list_tools(params)['tools']]
            self.assertFalse(set(NAMES) & set(listed), params)
        listed = [tool['name'] for tool in self.engine.list_tools({'preset': presets.AGENT})['tools']]
        self.assertLessEqual(set(NAMES), set(listed))
        agent = AgentKind(self.runtime.context)
        self.assertLessEqual(set(NAMES), set(agent.tool_set({'folder': self.work, 'tools': NAMES}).names()))
        self.assertIsNone(agent.refuse({'tools': NAMES, 'folder': self.work}, {}))
        # The folder decides, and no preset: a record of before that names the New Agent's has them in its folder.
        for record in ({'tools': NAMES}, {'preset': presets.AGENT}, {'preset': presets.CONDUCTOR}):
            self.assertFalse(set(NAMES) & set(agent.tool_set(record).every()), record)
        self.assertLessEqual(set(NAMES), set(agent.tool_set({'preset': presets.AGENT, 'folder': self.work}).names()))
        named = agent.tool_set({'tools': ['read', 'list_models']})
        self.assertEqual(named.names(), ['list_models'])
        self.assertIsNone(named.get('read'))
        self.assertEqual(agent.refuse({'tools': ['read']}, {}), agent._unfoldered({}))
        chat = ChatKind(self.runtime.context)
        self.assertEqual(chat.refuse({'toolNames': ['ls']}, {}), 'There is no tool named ls.')
        self.assertIsNone(chat._tool_set({'toolNames': ['ls']}).get('ls'))
        self.assertIsNone(tool_run.ToolKind(self.runtime.context).refuse({'name': 'ls', 'arguments': {'path': '/'}},
                                                                         {}))


class McpTests(McpCase):
    def test_tureen_s_mcp_server_lists_none_of_them_and_refuses_a_call_of_one(self):
        folder = tempfile.mkdtemp(prefix='tureen-os-mcp-')
        self.addCleanup(shutil.rmtree, folder, True)
        client = self.client()
        listed = [tool['name'] for tool in client.result('tools/list')['tools']]
        self.assertFalse(set(NAMES) & set(listed))
        for name, arguments in (('ls', {'path': folder}), ('read', {'path': os.path.join(folder, 'a')})):
            with self.subTest(tool=name):
                self.assertEqual(client.tool(name, arguments)['error'],
                                 {'code': -32602, 'message': f'Unknown tool: {name}'})
        self.assertEqual(self.runs(), 0)
        # A run of the `mcp` profile started another way is refused it too, as switched off.
        task = self.engine.send(tool_run.send_params('ls', {'path': folder}), 'mcp')
        self.reach(task['id'], rec.FAILED)
        self.assertEqual(self.failed(task['id'])[0], 'The tool ls is switched off.')


if __name__ == '__main__':
    unittest.main()
