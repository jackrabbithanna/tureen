"""The OS tools that change files (step 7, WP-174): `write` and `edit`, through the executor of a real engine with a
scripted agent run whose working folder is a folder the test made under a temporary folder (granted at `ask`; the
folder store's home folder is the test's own), as `test_os_read` runs the reading tools.

D1's ladder on its own (`os_write.matched`): each rung and each failure, CRLF and the marks `read` shows. Then through
the executor: a new file in new folders, a replaced file, a shrink and a delete-only edit (warned), the mode, CRLF and a
file that is not UTF-8; `.git`, Tureen's own folder and a `read_only` folder refused, typed or not; an `ask` folder
asked once a run, a `trusted` one not, a path outside and a link out asked every time, with the change in the
question; a hard-linked file; a folder swapped for a link between the check and the write; two edits of one file in one
reply, in order; which calls of one reply wait for which, a change and a search, listing or find of its folder, a
command and a git call that changes the repository keeping their place, shown with calls held at a gate; the same
order between the agents of one run (WP-260), each agent's round on a thread of its own: a write waits for another's,
two reads run at once, commands in the order they came, a stop of either agent or of the run frees the wait, and the
stretch's end to wait frees a call waiting its turn with words; three failed edits stop the run and ask. Then what is kept: put back one change and all of a run's
(the last first), a file changed since (not without `force`), a file made (removed), Tureen's own folder re-checked,
and the kept content swept with its session; `changes/list` and `changes/revert` in both modes, and over the socket a
command and a marked connection refused the revert. Where they are: an agent's run with a working folder and the one
default's list (WP-180, WP-270), and no other list, run without a working folder, chat or outside MCP client.
Nothing here reaches beyond the test's own folders; no process is started."""
import os
import shutil
import stat
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import engine_modes
from src.agent import owner as owners
from src.agent import presets
from src.agent.loop import AgentKind
from src.chat_run import ChatKind
from src.cli.output import MARK
from src.engine import events as ev
from src.engine import records as rec
from src.engine.run import Stopped
from src.engine.calls import EngineService
from src.engine.client import EngineClient
from src.engine.connection import Connection, hello
from src.engine.errors import ClientNotPermittedError, InvalidParamsError
from src.engine.server import Server
from src.file_changes import KEPT, MOVED, PROTECTED
from src.settings_policy import ASKING
from src.tools import EXECUTE, READ, WRITE, Caller, Risk, Tool, ToolResult, executor, files, os_write
from src.tools.executor import LIMIT_RAISE
from src.tools.os_write import BLANK_ENDS, EXACT, INDENT, MISSING, TWICE, EditFailed, matched
from src.writer import OrderedWriter, WriteRefused, write_guarded
from engine_kind import WAIT, until
from test_mcp_server import McpCase
from test_os_read import HOST_NAME, MODEL, OsCase, lines
from test_socket import Checker
from test_tool_executor import call, ours
from tool_kit import _object

NAMES = ['ls', 'find', 'grep', 'read', 'write', 'edit']
PATH_OPTIONS = ['allow_once', 'allow_run', 'reject_once']
EVERY = ['allow_once', 'reject_once']


def edit(path, old, new):
    return call('edit', {'path': path, 'old_text': old, 'new_text': new})


def write(path, content):
    return call('write', {'path': path, 'content': content})


class LadderTests(unittest.TestCase):
    def test_each_rung_matches_once_and_says_which(self):
        text = 'def f():\n    a = 1\n    b = 2\n\nend\n'
        found = matched(text, 'a = 1', 'a = 3')
        self.assertEqual((found.text, found.rung, found.line), (text.replace('a = 1', 'a = 3'), EXACT, 2))
        found = matched(text, '\n\n    b = 2\n\n\n', '\n    b = 4\n\n')
        self.assertEqual((found.text, found.rung), (text.replace('b = 2', 'b = 4'), BLANK_ENDS))
        found = matched(text, 'a = 1\nb = 2\n', 'a = 1\nif b:\n    b = 5\n')
        self.assertEqual((found.text, found.rung, found.line),
                         ('def f():\n    a = 1\n    if b:\n        b = 5\n\nend\n', INDENT, 2))

    def test_missing_gives_the_nearest_lines_and_how_to_fix_it(self):
        text = ''.join(f'line {number}\n' for number in range(1, 30)) + '    total = price * count\n'
        with self.assertRaises(EditFailed) as caught:
            matched(text, 'total = price * amount\n', 'x')
        words = str(caught.exception)
        self.assertEqual(caught.exception.kind, MISSING)
        self.assertIn('old_text was not found', words)
        self.assertIn('30:     total = price * count', words)
        self.assertIn('copy old_text from it exactly', words)

    def test_twice_names_the_lines_and_says_to_add_context(self):
        with self.assertRaises(EditFailed) as caught:
            matched('x = 1\ny = 2\nx = 1\n', 'x = 1', 'x = 2')
        self.assertEqual(caught.exception.kind, TWICE)
        self.assertIn('appears 2 times in the file (at lines 1, 3)', str(caught.exception))
        self.assertIn('put the same lines in new_text as well', str(caught.exception))
        with self.assertRaises(EditFailed) as caught:
            matched('  a\n  b\n    a\n    b\n', 'a\nb\n', 'c\n')
        self.assertIn('with its indentation shifted', str(caught.exception))

    def test_nothing_to_find_and_nothing_to_change_fail(self):
        for old, new, kind in (('', 'x', os_write.EMPTY), ('a', 'a', os_write.SAME)):
            with self.subTest(old=old), self.assertRaises(EditFailed) as caught:
                matched('a\n', old, new)
            self.assertEqual(caught.exception.kind, kind)

    def test_crlf_is_kept_and_a_mixed_file_is_named(self):
        found = matched('one\r\ntwo\r\nthree\r\n', 'two\nthree\n', 'TWO\nTHREE\n')
        self.assertEqual(found.text, 'one\r\nTWO\r\nTHREE\r\n')
        with self.assertRaises(EditFailed) as caught:
            matched('one\r\ntwo\nthree\n', 'one\ntwo\n', 'x')
        self.assertIn('CRLF and others with LF', str(caught.exception))

    def test_a_mark_read_showed_is_not_matched_and_says_why(self):
        with self.assertRaises(EditFailed) as caught:
            matched('bell\x07here\n', f'bell{MARK}here', 'bell')
        self.assertIn(f'read shows as {MARK}', str(caught.exception))
        self.assertEqual(matched('bell\x07here\n', 'here', 'there').text, 'bell\x07there\n')


    def test_the_blank_ends_rung_matches_whole_lines_only(self):
        for text, old in (('max = 10\n', 'x = 1\n    '), ('a foo bar\n', '\nfoo')):
            with self.subTest(old=old), self.assertRaises(EditFailed) as caught:
                matched(text, old, 'y')
            self.assertEqual(caught.exception.kind, MISSING)
        found = matched('a\n\nb\nc\n', '\nb\n\n', '\n\n')  # blank throughout: the line goes, and its break
        self.assertEqual((found.text, found.rung), ('a\n\nc\n', BLANK_ENDS))

    def test_the_indentation_rung_keeps_new_text_s_depth_against_old_text_s(self):
        found = matched('    if a:\n        x()\n', 'if a:\n    x()', '    y()')
        self.assertEqual((found.text, found.rung), ('        y()\n', INDENT))
        found = matched('a()\n    b()\n', '    a()\n        b()', '    c()\n    d()')
        self.assertEqual((found.text, found.rung), ('c()\nd()\n', INDENT))
        for text, old, new in (('a()\nb()\n', '    a()\n    b()', 'c()'),  # c() would go below depth 0
                               ('\tif a:\n\t    x()\n', '    if a:\n        x()', 'y()')):  # tabs against spaces
            with self.subTest(text=text), self.assertRaises(EditFailed) as caught:
                matched(text, old, new)
            self.assertEqual(caught.exception.kind, MISSING)

    def test_a_secret_file_s_failure_shows_none_of_its_lines(self):
        text = 'TOKEN=abc\n' * 3 + 'PASSWORD=hunter\n'
        with self.assertRaises(EditFailed) as caught:
            matched(text, 'PASSWORD=hunt\n', 'TOKEN=abc', shown=False)
        words = str(caught.exception)
        self.assertNotIn('hunter', words)
        self.assertNotIn('nearest', words)
        self.assertNotIn('already in the file', words)
        self.assertIn('hold secrets', words)

    def test_matching_stops_when_the_call_is_stopped(self):
        stopped = type('Cancel', (), {'is_cancelled': lambda self: True})()
        with self.assertRaises(os_write.Stopped):
            matched('a\n' * 10, 'b', 'c', cancel=stopped)


class FilesTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='tureen-files-')
        self.addCleanup(temp.cleanup)
        self.folder = temp.name
        self.parent = os.open(self.folder, os.O_RDONLY | os.O_DIRECTORY)
        self.addCleanup(os.close, self.parent)

    def test_the_temporary_name_stays_within_255_bytes(self):
        names = []
        rename = os.rename

        def seen(source, target, **kwargs):
            names.append(source)
            return rename(source, target, **kwargs)
        name = 'é' * 127  # 254 bytes
        with patch.object(files.os, 'rename', side_effect=seen):
            files.replace(self.parent, name, b'x')
        temp, = names
        raw = os.fsencode(temp)
        self.assertTrue(raw.startswith(b'.') and raw.endswith(b'.tureen') and len(raw) <= 255, raw)
        self.assertEqual(sorted(os.listdir(self.folder)), [name])

    def test_a_failed_sync_after_the_rename_is_logged_not_raised(self):
        with patch.object(files, '_sync_folder', side_effect=OSError(5, 'EIO')), self.assertLogs(files.log, 'WARNING'):
            files.replace(self.parent, 'a.txt', b'new')
        with open(os.path.join(self.folder, 'a.txt'), 'rb') as stream:
            self.assertEqual(stream.read(), b'new')


