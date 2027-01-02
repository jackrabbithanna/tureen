"""What the plan tools said and were told in a run, kept from a program Tureen started that may not read the plans of that run's project (step 25, WP-473): the filter over made-up
logs (`plan_work.KeptBack`), and every call and stream of the daemon that gives a run's log, for each kind of caller."""
import copy
import io
import json
import os
import shutil
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest import mock

from engine_kind import WAIT, until
from src.agent import subagents
from src.agent.request import send_params
from src.cli import history, statuses
from src.cli.output import Output
from src.engine import events as ev
from src.engine import names, own, peer, plan_work, reaper
from src.engine import records as rec
from src.engine.calls import EngineService
from src.engine.client import EngineClient
from src.engine.connection import Connection, hello
from src.engine.schema import validate_event
from src.engine.server import Server
from src.project_models import unsaid
from src.run_words import PROJECT_DIAGRAM, PROJECT_PLAN, PROJECT_TASKS, project_plan_words
from src.settings_policy import PROJECT_PLANS_ASKING
from src.tools import types
from test_agent_subagents import TARGET, spawn, wait
from test_chat_run import answering, call, done, piece
from test_project_diagrams import DrawCase, draw
from test_project_plan_changes import END, NO, ONCE, see, tasks, write
from test_tool_policy import ALWAYS

# A word of a plan: in no answer of any call to a caller that may not read it, wherever in its JSON.
WORD = 'zirbel'
KEPT = 'This is of a project’s plan, which this command may not read.'
ARGUMENTS = json.dumps({'notShown': KEPT}, ensure_ascii=False)
OPTIONS = [ev.permission_option('allow_once', 'Allow Once', ev.ALLOW_ONCE), ev.permission_option('reject_once', 'Reject', ev.REJECT_ONCE)]


def ours(**values):
    return ev.tureen_metadata(**values)


class Log:
    """A run's events as the store has them, each row with its start's content."""

    def __init__(self):
        self.rows: list = []

    def put(self, event, content=None):
        self.rows.append({'sequence': len(self.rows) + 1, 'stretch_id': 's', 'type': event['type'], 'at': 1.0, 'event': event, 'content': content})
        return self

    def events(self):
        return [row['event'] for row in self.rows]

    def call(self, name, call_id, arguments, subagent=None, **more):
        text = json.dumps(arguments)
        self.put(ev.tool_call_start(call_id, name, 'm1', subagent, metadata=ours(round='r', call={'id': 'model-' + call_id, 'type': 'function', 'function': {
            'name': name, 'arguments': arguments}}, **more)), text)
        return self.put(ev.tool_call_end(call_id, subagent))

    def result(self, call_id, said, subagent=None, **more):
        return self.put(ev.tool_call_result('of-' + call_id, call_id, said, subagent, ours(ending=ev.ENDED_OK, elapsedSeconds=0.5, risk='read', allowedBy='class', **more)))

    def asks(self, *items):
        return self.put(ev.run_finished('c', 's', ev.interrupted(items)))

    def goes_on(self, *entries):
        return self.put(ev.run_started('c', 's', ev.run_input('c', 's', 't', {'kind': 'agent'}, resume=list(entries))))


def question(call_id, item_id, message, **facts):
    return ev.interrupt(item_id, ev.APPROVAL, message, call_id, ev.approval_schema(OPTIONS), '2027-01-01T00:00:00Z', OPTIONS, 'write', metadata={'asker': 'executor', **facts})


