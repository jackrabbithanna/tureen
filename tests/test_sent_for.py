"""Where a run may send (step 23, WP-445): what each run keeps of the hosts it is sent for (`sentFor`), the look at the send in every
session, a project's or none, and the look as each stretch begins, a wait in the queue and a restart between them: a chat, an
agent with its roles, a recipe, a decision, an image, a single response, a comparison, a model conversation, Compact and Count Exactly.
The look before an answer is taken is `test_sent_for_answers`'s.
In both forms of the engine (`engine_modes`), with the scripted hosts of `test_project_models`: nothing leaves the process. A command's
`--continue` is `test_cli_project`'s, the window's question `test_sent_for_window`'s."""
from dataclasses import replace
import contextlib
import json
import os
import re
import tempfile
import unittest
from unittest.mock import patch

import engine_modes
import test_decision_run
import test_image_run
import test_tool_run
from src import project_models, tool_run
from src.agent.compact_run import Look
from src.agent.request import recipe_params, send_params as agent_params
from src.chat_run import send_params as chat_params
from src.decision_run import send_params as decision_params
from src.engine import events as ev
from src.engine import project_models as models_led
from src.engine import records as rec
from src.engine.calls import EngineService
from src.engine.client import EngineClient
from src.engine.connection import Connection, hello
from src.engine.engine import MAX_RUNNING, Holder
from src.engine.errors import InvalidParamsError, ProjectModelsError
from src.engine.server import Server
from src.generate_run import send_params as generate_params
from src.image_run import send_params as image_params
from src.providers import LOCAL_SERVER, OllamaProvider, ProviderError
from src.settings_registry import CHAT_AUTOCOMPACT
from test_agent_subagents import ON, RecipeChildCase, SubagentCase, recipe_doc, spawn, spawn_recipe, wait
from test_chat_run import LoopCase, answering, done, piece
from test_agent_summary import TOOLS, reading, summary
from test_compact_chat import CompactChatCase
from test_compact_now import NowCase
from test_compact_run import SMALL
from test_compact_writer import CHEAP, NAMED, URL, Other
from test_comparison_run import ComparisonCase
from test_generate_run import GenerateCase
from test_model_conversation_run import ConversationCase
from test_project_models import (AWAY, FACTS, FAR, KEPT, LAST, NEAR, ONE, PAID, TWO, ChatTests as ProjectChats, Guarded, part, picked,
                                 says)
from test_recipe_run import RecipeCase, prompted, steps

held_slot = ProjectChats.held_slot
params_of = ProjectChats.params
del ProjectChats  # its own file runs it

THIRD = 'https://third.invalid/v1'
AWAY_NOW = {**FACTS, 'near': False, 'address': FAR}
SINCE = 'This is not what it was when the last message was sent. Nothing has been sent.'
NOTHING_SENT = 'Nothing was sent to it.'


class RuleTests(unittest.TestCase):
    """The one rule (`project_models.asks`), a row of the plan's table each."""

    def asks(self, was, now, **more):
        return project_models.asks({**ONE, **FACTS, **was, **more}, {**ONE, **FACTS, **now})

    def test_near_and_not_paid_is_used_whatever_it_was(self):
        for was in ({}, {'near': False, 'address': FAR}, {'paid': True}, {'address': 'http://localhost:9'}, {'hostType': 'openai'}):
            with self.subTest(was=was):
                self.assertFalse(self.asks(was, {}))

    def test_far_or_paid_and_all_as_it_was_kept_is_used(self):
        for facts in ({'near': False, 'address': FAR}, {'paid': True}, {'near': False, 'address': FAR, 'paid': True}):
            with self.subTest(facts=facts):
                self.assertFalse(self.asks(facts, facts))
                self.assertFalse(self.asks(facts, facts, yes=True))

    def test_far_that_was_near_is_asked(self):
        self.assertTrue(self.asks({}, {'near': False, 'address': FAR}))

    def test_paid_that_was_not_is_asked(self):
        self.assertTrue(self.asks({}, {'paid': True}))
        self.assertTrue(self.asks({'near': False, 'address': FAR}, {'near': False, 'address': FAR, 'paid': True}))

    def test_far_or_paid_at_another_address_or_of_another_type_is_asked(self):
        far, paid = {'near': False, 'address': FAR}, {'paid': True}
        for was, now in ((far, {**far, 'address': THIRD}), (far, {**far, 'hostType': 'openai'}),
                         (paid, {**paid, 'address': 'http://localhost:9'}), (paid, {**paid, 'hostType': 'openai'}),
                         ({**far, 'paid': True}, {'near': False, 'address': THIRD})):
            with self.subTest(was=was, now=now):
                self.assertTrue(self.asks(was, now))
                self.assertTrue(self.asks(was, now, yes=True))

    def test_a_name_is_none_of_it(self):
        host = {'hostname': FAR, 'provider': 'ollama', 'near': False, 'paid': False}
        self.assertEqual(project_models.seen({**host, 'name': 'Local'}), project_models.seen({**host, 'name': 'Other'}))

    def test_what_is_read_as_kept(self):
        entry = {**ONE, **FACTS}
        for good in ([entry], [entry, {**entry, 'model': 'two'}]):
            self.assertTrue(project_models.sent_reads(good))
        for bad in ([], [ONE], [entry, entry], [{**entry, 'yes': True}], entry, None, [None]):
            with self.subTest(bad=bad):
                self.assertFalse(project_models.sent_reads(bad))


