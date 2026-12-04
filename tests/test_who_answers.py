"""Who may answer a waiting run (decision 12 of step 4), and who can be told of its question (PM7): a window, or the
very connection that started the run; anyone else is refused `notYours` and the question stays open, its generation
as it was. Each test runs in process, with holders as the server makes them (`EngineService.attached`), and over a
real socket, with a connection for each client; an `mcp` caller is in process in both, since no connection may say
it is one (the daemon gives the profile through its door, WP-131), and MCP, which the door speaks, has no way to answer
a run or to send `askWindow`: there those engine calls are unknown methods (`test_mcp_door`). Every wait has a
deadline."""
import os
import shutil
import tempfile
import uuid

import engine_kind as kit
from engine_kind import Gate, safe_point, until
from src.engine import events as ev
from src.engine import names
from src.engine import records as rec
from src.engine.calls import EngineService
from src.engine.client import EngineClient
from src.engine.connection import Connection, hello
from src.engine.errors import ClientNotPermittedError, InvalidParamsError
from src.engine.server import Server
from test_engine import TOOL, EngineCase, answer, asking, finishing, user


# The profile each kind sends with, `mcp` the daemon's own (`names.MCP`).
PROFILES = {**names.CLIENT_KINDS, names.MCP: names.MCP}


class InProcess:
    """A client as the server makes one: a holder of its kind, given with each call that sends, let go as it
    closes."""

    def __init__(self, engine, kind):
        self.engine, self.kind = engine, kind
        self.holder = engine.holder(kind)

    def send(self, params):
        return self.engine.send(params, PROFILES[self.kind], self.holder)

    def close(self):
        self.engine.let_go(self.holder)


class OverSocket:
    """A client on its own connection to a server of the same engine."""

    def __init__(self, path, kind):
        self.client = EngineClient(Connection.open(path, hello('test', '0', kind)))

    def send(self, params):
        return self.client.send(params)

    def close(self):
        self.client.close()


class WhoAnswersCase(EngineCase):
    mode = 'process'

    def setUp(self):
        self.marked = False
        self.clients: list = []
        super().setUp()
        self.addCleanup(self.close_all)
        if self.mode == 'socket':
            self.serve()

    def serve(self):
        """A server of the engine as it now is, on a socket in a short temporary folder."""
        folder = tempfile.mkdtemp(prefix='tw')
        self.addCleanup(shutil.rmtree, folder, True)
        self.path = os.path.join(folder, 's')
        server = Server(self.path, EngineService(self.engine, f'unix:{self.path}', '0.0-test'),
                        marks=lambda _sock: self.marked).start()
        self.addCleanup(server.stop)

    def close_all(self):
        for client in self.clients:
            try:
                client.close()
            except Exception:
                pass

    def connect(self, kind):
        over = self.mode == 'socket' and kind != names.MCP
        made = OverSocket(self.path, kind) if over else InProcess(self.engine, kind)
        self.clients.append(made)
        return made

    def started_by(self, client, stretches, **fields):
        context_id = str(uuid.uuid4())
        self.kinds['tool'].script(context_id, stretches)
        return client.send(rec.send_params(user(context_id=context_id), {**TOOL, **fields}))['id']

    def waiting(self, client, reason=ev.QUESTION, **fields):
        task_id = self.started_by(client, [[asking((reason, 'Which?'))], [finishing]], **fields)
        task = self.reach(task_id, *rec.WAITING)
        return task_id, task, self.stored(task_id)[-1][1]['outcome']['interrupts']

    def refused(self, client, task_id, entries, generation):
        with self.assertRaises(ClientNotPermittedError) as raised:
            client.send(answer(task_id, entries, generation))
        self.assertEqual(raised.exception.data, {'reason': names.NOT_YOURS})
        task = self.task(task_id)
        self.assertEqual(task['generation'], str(generation))
        self.assertIn(task['status']['state'], rec.WAITING)


