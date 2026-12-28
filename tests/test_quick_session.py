"""The quick ask's session (step 8, WP-208): a chat of origin `quick` that a window's request makes, that no list,
search, count or export shows, that holds a plain chat alone, keeps no draft and is told of by no notice; deleted as
its window closes (`sessions/delete`), swept as the daemon starts, and moved to the history once by Continue. In
process with the application's chat kind and a scripted model; who may make one, also over the socket to a daemon
in a process of its own."""
import argparse
import threading
import types
import unittest
import uuid
from pathlib import Path

import store_reads
import test_socket
import test_chatgpt_plans as plans
from engine_kind import WAIT, until
from test_chat_run import GIF, KNOWLEDGE, WEATHER, ChatCase, done, piece
from test_engine import user
from test_notifications import FakeEngine
from src import notifications as notes
from src import search_reader
from src.agent.presets import PRESETS
from src.chat_run import chat_title, send_params
from src.cli import history as cli_history
from src.engine import records as rec
from src.engine.connection import Connection, hello
from src.engine.errors import ClientNotPermittedError, EngineError, InvalidParamsError, SessionNotFoundError
from src.records import ViewState

# The full-text tables' own tables, which hold their index and not rows of their own.
SHADOW = ('_data', '_idx', '_content', '_docsize', '_config')


class FakeSender:
    """What `Notices` asks of its sender, with no bus: each job done at once, each notice kept in `added`."""

    def __init__(self):
        self.added: list = []
        self.posted: list = []

    def start(self):
        return self

    def post(self, function, *args):
        function(*args)
        self.posted.append(args)

    def run(self, function, *args, seconds=None):
        return function(*args)

    def add(self, notice, opens=True):
        self.added.append(notice)
        return True

    def remove(self, notice_id):
        pass

    def has_service(self):
        return True

    def close(self, seconds=None):
        pass


