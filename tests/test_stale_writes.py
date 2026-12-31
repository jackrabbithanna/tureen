"""`write` and `export_diagram` refuse a file that is not what the agent last saw of it (step 23, WP-440). Headless.

Most go through the executor of a real engine with a scripted agent run (`test_os_write.WriteCase`), on real files in a
folder the test made, granted `trusted`: what each result keeps of the file it saw (`types.SAW`), of the whole file whatever
part was read, for a PDF, a picture, a file too large and one that is not there; each row of the comparison, by a change of
another session's tools, by a command, by hand and by a checkout in a repository the test made; a file that changes while it
is read; a look kept over a restart and over the runs of a session; each agent by its own looks. Then the words and the
facts of a refusal, and with the agent's own loop and a scripted model that another session's title reaches no model."""
import hashlib
import json
import os
import subprocess
import threading
import unittest
import uuid
from unittest.mock import patch

from pdf_kit import pdf
from src.agent import owner as owners
from src.agent.request import send_params
from src.engine import events as ev
from src.engine import records as rec
from src.tools import files, os_write
from src.tools import os as os_tools
from src.tools.types import SAW, STALE
from test_agent_loop import TARGET
from test_chat_run import call as chat_call
from test_chat_run import done, piece
from test_new_agent import CONTAINED, NewAgentCase
from test_os_git import GIT, NO_GIT, PROJECT
from test_os_read import PNG
from test_os_write import Agent, WriteCase, edit, read_call, write
from test_tool_executor import call, ours

GIT_SECONDS = 20


def sha(content):
    return hashlib.sha256(content.encode('utf-8') if isinstance(content, str) else content).hexdigest()


def doing(act):
    """An action of a run's script that does `act` and goes on."""
    def action(_context):
        act()
    return action


class StaleCase(WriteCase):
    def setUp(self):
        super().setUp()
        self.trusted()
        self.write('notes.txt', 'one\ntwo\n')

    def path(self, name):
        return os.path.join(self.work, name)

    def by_turns(self, *steps, context_id=None):
        """One run of one agent: each step a call, made as a reply of its own, or something to do between them. Its id."""
        return self.run_script([[self.calling([step]) if not callable(step) else doing(step) for step in steps]],
                               self.record(), context_id=context_id)

    def ended(self, task_id):
        """Each call's (ending, words, facts), in order."""
        return [(found['ending'], content, found.get('facts') or {}) for _id, content, found in self.results(task_id)]

    def last(self, *steps, **given):
        """How the last call of such a run ended."""
        return self.ended(self.by_turns(*steps, **given))[-1]

    def refused(self, ended, name, why, **more):
        """That a call was refused in the words of `why`, with the facts for a person's view of it."""
        ending, words, facts = ended
        self.assertEqual((ending, words), ('error', os_write.STALE_WORDS[why].format(path=self.path(name))))
        self.assertEqual(facts, {STALE: {'path': self.path(name), 'why': why, **more}})