class GuardedWriteTests(unittest.TestCase):
    def setUp(self):
        self.writer = OrderedWriter()
        self.addCleanup(lambda: self.writer.error is None and self.writer.flush().result(5))

    def test_a_failing_job_is_handed_back_and_the_writer_runs_on(self):
        def fails():
            raise ValueError('no')
        with self.assertRaises(ValueError):
            write_guarded(self.writer, fails)
        self.assertIsNone(self.writer.error)
        self.assertEqual(write_guarded(self.writer, lambda: 7), 7)

    def test_a_stopped_writer_refuses_at_once_and_a_late_job_never_runs(self):
        held, ran = threading.Event(), []
        self.writer.submit(lambda: held.wait(5))
        with self.assertRaises(WriteRefused):
            write_guarded(self.writer, lambda: ran.append(1), timeout=0.2)  # queued behind: abandoned
        held.set()
        self.writer.flush().result(5)
        self.assertEqual(ran, [])
        self.writer.submit(lambda: 1 / 0)  # a raw job that fails stops the writer
        until(lambda: self.writer.error is not None, 5)
        with self.assertRaises(WriteRefused):
            write_guarded(self.writer, lambda: ran.append(2))
        self.assertEqual(ran, [])


class WriteCase(OsCase):
    """`OsCase` with the writing tools offered too."""

    def tools(self):
        return self.runtime.context.tools.tool_set(NAMES)

    def read_file(self, relative, folder=None):
        with open(os.path.join(folder or self.work, relative), 'rb') as stream:
            return stream.read()

    def trusted(self):
        """The working folder at `trusted`: a write runs unasked."""
        folder, = [one for one in self.db.folders.folders() if one['path'] == self.work]
        self.db.folders.update(folder['id'], {'trust': 'trusted'})

    def limiting(self, turns=1):
        """An action that checks the run's limits before a request, as the agent loop does, and asks when one is
        reached."""
        def action(context):
            made = self.executor.request_limit(context, turns)
            if made is not None:
                self.rounds.append(made)
                return made.ask
            return None
        return action

    def all_changes(self):
        with self.db._get_conn() as conn:
            return [dict(row) for row in conn.execute('SELECT * FROM file_changes ORDER BY id')]


class WriteTests(WriteCase):
    def setUp(self):
        super().setUp()
        self.trusted()

    def test_a_new_file_in_new_folders_is_made_and_kept_as_made(self):
        said, = self.content(write('a/b/new.txt', 'one\ntwo\n'))
        self.assertEqual(self.read_file('a/b/new.txt'), b'one\ntwo\n')
        self.assertIn('a new file of 2 lines', said)
        self.assertIn('--- /dev/null\n+++ b/a/b/new.txt\n', said)
        change, = [row for row in self.all_changes()]
        self.assertEqual((change['path'], change['before_mode'], change['before_artifact']),
                         (os.path.join(self.work, 'a/b/new.txt'), None, None))

    def test_the_diff_names_a_file_from_the_working_folder_and_one_elsewhere_whole_each_with_one_slash(self):
        self.write('sub/a.txt', 'one\n')
        other = self.place('other')
        self.db.folders.add(other, trust='trusted')
        self.write('b.txt', 'one\n', folder=other)
        record = dict(self.record(), allowedFolders=[other])
        settled, _stored, _items = self.one([write(os.path.join(self.work, 'sub/a.txt'), 'two\n'),
                                             write(os.path.join(other, 'b.txt'), 'two\n')], record)
        inside, elsewhere = [one.content for one in settled]
        self.assertIn('\n\n--- a/sub/a.txt\n+++ b/sub/a.txt\n', inside)
        whole = os.path.join(other, 'b.txt').lstrip('/')
        self.assertIn(f'\n\n--- a/{whole}\n+++ b/{whole}\n', elsewhere)
        self.assertNotIn('a//', inside + elsewhere)
        self.assertEqual(os_write.header('/w/x/y.txt', '/w'), 'x/y.txt')
        self.assertEqual(os_write.header('/v/y.txt', '/w'), 'v/y.txt')
        self.assertEqual(os_write.header('/wx/y.txt', '/w'), 'wx/y.txt')
        self.assertEqual(os_write.header('/v/y.txt', None), 'v/y.txt')

    def test_a_replaced_file_gives_its_diff_and_keeps_what_it_held(self):
        self.write('a.txt', 'one\ntwo\nthree\n')
        task_id = self.run_script([[self.calling([write('a.txt', 'one\n2\nthree\n')])]], self.record())
        said = self.results(task_id)[0][1]
        self.assertIn('1 line added, 1 removed', said)
        self.assertIn('-two\n+2', said)
        change, = self.db.changes.changes(session_id=self.db.runs.get_run(task_id)['session_id'])
        self.assertEqual(self.db.changes.before(change), b'one\ntwo\nthree\n')
        self.assertEqual(self.content(write('a.txt', 'one\n2\nthree\n'))[0],
                         f'{os.path.join(self.work, "a.txt")} already holds this content: nothing was written.')

    def test_a_sharp_shrink_and_a_delete_only_edit_are_warned(self):
        self.write('long.txt', lines(40))
        said, = self.content(write('long.txt', lines(5)))
        self.assertIn('The file shrinks sharply: from 40 lines to 5', said)
        self.write('b.txt', 'keep\ndrop\nkeep too\n')
        said, = self.content(edit('b.txt', 'drop\n', ''))
        self.assertIn('This edit only deletes lines: 1 removed, none added', said)
        self.assertEqual(self.read_file('b.txt'), b'keep\nkeep too\n')

    def test_the_mode_and_crlf_are_kept(self):
        path = self.write('run.sh', 'echo one\r\necho two\r\n')
        os.chmod(path, 0o750)
        self.content(edit('run.sh', 'echo two\n', 'echo 2\n'))
        self.assertEqual((self.read_file('run.sh'), stat.S_IMODE(os.stat(path).st_mode)),
                         (b'echo one\r\necho 2\r\n', 0o750))
        said, = self.content(write('run.sh', 'echo three\n'))
        self.assertEqual(self.read_file('run.sh'), b'echo three\r\n')
        self.assertIn('CRLF', said)

    def test_a_file_that_is_not_utf8_or_is_binary_is_not_edited(self):
        self.write('latin.txt', 'caf\xe9\n'.encode('latin-1'))
        self.write('blob.bin', b'\x00\x01\x02text')
        for name in ('latin.txt', 'blob.bin'):
            found, = self.ran(edit(name, 'caf', 'cafe'))
            self.assertEqual(found.ending, 'error')
        self.assertIn('is not UTF-8 text (byte 4 is not)', self.ran(edit('latin.txt', 'caf', 'x'))[0].content)
        self.assertEqual(self.read_file('latin.txt'), 'caf\xe9\n'.encode('latin-1'))
        self.assertEqual(self.all_changes(), [])

    def test_a_hard_linked_file_is_replaced_and_its_other_name_keeps_the_old_content(self):
        path = self.write('linked.txt', 'old\n')
        twin = os.path.join(self.elsewhere, 'twin.txt')
        os.link(path, twin)
        said, = self.content(edit('linked.txt', 'old', 'new'))
        self.assertIn('had 1 other name (hard links)', said)
        self.assertEqual((self.read_file('linked.txt'), self.read_file('twin.txt', self.elsewhere)),
                         (b'new\n', b'old\n'))

    def test_a_folder_swapped_for_a_link_after_the_check_is_not_written_through(self):
        self.write('sub/file.txt', 'inside\n')
        self.write('sub/file.txt', 'outside\n', self.elsewhere)
        tool = self.runtime.context.tools.get('write')
        checked = tool.risk

        def swap(args, ctx):
            risk = checked(args, ctx)
            shutil.rmtree(os.path.join(self.work, 'sub'))
            os.symlink(os.path.join(self.elsewhere, 'sub'), os.path.join(self.work, 'sub'))
            return risk
        with patch.object(tool, 'risk', side_effect=swap):
            found, = self.ran(write('sub/file.txt', 'changed\n'))
        self.assertEqual(found.ending, 'error')
        self.assertIn('changed after it was checked', found.content)
        self.assertEqual(self.read_file('sub/file.txt', self.elsewhere), b'outside\n')
        self.assertEqual(self.all_changes(), [])

    def test_a_file_swapped_for_a_link_after_the_check_is_replaced_not_followed(self):
        path = self.write('f.txt', 'inside\n')
        target = self.write('f.txt', 'outside\n', self.elsewhere)
        tool = self.runtime.context.tools.get('edit')
        checked = tool.risk

        def swap(args, ctx):
            risk = checked(args, ctx)
            os.unlink(path)
            os.symlink(target, path)
            return risk
        with patch.object(tool, 'risk', side_effect=swap):
            found, = self.ran(edit('f.txt', 'side', 'SIDE'))
        self.assertEqual(found.ending, 'error')
        self.assertIn('now a link', found.content)
        self.assertEqual(self.read_file('f.txt', self.elsewhere), b'outside\n')

    def test_two_edits_of_one_file_in_one_reply_run_in_their_order(self):
        self.write('order.txt', 'a\n')
        tool = self.runtime.context.tools.get('edit')
        ran = tool.run
        first = []

        def slow(args, ctx, cancel):
            if not first:
                first.append(args['old_text'])
                time.sleep(0.3)  # were they not in order, the second would run first and fail
            return ran(args, ctx, cancel)
        with patch.object(tool, 'run', side_effect=slow):
            said = self.content(edit('order.txt', 'a', 'b'), edit('order.txt', 'b', 'c'), read_call('order.txt'))
        self.assertEqual(self.read_file('order.txt'), b'c\n')
        self.assertIn('c', said[2])

    def test_unrelated_calls_run_beside_two_edits_of_one_file_in_order(self):
        self.write('one.txt', 'a\n')
        self.write('two.txt', 'a\n')
        tool = self.runtime.context.tools.get('edit')
        ran, journal, lock = tool.run, [], threading.Lock()

        def logged(args, ctx, cancel):
            key = f'{args["path"]}:{args["old_text"]}'
            with lock:
                journal.append(('enter', key))
            if key == 'one.txt:a':
                time.sleep(0.3)
            try:
                return ran(args, ctx, cancel)
            finally:
                with lock:
                    journal.append(('leave', key))
        with patch.object(tool, 'run', side_effect=logged):
            self.content(edit('one.txt', 'a', 'b'), edit('one.txt', 'b', 'c'), edit('two.txt', 'a', 'z'))
        self.assertLess(journal.index(('enter', 'two.txt:a')), journal.index(('leave', 'one.txt:a')))
        self.assertLess(journal.index(('leave', 'one.txt:a')), journal.index(('enter', 'one.txt:b')))
        self.assertEqual((self.read_file('one.txt'), self.read_file('two.txt')), (b'c\n', b'z\n'))

    def test_a_change_too_large_to_diff_gives_its_counts(self):
        self.write('big.txt', lines(os_write.DIFF_MOST_LINES + 10))
        said, = self.content(write('big.txt', lines(os_write.DIFF_MOST_LINES + 12)))
        self.assertIn('2 lines added, 0 removed', said)
        self.assertIn('too large to show line by line', said)
        self.assertNotIn('+line', said)

    def test_a_change_that_cannot_be_kept_is_not_made_and_the_writer_runs_on(self):
        self.write('a.txt', 'one\n')
        def kept_files():
            return {os.path.join(top, name) for top, _dirs, names in os.walk(self.folder) for name in names
                    if os.sep + 'artifacts' + os.sep in os.path.join(top, name)}
        before = kept_files()
        with patch.object(self.db.changes, 'add', side_effect=RuntimeError('disk')):
            found, = self.ran(edit('a.txt', 'one', 'two'))
        self.assertEqual(found.ending, 'error')
        self.assertIn('could not be kept first', found.content)
        self.assertEqual(self.read_file('a.txt'), b'one\n')
        self.assertIsNone(self.runtime.context.storage.writer.error)
        self.assertEqual(kept_files() - before, set())
        said, = self.content(edit('a.txt', 'one', 'two'))  # and the next change is made
        self.assertEqual(self.read_file('a.txt'), b'two\n')