class Moved(Guarded):
    """The host changed once the engine has looked at it and before the run does, as in a queue."""

    def sent_for(self, task):
        return self.db.runs.get_run(task['id'])['request'].get(project_models.SENT)

    @contextlib.contextmanager
    def connected(self, kind, marked=False):
        """A client of `kind` on a socket of its own to this engine, `marked` as a program an agent started is."""
        with tempfile.TemporaryDirectory(prefix='tc') as folder:
            path = os.path.join(folder, 's')
            service = EngineService(test_tool_run.in_process(self.engine), f'unix:{path}', '0.0-test')
            server = Server(path, service, marks=lambda _sock: marked).start()
            client = EngineClient(Connection.open(path, hello('test', '0', kind)))
            try:
                yield client
            finally:
                client.close()
                server.stop()

    def asks(self, session, model, **place):
        """What a message would be asked of `model` in its place, as (role, host id, model)."""
        found = self.engine.get_session({'contextId': session, 'asksOf': {**model, **place}})['asks']
        return [(item['role'], item['hostId'], item['model']) for item in found]

    def what_it_kept_is_a_window_s_alone(self, task):
        """`sentFor`, what the run kept of its hosts, is in no event of it, and in its request as a window reads that, but not as a command, a
        marked connection or a marked window does. This is not that no event has a host's address: a target's own is left out of the comparison."""
        addresses = {entry['address'] for entry in self.sent_for(task)}
        self.assertTrue(addresses)
        for kind, marked, given in (('window', False, True), ('command', False, False), ('command', True, False), ('window', True, False)):
            with self.subTest(kind=kind, marked=marked):
                with self.connected(kind, marked) as client:
                    read = client.get_run({'taskId': task['id']})
                    page = client.read_session({'contextId': task['contextId']})['runs']
                    same, = [run for run in page if run['id'] == task['id']]
                    events = json.dumps([client.read_events({'taskId': task['id']}), same.pop('events')])
                self.assertIn(ev.RUN_STARTED, events)
                self.assertNotIn(project_models.SENT, events)
                # A target names its host's address (`records.target`), a sub-agent's in its start, whoever reads it: older than `sentFor`, and none of it.
                events = re.sub(r'"hostUrl": "[^"]*"', '', events)
                for each in (read['request'], same['request']):
                    self.assertEqual(each.get(project_models.SENT), self.sent_for(task) if given else None)
                for address in addresses:
                    self.assertNotIn(address, events)
                    self.assertEqual(address in json.dumps(read['request']), given)

    def moving(self, *args, **kwargs):
        look = models_led.check

        def moved(*given, **more):
            look(*given, **more)
            self.host_is(*args, **kwargs)
        return patch.object(models_led, 'check', moved)

    def failed(self, task):
        self.assertEqual(task['status']['state'], rec.FAILED)
        self.assertIn(NOTHING_SENT, str(task['status']))

    def asked_since(self, params, *asked):
        """The params refused, each of `asked` by what an earlier run kept."""
        models = self.refused(params, *asked)
        self.assertTrue(all(item['sent'] for item in models), models)
        return models


class QueueTests(Moved, LoopCase):
    params, held_slot = params_of, held_slot

    def test_a_message_that_waited_while_its_host_moved_away_is_sent_nowhere_and_the_next_one_asks(self):
        """The user's first scenario: a model the person chose on a near host, the four places taken, the host's address made a
        remote one, and a place come free. In a project's session and in one of none."""
        for named, kept in (('project', part()), ('none', None)):
            with self.subTest(session=named):
                self.host_is(NEAR)
                self.hosts.clear()
                _entered, release = self.held_slot()
                waiting = self.engine.send(self.params(kept=kept, text='Private.', chosen=picked()))
                self.host_is()
                release.set()
                task = self.reach(waiting['id'], *rec.TERMINAL)
                self.assertEqual((task['status']['state'], self.hosts), (rec.FAILED, [NEAR] * MAX_RUNNING))
                self.assertIn(NOTHING_SENT, str(task['status']))
                said = [row['content'] for row in self.db.runs.context_details(waiting['contextId'])['messages']]
                self.assertIn('Private.', str(said))
                self.refused(self.params(waiting['contextId']), (None, 'a41d', 'one'))
                self.assertNotIn(FAR, self.hosts)

    def test_a_run_closed_in_the_queue_by_a_restart_has_what_it_kept(self):
        _entered, release = self.held_slot()
        waiting = self.engine.send(self.params(kept=None))
        self.host_is()
        engine = getattr(self.engine, 'inner', self.engine)
        with patch.object(engine, '_stopped', False):
            self.assertEqual(self.sent_for(waiting), [KEPT])
        release.set()
        self.restart()
        self.assertEqual(self.sent_for(waiting), [KEPT])
        self.asked_since(self.params(waiting['contextId']), (None, 'a41d', 'one'))
        self.assertNotIn(FAR, self.hosts)


