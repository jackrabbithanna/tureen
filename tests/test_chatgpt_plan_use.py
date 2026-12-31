"""Plan use allowed once in Manage Hosts (WP-409): the two switches of a registration over isolated connections, each way
to the plan with asking off and on, and every caller refused before. All sign-ins and transports are scripted."""
import json
import queue
import threading
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import test_chatgpt_plans as kit
import test_engine
from engine_kind import WAIT, until
from src import chat_run, chatgpt_oauth as oauth
from src.agent import request, subagents
from src.chatgpt_oauth import PLAN, Tokens
from src.engine import events as ev
from src.engine import names, own
from src.engine import records as rec
from src.engine.artifacts import read_whole
from src.engine.calls import EngineService
from src.engine.client import EngineClient
from src.engine.connection import Connection, hello
from src.engine.errors import ClientNotPermittedError, EngineError, HostError, InvalidParamsError
from src.engine.server import Server
from src.settings_policy import PLAN_FIRST
from src.settings_registry import SUMMARY_MODEL
from test_agent_subagents import spawn, wait
from test_chat_run import answering, call, done, piece
from test_chatgpt_plans import LOCAL, MODEL, PROMPT, answer
from test_chatgpt_provider import DELTA, FINISH, SECRET, SLUG, URL
from test_chatgpt_tools import HOST, TARGET, call as plan_call, events
from test_compact_now import NowCase
from test_mcp_agent_runs import Case
from test_recipe_run import prompted

OTHER = dict(MODEL, host='second')
REPLY = [DELTA, FINISH]
RECIPE = prompted(PROMPT, roles={'orchestrator': {'hostId': HOST, 'model': SLUG}})


def quick(**host):
    settings = chat_run.RequestSettings(target=kit.ModelTarget(HOST, URL, SLUG, 'Personal'))
    return chat_run.send_params(settings, PROMPT, quick=True,
                                quick_host=dict(dict(provider='chatgpt', session_generation=0), **host))


