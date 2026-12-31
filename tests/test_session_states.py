"""The states of sessions (step 23, WP-435, `session_states`), over the scripted kind, with no host and no display. In both
forms of the engine: a session's state from its newest run and from whether what came of it was read, in every call that gives
a session; a queued run, with how many begin before it; a project's counts; and what asks for a look, wherever it is. Over the
store alone: a compact, a run the daemon's end cut off, the upgrade of version 57, and that the queries walk no table. Every
wait has a deadline."""
import json
import uuid
from unittest.mock import patch

import engine_modes
import test_engine
from engine_kind import Gate, raises, safe_point, until
from src import history, model_conversation, session_states
from src.engine import events as ev
from src.engine import names, own
from src.engine import records as rec
from src.engine.errors import ClientNotPermittedError, InvalidParamsError
from test_engine import answer, asking, finishing, user
from test_mcp_door import DoorCase
from test_project_calls import AGENT, CHAT, ProjectCase

ASKS = asking(('confirmation', 'Go on?'))
WAITING, PAUSED, WORKING, QUEUED, FAILED, FINISHED = names.SESSION_STATES


class StateCase(ProjectCase):
    def in_state(self, context_id, state):
        """The session has this state in every call that gives a session."""
        until(lambda: self.session(context_id)['state'] == state, message=f'not {state}')
        overview = self.call('sessions_overview')
        rows = {row['contextId']: row for shown in (*(section['items'] for section in overview['sections'] if section['name'] != 'drafts'),
                                                    *(group['sessions'] for group in overview['projects'])) for row in shown}
        listed = {row['contextId']: row for row in self.call('list_sessions')['sessions']}
        self.assertEqual([found[context_id]['state'] for found in (rows, listed)], [state, state])

    def again(self, context_id, stretches, record=AGENT):
        """Another run in the session."""
        self.kinds[record['kind']].script(context_id, stretches)
        return self.engine.send(rec.send_params(user('More', context_id), record))

    def seen(self, context_id):
        return self.call('session_seen', {'contextId': context_id})['changed']

    def pause(self, task_id):
        self.engine.pause({'taskId': task_id})

    def held(self, project_id=None, count=1, last=finishing):
        """That many runs at work until their gates open: `(task, gate)` each."""
        made = []
        for _number in range(count):
            gate = Gate()
            made.append((self.begin([[gate, safe_point, last], [finishing]], project_id), gate))
        for _task, gate in made:
            gate.wait_reached()
        return made