class LookTests(StaleCase):
    def saw(self, *steps):
        ended = self.last(*steps)
        self.assertIn(SAW, ended[2], ended)
        return ended[2][SAW]

    def test_each_file_call_keeps_the_real_path_and_the_hash_of_the_whole_file(self):
        self.write('long.txt', ''.join(f'line {number}\n' for number in range(9000)))
        os.symlink(self.path('notes.txt'), self.path('link.txt'))
        notes = {'path': self.path('notes.txt'), 'holds': sha('one\ntwo\n')}
        for asked in (read_call('notes.txt'), read_call('link.txt'),
                      call('read', {'path': 'notes.txt', 'offset': 2, 'limit': 1})):
            self.assertEqual(self.saw(asked), notes)
        part = call('read', {'path': 'long.txt', 'offset': 5, 'limit': 2})
        self.assertEqual(self.saw(part)['holds'], sha(self.read_file('long.txt')))
        self.assertEqual(self.saw(edit('notes.txt', 'two', 'TWO')), {**notes, 'holds': sha('one\nTWO\n')})
        self.assertEqual(self.saw(write('new.txt', 'made\n')), {'path': self.path('new.txt'), 'holds': sha('made\n')})
        with patch.object(self.db.changes, 'add', side_effect=AssertionError('kept')):
            self.assertEqual(self.saw(write('new.txt', 'made\n'))['holds'], sha('made\n'))  # it held this already
        self.assertEqual(self.saw(call('read', {'path': 'none.txt'})), {'path': self.path('none.txt'), 'holds': files.NONE})

    def test_a_pdf_a_picture_and_a_described_file_are_hashed_as_the_bytes_read(self):
        for name, data in (('a.pdf', pdf('First page.', 'Second page.')), ('a.png', PNG), ('a.zip', b'PK\x03\x04' + b'x' * 99)):
            with self.subTest(name=name):
                self.write(name, data)
                self.assertEqual(self.saw(read_call(name)), {'path': self.path(name), 'holds': sha(data)})

    def test_a_large_file_keeps_the_mark_and_only_the_part_given_is_read(self):
        self.write('large.txt', 'one\ntwo\n')
        os.truncate(self.path('large.txt'), files.FILE_BYTES + 1)  # sparse: nothing of it is on the disk
        real, passed = files.Passing.readinto, []

        def counted(passing, buffer):
            passed.append(real(passing, buffer))
            return passed[-1]
        with patch.object(files.Passing, 'readinto', counted), \
                patch.object(os_tools, '_binary', return_value=None):  # its first bytes hold a NUL
            found = self.saw(call('read', {'path': 'large.txt', 'limit': 1}))
        self.assertEqual(found['holds'], files.LARGE)
        self.assertLessEqual(sum(passed), 64 * 1024)
        # Still too large: as `write` says of any such file. Then small enough: it is not what was seen.
        ending, words, facts = self.last(read_call('large.txt'), write('large.txt', 'new\n'))
        self.assertEqual((ending, facts), ('error', {}))
        self.assertIn('larger than the 16 MiB write changes', words)
        self.refused(self.last(read_call('large.txt'), lambda: os.truncate(self.path('large.txt'), 4),
                               write('large.txt', 'new\n')), 'large.txt', os_write.CHANGED)

    def test_a_call_that_failed_and_a_name_the_log_cannot_hold_keep_nothing(self):
        for asked in (call('read', {'path': 'notes.txt', 'offset': 99}), call('read', {'path': '.'}),
                      edit('notes.txt', 'three', 'four')):
            ending, _words, facts = self.last(asked)
            self.assertEqual((ending, facts), ('error', {}))
        name = os.fsdecode(b'caf\xe9.txt')
        self.write(name, 'one\n')
        tool = self.runtime.context.tools.get('read')
        found = tool.run({'path': self.path(name)}, os_tools.ToolContext(folders=os_tools.paths.Folders(self.work)), None)
        self.assertEqual((found.error, found.facts), (None, None))


