"""What a run's changes come to, a file at a time (`changes/diff`, step 17, WP-376), and what else changed in its
repository. Headless, in process and over the socket.

The file tools' changes are made by a scripted run in a folder of the test's (`test_os_write`): five edits of one file
are one diff, from what it held before the first to what the last wrote, whatever it holds now; a file put back is not
listed and counts nowhere; a change of a version before this keeps no text of its own, and has the file's while that is
what it wrote; each reason a file is not compared, a comparison that takes too long stopped on its own thread; the bound
of an answer, and one file asked by its path; a session's over two runs; who may call it; the notice of a revert to
another connection, and none where nothing was put back; the kept artifacts gone with the session. A parent and its
sub-agent changing one file are both named (`test_agent_subagents`' scripted hosts).

The repository is one the test made (`test_uncommitted`, pinned as `test_os_git` pins it); commands are `/bin/sh` on
this computer in the test's own folder, through the shell tool."""
import os
import threading
import time
import unittest
from unittest.mock import patch

import engine_modes
import test_os_write
from src import file_changes, line_diff
from src.agent import subagents
from src.agent.request import send_params
from src.directory import SIGNALS, Directory
from src.engine import changes, own
from src.engine import records as rec
from src.engine.errors import InvalidParamsError
from src.settings_registry import SECRET_PATTERNS
from src.tools import files, os_write
from src.tools import git as git_tool
from engine_kind import WAIT, until
from test_agent_loop import TARGET
from test_agent_subagents import FolderCase, answering, file_call, spawn, wait
from test_chat_run import call, done, piece
from test_new_agent import CONTAINED
from test_os_write import WriteCase, edit, write
from test_uncommitted import UncommittedCase

WORDS = 'by a command, by git or by something else'


class DiffCase(WriteCase):
    def setUp(self):
        super().setUp()
        self.trusted()

    def path(self, name):
        return os.path.join(self.work, name)

    def run_calls(self, *replies, context_id=None):
        """One run whose replies are `replies`, each a list of calls; its id."""
        return self.run_script([[self.calling(list(calls)) for calls in replies]], self.record(),
                               **({'context_id': context_id} if context_id else {}))

    def session_of(self, run_id):
        return self.db.runs.get_run(run_id)['session_id']

    def diff(self, run_id, **more):
        return self.engine.diff_changes({'runId': run_id, **more})

    def only(self, run_id, **more):
        entry, = self.diff(run_id, **more)['files']
        return entry