class Gate:
    """Where the calls of the order tests start: each records its start under its key, and a key the test holds
    waits there until the test releases it (or the call is stopped), so the test sees which call is in flight
    while another is held. A fresh gate for each reply."""

    def __init__(self, held=()):
        self.lock = threading.Lock()
        self.held = set(held)
        self.journal: list = []
        self.started: dict = {}
        self.released: dict = {}

    def _event(self, events, key):
        with self.lock:
            return events.setdefault(key, threading.Event())

    def enter(self, key, cancel):
        with self.lock:
            self.journal.append(('enter', key))
        self._event(self.started, key).set()
        if key in self.held:
            released, deadline = self._event(self.released, key), time.monotonic() + WAIT
            while not released.wait(0.02):
                if cancel.is_cancelled():
                    return
                if time.monotonic() > deadline:
                    raise AssertionError(f'{key} was never released')
        with self.lock:
            self.journal.append(('leave', key))

    def release(self, key):
        self._event(self.released, key).set()

    def began(self, key, seconds):
        return self._event(self.started, key).wait(seconds)


class Placed(Tool):
    """A call whose risk is what its arguments say, run at the test's gate under its `key`: a file tool's of `risk`
    naming `paths` as checked (the first as `where`, each in `names`, as `grep` gives them), a `command` contained
    with the network off (as `shell` gives it, in the working folder), or with neither no OS call at all."""
    name, title, description, kind = 'kit_placed', 'Placed', 'Wait at the gate.', None
    input_schema = _object({'key': {'type': 'string'}, 'risk': {'type': 'string', 'enum': [READ, WRITE]},
                            'paths': {'type': 'array', 'items': {'type': 'string'}},
                            'command': {'type': 'string'}}, ['key'])

    def __init__(self, case):
        self.case = case

    def risk(self, args, ctx):
        if args.get('command'):
            return Risk(EXECUTE, where=ctx.folders.where(ctx.folders.working), command=args['command'],
                        contained=True)
        wheres = [ctx.folders.where(path) for path in args.get('paths', ())]
        return Risk(args.get('risk', READ), where=wheres[0] if wheres else None,
                    names=tuple(where.path for where in wheres))

    def run(self, args, ctx, cancel):
        self.case.gate.enter(args['key'], cancel)
        return ToolResult(summary=f'done {args["key"]}')


class FakeGit(Placed):
    """The git tool of the source `os` as the executor sees it: `status` and `log` read the working folder (`where`
    and `names`, as `Git.risk` gives them), any other operation changes the repository there."""
    name, title, description = 'git', 'Git', 'Wait at the gate as git.'
    input_schema = _object({'key': {'type': 'string'}, 'operation': {'type': 'string'}}, ['key', 'operation'])

    def risk(self, args, ctx):
        where = ctx.folders.where(ctx.folders.working)
        if args['operation'] in ('status', 'log'):
            return Risk(READ, where=where, names=(where.path,))
        return Risk(WRITE, where=where)


def placed(key, *paths, risk=READ, command=None):
    return call('kit_placed', {'key': key, 'risk': risk, 'paths': list(paths),
                               **({'command': command} if command else {})})


def git(key, operation):
    return call('git', {'key': key, 'operation': operation})


class OrderCase(WriteCase):
    """Calls held at a gate (`Gate`): the real file tools are watched at the gate under their own names, held there
    when the test says so, so the paths they name are theirs; `kit_placed` and a fake git stand for the rest."""
    WATCHED = ('ls', 'find', 'grep', 'read', 'write', 'edit')
    HELD_SECONDS = 0.5  # how long a call that must wait is seen not to start

    def setUp(self):
        super().setUp()
        self.trusted()
        self.gate = Gate()
        for name in self.WATCHED:
            tool = self.runtime.context.tools.get(name)
            patcher = patch.object(tool, 'run', side_effect=self.watched(name, tool.run))
            patcher.start()
            self.addCleanup(patcher.stop)
        self.write('notes.txt', 'one\ntwo\n')
        self.write('a/one.txt', 'one\n')
        self.write('b/two.txt', 'two\n')

    def open(self):
        runtime = super().open()
        registry = runtime.context.tools
        registry.replace('os', [registry.get(name) for name in registry.names('os') if name != 'git']
                         + [FakeGit(self)])
        registry.register('placed', [Placed(self)])
        return runtime

    def watched(self, name, ran):
        def run(args, ctx, cancel):
            self.gate.enter(name, cancel)
            return ran(args, ctx, cancel)
        return run

    def tools(self):
        return self.runtime.context.tools.tool_set([*NAMES, 'kit_placed', 'git'])


class OrderTests(OrderCase):
    """Which calls of one reply wait for which (`executor._waits_for`): the first call is held at the gate, and the
    second is seen to start beside it, or not to start until it is released."""

    def in_call_order(self, task_id, results):
        """The results are written in the order of the calls, whichever ran first."""
        self.assertEqual([call_id for call_id, _c, _m in results],
                         [event['toolCallId'] for event in self.starts(task_id)])

    def order(self, first, second, keys, together):
        """Run `first` and `second` as one reply, the first (its key `keys[0]`) held at the gate: the second (its key
        `keys[1]`) starts beside it when `together`, else only once it is released. Every call ends ok, and the
        results are written in the order of the calls."""
        held, then = keys
        gate = self.gate = Gate([held])
        self.addCleanup(gate.release, held)  # a failed test leaves no call held
        task_id = self.run_script([[self.calling([first, second])]], self.record(), state=rec.WORKING)
        self.assertTrue(self.gate.began(held, WAIT), f'{held} never started')
        if together:
            self.assertTrue(self.gate.began(then, WAIT), f'{then} did not start beside {held}')
        else:
            self.assertFalse(self.gate.began(then, self.HELD_SECONDS), f'{then} started while {held} was held')
        self.gate.release(held)
        self.assertTrue(self.gate.began(then, WAIT), f'{then} never started')
        self.reach(task_id, rec.COMPLETED)
        results = self.results(task_id)
        self.assertEqual([metadata['ending'] for _id, _content, metadata in results], ['ok', 'ok'],
                         [content for _id, content, _metadata in results])
        self.in_call_order(task_id, results)
        if not together:
            self.assertLess(self.gate.journal.index(('leave', held)), self.gate.journal.index(('enter', then)))
        return results

    def test_a_search_listing_or_find_of_a_folder_waits_for_a_change_of_a_file_in_it(self):
        for changed, keys in ((write('notes.txt', 'one\nTWO\n'), 'write'), (edit('notes.txt', 'two', 'TWO'), 'edit')):
            for looking, name in ((call('grep', {'pattern': 'TWO', 'paths': [self.work]}), 'grep'),
                                  (call('ls', {'path': '.'}), 'ls'),
                                  (call('find', {'path': '.', 'name': '*.txt'}), 'find')):
                with self.subTest(changed=keys, looking=name):
                    self.write('notes.txt', 'one\ntwo\n')
                    _changed, found = self.order(changed, looking, (keys, name), together=False)
                    if name == 'grep':
                        self.assertIn('1 matching line', found[1])
                        self.assertIn('notes.txt:2: TWO', found[1])

    def test_a_change_of_a_file_waits_for_a_listing_of_its_folder(self):
        self.order(call('ls', {'path': 'a'}), write('a/one.txt', 'ONE\n'), ('ls', 'write'), together=False)

    def test_a_search_whose_second_path_holds_the_changed_file_waits(self):
        self.order(write('b/two.txt', 'TWO\n'), call('grep', {'pattern': 'TWO', 'paths': ['a', 'b']}),
                   ('write', 'grep'), together=False)

    def test_a_command_keeps_its_place_among_the_file_calls_and_the_commands(self):
        for first, second, keys in (
                (write('a/one.txt', 'ONE\n'), placed('cmd', command='cat a/one.txt'), ('write', 'cmd')),
                (placed('cmd', command='echo x > b/new.txt'), read_call('notes.txt'), ('cmd', 'read')),
                (placed('cmd1', command='true'), placed('cmd2', command='echo two'), ('cmd1', 'cmd2'))):
            with self.subTest(keys=keys):
                self.order(first, second, keys, together=False)

    def test_a_git_call_that_changes_the_repository_keeps_its_place_either_way_round(self):
        for first, second, keys in ((git('commit', 'commit'), read_call('b/two.txt'), ('commit', 'read')),
                                    (write('a/one.txt', 'ONE\n'), git('add', 'add'), ('write', 'add')),
                                    (git('switch', 'switch'), git('status', 'status'), ('switch', 'status')),
                                    (placed('cmd', command='true'), git('log', 'log'), ('cmd', 'log'))):
            with self.subTest(keys=keys):
                self.order(first, second, keys, together=False)

    def test_a_read_only_git_call_is_a_read_of_its_working_folder(self):
        self.order(git('status', 'status'), write('a/one.txt', 'ONE\n'), ('status', 'write'), together=False)
        self.order(write('a/one.txt', 'one\n'), git('log', 'log'), ('write', 'log'), together=False)
        self.order(git('status', 'status'), read_call('a/one.txt'), ('status', 'read'), together=True)
        self.order(git('status', 'status'), git('log', 'log'), ('status', 'log'), together=True)

    def test_calls_that_do_not_meet_run_at_once(self):
        for first, second, keys in (
                (placed('r1', self.work), placed('r2', self.work), ('r1', 'r2')),  # two reads of one folder
                (call('grep', {'pattern': 'o', 'paths': ['.']}), call('ls', {'path': '.'}), ('grep', 'ls')),
                (read_call('a/one.txt'), write('b/two.txt', 'TWO\n'), ('read', 'write')),  # unrelated files
                (write('a/one.txt', 'ONE\n'), call('ls', {'path': 'b'}), ('write', 'ls')),  # another folder
                (write('a/one.txt', 'one\n'), placed('web'), ('write', 'web')),  # no OS call
                (placed('cmd', command='true'), placed('own'), ('cmd', 'own')),
                (git('commit', 'commit'), placed('mcp'), ('commit', 'mcp'))):
            with self.subTest(keys=keys):
                self.order(first, second, keys, together=True)

    def test_with_one_call_at_a_time_every_call_waits_its_turn(self):
        self.db.settings.set('limits.parallel_tool_calls', 1)
        self.order(placed('r1', self.work), placed('r2', self.work), ('r1', 'r2'), together=False)
        self.order(write('a/one.txt', 'ONE\n'), placed('web'), ('write', 'web'), together=False)

    def test_three_calls_settle_in_their_order_whatever_runs_first(self):
        gate = self.gate = Gate(['write'])
        self.addCleanup(gate.release, 'write')
        calls = [write('a/one.txt', 'ONE\n'), call('ls', {'path': 'b'}),
                 call('grep', {'pattern': 'ONE', 'paths': ['a']})]
        task_id = self.run_script([[self.calling(calls)]], self.record(), state=rec.WORKING)
        self.assertTrue(self.gate.began('ls', WAIT))  # beside the write, which is held
        self.assertFalse(self.gate.began('grep', self.HELD_SECONDS))  # it searches the folder written
        self.gate.release('write')
        self.reach(task_id, rec.COMPLETED)
        results = self.results(task_id)
        self.in_call_order(task_id, results)
        self.assertIn('two.txt', results[1][1])
        self.assertIn('one.txt:1: ONE', results[2][1])
        self.assertLess(self.gate.journal.index(('enter', 'ls')), self.gate.journal.index(('leave', 'write')))


