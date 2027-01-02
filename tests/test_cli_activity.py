"""The activity record (step 3, WP-88): where a command's session is kept, and the daemon's sweep.

In the engine, in this process (`test_tool_run.ToolCase`, the kit's tools): the request's `keep`, a command's alone;
a session not kept (`--no-log`) deleted once its run has ended, however it ends, and its connection has let go, and
never one the request did not make; the setting `activity.record_commands`; `--save` and `sessions/update`'s
`origin`; the sweep, with its clock given, and what a stop or a crash left. The history's lists and search, which show
the window's sessions alone. Then the commands themselves, against `daemon_child.py --app --kit` (`test_cli_run`'s
`Daemon`): `cli.main` in this process, and Ctrl+C sent to a command run as a child, by its own process id."""
import io
import json
import logging
import signal
import sys
import time
import uuid
from pathlib import Path
from unittest.mock import patch

import test_cli_run
import test_engine
import test_tool_run
from engine_kind import WAIT, until
from src import history
from src.cli import statuses
from src.engine import events as ev
from src.engine import records as rec
from src.engine import sessions as sessions_module
from src.engine.errors import ClientNotPermittedError, EngineError, InvalidParamsError
from src.settings_registry import KEEP_DAYS, MOST_DAYS, RECORD_COMMANDS
from test_cli_run import READ_ARGS, RUN_ID, Child, Daemon
from test_cli_chat import reply_begun
from test_own_calls import say, stray
from test_tool_run import PRIVATE_CALL
from tool_kit import Keep

DAY = sessions_module.DAY


def setUpModule():
    test_cli_run.BASES.clear()  # what an earlier module's run left there is gone
    test_cli_run.setUpModule()


def tearDownModule():
    try:
        test_cli_run.tearDownModule()
    finally:
        test_cli_run.BASES.clear()


def message(text, context_id=None):
    return rec.message(str(uuid.uuid4()), rec.ROLE_USER, [rec.text_part(text)], context_id=context_id)


def made(db, session_id, kind='chat', origin='window', at=1000.0, title=None):
    """A session written as a window made it before this package, or with another origin: its title searchable."""
    title = title or f'Title {session_id}'
    with db._get_conn() as conn:
        conn.execute('INSERT INTO sessions(id,kind,title,origin,created_at,updated_at) VALUES (?,?,?,?,?,?)',
                     (session_id, kind, title, origin, at, at))
        conn.execute('INSERT INTO title_search(session_id,title) VALUES (?,?)', (session_id, title))
        conn.commit()
    return session_id


def aged(db, session_id, at):
    """The session and its runs last written at `at`."""
    with db._get_conn() as conn:
        conn.execute('UPDATE sessions SET created_at=?, updated_at=? WHERE id=?', (at, at, session_id))
        conn.execute('UPDATE runs SET created_at=?, updated_at=? WHERE session_id=?', (at, at, session_id))
        conn.commit()


class Case(test_tool_run.ToolCase):
    """A runtime with the kit's tools; a command's runs sent to its engine in this process."""

    def setUp(self):
        super().setUp()
        keep = Keep()
        self.kit[keep.name] = keep
        self.runtime.context.tools.register('kit-store', [keep])

    def params_in(self, name, context_id=None, arguments=None, **fields):
        """`SendMessage` params of a `tool` run as a command makes them, in the session `context_id` if given."""
        record = rec.request_record('tool', name=name, arguments={} if arguments is None else arguments, **fields)
        return rec.send_params(message(name, context_id), record)

    def started(self, name, arguments=None, holder=None, profile='cli', context_id=None, **fields):
        return self.engine.send(self.params_in(name, context_id, arguments, **fields), profile, holder)

    def session(self, context_id):
        return self.db.runs.get_session(context_id)

    def gone(self, context_id):
        until(lambda: self.session(context_id) is None, WAIT, 'The session was not deleted')
        self.assertEqual(self.db.runs.list_runs(context_id)[1], 0)
        with self.db._get_conn() as conn:
            self.assertEqual(conn.execute('SELECT count(*) FROM artifacts WHERE session_id=?',
                                          (context_id,)).fetchone()[0], 0)
        self.assertEqual(stray(self.db), [])

    def set(self, key, value):
        self.db.settings.set(key, value)