class DiffTests(DiffCase):
    def test_edits_of_one_file_are_one_diff_and_each_file_has_its_own_in_order(self):
        self.write('b.txt', 'one\ntwo\nthree\n')
        run_id = self.run_calls([edit('b.txt', 'one', 'ONE')], [write('a.txt', 'made\n')],
                                [edit('b.txt', 'three', 'THREE\nfour')])
        self.engine.update_session({'contextId': self.session_of(run_id), 'title': 'Tidy the notes'})
        listed = self.engine.list_changes({'runId': run_id})['changes']
        b, a = self.path('b.txt'), self.path('a.txt')
        self.assertEqual(self.diff(run_id), {
            'files': [
                {'path': b, 'state': 'changed', 'agents': ['Tidy the notes'],
                 'changes': {'calls': 2, 'ids': [listed[0]['id'], listed[2]['id']]}, 'changedSince': False,
                 'added': 3, 'removed': 2,
                 'diff': f'--- {b}\n+++ {b}\n@@ -1,3 +1,4 @@\n-one\n+ONE\n two\n-three\n+THREE\n+four'},
                {'path': a, 'state': 'made', 'agents': ['Tidy the notes'],
                 'changes': {'calls': 1, 'ids': [listed[1]['id']]}, 'changedSince': False, 'added': 1, 'removed': 0,
                 'diff': f'--- {a}\n+++ {a}\n@@ -0,0 +1 @@\n+made'}],
            'totals': {'files': 2, 'added': 4, 'removed': 2}, 'reverted': 0})
        self.assertEqual(self.diff(run_id, path=a)['files'], self.diff(run_id)['files'][1:])
        self.assertEqual(self.diff(run_id, path=self.path('none'))['files'], [])
        self.assertEqual(self.diff('none')['totals'], {'files': 0, 'added': 0, 'removed': 0})
        for params in ({}, {'runId': run_id, 'contextId': 'x'}, {'runId': run_id, 'path': 'a.txt'}):
            with self.assertRaises(InvalidParamsError):
                self.engine.diff_changes(params)

    def test_a_file_made_and_put_back_is_not_listed(self):
        self.write('kept.txt', 'one\n')
        run_id = self.run_calls([write('made.txt', 'made\n')], [edit('kept.txt', 'one', 'two')])
        made = self.engine.list_changes({'runId': run_id})['changes'][0]
        self.engine.revert_changes({'id': made['id']})
        answer = self.diff(run_id)
        self.assertEqual([entry['path'] for entry in answer['files']], [self.path('kept.txt')])
        self.assertEqual((answer['totals'], answer['reverted']), ({'files': 1, 'added': 1, 'removed': 1}, 1))

    def test_a_file_changed_since_shows_what_the_run_left_and_says_it_is_no_longer_so(self):
        self.write('a.txt', 'one\n')
        run_id = self.run_calls([edit('a.txt', 'one', 'two')])
        self.write('a.txt', 'someone else\n')
        entry = self.only(run_id)
        self.assertIs(entry['changedSince'], True)
        self.assertNotIn('gone', entry)
        self.assertTrue(entry['diff'].endswith('-one\n+two'), entry['diff'])
        os.unlink(self.path('a.txt'))
        entry = self.only(run_id)
        self.assertEqual((entry['changedSince'], entry['gone'], entry['added']), (True, True, 1))

    def test_a_change_of_a_version_before_has_the_file_s_text_while_it_is_what_was_written(self):
        self.write('a.txt', 'one\n')
        run_id = self.run_calls([edit('a.txt', 'one', 'two')])
        whole = self.only(run_id)
        with self.db._get_conn() as conn:
            conn.execute('UPDATE file_changes SET after_artifact=NULL')
            conn.commit()
        self.assertEqual(self.only(run_id), whole)
        self.write('a.txt', 'someone else\n')
        entry = self.only(run_id)
        self.assertEqual((entry['notCompared'], entry['lost'], entry['changedSince']), ('lost', True, True))
        self.assertFalse({'diff', 'added', 'removed'} & set(entry))

    def test_what_is_not_text_or_too_large_says_so(self):
        self.write('nul.txt', b'a\0b\n')
        self.write('latin.txt', b'caf\xe9\n')
        self.write('big.txt', 'x' * 64 + '\n')
        run_id = self.run_calls([write('nul.txt', 'text\n')], [write('latin.txt', 'text\n')], [write('big.txt', 'y\n')])
        with patch.object(changes, 'COMPARED_BYTES', 64):
            answer = self.diff(run_id)
        self.assertEqual([entry['notCompared'] for entry in answer['files']], ['binary', 'binary', 'large'])
        self.assertEqual(answer['totals'], {'files': 3, 'added': 0, 'removed': 0})
        self.assertFalse([entry for entry in answer['files'] if 'diff' in entry])

    def test_a_comparison_that_takes_too_long_is_stopped_and_leaves_nothing_working(self):
        # Each line there a hundred times, just under the share `difflib` leaves out, in two orders: its worst.
        self.write('a.txt', ''.join(f'{number * number % 251 % 120}\n' for number in range(12_000)))
        with patch.object(os_write, 'DIFF_MOST_LINES', 1000):  # the call's own card compares without a bound of time
            run_id = self.run_calls([write('a.txt', ''.join(f'{number * 7 % 120}\n' for number in range(12_000)))])
        before = threading.active_count()
        with patch.object(changes, 'COMPARE_SECONDS', 0.2):
            began = time.monotonic()
            entry = self.only(run_id)
        self.assertLess(time.monotonic() - began, 5)
        self.assertEqual(entry['notCompared'], 'slow')
        self.assertLessEqual(threading.active_count(), before)

    def test_one_search_among_repeated_lines_is_stopped_within_it(self):
        old, new = ['a', 'b'] * 95, ['b', 'a'] * 95  # under the 200 lines past which `difflib` leaves repeats out
        matcher = line_diff._Matcher(old, new, time.monotonic() + 60)
        matcher.b2j._until = 0  # past, after the look before the search
        with self.assertRaises(line_diff.Late):
            matcher.find_longest_match(0, len(old), 0, len(new))
        self.assertEqual(line_diff.unified(old, new, 'x', 'x', time.monotonic() + 60),
                         line_diff.unified(old, new, 'x', 'x'))

    def test_a_full_answer_leaves_the_rest_to_be_asked_by_path(self):
        run_id = self.run_calls([write('a.txt', 'a' * 300 + '\n')], [write('b.txt', 'b' * 300 + '\n')])
        whole = self.diff(run_id)
        with patch.object(changes, 'ANSWER_BYTES', len(whole['files'][0]['diff']) + 10):
            answer = self.diff(run_id)
            first, second = answer['files']
            self.assertEqual(first, whole['files'][0])
            self.assertEqual((second['notCompared'], second['added'], 'diff' in second), ('answer', 1, False))
            self.assertEqual(answer['totals'], whole['totals'])
            self.assertEqual(self.only(run_id, path=self.path('b.txt')), whole['files'][1])
        with patch.object(changes, 'ANSWER_SECONDS', -1.0):
            self.assertEqual([entry.get('notCompared') for entry in self.diff(run_id)['files']], ['answer'] * 2)

    def test_a_session_s_changes_over_two_runs_are_one_diff_a_file(self):
        self.write('a.txt', 'one\n')
        first = self.run_calls([edit('a.txt', 'one', 'two')])
        session_id = self.session_of(first)
        second = self.run_calls([edit('a.txt', 'two', 'three')], [write('b.txt', 'b\n')], context_id=session_id)
        self.assertEqual(self.session_of(second), session_id)
        answer = self.engine.diff_changes({'contextId': session_id})
        a, b = answer['files']
        self.assertEqual((a['changes']['calls'], a['added'], a['removed'], b['state']), (2, 1, 1, 'made'))
        self.assertTrue(a['diff'].endswith('-one\n+three'), a['diff'])
        self.assertEqual(self.diff(second)['totals'], {'files': 2, 'added': 2, 'removed': 1})

    def test_a_file_that_may_hold_secrets_shows_its_name_and_no_line_to_anyone(self):
        self.write('.env', 'KEY=old\n')
        self.write('plans.txt', 'old\n')
        run_id = self.run_calls([edit('plans.txt', 'old', 'new')])
        self.assertIn('diff', self.only(run_id))
        self.engine.set_setting({'key': SECRET_PATTERNS, 'value': ['plans.*']})  # a pattern of the person's, added since
        entry = self.only(run_id)
        self.assertEqual((entry['notCompared'], entry['added'], entry['removed'], 'diff' in entry),
                         ('guarded', 1, 1, False))
        with self.db._get_conn() as conn:  # a path whose own name says nothing, whose card held it back
            conn.execute('UPDATE file_changes SET guarded=1')
            conn.commit()
        self.engine.clear_setting({'key': SECRET_PATTERNS})
        self.assertEqual(self.only(run_id)['notCompared'], 'guarded')

    def test_the_kept_text_goes_with_the_session(self):
        run_id = self.run_calls([write('a.txt', 'one\n')], [edit('a.txt', 'one', 'two')])
        kept = [row['after_artifact'] for row in self.db.changes.changes(run_id=run_id)]
        self.assertEqual([self.db.artifacts.read_piece(each)[1] for each in kept], [b'one\n', b'two\n'])
        self.engine.delete_session({'contextId': self.session_of(run_id)})
        self.assertEqual([self.db.artifacts.get(each) for each in kept], [None, None])
        self.assertFalse([each for each in kept if os.path.exists(self.db.artifacts._path(each))])

    def test_a_write_that_fails_leaves_neither_text_kept(self):
        self.write('a.txt', 'one\n')
        with patch.object(files, 'replace', side_effect=OSError(28, 'No space left on device')):
            settled = self.ran(write('a.txt', 'two\n'))
        self.assertNotEqual(settled[0].ending, 'ok')
        self.assertEqual(self.all_changes(), [])
        with self.db._get_conn() as conn:
            self.assertEqual(conn.execute('SELECT count(*) FROM artifacts WHERE media_type=?',
                                          (file_changes.BEFORE_MEDIA,)).fetchone()[0], 0)