class Agent(owners.Owned):
    """One agent of a run as the executor sees it (`agent.owner`): the run's context written through as its owner,
    the agents' `held`, and a stop of its own, as a sub-agent's context gives them (`agent.subagents.Child`)."""

    def __init__(self, context, owner, held):
        super().__init__(context, owner, owner)
        self.held = held
        self.halted = threading.Event()
        self.hooks: list = []

    @property
    def stopping(self):
        return self.halted.is_set() or self.context.stopping

    def check(self):
        self.context.check()
        if self.halted.is_set():
            raise Stopped()

    def on_cancel(self, hook, subagent=None):
        self.hooks.append(hook)
        self.context.on_cancel(hook, subagent=subagent)

    def stop(self):
        self.halted.set()
        for hook in list(self.hooks):
            (hook.cancel if hasattr(hook, 'cancel') else hook)()


class AgentsOrderTests(OrderCase):
    """The order of the calls of one reply holds between the agents of one run (WP-260): each agent's round settles on
    a thread of its own in one stretch, under the agents' one `Held`, each starting once the test says, so the order
    the calls come in is the test's. A write waits for another agent's write of the same file, two reads run at once,
    commands run one after another in the order they came, a stop of the agent in flight, of the one waiting, or of
    the run frees the wait, and the stretch's end to wait frees a call waiting its turn with words. Every thread ends
    at a deadline."""

    def setUp(self):
        super().setUp()
        self.held = owners.Held(threading.Condition())
        self.agents: dict = {}
        self.settled_by: dict = {}

    def watched(self, name, ran):
        """At the gate under the tool's name and what tells the calls apart: a write's content, a read's offset."""
        def run(args, ctx, cancel):
            told = args.get('content') if name == 'write' else args.get('offset') if name == 'read' else None
            self.gate.enter(name if told is None else f'{name} {str(told).strip()}', cancel)
            return ran(args, ctx, cancel)
        return run

    def side_by_side(self, *rounds):
        """An action that settles each round `(owner, calls, after)` as one agent of the run (owner None, the run's
        first; else a sub-agent, announced first) on a thread of its own, started once `after()` is true; then writes
        each sub-agent's end. What each settled is kept by owner (None where its round was stopped)."""
        def action(context):
            for owner, _calls, _after in rounds:
                if owner is not None:
                    context.subagent(owner, owner)
                self.agents[owner] = Agent(context, owner, self.held)

            def settle(owner, calls, after):
                until(after)
                try:
                    made = self.executor.run_calls(self.agents[owner], self.tools(), calls,
                                                   caller=Caller('b52e', MODEL, True))
                    self.settled_by[owner] = made.settled
                except Stopped:
                    self.settled_by[owner] = None
                except Exception as exc:  # a round that failed: it is no stop
                    self.settled_by[owner] = exc
            threads = [threading.Thread(target=settle, args=one, name='TureenTestAgent', daemon=True) for one in rounds]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(WAIT)
            self.assertFalse([thread for thread in threads if thread.is_alive()], 'A round never ended')
            for owner, _calls, _after in rounds:
                if owner is not None:
                    context.close_owned(owner)
                    context.emit(ev.subagent_finished(owner) if self.settled_by.get(owner) is not None
                                 else ev.subagent_error(owner, 'Stopped', 'cancelled'))
            return None
        return action

    def go(self, *rounds, then=()):
        """The rounds side by side, then the actions `then` in the same stretch."""
        return self.run_script([[self.side_by_side(*rounds), *then]], self.record(), state=rec.WORKING)

    def waiting_turn(self, count=1):
        """Until `count` calls wait their turn behind another agent's."""
        return lambda: len(self.held.queue) >= count

    def began(self, key):
        return lambda: self.gate.started.get(key) is not None and self.gate.started[key].is_set()

    def endings(self, owner):
        return [(one.ending, one.content) for one in self.settled_by[owner]]

    def test_a_write_waits_for_another_agent_s_write_of_the_same_file_and_writes_on_what_it_left(self):
        self.gate = Gate(['write A'])
        self.addCleanup(self.gate.release, 'write A')
        task_id = self.go(('a', [write('notes.txt', 'A\n')], lambda: True),
                          (None, [write('notes.txt', 'P\n')], self.began('write A')))
        self.assertTrue(self.gate.began('write A', WAIT))
        until(self.waiting_turn())
        self.assertFalse(self.gate.began('write P', self.HELD_SECONDS), 'The second write started beside the first')
        self.gate.release('write A')
        self.reach(task_id, rec.COMPLETED)
        self.assertLess(self.gate.journal.index(('leave', 'write A')), self.gate.journal.index(('enter', 'write P')))
        self.assertEqual([ending for ending, _words in self.endings('a') + self.endings(None)], ['ok', 'ok'])
        self.assertEqual(self.read_file('notes.txt'), b'P\n')
        until(lambda: (self.held.flight, self.held.queue) == ([], []))
        self.assertWellFormed(task_id)

    def test_two_agents_reads_of_one_file_run_at_once_and_a_call_that_is_no_os_call_beside_a_write(self):
        self.gate = Gate(['read 1', 'write A'])
        self.addCleanup(self.gate.release, 'read 1')
        self.addCleanup(self.gate.release, 'write A')
        task_id = self.go(('a', [call('read', {'path': 'notes.txt', 'offset': 1})], lambda: True),
                          ('b', [call('read', {'path': 'notes.txt', 'offset': 2})], self.began('read 1')),
                          ('c', [write('a/one.txt', 'A\n')], self.began('read 2')),
                          (None, [placed('web')], self.began('write A')))
        for key in ('read 1', 'read 2', 'write A', 'web'):
            self.assertTrue(self.gate.began(key, WAIT), f'{key} did not start beside the others')
        self.assertEqual(self.held.queue, [])
        self.gate.release('read 1')
        self.gate.release('write A')
        self.reach(task_id, rec.COMPLETED)
        self.assertWellFormed(task_id)

    def test_commands_of_three_agents_run_one_after_another_in_the_order_they_came(self):
        self.gate = Gate(['one', 'two'])
        for key in ('one', 'two'):
            self.addCleanup(self.gate.release, key)
        task_id = self.go(('a', [placed('one', command='true')], lambda: True),
                          ('b', [placed('two', command='true')], self.began('one')),
                          ('c', [placed('three', command='true')], self.waiting_turn(1)))
        until(self.waiting_turn(2))
        self.assertFalse(self.gate.began('two', self.HELD_SECONDS))
        self.gate.release('one')
        self.assertTrue(self.gate.began('two', WAIT))
        self.assertFalse(self.gate.began('three', self.HELD_SECONDS), 'The third command passed the second')
        self.gate.release('two')
        self.reach(task_id, rec.COMPLETED)
        self.assertEqual([entry for entry in self.gate.journal],
                         [('enter', 'one'), ('leave', 'one'), ('enter', 'two'), ('leave', 'two'), ('enter', 'three'),
                          ('leave', 'three')])
        self.assertWellFormed(task_id)

    def test_a_stop_of_the_agent_whose_call_waits_frees_the_calls_that_came_after_it(self):
        self.gate = Gate(['one'])
        self.addCleanup(self.gate.release, 'one')
        task_id = self.go(('a', [placed('one', command='true')], lambda: True),
                          ('b', [placed('two', command='true')], self.began('one')),
                          ('c', [placed('three', command='true')], self.waiting_turn(1)))
        until(self.waiting_turn(2))
        self.agents['b'].stop()
        until(lambda: 'b' in self.settled_by)
        self.assertIsNone(self.settled_by['b'])
        self.assertEqual(len(self.held.queue), 1)  # the third waits for the first alone now
        self.gate.release('one')
        self.reach(task_id, rec.COMPLETED)
        self.assertNotIn(('enter', 'two'), self.gate.journal)
        self.assertIn(('enter', 'three'), self.gate.journal)
        self.assertEqual(self.endings('c'), [('ok', 'done three')])
        stopped, = [event for event in self.starts(task_id) if event.get('subagentRunId') == 'b']
        result, = [event for _s, event in self.stored(task_id) if event['type'] == 'TOOL_CALL_RESULT'
                   and event['toolCallId'] == stopped['toolCallId']]
        self.assertEqual(ours(result)['ending'], 'cancelled')

    def test_a_stop_of_the_agent_in_flight_frees_the_one_waiting_its_turn(self):
        self.gate = Gate(['one'])
        self.addCleanup(self.gate.release, 'one')
        task_id = self.go(('a', [placed('one', command='true')], lambda: True),
                          (None, [placed('two', command='true')], self.began('one')))
        until(self.waiting_turn(1))
        self.agents['a'].stop()  # its call is told to stop, and leaves the gate
        self.reach(task_id, rec.COMPLETED)
        self.assertIsNone(self.settled_by['a'])
        self.assertEqual(self.endings(None), [('ok', 'done two')])
        self.assertEqual(self.gate.journal, [('enter', 'one'), ('enter', 'two'), ('leave', 'two')])  # one left stopped
        self.assertWellFormed(task_id)

    def test_a_stop_of_the_run_frees_a_call_waiting_its_turn(self):
        self.gate = Gate(['one'])
        self.addCleanup(self.gate.release, 'one')
        task_id = self.go(('a', [placed('one', command='true')], lambda: True),
                          (None, [placed('two', command='true')], self.began('one')))
        until(self.waiting_turn(1))
        self.engine.cancel_task({'id': task_id})
        self.reach(task_id, rec.CANCELED)
        until(lambda: len(self.settled_by) == 2)
        self.assertEqual(self.settled_by, {'a': None, None: None})
        self.assertNotIn(('enter', 'two'), self.gate.journal)
        until(lambda: (self.held.flight, self.held.queue) == ([], []))

    def test_a_round_that_fails_before_its_call_s_tool_starts_leaves_nothing_in_flight(self):
        real = executor.Executor._seen
        failed = []

        def seen(found, context, one, calls):
            if owners.of(context) == 'a' and not failed:
                failed.append(one.written.call_id)
                raise RuntimeError('No tool context for this call.')
            return real(found, context, one, calls)
        patcher = patch.object(executor.Executor, '_seen', seen)
        patcher.start()
        self.addCleanup(patcher.stop)
        task_id = self.go(('a', [write('notes.txt', 'A\n')], lambda: True),
                          (None, [write('notes.txt', 'P\n')], lambda: 'a' in self.settled_by))
        self.reach(task_id, rec.COMPLETED)
        self.assertIsInstance(self.settled_by['a'], RuntimeError)
        self.assertEqual(len(failed), 1)
        self.assertEqual(self.endings(None), [('ok', self.endings(None)[0][1])])
        self.assertEqual(self.read_file('notes.txt'), b'P\n')
        self.assertNotIn(('enter', 'write A'), self.gate.journal)
        until(lambda: (self.held.flight, self.held.queue) == ([], []))

    def test_a_call_waiting_its_turn_as_the_stretch_ends_to_wait_does_not_run_and_says_so(self):
        ending = threading.Event()
        self.held = owners.Held(threading.Condition(), ending.is_set)
        self.gate = Gate(['one'])
        self.addCleanup(self.gate.release, 'one')
        # Three calls allowed: one, web and a last call; the one that never ran is not counted.
        self.db.settings.set('limits.max_tool_calls', 3)
        task_id = self.go(('a', [placed('one', command='true')], lambda: True),
                          (None, [placed('two', command='true'), placed('web')], self.began('one')),
                          then=[self.calling([placed('last')])])
        until(self.waiting_turn(1))
        ending.set()  # an agent asks, or the parent took a pause
        until(lambda: None in self.settled_by)
        self.assertEqual(self.endings(None), [('cancelled', executor.NOT_RUN_WORDS), ('ok', 'done web')])
        self.gate.release('one')
        self.reach(task_id, rec.COMPLETED)
        self.assertEqual([metadata.get('code') for _id, content, metadata in self.results(task_id)
                          if content == executor.NOT_RUN_WORDS], [executor.NOT_RUN])
        self.assertEqual([one.ending for one in self.settled[-1]], ['ok'])  # not asked about the limit
        self.assertEqual(executor.Executor._fold(self.db.runs.read_events(task_id)).made, 3)
        self.assertEqual(self.held.calls, set())  # its place among the calls held was let go with its result
        self.assertNotIn(('enter', 'two'), self.gate.journal)
        self.assertEqual(self.endings('a'), [('ok', 'done one')])