class ChatTests(Moved, LoopCase):
    params = params_of

    def test_what_a_run_keeps_is_the_host_as_the_look_found_it(self):
        self.host_is(paid=True)
        task = self.ends(self.params(kept=None))
        self.assertEqual(self.sent_for(task), [{**ONE, **AWAY_NOW, 'paid': True}])
        self.what_it_kept_is_a_window_s_alone(task)
        with self.moving(THIRD):
            task = self.ends(self.params(kept=None, chosen=picked(address=FAR, near=False, paid=True)))
        self.assertEqual(self.sent_for(task), [{**ONE, **AWAY_NOW, 'paid': True}])  # not as it was a moment later
        self.failed(task)
        self.what_it_kept_is_a_window_s_alone(task)

    def test_no_client_says_it(self):
        for given in ([KEPT], [{**ONE, **AWAY_NOW}], []):
            params = self.params(kept=None)
            params['metadata'][rec.EXT][project_models.SENT] = given
            with self.subTest(given=given), self.assertRaises(InvalidParamsError):
                self.engine.send(params)
        self.assertEqual((self.counts(), self.hosts), ([0, 0], []))

    def test_a_first_message_is_judged_by_the_choice_and_with_none_the_host_is_taken_as_it_is(self):
        self.host_is()
        asked = self.refused(self.params(kept=None, chosen=picked()), (None, 'a41d', 'one'))
        self.assertEqual(self.words, '\n\n'.join((
            'This is not what it was when you chose it. Nothing has been sent.',
            f'The model of this session: one on Local, at {FAR}\nIn place of the same model at {NEAR}.\n{AWAY}', LAST)))
        with self.assertRaises(ProjectModelsError) as caught:
            self.engine.send(self.params(kept=None, chosen=picked()))
        self.assertIsNone(caught.exception.data['project'])
        self.ends(self.params(kept=None, chosen=picked(), agreed=asked))
        self.ends(self.params(kept=None, chosen=picked(address=FAR, near=False)))
        task = self.ends(self.params(kept=None))
        self.assertEqual((self.hosts, self.sent_for(task)), ([FAR] * 3, [{**ONE, **AWAY_NOW}]))
        self.assertIsNone(self.kept(task['contextId']))

    def test_a_later_message_asks_and_after_a_yes_the_one_after_does_not(self):
        for named, kept in (('project', part()), ('none', None)):
            with self.subTest(session=named):
                self.host_is(NEAR)
                self.hosts.clear()
                session = self.ends(self.params(kept=kept))['contextId']
                self.host_is()
                asked = self.refused(self.params(session), (None, 'a41d', 'one'))
                if kept is None:
                    self.assertTrue(asked[0]['sent'])
                    self.assertEqual(self.words, '\n\n'.join((
                        SINCE, f'The model of this session: one on Local, at {FAR}\nIn place of the same model at {NEAR}.\n{AWAY}', LAST)))
                task = self.ends(self.params(session, agreed=asked))
                self.assertEqual(self.sent_for(task), [{**ONE, **AWAY_NOW}])
                self.ends(self.params(session))
                self.assertEqual(self.hosts, [NEAR, FAR, FAR])
                self.host_is(THIRD)  # from one far address to another
                asked = self.refused(self.params(session), (None, 'a41d', 'one'))
                self.host_is('https://fourth.invalid/v1')  # and again while the question is open
                again = self.refused(self.params(session, agreed=asked), (None, 'a41d', 'one'))
                self.ends(self.params(session, agreed=again))
                self.host_is('https://fourth.invalid/v1', paid=True)
                self.refused(self.params(session), (None, 'a41d', 'one'))
                self.assertIn(PAID, self.words)
                self.assertEqual(self.hosts, [NEAR, FAR, FAR, 'https://fourth.invalid/v1'])

    def test_a_host_only_renamed_or_come_near_is_not_asked(self):
        self.host_is()
        session = self.ends(self.params(kept=None))['contextId']
        self.host_is(name='<b>Other & far</b>')
        self.ends(self.params(session))
        self.host_is(NEAR)
        self.ends(self.params(session))
        self.assertEqual(self.hosts, [FAR, FAR, NEAR])

    def test_a_model_chosen_anew_goes_by_the_choice_and_one_new_to_the_session_as_it_is(self):
        """No rule that a second model may go to a changed host unasked: with no choice said and no run sent for it, there is nothing to compare its host
        with, as in a first message. In the window it does not come to that: its picker keeps the model the tab had as pending while a list is read, and one the person
        picks goes with their choice of it."""
        session = self.ends(self.params(kept=None))['contextId']
        self.host_is()
        self.ends(self.params(session, model='two'))  # no run of it was sent for `two`, and no choice of it is said
        self.ends(self.params(session, chosen=picked(address=FAR, near=False)))  # chosen again since it moved
        self.ends(self.params(session))
        self.assertEqual(self.hosts, [NEAR, FAR, FAR, FAR])
        self.host_is(THIRD)
        self.asked_since(self.params(session, model='two'), (None, 'a41d', 'two'))

    def test_a_yes_that_was_of_a_failed_run_is_judged_by_that_run(self):
        """The newest run that was sent for the model decides, whatever came of it."""
        session = self.ends(self.params(kept=None))['contextId']
        self.host_is()
        asked = self.asked_since(self.params(session), (None, 'a41d', 'one'))
        with self.moving(THIRD):
            self.failed(self.ends(self.params(session, agreed=asked)))
        item, = self.asked_since(self.params(session), (None, 'a41d', 'one'))
        self.assertEqual(item['was']['address'], FAR)

    def test_a_run_from_before_is_judged_as_it_was(self):
        for named, kept in (('project', part()), ('none', None)):
            with self.subTest(session=named):
                self.host_is(NEAR)
                self.hosts.clear()
                task = self.ends(self.params(kept=kept))
                self.from_before(task)
                self.host_is()
                if kept is not None:
                    item, = self.refused(self.params(task['contextId']), (None, 'a41d', 'one'))
                    self.assertNotIn('sent', item)
                    continue
                self.assertEqual(self.ends(self.params(task['contextId']))['status']['state'], rec.COMPLETED)
                self.assertEqual(self.hosts, [NEAR, FAR])

    def from_before(self, task):
        request = self.db.runs.get_run(task['id'])['request']
        self.assertTrue(request.pop(project_models.SENT))
        with self.db._get_conn() as conn:
            conn.execute('UPDATE runs SET request=? WHERE id=?', (json.dumps(request), task['id']))
            conn.commit()

    def test_a_quick_ask_keeps_nothing_and_is_asked_nothing(self):
        params = self.params(kept=None)
        params['metadata'][rec.EXT]['quick'] = True
        task = self.ends(params)
        self.assertEqual((task['status']['state'], self.sent_for(task)), (rec.COMPLETED, None))

    def test_only_a_command_says_that_the_person_named_the_model(self):
        session = self.ends(self.params(kept=None))['contextId']
        self.host_is()
        params = project_models.with_metadata(self.params(session), rec.EXT, named=True)
        for profile in ('cli', 'mcp'):
            self.db.settings.set_allowed_models(profile, [('a41d', 'one')])
        senders = [self.engine.send, lambda params: test_tool_run.in_process(self.engine).send(params, 'mcp')]
        senders += [lambda params, kind=kind: test_tool_run.in_process(self.engine).send(params, 'tab', holder=Holder(kind))
                    for kind in ('notification', 'search', 'mcp')]
        for send in senders:
            with self.assertRaisesRegex(InvalidParamsError, 'only a command may send modelNamed'):
                send(params)
        self.assertEqual(self.hosts, [NEAR])
        task = test_tool_run.in_process(self.engine).send(params, 'cli')
        self.assertEqual(self.reach(task['id'], *rec.TERMINAL)['status']['state'], rec.COMPLETED)
        self.assertEqual((self.hosts, self.sent_for(task)), ([NEAR, FAR], [{**ONE, **AWAY_NOW}]))
        for wrong in (False, 'yes'):
            params['message']['metadata'][rec.EXT][project_models.NAMED] = wrong
            with self.assertRaises(InvalidParamsError):
                test_tool_run.in_process(self.engine).send(params, 'cli')

    def test_count_exactly_sends_nothing_until_a_yes_and_then_to_that_address_alone(self):
        session = self.ends(self.params(kept=None))['contextId']
        self.host_is()
        counts = replace(LOCAL_SERVER, exact_count=True)
        with patch.object(OllamaProvider, 'capabilities', counts), \
                patch.object(OllamaProvider, 'count', create=True, return_value=12) as counted:
            for params in (self.params(session), self.params(kept=None, chosen=picked())):
                with self.assertRaises(ProjectModelsError) as caught:
                    self.engine.count_tokens(params)
                counted.assert_not_called()
            asked = caught.exception.data['models']
            self.assertEqual(self.engine.count_tokens(self.params(kept=None, chosen=picked(), agreed=asked)), {'tokens': 12})
        self.assertEqual((self.hosts, self.left), ([NEAR], []))