class SessionStateTests(StateCase):
    def test_a_session_has_the_state_its_newest_run_makes_of_it(self):
        (task, gate), = self.held(last=ASKS)
        context_id = task['contextId']
        self.in_state(context_id, WORKING)
        gate.open()
        self.in_state(context_id, WAITING)
        asked = self.stored(task['id'])[-1][1]['outcome']['interrupts'][0]['id']
        self.engine.send(answer(task['id'], [{'interruptId': asked, 'status': 'resolved', 'payload': True}]))
        self.in_state(context_id, FINISHED)
        self.assertTrue(self.seen(context_id))
        self.in_state(context_id, None)

    def test_a_paused_run_is_paused_and_does_not_wait_for_the_person(self):
        project = self.put(name='Heron')['id']
        (task, gate), = self.held(project)
        self.pause(task['id'])
        gate.open()
        self.in_state(task['contextId'], PAUSED)
        self.assertEqual(self.state(task['id']), rec.INPUT_REQUIRED)
        found = self.call('get_project', {'id': project})
        self.assertEqual((found['waiting'], found['working']), (0, 0))
        self.assertEqual(self.call('sessions_attention')['sessions'], [])
        run, = self.db.projects.unfinished(project)
        self.assertEqual(run['paused'], 1)
        asked = self.stored(task['id'])[-1][1]['outcome']['interrupts'][0]['id']
        self.engine.send(answer(task['id'], [{'interruptId': asked, 'status': 'resolved', 'payload': {}}]))
        self.in_state(task['contextId'], FINISHED)

    def test_a_failed_run_is_failed_until_it_is_seen_with_nothing_else_at_work(self):
        task = self.begin([[raises(RuntimeError('it broke'))]])
        context_id = task['contextId']
        self.in_state(context_id, FAILED)
        notices, marker = [], {'contextIds': ['marker']}
        self.engine.listen_sessions(notices.append)
        self.engine._sessions_changed(['before'])
        until(lambda: {'contextIds': ['before']} in notices, message='nothing is told')
        self.assertTrue(self.seen(context_id))
        self.in_state(context_id, None)
        self.assertFalse(self.seen(context_id))  # read already: nothing is written or told
        self.assertFalse(self.seen('gone'))
        # All that was told of the session between a change made before it was seen and one made after.
        self.engine._sessions_changed(['marker'])
        until(lambda: marker in notices, message='the marker was not told')
        told = notices[notices.index({'contextIds': ['before']}):notices.index(marker)]
        self.assertEqual([each for each in told if context_id in each['contextIds']], [{'contextIds': [context_id]}])
        self.again(context_id, [[raises(RuntimeError('again'))]])
        self.in_state(context_id, FAILED)

    def test_a_new_run_after_a_failed_one_says_the_state_alone(self):
        context_id = self.begin([[raises(RuntimeError('it broke'))]])['contextId']
        self.in_state(context_id, FAILED)
        gate = Gate()
        task = self.again(context_id, [[gate, safe_point, finishing]])
        gate.wait_reached()
        self.in_state(context_id, WORKING)
        self.assertFalse(self.seen(context_id))  # a run at work is not read
        self.engine.cancel_task({'id': task['id']})
        self.in_state(context_id, None)  # stopped: the person's own doing, and the failed one is not the newest

    def test_a_run_seen_before_it_ended_is_not_read_as_it_ends(self):
        (task, gate), = self.held()
        self.assertFalse(self.seen(task['contextId']))
        gate.open()
        self.in_state(task['contextId'], FINISHED)

    def test_a_queued_run_says_how_many_begin_before_it(self):
        self.assertEqual(self.runtime.engine.max_running, 4)
        project = self.put(name='Heron')['id']
        held = self.held(project, 4)
        queued = [self.begin([[finishing]], project) for _number in range(3)]
        for ahead, task in enumerate(queued):
            self.in_state(task['contextId'], QUEUED)
            self.assertEqual(self.session(task['contextId'])['ahead'], ahead)
        self.assertNotIn('ahead', self.session(held[0][0]['contextId']))
        self.assertEqual([(row['waiting'], row['working']) for row in self.call('list_projects')['projects']], [(0, 7)])
        found = self.call('sessions_attention')
        self.assertEqual([(row['contextId'], row['state'], row['taskId'], row['projectId']) for row in found['sessions']],
                         [(task['contextId'], state, task['id'], project) for state, tasks in (
                             (WORKING, [task for task, _gate in held]), (QUEUED, queued)) for task in tasks])
        self.assertEqual((found['waiting'], found['failed'], found['working'], found['more']), (0, 0, 7, False))
        self.engine.cancel_task({'id': queued[0]['id']})
        until(lambda: self.session(queued[1]['contextId']).get('ahead') == 0)
        for _task, gate in held:
            gate.open()
        for task in queued[1:]:
            self.in_state(task['contextId'], FINISHED)

    def test_a_project_counts_what_waits_and_what_works(self):
        projects = [self.put(name=f'Project {number}')['id'] for number in range(3)]
        waits = self.begin([[ASKS]], projects[0])
        self.held(projects[0])
        self.held(projects[1])
        self.begin([[finishing]], projects[2])
        self.held()  # in no project
        self.in_state(waits['contextId'], WAITING)
        self.call('put_project', {'id': projects[0], 'archived': True})
        self.assertEqual({row['id']: (row['waiting'], row['working']) for row in self.call('list_projects')['projects']},
                         {projects[0]: (1, 1), projects[1]: (0, 1), projects[2]: (0, 0)})
        self.move(waits['contextId'], projects[1])  # counted where the session is, not where its run began
        self.assertEqual(self.call('get_project', {'id': projects[1]})['waiting'], 1)

    def test_what_asks_for_a_look_is_given_wherever_it_is_in_order(self):
        archived = self.put(name='Old')['id']
        failed = self.begin([[raises(RuntimeError('it broke'))]], record=CHAT)
        self.in_state(failed['contextId'], FAILED)
        first = self.begin([[ASKS]], archived)
        self.in_state(first['contextId'], WAITING)
        self.call('put_project', {'id': archived, 'archived': True})
        second = self.begin([[ASKS]])
        self.in_state(second['contextId'], WAITING)
        (work, _gate), = self.held()
        done = self.begin([[finishing]])
        self.in_state(done['contextId'], FINISHED)
        found = self.call('sessions_attention')
        self.assertEqual([(row['contextId'], row['state'], row['projectId']) for row in found['sessions']],
                         [(first['contextId'], WAITING, archived), (second['contextId'], WAITING, None),
                          (failed['contextId'], FAILED, None), (work['contextId'], WORKING, None)])
        self.assertEqual((found['waiting'], found['failed'], found['working'], found['more']), (2, 1, 1, False))
        self.assertEqual({key: found['sessions'][2][key] for key in ('kind', 'origin', 'taskId')},
                         {'kind': 'chat', 'origin': 'window', 'taskId': failed['id']})
        with patch.object(session_states, 'MOST', 2):
            some = session_states.attention(self.db.connections, 2)
        self.assertEqual(([row['id'] for row in some['sessions']], some['more'], some['waiting'], some['failed'], some['working']),
                         ([first['contextId'], second['contextId']], True, 2, 1, 1))

    def test_a_projects_sessions_are_listed_by_their_states(self):
        project = self.put(name='Heron')['id']
        waits, done = self.begin([[ASKS]], project), self.begin([[finishing]], project)
        failed = self.begin([[raises(RuntimeError('it broke'))]], project)
        for task, state in ((waits, WAITING), (done, FINISHED), (failed, FAILED)):
            self.in_state(task['contextId'], state)

        def listed(*states):
            found, cursor = [], None
            while True:
                page = self.call('list_sessions', {'projectId': project, 'states': list(states), 'limit': 1,
                                                   **({'cursor': cursor} if cursor else {})})
                found += [row['contextId'] for row in page['sessions']]
                cursor = page.get('nextCursor')
                if cursor is None:
                    return found
        self.assertEqual(listed(WAITING, FAILED), [failed['contextId'], waits['contextId']])
        self.assertEqual(listed(None), [])
        self.seen(done['contextId'])
        self.assertEqual((listed(None), listed(FINISHED)), ([done['contextId']], []))
        with self.assertRaises(InvalidParamsError):
            self.engine.list_sessions({'states': [WAITING]})