def made(name):
    """A run that called the plan tool `name`, with each thing a log holds of such a call, beside a call of another tool."""
    log = Log().goes_on()
    log.call('read', 'c1', {'path': 'a.txt'}).call(name, 'c2', {'plan': WORD, 'text': WORD})
    log.asks(question('c2', 'q2', f'Allow it to change the plan “{WORD}”?', tool=name, covers=True, planChange={'text': WORD}, notes=[{'kind': 'info', 'text': WORD}],
                      project={'id': 'p', 'name': WORD}), question('c1', 'q1', 'Allow it to read a.txt?', tool='read'))
    log.goes_on(ev.resume_entry('q2', payload={'optionId': 'reject_once', 'message': f'Not {WORD}.'}), ev.resume_entry('q1', payload={'optionId': 'allow_once', 'message': 'Go.'}))
    log.result('c2', f'Plan 4 “{WORD}”', facts={types.PLAN_GIVEN: {'plan': WORD}, types.PLAN_READ: {'what': WORD}}, structured={'plan': WORD}, content=[{'type': 'text', 'text': WORD}])
    log.result('c1', 'A file.', facts={'path': 'a.txt'})
    log.call(name, 'c3', {'plan': WORD}).result('c3', f'No section {WORD}.', error=f'No section {WORD}.', code='failed')
    for kind, content in ((PROJECT_PLAN, {'plan': 'p4', 'number': 4, 'name': WORD, 'version': 2, 'size': 9}), (PROJECT_TASKS, {'name': WORD, 'done': 1, 'count': 2}),
                          (PROJECT_DIAGRAM, {'name': WORD, 'title': WORD, 'version': 1, 'size': 5}), ('plan', {'steps': []})):
        log.put(ev.activity_snapshot(kind + '-1', kind, {**content, 'callId': 'c2'}))
    log.put(ev.custom(ev.TRIMMED, {'reason': 'room', 'tokens': {'results': 9, 'lines': 1, 'before': 9, 'after': 1}, 'results': [
        {'callId': 'c2', 'name': name, 'read': f'section "{WORD}" of plan 4', 'tokens': 9, 'left': 1, 'content': f'Section {WORD} of plan 4 was here.'},
        {'callId': 'c1', 'name': 'read', 'handle': 'text#1', 'tokens': 9, 'left': 1, 'content': 'A file was here.'}]}))
    return log.put(ev.run_finished('c', 's', ev.success()))