class CompactTests(Moved, CompactChatCase):
    def test_compact_is_asked_first_in_a_session_of_no_project(self):
        session, _tasks = self.talk()
        self.host_is()
        sent = len(self.calls)
        with self.assertRaises(ProjectModelsError) as caught:
            self.ask(session)
        asked = caught.exception.data['models']
        self.assertTrue(asked[0]['sent'])
        for holder in ('command', 'mcp'):
            with self.assertRaisesRegex(InvalidParamsError, 'only the window may send modelsAgreed'):
                test_tool_run.in_process(self.engine).compact_session(
                    {'contextId': session, 'modelsAgreed': project_models.answer(asked)}, holder=Holder(holder))
        self.assertEqual(len(self.calls), sent)
        task = self.compact(session, modelsAgreed=project_models.answer(asked))
        self.assertEqual((self.hosts[sent:], self.sent_for(task)), ([FAR], [{**ONE, **AWAY_NOW}]))
        self.what_it_kept_is_a_window_s_alone(task)
        self.say(5, session)  # the compact's yes is the session's

    def test_a_compact_whose_host_moves_as_it_waits_sends_nothing(self):
        session, _tasks = self.talk()
        sent = len(self.calls)
        with self.moving():
            made = self.ask(session)
        task = self.reach(made['taskId'], *rec.TERMINAL)
        self.assertEqual((task['status']['state'], len(self.calls)), (rec.FAILED, sent))

    def test_a_look_is_never_asked(self):
        session, _tasks = self.talk()
        self.host_is()
        self.assertEqual(self.ask(session, dryRun=True)['state'], 'ready')

    def test_the_way_out_of_a_compact_not_worth_it_asks_nothing(self):
        session = self.say(1)['contextId']
        self.host_is()
        with patch.object(Look, 'worth', property(lambda _look: False)):
            self.assertEqual(self.ask(session)['state'], 'nothing')


class CompactWriterTests(Moved, Other, CompactChatCase):
    """Where Model for Compact names a model of another host, the session's own writes if that one cannot: the compact is sent for both."""
    TINY = {**NAMED, **FACTS, 'address': URL}
    TURN = {'target': ONE, 'tokens': 20, 'fixed': 10, 'output': 0, 'limit': 2700}

    def test_the_session_s_own_model_is_asked_about_before_it_writes_in_the_other_s_place(self):
        for named, kept, more in (('project', part(), {}), ('none', None, {}), ('for a message', None, {'turn': self.TURN})):
            with self.subTest(session=named):
                self.host_is(NEAR)
                self.db.settings.set(CHAT_AUTOCOMPACT, 'turn' in more)
                session, _tasks = self.talk()
                if kept is not None:
                    self.db.runs.set_session_settings(session, {project_models.PART: kept})
                self.cheap = ProviderError('Connection refused')
                self.host_is()
                self.hosts.clear()
                before = self.counts()
                with self.assertRaises(ProjectModelsError) as caught:
                    self.ask(session, **more)
                asked = caught.exception.data['models']
                self.assertEqual([(item['role'], item['hostId'], item['model']) for item in asked], [(None, 'a41d', 'one')])
                self.assertIn('The model of this session: one on Local', str(caught.exception))
                self.assertEqual((self.counts(), self.hosts), (before, []))
                yes = {project_models.AGREED: project_models.answer(asked)}
                task = self.compact(session, **({'turn': {**self.TURN, **yes}} if more else yes))
                self.assertIn('insteadOf', self.record(task))
                self.assertEqual((self.hosts, self.sent_for(task)), ([FAR], [self.TINY, {**ONE, **AWAY_NOW}]))
                self.say(5, session)  # the yes is the session's

    def test_the_one_named_is_asked_about_as_what_it_is_and_one_that_moves_as_it_waits_is_sent_nothing(self):
        session, _tasks = self.talk()
        self.compact(session)
        self.host_is(host_id=CHEAP, name='Cheap')
        for number in (5, 6, 7):
            self.say(number, session)
        with self.assertRaises(ProjectModelsError) as caught:
            self.ask(session)
        self.assertIn(f'Model for Compact: tiny on Cheap, at {FAR}\nIn place of the same model at {URL}.\n{AWAY}', str(caught.exception))
        self.host_is(URL, host_id=CHEAP, name='Cheap')
        self.hosts.clear()
        with self.moving(host_id=CHEAP, name='Cheap'):
            task = self.compact(session)
        self.assertIn(NOTHING_SENT, self.record(task)['insteadOf']['error'])  # its own wrote, near as it was
        self.assertEqual(self.hosts, [NEAR])

    def test_a_look_at_a_rebuild_asks_the_one_named_nothing_once_its_host_moved(self):
        """The look works out about how many requests a rebuild takes, by the context of the model that writes, which its host is asked for."""
        session, _tasks = self.talk()
        self.compact(session)
        catalog = self.runtime.context.services.catalog
        real, asked = catalog.models.side_effect, []

        def models(connection, *args, **kwargs):
            asked.append(connection.url)
            return real(connection, *args, **kwargs)
        with patch.object(catalog, 'models', side_effect=models):
            near = self.ask(session, dryRun=True, rebuild=True)
            self.assertGreater(near['requests'], 0)
            self.assertNotIn('writerChanged', near)
            self.assertIn(URL, asked)
            asked.clear()
            self.host_is(host_id=CHEAP, name='Cheap')
            look = self.ask(session, dryRun=True, rebuild=True)
            self.assertEqual((look['writer']['model'], 'requests' in look, look['writerChanged'], asked), ('tiny', False, True, []))
            with self.assertRaises(ProjectModelsError) as caught:
                self.ask(session, rebuild=True)
            self.assertEqual(asked, [])
        task = self.compact(session, rebuild=True, modelsAgreed=project_models.answer(caught.exception.data['models']))
        self.assertIn({**self.TINY, **AWAY_NOW}, self.sent_for(task))
        self.assertGreater(self.ask(session, dryRun=True, rebuild=True)['requests'], 0)  # known to the session now

    def test_the_one_named_is_told_as_the_compact_would_ask_of_it(self):
        tiny = {'hostId': CHEAP, 'model': 'tiny'}
        for named, kept in (('project', part()), ('none', None)):
            with self.subTest(session=named):
                # Far all along, and sent for: the session's default, which is near, does not decide.
                self.host_is(host_id=CHEAP, name='Cheap')
                session, _tasks = self.talk()
                if kept is not None:
                    self.db.runs.set_session_settings(session, {project_models.PART: kept})
                self.assertEqual(self.asks(session, tiny, leads='compact'), [])  # no run was sent for it: nothing to compare it with
                self.compact(session)
                self.assertEqual(self.asks(session, tiny, leads='compact'), [])
                self.host_is(THIRD, host_id=CHEAP, name='Cheap')
                self.assertEqual(self.asks(session, tiny, leads='compact'), [(None, CHEAP, 'tiny')])
                for number in (5, 6, 7):
                    self.say(number, session)
                with self.assertRaises(ProjectModelsError) as caught:
                    self.ask(session)
                self.assertEqual([item['model'] for item in caught.exception.data['models']], ['tiny'])

    def test_a_model_chosen_for_the_compact_itself_has_none_to_write_in_its_place(self):
        session, _tasks = self.talk()
        self.host_is()
        self.assertEqual(self.sent_for(self.compact(session, target={'hostId': 'b52e', 'model': 'two'})), [{**TWO, **FACTS}])

    def test_a_chat_that_may_compact_by_itself_is_sent_for_it_too(self):
        first = self.say(1)
        self.assertEqual(self.sent_for(first), [KEPT])
        self.db.settings.set(CHAT_AUTOCOMPACT, True)
        session = first['contextId']
        self.assertEqual(self.sent_for(self.say(2, session)), [KEPT, self.TINY])
        self.host_is(host_id=CHEAP, name='Cheap')
        params = chat_params(self.settings(), 'And?', [], session)
        asked = self.asked_since(params, (None, CHEAP, 'tiny'))
        self.assertTrue(self.words.split('\n\n')[1].startswith('Model for Compact: tiny on Cheap'))
        self.script.append(answering(piece('Yes.'), done()))
        self.ends(says(params, agreed=asked))
        self.db.settings.set_allowed_models('cli', [('a41d', 'one'), (CHEAP, 'tiny')])
        self.script.append(answering(piece('Yes.'), done()))
        params = chat_params(self.settings(), 'And then?', [], session)
        task = test_tool_run.in_process(self.engine).send(params, 'cli')  # a command's is never compacted by itself
        self.reach(task['id'], *rec.TERMINAL)
        self.assertEqual((self.sent_for(task), set(self.hosts)), ([KEPT], {NEAR}))