def read_call(path):
    return call('read', {'path': path})


class AskingTests(WriteCase):
    def setUp(self):
        super().setUp()
        self.locked = self.place('locked')
        self.db.folders.add(self.locked, trust='read_only')
        self.own = self.place('home/.local/share/tureen')

    def test_git_tureen_s_own_and_a_read_only_folder_are_refused_typed_or_not(self):
        os.makedirs(os.path.join(self.work, '.git'))
        targets = (os.path.join(self.work, '.git', 'config'), os.path.join(self.own, 'x.txt'),
                   os.path.join(self.locked, 'x.txt'))
        record = dict(self.record(), allowedFolders=[self.locked])
        settled, _stored, _items = self.one([*[write(path, 'x') for path in targets], edit(targets[0], 'a', 'b')],
                                            record)
        self.assertEqual([(one.ending, one.code) for one in settled],
                         [('refused', 'protected'), ('refused', 'protected'), ('refused', 'read_only'),
                          ('refused', 'protected')])
        # Typed: the command line's call, which has no folders yet (WP-184), for the two that need none; and a run
        # with folders whose calls are taken as typed, for all three.
        for path in targets[:2]:
            arguments = {'path': path, 'content': 'x'}
            typed, = self.one([write(path, 'x')], {'kind': 'tool', 'name': 'write', 'arguments': arguments}, 'cli')[0]
            self.assertEqual((typed.ending, typed.code), ('refused', 'protected'), path)
        with patch('src.tools.executor.typed', return_value=True):
            settled, _stored, _items = self.one([write(path, 'x') for path in targets], record)
        self.assertEqual([(one.ending, one.code) for one in settled],
                         [('refused', 'protected'), ('refused', 'protected'), ('refused', 'read_only')])
        self.assertEqual([os.path.exists(path) for path in targets], [False] * 3)

    def test_an_ask_folder_asks_once_a_run_with_the_change_and_a_trusted_one_does_not(self):
        self.write('a.txt', lines(30))
        task_id = self.run_script([[self.calling([write('a.txt', lines(3))])],
                                   [self.resuming(), self.calling([edit('a.txt', 'line 2\n', '')])]],
                                  self.record(), state=rec.AUTH_REQUIRED)
        item, = self.asked(task_id)
        facts = ours(item)
        self.assertEqual((facts['path'], facts['trust'], [option['optionId'] for option in facts['options']]),
                         (os.path.join(self.work, 'a.txt'), 'ask', PATH_OPTIONS))
        change = facts['change']
        self.assertEqual((change['created'], change['added'], change['removed'], change['warnings'], change['cut']),
                         (False, 0, 27, ['shrinks'], False))
        self.assertIn('-line 30', change['diff'])
        self.assertIn('much smaller: 3 lines in place of 30', item['message'])
        self.assertEqual([note['kind'] for note in facts['notes']], ['warning'])
        self.assertIn('much smaller: 3 lines in place of 30', facts['notes'][0]['text'])
        self.respond(task_id, 'allow_once')
        self.reach(task_id, rec.COMPLETED)
        self.assertEqual([(found['ending'], found.get('allowedBy')) for _i, _c, found in self.results(task_id)],
                         [('ok', 'answer'), ('ok', 'answer')])
        self.assertEqual(self.read_file('a.txt'), b'line 1\nline 3\n')
        self.trusted()
        found, = self.ran(write('b.txt', 'b\n'))
        self.assertEqual((found.ending, found.metadata.get('allowedBy')), ('ok', 'trust'))

    def artifacts(self, task_id):
        with self.db._get_conn() as conn:
            return [dict(row) for row in conn.execute('SELECT name, media_type FROM artifacts WHERE run_id=?',
                                                       (task_id,))]

    def test_a_long_change_is_cut_in_the_question_and_nothing_of_it_is_kept_after_a_no(self):
        outside = os.path.join(self.elsewhere, 'big.txt')
        task_id = self.run_script([[self.calling([write('big.txt', lines(400)), write(outside, lines(5))])],
                                   [self.resuming()]], self.record(), state=rec.AUTH_REQUIRED)
        change = ours(self.asked(task_id)[0])['change']
        self.assertEqual((change['cut'], change['lines'], change['created'], change['added']), (True, 403, True, 400))
        self.assertLessEqual(len(change['diff'].splitlines()), os_write.DIFF_LINES)
        self.assertNotIn('whole', change)
        self.respond(task_id, 'reject_once', 'reject_once')
        self.reach(task_id, rec.COMPLETED)
        self.assertEqual(self.artifacts(task_id), [])
        self.assertFalse(os.path.exists(outside))

    def test_a_secret_file_is_asked_every_time_and_none_of_its_lines_reach_the_model(self):
        self.trusted()
        path = self.write('.env', 'KEY=made-up\nOTHER=two\n')
        task_id = self.run_script([[self.calling([write('.env', 'KEY=changed\nOTHER=two\n')])], [self.resuming()]],
                                  self.record(), state=rec.AUTH_REQUIRED)
        item, = self.asked(task_id)
        facts = ours(item)
        self.assertEqual((facts['askEvery'], [o['optionId'] for o in facts['options']]), (True, EVERY))
        self.assertEqual({key: facts['change'][key] for key in ('diff', 'added', 'removed', 'hidden')},
                         {'diff': '', 'added': 1, 'removed': 1, 'hidden': 'secret'})
        self.assertIn('matches a pattern of files that hold secrets', item['message'])
        self.assertIn(f'The change comes from {MODEL} on {HOST_NAME}', item['message'])
        # The sentences after the question, each with its kind: what goes to which model is `sent`, and the message
        # is the question and those sentences, as before.
        self.assertEqual([note['kind'] for note in facts['notes']], ['sent'])
        self.assertTrue(item['message'].endswith(' ' + facts['notes'][0]['text']))
        self.assertNotIn('KEY', str(facts))
        self.respond(task_id, 'allow_once')
        self.reach(task_id, rec.COMPLETED)
        (_id, said, found), = self.results(task_id)
        self.assertEqual(found['ending'], 'ok')
        self.assertIn('1 line added, 1 removed', said)
        self.assertNotIn('KEY', said)
        # Nothing a handle names: the kept content alone, what the file held before and what was written (WP-376),
        # neither with a name.
        self.assertEqual(self.artifacts(task_id), [{'name': None, 'media_type': 'application/octet-stream'}] * 2)
        self.assertEqual(self.read_file('.env'), b'KEY=changed\nOTHER=two\n')
        arguments = {'path': path, 'old_text': 'KEY=nothing', 'new_text': 'KEY=x'}
        typed, = self.one([call('edit', arguments)], {'kind': 'tool', 'name': 'edit', 'arguments': arguments}, 'cli')[0]
        self.assertEqual(typed.ending, 'error')
        self.assertNotIn('KEY', typed.content.replace(path, ''))
        self.assertIn('hold secrets', typed.content)

    # A folder of skills (step 13, WP-301).

    IN_SKILLS = 'It is inside a folder of skills, which a later run may read as instructions.'

    def about(self, *calls, record=None, profile='tab'):
        """The questions of one reply's calls, each refused, and what each settled as."""
        task_id = self.run_script([[self.calling(list(calls))], [self.resuming()]], record or self.record(), profile,
                                  state=rec.AUTH_REQUIRED)
        asked = self.asked(task_id)
        self.respond(task_id, *(['reject_once'] * len(asked)))
        self.reach(task_id, rec.COMPLETED)
        return asked

    def test_a_write_into_a_folder_of_skills_is_asked_every_time_with_its_diff_and_no_word_of_secrets(self):
        self.write('.agents/skills/sums/SKILL.md', 'one\ntwo\n')
        self.write('deep/a/.claude/skills/x.md', 'one\n')
        self.write('kept/x.md', 'one\n')
        os.makedirs(os.path.join(self.work, '.codex'))
        os.symlink(os.path.join(self.work, 'kept'), os.path.join(self.work, '.codex', 'skills'))
        os.symlink(os.path.join(self.work, '.agents', 'skills'), os.path.join(self.work, 'link'))
        self.db.rules.add('tool', 'allow', tool='write')
        calls = [edit('.agents/skills/sums/SKILL.md', 'two', 'TWO'), write('deep/a/.claude/skills/x.md', 'two\n'),
                 write('.codex/skills/x.md', 'two\n'), write('link/new/SKILL.md', 'two\n'),
                 write('.Agents/Skills/n.md', 'two\n')]
        for trust in ('ask', 'trusted'):
            folder, = [one for one in self.db.folders.folders() if one['path'] == self.work]
            self.db.folders.update(folder['id'], {'trust': trust})
            for asking in ASKING:
                self.db.settings.set('approval.write', asking)
                for profile, extra in (('tab', {}), ('cli', {'yes': ['write'], 'canAnswer': True})):
                    with self.subTest(trust=trust, asking=asking, profile=profile):
                        asked = self.about(*calls, record={**self.record(), **extra}, profile=profile)
                        self.assertEqual(len(asked), len(calls))
                        for item in asked:
                            facts = ours(item)
                            self.assertEqual((facts['askEvery'], [o['optionId'] for o in facts['options']]), (True, EVERY))
                            self.assertIn(self.IN_SKILLS, item['message'])
                            self.assertNotIn('secret', item['message'])
                            self.assertNotIn('is not sent to it', item['message'])
                            self.assertIsNone(facts['change']['hidden'])
                            self.assertRegex(facts['change']['diff'], r'(?i)\+two')

    def test_an_earlier_yes_does_not_cover_the_next_and_the_result_gives_the_diff(self):
        self.trusted()
        made = write('.agents/skills/sums/SKILL.md', 'one\n')
        task_id = self.run_script([[self.calling([made])], [self.resuming(), self.calling([
            edit('.agents/skills/sums/SKILL.md', 'one', 'two')])], [self.resuming()]], self.record(),
            state=rec.AUTH_REQUIRED)
        self.respond(task_id, 'allow_once')
        self.reach(task_id, rec.AUTH_REQUIRED)
        self.assertIn(self.IN_SKILLS, self.asked(task_id)[0]['message'])
        self.respond(task_id, 'allow_once')
        self.reach(task_id, rec.COMPLETED)
        self.assertEqual([found['ending'] for _id, _said, found in self.results(task_id)], ['ok', 'ok'])
        self.assertIn('-one\n+two', self.results(task_id)[1][1])
        self.assertNotIn('secret', self.results(task_id)[1][1])

    def test_a_secret_file_in_one_is_a_secret_file_s(self):
        self.write('.agents/skills/sums/.env', 'KEY=made-up\n')
        item, = self.about(write('.agents/skills/sums/.env', 'KEY=changed\n'))
        self.assertIn('matches a pattern of files that hold secrets', item['message'])
        self.assertIn('is not sent to it', item['message'])
        self.assertNotIn(self.IN_SKILLS, item['message'])
        self.assertEqual((ours(item)['change']['hidden'], ours(item)['change']['diff']), ('secret', ''))

    def test_the_other_places_skills_are_kept_in_and_a_name_that_only_looks_like_one(self):
        self.trusted()
        self.db.settings.set('skills.folders', [os.path.join(self.work, 'mine'), '~/none', 'relative'])
        with patch('src.skills.places.SYSTEM', os.path.join(self.work, 'system')):
            asked = self.about(write('mine/x/SKILL.md', 'x\n'), write('system/x/SKILL.md', 'x\n'))
        self.assertEqual([self.IN_SKILLS in item['message'] for item in asked], [True, True])
        plain = self.ran(write('agents/skills/x.md', 'x\n'), write('.agents/x.md', 'x\n'), write('.agents/x/skills', 'x\n'),
                         write('minex.md', 'x\n'))
        self.assertEqual([(one.ending, one.metadata.get('allowedBy')) for one in plain], [('ok', 'trust')] * 4)

    def test_a_folder_of_skills_that_is_a_link_is_one_by_its_real_path_and_a_single_skill_that_is_a_link_is_not(self):
        self.trusted()
        home = self.place('home')
        self.db.skills.environ = {'HOME': home}
        for path, real in ((os.path.join(home, '.claude'), 'dot/skills'), (os.path.join(self.work, '.codex'), 'own')):
            os.makedirs(path)
            os.makedirs(os.path.join(self.work, real))
            os.symlink(os.path.join(self.work, real), os.path.join(path, 'skills'))
        asked = self.about(write('dot/skills/x/SKILL.md', 'x\n'), write('own/x/SKILL.md', 'x\n'))
        self.assertEqual([self.IN_SKILLS in item['message'] for item in asked], [True, True])
        # Known not to be caught: the folder one skill's link leads to, written by its own path.
        os.makedirs(os.path.join(self.work, '.agents', 'skills'))
        os.makedirs(os.path.join(self.work, 'one'))
        os.symlink(os.path.join(self.work, 'one'), os.path.join(self.work, '.agents', 'skills', 'one'))
        plain, = self.ran(write('one/SKILL.md', 'x\n'))
        self.assertEqual((plain.ending, plain.metadata.get('allowedBy')), ('ok', 'trust'))
        self.assertEqual(len(self.about(write('.agents/skills/one/SKILL.md', 'y\n'))), 1)

    def test_one_outside_the_folders_and_the_library_are_as_they_were(self):
        outside = os.path.join(self.elsewhere, '.agents', 'skills', 'x', 'SKILL.md')
        item, = self.about(write(outside, 'x\n'))
        self.assertEqual((ours(item)['outside'], ours(item).get('askEvery')), (True, None))
        self.assertIn('It is outside the folders this run may use.', item['message'])
        self.assertNotIn(self.IN_SKILLS, item['message'])
        refused, = self.ran(write(os.path.join(self.db.skills.library, 'x', 'SKILL.md'), 'x\n'))
        self.assertEqual((refused.ending, refused.metadata['code']), ('refused', 'protected'))

    def test_a_typed_one_runs_as_a_typed_write_of_a_secret_file_does(self):
        arguments = {'path': '.agents/skills/x.md', 'content': 'x\n'}
        typed, = self.one([call('write', arguments)], {'kind': 'tool', 'name': 'write', 'arguments': arguments,
                                                       'folder': self.work}, 'cli')[0]
        self.assertEqual((typed.ending, typed.metadata.get('allowedBy')), ('ok', 'typed'))

    def test_outside_is_asked_every_time_and_a_link_out_is_refused_typed_or_not(self):
        outside = os.path.join(self.elsewhere, 'far.txt')
        self.write('far.txt', 'far\n', self.elsewhere)
        self.write('sub/x.txt', 'far\n', self.elsewhere)
        os.symlink(outside, os.path.join(self.work, 'out.txt'))
        os.symlink(os.path.join(self.elsewhere, 'sub'), os.path.join(self.work, 'sub'))
        task_id = self.run_script([[self.calling([write(outside, 'near\n'), edit('out.txt', 'far', 'link'),
                                                  write('sub/x.txt', 'link\n')])],
                                   [self.resuming(), self.calling([write(outside, 'again\n')])],
                                   [self.resuming()]], self.record(), state=rec.AUTH_REQUIRED)
        asked = self.asked(task_id)
        self.assertEqual([(ours(one)['outside'], ours(one)['path'], [o['optionId'] for o in ours(one)['options']])
                          for one in asked], [(True, outside, EVERY)])
        self.assertIn('outside the folders', asked[0]['message'])
        first = self.settled[0]
        self.assertEqual([one.ending for one in first], ['error', 'error'])  # the two through links; the third asks
        self.assertIn(f'leads to {outside}, outside the folders this run may use', first[0].content)
        self.assertIn(f'If {outside} is meant, name that path itself', first[0].content)
        self.respond(task_id, 'allow_once')
        self.reach(task_id, rec.AUTH_REQUIRED)
        again, = self.asked(task_id)
        self.assertEqual(ours(again)['path'], outside)
        self.respond(task_id, 'reject_once')
        self.reach(task_id, rec.COMPLETED)
        self.assertEqual(self.read_file('far.txt', self.elsewhere), b'near\n')
        with patch('src.tools.executor.typed', return_value=True):
            typed, = self.ran(edit('out.txt', 'near', 'typed'))
        self.assertEqual(typed.ending, 'error')
        self.assertEqual((self.read_file('far.txt', self.elsewhere), self.read_file('sub/x.txt', self.elsewhere)),
                         (b'near\n', b'far\n'))
        self.assertTrue(os.path.islink(os.path.join(self.work, 'out.txt')))

    def test_a_link_that_stays_inside_is_asked_about_and_written_at_its_target(self):
        target = self.write('real/target.txt', 'old\n')
        os.symlink(target, os.path.join(self.work, 'alias.txt'))
        task_id = self.run_script([[self.calling([edit('alias.txt', 'old', 'new')])], [self.resuming()]],
                                  self.record(), state=rec.AUTH_REQUIRED)
        item, = self.asked(task_id)
        self.assertEqual((ours(item)['path'], ours(item)['outside']), (target, False))
        self.respond(task_id, 'allow_once')
        self.reach(task_id, rec.COMPLETED)
        self.assertEqual(self.read_file('real/target.txt'), b'new\n')
        self.assertTrue(os.path.islink(os.path.join(self.work, 'alias.txt')))

    def test_three_edits_in_a_row_that_do_not_match_stop_the_run_and_ask(self):
        self.trusted()
        self.write('f.txt', 'alpha\n')
        missing = os.path.join(self.work, 'none.txt')
        replies = [edit('f.txt', 'beta', 'x'), edit('f.txt', 'gamma', 'x'), edit('f.txt', 'alpha', 'omega'),
                   edit('f.txt', 'beta', 'x'), edit('f.txt', 'x', 'x'), edit('none.txt', 'a', 'b'),
                   edit('none.txt', 'a', 'b'), edit('none.txt', 'a', 'b'), edit('f.txt', 'gamma', 'x')]
        task_id = self.run_script([[*[self.calling([one]) for one in replies], self.limiting(),
                                    self.calling([edit('f.txt', 'delta', 'x')]), self.limiting()],
                                   [self.resuming(), self.calling([edit('f.txt', 'beta', 'x')]), self.limiting()]],
                                  self.record(), state=rec.INPUT_REQUIRED)
        item, = self.asked(task_id)
        limit = ours(item)['limit']
        self.assertEqual((limit['key'], limit['path'], limit['raise']),
                         ('edit_failures', os.path.join(self.work, 'f.txt'), 3))
        self.assertIn('have failed 3 times in this run', item['message'])
        self.respond(task_id, LIMIT_RAISE)
        self.reach(task_id, rec.COMPLETED)
        self.assertEqual(self.read_file('f.txt'), b'omega\n')
        found = [(one['ending'], one.get('code')) for _i, _c, one in self.results(task_id)]
        self.assertEqual(found, [('error', 'no_match'), ('error', 'no_match'), ('ok', None), ('error', 'no_match'),
                                 ('error', None), ('error', None), ('error', None), ('error', None),
                                 ('error', 'no_match'), ('error', 'no_match'), ('error', 'no_match')])
        self.assertFalse(os.path.exists(missing))