class UseTests(kit.Fixture, Case):
    leave_out = ('chat', 'agent', 'tool', 'recipe')

    def setUp(self):
        super().setUp()
        self.watch()

    def watch(self):
        self.first, self.second = self.window(), self.window()
        self.heard, self.elsewhere = queue.Queue(), []
        private = (names.PLAN_ASK, names.PLAN_USE)
        self.first.listen_changes(lambda event: self.heard.put(event) if event['method'] in private else None)
        self.second.listen_changes(lambda event: self.elsewhere.append(event) if event['method'] in private else None)

    def choose(self, host=HOST, **choice):
        generation = self.sessions.generation(host)
        return own.result('hosts/planUse', self.first.set_plan_use(dict(id=host, generation=generation, **choice)))

    def choice(self, host=HOST):
        state = own.result('hosts/status', self.first.host_status(dict(id=host)))
        return state['ask'], state['afterClose']

    def next(self, task, method, action, host=HOST):
        event = self.heard.get(timeout=WAIT)
        self.assertEqual(event['method'], method)
        item = event['params']
        self.assertIsNone(own.violation(method, item))
        self.assertEqual((item['taskId'], item['action'], item['model'], item['hostId']), (task['id'], action, SLUG, host))
        return item

    def allowed(self, task, action, asking, host=HOST, **fields):
        """The one notice of a use: a question, answered here, or only that the plan is used."""
        if asking:
            self.first.answer_plan(answer(self.next(task, names.PLAN_ASK, action, host), **fields))
        else:
            self.next(task, names.PLAN_USE, action, host)

    def finished(self, task, posts, state=rec.COMPLETED):
        self.reach(task['id'], state)
        self.assertEqual(len(self.transport.posts), posts)
        self.assertTrue(self.heard.empty())
        self.assertFalse(self.elsewhere)

    def figures(self, task):
        """What the run's row says it cost (`run_costs`): (the cost known, whether some is not, whether some was on a plan)."""
        with self.db._get_conn() as conn:
            return tuple(conn.execute('SELECT cost, cost_unknown, on_plan FROM runs WHERE id=?', (task['id'],)).fetchone())

    def sign_in(self, host=HOST, scopes=(PLAN,)):
        """The window's sign-in, its browser and OpenAI's answer scripted."""
        generation = self.sessions.generation(host)
        made = self.first.sign_in_host(dict(id=host, generation=generation, consent=host != 'added'))
        state = parse_qs(urlsplit(made['opens']).query)['state']
        self.sessions._entry(host).pending._attempt._take(dict(state=state, code=['test-code'], client_id=['client-' + host]))
        tokens = Tokens('test-id', SECRET, 'test-refresh', scopes, kit.time.time(), 3600, None)
        with patch.object(oauth, 'exchange', return_value=oauth.Verified(oauth.ISSUER, 'test-subject', 'client-' + host, tokens)):
            return self.first.finish_host_sign_in(dict(id=host, attemptId=made['attemptId']))

    def sign_out(self, host=HOST):
        self.first.sign_out_host(dict(id=host, generation=self.sessions.generation(host)))

    def withdraw(self, host=HOST):
        records = self.sessions._entry(host).records
        saved = records.read()
        records.save(records.slot, replace(saved, tokens=replace(saved.tokens, scopes=())))

    @contextmanager
    def gate(self):
        """The host's answers held back: (a request waits, let them go)."""
        entered, release = threading.Event(), threading.Event()
        original = self.transport.response

        @contextmanager
        def wait_here(*args, **kwargs):
            entered.set()
            self.assertTrue(release.wait(WAIT))
            with original(*args, **kwargs) as out:
                yield out
        with patch.object(self.transport, 'response', wait_here):
            try:
                yield entered, release
            finally:
                release.set()

    def served_again(self):
        """The daemon started again on the same data."""
        self.first.close()
        self.second.close()
        self.restart()
        self.connect()
        self.path += '2'
        server = Server(self.path, EngineService(self.engine, 'unix:' + self.path, '0'), marks=lambda sock: self.marked).start()
        self.addCleanup(server.stop)
        self.watch()

    def local(self, *calls):
        """An agent's run whose own model is on another host, making each of `calls` in a reply of its own."""
        self.script += [answering(piece(calls=[each]), done()) for each in calls] + [answering(piece('Done'), done())]
        return self.first.send(request.send_params(PROMPT, LOCAL, tools=['generate_text', *subagents.NAMES]))

    def test_one_sign_in_then_a_chat_an_agent_and_quick_ask_with_no_question(self):
        self.sign_out()
        state = self.sign_in()
        self.assertTrue(state['plan'])
        self.assertEqual((state['ask'], state['afterClose']), (False, False))
        self.clear()
        self.db.settings.set('approval.paid', 'never')
        self.transport.replies = [REPLY, REPLY, events(plan_call('generate_text', args=dict(prompt='Go', model=MODEL))),
                                  REPLY, REPLY, REPLY]
        first = self.first.send(chat_run.send_params(self.plan, PROMPT))
        self.allowed(first, 'chat', False)
        self.finished(first, 1)
        second = self.first.send(chat_run.send_params(self.plan, 'And then?', context_id=first['contextId']))
        self.allowed(second, 'chat', False)
        self.finished(second, 2)
        agent = self.first.send(request.send_params(PROMPT, TARGET, tools=['generate_text']))
        self.allowed(agent, 'agent', False)
        self.finished(agent, 5)
        self.first.set_setting(dict(key='quick_ask.model', value=dict(hostId=HOST, model=SLUG)))
        question = self.first.send(quick(session_generation=state['generation']))
        self.allowed(question, 'quick', False)
        self.finished(question, 6)

    def test_what_a_window_starts_and_what_it_reaches(self):
        self.db.settings.set('approval.paid', 'never')
        self.db.settings.bind_role('writer', HOST, SLUG)
        self.db.settings.bind_role('planner', HOST, SLUG)
        for asking in (True, False):
            self.choose(ask=asking)
            for action, params in (('chat', chat_run.send_params(self.plan, PROMPT)),
                                   ('agent', request.send_params(PROMPT, TARGET, tools=[])),
                                   ('recipe', request.recipe_params(document=RECIPE))):
                with self.subTest(asking=asking, action=action):
                    self.clear()
                    self.transport.replies = [REPLY]
                    task = self.first.send(params)
                    self.allowed(task, action, asking)
                    self.finished(task, 1)
                    self.assertEqual(self.figures(task), (None, 0, 1))
            for action, calls in (('tool', [call('generate_text', prompt='Say', model=MODEL)]),
                                  ('tool', [call('generate_text', prompt='By role', role='writer')]),
                                  ('subagent', [spawn('Child.', name='a', model=MODEL), wait('a', seconds=5)])):
                with self.subTest(asking=asking, reached=calls):
                    self.clear()
                    self.transport.replies, self.transport.child = [REPLY], [REPLY]
                    task = self.local(*calls)
                    self.allowed(task, action, asking)
                    self.finished(task, 1)
                    self.assertEqual(self.figures(task), (None, 1, 1))  # the run's own model, on this computer, gave none
            with self.subTest(asking=asking, action='planner'):
                self.clear()
                self.transport.replies = [REPLY]
                self.db.settings.set(PLAN_FIRST, True)
                task = self.first.send(request.send_params(PROMPT, LOCAL, tools=['update_plan']))
                self.allowed(task, 'planner', asking)
                self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
                self.assertEqual(len(self.transport.posts), 1)
                self.db.settings.set(PLAN_FIRST, False)
                self.first.cancel_task(dict(id=task['id'])) if self.task(task['id'])['status']['state'] in rec.WAITING else None

    def test_quick_ask_keeps_its_checks_and_ends_with_its_window(self):
        self.first.set_setting(dict(key='quick_ask.model', value=dict(hostId=HOST, model=SLUG)))
        self.choose(ask=False, afterClose=True)
        self.clear()
        self.assertRaises(ClientNotPermittedError, self.first.send, quick(session_generation=1))
        self.assertRaises(ClientNotPermittedError, self.first.send, quick(provider='openai_official'))
        self.first.set_setting(dict(key='quick_ask.model', value=dict(hostId=HOST, model='gpt-other')))
        self.assertRaises(ClientNotPermittedError, self.first.send, quick())
        self.first.set_setting(dict(key='quick_ask.model', value=dict(hostId='second', model=SLUG)))
        self.assertRaises(ClientNotPermittedError, self.first.send, quick())
        self.silent()
        self.first.set_setting(dict(key='quick_ask.model', value=dict(hostId=HOST, model=SLUG)))
        self.transport.replies = [REPLY]
        with self.gate() as (entered, _release):
            task = self.first.send(quick())
            self.allowed(task, 'quick', False)
            self.assertTrue(entered.wait(WAIT))
            self.assertEqual(self.first.ending_plans()['taskIds'], [task['id']])
            run = self.engine._runs[task['id']]
            self.first.close()  # however the second switch stands
            until(run.stop.is_set)
        until(lambda: not self.db.runs.get_run(task['id']) or run.terminal)
        self.assertFalse(self.transport.posts)
        self.read.assert_not_called()

    def test_run_on_after_a_pause_and_after_a_restart(self):
        self.db.settings.set('approval.paid', 'never')
        for asking in (True, False):
            for restarted in (False, True):
                with self.subTest(asking=asking, restarted=restarted):
                    self.choose(ask=asking)
                    self.clear()
                    self.transport.replies = [REPLY]
                    entered = threading.Event()
                    release = threading.Event()
                    self.script.append(kit.gated(entered, release, piece(calls=[call('list_models')]), done()))
                    task = self.first.send(request.send_params(PROMPT, LOCAL, tools=['generate_text', 'list_models']))
                    self.assertTrue(entered.wait(WAIT))
                    self.first.pause(dict(taskId=task['id']))
                    release.set()
                    waiting = self.reach(task['id'], *rec.WAITING)
                    params = request.pause_answer_params(task['id'], self.asked(task['id'])['id'], waiting['generation'])
                    if restarted:
                        self.served_again()
                        self.assertEqual(self.choice(), (asking, False))
                    self.clear()
                    self.script += [answering(piece(calls=[call('generate_text', prompt='Say', model=MODEL)]), done()),
                                    answering(piece('Done'), done())]
                    self.first.send(params)
                    self.allowed(task, 'tool', asking)
                    self.finished(task, 1)

    def test_a_run_of_the_plan_s_own_model_goes_on_after_a_restart_by_the_person_s_press(self):
        self.choose(ask=False)
        self.transport.replies = [events(plan_call('generate_text', args=dict(prompt='Go', model=MODEL))), REPLY, REPLY]
        task = self.first.send(request.send_params(PROMPT, TARGET, tools=['generate_text']))
        self.allowed(task, 'agent', False)
        self.reach(task['id'], *rec.WAITING)  # the paid call's own question, which stays
        self.served_again()
        self.clear()
        self.transport.replies = [REPLY, REPLY]
        self.approve(task)
        self.allowed(task, 'agent', False)
        self.finished(task, 2)

    def approve(self, task):
        self.first.send(test_engine.answer(task['id'], [ev.resume_entry(self.asked(task['id'])['id'], payload={
            'optionId': 'allow_once'})], int(self.task(task['id'])['generation'])))

    def test_a_terminal_is_asked_and_the_others_refused_whatever_the_switch_says(self):
        self.engine.put_recipe({'document': prompted(PROMPT)})
        self.first.prepare_plan({'action': 'listen'})
        direct = self.agent('PersonalAgent', target=TARGET)
        self.allow(direct, self.agent('Ordinary', tools=['generate_text']))
        for asking in (True, False):
            self.choose(ask=asking, afterClose=not asking)
            self.clear()
            command = EngineClient(Connection.open(self.path, hello('test', '0', 'command')), profile='cli')
            self.addCleanup(command.close)
            told = queue.Queue()
            command.listen_changes(lambda event: told.put(event) if event['method'] in (names.PLAN_ASK, names.PLAN_USE) else None)

            def by_command(params, **fields):
                params['metadata'][rec.EXT].update(fields)
                return command.send(params)
            started = (lambda: chat_run.send_params(self.plan, PROMPT), lambda: request.send_params(PROMPT, TARGET, tools=[]),
                       lambda: request.recipe_params(document=RECIPE))
            for number, params in enumerate(started):
                with self.subTest(asking=asking, command=number):
                    task = by_command(params(), canAnswer=True)
                    event = told.get(timeout=WAIT)
                    self.assertEqual((event['method'], event['params']['taskId']), (names.PLAN_ASK, task['id']))
                    command.answer_plan(answer(event['params'], 'decline'))
                    self.reach(task['id'], rec.FAILED)
                    # With `--ask-window` the window answers for the command, which is asked about all the same.
                    task = by_command(params(), askWindow=True)
                    event = self.heard.get(timeout=WAIT)
                    self.assertEqual((event['method'], event['params']['taskId']), (names.PLAN_ASK, task['id']))
                    self.first.answer_plan(answer(event['params'], 'decline'))
                    self.reach(task['id'], rec.FAILED)
                    # Piped input, and a job with nobody at it: no terminal answers.
                    refused = [by_command(params())] + [self.engine.send(params(), profile) for profile in ('cli', 'tab', 'mcp')]
                    for task in refused:
                        self.reach(task['id'], rec.REJECTED, rec.FAILED)  # a recipe's model is asked for as it runs
                    self.silent()
            self.marked = True
            for kind in ('window', 'command'):
                client = EngineClient(Connection.open(self.path, hello('test', '0', kind)),
                                      profile='tab' if kind == 'window' else 'cli')
                self.addCleanup(client.close)
                self.assertRaises(ClientNotPermittedError, client.send, chat_run.send_params(self.plan, PROMPT))
            self.marked = False
            for http in (False, True):
                client = self.client(http=http)
                self.refused(self.run_it(client, agent='PersonalAgent'), 'No agent named')
                self.assertTrue(client.tool('generate_text', dict(prompt='Do it', model=MODEL))['result']['isError'])
                self.script += [answering(piece(calls=[call('generate_text', model=MODEL, prompt='Ask')]), done()),
                                answering(piece('Refused.'), done())]
                self.assertEqual(self.run_it(client, agent='Ordinary')['structuredContent']['answer'], 'Refused.')
            self.silent()
            self.assertTrue(self.heard.empty())

    def test_the_window_closes_while_a_run_works(self):
        cases = [(False, after, None) for after in (False, True)] + [
            (True, switch, box) for switch in (False, True) for box in (False, True)]
        for asking, switch, box in cases:
            with self.subTest(asking=asking, switch=switch, box=box):
                self.watch()
                self.choose(ask=asking, afterClose=switch)
                self.clear()
                self.transport.replies = [REPLY]
                goes_on = box if asking else switch
                with self.gate() as (entered, release):
                    task = self.first.send(chat_run.send_params(self.plan, PROMPT))
                    self.allowed(task, 'chat', asking, **({'afterClose': box} if asking else {}))
                    self.assertTrue(entered.wait(WAIT))
                    self.assertEqual(own.result('plans/ending', self.first.ending_plans())['taskIds'],
                                     [] if goes_on else [task['id']])
                    self.assertEqual(self.second.ending_plans()['taskIds'], [])
                    # Changed while it works: what it was permitted as it began stays.
                    self.choose(afterClose=not switch)
                    run = self.engine._runs[task['id']]
                    self.first.close()
                    until(lambda: run.plan_access.holder.gone)
                    if not goes_on:
                        until(run.stop.is_set)
                self.reach(task['id'], rec.COMPLETED if goes_on else rec.CANCELED)
                self.assertEqual(len(self.transport.posts), int(goes_on))

    def test_a_new_use_after_the_window_closed_is_refused(self):
        """What the switch lets go on is a use the run had: with no window there is nobody whose start this one is."""
        self.db.settings.set('approval.paid', 'never')
        self.choose(ask=False, afterClose=True)
        self.clear()
        entered, release = threading.Event(), threading.Event()
        self.script += [kit.gated(entered, release, piece(calls=[call('generate_text', prompt='Say', model=MODEL)]), done()),
                        answering(piece('Done'), done())]
        task = self.first.send(request.send_params(PROMPT, LOCAL, tools=['generate_text']))
        self.assertTrue(entered.wait(WAIT))
        holder = self.engine._runs[task['id']].plan_access.holder
        self.first.close()
        until(lambda: holder.gone)
        release.set()
        self.reach(task['id'], rec.COMPLETED)
        self.silent()

    def test_the_choice_ends_with_the_sign_in(self):
        def sign_out():
            self.sign_out()

        def checked():
            self.withdraw()
            self.assertFalse(self.first.host_status(dict(id=HOST, check=True))['plan'])

        def requested():
            self.withdraw()
            task = self.first.send(chat_run.send_params(self.plan, PROMPT))
            self.allowed(task, 'chat', True)
            self.reach(task['id'], rec.FAILED)

        def without():
            self.assertFalse(self.sign_in(scopes=())['plan'])

        def deleted():
            self.storage.chatgpt = self.sessions  # the store's own were made before the fixture's
            self.first.delete_host(dict(id=HOST))
            self.db.hosts.add_host('added', 'Personal', URL, False, 'chatgpt')
            return 'added'
        for end in (sign_out, checked, requested, without, deleted):
            with self.subTest(end=end.__name__):
                self.choose(ask=True, afterClose=True)
                self.assertEqual(self.choice(), (True, True))
                host = end() or HOST
                self.assertFalse(self.first.host_status(dict(id=host))['plan'])
                state = self.sign_in(host)
                self.assertEqual((state['plan'], state['ask'], state['afterClose']), (True, False, False))
        self.assertEqual(self.choice('second'), (True, False))
        self.assertFalse(self.transport.posts)

    def test_each_registration_goes_by_its_own_switch(self):
        self.db.settings.set('approval.paid', 'never')
        for own_asks in (False, True):
            with self.subTest(own_asks=own_asks):
                self.choose(HOST, ask=own_asks)
                self.choose('second', ask=not own_asks)
                self.clear()
                self.transport.replies = [events(plan_call('generate_text', args=dict(prompt='Go', model=OTHER))), REPLY, REPLY]
                task = self.first.send(request.send_params(PROMPT, TARGET, tools=['generate_text']))
                self.allowed(task, 'agent', own_asks)
                self.allowed(task, 'tool', not own_asks, 'second')
                self.finished(task, 3)
                self.assertEqual({read.args[0] for read in self.read.call_args_list}, {HOST, 'second'})

    def test_a_restart_keeps_the_choice(self):
        for ask, after in ((False, True), (True, True), (False, False), (True, False)):
            self.choose(ask=ask, afterClose=after)
            self.served_again()
            self.assertEqual(self.choice(), (ask, after))

    def test_a_change_counts_from_the_next_run(self):
        def use():
            return call('generate_text', prompt='Say', model=MODEL)
        for asking in (False, True):
            with self.subTest(asking=asking):
                self.choose(ask=asking)
                self.clear()
                self.transport.replies = [REPLY] * 3
                self.script += [answering(piece(calls=[use()]), done()), answering(piece(calls=[use()]), done())]
                task = self.first.send(request.send_params(PROMPT, LOCAL, tools=['generate_text']))
                self.reach(task['id'], *rec.WAITING)  # the paid call's own question
                self.choose(ask=not asking)
                self.approve(task)
                self.allowed(task, 'tool', asking)  # reached for the first time after the change, and after a wait
                until(lambda: len(self.transport.posts) == 1)
                self.reach(task['id'], *rec.WAITING)
                self.script.append(answering(piece('Done'), done()))
                self.approve(task)
                self.allowed(task, 'tool', asking)
                self.finished(task, 2)
                self.transport.replies = [REPLY]
                later = self.first.send(chat_run.send_params(self.plan, PROMPT))
                self.allowed(later, 'chat', not asking)
                self.finished(later, 3)

    def test_a_change_neither_asks_nor_stops_a_run_of_the_plan_s_own_model(self):
        self.choose(ask=False)
        self.transport.replies = [events(plan_call('generate_text', args=dict(prompt='Go', model=MODEL))), REPLY, REPLY]
        with self.gate() as (entered, _release):
            task = self.first.send(request.send_params(PROMPT, TARGET, tools=['generate_text']))
            self.allowed(task, 'agent', False)
            self.assertTrue(entered.wait(WAIT))
            self.choose(ask=True)
        self.reach(task['id'], *rec.WAITING)
        self.approve(task)
        self.finished(task, 3)

    def test_stop_and_sign_out_act_at_once(self):
        for stop in (True, False):
            with self.subTest(stop=stop):
                self.choose(ask=False, afterClose=True)
                self.clear()
                with self.gate() as (entered, _release):
                    task = self.first.send(chat_run.send_params(self.plan, PROMPT))
                    self.allowed(task, 'chat', False)
                    self.assertTrue(entered.wait(WAIT))
                    if stop:
                        self.first.cancel_task(dict(id=task['id']))
                    else:
                        self.sign_out()
                self.reach(task['id'], rec.CANCELED if stop else rec.FAILED)
                self.assertFalse(self.transport.posts)

    def test_every_other_check_stays(self):
        self.db.settings.set('approval.paid', 'never')
        self.choose(ask=False, afterClose=True)
        self.clear()
        self.sessions.usage_limit(HOST, 0)
        task = self.first.send(chat_run.send_params(self.plan, PROMPT))
        self.finished(task, 0, rec.FAILED)
        self.assertEqual(self.closing(task['id'])['code'], names.LIMIT)
        self.first.review_host_usage(dict(id=HOST, generation=0))
        self.db.settings.set_allowed_models('tab', [('a41d', None)])
        self.assertEqual(self.first.send(chat_run.send_params(self.plan, PROMPT))['status']['state'], rec.REJECTED)
        self.silent()
        entered, release = threading.Event(), threading.Event()
        self.script += [kit.gated(entered, release, piece(calls=[call('generate_text', prompt='Say', model=MODEL)]), done()),
                        answering(piece('Done'), done())]
        task = self.first.send(request.send_params(PROMPT, LOCAL, tools=['generate_text']))
        self.assertTrue(entered.wait(WAIT))
        self.first.update_host(dict(id=HOST, name='Renamed'))  # no longer the host as the run began
        release.set()
        self.finished(task, 0)
        self.silent()

    def test_only_a_window_changes_the_choice(self):
        given = dict(id=HOST, generation=0, ask=False)
        command = EngineClient(Connection.open(self.path, hello('test', '0', 'command')), profile='cli')
        self.marked = True
        marked = EngineClient(Connection.open(self.path, hello('test', '0', 'window')))
        self.marked = False
        for client in (command, marked):
            self.addCleanup(client.close)
            self.assertRaises(ClientNotPermittedError, client.set_plan_use, given)
            self.assertRaises(ClientNotPermittedError, client.ending_plans)
        for holder in (None, self.engine.holder('mcp'), self.engine.holder('command'), self.engine.holder('window')):
            self.assertRaises(ClientNotPermittedError, self.engine.set_plan_use, given, holder)
            self.assertRaises(ClientNotPermittedError, self.engine.ending_plans, {}, holder)
        self.assertRaises(HostError, self.first.set_plan_use, dict(given, generation=1))
        self.assertRaises(InvalidParamsError, self.first.set_plan_use, dict(id=HOST, generation=0))
        self.assertRaises(InvalidParamsError, self.first.set_plan_use, dict(given, ask='no'))
        self.assertRaises(EngineError, self.first.set_plan_use, dict(given, id='a41d'))
        self.silent()
        self.assertEqual(self.choice(), (True, False))
        told = queue.Queue()
        self.second.listen_changes(lambda event: told.put(event['params']) if event['method'] == own.HOSTS_CHANGED else None)
        self.assertFalse(self.choose(ask=False)['ask'])
        self.assertEqual(told.get(timeout=WAIT), {'hostIds': [HOST]})
        self.assertFalse(self.second.host_status(dict(id=HOST))['ask'])
        self.silent()
        with patch('src.chatgpt_records.os.replace', side_effect=OSError()):
            self.assertRaises(HostError, self.choose, ask=True, afterClose=True)
        self.assertEqual(self.choice(), (False, False))
        self.withdraw('second')
        self.assertFalse(self.first.host_status(dict(id='second', check=True))['plan'])
        self.sign_out()
        for host in (HOST, 'second'):
            self.assertRaises(HostError, self.choose, host, ask=False)

    def test_the_choice_is_in_no_export_nor_a_host_s_record(self):
        def exported():
            return read_whole(self.first, self.first.export_settings()['artifactId'])[0]
        before = json.loads(exported())
        record = self.first.get_host(dict(id=HOST))
        self.choose(ask=False, afterClose=True)
        after = exported()
        for words in (b'afterClose', b'planUse', b'unasked'):
            self.assertNotIn(words, after)
        self.assertEqual(json.loads(after).keys(), before.keys())
        self.assertEqual(self.first.get_host(dict(id=HOST)), record)
        marker = Path(self.folder) / self.sessions._entry(HOST).records.path.name
        self.assertTrue(marker.read_bytes().endswith(b'plan unasked after'))