class FilterTests(unittest.TestCase):
    def test_the_names_are_those_of_the_tools(self):
        self.assertEqual(plan_work.PLAN_TOOLS, (types.PROJECT_PLANS, *types.PLAN_CHANGES))

    def kept(self, log):
        return plan_work.KeptBack(log.events)

    def test_of_each_tool_s_calls_nothing_of_the_plan_is_left_and_all_the_rest_is(self):
        for name in plan_work.PLAN_TOOLS:
            with self.subTest(name):
                log = made(name)
                was = copy.deepcopy(log.rows)
                self.assertIn(WORD, json.dumps(was))
                rows = self.kept(log).rows(log.rows)
                self.assertNotIn(WORD, json.dumps(rows))
                self.assertEqual(log.rows, was)  # an event is shared by all that read it
                for row in rows:
                    validate_event(row['event'])
                self.assertEqual([(row['sequence'], row['type'], row['at'], row['stretch_id']) for row in rows], [(row['sequence'], row['type'], row['at'], row['stretch_id']) for row in was])
                self.assertEqual([row for row in rows if 'c2' not in json.dumps(row) and 'c3' not in json.dumps(row) and 'q2' not in json.dumps(row)],
                                 [row for row in was if 'c2' not in json.dumps(row) and 'c3' not in json.dumps(row) and 'q2' not in json.dumps(row)])
                start, ended = [[row for row in rows if row['type'] == kind and row['event']['toolCallId'] == 'c2'] for kind in (ev.TOOL_CALL_START, ev.TOOL_CALL_RESULT)]
                self.assertEqual((start[0]['content'], start[0]['event']), (ARGUMENTS, ev.tool_call_start('c2', name, 'm1', metadata=ours(round='r', call={
                    'id': 'model-c2', 'type': 'function', 'function': {'name': name, 'arguments': {'notShown': KEPT}}}))))
                self.assertEqual(ended[0]['event'], ev.tool_call_result('of-c2', 'c2', KEPT, metadata=ours(ending=ev.ENDED_OK, elapsedSeconds=0.5, risk='read', allowedBy='class')))
                failed, = [row['event']['metadata'][ev.TUREEN] for row in rows if row['type'] == ev.TOOL_CALL_RESULT and row['event']['toolCallId'] == 'c3']
                self.assertEqual((failed['code'], failed['error']), ('failed', KEPT))
                asked = next(row['event'] for row in rows if row['type'] == ev.RUN_FINISHED)['outcome']['interrupts']
                self.assertEqual(asked, [ev.interrupt('q2', ev.APPROVAL, KEPT, 'c2', ev.approval_schema(OPTIONS), '2027-01-01T00:00:00Z', OPTIONS, 'write', metadata={
                    'asker': 'executor', 'tool': name, 'covers': True}), question('c1', 'q1', 'Allow it to read a.txt?', tool='read')])
                resumed = [row['event'] for row in rows if row['type'] == ev.RUN_STARTED][1]['input']['resume']
                self.assertEqual(resumed, [ev.resume_entry('q2', payload={'optionId': 'reject_once', 'message': KEPT}), ev.resume_entry('q1', payload={'optionId': 'allow_once', 'message': 'Go.'})])
                lines = [row['event']['content'] for row in rows if row['type'] == ev.ACTIVITY_SNAPSHOT]
                self.assertEqual(lines, [{'version': 2, 'size': 9, 'callId': 'c2', 'name': KEPT}, {'done': 1, 'count': 2, 'callId': 'c2', 'name': KEPT},
                                         {'version': 1, 'size': 5, 'callId': 'c2', 'name': KEPT, 'title': KEPT}, {'steps': [], 'callId': 'c2'}])
                for kind, content in zip((PROJECT_PLAN, PROJECT_TASKS, PROJECT_DIAGRAM), lines):
                    self.assertIn(KEPT, project_plan_words({'activityType': kind, 'content': content}))  # a window draws the line
                trimmed = next(row['event'] for row in rows if row['type'] == ev.CUSTOM)['value']['results']
                self.assertEqual(trimmed[0], {'callId': 'c2', 'name': name, 'tokens': 9, 'left': 1, 'content': KEPT})

    def test_each_row_by_itself_is_as_in_the_whole(self):
        log = made('project_plans')
        whole = self.kept(log).rows(log.rows)
        self.assertEqual([self.kept(log).rows([row])[0] for row in log.rows], whole)  # pages of one, which hold a result and not its start

    def test_the_log_is_read_once_and_none_for_what_is_no_event(self):
        log, reads = made('project_plans'), []
        kept = plan_work.KeptBack(lambda: reads.append(1) or log.events())
        self.assertEqual(kept.task({'id': 't', 'status': {'state': rec.COMPLETED}}), {'id': 't', 'status': {'state': rec.COMPLETED}})
        self.assertEqual(reads, [])
        kept.rows(log.rows)
        self.assertEqual(reads, [1])

    def test_live_it_goes_by_the_starts_that_come_by_and_arguments_in_pieces_are_said_once(self):
        log = made('write_project_plan')
        stored, sent = [], []
        kept = plan_work.KeptBack(lambda: list(stored))
        for row in log.rows:
            sent.append(kept.event(row['event']))
            if row['type'] == ev.TOOL_CALL_START:
                sent += [kept.event(ev.tool_call_args(row['event']['toolCallId'], piece)) for piece in (row['content'][:9], row['content'][9:])]
        self.assertNotIn(WORD, json.dumps(sent))
        for event in sent:
            validate_event(event)
        texts: dict = {}
        for event in sent:
            if event['type'] == ev.TOOL_CALL_ARGS:
                texts[event['toolCallId']] = texts.get(event['toolCallId'], '') + event['delta']
        self.assertEqual(texts, {'c1': '{"path": "a.txt"}', 'c2': ARGUMENTS, 'c3': ARGUMENTS})
        # From the middle on, by what is stored by then.
        half = len(log.rows) // 2
        stored[:] = log.events()[:half]
        later = plan_work.KeptBack(lambda: list(stored))
        self.assertEqual([later.event(event) for event in log.events()[half:]], [event for event in sent if event['type'] != ev.TOOL_CALL_ARGS][half:])

    def test_what_has_no_start_is_kept_back_in_a_run_that_called_one_of_the_four_and_in_no_other(self):
        def strange(log):
            log.result('lost', f'A result of {WORD}.').asks(question('gone', 'q9', f'Allow {WORD}?'))
            return log.goes_on(ev.resume_entry('q9', payload={'optionId': 'allow_once', 'message': WORD}), ev.resume_entry('q8', payload={'optionId': 'allow_once', 'message': WORD}))
        log = strange(Log().goes_on().call('read', 'c1', {'path': WORD}).result('c1', WORD))
        self.assertEqual(self.kept(log).rows(log.rows), log.rows)
        log = strange(Log().goes_on().call('project_plans', 'c1', {'plan': WORD}).result('c1', WORD))
        self.assertNotIn(WORD, json.dumps(self.kept(log).rows(log.rows)))

    def test_a_trimmed_read_of_an_earlier_run_s_is_known_by_its_tool(self):
        log = Log().put(ev.custom(ev.TRIMMED, {'results': [{'callId': 'x', 'name': 'project_plans', 'read': WORD, 'content': WORD, 'tokens': 3}]}))
        self.assertEqual(self.kept(log).rows(log.rows)[0]['event']['value'], {'results': [{'callId': 'x', 'name': 'project_plans', 'content': KEPT, 'tokens': 3}]})

    def test_the_state_of_a_run_that_waits_says_its_question_or_not(self):
        log = made('write_project_plan')
        said = f'Allow it to change the plan “{WORD}”?'
        other = 'Allow it to read a.txt?'
        for state, words, left in ((rec.AUTH_REQUIRED, said, KEPT), (rec.INPUT_REQUIRED, said, KEPT), (rec.AUTH_REQUIRED, other, other), (rec.INPUT_REQUIRED, 'Paused', 'Paused')):
            message = rec.message('m', rec.ROLE_AGENT, [rec.text_part(words)])
            task = rec.task('t', 'c', rec.status(state, message), 3)
            with self.subTest(state=state, words=words):
                kept, want = self.kept(log), rec.message('m', rec.ROLE_AGENT, [rec.text_part(left)])
                self.assertEqual(kept.task(task)['status'], rec.status(state, want))
                self.assertEqual(kept.run({'id': 't', 'state': state, 'status_message': message})['status_message'], want)
                for item in (rec.task_item(task), rec.status_update('t', 'c', rec.status(state, message))):
                    found = kept.update(item)
                    validated = next(iter(found.values()))['status']
                    self.assertEqual(validated, rec.status(state, want))
        answers = [ev.resume_entry('q2', payload={'optionId': 'reject_once', 'message': f'Not {WORD}.'}), ev.resume_entry('q1', payload={'optionId': 'allow_once', 'message': 'Go.'})]
        given = self.kept(log).update(rec.message_update('t', 'c', rec.resume_message('m', 't', answers)))['messageUpdate']['message']
        self.assertEqual(given, rec.resume_message('m', 't', [ev.resume_entry('q2', payload={'optionId': 'reject_once', 'message': KEPT}), answers[1]]))
        words = rec.message_update('t', 'c', rec.message('m', rec.ROLE_USER, [rec.text_part(WORD)]))
        self.assertEqual(self.kept(log).update(words), words)  # the person's, as it is
        answer = rec.artifact_update('t', 'c', rec.artifact('a', [rec.text_part(WORD)]))
        self.assertEqual(self.kept(log).update(answer), answer)  # what an agent answered is given as it is
        failed = rec.task('t', 'c', rec.status(rec.FAILED, rec.message('m', rec.ROLE_AGENT, [rec.text_part('It failed.')])), 3)
        self.assertEqual(self.kept(log).task(failed), failed)

    def test_a_question_asked_since_the_log_was_read_is_found(self):
        log = made('write_project_plan')
        stored: list = []
        kept = plan_work.KeptBack(lambda: list(stored))
        kept.event(log.events()[0])
        stored[:] = log.events()
        message = rec.message('m', rec.ROLE_AGENT, [rec.text_part(f'Allow it to change the plan “{WORD}”?')])
        self.assertNotIn(WORD, json.dumps(kept.update(rec.status_update('t', 'c', rec.status(rec.AUTH_REQUIRED, message)))))

    def test_what_says_something_of_a_task_goes_on_to_be_taken_out(self):
        log = Log().call('update_project_tasks', 'c1', {'tasks': WORD})
        log.put(ev.tool_call_result('m', 'c1', WORD, metadata=ours(ending=ev.ENDED_REFUSED, code=plan_work.NOT_RUN, **{ev.PLAN_TASK: {'words': WORD}})))
        found = plan_work.untold(self.kept(log).rows(log.rows))[-1]['event']
        self.assertEqual((found['content'], found['metadata'][ev.TUREEN]), ('What this run works on was changed.', {'ending': ev.ENDED_REFUSED, 'code': plan_work.REJECTED}))

    @staticmethod
    def details(*runs):
        """Of runs each alike, named by the tool each calls: a reply that calls it and another tool, their results and one with no start, and the results of the named calls trimmed by
        the last run."""
        rows, events = [], []
        for run in runs:
            calls = [(f'{run}-plan', run), (f'{run}-read', 'read')]
            rows.append({'uid': run, 'run_id': run, 'role': 'assistant', 'content': WORD, 'tool_call_id': None,
                         'tool_calls': [{'id': call_id, 'function': {'name': name, 'arguments': json.dumps({'plan': WORD})}} for call_id, name in calls]})
            events += [{'run_id': run, 'type': ev.TOOL_CALL_START, 'call_id': call_id, 'name': name, 'ours': {'call': {'id': 'x', 'function': {'name': name, 'arguments': {'plan': WORD}}}}}
                       for call_id, name in calls]
            for call_id in (*(call_id for call_id, _name in calls), f'{run}-lost'):
                rows.append({'uid': 'of-' + call_id, 'run_id': run, 'role': 'tool', 'content': WORD, 'tool_call_id': call_id, 'tool_calls': None})
                events.append({'run_id': run, 'type': ev.TOOL_CALL_RESULT, 'call_id': call_id, 'name': None, 'ours': {'ending': 'ok', 'facts': {'plan': WORD}}})
        events.append({'run_id': runs[-1], 'type': ev.CUSTOM, 'call_id': None, 'name': ev.TRIMMED, 'ours': {'results': [{'callId': f'{run}-plan', 'name': run, 'content': WORD} for run in runs]}})
        return {'messages': rows, 'events': events, 'runs': {run: rec.COMPLETED for run in runs}}

    def test_a_session_s_messages_lose_the_same_of_each_run_by_itself(self):
        mine, others = 'project_plans', 'write_project_plan'
        found = self.details(mine, others)
        was = copy.deepcopy(found)
        left = plan_work.kept_back_details(found, [others])
        self.assertEqual(found, was)
        kept = {f'{others}-plan', f'{others}-lost'}
        for now, before in zip(left['messages'], was['messages']):
            if before['tool_call_id'] in kept:
                self.assertEqual(now, {**before, 'content': KEPT})
            elif before['tool_calls'] and before['run_id'] == others:
                plan, read = before['tool_calls']
                self.assertEqual(now, {**before, 'tool_calls': [{**plan, 'function': {**plan['function'], 'arguments': ARGUMENTS}}, read]})
            else:
                self.assertEqual(now, before)
        for now, before in zip(left['events'], was['events']):
            if before['type'] == ev.CUSTOM:
                self.assertEqual([each['content'] for each in now['ours']['results']], [WORD, KEPT])
            elif before['call_id'] in kept:
                self.assertNotIn(WORD, json.dumps(now))
            else:
                self.assertEqual(now, before)
        none = self.details('write')
        self.assertIs(plan_work.kept_back_details(none, ['write']), none)  # no call of the four: as it is, also what has no start
        self.assertIs(plan_work.kept_back_details(found, []), found)