class CompareTests(StaleCase):
    def test_two_sessions_of_one_agent_each_the_second_refused_until_it_reads_again(self):
        other = []

        def theirs():
            other.append(self.by_turns(read_call('notes.txt'), write('notes.txt', 'theirs\n')))
        mine = self.by_turns(read_call('notes.txt'), theirs, write('notes.txt', 'mine\n'), read_call('notes.txt'),
                             write('notes.txt', 'theirs\nmine\n'))
        self.assertEqual([ending for ending, _words, _facts in self.ended(other[0])], ['ok', 'ok'])
        _read, stale, again, wrote = self.ended(mine)
        self.refused(stale, 'notes.txt', os_write.SESSION, runId=other[0],
                     contextId=self.db.runs.get_run(other[0])['session_id'])
        self.assertIn('theirs', again[1])
        self.assertEqual(wrote[0], 'ok', wrote[1])
        self.assertEqual(self.read_file('notes.txt'), b'theirs\nmine\n')
        # The refusal kept no change.
        self.assertEqual([row['run_id'] for row in self.all_changes()], [other[0], mine])

    def test_a_change_by_hand_anywhere_in_a_file_read_in_part_is_refused_and_nothing_is_written(self):
        self.write('long.txt', ''.join(f'line {number}\n' for number in range(200)))
        changed = self.read_file('long.txt').replace(b'line 150\n', b'line CL\n')
        self.refused(self.last(call('read', {'path': 'long.txt', 'limit': 5}), lambda: self.write('long.txt', changed),
                               write('long.txt', 'short\n')), 'long.txt', os_write.CHANGED)
        self.assertEqual(self.read_file('long.txt'), changed)
        self.assertEqual((self.all_changes(), sorted(os.listdir(self.work))), ([], ['long.txt', 'notes.txt']))

    def test_a_file_changed_and_changed_back_is_written(self):
        def there_and_back():
            self.write('notes.txt', 'other\n')
            self.write('notes.txt', 'one\ntwo\n')
        self.assertEqual(self.last(read_call('notes.txt'), there_and_back, write('notes.txt', 'new\n'))[0], 'ok')
        self.assertEqual(self.read_file('notes.txt'), b'new\n')

    def test_a_file_deleted_since_is_refused_then_read_as_gone_then_made_again_its_folder_too(self):
        for name in ('notes.txt', 'sub/deep.txt'):
            with self.subTest(name=name):
                self.write(name, 'one\n')

                def delete(name=name):
                    os.unlink(self.path(name))
                    if os.path.dirname(name):
                        os.rmdir(self.path(os.path.dirname(name)))
                there = []
                found = self.ended(self.by_turns(
                    read_call(name), delete, write(name, 'mine\n'),
                    lambda name=name: there.append(os.path.exists(os.path.dirname(self.path(name)))),
                    read_call(name), write(name, 'again\n')))
                self.refused(found[1], name, os_write.DELETED)
                self.assertEqual(there, [name == 'notes.txt'])  # the refusal made no folder
                self.assertEqual((found[2][0], found[2][2][SAW]['holds']), ('error', files.NONE))
                self.assertEqual(found[3][0], 'ok', found[3][1])
                self.assertEqual(self.read_file(name), b'again\n')

    def test_a_file_made_where_none_was_found_is_refused_and_who_made_it_kept(self):
        self.refused(self.last(read_call('new.txt'), lambda: self.write('new.txt', 'by hand\n'),
                               write('new.txt', 'mine\n')), 'new.txt', os_write.MADE)
        self.assertEqual(self.read_file('new.txt'), b'by hand\n')
        other = []
        found = self.last(read_call('more.txt'), lambda: other.append(self.by_turns(write('more.txt', 'theirs\n'))),
                          write('more.txt', 'mine\n'))
        self.refused(found, 'more.txt', os_write.MADE, runId=other[0],
                     contextId=self.db.runs.get_run(other[0])['session_id'])

    def test_a_file_nobody_looked_for_is_made_and_one_never_looked_at_replaced(self):
        found = self.ended(self.by_turns(write('new.txt', 'made\n'), lambda: self.write('there.txt', 'by hand\n'),
                                         write('there.txt', 'mine\n')))
        self.assertEqual([ending for ending, _words, _facts in found], ['ok', 'ok'])
        self.assertEqual((self.read_file('new.txt'), self.read_file('there.txt')), (b'made\n', b'mine\n'))

    def test_an_edit_moves_the_look_on_where_it_began_from_what_was_seen_or_nothing_was(self):
        for began in ('seen', 'nothing seen'):
            with self.subTest(began=began):
                self.write('notes.txt', 'one\ntwo\n')
                before = [read_call('notes.txt')] if began == 'seen' else []
                found = self.ended(self.by_turns(
                    *before, edit('notes.txt', 'two', 'TWO'), write('notes.txt', 'all new\n'),
                    lambda: self.write('notes.txt', 'by hand\n'), write('notes.txt', 'mine\n')))
                self.assertEqual([ending for ending, _words, _facts in found[:-1]], ['ok'] * (len(before) + 2))
                self.assertEqual(found[-3][2][SAW]['holds'], sha('one\nTWO\n'))
                self.refused(found[-1], 'notes.txt', os_write.CHANGED)  # its own write is a look too

    def test_an_edit_after_a_change_elsewhere_still_edits_and_the_next_write_is_refused_until_a_read(self):
        found = self.ended(self.by_turns(
            read_call('notes.txt'), lambda: self.write('notes.txt', 'ONE\ntwo\n'), edit('notes.txt', 'two', 'TWO'),
            write('notes.txt', 'one\nmine\n'), read_call('notes.txt'), write('notes.txt', 'ONE\nmine\n')))
        self.assertEqual([ending for ending, _words, _facts in found], ['ok', 'ok', 'error', 'ok', 'ok'])
        self.assertNotIn(SAW, found[1][2])
        self.refused(found[2], 'notes.txt', os_write.CHANGED)
        self.assertIn('ONE\nTWO', found[3][1])
        self.assertEqual(self.read_file('notes.txt'), b'ONE\nmine\n')

    def test_a_read_of_the_same_reply_is_no_look_and_one_of_the_reply_before_is(self):
        task_id = self.run_script([[
            self.calling([read_call('notes.txt')]), doing(lambda: self.write('notes.txt', 'by hand\n')),
            self.calling([read_call('notes.txt'), write('notes.txt', 'mine\n')]),
            self.calling([write('notes.txt', 'by hand\nmine\n')])]], self.record())
        _first, read, stale, wrote = self.ended(task_id)
        self.assertIn('by hand', read[1])
        self.refused(stale, 'notes.txt', os_write.CHANGED)
        self.assertEqual(wrote[0], 'ok', wrote[1])

    def test_a_read_beside_a_write_that_waited_for_an_answer_is_no_look(self):
        folder, = [one for one in self.db.folders.folders() if one['path'] == self.work]
        self.db.folders.update(folder['id'], {'trust': 'ask'})
        for before in (False, True):
            with self.subTest(read_before_the_write=before):
                self.write('notes.txt', 'one\ntwo\n')
                reply = [write('notes.txt', 'mine\n'), read_call('notes.txt')]
                task_id = self.run_script([
                    [self.calling([read_call('notes.txt')]), doing(lambda: self.write('notes.txt', 'by hand\n')),
                     self.calling(reply[::-1] if before else reply)],
                    [self.resuming(), self.calling([write('notes.txt', 'by hand\nmine\n')])]],
                    self.record(), state=rec.AUTH_REQUIRED)
                self.respond(task_id, 'allow_run')
                self.reach(task_id, rec.COMPLETED)
                found = self.ended(task_id)
                self.assertEqual(sorted(ending for ending, _words, _facts in found), ['error', 'ok', 'ok', 'ok'])
                self.refused(next(each for each in found if each[0] == 'error'), 'notes.txt', os_write.CHANGED)
                self.assertEqual(self.read_file('notes.txt'), b'by hand\nmine\n')

    def test_changes_of_one_reply_go_by_those_before_them(self):
        for first in (edit('notes.txt', 'two', 'TWO'), write('notes.txt', 'mine\n')):
            with self.subTest(first=first['function']['name']):
                self.write('notes.txt', 'one\ntwo\n')
                task_id = self.run_script([[self.calling([read_call('notes.txt')]),
                                            self.calling([first, write('notes.txt', 'last\n')])]], self.record())
                self.assertEqual([ending for ending, _words, _facts in self.ended(task_id)], ['ok'] * 3)

    def test_the_newest_change_by_the_session_itself_names_no_older_one(self):
        session, held = str(uuid.uuid4()), threading.Condition()

        def child(context):
            context.subagent('a', 'a')
            self.executor.run_calls(Agent(context, 'a', owners.Held(held)), self.tools(), [write('notes.txt', 'the child\n')])
            context.close_owned('a')
            context.emit(ev.subagent_finished('a'))
        self.run_script([[self.calling([read_call('notes.txt')]),
                          doing(lambda: self.by_turns(write('notes.txt', 'theirs\n'))), child]], self.record(),
                        context_id=session)
        self.assertEqual(self.read_file('notes.txt'), b'the child\n')
        self.refused(self.last(write('notes.txt', 'mine\n'), context_id=session), 'notes.txt', os_write.CHANGED)

    def test_calls_of_one_reply_count_what_the_ones_before_them_left_though_no_result_is_written(self):
        release = threading.Event()
        self.addCleanup(release.set)
        tools = self.runtime.context.tools
        reads, writes = tools.get('read'), tools.get('write')
        read, wrote = reads.run, writes.run

        def held(args, ctx, cancel):  # the first call of the reply ends last, so no result is written before it does
            if args['path'] == 'slow.txt':
                self.assertTrue(release.wait(20))
            return read(args, ctx, cancel)

        def writing(args, ctx, cancel):
            try:
                return wrote(args, ctx, cancel)
            finally:
                release.set()
        self.write('slow.txt', 'slow\n')
        with patch.object(reads, 'run', side_effect=held), patch.object(writes, 'run', side_effect=writing):
            task_id = self.run_script([[self.calling([read_call('notes.txt')]), self.calling([
                read_call('slow.txt'), edit('notes.txt', 'two', 'TWO'), write('notes.txt', 'new\n')])]], self.record())
        self.assertEqual([ending for ending, _words, _facts in self.ended(task_id)], ['ok'] * 4, self.ended(task_id))

    def test_a_look_of_the_session_s_earlier_run_counts_and_its_own_run_s_first(self):
        session = str(uuid.uuid4())
        self.by_turns(read_call('notes.txt'), context_id=session)
        self.write('notes.txt', 'by hand\n')
        self.refused(self.last(write('notes.txt', 'mine\n'), context_id=session), 'notes.txt', os_write.CHANGED)
        self.assertEqual(self.last(read_call('notes.txt'), write('notes.txt', 'mine\n'), context_id=session)[0], 'ok')
        self.assertEqual(self.last(write('notes.txt', 'more\n'), context_id=session)[0], 'ok')  # its write was the look
        self.write('notes.txt', 'by hand\n')
        self.assertEqual(self.last(write('notes.txt', 'other session\n'))[0], 'ok')  # which never looked

    def test_what_the_store_gives_of_earlier_runs_is_the_first_agent_s_newest_look_its_model_still_has(self):
        session, name = str(uuid.uuid4()), 'caf\u00e9 "1".txt'
        self.write(name, 'one\n')

        def child(context):
            context.subagent('a', 'a')
            self.executor.run_calls(Agent(context, 'a', owners.Held(threading.Condition())), self.tools(),
                                    [write(name, 'the child\n')])
            context.close_owned('a')
            context.emit(ev.subagent_finished('a'))
        first = self.by_turns(read_call(name), context_id=session)
        second = self.by_turns(edit(name, 'one', 'two'), context_id=session)
        self.run_script([[child]], self.record(), context_id=session)
        now = self.run_script([[doing(lambda: None)]], self.record(), context_id=session)

        def looked(run_id):
            found = self.db.runs.look_before(session, run_id, self.path(name))
            return found and found[0]
        self.assertEqual([looked(run_id) for run_id in (first, second, now)], [None, sha('one\n'), sha('two\n')])
        starts = [row for row in self.db.runs.read_events(second) if row['type'] == ev.TOOL_CALL_START]
        self.assertEqual(self.db.runs.look_before(session, now, self.path(name))[1], starts[0]['at'])
        with self.db._get_conn() as conn:  # the second run's place was taken by another
            conn.execute('UPDATE messages SET is_current=0 WHERE run_id=?', (second,))
            conn.commit()
        self.assertEqual(looked(now), sha('one\n'))

    def test_a_result_from_before_with_no_look_is_none(self):
        with patch.object(os_tools, 'saw', return_value={}):
            found = self.last(read_call('notes.txt'), lambda: self.write('notes.txt', 'by hand\n'),
                              write('notes.txt', 'mine\n'))
        self.assertEqual(found[0], 'ok', found[1])

    def test_a_restart_between_the_read_and_the_write_changes_nothing(self):
        folder, = [one for one in self.db.folders.folders() if one['path'] == self.work]
        for name, changed in (('notes.txt', True), ('same.txt', False)):
            with self.subTest(changed=changed):
                self.write(name, 'one\ntwo\n')
                self.db.folders.update(folder['id'], {'trust': 'ask'})
                task_id = self.run_script([[self.calling([read_call(name)]), self.calling([write(name, 'mine\n')])],
                                           [self.resuming()]], self.record(), state=rec.AUTH_REQUIRED)
                self.restart()
                self.db.folders.environ = {'HOME': self.home}
                if changed:
                    self.write(name, 'by hand\n')
                self.respond(task_id, 'allow_once')
                self.reach(task_id, rec.COMPLETED)
                found = self.ended(task_id)[-1]
                if changed:
                    self.refused(found, name, os_write.CHANGED)
                else:
                    self.assertEqual(found[0], 'ok', found[1])