class KeepTests(Case):
    def test_keep_is_a_command_s_alone_and_refused_from_any_other_before_anything_is_stored(self):
        for profile in ('tab', 'mcp', 'agent'):
            for keep in rec.KEEPS:
                with self.subTest(profile=profile, keep=keep), \
                        self.assertRaisesRegex(InvalidParamsError, 'only a command may send keep'):
                    self.started('kit_read', {'key': 'a'}, profile=profile, keep=keep)
        self.assertEqual(self.db.runs.list_runs()[1], 0)
        self.assertEqual(self.kit['kit_read'].calls, [])

    def test_a_command_s_new_session_is_the_activity_s_unless_it_says(self):
        task = self.reach(self.started('kit_read', {'key': 'a'})['id'], rec.COMPLETED)
        self.assertEqual(self.session(task['contextId'])['origin'], 'cli')
        self.assertEqual(self.db.runs.get_run(task['id'])['request']['keep'], rec.ACTIVITY)
        # A window's run says nothing of where it is kept.
        task = self.ran('kit_read', {'key': 'b'})
        self.assertEqual(self.session(task['contextId'])['origin'], 'window')
        self.assertNotIn('keep', self.db.runs.get_run(task['id'])['request'])

    def test_no_log_deletes_the_session_once_its_run_has_ended_however_it_ends(self):
        endings = {'completed': ('kit_read', {'key': 'a'}), 'failed': ('kit_raise', {}),
                   'rejected': ('no_such_tool', {}),
                   'stored': ('kit_store', {'kind': 'text', 'text': 'Kept for a moment.'})}
        for ending, (name, arguments) in endings.items():
            with self.subTest(ending=ending):
                task = self.started(name, arguments, keep=rec.NOT_KEPT)
                self.gone(task['contextId'])
        self.assertEqual(len(self.kit['kit_store'].calls), 1)
        # Stopped: by a client that holds it, as a command's connection does, so that the stop is answered.
        waiting, holder = self.kit['kit_wait'], self.engine.holder()
        task = self.started('kit_wait', holder=holder, keep=rec.NOT_KEPT)
        self.assertTrue(waiting.reached.wait(WAIT))
        self.assertEqual(self.engine.cancel_task({'id': task['id']})['status']['state'], rec.CANCELED)
        self.engine.let_go(holder)
        self.gone(task['contextId'])

    def test_a_session_not_kept_waits_for_its_connection_to_let_go(self):
        holder = self.engine.holder()
        task = self.reach(self.started('kit_read', {'key': 'a'}, holder, keep=rec.NOT_KEPT)['id'], rec.COMPLETED)
        time.sleep(0.2)
        self.assertEqual(self.task(task['id'])['status']['state'], rec.COMPLETED)  # the command reads what it left
        self.engine.let_go(holder)
        self.gone(task['contextId'])
        # Let go while the run works: deleted as it ends.
        holder, waiting = self.engine.holder(), self.kit['kit_wait']
        task = self.started('kit_wait', holder=holder, keep=rec.NOT_KEPT)
        self.assertTrue(waiting.reached.wait(WAIT))
        self.engine.let_go(holder)
        time.sleep(0.2)
        self.assertIsNotNone(self.session(task['contextId']))
        waiting.release()
        self.gone(task['contextId'])

    def test_a_run_waiting_for_an_answer_is_not_ended_and_keeps_its_session_until_it_ends(self):
        task = self.started('kit_site', PRIVATE_CALL, can_answer=True, keep=rec.NOT_KEPT)
        self.reach(task['id'], rec.AUTH_REQUIRED)
        time.sleep(0.3)
        self.assertIsNotNone(self.session(task['contextId']))
        self.answered(task['id'], 'reject_once')
        self.gone(task['contextId'])

    def test_no_log_for_a_session_there_already_is_refused_and_deletes_nothing(self):
        window = self.ran('kit_read', {'key': 'w'})
        activity = self.reach(self.started('kit_read', {'key': 'c'})['id'], rec.COMPLETED)
        socket = self.client_of('command')
        for task in (window, activity):
            context_id = task['contextId']
            for send in (lambda params: self.engine.send(params, 'cli'), socket.send):
                with self.subTest(origin=self.session(context_id)['origin']), \
                        self.assertRaisesRegex(InvalidParamsError, 'keep: none is for a session the request makes'):
                    send(self.params_in('kit_read', context_id, {'key': 'x'}, keep=rec.NOT_KEPT))
        # Should the session be made between the look and the write, the write refuses it all the same.
        real = self.db.runs.get_session
        with patch.object(self.db.runs, 'get_session', lambda context_id: None), \
                self.assertRaisesRegex(InvalidParamsError, 'keep: none is for a session the request makes'):
            self.started('kit_read', {'key': 'x'}, context_id=window['contextId'], keep=rec.NOT_KEPT)
        socket.close()
        time.sleep(0.2)
        self.assertEqual(self.engine.delete_unkept(), 0)
        self.restart()
        self.assertEqual(self.engine.delete_unkept(), 0)
        for task in (window, activity):
            self.assertIsNotNone(real(task['contextId']))
            self.assertEqual(self.db.runs.list_runs(task['contextId'])[1], 1)
            self.assertEqual(self.task(task['id'])['status']['state'], rec.COMPLETED)
        self.assertEqual(self.kit['kit_read'].calls, [{'key': 'w'}, {'key': 'c'}])

    def test_a_request_of_the_same_new_id_that_loses_leaves_the_winner_s_hold(self):
        holder = self.engine.holder()
        winner = self.reach(self.started('kit_read', {'key': 'a'}, holder, keep=rec.NOT_KEPT)['id'], rec.COMPLETED)
        with patch.object(self.db.runs, 'get_session', lambda context_id: None), \
                self.assertRaisesRegex(InvalidParamsError, 'keep: none is for a session the request makes'):
            self.started('kit_read', {'key': 'b'}, context_id=winner['contextId'], keep=rec.NOT_KEPT)
        time.sleep(0.2)
        self.assertIsNotNone(self.session(winner['contextId']))  # its command still reads it
        self.assertEqual(self.engine.delete_unkept(), 0)
        self.assertIsNotNone(self.session(winner['contextId']))
        self.engine.let_go(holder)
        self.gone(winner['contextId'])

    def test_a_session_not_kept_that_is_continued_or_moved_is_kept_from_then(self):
        def unkept():
            holder = self.engine.holder()
            task = self.reach(self.started('kit_read', {'key': 'a'}, holder, keep=rec.NOT_KEPT)['id'], rec.COMPLETED)
            return holder, task['contextId']
        saved_holder, saved = unkept()  # continued by a command with --save, from another terminal
        self.reach(self.started('kit_read', {'key': 'b'}, context_id=saved, keep=rec.HISTORY)['id'], rec.COMPLETED)
        self.assertEqual(self.session(saved)['origin'], 'window')
        window_holder, window = unkept()  # continued in the window
        self.reach(self.engine.send(self.params_in('kit_read', window, {'key': 'c'}), 'tab')['id'], rec.COMPLETED)
        plain_holder, plain = unkept()  # continued by a command that says nothing of keeping
        self.reach(self.started('kit_read', {'key': 'd'}, context_id=plain)['id'], rec.COMPLETED)
        moved_holder, moved = unkept()  # moved to the history
        self.engine.update_session({'contextId': moved, 'origin': 'window'})
        for holder in (saved_holder, window_holder, plain_holder, moved_holder):
            self.engine.let_go(holder)
        time.sleep(0.3)
        kept = (saved, window, plain, moved)
        self.assertTrue(all(self.session(context_id) is not None for context_id in kept))
        self.assertEqual(self.engine.delete_unkept(), 0)
        self.restart()
        self.assertEqual(self.engine.delete_unkept(), 0)
        self.assertTrue(all(self.session(context_id) is not None for context_id in kept))
        # The same when the first command's connection went with the daemon: the next start keeps them.
        _holder, continued = unkept()
        self.reach(self.started('kit_read', {'key': 'e'}, context_id=continued)['id'], rec.COMPLETED)
        _holder, left = unkept()
        self.restart()
        self.assertEqual(self.engine.delete_unkept(), 1)
        self.assertEqual((self.session(continued) is not None, self.session(left)), (True, None))

    def test_with_record_commands_off_a_command_keeps_nothing_unless_saved(self):
        kept = self.reach(self.started('kit_read', {'key': 'a'})['id'], rec.COMPLETED)
        self.set(RECORD_COMMANDS, False)
        task = self.started('kit_read', {'key': 'b'})
        self.gone(task['contextId'])
        saved = self.reach(self.started('kit_read', {'key': 'c'}, keep=rec.HISTORY)['id'], rec.COMPLETED)
        self.assertEqual(self.session(saved['contextId'])['origin'], 'window')
        recorded = self.reach(self.started('kit_read', {'key': 'd'}, keep=rec.ACTIVITY)['id'], rec.COMPLETED)
        self.assertEqual(self.session(recorded['contextId'])['origin'], 'cli')
        # A session there already is never deleted for the setting: the request did not make it.
        again = self.reach(self.started('kit_read', {'key': 'e'}, context_id=kept['contextId'])['id'], rec.COMPLETED)
        time.sleep(0.2)
        self.assertNotIn('keep', self.db.runs.get_run(again['id'])['request'])
        self.assertEqual(self.db.runs.list_runs(kept['contextId'])[1], 2)
        # A window's run is never a command's.
        window = self.ran('kit_read', {'key': 'f'})
        self.assertIsNotNone(self.session(window['contextId']))

    def test_save_keeps_a_new_session_in_the_history_and_moves_a_command_s_there(self):
        saved = self.reach(self.started('kit_read', {'key': 'a'}, keep=rec.HISTORY)['id'], rec.COMPLETED)
        self.assertEqual((self.session(saved['contextId'])['origin'],
                          self.db.runs.get_run(saved['id'])['request']['keep']), ('window', rec.HISTORY))
        activity = self.reach(self.started('kit_read', {'key': 'b'})['id'], rec.COMPLETED)
        notices = []
        self.engine.listen_sessions(notices.append)
        self.reach(self.started('kit_read', {'key': 'c'}, context_id=activity['contextId'], keep=rec.HISTORY)['id'],
                   rec.COMPLETED)
        self.assertEqual(self.session(activity['contextId'])['origin'], 'window')
        until(lambda: {'contextIds': [activity['contextId']]} in notices, WAIT)
        # A turn with --save that is rejected moves nothing.
        other = self.reach(self.started('kit_read', {'key': 'e'})['id'], rec.COMPLETED)['contextId']
        rejected = self.started('no_such_tool', context_id=other, keep=rec.HISTORY)
        self.assertEqual(self.state(rejected['id']), rec.REJECTED)
        self.assertEqual(self.session(other)['origin'], 'cli')
        # A session of an outside client stays its own.
        made(self.db, 'from-mcp', kind='tool', origin='mcp')
        self.reach(self.started('kit_read', {'key': 'd'}, context_id='from-mcp', keep=rec.HISTORY)['id'],
                   rec.COMPLETED)
        self.assertEqual(self.session('from-mcp')['origin'], 'mcp')

    def test_a_command_s_session_that_cannot_be_moved_there_has_nothing_of_the_run_and_takes_the_next(self):
        session = self.reach(self.started('kit_read', {'key': 'a'})['id'], rec.COMPLETED)['contextId']

        def run(sql):
            with self.db._get_conn() as conn:
                conn.execute(sql)
                conn.commit()
        run("CREATE TRIGGER full BEFORE UPDATE OF origin ON sessions BEGIN SELECT RAISE(ABORT, 'The disk is full (a test)'); END")
        with self.assertRaisesRegex(EngineError, 'The disk is full'):
            self.started('kit_read', {'key': 'b'}, context_id=session, keep=rec.HISTORY)
        self.assertEqual((self.db.runs.list_runs(session)[1], self.session(session)['origin']), (1, 'cli'))
        run('DROP TRIGGER full')
        self.reach(self.started('kit_read', {'key': 'c'}, context_id=session, keep=rec.HISTORY)['id'], rec.COMPLETED)
        self.assertEqual(self.session(session)['origin'], 'window')

    def test_sessions_update_moves_a_command_s_session_to_the_history_and_refuses_every_other_change_of_origin(self):
        cli = self.reach(self.started('kit_read', {'key': 'a'})['id'], rec.COMPLETED)['contextId']
        window = self.ran('kit_read', {'key': 'b'})['contextId']
        mcp = made(self.db, 'from-mcp', origin='mcp')
        refused = [(window, 'cli'), (window, 'window'), (window, 'mcp'), (mcp, 'window'), (mcp, 'cli'), (cli, 'mcp'),
                   (cli, 'cli')]
        for context_id, origin in refused:
            before = self.session(context_id)
            with self.subTest(origin=before['origin'], to=origin), \
                    self.assertRaisesRegex(InvalidParamsError, r'origin: only a command'):
                self.engine.update_session({'contextId': context_id, 'origin': origin, 'title': 'Renamed'})
            self.assertEqual(self.session(context_id), before)
        with self.assertRaises(InvalidParamsError):
            self.engine.update_session({'contextId': cli, 'origin': 'elsewhere'})
        moved = self.engine.update_session({'contextId': cli, 'origin': 'window'})
        self.assertEqual(moved['origin'], 'window')
        self.assertEqual(self.session(cli)['origin'], 'window')
        with self.assertRaisesRegex(InvalidParamsError, r'origin: only a command'):
            self.engine.update_session({'contextId': cli, 'origin': 'window'})  # no longer a command's
        # Over the socket, a command may ask it (the call writes); a marked one is refused as for any write.
        other = self.reach(self.started('kit_read', {'key': 'c'})['id'], rec.COMPLETED)['contextId']
        with self.assertRaises(ClientNotPermittedError):
            self.client_of('command', marked=True).update_session({'contextId': other, 'origin': 'window'})
        self.assertEqual(self.session(other)['origin'], 'cli')
        self.assertEqual(self.client_of('command').update_session({'contextId': other, 'origin': 'window'})['origin'],
                         'window')