class SummaryTests(Moved, Other, NowCase):
    """An agent's run is sent for the model that may write its summary."""

    def answer(self, host=None, **kwargs):
        if kwargs['model'] == 'tiny':
            self.tiny_asked.append(host)
        return super().answer(host, **kwargs)

    def setUp(self):
        self.tiny_asked = []
        super().setUp()

    def kept(self, size):
        NowCase.kept(self, size)  # the context's, not `Guarded`'s

    def test_the_next_message_asks_about_it(self):
        task = self.worked()
        small, tiny = {**NAMED, 'hostId': 'a41d', 'model': 'small', **FACTS}, {**NAMED, **FACTS, 'address': URL}
        self.assertEqual(self.sent_for(task), [small, tiny])
        self.host_is(host_id=CHEAP, name='Cheap')
        params = agent_params('And?', SMALL, tools=TOOLS, context_id=task['contextId'])
        asked = self.asked_since(params, (None, CHEAP, 'tiny'))
        self.assertIn(f'Model for Compact: tiny on Cheap, at {FAR}', self.words)
        self.assertEqual(self.engine.instructions_preview(params)['asks'], self.words)
        self.script.append(answering(piece('Done.'), done()))
        self.assertEqual(self.ends(says(params, agreed=asked))['status']['state'], rec.COMPLETED)
        self.assertEqual(self.tiny_asked, [])

    def test_a_run_that_waited_while_it_moved_sends_it_nothing_and_its_own_model_writes(self):
        self.kept(3500)
        with self.moving(host_id=CHEAP, name='Cheap'):
            task = self.go(*[reading(number) for number in range(1, 7)], summary(), *[[piece('Done.'), done()]] * 2)
        made = self.summaries(task['id'])
        self.assertTrue(made)
        self.assertIn('Nothing was sent to it.', made[0]['insteadOf']['error'])
        self.assertEqual((self.tiny_asked, self.left), ([], []))