class MeanwhileTests(StaleCase):
    """A file that changes while it is read: the change is made as `read` goes from one piece of the file to the next
    (`os_tools._stop`, which it asks before each), after the lines it gives were read."""

    def reading(self, change):
        self.write('big.txt', ''.join(f'line {number:06d}\n' for number in range(20_000)))
        before, stop, made = self.read_file('big.txt'), os_tools._stop, []

        def between(cancel):
            if not made:
                made.append(change())
            stop(cancel)
        with patch.object(os_tools, '_stop', side_effect=between):
            task_id = self.by_turns(call('read', {'path': 'big.txt', 'limit': 3}), write('big.txt', 'mine\n'))
        self.assertEqual(len(made), 1)
        (_ending, given, facts), stale = self.ended(task_id)
        self.assertIn('line 000002', given)
        self.refused(stale, 'big.txt', os_write.CHANGED)
        return before, facts[SAW]['holds']

    def test_one_replaced_keeps_the_hash_of_the_version_given(self):
        def replaced():
            self.write('other.txt', 'another file\n')
            os.replace(self.path('other.txt'), self.path('big.txt'))
        before, holds = self.reading(replaced)
        self.assertEqual(holds, sha(before))
        self.assertEqual(self.read_file('big.txt'), b'another file\n')

    def test_one_written_over_in_place_keeps_a_hash_that_no_version_has(self):
        def over():
            with open(self.path('big.txt'), 'r+b') as stream:
                stream.write(b'LINE')  # before what was given, and after it
                stream.seek(-7, os.SEEK_END)
                stream.write(b'changed')
        before, holds = self.reading(over)
        self.assertNotIn(holds, (sha(before), sha(self.read_file('big.txt'))))