class WhoMayTests(DoorCase):
    """Over the socket alone: what each kind of client may do."""

    def test_a_command_reads_the_state_and_only_the_window_marks_a_session_read_or_asks_what_wants_a_look(self):
        window, command = self.client('window'), self.client('command')
        self.marked = True
        marked = self.client('command')
        self.marked = False
        context_id = self.start([[raises(RuntimeError('it broke'))]], AGENT)['contextId']
        for client in (window, command, marked):
            until(lambda client=client: client.get_session({'contextId': context_id})['state'] == FAILED)
        for client in (command, marked):
            for ask in (lambda client=client: client.session_seen({'contextId': context_id}),
                        lambda client=client: client.sessions_attention()):
                with self.assertRaises(ClientNotPermittedError):
                    ask()
        self.assertEqual(command.get_session({'contextId': context_id})['state'], FAILED)
        self.assertEqual(len(window.sessions_attention()['sessions']), 1)
        self.assertEqual(window.session_seen({'contextId': context_id}), {'changed': True})
        door = self.door()
        for method, params in (('sessions/seen', {'contextId': context_id}), ('sessions/attention', {})):
            self.assertEqual(door.ask(method, params)['error']['code'], -32601)


class StoreTests(test_engine.EngineCase):
    """Rows written as they stand, and what is made of them."""

    def row(self, state, ended=None, kind='agent', run='agent', origin='window', request=None, session=None, ordinal=1, at=100.0):
        """A run in this state, in a new session or in `session`; the session's id."""
        with self.db._get_conn() as conn:
            if session is None:
                session = str(uuid.uuid4())
                conn.execute('INSERT INTO sessions(id,kind,title,origin,created_at,updated_at) VALUES (?,?,?,?,1,1)',
                             (session, kind, 'T', origin))
            conn.execute('INSERT INTO runs(id,session_id,ordinal,kind,state,request,created_at,updated_at,finished_at) '
                         'VALUES (?,?,?,?,?,?,?,?,?)', (str(uuid.uuid4()), session, ordinal, run, state,
                                                        json.dumps(request or {}), at, at, ended))
            conn.commit()
        return session

    def asked(self, session, *interrupts):
        """The session's run ended its stretch with these interrupts."""
        with self.db._get_conn() as conn:
            run, = conn.execute('SELECT id FROM runs WHERE session_id=?', (session,)).fetchone()
            conn.execute('INSERT INTO run_events(session_id,ordinal,sequence,stretch_id,type,at,event) VALUES (?,1,1,?,?,100,?)',
                         (session, run, ev.RUN_FINISHED, json.dumps(
                             {'type': ev.RUN_FINISHED, 'outcome': ev.interrupted(interrupts)})))
            conn.execute('UPDATE runs SET last_sequence=1 WHERE id=?', (run,))
            conn.commit()

    def state_of(self, session):
        with self.db._get_conn() as conn:
            return session_states.states_of(conn, [session])[session]

    def test_each_state_of_the_newest_run_and_whether_it_was_seen(self):
        for state, before, after in (
                (rec.SUBMITTED, QUEUED, QUEUED), (rec.WORKING, WORKING, WORKING), (rec.INPUT_REQUIRED, WAITING, WAITING),
                (rec.AUTH_REQUIRED, WAITING, WAITING), (rec.COMPLETED, FINISHED, None), (rec.FAILED, FAILED, None),
                (rec.REJECTED, FAILED, None), (rec.CANCELED, None, None)):
            with self.subTest(state=state):
                session = self.row(state, 200.0 if state in rec.TERMINAL else None)
                self.assertEqual(self.state_of(session), before)
                self.assertEqual(session_states.see(self.db.connections, session, 150.0), before != after)
                self.assertEqual(self.state_of(session), after)  # also by a clock that went back since it ended
        with self.db._get_conn() as conn:
            self.assertEqual(session_states.states_of(conn, ['gone']), {})

    def test_a_pause_is_the_persons_own_and_a_turn_to_retry_or_a_question_beside_it_waits(self):
        pause = ev.interrupt('p', ev.PAUSED)
        retry = ev.interrupt('r', ev.PAUSED, 'The host is gone',
                             options=[ev.permission_option(model_conversation.RETRY, 'Retry turn', ev.ALLOW_ONCE)])
        question = ev.interrupt('q', ev.QUESTION, 'Which one?')
        project = self.db.projects.put({'name': 'Heron'})[0]['id']
        waiting = []
        for at, (interrupts, state) in enumerate((((pause,), PAUSED), ((retry,), WAITING), ((pause, question), WAITING),
                                                  ((question, pause), WAITING), ((pause, retry), WAITING))):
            with self.subTest(interrupts=interrupts):
                session = self.row(rec.INPUT_REQUIRED, kind='conversation', run='conversation', at=100.0 + at)
                self.asked(session, *interrupts)
                self.db.projects.move(session, project)
                self.assertEqual(self.state_of(session), state)
                waiting += [session] if state == WAITING else []
        self.assertEqual(self.db.projects.get(project)['waiting'], 4)
        found = session_states.attention(self.db.connections)
        self.assertEqual(([row['id'] for row in found['sessions']], found['waiting']), (waiting, 4))

    def test_the_states_are_as_they_were_after_the_daemon_starts_again(self):
        asks, fails, done, read = (self.start([stretch], AGENT) for stretch in (
            [ASKS], [raises(RuntimeError('it broke'))], [finishing], [finishing]))
        gate = Gate()
        paused = self.start([[gate, safe_point, finishing], [finishing]], AGENT)
        gate.wait_reached()
        self.engine.pause({'taskId': paused['id']})
        gate.open()
        states = {asks['contextId']: WAITING, fails['contextId']: FAILED, done['contextId']: FINISHED, read['contextId']: FINISHED,
                  paused['contextId']: PAUSED}
        for session, state in states.items():
            until(lambda: self.state_of(session) == state, message=f'not {state}')
        self.engine.session_seen({'contextId': read['contextId']})
        states[read['contextId']] = None
        self.restart()
        rows = {row['contextId']: row['state'] for row in self.engine.list_sessions({})['sessions']}
        self.assertEqual(rows, states)
        self.assertEqual([row['contextId'] for row in self.engine.sessions_attention()['sessions']],
                         [asks['contextId'], fails['contextId']])

    def test_a_compact_counts_while_it_is_made_and_the_run_before_it_after(self):
        session = self.row(rec.FAILED, 200.0)
        self.row(rec.WORKING, run=rec.COMPACT, session=session, ordinal=2)
        self.assertEqual(self.state_of(session), WORKING)
        with self.db._get_conn() as conn:
            conn.execute('UPDATE runs SET state=?, finished_at=300 WHERE session_id=? AND ordinal=2', (rec.COMPLETED, session))
            conn.commit()
        self.assertEqual(self.state_of(session), FAILED)

    def test_a_run_the_daemon_s_end_cut_off_is_a_failed_one(self):
        for state in (rec.WORKING, rec.SUBMITTED):
            with self.subTest(state=state):
                task = self.start([[Gate()]], AGENT) if state == rec.WORKING else None
                session = task['contextId'] if task else self.row(state)
                if task:
                    self.reach(task['id'], rec.WORKING)
                self.db.runs.close_interrupted()
                self.assertEqual(self.state_of(session), FAILED)

    def test_a_command_s_and_an_outside_client_s_run_ask_for_a_look_only_where_a_window_answers(self):
        listed = [self.row(rec.INPUT_REQUIRED, at=float(at), **fields) for at, fields in enumerate((
            {'origin': 'cli', 'request': {'profile': 'cli', 'askWindow': True}},
            {'origin': 'mcp', 'kind': 'tool', 'run': 'tool', 'request': {'profile': 'mcp'}},
            {'origin': 'window', 'request': {'profile': 'agent'}}))]
        for fields in ({'origin': 'cli', 'request': {'profile': 'cli'}},
                       {'origin': 'mcp', 'request': {'profile': 'mcp', 'askClient': True}},
                       {'origin': 'quick', 'kind': 'chat'}):
            self.row(rec.INPUT_REQUIRED, **fields)
        for state, ended in ((rec.WORKING, None), (rec.FAILED, 200.0)):
            for origin in ('cli', 'mcp', 'quick'):
                self.row(state, ended, origin=origin)
        found = session_states.attention(self.db.connections)
        self.assertEqual([(row['id'], row['origin'], row['state']) for row in found['sessions']],
                         [(session, origin, WAITING) for session, origin in zip(listed, ('cli', 'mcp', 'window'))])
        self.assertEqual((found['waiting'], found['failed'], found['working']), (3, 0, 0))
        own.result('sessions/attention', self.engine.sessions_attention())

    def test_those_that_failed_are_all_counted_until_they_are_read_however_many_are_given(self):
        sessions = [self.row(state, 200.0 + at) for at, state in enumerate((rec.FAILED, rec.REJECTED, rec.FAILED, rec.FAILED))]
        self.row(rec.COMPLETED, 300.0)
        for most, given in ((0, 0), (1, 1), (4, 4)):
            with self.subTest(most=most):
                found = session_states.attention(self.db.connections, most)
                self.assertEqual((len(found['sessions']), found['failed'], found['more']), (given, 4, given < 4))
        self.engine.session_seen({'contextId': sessions[0]})
        self.assertEqual(self.engine.sessions_attention()['failed'], 3)

    def test_no_query_walks_a_table(self):
        said = []
        for number in range(3):
            session = self.row((rec.WORKING, rec.FAILED, rec.COMPLETED)[number], None if number == 0 else 200.0)
        with self.db._get_conn() as conn:
            conn.set_trace_callback(said.append)
            try:
                session_states.states_of(conn, [session])
                session_states.project_counts(conn)
                session_states.attention(self.db.connections)
                conn.rollback()  # the read of `attention`, which this connection holds open
                session_states.attention(self.db.connections, 0)  # where those that failed are counted too
                session_states.ahead_of(conn, session)
                conn.rollback()
                history.session_page(self.db.connections, project=None, states=[None, *names.SESSION_STATES])
            finally:
                conn.set_trace_callback(None)
            asked = [each for each in said if each.lstrip().startswith('SELECT')]
            self.assertGreaterEqual(len(asked), 10)
            self.assertTrue([each for each in asked if 'INDEXED BY sessions_of_project' in each and 'CASE' in each])  # by states
            for query in asked:
                plan = [row[3] for row in conn.execute('EXPLAIN QUERY PLAN ' + query)]
                walked = [line for line in plan if line.startswith('SCAN') and 'VIRTUAL TABLE' not in line]
                self.assertEqual(walked, [], query)


EXCLUDED: dict = {}
engine_modes.over_socket(globals(), ProjectCase, EXCLUDED)