class LeftTests(Case):
    """What a stop or a crash left of a session not to be kept, deleted as the daemon starts (`delete_unkept`)."""

    def test_a_session_not_kept_a_stop_left_is_deleted_at_the_next_start_and_nothing_else(self):
        holder, waiting = self.engine.holder(), self.kit['kit_wait']
        ended = self.reach(self.started('kit_read', {'key': 'a'}, holder, keep=rec.NOT_KEPT)['id'], rec.COMPLETED)
        working = self.started('kit_wait', holder=holder, keep=rec.NOT_KEPT)
        self.assertTrue(waiting.reached.wait(WAIT))
        asking = self.started('kit_site', PRIVATE_CALL, holder, can_answer=True, keep=rec.NOT_KEPT)
        self.reach(asking['id'], rec.AUTH_REQUIRED)
        kept = self.reach(self.started('kit_read', {'key': 'b'})['id'], rec.COMPLETED)
        window = self.ran('kit_read', {'key': 'c'})
        before = made(self.db, 'before-this-package')
        self.restart()  # the holder never let go: the command's connection went with the daemon, which stopped
        self.assertEqual(self.state(working['id']), rec.CANCELED)
        self.assertEqual(self.engine.delete_unkept(), 2)
        for task in (ended, working):
            self.assertIsNone(self.session(task['contextId']))
        for context_id in (asking['contextId'], kept['contextId'], window['contextId'], before):
            self.assertIsNotNone(self.session(context_id))
        self.assertEqual(self.state(asking['id']), rec.AUTH_REQUIRED)  # it waits on, and goes once it ends
        self.answered(asking['id'], 'reject_once', window=True)  # after the restart only a window may answer
        self.gone(asking['contextId'])
        self.assertEqual(self.engine.delete_unkept(), 0)