class CheckoutTests(StaleCase):
    @unittest.skipIf(GIT is None, NO_GIT)
    def test_a_checkout_that_changes_the_file_counts_and_one_that_does_not_change_it_does_not(self):
        self.assertFalse(self.work.startswith(PROJECT + os.sep))
        variables = {'PATH': os.environ.get('PATH', os.defpath), 'HOME': self.home, 'LANG': 'C',
                     'GIT_DIR': self.path('.git'), 'GIT_WORK_TREE': self.work, 'GIT_CONFIG_NOSYSTEM': '1',
                     'GIT_CEILING_DIRECTORIES': os.path.dirname(self.root), 'GIT_CONFIG_GLOBAL': '/dev/null'}

        def git(*args):
            subprocess.run([GIT, '-c', 'core.hooksPath=/dev/null', '-c', 'user.name=Test', '-c',
                            'user.email=test@example.invalid', *args], cwd=self.work, env=variables, check=True,
                           stdin=subprocess.DEVNULL, capture_output=True, timeout=GIT_SECONDS)
        git('init', '-q')
        git('add', 'notes.txt')
        git('commit', '-q', '-m', 'first')
        git('switch', '-q', '-c', 'second')
        self.write('notes.txt', 'the second\n')
        git('commit', '-q', '-a', '-m', 'second')
        self.refused(self.last(read_call('notes.txt'), lambda: git('switch', '-q', '-'), write('notes.txt', 'mine\n')),
                     'notes.txt', os_write.CHANGED)

        def there_and_back():
            git('switch', '-q', 'second')
            git('switch', '-q', '-')
        self.assertEqual(self.last(read_call('notes.txt'), there_and_back, write('notes.txt', 'mine\n'))[0], 'ok')