class NoticeTests(DiffCase):
    def test_a_revert_is_told_with_its_files_and_one_that_changes_nothing_is_not(self):
        self.write('a.txt', 'one\n')
        run_id = self.run_calls([edit('a.txt', 'one', 'two')], [edit('a.txt', 'two', 'three')], [write('b.txt', 'b\n')])
        change = self.engine.list_changes({'runId': run_id})['changes'][2]
        told = engine_modes.heard(self.engine, WAIT)

        def reverts():
            return [notice['params'] for notice in told if notice['method'] == own.CHANGES_REVERTED]
        session_id = self.session_of(run_id)
        self.engine.revert_changes({'id': change['id']})
        self.engine.revert_changes({'id': change['id']})  # put back already
        self.engine.revert_changes({'runId': run_id})
        self.engine.revert_changes({'runId': 'none'})
        until(lambda: len(reverts()) >= 2, WAIT)
        self.assertEqual(reverts(), [
            {'contextId': session_id, 'runId': run_id, 'paths': [self.path('b.txt')]},
            {'contextId': session_id, 'runId': run_id, 'paths': [self.path('a.txt')]}])


class WindowNoticeTests(unittest.TestCase):
    def test_a_view_is_told_of_a_revert_and_no_job_is(self):
        directory = Directory.__new__(Directory)  # its notices alone: no engine, nothing read
        directory._listeners = {signal: [] for signal in SIGNALS}
        told = []
        directory.connect('jobs', lambda *args: told.append(('jobs', args)))
        directory.connect('changes', lambda *args: told.append(('changes', args)))
        params = {'contextId': 's', 'runId': 'r', 'paths': ['/a']}
        directory._notice({'method': own.CHANGES_REVERTED, 'params': params})
        self.assertEqual(told, [('changes', (params,))])