class CallCase(DrawCase):
    """A daemon's server over the real engine, whose connections are marked and have a run as `client` says."""

    def setUp(self):
        super().setUp()
        folder = tempfile.mkdtemp(prefix='td')
        self.addCleanup(shutil.rmtree, folder, True)
        self.path = os.path.join(folder, 's')
        self.as_found = (False, None)
        self.enterContext(mock.patch.object(peer, 'run_of_peer', side_effect=lambda _sock, _run_of: self.as_found[1]))
        server = Server(self.path, EngineService(self.engine, f'unix:{self.path}', '0.0-test'), marks=lambda _sock: self.as_found[0], run_of=reaper.run_of).start()
        self.addCleanup(server.stop)

    def client(self, kind='command', run=None, given=True, marked=True):
        self.as_found = (marked, peer.ForRun(run, given) if run is not None else None)
        made = EngineClient(Connection.open(self.path, hello('test', '0', kind)), profile=names.CLIENT_KINDS[kind])
        self.addCleanup(made.close)
        return made

    def ended_in(self, project_id):
        """A run of an agent that began in the project and is given its plans, by its id."""
        return self.run_agent(END, tools=[types.PROJECT_PLANS], project_id=project_id)['id']

    def followed(self, client, run):
        """What the two streams of the run give the client, as they come: lists that grow."""
        events: list = []
        updates: list = []
        client.subscribe_events({'taskId': run}, events.append, lambda _reason: None)
        client.subscribe_task({'id': run}, updates.append, lambda _reason: None)
        return {'events/subscribe': events, 'SubscribeToTask': updates}

    def replayed(self, client, run):
        """The same of a subscription made now, once all that is stored has come."""
        found = self.followed(client, run)
        row = self.db.runs.get_run(run)
        until(lambda: any(item.get('sequence') == row['last_sequence'] for item in found['events/subscribe']) and found['SubscribeToTask'], WAIT)
        return found

    def every(self, client, run, context):
        """What each call that says something of a run or a session gives the client."""
        pages, after = [], 0
        while page := client.read_events({'taskId': run, 'after': after, 'limit': 1}):
            pages += page
            after = page[-1]['sequence']
        found = {'events/read': client.read_events({'taskId': run}), 'events/read by one': pages, 'sessions/read': client.read_session({'contextId': context}),
                 'runs/get': client.get_run({'taskId': run}), 'GetTask': client.get_task({'id': run}), 'ListTasks': client.list_tasks({'contextId': context})}
        for method, params in (('sessions/context', {'contextId': context}), ('sessions/get', {'contextId': context}), ('sessions/list', {}), ('sessions/overview', {}),
                               ('sessions/search', {'query': WORD}), ('sessions/plan', {'contextId': context}), ('sessions/planDocument', {'contextId': context}),
                               ('sessions/diagrams', {'contextId': context}), ('sessions/diagram', {'contextId': context, 'name': WORD}), ('runs/outline', {'taskId': run}),
                               ('changes/list', {'contextId': context}), ('projects/get', {'id': self.project}), ('projects/overview', {'id': self.project}), ('projects/list', {}),
                               ('drafts/list', {}), ('jobs/list', {})):
            found[method] = client._call(method, params, WAIT)
            own.result(method, found[method])
        return found