class AgentsTests(StaleCase):
    """The agents of one run, each on the log by its own looks (`agent.owner`)."""

    def agents(self, *steps):
        """One run: each step (whose, a call); its results in order."""
        held, seen = owners.Held(threading.Condition()), {}

        def action(context):
            for owner, asked in steps:
                if owner is not None and owner not in seen:
                    context.subagent(owner, owner)
                agent = seen.setdefault(owner, Agent(context, owner, held))
                self.executor.run_calls(agent, self.tools(), [asked])
            for owner in seen:
                if owner is not None:
                    context.close_owned(owner)
                    context.emit(ev.subagent_finished(owner))
        return self.ended(self.run_script([[action]], self.record()))

    def test_a_look_is_its_agent_s_own_and_another_agent_s_change_is_named_as_such(self):
        for first, second in ((None, 'a'), ('a', None), ('a', 'b')):
            with self.subTest(first=first, second=second):
                self.write('notes.txt', 'one\ntwo\n')
                found = self.agents((first, read_call('notes.txt')), (second, write('notes.txt', 'theirs\n')),
                                    (second, read_call('notes.txt')), (first, write('notes.txt', 'mine\n')))
                self.assertEqual(found[1][0], 'ok', found[1][1])
                self.refused(found[3], 'notes.txt', os_write.AGENT)

    def test_a_look_of_the_first_agent_s_in_an_earlier_run_is_not_a_sub_agent_s(self):
        session = str(uuid.uuid4())
        self.by_turns(read_call('notes.txt'), context_id=session)
        self.write('notes.txt', 'by hand\n')
        run_id = self.run_script([[doing(lambda: None)]], self.record(), context_id=session)
        self.assertEqual(self.db.runs.look_before(session, run_id, self.path('notes.txt'))[0], sha('one\ntwo\n'))
        found = []

        def child(context):
            context.subagent('a', 'a')
            made = self.executor.run_calls(Agent(context, 'a', owners.Held(threading.Condition())), self.tools(),
                                           [write('notes.txt', 'the child\n')])
            found.extend(made.settled)
            context.close_owned('a')
            context.emit(ev.subagent_finished('a'))
        self.run_script([[child]], self.record(), context_id=session)
        self.assertEqual([one.ending for one in found], ['ok'])