class QuickCase(ChatCase):
    def quick(self, prompt, context_id=None, settings=None, **kwargs):
        """Start a turn of a quick ask: in a new session, marked; in `context_id`'s, a later turn with no mark."""
        return self.engine.send(send_params(settings or self.settings(), prompt, (), context_id,
                                            quick=context_id is None, **kwargs))

    def finished(self, task):
        return self.reach(task['id'], *rec.TERMINAL)

    def window_chat(self, prompt):
        """An ordinary chat of the window's, finished."""
        task = self.send(prompt)
        self.finished(task)
        return task['contextId']

    def refused(self, error, params, profile='tab'):
        with self.assertRaises(error) as caught:
            self.engine.send(params, profile)
        return caught.exception

    def counts(self):
        """Every table's rows, but the full-text tables' own tables."""
        with self.db._get_conn() as conn:
            names = [row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
            return {name: conn.execute(f'SELECT count(*) FROM "{name}"').fetchone()[0] for name in names
                    if not name.startswith('sqlite_') and not name.endswith(SHADOW)}

    def files(self):
        return sorted(str(path) for path in (Path(self.folder) / 'artifacts').rglob('*') if path.is_file())

    def listed_ids(self, listed):
        return {session['contextId'] for session in listed['sessions']}

    def overview_ids(self, query=''):
        sections = self.engine.sessions_overview({'query': query})['sections']
        return {item.get('contextId') for section in sections for item in section['items']}

    def reader(self, query):
        return [found.session_id for found in search_reader.search(query, self.db.db_path)]


class QuickPlanTests(plans.Fixture, plans.Case):
    leave_out = ('chat', 'agent', 'tool', 'recipe')

    def test_quick_plan_operations_are_private_one_shot_and_foreground(self):
        plans.OperationTests.watch(self)
        self.first.set_setting(dict(key='quick_ask.model', value=dict(hostId=plans.HOST, model=plans.SLUG)))
        host = dict(provider='chatgpt', session_generation=0)
        model = plans.ModelTarget(plans.HOST, plans.URL, plans.SLUG, 'Personal')
        settings = plans.RequestSettings(target=model)

        def params(**changes):
            return send_params(settings, plans.PROMPT, quick=True, quick_host=dict(host, **changes))

        self.clear()
        self.assertEqual(self.first.send(send_params(settings, plans.PROMPT, quick=True))['status']['state'], rec.REJECTED)
        self.assertRaises(ClientNotPermittedError, self.first.send, params(session_generation=1))
        self.assertRaises(ClientNotPermittedError, self.first.send, params(provider='openai_official'))
        task = self.first.send(params())
        item = plans.OperationTests.question(self, task, 'quick')
        self.assertRaises(ClientNotPermittedError, self.second.answer_plan, plans.answer(item))
        self.assertRaises(ClientNotPermittedError, self.first.answer_plan, plans.answer(item, afterClose=True))
        self.reach(task['id'], rec.FAILED)
        self.silent()
        task = self.first.send(params())
        item = plans.OperationTests.question(self, task, 'quick')
        self.first.clear_setting(dict(key='quick_ask.model'))
        self.assertRaises(ClientNotPermittedError, self.first.answer_plan, plans.answer(item))
        self.reach(task['id'], rec.FAILED)
        self.silent()
        self.assertFalse(self.elsewhere)

    def test_quick_plan_continue_requires_new_permission(self):
        plans.OperationTests.watch(self)
        self.first.set_setting(dict(key='quick_ask.model', value=dict(hostId=plans.HOST, model=plans.SLUG)))
        model = plans.ModelTarget(plans.HOST, plans.URL, plans.SLUG, 'Personal')
        settings = plans.RequestSettings(target=model)
        self.transport.replies = [[plans.DELTA, plans.FINISH]]
        task = self.first.send(send_params(settings, plans.PROMPT, quick=True,
                                           quick_host=dict(provider='chatgpt', session_generation=0)))
        item = plans.OperationTests.question(self, task, 'quick')
        self.first.answer_plan(plans.answer(item))
        self.reach(task['id'], rec.COMPLETED)
        self.assertRaises(ClientNotPermittedError, self.first.answer_plan, plans.answer(item))
        self.first.update_session(dict(contextId=task['contextId'], origin='window'))
        later = self.first.send(send_params(settings, 'More', context_id=task['contextId']))
        question = plans.OperationTests.question(self, later, 'chat')
        self.first.answer_plan(plans.answer(question, 'decline'))
        self.reach(later['id'], rec.FAILED)
        self.assertEqual(len(self.transport.posts), 1)


class MadeTests(QuickCase):
    def test_a_window_makes_one_and_a_follow_up_has_the_first_as_its_context(self):
        task = self.quick('Why is the sky blue?')
        self.assertEqual(self.finished(task)['status']['state'], rec.COMPLETED)
        session = self.engine.get_session({'contextId': task['contextId']})
        self.assertEqual((session['origin'], session['kind'], session['title']),
                         ('quick', 'chat', 'Why is the sky blue?'))
        second = self.quick('And at sunset?', task['contextId'])
        self.assertEqual(self.finished(second)['status']['state'], rec.COMPLETED)
        self.assertEqual([(message['role'], message['content']) for message in self.given()],
                         [('user', 'Why is the sky blue?'), ('assistant', 'answer 1'), ('user', 'And at sunset?')])
        # Every run of the session says it is a quick ask's, the later one too, which was sent with no mark.
        for task_id in (task['id'], second['id']):
            self.assertTrue(rec.is_quick(self.db.runs.get_run(task_id)['request']))
        self.assertEqual(self.engine.get_session({'contextId': task['contextId']})['origin'], 'quick')

    def test_a_command_and_an_outside_client_cannot_make_one_nor_send_in_one(self):
        for profile in ('cli', 'mcp'):
            with self.subTest(profile=profile):
                context_id = str(uuid.uuid4())
                self.refused(ClientNotPermittedError, send_params(self.settings(), 'Hi', (), context_id, quick=True),
                             profile)
                self.assertIsNone(self.db.runs.get_session(context_id))
        task = self.quick('Mine')
        self.finished(task)
        for profile in ('cli', 'mcp'):
            with self.subTest(later=profile):
                self.refused(ClientNotPermittedError, send_params(self.settings(), 'Mine too', (), task['contextId']),
                             profile)
        self.assertEqual(self.db.runs.list_runs(task['contextId'])[1], 1)
        self.assertEqual(self.chat.call_count, 1)

    def test_tools_knowledge_attachments_a_preset_and_a_recipe_are_each_refused_naming_the_field(self):
        attached = store_reads.attach(self.storage, [GIF]).result()
        path = ['metadata', rec.EXT]
        cases = [
            (send_params(self.settings(tools=[WEATHER]), 'Hi', quick=True), path + ['tools']),
            (send_params(self.settings(), 'Hi', tool_names=['kit_read'], quick=True), path + ['toolNames']),
            (send_params(self.settings(view=ViewState(knowledge=KNOWLEDGE)), 'Hi', quick=True), path + ['knowledge']),
            (rec.send_params(user('Hi'), {'kind': 'agent', 'preset': next(iter(PRESETS)), 'quick': True}),
             path + ['preset']),
            (rec.send_params(user('Hi'), {'kind': 'recipe', 'recipeName': 'Tides', 'quick': True}),
             path + ['recipeName']),
            (rec.send_params(user('Hi'), {'kind': 'decision', 'target': rec.target('a41d', 'one'),
                                          'questions': {}, 'quick': True}), path + ['kind'])]
        for params, named in cases:
            with self.subTest(named=named):
                error = self.refused(InvalidParamsError, params)
                self.assertEqual(error.data['path'], named)
        error = self.refused(InvalidParamsError, send_params(self.settings(), 'Look', attached, quick=True))
        self.assertEqual(error.data['path'][:2], ['message', 'parts'])
        # A later turn is held to the same, with no mark of its own.
        task = self.quick('Plain')
        self.finished(task)
        for params, named in [(send_params(self.settings(tools=[WEATHER]), 'Hi', (), task['contextId']), 'tools'),
                              (send_params(self.settings(view=ViewState(knowledge=KNOWLEDGE)), 'Hi', (),
                                           task['contextId']), 'knowledge')]:
            with self.subTest(later=named):
                self.assertEqual(self.refused(InvalidParamsError, params).data['path'], path + [named])
        # And a session of the window's is not made a quick ask's.
        chat = self.window_chat('An ordinary chat')
        error = self.refused(InvalidParamsError, send_params(self.settings(), 'Hi', (), chat, quick=True))
        self.assertEqual(error.data['path'], path + ['quick'])
        self.assertEqual(self.engine.get_session({'contextId': chat})['origin'], 'window')
        self.assertEqual(self.chat.call_count, 2)
        self.assertEqual(self.db.runs.list_runs(task['contextId'])[1], 1)


class HiddenTests(QuickCase):
    def setUp(self):
        super().setUp()
        self.window = self.window_chat('Lighthouse keeping')
        task = self.quick('Lighthouse beacon question')
        self.finished(task)
        self.hidden = task['contextId']
        self.db.settings.set(search_reader.ENABLED, True)
        self.db.settings.set(search_reader.MESSAGE_TEXT, True)

    def test_no_list_shows_it(self):
        self.assertEqual(self.overview_ids(), {self.window})
        for params in ({}, {'origin': 'window'}, {'origin': ['cli', 'mcp']}, {'origin': 'cli'}, {'origin': 'mcp'},
                       {'origin': ['window', 'cli', 'mcp']}, {'kinds': ['chat']}, {'pinned': False}):
            with self.subTest(params=params):
                self.assertNotIn(self.hidden, self.listed_ids(self.engine.list_sessions(params)))
        self.assertIn(self.window, self.listed_ids(self.engine.list_sessions({})))
        # No listing may name its origin.
        for origin in ('quick', ['quick'], ['window', 'quick']):
            with self.subTest(origin=origin), self.assertRaises(InvalidParamsError):
                self.engine.list_sessions({'origin': origin})
        # The command's history, of the history and of the activity.
        for activity in (False, True):
            printed: list = []
            service = types.SimpleNamespace(output=types.SimpleNamespace(json=printed.append),
                                            call=lambda function: function(self.engine))
            arguments = argparse.Namespace(limit=None, activity=activity, kind=None, json=True)
            self.assertEqual(cli_history.list_sessions(arguments, service), 0)
            listed = {session['contextId'] for session in printed[0]['sessions']}
            self.assertEqual(listed, set() if activity else {self.window})

    def test_no_search_finds_it(self):
        self.assertEqual(self.overview_ids('lighthouse'), {self.window})
        self.assertEqual(self.overview_ids('beacon'), set())
        suggestions = self.engine.sessions_overview({'query': 'lighthouse'})['suggestions']
        self.assertEqual([item['title'] for item in suggestions], ['Lighthouse keeping'])
        for query in ('lighthouse', 'beacon', 'answer'):
            with self.subTest(query=query):
                hits = self.engine.search_sessions({'query': query})['hits']
                self.assertNotIn(self.hidden, {hit['contextId'] for hit in hits})
        # Not by a find in its own session either.
        self.assertEqual(self.engine.search_sessions({'query': 'beacon', 'contextId': self.hidden})['hits'], [])
        # The desktop search's reader, both switches on: titles and message text.
        self.assertEqual(self.reader('lighthouse'), [self.window])
        self.assertEqual(self.reader('beacon'), [])
        self.assertEqual(search_reader.sessions([self.hidden, self.window], self.db.db_path),
                         [search_reader.Result(self.window, 'Lighthouse keeping', 'chat')])

    def test_it_is_not_exported_pinned_or_deleted_with_the_history(self):
        with self.assertRaises(SessionNotFoundError):
            self.engine.export_session({'contextId': self.hidden, 'format': 'markdown'})
        with self.assertRaises(InvalidParamsError):
            self.engine.update_session({'contextId': self.hidden, 'isPinned': True})
        # Clear History deletes what the history lists, the window's chat, and counts only that; the quick ask's is
        # its window's to delete, or the next start's.
        self.assertEqual(self.engine.delete_all_sessions({}), {'deleted': 1})
        self.assertIsNone(self.engine.get_session({'contextId': self.window}))
        self.assertEqual(self.engine.get_session({'contextId': self.hidden})['origin'], 'quick')

    def test_no_draft_is_kept_for_it(self):
        draft = {'id': str(uuid.uuid4()), 'mode': 'chat', 'revision': 1, 'contextId': self.hidden, 'text': 'More'}
        with self.assertRaises(InvalidParamsError) as caught:
            self.engine.save_draft({'draft': draft})
        self.assertEqual(caught.exception.data['path'], ['draft', 'contextId'])
        with self.db._get_conn() as conn:
            self.assertEqual(conn.execute('SELECT count(*) FROM drafts').fetchone()[0], 0)
        self.assertIsNone(self.engine.get_draft({'id': draft['id']}))


class DeletedTests(QuickCase):
    def test_deleting_it_leaves_nothing_of_it_in_any_table(self):
        self.window_chat('Warm the stores')
        before, files = self.counts(), self.files()
        task = self.quick('Count the gulls')
        self.finished(task)
        self.finished(self.quick('And the terns?', task['contextId']))
        during = self.counts()
        self.assertGreater(during['runs'], before['runs'])
        self.assertGreater(during['run_events'], before['run_events'])
        self.assertGreater(during['message_search'], before['message_search'])
        self.assertEqual(self.engine.delete_session({'contextId': task['contextId']}), {'deleted': True})
        self.assertEqual(self.counts(), before)
        self.assertEqual(self.files(), files)

    def test_a_start_over_one_left_behind_deletes_it_and_leaves_the_rest(self):
        window = self.window_chat('Keep me')
        left = self.quick('Left behind')
        self.finished(left)
        self.restart()
        self.runtime.delete_quick_sessions()
        self.assertIsNone(self.engine.get_session({'contextId': left['contextId']}))
        self.assertEqual(self.engine.get_session({'contextId': window})['origin'], 'window')

    def test_one_whose_run_works_is_left(self):
        entered, gate = threading.Event(), threading.Event()

        def held(kwargs):
            entered.set()
            gate.wait(WAIT)
            yield from (piece('Late'), done())
        self.script.insert(0, held)
        working = self.quick('Working')
        self.assertTrue(entered.wait(WAIT))
        self.runtime.delete_quick_sessions()
        self.assertEqual(self.engine.get_session({'contextId': working['contextId']})['origin'], 'quick')
        gate.set()
        self.finished(working)
        self.runtime.delete_quick_sessions()
        self.assertIsNone(self.engine.get_session({'contextId': working['contextId']}))


class ContinueTests(QuickCase):
    def test_continue_makes_it_a_chat_the_history_lists_and_the_searches_find(self):
        self.db.settings.set(search_reader.ENABLED, True)
        self.db.settings.set(search_reader.MESSAGE_TEXT, True)
        task = self.quick('Tides at the harbour')
        self.finished(task)
        context_id = task['contextId']
        moved = self.engine.update_session({'contextId': context_id, 'origin': 'window'})
        self.assertEqual((moved['origin'], moved['title']), ('window', chat_title('Tides at the harbour')))
        self.assertEqual(moved['title'], 'Tides at the harbour')
        self.assertIn(context_id, self.overview_ids())
        self.assertIn(context_id, self.overview_ids('tides'))
        self.assertIn(context_id, self.listed_ids(self.engine.list_sessions({'origin': 'window'})))
        self.assertIn(context_id, {hit['contextId'] for hit in self.engine.search_sessions({'query': 'harbour'})['hits']})
        self.assertIn(context_id, {hit['contextId'] for hit in self.engine.search_sessions({'query': 'answer'})['hits']})
        self.assertEqual(self.reader('tides'), [context_id])
        self.assertEqual(self.reader('answer'), [context_id])
        self.assertEqual(self.engine.export_session({'contextId': context_id, 'format': 'markdown'})['mediaType'],
                         'text/markdown')
        # Once: it is the window's now, and a later turn is an ordinary chat's.
        with self.assertRaises(InvalidParamsError):
            self.engine.update_session({'contextId': context_id, 'origin': 'window'})
        later = self.send('More about tides', context_id)
        self.finished(later)
        self.assertFalse(rec.is_quick(self.db.runs.get_run(later['id'])['request']))

    def test_the_other_moves_are_refused(self):
        task = self.quick('Stay quick')
        self.finished(task)
        for origin in ('cli', 'mcp', 'quick'):
            with self.subTest(origin=origin), self.assertRaises(InvalidParamsError):
                self.engine.update_session({'contextId': task['contextId'], 'origin': origin})
        window = self.window_chat('A window chat')
        with self.assertRaises(InvalidParamsError):
            self.engine.update_session({'contextId': window, 'origin': 'quick'})
        self.assertEqual(self.engine.get_session({'contextId': task['contextId']})['origin'], 'quick')
        self.assertEqual(self.engine.get_session({'contextId': window})['origin'], 'window')


class NoticeTests(QuickCase):
    def test_no_notice_is_sent_for_its_run(self):
        sender = FakeSender()
        notices = notes.Notices(self.engine, sender, lambda: True).start()
        self.addCleanup(notices.close)
        gates = []

        def held(kwargs):
            gate = threading.Event()
            gates.append(gate)
            gate.wait(WAIT)
            yield from (piece('Done'), done())
        # The quick ask's run first, seen while it works: never counted as one to tell of.
        self.script.insert(0, held)
        quick = self.quick('Quietly')
        until(lambda: len(gates) == 1 and any(args == (quick['id'],) for args in sender.posted))
        self.assertNotIn(quick['id'], notices._working)
        gates[0].set()
        self.finished(quick)
        # Then the window's chat, told of as it finishes: the sender has handled everything before it.
        self.script.insert(0, held)
        chat = self.send('Loudly')
        until(lambda: chat['id'] in notices._working and len(gates) == 2)
        gates[1].set()
        self.finished(chat)
        until(lambda: sender.added)
        self.assertEqual([notice.session_id for notice in sender.added], [chat['contextId']])
        self.assertFalse(notes.window_run(self.db.runs.get_run(quick['id'])))
        self.assertTrue(notes.window_run(self.db.runs.get_run(chat['id'])))

    def test_no_notice_is_sent_for_its_question(self):
        engine = FakeEngine()
        sender = FakeSender()
        notices = notes.Notices(engine, sender, lambda: True)
        for task_id, quick in (('plain', False), ('quick', True)):
            engine.ask(task_id, 3)
            if quick:
                engine.runs[task_id]['request']['quick'] = True
            self.assertEqual(notes.waiting_question(engine, task_id).quick, quick)
            self.assertEqual(notices._waiting(task_id), not quick)
        self.assertEqual([notice.session_id for notice in sender.added], ['s-plain'])


class OverTheSocketTests(unittest.TestCase):
    """Who may make one, continue one and send in one, by the connection's kind, with a daemon in a process of its
    own. Its scripted model has no host there: the run is refused, and the session is made all the same."""

    def setUp(self):
        self.daemon = test_socket.Daemon(self)

    def client(self, kind):
        made = Connection.open(self.daemon.path, hello('test', '0', kind))
        self.addCleanup(made.close)
        return made

    @staticmethod
    def params(context_id=None, quick=True):
        record = {'kind': 'chat', 'target': rec.target('a41d', 'one'), **({'quick': True} if quick else {})}
        return rec.send_params(rec.message(str(uuid.uuid4()), rec.ROLE_USER, [rec.text_part('Quick?')],
                                           context_id=context_id or f'reply:{uuid.uuid4()}'), record)

    def assertNotPermitted(self, client, method, params):
        with self.assertRaises(EngineError) as caught:
            client.call(method, params, WAIT)
        self.assertEqual(caught.exception.code, ClientNotPermittedError.code)

    def test_only_a_window_s_connection_makes_one_sends_in_it_and_continues_it(self):
        window = self.client('window')
        for kind in ('command', 'notification'):
            with self.subTest(kind=kind):
                params = self.params()
                self.assertNotPermitted(self.client(kind), 'SendMessage', params)
                self.assertIsNone(window.call('sessions/get', {'contextId': params['message']['contextId']}, WAIT))
        task = window.call('SendMessage', self.params(), WAIT)['task']
        context_id = task['contextId']
        self.assertEqual(window.call('sessions/get', {'contextId': context_id}, WAIT)['origin'], 'quick')
        until(lambda: window.call('GetTask', {'id': task['id']}, WAIT)['status']['state'] in rec.TERMINAL)
        command = self.client('command')
        self.assertNotPermitted(command, 'SendMessage', self.params(context_id, quick=False))
        self.assertNotPermitted(command, 'sessions/update', {'contextId': context_id, 'origin': 'window'})
        self.assertNotIn(context_id, {session['contextId'] for session in
                                      command.call('sessions/list', {}, WAIT)['sessions']})
        moved = window.call('sessions/update', {'contextId': context_id, 'origin': 'window'}, WAIT)
        self.assertEqual(moved['origin'], 'window')
        self.assertIn(context_id, {session['contextId'] for session in
                                  command.call('sessions/list', {'origin': 'window'}, WAIT)['sessions']})
        # Deleted as its window closes, with the call that deletes any session.
        other = window.call('SendMessage', self.params(), WAIT)['task']
        until(lambda: window.call('GetTask', {'id': other['id']}, WAIT)['status']['state'] in rec.TERMINAL)
        self.assertEqual(window.call('sessions/delete', {'contextId': other['contextId']}, WAIT), {'deleted': True})
        self.assertIsNone(window.call('sessions/get', {'contextId': other['contextId']}, WAIT))


if __name__ == '__main__':
    unittest.main()