class AccessTests(DiffCase):
    """Over the socket alone: whoever may list may compare, and each is told of a revert."""
    connect = test_os_write.RevertAccessTests.connect

    def test_a_command_and_a_marked_connection_may_compare_and_are_told_of_a_revert(self):
        self.write('.env', 'KEY=old\n')
        self.write('a.txt', 'one\n')
        run_id = self.run_calls([edit('a.txt', 'one', 'two')])
        self.db.folders.update(self.db.folders.folders()[0]['id'], {'trust': 'trusted'})
        whole = self.diff(run_id)
        with self.db._get_conn() as conn:
            conn.execute('UPDATE file_changes SET guarded=1')
            conn.commit()
        told = []
        for marked, kind in ((False, 'command'), (True, 'command'), (True, 'window')):
            with self.subTest(marked=marked, kind=kind):
                client, checker = self.connect(marked, kind)
                entry, = client.diff_changes({'runId': run_id})['files']
                self.assertEqual((entry['path'], entry['notCompared']), (whole['files'][0]['path'], 'guarded'))
                self.assertNotIn('diff', entry)
                heard: list = []
                client.listen_changes(heard.append)
                told.append(heard)
                checker.assertClean(self)
        self.engine.revert_changes({'runId': run_id})
        for heard in told:
            until(lambda: any(notice['method'] == own.CHANGES_REVERTED for notice in heard), WAIT)