class WhoAnswersTests(WhoAnswersCase):

    def test_each_kind_of_answer_is_taken_from_the_starter_and_refused_to_another_command(self):
        payloads = {ev.APPROVAL: 'allow_once', ev.LIMIT: 'more', ev.QUESTION: {'hostId': 'a41d', 'model': 'm'}}
        for reason, payload in payloads.items():
            with self.subTest(reason=reason):
                starter, other = self.connect('command'), self.connect('command')
                task_id, task, asked = self.waiting(starter, reason, canAnswer=True)
                entries = [ev.resume_entry(asked[0]['id'], payload=payload)]
                self.refused(other, task_id, entries, int(task['generation']))
                for client in (self.connect('mcp'), self.connect('search')):
                    self.refused(client, task_id, entries, int(task['generation']))
                starter.send(answer(task_id, entries, int(task['generation'])))
                self.reach(task_id, rec.COMPLETED)

    def test_the_pause_s_continue_is_taken_from_a_window_and_refused_to_another_command(self):
        starter, other, window = self.connect('command'), self.connect('command'), self.connect('window')
        gate = Gate()
        task_id = self.started_by(starter, [[gate, safe_point, finishing], [finishing]])
        gate.wait_reached()
        self.engine.pause({'taskId': task_id})
        gate.open()
        task = self.reach(task_id, rec.INPUT_REQUIRED)
        asked = self.stored(task_id)[-1][1]['outcome']['interrupts']
        self.assertEqual(asked[0]['reason'], ev.PAUSED)
        entries = [ev.resume_entry(asked[0]['id'])]
        self.refused(other, task_id, entries, int(task['generation']))
        window.send(answer(task_id, entries, int(task['generation'])))
        self.reach(task_id, rec.COMPLETED)

    def test_a_window_answers_a_command_s_run(self):
        starter, window = self.connect('command'), self.connect('window')
        task_id, task, asked = self.waiting(starter, askWindow=True)
        window.send(answer(task_id, [ev.resume_entry(asked[0]['id'], payload='yes')], int(task['generation'])))
        self.reach(task_id, rec.COMPLETED)

    def test_an_outside_client_s_run_is_answered_by_a_window_alone_not_by_its_own_connection(self):
        starter, command, window = self.connect('mcp'), self.connect('command'), self.connect('window')
        task_id, task, asked = self.waiting(starter, ev.APPROVAL)
        entries = [ev.resume_entry(asked[0]['id'], payload='allow_once')]
        for client in (starter, command, self.connect('mcp')):
            self.refused(client, task_id, entries, int(task['generation']))
        window.send(answer(task_id, entries, int(task['generation'])))
        self.reach(task_id, rec.COMPLETED)

    def test_ask_window_is_a_command_s_alone(self):
        for kind in ('window', 'mcp'):
            with self.subTest(kind=kind), self.assertRaises(InvalidParamsError):
                self.started_by(self.connect(kind), [[finishing]], askWindow=True)

    def test_a_command_answers_a_window_s_run_only_when_it_started_it(self):
        window, command = self.connect('window'), self.connect('command')
        task_id, task, asked = self.waiting(window)
        self.refused(command, task_id, [ev.resume_entry(asked[0]['id'])], int(task['generation']))
        window.send(answer(task_id, [ev.resume_entry(asked[0]['id'])], int(task['generation'])))
        self.reach(task_id, rec.COMPLETED)

    def test_once_the_starter_has_closed_only_a_window_may_answer(self):
        starter, window = self.connect('command'), self.connect('window')
        task_id, task, asked = self.waiting(starter, canAnswer=True)
        starter.close()
        until(lambda: not self.engine.starter_here(task_id))
        again = self.connect('command')
        self.refused(again, task_id, [ev.resume_entry(asked[0]['id'])], int(task['generation']))
        window.send(answer(task_id, [ev.resume_entry(asked[0]['id'])], int(task['generation'])))
        self.reach(task_id, rec.COMPLETED)

    def test_after_a_restart_only_a_window_may_answer(self):
        starter = self.connect('command')
        task_id, task, asked = self.waiting(starter, canAnswer=True)
        self.restart()
        if self.mode == 'socket':
            self.serve()
        command, window = self.connect('command'), self.connect('window')
        self.assertFalse(self.engine.starter_here(task_id))
        self.refused(command, task_id, [ev.resume_entry(asked[0]['id'])], int(task['generation']))
        window.send(answer(task_id, [ev.resume_entry(asked[0]['id'])], int(task['generation'])))
        self.reach(task_id, rec.COMPLETED)

    def test_a_marked_window_is_refused_as_marked_and_the_question_stays_open(self):
        if self.mode != 'socket':
            self.skipTest('A mark is a connection\'s: in process there is none')
        window = self.connect('window')
        task_id, task, asked = self.waiting(window)
        self.marked = True
        marked = self.connect('window')
        with self.assertRaises(ClientNotPermittedError) as raised:
            marked.send(answer(task_id, [ev.resume_entry(asked[0]['id'])], int(task['generation'])))
        self.assertEqual(raised.exception.data, {'reason': names.MARKED})
        self.assertEqual(self.task(task_id)['generation'], task['generation'])
        window.send(answer(task_id, [ev.resume_entry(asked[0]['id'])], int(task['generation'])))
        self.reach(task_id, rec.COMPLETED)

    def test_steering_cancelling_and_pausing_are_not_narrowed(self):
        starter, other = self.connect('command'), self.connect('command')
        gate = Gate()
        task_id = self.started_by(starter, [[gate, safe_point, finishing], [finishing]])
        gate.wait_reached()
        steering = rec.message(str(uuid.uuid4()), rec.ROLE_USER, [rec.text_part('Also this')], task_id=task_id)
        other.send(rec.send_params(steering))
        calls = other.client if self.mode == 'socket' else self.engine
        calls.pause({'taskId': task_id})
        gate.open()
        self.reach(task_id, rec.INPUT_REQUIRED)
        calls.cancel_task({'id': task_id})
        self.reach(task_id, rec.CANCELED)