class RevertTests(WriteCase):
    def setUp(self):
        super().setUp()
        self.trusted()

    def run_calls(self, *replies, **kwargs):
        """One run whose replies are `replies`; its id."""
        return self.run_script([[self.calling(list(calls)) for calls in replies]], self.record(), **kwargs)

    def test_a_change_is_put_back_and_all_of_a_run_s_go_last_first(self):
        self.write('kept.txt', 'one\n')
        task_id = self.run_calls([write('made.txt', 'first\n')], [edit('made.txt', 'first', 'second')],
                                 [edit('kept.txt', 'one', 'two')])
        listed = self.engine.list_changes({'runId': task_id})['changes']
        self.assertEqual([(os.path.basename(one['path']), one['created'], one['canRevert'], one['changedSince'])
                          for one in listed], [('made.txt', True, True, False), ('made.txt', False, True, False),
                                               ('kept.txt', False, True, False)])
        self.assertEqual(self.engine.revert_changes({'id': listed[2]['id']}),
                         {'reverted': [listed[2]['id']], 'changedSince': [], 'refused': []})
        self.assertEqual(self.read_file('kept.txt'), b'one\n')
        answer = self.engine.revert_changes({'runId': task_id})
        self.assertEqual(answer, {'reverted': [listed[1]['id'], listed[0]['id']], 'changedSince': [], 'refused': []})
        self.assertFalse(os.path.exists(os.path.join(self.work, 'made.txt')))
        self.assertEqual([one['reverted'] for one in self.engine.list_changes({'runId': task_id})['changes']],
                         [True] * 3)
        again = self.engine.revert_changes({'id': listed[0]['id']})
        self.assertEqual(again['refused'], [{'id': listed[0]['id'], 'path': listed[0]['path'], 'reason': 'reverted'}])

    def test_a_file_changed_since_is_put_back_only_when_told(self):
        self.write('a.txt', 'one\n')
        task_id = self.run_calls([edit('a.txt', 'one', 'two')], [write('new.txt', 'made\n')])
        self.write('a.txt', 'someone else\n')
        self.write('new.txt', 'theirs\n')
        changes = self.engine.list_changes({'runId': task_id})['changes']
        self.assertEqual([one['changedSince'] for one in changes], [True, True])
        answer = self.engine.revert_changes({'runId': task_id})
        self.assertEqual((answer['reverted'], sorted(one['path'] for one in answer['changedSince'])),
                         ([], sorted(one['path'] for one in changes)))
        self.assertEqual(self.read_file('a.txt'), b'someone else\n')
        forced = self.engine.revert_changes({'runId': task_id, 'force': True})
        self.assertEqual((forced['reverted'], forced['refused']),
                         ([changes[0]['id']], [{'id': changes[1]['id'], 'path': changes[1]['path'], 'reason': KEPT}]))
        self.assertEqual((self.read_file('a.txt'), self.read_file('new.txt')), (b'one\n', b'theirs\n'))

    def test_revert_anyway_forces_only_the_changes_shown_and_names_another_changed_in_between(self):
        self.write('a.txt', 'one\n')
        self.write('b.txt', 'bee\n')
        task_id = self.run_calls([edit('a.txt', 'one', 'two')], [edit('b.txt', 'bee', 'BEE')])
        first, second = self.engine.list_changes({'runId': task_id})['changes']
        self.write('a.txt', 'someone else\n')
        answer = self.engine.revert_changes({'runId': task_id})
        self.assertEqual((answer['reverted'], [one['id'] for one in answer['changedSince']]), ([], [first['id']]))
        # Before Revert Anyway, b.txt changes too: it was not shown, so it is named, and nothing is put back.
        self.write('b.txt', 'another\n')
        again = self.engine.revert_changes({'runId': task_id, 'forced': [first['id']]})
        self.assertEqual((again['reverted'], [one['id'] for one in again['changedSince']]), ([], [second['id']]))
        self.assertEqual((self.read_file('a.txt'), self.read_file('b.txt')), (b'someone else\n', b'another\n'))
        # Both shown: both put back.
        both = self.engine.revert_changes({'runId': task_id, 'forced': [first['id'], second['id']]})
        self.assertEqual((sorted(both['reverted']), both['changedSince']), (sorted([first['id'], second['id']]), []))
        self.assertEqual((self.read_file('a.txt'), self.read_file('b.txt')), (b'one\n', b'bee\n'))
        # One change by its id, forced, with its file changed since.
        self.write('a.txt', 'one\n')
        task_id = self.run_calls([edit('a.txt', 'one', 'uno')])
        change, = self.engine.list_changes({'runId': task_id})['changes']
        self.write('a.txt', 'later\n')
        self.assertEqual(self.engine.revert_changes({'id': change['id'], 'forced': ['999']})['reverted'], [])
        self.assertEqual(self.engine.revert_changes({'id': change['id'], 'forced': [change['id']]})['reverted'],
                         [change['id']])
        self.assertEqual(self.read_file('a.txt'), b'one\n')
        with self.assertRaises(InvalidParamsError):
            self.engine.revert_changes({'id': change['id'], 'forced': 'all'})

    def test_a_file_or_a_whole_session_is_put_back_and_a_dry_run_only_says_what_would_be(self):
        self.write('a.txt', 'one\n')
        self.write('b.txt', 'bee\n')
        first = self.run_calls([edit('a.txt', 'one', 'two')], [edit('b.txt', 'bee', 'BEE')], [write('c.txt', 'new\n')])
        session_id = self.db.runs.get_run(first)['session_id']
        second = self.run_calls([edit('a.txt', 'two', 'three')], [write('c.txt', 'newer\n')], context_id=session_id)
        a, b, c, a2, c2 = self.engine.list_changes({'contextId': session_id})['changes']
        self.assertEqual({change['runId'] for change in (a2, c2)}, {second})
        # An older run's file that a later run changed has changed since, for that run: it is not lost unasked.
        self.assertEqual(self.engine.revert_changes({'runId': first, 'path': a['path']}),
                         {'reverted': [], 'changedSince': [{'id': a['id'], 'path': a['path']}], 'refused': []})
        self.assertEqual(self.read_file('a.txt'), b'three\n')
        # One file of the older run, and nothing else.
        self.assertEqual(self.engine.revert_changes({'runId': first, 'path': b['path'], 'dryRun': True})['reverted'],
                         [b['id']])
        self.assertEqual(self.read_file('b.txt'), b'BEE\n')
        self.assertEqual(self.engine.revert_changes({'runId': first, 'path': b['path']})['reverted'], [b['id']])
        self.assertEqual((self.read_file('a.txt'), self.read_file('b.txt')), (b'three\n', b'bee\n'))
        # The whole session, over both runs: a file both changed is not changed since here.
        looked = self.engine.revert_changes({'contextId': session_id, 'dryRun': True})
        self.assertEqual(looked, {'reverted': [c2['id'], a2['id'], c['id'], a['id']], 'changedSince': [], 'refused': []})
        self.write('c.txt', 'theirs\n')
        looked = self.engine.revert_changes({'contextId': session_id, 'dryRun': True})
        self.assertEqual((looked['reverted'], looked['changedSince']),
                         ([a2['id'], c['id'], a['id']], [{'id': c2['id'], 'path': c2['path']}]))
        self.assertFalse(any(change['reverted'] for change in self.engine.list_changes({'runId': second})['changes']))
        self.write('c.txt', 'newer\n')
        self.assertEqual(self.engine.revert_changes({'contextId': session_id})['reverted'],
                         [c2['id'], a2['id'], c['id'], a['id']])
        self.assertEqual((self.read_file('a.txt'), os.path.exists(os.path.join(self.work, 'c.txt'))), (b'one\n', False))
        for params in ({'id': a['id'], 'path': a['path']}, {'path': a['path']}, {'runId': first, 'contextId': session_id}):
            with self.assertRaises(InvalidParamsError):
                self.engine.revert_changes(params)

    def test_putting_back_checks_the_path_again(self):
        self.write('a.txt', 'one\n')
        task_id = self.run_calls([edit('a.txt', 'one', 'two')], [edit('a.txt', 'two', 'three')])
        _first, second = self.db.changes.changes(run_id=task_id)
        answer = self.db.changes.revert(run_id=task_id, own=(self.work,))
        self.assertEqual([one['reason'] for one in answer['refused']], [PROTECTED, PROTECTED])
        # A folder on the way made a link: refused, nothing written through it.
        os.rename(self.work, self.work + '-moved')
        os.symlink(self.elsewhere, self.work)
        try:
            answer = self.db.changes.revert(change_id=second['id'], force=True)
        finally:
            os.unlink(self.work)
            os.rename(self.work + '-moved', self.work)
        self.assertEqual(answer['refused'], [{'id': str(second['id']), 'path': second['path'], 'reason': MOVED}])
        self.assertEqual(os.listdir(self.elsewhere), [])
        self.assertEqual(self.read_file('a.txt'), b'three\n')

    def test_putting_back_one_change_puts_back_the_later_ones_of_its_file(self):
        self.write('a.txt', 'A\n')
        task_id = self.run_calls([edit('a.txt', 'A', 'B')], [edit('a.txt', 'B', 'C')])
        first, second = self.engine.list_changes({'runId': task_id})['changes']
        self.assertEqual([(one['changedSince'], one['canRevert']) for one in (first, second)], [(False, True)] * 2)
        self.assertEqual(self.engine.revert_changes({'id': first['id']}),
                         {'reverted': [second['id'], first['id']], 'changedSince': [], 'refused': []})
        self.assertEqual(self.read_file('a.txt'), b'A\n')
        self.assertEqual([one['reverted'] for one in self.engine.list_changes({'runId': task_id})['changes']],
                         [True, True])
        self.assertEqual(self.engine.revert_changes({'runId': task_id}),
                         {'reverted': [], 'changedSince': [], 'refused': []})
        self.assertEqual(self.read_file('a.txt'), b'A\n')

    def test_a_path_that_is_no_longer_a_file_fails_and_a_large_one_is_not_read(self):
        self.write('a.txt', 'one\n')
        task_id = self.run_calls([edit('a.txt', 'one', 'two')])
        change, = self.engine.list_changes({'runId': task_id})['changes']
        with patch.object(files, 'FILE_BYTES', 2):
            self.assertTrue(self.engine.list_changes({'runId': task_id})['changes'][0]['changedSince'])
        os.unlink(os.path.join(self.work, 'a.txt'))
        os.mkdir(os.path.join(self.work, 'a.txt'))
        answer = self.engine.revert_changes({'id': change['id'], 'force': True})
        self.assertEqual(answer['refused'], [{'id': change['id'], 'path': change['path'], 'reason': 'failed'}])

    def test_the_kept_content_goes_with_its_session(self):
        self.write('a.txt', 'one\n')
        task_id = self.run_calls([edit('a.txt', 'one', 'two')])
        change, = self.db.changes.changes(run_id=task_id)
        artifact = self.db.artifacts.get(change['before_artifact'])
        self.assertIsNotNone(artifact)
        session_id = self.db.runs.get_run(task_id)['session_id']
        self.engine.delete_session({'contextId': session_id})
        self.assertEqual(self.db.changes.changes(run_id=task_id), [])
        self.assertIsNone(self.db.artifacts.get(change['before_artifact']))
        self.assertFalse(os.path.exists(self.db.artifacts._path(change['before_artifact'])))
        self.assertEqual(self.read_file('a.txt'), b'two\n')

    def test_an_unknown_change_is_invalid(self):
        for change_id in ('x', '99999'):
            with self.subTest(id=change_id), self.assertRaises(InvalidParamsError):
                self.engine.revert_changes({'id': change_id})
        self.assertEqual(self.engine.list_changes({'contextId': 'none'}), {'changes': []})