class AgentTests(Moved, SubagentCase):
    ROLES = {'writer': TWO}

    def params(self, context_id=None, roles=ROLES, target=ONE, **more):
        settings = {'roles': roles} if roles and context_id is None else None
        return says(agent_params('Do it.', target, tools=ON, context_id=context_id, session_settings=settings), **more)

    def test_an_agent_keeps_its_own_model_and_each_role_s_and_the_next_message_asks_of_both(self):
        self.script = [answering(piece('Done.'), done()) for _each in range(2)]
        task = self.ends(self.params())
        self.assertCountEqual(self.sent_for(task), [KEPT, {**TWO, **FACTS}])
        self.what_it_kept_is_a_window_s_alone(task)
        self.host_is()
        self.host_is(host_id='b52e', name='OpenRouter')
        asked = self.asked_since(self.params(task['contextId']), (None, 'a41d', 'one'), ('writer', 'b52e', 'two'))
        self.assertEqual(self.ends(self.params(task['contextId'], agreed=asked))['status']['state'], rec.COMPLETED)
        self.assertEqual(self.hosts, [NEAR, FAR])

    def test_an_agent_whose_host_moved_as_it_waited_sends_nothing(self):
        for target, roles in ((ONE, None), (None, {'orchestrator': ONE})):
            with self.subTest(target=target):
                self.host_is(NEAR)
                with self.moving():
                    task = self.ends(self.params(roles=roles, target=target))
                self.failed(task)
                self.refused(self.params(task['contextId'], target=target), (None if target else 'orchestrator', 'a41d', 'one'))
        self.assertEqual(self.hosts, [])

    def test_a_host_that_moved_is_not_asked_what_its_model_can_do_before_that_is_said(self):
        """The loop asks a model's details before its check where it offers `create_skill`, and a call of an agent with a level of thinking."""
        catalog = self.runtime.context.services.catalog
        real = catalog.models.side_effect
        asked = []

        def models(connection, *args, **kwargs):
            asked.append(connection.url)
            return real(connection, *args, **kwargs)
        with patch.object(catalog, 'models', side_effect=models):
            with self.moving():
                params = self.params(roles=None)
                params['metadata'][rec.EXT]['tools'] = [*ON, 'create_skill']
                self.failed(self.ends(params))
            self.assertEqual((asked, self.hosts), ([], []))
            self.host_is(NEAR)

            def moved(_kwargs):
                self.host_is(host_id='b52e', name='OpenRouter')
                return iter([piece(calls=[spawn('Look.', name='a', role='writer', thinking='high')]), done()])
            self.script = [moved, answering(piece('Done.'), done())]
            task = self.ends(self.params())
        self.assertEqual((task['status']['state'], self.asked, self.left), (rec.COMPLETED, {}, []))
        self.assertEqual([host for host in asked if host == FAR], [])

    def test_a_role_s_host_that_moved_as_the_agent_worked_is_sent_nothing(self):
        self.child('Look.', answering(piece('Looked.'), done()))

        def moved(_kwargs):
            self.host_is(host_id='b52e', name='OpenRouter')
            return iter([piece(calls=[spawn('Look.', name='a', role='writer')]), done()])
        self.script = [moved, answering(piece(calls=[wait('a', seconds=30)]), done()), answering(piece('Done.'), done())]
        task = self.ends(self.params())
        self.assertEqual((task['status']['state'], self.asked, self.left), (rec.COMPLETED, {}, []))
        self.asked_since(self.params(task['contextId']), ('writer', 'b52e', 'two'))

    def test_a_role_the_person_bound_in_the_tab_goes_by_what_its_host_was_then(self):
        chosen = {'role': 'writer', **TWO, **FACTS}
        self.host_is(host_id='b52e', name='OpenRouter')
        item, = self.refused(self.params(chosen=[chosen]), ('writer', 'b52e', 'two'))
        self.assertTrue(item['chosen'])
        self.assertTrue(self.words.startswith('This is not what it was when you chose it.'), self.words)
        self.script = [answering(piece('Done.'), done()) for _each in range(4)]
        task = self.ends(self.params(chosen=[chosen], agreed=[item]))
        self.assertIn({**TWO, **AWAY_NOW}, self.sent_for(task))
        session = task['contextId']
        # Bound by the settings alone it is taken as its host is; so is a choice of another model, or of the session's own.
        self.ends(self.params())
        self.ends(self.params(chosen=[picked('two', 'b52e'), {**chosen, 'model': 'three'}]))
        # Bound again between two runs, when its host was near: judged by that, not by the run before.
        item, = self.refused(self.params(session, chosen=[chosen]), ('writer', 'b52e', 'two'))
        self.assertTrue(item['chosen'])
        for wrong in ({**chosen, 'role': ''}, {**chosen, 'more': 1}, {'role': 'writer', **TWO}):
            with self.subTest(wrong=wrong), self.assertRaises(InvalidParamsError):
                self.engine.send(self.params(chosen=[wrong]))

    def test_a_role_the_person_bound_is_the_project_s_default_no_more(self):
        kept = part(None, writer={**TWO, **FACTS})
        self.host_is(host_id='b52e', name='OpenRouter')
        self.script = [answering(piece('Done.'), done())]
        now = {'role': 'writer', **TWO, **AWAY_NOW}
        self.refused(self.params(kept=kept), ('writer', 'b52e', 'two'))
        self.assertIsNone(self.kept(self.ends(self.params(kept=kept, chosen=[now]))['contextId']))

    def test_a_model_chosen_on_the_question_of_a_role_is_kept(self):
        self.host_is(host_id='b52e', name='OpenRouter')
        self.script = [answering(piece(calls=[{'function': {'name': 'generate_text', 'arguments': {'prompt': 'Hi', 'role': 'writer'}}}]), done()),
                       answering(piece('Hello.'), done()), answering(piece('Done.'), done())]
        params = self.params(roles=None)
        params['metadata'][rec.EXT]['tools'] = ['generate_text']
        task = self.ends(params)
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        entry = ev.resume_entry(self.closing(task['id'])['outcome']['interrupts'][0]['id'], payload={**TWO, 'remember': 'session'})
        self.engine.send(test_decision_run.test_engine.answer(task['id'], [entry], int(self.task(task['id'])['generation'])))
        self.reach(task['id'], *rec.TERMINAL)
        self.assertEqual((self.sent_for(task), self.hosts), ([KEPT, {**TWO, **AWAY_NOW}], [NEAR, FAR, NEAR]))
        self.host_is(THIRD, host_id='b52e', name='OpenRouter')
        self.asked_since(self.params(task['contextId']), ('writer', 'b52e', 'two'))

    def test_a_model_the_agent_names_itself_is_not_asked_about(self):
        self.child('Look.', answering(piece('Looked.'), done()))
        self.host_is(host_id='b52e', name='OpenRouter')
        self.script = [answering(piece(calls=[spawn('Look.', name='a', model={'host': 'b52e', 'name': 'two'})]), done()),
                       answering(piece(calls=[wait('a', seconds=30)]), done()), answering(piece('Done.'), done())]
        task = self.ends(self.params(roles=None))
        self.assertEqual((task['status']['state'], len(self.asked['Look.'])), (rec.COMPLETED, 1))
        self.assertEqual(self.sent_for(task), [KEPT])


class PlaceTests(Moved, SubagentCase):
    """What a tab's picker is told of a role's model (`sessions/get`'s `asksOf` with `role`): what the send would ask of it in that place."""
    AWAY_TWO = {**TWO, **AWAY_NOW}

    def begun(self, kept=None, roles=None):
        self.script = [answering(piece('Done.'), done())]
        settings = {'roles': roles} if roles else None
        return self.ends(says(agent_params('Do it.', ONE, tools=ON, session_settings=settings), kept))['contextId']

    def next_one(self, session):
        return agent_params('And?', ONE, tools=ON, context_id=session)

    def test_a_role_on_a_far_host_that_never_changed_is_not_held_by_the_session_s_near_default(self):
        self.host_is(host_id='b52e', name='OpenRouter')
        for named, kept, roles in (('project', part(writer=self.AWAY_TWO), {'writer': TWO}), ('no entry', part(), {'writer': TWO}), ('none', None, {'writer': TWO})):
            with self.subTest(session=named):
                session = self.begun(kept, roles)
                self.assertEqual(self.asks(session, TWO, role='writer'), [])
                self.script = [answering(piece('Again.'), done())]
                self.assertEqual(self.ends(self.next_one(session))['status']['state'], rec.COMPLETED)

    def test_a_role_whose_host_changed_is_told_as_the_send_tells_it(self):
        for named, kept in (('project', part(writer={**TWO, **FACTS})), ('none', None)):
            with self.subTest(session=named):
                self.host_is(NEAR, host_id='b52e', name='OpenRouter')
                session = self.begun(kept, {'writer': TWO})
                self.assertEqual(self.asks(session, TWO, role='writer'), [])
                self.host_is(host_id='b52e', name='OpenRouter')
                self.assertEqual(self.asks(session, TWO, role='writer'), [('writer', 'b52e', 'two')])
                self.assertEqual(self.asks(session, ONE), [])  # the session's own is near as it was
                self.refused(self.next_one(session), ('writer', 'b52e', 'two'))

    def test_one_of_which_no_run_kept_anything_goes_by_the_default_s_own_entry_for_the_role(self):
        for named, kept, asked in (('project', part(writer={**TWO, **FACTS}), [('writer', 'b52e', 'two')]), ('none', None, [])):
            with self.subTest(session=named):
                self.host_is(NEAR, host_id='b52e', name='OpenRouter')
                session = self.begun(kept)
                self.assertEqual(self.sent_for({'id': self.engine.list_tasks({'contextId': session})['tasks'][0]['id']}), [KEPT])
                self.engine.update_session({'contextId': session, 'settingsChange': {'roles': {'writer': TWO}}})
                self.host_is(host_id='b52e', name='OpenRouter')
                self.assertEqual(self.asks(session, TWO, role='writer'), asked)
                if asked:
                    self.refused(self.next_one(session), *asked)
                else:
                    self.script = [answering(piece('Again.'), done())]
                    self.assertEqual(self.ends(self.next_one(session))['status']['state'], rec.COMPLETED)

    def test_who_reads_what_is_asked_is_given_what_they_may_have_of_it(self):
        """A window all of it; a command the person typed what its words say, the host's old address with it; and a marked connection that
        something is asked, and nothing of what was kept."""
        session = self.begun(None, {'writer': TWO})
        self.host_is(host_id='b52e', name='OpenRouter')
        self.host_is()
        for place, role, model in (({}, None, ONE), ({'role': 'writer'}, 'writer', TWO)):
            for kind, marked in (('window', False), ('command', False), ('command', True), ('window', True)):
                with self.subTest(place=place, kind=kind, marked=marked), self.connected(kind, marked) as client:
                    item, = client.get_session({'contextId': session, 'asksOf': {**model, **place}})['asks']
                    if marked:
                        self.assertEqual(item, {'role': role, **model})
                        continue
                    self.assertEqual((item['address'], item['was']['address']), (FAR, NEAR))
                    self.assertEqual('hostName' in item['was'], kind == 'window')
                    if kind == 'command':
                        self.assertEqual(set(item['was']), {'hostId', 'model', 'typeName', *FACTS})
                        self.assertIn(f'In place of the same model at {NEAR}.', project_models.body([item], str))

    def test_what_asks_of_may_say(self):
        session = self.begun()
        for wrong in ({'role': 5}, {'leads': 'writer'}, {'role': 'writer', 'more': 1}, {'leads': None}):
            with self.subTest(wrong=wrong), self.connected('window') as client, self.assertRaises(InvalidParamsError):
                client.get_session({'contextId': session, 'asksOf': {**ONE, **wrong}})