class AgentsTests(FolderCase):
    def test_five_edits_of_one_file_by_a_parent_and_its_sub_agent_are_one_diff_that_names_both(self):
        self.put('notes.txt', 'one\ntwo\nthree\n')

        def change(old, new):
            return file_call('edit', 'notes.txt', old_text=old, new_text=new)
        self.child('Task A.', answering(piece(calls=[file_call('read', 'notes.txt')]), done()),
                   answering(piece(calls=[change('ONE', 'UNO'), change('two', 'TWO')]), done()),
                   answering(piece('A wrote.'), done()))
        task = self.go([piece(calls=[change('one', 'ONE')]), done()],
                       [piece(calls=[spawn('Task A.', name='Reviewer')]), done()],
                       [piece(calls=[wait('Reviewer', seconds=30)]), done()],
                       [piece(calls=[file_call('read', 'notes.txt')]), done()],
                       [piece(calls=[change('three', 'THREE'), change('TWO', 'DOS')]), done()],
                       [piece('Done.'), done()], tools=['read', 'write', 'edit', *subagents.NAMES])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.engine.update_session({'contextId': task['contextId'], 'title': 'Notes'})
        answer = self.engine.diff_changes({'runId': task['id']})
        entry, = answer['files']
        self.assertEqual((entry['changes']['calls'], entry['agents']), (5, ['Notes', 'Reviewer']))
        self.assertEqual((entry['added'], entry['removed']), (3, 3))
        self.assertTrue(entry['diff'].endswith('-one\n-two\n-three\n+UNO\n+DOS\n+THREE'), entry['diff'])
        self.assertEqual(answer['totals'], {'files': 1, 'added': 3, 'removed': 3})
        self.assertNotIn('outside', answer)