class SweepTests(Case):
    def setUp(self):
        super().setUp()
        self.now = time.time() + 60  # later than anything the test writes
        self.old = self.now - 31 * DAY

    def command_session(self, arguments=None, at=None, **fields):
        task = self.reach(self.started('kit_read', arguments or {'key': 'a'}, **fields)['id'], rec.COMPLETED)
        if at is not None:
            aged(self.db, task['contextId'], at)
        return task['contextId']

    def test_the_sweep_takes_old_activity_and_tool_runs_and_leaves_the_rest(self):
        old_cli = self.command_session(at=self.old)
        old_tool = self.ran('kit_read', {'key': 'w'})['contextId']  # a window's `tool` run
        aged(self.db, old_tool, self.old)
        old_mcp = made(self.db, 'old-mcp', origin='mcp', at=self.old)
        window = made(self.db, 'old-window', at=self.old)  # as a window made one before this package
        saved = self.command_session(at=self.old, keep=rec.HISTORY)  # --save: kept, though a `tool` run's
        recent = self.command_session(at=self.now - 29 * DAY)
        waiting = self.started('kit_site', PRIVATE_CALL, can_answer=True)
        self.reach(waiting['id'], rec.AUTH_REQUIRED)
        aged(self.db, waiting['contextId'], self.old)
        gate = self.kit['kit_wait']
        working = self.started('kit_wait')
        self.assertTrue(gate.reached.wait(WAIT))
        aged(self.db, working['contextId'], self.old)
        notices = []
        self.engine.listen_sessions(notices.append)
        with self.assertLogs('src.engine.sessions', logging.INFO) as logged:
            self.assertEqual(self.engine.sweep_activity(self.now), 3)
        self.assertEqual(logged.output, ['INFO:src.engine.sessions:The activity sweep deleted 3 sessions'])
        for context_id in (old_cli, old_tool, old_mcp):
            self.assertIsNone(self.session(context_id))
        for context_id in (window, saved, recent, waiting['contextId'], working['contextId']):
            self.assertIsNotNone(self.session(context_id))
        until(lambda: sorted(context_id for notice in notices for context_id in notice['contextIds'])
              == sorted((old_cli, old_tool, old_mcp)), WAIT)
        self.assertEqual(stray(self.db), [])
        gate.release()
        self.reach(working['id'], rec.COMPLETED)
        self.answered(waiting['id'], 'reject_once')
        self.reach(waiting['id'], rec.FAILED)
        self.assertEqual(self.engine.sweep_activity(self.now), 0)  # their runs have just been written
        self.assertEqual(self.engine.sweep_activity(self.now + 31 * DAY), 3)
        self.assertEqual([self.session(context_id) is None for context_id in (recent, waiting['contextId'],
                                                                             working['contextId'], window, saved)],
                         [True, True, True, False, False])
        # Saved by a later turn (--continue --save) is saved too.
        resaved = self.command_session({'key': 'r'})
        self.command_session({'key': 's'}, context_id=resaved, keep=rec.HISTORY)
        aged(self.db, resaved, self.old)
        self.assertEqual(self.engine.sweep_activity(self.now), 0)

    def test_keep_days_sets_the_age_and_zero_keeps_for_ever(self):
        eleven = self.command_session(at=self.now - 11 * DAY)
        nine = self.command_session(at=self.now - 9 * DAY)
        ancient = self.command_session(at=self.now - 3000 * DAY)
        self.set(KEEP_DAYS, 0)
        self.assertEqual(self.engine.sweep_activity(self.now), 0)
        self.assertEqual(self.engine.sweep_activity(self.now + 10000 * DAY), 0)
        self.set(KEEP_DAYS, 10)
        self.assertEqual(self.engine.sweep_activity(self.now), 2)
        self.assertEqual([self.session(context_id) is None for context_id in (eleven, nine, ancient)],
                         [True, False, True])
        for value in (-1, MOST_DAYS + 1, 1.5, True):
            with self.subTest(value=value), self.assertRaises(Exception):
                self.set(KEEP_DAYS, value)

    def test_a_pass_takes_at_most_its_bound_and_the_timer_sweeps_soon_again(self):
        made_ = [self.command_session({'key': str(index)}, at=self.old - index) for index in range(3)]
        with patch.object(sessions_module, 'SWEEP_MOST', 2):
            self.assertEqual(self.engine.sweep_activity(self.now), 2)
            self.assertEqual(sum(self.session(context_id) is not None for context_id in made_), 1)
            self.assertEqual(self.engine.sweep_activity(self.now), 1)
        later = self.command_session({'key': 'later'}, at=self.old)
        calls = []
        with patch.object(sessions_module, 'SWEEP_SECONDS', 3600.0), \
                patch.object(self.engine, 'later', side_effect=lambda delay, function: calls.append(delay)):
            self.engine.start_sweeping(0.0)
            self.assertEqual(calls, [0.0])
            self.engine._sweep_pass()
        self.assertIsNone(self.session(later))
        self.assertEqual(calls, [0.0, 3600.0])  # a pass that found less than its bound: the next a day later

    def test_each_session_is_looked_at_again_just_before_it_is_deleted(self):
        continued = self.command_session({'key': 'a'}, at=self.old - 2)
        moved = made(self.db, 'old-chat', origin='cli', at=self.old - 1)
        taken = self.command_session({'key': 'b'}, at=self.old)
        real, done = self.engine._delete_if, []

        def turn_comes(context_id, still, tell=True):
            if not done:  # between the select and the first turn: one continued, one moved to the history
                done.append(context_id)
                self.reach(self.started('kit_read', {'key': 'c'}, context_id=continued)['id'], rec.COMPLETED)
                self.engine.update_session({'contextId': moved, 'origin': 'window'})
            return real(context_id, still, tell)
        with patch.object(self.engine, '_delete_if', turn_comes):
            self.assertEqual(self.engine.sweep_activity(self.now), 1)
        self.assertEqual(done, [continued])
        self.assertEqual([self.session(context_id) is None for context_id in (continued, moved, taken)],
                         [False, False, True])
        self.assertFalse(self.engine.deleted(continued) or self.engine.deleted(moved))
        # A look that fails leaves the session unmarked, for the next pass and for its next turn.
        failing = self.command_session({'key': 'd'}, at=self.old)
        store, original = self.engine.run_store, self.engine.run_store.stale_sessions

        def looked(before, limit, session_id=None):
            if session_id is not None:
                raise RuntimeError('The look failed on purpose')
            return original(before, limit)
        with patch.object(store, 'stale_sessions', looked), self.assertLogs('src.engine.sessions', logging.ERROR):
            self.assertEqual(self.engine.sweep_activity(self.now), 0)
        self.assertFalse(self.engine.deleted(failing))
        self.reach(self.started('kit_read', {'key': 'e'}, context_id=failing)['id'], rec.COMPLETED)
        aged(self.db, failing, self.old)
        self.assertEqual(self.engine.sweep_activity(self.now), 1)

    def test_a_clock_behind_the_store_and_a_bad_keep_days_sweep_nothing(self):
        old = self.command_session({'key': 'a'}, at=self.old)
        ahead = self.command_session({'key': 'b'}, at=self.now + 3600)  # written by a clock an hour later
        with self.assertLogs('src.engine.sessions', logging.WARNING) as logged:
            self.assertEqual(self.engine.sweep_activity(self.now), 0)
        self.assertEqual(logged.output, ['WARNING:src.engine.sessions:The activity sweep was skipped: the clock is '
                                         'behind what Tureen has written'])
        self.assertIsNotNone(self.session(old))
        self.set(KEEP_DAYS, 10)
        for bad in ('"ten"', str(MOST_DAYS + 1), '-1', 'true', '1.5', 'null'):
            with self.subTest(value=bad):
                with self.db._get_conn() as conn:
                    conn.execute('UPDATE settings SET value=? WHERE key=?', (bad, KEEP_DAYS))
                    conn.commit()
                with self.assertLogs('src.engine.sessions', logging.WARNING):
                    self.assertEqual(self.engine.sweep_activity(self.now + 7200), 0)
                self.assertIsNotNone(self.session(old))
        self.set(KEEP_DAYS, 10)
        self.assertEqual(self.engine.sweep_activity(self.now + 7200), 1)
        self.assertEqual((self.session(old), self.session(ahead) is not None), (None, True))

    def test_the_timer_s_first_pass_sweeps(self):
        old = self.command_session(at=self.old)
        self.engine.start_sweeping(0.0)
        until(lambda: self.session(old) is None, WAIT, 'The timer did not sweep')