class CallTests(CallCase):
    def setUp(self):
        super().setUp()
        self.db.settings.set(PROJECT_PLANS_ASKING, ALWAYS)
        self.one = self.plan(self.project, f'The {WORD}', f'# {WORD}\n\nWhat a {WORD} is.\n', [f'Plant a {WORD}'])
        self.stork = self.engine.put_project({'name': 'Stork'})['project']['id']

    def begun(self, *replies, project=True):
        """A run of these replies, which the first of waits for `self.go`; its id and its session's."""
        self.go = threading.Event()
        self.addCleanup(self.go.set)

        def first(_kwargs):
            self.go.wait(WAIT)
            return iter(replies[0])
        self.script += [first, *(answering(*each) for each in replies[1:])]
        task = self.sent(send_params('Do it.', TARGET, tools=[types.PROJECT_PLANS, 'kit_read', *subagents.NAMES], project_id=self.project if project else None))
        return task['id'], task['contextId']

    def callers(self, mine, others):
        """Those that may not read the plans of the run `mine`: of another project, of no run that can be told, of an agent that is given none, in that run's own project."""
        return {'of another project': self.client(run=others), 'of none known': self.client(), 'given none': self.client(run=mine, given=False), 'a window of it': self.client('window', others)}

    def assertNone(self, found, what):
        for method, value in found.items():
            with self.subTest(what, method=method):
                self.assertNotIn(WORD, json.dumps(value))

    def assertAsBefore(self, client, run, context, marked, window=False):
        """What the client is given is what the engine has, whole but for what no such caller was given before."""
        def given(value):
            return plan_work.untold(value) if marked else value

        def row(run):
            return run if window else given({**run, 'request': unsaid(run['request'])})
        rows, page = self.engine.read_events({'taskId': run}), self.engine.read_session({'contextId': context})
        found = self.every(client, run, context)
        for method, want in (('events/read', given(rows)), ('events/read by one', given(rows)), ('sessions/read', {**page, 'runs': [row(each) for each in page['runs']]}),
                             ('runs/get', row(self.engine.get_run({'taskId': run}))), ('GetTask', given(self.engine.get_task({'id': run}))),
                             ('ListTasks', given(self.engine.list_tasks({'contextId': context}))), ('sessions/context', self.engine.session_context({'contextId': context}))):
            with self.subTest(method=method, marked=marked):
                self.assertEqual(json.dumps(found[method]), json.dumps(want))
        self.assertIn(WORD, json.dumps(found['events/read']))
        self.assertIn(WORD, json.dumps(found['sessions/context']))

    def test_no_word_of_a_plan_in_what_any_call_or_stream_gives_of_a_run_of_another_project(self):
        others = self.ended_in(self.stork)
        self.child('Look.', answering(*see()), answering(piece('Looked.'), done()))
        run, context = self.begun(see(), [piece(calls=[spawn('Look.', name='a')]), done()], [piece(calls=[wait('a', seconds=30)]), done()], see(7),
                                  write(plan=1, old_text=f'No {WORD}', new_text=WORD), write(plan=1, content=f'# {WORD}\n\nMore of a {WORD}.\n'),
                                  write(plan=1, content=f'# {WORD}\n\nAll of a {WORD}.\n'), tasks({'text': f'Water a {WORD}'}), draw(WORD, f'flowchart TD\n  A[{WORD}] --> B', f'Of a {WORD}'),
                                  [piece(calls=[call('kit_read', key='a')]), done()], END)
        callers = self.callers(run, others)
        mine = self.client(run=run)
        live = {name: self.followed(client, run) for name, client in {**callers, 'mine': mine}.items()}
        self.go.set()
        asked = []
        for answer in ((NO, f'Not a {WORD}.'), ONCE, ONCE, ONCE):
            task = self.reach(run, *rec.TERMINAL, *rec.WAITING)
            self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED, self.stored(run)[-3:])
            asked.append(self.asked_of(task)['metadata'][ev.TUREEN]['tool'])
            self.assertIn(WORD, json.dumps(task))
            for name, client in callers.items():
                found = self.every(client, run, context)
                self.assertNone({**found, **self.replayed(client, run)}, name)
                self.assertEqual([part['text'] for part in found['GetTask']['status']['message']['parts']], [KEPT])
                self.assertEqual(found['runs/get']['status_message'], found['GetTask']['status']['message'])
            self.assertAsBefore(mine, run, context, True)
            task = self.respond(run, answer)
        self.assertEqual(asked, [types.WRITE_PROJECT_PLAN] * 2 + [types.UPDATE_PROJECT_TASKS, types.DRAW_PROJECT_DIAGRAM])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        last = self.db.runs.get_run(run)
        until(lambda: all(any(item.get('sequence') == last['last_sequence'] for item in each['events/subscribe']) and rec.COMPLETED in json.dumps(each['SubscribeToTask'][-1])
                          for each in live.values()), WAIT)
        called = {event['toolCallName'] for event in self.stored_of(run, ev.TOOL_CALL_START)}
        self.assertLessEqual(set(plan_work.PLAN_TOOLS), called)
        self.assertIn(WORD, json.dumps(live.pop('mine')))
        for name, client in callers.items():
            found = {**self.every(client, run, context), **self.replayed(client, run)}
            self.assertNone(found, name)
            self.assertNone(live[name], name + ', live')
            for item in (*live[name]['events/subscribe'], *found['events/subscribe'], *found['events/read']):
                validate_event(item['event'])
            # That each call was made, its tool and how it ended are there, and the other tools' calls whole.
            said = {event['toolCallId']: event for event in (row['event'] for row in found['events/read']) if event['type'] == ev.TOOL_CALL_RESULT}
            for event in self.stored_of(run, ev.TOOL_CALL_START):
                was = next(each for each in self.stored_of(run, ev.TOOL_CALL_RESULT) if each['toolCallId'] == event['toolCallId'])
                given = said[event['toolCallId']]
                if event['toolCallName'] in plan_work.PLAN_TOOLS:
                    self.assertEqual((given['content'], self.ours(given)['ending'], self.ours(given).get('elapsedSeconds')), (KEPT, self.ours(was)['ending'], self.ours(was).get('elapsedSeconds')))
                else:
                    self.assertEqual(given, was)
            self.assertEqual([item['event'] for item in live[name]['events/subscribe'] if 'sequence' in item], [row['event'] for row in found['events/read']])
        self.assertAsBefore(mine, run, context, True)
        self.assertAsBefore(self.client('window', marked=False), run, context, False, window=True)
        self.assertAsBefore(self.client(marked=False), run, context, False)
        # What a plan tool gave is stored as no artifact, which anyone may read by its id.
        with self.db._get_conn() as conn:
            self.assertEqual(conn.execute('SELECT count(*) FROM artifacts').fetchone()[0], 1)  # the sub-agent's answer

    def test_a_log_with_none_of_their_calls_is_given_as_before_whatever_it_looks_like(self):
        others = self.ended_in(self.stork)
        self.script += [answering(piece(calls=[call('kit_read', key=WORD)]), done()), answering(piece('Done.'), done())]
        task = self.sent(send_params('Do it.', TARGET, tools=['kit_read']))  # in no project
        run, context = task['id'], task['contextId']
        self.reach(run, rec.COMPLETED)
        with self.db._get_conn() as conn:  # a result whose start is not there
            self.assertEqual(conn.execute("DELETE FROM run_events WHERE type='TOOL_CALL_START'").rowcount, 1)
            conn.commit()
        rows = plan_work.untold(self.engine.read_events({'taskId': run}))
        self.assertIn(WORD, json.dumps([row for row in rows if row['type'] == ev.TOOL_CALL_RESULT]))
        page = self.engine.read_session({'contextId': context})
        for name, client in self.callers(run, others).items():
            with self.subTest(name):
                found = {**self.every(client, run, context), **self.replayed(client, run)}
                self.assertEqual(json.dumps(found['events/read']), json.dumps(rows))
                self.assertEqual(json.dumps(found['events/read by one']), json.dumps(rows))
                self.assertEqual(json.dumps(found['sessions/read']), json.dumps({**page, 'runs': [plan_work.untold({**each, 'request': unsaid(each['request'])}) for each in page['runs']]}))
                self.assertEqual(json.dumps(found['sessions/context']), json.dumps(self.engine.session_context({'contextId': context})))
                self.assertEqual([item['event'] for item in found['events/subscribe'] if 'sequence' in item], [row['event'] for row in rows])

    def reading(self):
        """A run that reads the plan, by its id and its session's."""
        run, context = self.begun(see(), END)
        self.go.set()
        self.reach(run, rec.COMPLETED)
        return run, context

    def test_it_goes_by_the_project_the_read_run_began_in_wherever_its_session_is(self):
        run, context = self.reading()
        self.engine.update_session({'contextId': context, 'projectId': self.stork})
        self.plan(self.stork, 'Of the bird')
        self.script += [answering(*see()), answering(*END)]
        later = self.sent(send_params('Go on.', TARGET, tools=[types.PROJECT_PLANS], context_id=context))['id']
        self.reach(later, rec.COMPLETED)
        for caller, whose in ((run, later), (later, run)):
            client = self.client(run=caller)
            session = client.read_session({'contextId': context})['runs']
            sent = json.dumps(client.session_context({'contextId': context}))
            with self.subTest(caller='the first' if caller == run else 'the second'):
                self.assertEqual({each['id']: KEPT in json.dumps(each, ensure_ascii=False) for each in session}, {caller: False, whose: True})
                self.assertEqual((WORD in json.dumps(session), WORD in sent, 'Of the bird' in sent), (caller == run, caller == run, caller == later))
                self.assertEqual([KEPT in json.dumps(client.read_events({'taskId': each}), ensure_ascii=False) for each in (caller, whose)], [False, True])

    def test_of_a_project_deleted_since_nobody_but_a_person_reads_them(self):
        run, context = self.reading()
        mine, person = self.client(run=run), self.client(marked=False)
        self.assertIn(WORD, json.dumps(mine.read_events({'taskId': run})))
        self.assertTrue(self.engine.delete_project({'id': self.project})['deleted'])
        reads = {'events/read': {'taskId': run}, 'sessions/read': {'contextId': context}, 'sessions/context': {'contextId': context}}
        self.assertNone({method: mine._call(method, params, WAIT) for method, params in reads.items()}, 'its own')
        for method, params in reads.items():
            self.assertIn(WORD, json.dumps(person._call(method, params, WAIT)))

    def test_tureen_history_show_prints_such_a_session_with_the_words_in_their_place(self):
        others = self.ended_in(self.stork)
        run, context = self.begun(see(), write(plan=1, content=f'# {WORD}\n\nMore.\n'), [piece(calls=[call('kit_read', key='a')]), done()], END)
        self.go.set()

        def shown(client, as_json=False):
            out = io.StringIO()
            service = SimpleNamespace(call=lambda asked: asked(client), engine=lambda: client, output=Output(out, io.StringIO()))
            self.assertEqual(history.show_session(SimpleNamespace(session=context, json=as_json), service), statuses.OK)
            return out.getvalue()
        person, marked = self.client(marked=False), self.client(run=others)
        for state, answer in ((rec.AUTH_REQUIRED, (NO, f'Not a {WORD}.')), (rec.COMPLETED, None)):
            self.reach(run, state)
            self.assertNotIn(WORD, shown(marked) + shown(marked, as_json=True))
            self.assertIn(WORD, shown(person))
            lines = shown(marked).splitlines()
            self.assertIn(f'Asked: {KEPT}', [line.strip() for line in lines])
            self.assertEqual(len(lines), len(shown(person).splitlines()))
            self.assertTrue([line for line in lines if 'project_plans' in line and KEPT in line], lines)
            self.assertEqual([each['id'] for each in json.loads(shown(marked, as_json=True))['runs']], [run])
            if answer is not None:
                self.respond(run, answer)


if __name__ == '__main__':
    unittest.main()