class LoopTests(NewAgentCase):
    """With the agent's own loop and a scripted model."""

    def test_the_agent_s_own_command_counts_as_any_change(self):
        self.mode(CONTAINED)
        with self.faked():
            task = self.new_agent(*([piece(calls=[each]), done()] for each in (
                chat_call('read', path='notes.txt'), chat_call('shell', command='echo four >> notes.txt'),
                chat_call('write', path='notes.txt', content='mine\n'), chat_call('read', path='notes.txt'),
                chat_call('write', path='notes.txt', content='mine\n'))), [piece('Done.'), done()])
        self.assertEqual([ending for _name, ending, _code in self.ended(task['id'])], ['ok', 'ok', 'error', 'ok', 'ok'])
        self.assertEqual(self.results(task['id'])[2],
                         os_write.STALE_WORDS[os_write.CHANGED].format(path=self.path('notes.txt')))

    def test_the_other_session_s_title_and_id_reach_no_model_and_no_kept_setting(self):
        word = 'Zanzibarquest'
        theirs = self.new_agent([piece(calls=[chat_call('read', path='notes.txt')]), done()], [piece('Done.'), done()])
        self.engine.update_session({'contextId': theirs['contextId'], 'title': f'Plan {word}'})

        def meanwhile(kwargs):  # the other session's next run works from start to end
            self.script[0:0] = [lambda _kwargs: iter([piece(calls=[chat_call('write', path='notes.txt', content='x\n')]),
                                                      done()]), lambda _kwargs: iter([piece('Done.'), done()])]
            sent = self.sent(send_params('Write.', TARGET, context_id=theirs['contextId'], folder=self.work))
            self.other = self.reach(sent['id'], *rec.TERMINAL, *rec.WAITING)
            return iter([piece(calls=[chat_call('write', path='notes.txt', content='mine\n')]), done()])
        self.script += [lambda _kwargs: iter([piece(calls=[chat_call('read', path='notes.txt')]), done()]), meanwhile,
                        lambda _kwargs: iter([piece('Refused.'), done()])]
        task = self.sent(send_params('Change the notes.', TARGET, folder=self.work))
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual([each['status']['state'] for each in (task, self.other)], [rec.COMPLETED] * 2)
        result = self.stored_of(task['id'], 'TOOL_CALL_RESULT')[-1]
        self.assertEqual(result['content'], os_write.STALE_WORDS[os_write.SESSION].format(path=self.path('notes.txt')))
        self.assertEqual(ours(result)['facts'][STALE],
                         {'path': self.path('notes.txt'), 'why': os_write.SESSION, 'contextId': theirs['contextId'],
                          'runId': self.other['id']})
        self.assertNotIn(word, json.dumps(result))
        last = json.dumps(self.calls[-1]['messages'])
        self.assertIn('changed by another session', last)
        kept = json.dumps([self.db.runs.get_run(task['id'])['request'],
                           self.db.runs.get_session(task['contextId'])['settings']], default=str)
        for told in (word, theirs['contextId'], self.other['id']):
            self.assertNotIn(told, last)
            self.assertNotIn(told, kept)

    def path(self, name):
        return os.path.join(self.work, name)


if __name__ == '__main__':
    unittest.main()