class HistoryTests(test_engine.EngineCase):
    """The window's sidebar and its search show the history's sessions alone; `sessions/list` lists by origin."""

    def setUp(self):
        super().setUp()
        db = self.db
        self.window = made(db, 'w-chat', title='Lantern window', at=1000.0)
        self.cli = made(db, 'c-chat', origin='cli', title='Lantern command', at=1001.0)
        self.mcp = made(db, 'm-chat', origin='mcp', title='Lantern client', at=1002.0)
        self.tool = made(db, 'c-tool', kind='tool', origin='cli', title='Lantern tool', at=1003.0)
        self.window_tool = made(db, 'w-tool', kind='tool', title='Lantern tab tool', at=1004.0)
        for session_id in (self.window, self.cli, self.mcp):
            say(db, session_id, f'{session_id}-m', 'A lantern said something')

    def listed(self, params=None):
        return [session['contextId'] for session in self.engine.list_sessions(params or {})['sessions']]

    def test_the_overview_and_its_search_show_the_window_s_sessions_alone(self):
        for query in ('', 'lantern'):
            with self.subTest(query=query):
                overview = self.engine.sessions_overview({'query': query} if query else {})
                shown = [item['contextId'] for section in overview['sections'] for item in section['items']]
                self.assertEqual(shown, [self.window])
        suggestions = self.engine.sessions_overview({'query': 'lan'})['suggestions']
        self.assertEqual([item['title'] for item in suggestions], ['Lantern window'])
        snapshot = history.sidebar_snapshot(self.engine.connections, 'lantern')
        self.assertEqual([row['id'] for rows in snapshot['groups'].values() for row in rows], [self.window])
        hits = self.engine.search_sessions({'query': 'lantern'})['hits']
        self.assertEqual({hit['contextId'] for hit in hits}, {self.window})
        inside = self.engine.search_sessions({'query': 'lantern', 'contextId': self.cli})['hits']
        self.assertEqual([hit['contextId'] for hit in inside], [self.cli])  # find in session, whatever its origin

    def test_clear_history_deletes_the_window_s_sessions_alone(self):
        self.assertEqual(self.engine.delete_all_sessions({})['deleted'], 1)
        self.assertIsNone(self.db.runs.get_session(self.window))
        for context_id in (self.cli, self.mcp, self.tool, self.window_tool):
            self.assertIsNotNone(self.db.runs.get_session(context_id))

    def test_a_listing_by_origin_and_by_kind(self):
        self.assertEqual(self.listed(), [self.mcp, self.cli, self.window])  # as before: listed kinds, every origin
        self.assertEqual(self.listed({'origin': 'window'}), [self.window])
        self.assertEqual(self.listed({'origin': 'cli'}), [self.tool, self.cli])
        self.assertEqual(self.listed({'origin': 'mcp'}), [self.mcp])
        self.assertEqual(self.listed({'kinds': ['tool']}), [self.window_tool, self.tool])
        self.assertEqual(self.listed({'kinds': ['chat'], 'origin': 'cli'}), [self.cli])
        with self.assertRaises(InvalidParamsError):
            self.engine.list_sessions({'kinds': ['generate']})
        with self.assertRaises(InvalidParamsError):
            self.engine.sessions_overview({'kinds': ['tool']})