class InProcessTests(WhoAnswersCase):
    """A caller in process has no connection: it is what its profile says (`names.IN_PROCESS_KINDS`)."""

    def test_a_caller_in_process_answers_what_was_started_in_process_and_no_connection_s(self):
        context_id = str(uuid.uuid4())
        self.kinds['tool'].script(context_id, [[asking((ev.QUESTION, 'Which?'))], [finishing]])
        task = self.engine.send(rec.send_params(user(context_id=context_id), {**TOOL, 'canAnswer': True}), 'cli')
        task = self.reach(task['id'], *rec.WAITING)
        asked = self.stored(task['id'])[-1][1]['outcome']['interrupts']
        entries = [ev.resume_entry(asked[0]['id'])]
        self.refused(self.connect('command'), task['id'], entries, int(task['generation']))
        self.engine.send(answer(task['id'], entries, int(task['generation'])), 'cli')
        self.reach(task['id'], rec.COMPLETED)

    def test_a_caller_of_the_tab_profile_is_a_window_and_one_of_the_cli_profile_nobody_s_starter(self):
        task_id, task, asked = self.waiting(self.connect('command'), canAnswer=True)
        entries = [ev.resume_entry(asked[0]['id'])]
        for profile in ('cli', 'mcp'):
            with self.subTest(profile=profile), self.assertRaises(ClientNotPermittedError) as raised:
                self.engine.send(answer(task_id, entries, int(task['generation'])), profile)
            self.assertEqual(raised.exception.data, {'reason': names.NOT_YOURS})
        self.engine.send(answer(task_id, entries, int(task['generation'])))
        self.reach(task_id, rec.COMPLETED)

    def test_a_run_started_in_process_counts_its_starter_as_here(self):
        task_id = self.start([[asking((ev.QUESTION, 'Which?'))], [finishing]])['id']
        self.reach(task_id, *rec.WAITING)
        self.assertTrue(self.engine.starter_here(task_id))