class RevertAccessTests(WriteCase):
    """Over the socket alone: a command and a marked connection may list the changes; the person's terminal may put them back
    (`tureen revert`, step 17, WP-377), and a command an agent runs, or whatever else is marked, never."""

    def connect(self, marked, kind):
        folder = tempfile.mkdtemp(prefix='tc')
        self.addCleanup(shutil.rmtree, folder, True)
        path = os.path.join(folder, 's')
        inner = getattr(self.engine, 'inner', self.engine)
        server = Server(path, EngineService(inner, f'unix:{path}', '0.0-test'), marks=lambda _sock: marked).start()
        self.addCleanup(server.stop)
        checker = Checker()
        made = EngineClient(Connection.open(path, hello('test', '0', kind), tap=checker))
        self.addCleanup(made.close)
        return made, checker

    def test_a_marked_connection_may_list_and_may_not_revert_and_the_person_s_command_may(self):
        self.trusted()
        self.write('a.txt', 'one\n')
        task_id = self.run_script([[self.calling([edit('a.txt', 'one', 'two')])]], self.record())
        change, = self.engine.list_changes({'runId': task_id})['changes']
        for kind in ('command', 'window'):
            with self.subTest(kind=kind):
                client, checker = self.connect(True, kind)
                self.assertEqual(client.list_changes({'runId': task_id})['changes'], [change])
                for params in ({'id': change['id']}, {'runId': task_id, 'force': True}, {'runId': task_id, 'dryRun': True},
                               {'contextId': self.db.runs.get_run(task_id)['session_id'], 'path': change['path']}):
                    with self.assertRaises(ClientNotPermittedError) as raised:
                        client.revert_changes(params)
                    self.assertEqual(raised.exception.data, {'reason': 'marked'})
                checker.assertClean(self)
        self.assertEqual(self.read_file('a.txt'), b'two\n')
        client, checker = self.connect(False, 'command')
        self.assertEqual(client.revert_changes({'runId': task_id})['reverted'], [change['id']])
        checker.assertClean(self)
        self.assertEqual(self.read_file('a.txt'), b'one\n')