class CompactTests(kit.Fixture, NowCase):
    def test_a_compact_of_a_session_goes_by_the_switch(self):
        self.db.settings.set(SUMMARY_MODEL, TARGET)
        self.db.settings.add_allowed_model('agent', HOST)
        holder = self.engine.holder('window')
        self.addCleanup(self.engine.let_go, holder)
        heard = []

        def notified(method, item):
            heard.append((method, item['taskId']))
            if method == names.PLAN_ASK:
                self.engine.answer_plan(answer(item), holder)
        holder.notify = notified
        for asking, method in ((True, names.PLAN_ASK), (False, names.PLAN_USE)):
            session = self.begun()
            self.engine.set_plan_use(dict(id=HOST, generation=0, ask=asking), holder)
            self.clear()
            heard.clear()
            self.transport.replies = [REPLY] * 3
            made = self.engine.compact_session(dict(contextId=session), holder)
            self.reach(made['taskId'], *rec.TERMINAL)
            self.assertEqual({found for found in heard if found[0] in (names.PLAN_ASK, names.PLAN_USE)}, {(method, made['taskId'])})
            self.assertGreaterEqual(len(self.transport.posts), 1)
            with self.db._get_conn() as conn:
                self.assertEqual(tuple(conn.execute('SELECT cost, cost_unknown, on_plan FROM runs WHERE id=?', (made['taskId'],)).fetchone()),
                                 (None, 0, 1))