class RecipeTests(Moved, RecipeCase):
    def test_a_recipe_goes_by_what_it_kept_and_its_session_s_next_run_is_asked(self):
        self.db.settings.bind_role('orchestrator', 'a41d', 'one')
        self.script = [answering(piece('Done.'), done())]
        task = self.ends(recipe_params(document=prompted('Look.')))
        self.assertIn(KEPT, self.sent_for(task))
        self.host_is()
        self.asked_since(recipe_params(document=prompted('Look.'), context_id=task['contextId']), ('orchestrator', 'a41d', 'one'))
        self.host_is(NEAR)
        with self.moving():
            self.failed(self.ends(recipe_params(document=prompted('Look.'))))
        self.assertEqual(self.hosts, [NEAR])

    ASKS = steps(('generate_text', {'prompt': 'Hi', 'model': {'host': '{{host}}', 'name': 'two'}}),
                 ('generate_text', {'prompt': 'Hi', 'model': {'host': 'Local', 'name': 'one'}}),
                 variables=[{'name': 'host', 'type': 'text', 'label': 'Host'}])

    def replays(self, context_id=None):
        return recipe_params(document=self.ASKS, values={'host': 'OpenRouter'}, context_id=context_id)

    def test_each_model_its_steps_name_is_kept_and_the_next_run_asks(self):
        self.script = [answering(piece('Hello.'), done()) for _each in range(4)]
        task = self.ends(self.replays())
        self.assertEqual((task['status']['state'], self.sent_for(task)), (rec.COMPLETED, [{**TWO, **FACTS}, KEPT]))
        self.host_is(host_id='b52e', name='OpenRouter')
        again = self.replays(task['contextId'])
        asked = self.asked_since(again, (None, 'b52e', 'two'))
        self.assertIn(f'A model the recipe names: two on OpenRouter, at {FAR}\nIn place of the same model at {NEAR}.\n{AWAY}', self.words)
        self.assertEqual(self.ends(says(again, agreed=asked))['status']['state'], rec.COMPLETED)
        self.assertEqual(self.hosts, [NEAR, NEAR, FAR, NEAR])

    def test_one_that_waited_while_it_moved_sends_it_nothing_by_a_near_name_neither(self):
        near = steps(('generate_text', {'prompt': 'Hi', 'model': {'host': 'OpenRouter', 'name': 'TWO'}}))
        for params in (self.replays(), recipe_params(document=near)):
            self.host_is(NEAR, host_id='b52e', name='OpenRouter')
            with self.subTest(params=params), self.moving(host_id='b52e', name='OpenRouter'):
                task = self.ends(params)
                self.assertEqual(task['status']['state'], rec.FAILED)
                self.assertIn('not what it was when this message was sent', str(task['status']))
        self.assertEqual((self.hosts, self.left), ([], []))

    def test_one_a_step_names_by_a_result_is_kept_as_the_step_comes_to_it(self):
        document = steps(('kit_store', {'kind': 'text', 'text': 'two'}),
                         ('generate_text', {'prompt': 'Hi', 'model': {'host': 'OpenRouter', 'name': '{{text#1}}'}}))
        self.host_is(host_id='b52e', name='OpenRouter')
        self.script = [answering(piece('Hello.'), done())]
        with patch.object(models_led, 'kept', side_effect=models_led.kept) as first:
            task = self.ends(recipe_params(document=document))
        self.assertEqual((task['status']['state'], self.hosts), (rec.COMPLETED, [FAR]))
        self.assertNotIn('two', str(first.call_args_list))
        self.assertIn({**TWO, **AWAY_NOW}, self.sent_for(task))
        self.what_it_kept_is_a_window_s_alone(task)
        self.host_is(THIRD, host_id='b52e', name='OpenRouter')
        self.assertEqual(self.engine.get_session({'contextId': task['contextId'], 'asksOf': TWO})['asks'][0]['was']['address'], FAR)