class CommandTests(Daemon):
    """The commands, against a daemon of the application's kinds and the kit's tools."""

    def run_(self, *argv, stdin=b''):
        """`tureen ARGV` in this process, its standard input `stdin`: (status, standard output, standard error)."""
        stream = io.TextIOWrapper(io.BytesIO(stdin), encoding='utf-8')
        with patch.object(sys, 'stdin', stream):
            return test_cli_run.run(list(argv), **self.options())

    def activity(self, **params) -> list:
        return self.client().list_sessions({'origin': 'cli', **params})['sessions']

    def nothing_left(self):
        """No session of a command is left, and no run."""
        until(lambda: not self.activity() and not self.client().list_sessions({})['sessions'] and not self.tasks(),
              WAIT, 'A session was left')

    def chat_answers(self):
        Path(self.data).mkdir(parents=True, exist_ok=True)
        Path(self.data, 'open').touch()  # the fixture's chat answers at once

    def test_a_command_s_chat_is_in_the_activity_and_with_save_in_the_history(self):
        self.chat_answers()
        status, out, err = self.run_('chat', '--model', 'test', 'Lantern question?')
        self.assertEqual(status, statuses.OK, err)
        found, = self.activity()
        self.assertEqual((found['kind'], found['origin']), ('chat', 'cli'))
        window = self.client()
        overview = window.sessions_overview({})
        self.assertNotIn(found['contextId'], [item['contextId'] for section in overview['sections']
                                              for item in section['items']])
        searched = window.sessions_overview({'query': 'lantern'})
        self.assertEqual([item for section in searched['sections'] for item in section['items']], [])
        self.assertEqual(window.search_sessions({'query': 'lantern'})['hits'], [])
        status, _out, err = self.run_('chat', '--model', 'test', '--save', 'Lantern saved?')
        self.assertEqual(status, statuses.OK, err)
        overview = window.sessions_overview({})
        shown, = [item for section in overview['sections'] for item in section['items']]
        self.assertEqual((shown['kind'], window.get_session({'contextId': shown['contextId']})['origin']),
                         ('chat', 'window'))
        # A turn with --save moves a command's chat to the history.
        status, _out, err = self.run_('chat', '--continue', found['contextId'], '--save', 'And again?')
        self.assertEqual(status, statuses.OK, err)
        self.assertEqual(window.get_session({'contextId': found['contextId']})['origin'], 'window')
        self.assertEqual(self.activity(), [])

    def test_no_log_leaves_nothing_after_a_success_a_failure_and_a_rejection(self):
        for argv, expected in (((('kit_read', '--args', READ_ARGS)), statuses.OK),
                               (('kit_raise',), statuses.FAILED),
                               (('no_such_tool',), statuses.USAGE)):
            with self.subTest(argv=argv):
                status, _out, err = self.run_('tools', 'call', *argv, '--no-log')
                self.assertEqual(status, expected, err)
                self.nothing_left()
        status, _out, err = self.run_('tools', 'call', 'kit_read', '--args', READ_ARGS)
        self.assertEqual(status, statuses.OK, err)
        self.assertEqual(len(self.activity()), 1)  # without it, kept

    def test_no_log_leaves_nothing_after_ctrl_c(self):
        child = Child(self, ['tools', 'call', 'kit_wait', '--json', '--no-log'])
        task_id = RUN_ID.match(child.line()).group(1)
        client = self.client()
        until(lambda: any(row['event']['type'] == ev.TOOL_CALL_END for row in client.read_events({'taskId': task_id})),
              WAIT, 'The call did not start')
        self.assertEqual(len(self.activity()), 1)  # while it runs, it is there
        child.signal(signal.SIGINT)  # the test's own child, by its process id
        status, _out, err = child.wait()
        self.assertEqual((status, err), (statuses.INTERRUPTED, 'tureen: Stopped\n'))
        self.nothing_left()

    def test_no_log_with_continue_and_with_save_are_bad_arguments(self):
        status, _out, err = self.run_('tools', 'call', 'kit_read', '--args', READ_ARGS)
        self.assertEqual(status, statuses.OK, err)
        found, = self.activity()
        status, out, err = self.run_('chat', '--model', 'test', '--continue', found['contextId'], '--no-log', 'Hi')
        self.assertEqual((status, out), (statuses.USAGE, ''))
        self.assertEqual(err, 'tureen: --no-log cannot be given with --continue: it deletes only a session the '
                              'command makes, and that session is there already.\n')
        for argv in (('tools', 'call', 'kit_read', '--args', READ_ARGS), ('chat', '--model', 'test', 'Hi')):
            with self.subTest(argv=argv):
                status, out, err = self.run_(*argv, '--save', '--no-log')
                self.assertEqual((status, out, err),
                                 (statuses.USAGE, '', 'tureen: --save and --no-log cannot be given together.\n'))
        self.assertEqual([session['contextId'] for session in self.activity()], [found['contextId']])
        self.assertEqual(len(self.tasks()), 1)

    def test_with_the_setting_off_nothing_is_kept_unless_saved(self):
        self.client().set_setting({'key': RECORD_COMMANDS, 'value': False})
        status, _out, err = self.run_('tools', 'call', 'kit_read', '--args', READ_ARGS)
        self.assertEqual(status, statuses.OK, err)
        self.nothing_left()
        status, _out, err = self.run_('tools', 'call', 'kit_read', '--args', READ_ARGS, '--save')
        self.assertEqual(status, statuses.OK, err)
        saved, = self.client().list_sessions({'origin': 'window', 'kinds': ['tool']})['sessions']
        self.assertEqual(saved['kind'], 'tool')

    def test_clear_history_leaves_a_command_s_chat_and_its_working_run(self):
        self.chat_answers()
        for argv in (('chat', '--model', 'test', '--save', 'In the history'), ('chat', '--model', 'test', 'Done')):
            status, _out, err = self.run_(*argv)
            self.assertEqual(status, statuses.OK, err)
        Path(self.data, 'open').unlink()  # the next chat waits at its gate
        child = Child(self, ['chat', '--model', 'test', '--json', 'Working'])
        task_id = RUN_ID.match(child.line()).group(1)
        before = reply_begun(child)
        window = self.client()
        self.assertEqual(window.delete_all_sessions({})['deleted'], 1)
        self.assertEqual(window.get_task({'id': task_id})['status']['state'], rec.WORKING)
        self.assertEqual(len(self.activity()), 2)
        self.chat_answers()
        status, out, err = child.wait()
        self.assertEqual(status, statuses.OK, err)
        self.assertEqual(json.loads((before + out).splitlines()[-1])['outcome']['type'], 'success')
        self.assertEqual(window.get_task({'id': task_id})['status']['state'], rec.COMPLETED)

    def test_the_plain_calls_take_neither_option(self):
        for argv in (('hosts', 'list'), ('tools', 'list')):
            for option in ('--save', '--no-log'):
                with self.subTest(argv=argv, option=option):
                    status, out, _err = self.run_(*argv, option)
                    self.assertEqual((status, out), (statuses.USAGE, ''))