class OutsideTests(UncommittedCase):
    def ran(self, *calls, tools=None):
        """A run that makes `calls`, one a reply, commands started as `faked` starts them."""
        self.mode(CONTAINED)
        with self.faked():
            task = self.new_agent(*([piece(calls=[each]), done()] for each in calls), [piece('Done.'), done()],
                                  **({'tools': tools} if tools is not None else {}))
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.results(task['id']))
        return task

    def outside(self, task):
        return self.engine.diff_changes({'runId': task['id']}).get('outside')

    def test_a_file_a_command_wrote_is_named_and_one_the_run_s_own_write_wrote_last_is_not(self):
        self.repository()
        self.write('mine.txt', 'mine\n')  # there before the run, and not its
        self.write('later.txt', 'before\n')
        task = self.ran(call('shell', command='echo made > made.txt; echo longer >> later.txt; echo x > both.txt'),
                        call('write', path='own.txt', content='own\n'),
                        call('write', path='both.txt', content='the run\n'))
        self.assertEqual(self.outside(task), {
            'paths': [os.path.join(self.work, name) for name in ('later.txt', 'made.txt')], 'more': 0, 'words': WORDS})
        self.assertEqual(self.engine.diff_changes({'contextId': task['contextId']})['outside'], self.outside(task))
        self.assertNotIn('outside', self.engine.diff_changes({'runId': task['id'],
                                                              'path': os.path.join(self.work, 'own.txt')}))
        # What a person writes after the run is not its.
        self.write('after.txt', 'after\n')
        self.assertEqual(len(self.outside(task)['paths']), 2)
        self.engine.delete_session({'contextId': task['contextId']})
        with self.db._get_conn() as conn:
            self.assertEqual([conn.execute(f'SELECT count(*) FROM {table}').fetchone()[0]
                              for table in ('run_repositories', 'outside_changes')], [0, 0])

    def test_a_file_the_run_wrote_and_a_command_changed_after_is_named(self):
        self.repository()
        task = self.ran(call('write', path='own.txt', content='own\n'), call('shell', command='echo more >> own.txt'))
        self.assertEqual(self.outside(task)['paths'], [os.path.join(self.work, 'own.txt')])

    def test_a_file_another_session_wrote_meanwhile_is_listed_and_whose_it_is_kept(self):
        self.repository()
        other: dict = {}

        def meanwhile(kwargs):  # the first run has made its command; the other session's run works from start to end
            self.script[0:0] = [answering(piece(calls=[call('write', path='theirs.txt', content='theirs\n')]), done()),
                                answering(piece('Done.'), done())]
            sent = self.sent(send_params('Write yours.', TARGET, tools=['write'], folder=self.work))
            other.update(self.reach(sent['id'], *rec.TERMINAL, *rec.WAITING))
            return answering(piece('Done.'), done())(kwargs)
        self.mode(CONTAINED)
        self.script += [answering(piece(calls=[call('shell', command='echo made > made.txt')]), done()), meanwhile]
        with self.faked():
            task = self.sent(send_params('Run it.', TARGET, folder=self.work))
            task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual([each['status']['state'] for each in (task, other)], [rec.COMPLETED] * 2)
        found = self.outside(task)
        made, theirs = (os.path.join(self.work, name) for name in ('made.txt', 'theirs.txt'))
        self.assertEqual(found['paths'], [made, theirs])
        # Which session and run wrote the one; of the other nothing is known.
        self.assertEqual(found['changedBy'], [{'path': theirs, 'contextId': other['contextId'], 'runId': other['id']}])
        self.assertEqual(self.engine.diff_changes({'contextId': task['contextId']})['outside'], found)
        self.engine.delete_session({'contextId': other['contextId']})
        self.assertNotIn('changedBy', self.outside(task))
        self.assertEqual(self.outside(task)['paths'], [made, theirs])

    def test_past_the_most_kept_the_rest_are_counted(self):
        self.repository()
        with patch.object(file_changes, 'OUTSIDE_MOST', 2):
            task = self.ran(call('shell', command='for n in 1 2 3 4 5; do echo $n > f$n; done'))
        found = self.outside(task)
        self.assertEqual(([os.path.basename(path) for path in found['paths']], found['more']), (['f1', 'f2'], 3))

    def test_a_run_with_none_of_the_tools_takes_no_state(self):
        self.repository()
        with patch.object(git_tool.Git, '_differing', autospec=True, return_value={}) as asked:
            task = self.ran(call('write', path='own.txt', content='own\n'), tools=['read', 'write', 'edit'])
            self.assertEqual(asked.call_count, 0)
            self.assertIsNone(self.outside(task))
            self.ran(call('read', path='notes.txt'), tools=['read', 'git'])
            self.assertEqual(asked.call_count, 2)  # before its first request, and as its stretch ended

    def test_a_run_that_waited_for_an_answer_is_followed_over_its_stretches(self):
        self.repository()
        self.db.folders.update(self.folder_id, {'trust': 'ask'})
        self.mode(CONTAINED)
        real, asked = git_tool.Git._differing, []

        def counted(*args):
            asked.append(args)
            return real(*args)
        with self.faked(), patch.object(git_tool.Git, '_differing', counted):
            task = self.new_agent([piece(calls=[call('shell', command='echo made > made.txt')]), done()],
                                  [piece(calls=[call('write', path='own.txt', content='own\n')]), done()],
                                  [piece('Done.'), done()])
            waited = 0
            while task['status']['state'] in rec.WAITING and waited < 5:
                waited += 1
                task = self.respond(task['id'], 'allow_once')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertGreater(waited, 0)
        self.assertEqual(len(asked), waited + 2)  # before the first request, and as each stretch ended
        self.assertEqual(self.outside(task)['paths'], [os.path.join(self.work, 'made.txt')])

    def test_a_repository_too_slow_is_said_so_once_and_not_asked_again(self):
        self.repository()
        asked = []

        def slow(_tool, _folders, _seconds, cancel):
            asked.append(cancel)
            cancel.event.wait(5)
            return {}
        with patch.object(git_tool.Git, '_differing', side_effect=slow, autospec=True), \
                patch.object(git_tool, 'DIFFERING_SECONDS', 0.1):
            task = self.ran(call('shell', command='echo made > made.txt'))
        self.assertEqual((self.outside(task), len(asked)), ({'unread': True}, 1))

    def test_without_a_repository_a_run_that_made_a_command_says_it_was_not_followed(self):
        self.assertEqual(self.outside(self.ran(call('shell', command='echo made > made.txt'))), {'followed': False})
        self.assertIsNone(self.outside(self.ran(call('read', path='notes.txt'))))


engine_modes.over_socket(globals(), DiffCase, {})


if __name__ == '__main__':
    unittest.main()