class RecipeChildTests(Moved, RecipeChildCase):
    """A saved recipe run as a sub-agent, with a model of its own: what it binds is kept as it is started."""

    def runs(self, *more, **roles):
        self.chosen = [self.keep(recipe_doc(prompt='Look.', variables=[], roles={'orchestrator': TWO}, **more[0] if more else {}))['id']]
        settings = {'roles': roles} if roles else None
        return agent_params('Do it.', ONE, tools=ON, agent_recipes=self.chosen, session_settings=settings)

    def test_its_models_are_kept_for_the_run_from_then_on(self):
        self.child('Look.', answering(piece('Looked.'), done()))
        self.host_is(host_id='b52e', name='OpenRouter')
        self.script = [answering(piece(calls=[spawn_recipe('Summarise', name='a')]), done()),
                       answering(piece(calls=[wait('a', seconds=30)]), done()), answering(piece('Done.'), done())]
        params = self.runs({'tools': []})
        with patch.object(models_led, 'kept', side_effect=models_led.kept) as first:
            task = self.ends(params)
        self.assertEqual((task['status']['state'], len(self.asked['Look.'])), (rec.COMPLETED, 1))
        self.assertNotIn('two', str(first.call_args_list))
        self.assertEqual(self.sent_for(task), [KEPT, {**TWO, **AWAY_NOW}])
        self.what_it_kept_is_a_window_s_alone(task)

    def test_one_whose_host_moved_as_the_agent_worked_is_sent_nothing(self):
        self.child('Look.', answering(piece('Looked.'), done()))

        def moved(_kwargs):
            self.host_is(host_id='b52e', name='OpenRouter')
            return iter([piece(calls=[spawn_recipe('Summarise', name='a')]), done()])
        self.script = [moved, answering(piece(calls=[wait('a', seconds=30)]), done()), answering(piece('Done.'), done())]
        task = self.ends(self.runs({'tools': []}, writer={'hostId': 'b52e', 'model': 'three'}))  # the parent kept another model of that host
        self.assertEqual((task['status']['state'], self.asked, self.left), (rec.COMPLETED, {}, []))
        self.assertIn({**TWO, **FACTS}, self.sent_for(task))


class DecisionTests(Moved, test_decision_run.DecisionCase):
    def test_a_decision_is_sent_where_it_was_when_it_was_asked_or_nowhere(self):
        params = decision_params(self.settings(), 'The invoice was charged twice.')
        with self.moving():
            task = self.ends(params)
        self.failed(task)
        self.assertEqual(self.sent_for(task), [{**KEPT, 'model': 'seeing'}])
        self.decide.assert_not_called()
        again = decision_params(self.settings(), 'The invoice.', context_id=task['contextId'])
        asked = self.asked_since(again, (None, 'a41d', 'seeing'))
        self.assertEqual(self.ends(says(again, agreed=asked))['status']['state'], rec.COMPLETED)
        self.decide.assert_called_once()
        self.what_it_kept_is_a_window_s_alone(task)


class ImageTests(Moved, test_image_run.ImageCase):
    def test_an_image_is_sent_where_it_was_when_it_was_asked_or_nowhere(self):
        params = image_params(self.settings(), 'A lighthouse at dusk')
        with self.moving(NEAR, paid=True):
            task = self.ends(params)
        self.failed(task)
        self.assertEqual(self.sent_for(task), [{**KEPT, 'model': 'painter'}])
        self.generate_image.assert_not_called()
        again = image_params(self.settings(), 'A lighthouse', context_id=task['contextId'])
        asked = self.asked_since(again, (None, 'a41d', 'painter'))
        self.assertEqual(self.ends(says(again, agreed=asked))['status']['state'], rec.COMPLETED)
        self.generate_image.assert_called_once()
        self.what_it_kept_is_a_window_s_alone(task)


class GenerateTests(Moved, GenerateCase):
    def test_a_single_response_too(self):
        with self.moving():
            task = self.ends(generate_params(self.settings(), 'Describe a lantern.'))
        self.failed(task)
        self.assertEqual((self.generated, self.sent_for(task)), ([], [KEPT]))
        again = generate_params(self.settings(), 'Describe it.', context_id=task['contextId'])
        asked = self.asked_since(again, (None, 'a41d', 'one'))
        self.assertEqual(self.ends(says(again, agreed=asked))['status']['state'], rec.COMPLETED)
        self.assertEqual(len(self.generated), 1)
        self.what_it_kept_is_a_window_s_alone(task)


class ComparisonTests(Moved, ComparisonCase):
    def test_no_column_is_sent_where_a_host_of_one_moved_and_the_next_asks_of_that_one(self):
        with self.moving(host_id='b52e', name='OpenRouter'):
            task = self.reach(self.send()['id'], *rec.TERMINAL)
        self.failed(task)
        self.assertEqual((self.calls, self.sent_for(task)), ([], [KEPT, {**TWO, **FACTS}]))
        params = self.again(task['contextId'])
        asked = self.asked_since(params, (None, 'b52e', 'two'))
        self.assertIn('A model of this session: two on OpenRouter', self.words)
        task = self.ends(says(params, agreed=asked))
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(len(self.calls), 2)
        self.what_it_kept_is_a_window_s_alone(task)

    def test_each_is_judged_by_its_own_choice(self):
        self.host_is()
        both = [picked(), picked('two', 'b52e')]
        self.refused(says(self.again(), chosen=both), (None, 'a41d', 'one'))
        self.host_is(host_id='b52e', name='OpenRouter')
        self.refused(says(self.again(), chosen=both), (None, 'a41d', 'one'), (None, 'b52e', 'two'))
        self.refused(says(self.again(), chosen=both[1:]), (None, 'b52e', 'two'))
        with self.assertRaises(InvalidParamsError):
            self.engine.send(says(self.again(), chosen=[]))
        self.assertEqual(self.calls, [])

    def again(self, context_id=None):
        from src.comparison import send_params
        return send_params(self.settings(), self.targets(), 'Name a flower.', (), context_id)


class ConversationTests(Moved, ConversationCase):
    def test_neither_side_is_sent_anything_where_a_host_of_one_moved_as_it_waited(self):
        with self.moving(host_id='b52e', name='OpenRouter'):
            task = self.reach(self.send()['id'], *rec.TERMINAL)
        self.failed(task)
        self.assertEqual((self.calls, self.sent_for(task)), ([], [KEPT, {**TWO, **FACTS}]))
        self.what_it_kept_is_a_window_s_alone(self.reach(self.send()['id'], *rec.TERMINAL))


class CallTests(Moved, test_tool_run.ToolCase):
    """A command's one call is kept too, for the wait until it runs."""

    def test_a_typed_call_keeps_the_host_it_names(self):
        params = tool_run.send_params('generate_text', {'prompt': 'Hi', 'model': {'host': 'Local', 'name': 'one'}})
        self.db.settings.set_allowed_models('cli', [('a41d', 'one')])
        with self.moving():
            task = test_tool_run.in_process(self.engine).send(params, 'cli')
        self.assertEqual(self.sent_for(task), [KEPT])
        self.reach(task['id'], *rec.TERMINAL)
        self.what_it_kept_is_a_window_s_alone(task)
        self.assertIn('Nothing was sent to it. Send it again', str([event for _s, event in self.stored(task['id'])]))
        self.assertEqual(self.left, [])


engine_modes.over_socket(globals(), test_decision_run.test_engine.EngineCase, {})


if __name__ == '__main__':
    unittest.main()