class ReachableTests(WhoAnswersCase):
    """With a notifier (a daemon's), a question nobody can be told of is closed at once, unanswered."""

    def setUp(self):
        super().setUp()
        self.told = []
        self.notifies = False
        self.engine.notifier = lambda task_id: (self.told.append(task_id), self.notifies)[1]

    def closed_at_once(self, task_id):
        task = self.reach(task_id, rec.COMPLETED)
        started = [event for _s, event in self.stored(task_id) if event['type'] == ev.RUN_STARTED][-1]
        entries = started['input']['resume']
        self.assertEqual([entry['status'] for entry in entries], [ev.CANCELLED])
        self.assertEqual(entries[0]['metadata'][ev.TUREEN], {'unattended': True})
        return task

    def test_with_nobody_attached_who_may_answer_the_question_is_closed_at_once(self):
        starter = self.connect('command')
        task_id = self.started_by(starter, [[asking((ev.QUESTION, 'Which?'))], [finishing]], askWindow=True)
        self.closed_at_once(task_id)
        self.assertIn(task_id, self.told)

    def test_a_notification_sent_keeps_it_open(self):
        self.notifies = True
        starter = self.connect('command')
        task_id = self.started_by(starter, [[asking((ev.QUESTION, 'Which?'))], [finishing]], askWindow=True)
        self.reach(task_id, rec.INPUT_REQUIRED)
        self.assertEqual(self.told, [task_id])
        self.assertTrue(self.engine.held_by_questions(0.0))

    def test_a_window_attached_keeps_it_open_until_it_closes(self):
        window, starter = self.connect('window'), self.connect('command')
        task_id = self.started_by(starter, [[asking((ev.QUESTION, 'Which?'))], [finishing]], askWindow=True)
        self.reach(task_id, rec.INPUT_REQUIRED)
        self.assertEqual(self.told, [])
        window.close()
        self.closed_at_once(task_id)

    def test_a_starter_that_answers_keeps_it_open_and_one_that_only_waits_for_a_window_does_not(self):
        starter = self.connect('command')
        task_id = self.started_by(starter, [[asking((ev.QUESTION, 'Which?'))], [finishing]], canAnswer=True)
        self.reach(task_id, rec.INPUT_REQUIRED)
        self.assertEqual(self.told, [])
        starter.close()
        self.closed_at_once(task_id)

    def test_an_outside_client_s_connection_is_nobody_to_tell_and_a_notification_keeps_it_open(self):
        starter = self.connect('mcp')
        task_id = self.started_by(starter, [[asking((ev.APPROVAL, 'Allow?'))], [finishing]])
        self.closed_at_once(task_id)
        self.assertIn(task_id, self.told)
        self.notifies = True
        task_id = self.started_by(starter, [[asking((ev.APPROVAL, 'Allow?'))], [finishing]])
        self.reach(task_id, rec.AUTH_REQUIRED)
        self.assertEqual(self.told[-1], task_id)

    def test_a_window_attached_is_a_person_to_ask_until_it_closes(self):
        self.assertFalse(self.engine.window_reachable())
        self.connect('command')
        self.assertFalse(self.engine.window_reachable())
        window = self.connect('window')
        until(lambda: self.engine.window_reachable())
        window.close()
        until(lambda: not self.engine.window_reachable())
        self.engine.teller = lambda: True
        self.assertTrue(self.engine.window_reachable())

    def test_a_question_with_no_expiry_is_never_closed_and_holds_the_daemon_for_the_wait(self):
        starter = self.connect('command')
        no_expiry = kit.returns(lambda c: c.ask([c.interrupt(ev.QUESTION, 'Which?', expires=False)]))
        task_id = self.started_by(starter, [[no_expiry], [finishing]])
        self.reach(task_id, rec.INPUT_REQUIRED)
        until(lambda: self.engine.idle)  # the stretch has ended asking: its question is held (`arm`)
        starter.close()
        until(lambda: not self.engine._attached)
        self.assertEqual(self.state(task_id), rec.INPUT_REQUIRED)
        wait = self.db.runs.get_run(task_id)['request']['settings']['approval.wait_seconds']['value']
        self.assertTrue(self.engine.held_by_questions(wait - 1.0))
        self.assertFalse(self.engine.held_by_questions(wait + 1.0))

    def test_an_answered_question_holds_nothing(self):
        window = self.connect('window')
        task_id, task, asked = self.waiting(window)
        self.assertTrue(self.engine.held_by_questions(0.0))
        window.send(answer(task_id, [ev.resume_entry(asked[0]['id'])], int(task['generation'])))
        self.reach(task_id, rec.COMPLETED)
        until(lambda: not self.engine.held_by_questions(0.0))


class InSocket:
    mode = 'socket'


for _case in (WhoAnswersTests, ReachableTests):
    _twin = type(_case.__name__ + 'OverSocket', (InSocket, _case), {'__module__': __name__})
    globals()[_twin.__name__] = _twin
del _case, _twin