class McpRevertTests(McpCase):
    def test_an_mcp_client_has_no_call_on_the_changes(self):
        client = self.client()
        for method in ('changes/revert', 'changes/list'):
            with self.subTest(method=method):
                self.assertEqual(client.call(method, {'runId': 'x'})['error']['code'], -32601)
        listed = [tool['name'] for tool in client.result('tools/list')['tools']]
        self.assertFalse({'write', 'edit', 'export_diagram'} & set(listed))


class WhereTheyAreTests(OsCase):
    def test_a_run_in_a_folder_has_them_and_no_other_list_no_run_without_one_and_no_chat(self):
        for params in ({}, {'preset': presets.CONDUCTOR}):
            listed = [tool['name'] for tool in self.engine.list_tools(params)['tools']]
            self.assertFalse({'write', 'edit', 'export_diagram'} & set(listed), params)
        listed = [tool['name'] for tool in self.engine.list_tools({'preset': presets.AGENT})['tools']]
        self.assertLessEqual({'write', 'edit', 'export_diagram'}, set(listed))
        agent = AgentKind(self.runtime.context)
        self.assertLessEqual({'write', 'edit', 'export_diagram'}, set(agent.tool_set({'folder': self.work, 'tools': ['write', 'edit', 'export_diagram']})
                                                    .names()))
        self.assertFalse({'write', 'edit', 'export_diagram'} & set(agent.tool_set({'preset': presets.AGENT}).every()))
        self.assertEqual(agent.refuse({'tools': ['edit']}, {}), agent._unfoldered({}))
        self.assertEqual(ChatKind(self.runtime.context).refuse({'toolNames': ['write']}, {}),
                         'There is no tool named write.')


engine_modes.over_socket(globals(), WriteCase, {})


class ReasonsTests(unittest.TestCase):
    def test_the_calls_reasons_are_the_stores(self):
        from src import file_changes
        from src.engine import own
        self.assertEqual(own.CHANGE_REASONS, file_changes.REASONS)


if __name__ == '__main__':
    unittest.main()


class DiffCountTests(unittest.TestCase):
    def test_a_removed_sql_comment_and_an_added_yaml_marker_are_counted_and_only_the_headings_are_left_out(self):
        before = b'SELECT 1;\n-- a comment\nkey: one\n'
        after = b'SELECT 1;\n---\nkey: one\n++ plus\n'
        said: list = []
        change = os_write._changed(before, after, 'x.sql', 0, said, True, False)
        self.assertEqual(change.diff[:2], ['--- a/x.sql', '+++ b/x.sql'])
        self.assertIn('--- a comment', change.diff)
        self.assertIn('+---', change.diff)
        self.assertEqual((change.added, change.removed), (2, 1))
        self.assertNotIn(os_write.ONLY_DELETES, change.warnings)
        # A deletion of a line that begins with dashes alone is one that only deletes.
        only = os_write._changed(b'a\n-- gone\nb\n', b'a\nb\n', 'x.sql', 0, [], True, False)
        self.assertEqual((only.added, only.removed), (0, 1))
        self.assertIn(os_write.ONLY_DELETES, only.warnings)
        self.assertEqual(os_write.diff_counts(['--- a/x', '+++ b/x', '@@ -1 +1 @@', '----', '+++++']), (1, 1))
