"""The question before a model a project's default did not mean is used (step 23, WP-436): what the engine refuses until the person
says yes, in both forms of the engine (`engine_modes`), and what left to which host by then. A chat's, a decision's, an image's and
an agent's run, with its roles' models as a sub-agent, a tool or a summary uses them, and a recipe's, which has none of it; a yes, of which
facts it is and how long it holds; a host changed while a run waits; the person's own choice; Run Again and Edit; Count Exactly, Compact
and Autocompact; who may say yes; Use This from Now On; Paid hosts beside it; and the words, names shown as they are.

Every host is scripted: `chat`, `decide` and `generate_image` are replaced for each provider, and `Transport.response`, through
which every request leaves, records and refuses. The far addresses are names under `.invalid`, which nothing connects to."""
from dataclasses import replace
import sqlite3
import threading
import unittest
from unittest.mock import patch

import engine_modes
import test_decision_run
import test_image_run
import test_tool_run
from engine_kind import WAIT
from src import project_giving, project_models
from src.agent import saved
from src.agent.compact_run import Look
from src.agent.request import recipe_params, send_params as agent_params
from src.chat_run import edit_params, regenerate_params, send_params as chat_params
from src.decision_run import send_params as decision_params
from src.engine import events as ev
from src.engine import project_models as models_led
from src.engine import records as rec
from src.engine.engine import MAX_RUNNING, Engine, Holder
from src.engine.errors import EngineError, InvalidParamsError, ProjectModelsError, ProjectRefusedError
from src.image_run import send_params as image_params
from src.providers import LOCAL_SERVER, OllamaProvider, ProviderError, provider_class
from src.providers.transport import Transport
from src.settings_registry import CHAT_AUTOCOMPACT
from provider_fixture import provider_patch
from test_agent_stuck import gated
from test_agent_subagents import ON, SubagentCase, spawn, wait
from test_agent_summary import TOO_LONG, TOOLS, reading, summary
from test_chat_run import LoopCase, answering, broken, done, piece
from test_compact_chat import CompactChatCase
from test_compact_now import NowCase
from test_compact_writer import CHEAP, NAMED, URL, Other
from test_recipe_run import RecipeCase, prompted

NEAR, FAR = 'http://127.0.0.1:9', 'https://models.invalid/v1'
FACTS = {'hostType': 'ollama', 'address': NEAR, 'near': True, 'paid': False}
ONE = {'hostId': 'a41d', 'model': 'one'}
TWO = {'hostId': 'b52e', 'model': 'two'}
KEPT = {**ONE, **FACTS}
MARKUP = '<b>&amp; “far”</b>'
FIRST = 'This is not what the project’s default was saved with. Nothing has been sent.'
AWAY = 'This is not on your computer or network.'
PAID = 'This host is marked as paid.'
LAST = 'Send a message in this session from Tureen’s window to be asked.'


def part(target=KEPT, **roles):
    return project_models.part('p1', target, roles)


class Guarded:
    """What a case of any kind shares: nothing leaves this process, and what would is in `left`."""

    def setUp(self):
        self.left = left = []

        def response(_transport, url, *_args, **_kwargs):
            left.append(url() if callable(url) else url)
            raise ProviderError('Nothing leaves a test.')
        guard = patch.object(Transport, 'response', response)
        guard.start()
        self.addCleanup(guard.stop)
        super().setUp()

    def host_is(self, address=FAR, host_id='a41d', name='Local', paid=None):
        self.db.hosts.update_host(host_id, name, address, False)
        self.db.settings.set_paid(host_id, paid)

    def counts(self):
        with self.db._get_conn() as conn:
            return [conn.execute(f'SELECT count(*) FROM {table}').fetchone()[0] for table in ('sessions', 'runs')]

    def refused(self, params, *asked):
        """The params refused, with these (role, host id, model) asked about, nothing of them stored and nothing sent; what was asked."""
        before, left = self.counts(), list(self.left)
        with self.assertRaises(ProjectModelsError) as caught:
            self.engine.send(params)
        models = caught.exception.data['models']
        self.assertEqual([(item['role'], item['hostId'], item['model']) for item in models], list(asked))
        self.assertEqual((self.counts(), self.left), (before, left))
        self.words = str(caught.exception)
        return models

    def ends(self, params):
        task = self.engine.send(params)
        return self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)

    def kept(self, context_id):
        return (self.engine.get_session({'contextId': context_id})['settings'] or {}).get(project_models.PART)


def picked(model='one', host_id='a41d', **facts):
    """The person's own choice, as the window says it."""
    return {'hostId': host_id, 'model': model, **FACTS, **facts}


def says(params, kept=None, chosen=None, agreed=None):
    return project_models.with_metadata(params, rec.EXT, kept, chosen, agreed)


class ChatTests(Guarded, LoopCase):
    def params(self, context_id=None, kept=part(), model='one', text='Hello', **more):
        return says(chat_params(self.settings(model), text, [], context_id), kept if context_id is None else None, **more)

    def test_what_is_as_it_was_kept_or_got_no_worse_is_not_asked(self):
        self.ends(self.params())
        self.db.hosts.update_host('a41d', 'Renamed', 'http://localhost:9', False)  # another name and another near address
        self.ends(self.params())
        self.host_is()
        self.ends(self.params(kept=part({**KEPT, 'near': False, 'address': FAR})))  # far as it was, and where it was
        self.ends(self.params(kept=None))  # no project's default at all
        self.assertEqual(self.hosts, [NEAR, 'http://localhost:9', FAR, FAR])

    def test_a_host_moved_away_or_made_paid_is_asked_and_so_is_one_of_which_nothing_is_known(self):
        bare = part(ONE)
        self.ends(self.params(kept=bare))
        self.host_is(NEAR, paid=True)
        self.refused(self.params(), (None, 'a41d', 'one'))
        self.assertEqual(self.words, '\n\n'.join((FIRST, f'The model of this session: one on Local, at {NEAR}\n{PAID}', LAST)))
        self.refused(self.params(kept=bare), (None, 'a41d', 'one'))
        self.host_is(paid=False)
        self.refused(self.params(kept=bare), (None, 'a41d', 'one'))
        self.host_is(name=MARKUP, paid=True)
        item, = self.refused(self.params(), (None, 'a41d', 'one'))
        self.assertEqual(self.words, '\n\n'.join((FIRST, '\n'.join((
            f'The model of this session: one on {MARKUP}, at {FAR}', f'In place of the same model at {NEAR}.', AWAY, PAID)), LAST)))
        self.assertEqual((item['near'], item['paid'], item['was']['hostName']), (False, True, MARKUP))
        self.assertEqual(self.hosts, [NEAR])

    def test_a_model_in_the_place_of_one_that_is_gone_is_judged_by_that_one(self):
        gone = part({'hostId': 'gone', 'model': '<i>old</i>', **FACTS})
        self.ends(self.params(kept=gone))  # the app's own is near and free
        self.host_is()
        self.refused(self.params(kept=gone), (None, 'a41d', 'one'))
        self.assertEqual(self.words, '\n\n'.join((FIRST, '\n'.join((
            f'The model of this session: one on Local, at {FAR}', f'In place of <i>old</i> on {NEAR}.', AWAY)), LAST)))
        self.assertEqual(self.hosts, [NEAR])

    def test_a_yes_holds_for_the_session_and_no_other_until_the_host_changes(self):
        self.host_is()
        asked = self.refused(self.params(), (None, 'a41d', 'one'))
        task = self.ends(self.params(agreed=asked))
        session = task['contextId']
        self.assertEqual((task['status']['state'], self.hosts), (rec.COMPLETED, [FAR]))
        self.assertEqual(self.kept(session), {'project': 'p1', 'target': {**ONE, **FACTS, 'near': False, 'address': FAR, 'yes': True}})
        self.ends(self.params(session))
        self.restart()
        self.ends(self.params(session))
        self.refused(self.params(), (None, 'a41d', 'one'))  # another new session of the project
        self.refused(self.params(session, model='two'), (None, 'a41d', 'two'))  # and another model of this one
        self.host_is('https://other.invalid/v1')
        self.refused(self.params(session), (None, 'a41d', 'one'))
        self.host_is(paid=True)
        self.refused(self.params(session), (None, 'a41d', 'one'))
        self.assertEqual(self.hosts, [FAR] * 3)

    def test_an_answer_for_another_model_another_host_or_an_older_address_is_none(self):
        self.host_is()
        asked, = self.refused(self.params(), (None, 'a41d', 'one'))
        for other in ({'model': 'two'}, {'hostId': 'b52e'}, {'address': NEAR}, {'paid': True}, {'role': 'writer'}, {'hostType': 'openai'}):
            with self.subTest(other=other):
                self.refused(self.params(agreed=[{**asked, **other}]), (None, 'a41d', 'one'))
        self.host_is('https://other.invalid/v1')  # changed between the question and the answer
        self.refused(self.params(agreed=[asked]), (None, 'a41d', 'one'))
        self.assertEqual(self.hosts, [])

    def test_a_yes_is_of_what_was_asked_though_the_host_changes_before_it_is_written(self):
        """The host's row changed between the look and the write: the run is stored with the yes it was given, and sends nothing."""
        inner = getattr(self.engine, 'inner', self.engine)
        look, elsewhere = models_led.check, 'https://other.invalid/v1'

        def moved(*args):
            look(*args)
            self.host_is(elsewhere)
        gone = part({'hostId': 'gone', 'model': 'old', **FACTS})
        old = self.ends(self.params())['contextId']
        for kept, session, address in ((part(), None, FAR), (None, old, FAR), (gone, None, NEAR)):
            with self.subTest(session=session, address=address):
                self.host_is(address)
                asked = self.refused(self.params(session, kept), (None, 'a41d', 'one')) if address == FAR else None
                with patch.object(models_led, 'check', moved):
                    task = self.ends(self.params(session, kept, agreed=asked))
                self.assertEqual(task['status']['state'], rec.FAILED)
                yes = {'near': False, 'yes': True} if asked else {}
                self.assertEqual(self.kept(task['contextId'])['target'], {**KEPT, 'address': address, **yes})
                self.refused(self.params(task['contextId']), (None, 'a41d', 'one'))
        self.assertEqual((self.hosts, inner.idle), ([NEAR], True))

    def test_run_again_and_edit_are_asked_too(self):
        """With the very params the window makes of them."""
        task = self.ends(self.params())
        session, trees = task['contextId'], [self.tree(task['id'])]
        self.host_is()
        for params in (regenerate_params(self.settings(), trees, session), edit_params(self.settings(), trees, 'Other', [], session)):
            asked = self.refused(params, (None, 'a41d', 'one'))
        self.assertEqual(self.ends(says(params, agreed=asked))['status']['state'], rec.COMPLETED)
        self.assertEqual(self.hosts, [NEAR, FAR])

    def test_a_host_of_another_type_after_a_yes_is_said(self):
        self.host_is()
        session = self.ends(self.params(agreed=self.refused(self.params(), (None, 'a41d', 'one'))))['contextId']
        self.db.hosts.update_host('a41d', 'Local', FAR, False, provider='openai')
        self.refused(self.params(session), (None, 'a41d', 'one'))
        types = [provider_class(kind).label for kind in ('openai', 'ollama')]
        self.assertEqual(self.words.split('\n\n')[1], '\n'.join((
            f'The model of this session: one on Local, at {FAR}', 'This host is now {}; it was {}.'.format(*types), AWAY)))
        self.assertEqual(self.hosts, [FAR])

    def test_the_person_s_own_choice_is_judged_by_its_host_as_they_chose_it(self):
        self.host_is()
        chosen = picked('two')
        item, = self.refused(self.params(model='two', chosen=chosen), (None, 'a41d', 'two'))
        self.assertEqual(self.words, '\n\n'.join((
            'This is not what it was when you chose it. Nothing has been sent.',
            f'The model of this session: two on Local, at {FAR}\nIn place of the same model at {NEAR}.\n{AWAY}', LAST)))
        self.refused(self.params(chosen=chosen), (None, 'a41d', 'one'))  # a choice of another model is none of this one
        self.assertIn(FIRST, self.words)
        away = picked('two', address=FAR, near=False)
        self.host_is(paid=True)
        self.refused(self.params(model='two', chosen=away), (None, 'a41d', 'two'))
        self.assertTrue(self.words.split('\n\n')[1].endswith(f'at {FAR}\n{PAID}'))
        self.host_is()
        task = self.ends(self.params(model='two', chosen=chosen, agreed=[item]))
        self.assertEqual(self.kept(task['contextId'])['target'], {**away, 'yes': True})
        self.assertEqual(self.hosts, [FAR])
        for wrong in (True, ONE, {**chosen, 'yes': True}):
            with self.subTest(wrong=wrong), self.assertRaises(InvalidParamsError):
                self.engine.send(self.params(chosen=wrong))

    def test_only_a_window_says_what_the_person_chose_or_agreed_to(self):
        self.host_is()
        asked = self.refused(self.params(), (None, 'a41d', 'one'))
        before = self.counts()
        for profile in ('cli', 'mcp'):
            self.db.settings.set_allowed_models(profile, [('a41d', 'one')])
        senders = [lambda params, each=each: test_tool_run.in_process(self.engine).send(params, each) for each in ('cli', 'mcp')]
        if getattr(self, 'mode', None) == 'socket':
            senders.append(test_tool_run.ToolCase.client_of(self, 'command').send)
        for send in senders:
            for key, given in ((project_models.CHOSEN, {'chosen': picked()}), (project_models.AGREED, {'agreed': asked})):
                with self.subTest(key=key), self.assertRaisesRegex(InvalidParamsError, f'only the window may send {key}'):
                    send(self.params(**given))
            with self.assertRaises(ProjectModelsError):
                send(self.params())
        self.assertEqual((self.counts(), self.hosts), (before, []))

    def test_the_person_s_own_choice_is_not_asked_and_is_the_default_s_no_more(self):
        self.host_is()
        task = self.ends(self.params(model='two', chosen=picked('two', address=FAR, near=False)))
        self.assertIsNone(self.kept(task['contextId']))
        self.ends(self.params(task['contextId']))
        self.assertEqual(self.hosts, [FAR, FAR])

    def test_a_yes_is_written_by_the_engine_alone(self):
        self.host_is()
        with self.assertRaises(InvalidParamsError):
            self.engine.send(self.params(kept=part({**KEPT, 'near': False, 'address': FAR, 'yes': True})))
        with self.assertRaises(InvalidParamsError):
            self.engine.send(self.params(kept=part({**ONE, 'near': True})))
        task = self.ends(self.params(agreed=self.refused(self.params(), (None, 'a41d', 'one'))))
        held = self.kept(task['contextId'])
        self.engine.update_session({'contextId': task['contextId'], 'settings': {'overrides': {'limits.max_turns': 3}}})
        self.assertEqual(self.kept(task['contextId']), held)

    def test_a_host_moved_while_the_run_waits_is_not_asked_and_the_next_message_is_refused(self):
        entered, release = self.held_slot()
        waiting = self.engine.send(self.params())
        self.assertTrue(entered.is_set())
        self.host_is()
        release.set()
        task = self.reach(waiting['id'], *rec.TERMINAL)
        self.assertEqual(task['status']['state'], rec.FAILED)
        self.assertIn('Nothing was sent to it.', str(task['status']))
        self.assertEqual(self.hosts, [NEAR] * MAX_RUNNING)  # those of the runs that held the workers
        self.refused(self.params(waiting['contextId']), (None, 'a41d', 'one'))

    def held_slot(self):
        """Runs without a part that hold every worker of the engine until `release` is set, so that the next waits its turn:
        one alone would leave three workers free, and the next run would look at its host while the test changes it."""
        release = threading.Event()
        self.addCleanup(release.set)
        for _each in range(MAX_RUNNING):
            entered = threading.Event()
            self.script.append(gated(entered, release, piece('First.'), done()))
            self.engine.send(self.params(kept=None))
            self.assertTrue(entered.wait(WAIT))
        return entered, release

    def test_a_question_answered_after_the_host_moved_is_refused_and_waits_on(self):
        self.engine.set_setting({'key': 'approval.read', 'value': 'always'})
        self.script = [answering(piece(calls=[{'function': {'name': 'kit_read', 'arguments': {'key': 'a'}}}]), done())]
        task = self.ends(says(chat_params(self.settings(), 'Look.', tool_names=['kit_read']), part()))
        self.assertIn(task['status']['state'], rec.WAITING)
        self.host_is()
        with self.assertRaises(ProjectModelsError):
            self.respond(task['id'], 'allow_once')
        self.assertEqual((self.task(task['id'])['status']['state'], self.kit['kit_read'].calls, self.hosts), (task['status']['state'], [], [NEAR]))

    def test_count_exactly_and_compact_send_nothing_either(self):
        session = self.ends(self.params())['contextId']
        self.host_is()
        with patch.object(Look, 'worth', property(lambda _look: True)), self.assertRaises(ProjectModelsError):
            self.engine.compact_session({'contextId': session})
        with patch.object(OllamaProvider, 'capabilities', replace(LOCAL_SERVER, exact_count=True)), \
                self.assertRaises(ProjectModelsError):
            self.engine.count_tokens(self.params(session))
        self.assertEqual((self.hosts, self.left), ([NEAR], []))

    def full(self):
        """No session's settings can be written, as on a full disk, until the returned call."""
        def run(sql):
            with self.db._get_conn() as conn:
                conn.execute(sql)
                conn.commit()
        run("CREATE TRIGGER full BEFORE UPDATE OF settings ON sessions BEGIN SELECT RAISE(ABORT, 'The disk is full (a test)'); END")
        return lambda: run('DROP TRIGGER full')

    def test_a_yes_that_cannot_be_kept_leaves_nothing_of_the_run_and_the_session_takes_the_next_message(self):
        session = self.ends(self.params())['contextId']
        self.host_is()
        asked = self.refused(self.params(session), (None, 'a41d', 'one'))
        before, mended = (self.counts(), self.hosts[:]), self.full()
        with self.assertRaisesRegex(EngineError, 'The disk is full'):
            self.engine.send(self.params(session, agreed=asked))
        self.assertEqual((self.counts(), self.hosts), before)
        mended()
        self.assertEqual(self.ends(self.params(session, agreed=asked))['status']['state'], rec.COMPLETED)

    def test_a_yes_that_cannot_be_kept_leaves_nothing_of_a_compact_either(self):
        session = self.ends(self.params())['contextId']
        self.host_is()
        with patch.object(Look, 'worth', property(lambda _look: True)):
            with self.assertRaises(ProjectModelsError) as caught:
                self.engine.compact_session({'contextId': session})
            given = {'contextId': session, 'modelsAgreed': project_models.answer(caught.exception.data['models'])}
            before, mended = self.counts(), self.full()
            with self.assertRaisesRegex(EngineError, 'The disk is full'):
                self.engine.compact_session(given)
            self.assertEqual(self.counts(), before)
            mended()
            made = self.engine.compact_session(given)
        self.reach(made['taskId'], *rec.TERMINAL)

    def test_a_compact_that_is_stored_is_begun_and_answered_also_where_it_cannot_be_read(self):
        session = self.ends(self.params())['contextId']
        read, asked = Engine._task, []

        def task(engine, task_id):
            if not asked:
                asked.append(task_id)
                raise sqlite3.OperationalError('disk I/O error (a test)')
            return read(engine, task_id)
        with patch.object(Look, 'worth', property(lambda _look: True)), patch.object(Engine, '_task', task):
            with self.assertLogs('src.engine.engine', 'ERROR'):
                made = self.engine.compact_session({'contextId': session})
            self.assertEqual(made['taskId'], asked[0])
            self.reach(made['taskId'], *rec.TERMINAL)
        self.assertEqual(self.ends(self.params(session))['status']['state'], rec.COMPLETED)


class RoleTests(Guarded, SubagentCase):
    """An agent's run: its own model and each role's."""

    def params(self, kept, roles=None, target=ONE, context_id=None, **more):
        settings = {'roles': roles} if roles and context_id is None else None
        return says(agent_params('Do it.', target, tools=ON, context_id=context_id, session_settings=settings), kept, **more)

    def test_the_agent_s_model_and_its_roles_are_one_question(self):
        kept = part(KEPT, writer={**TWO, **FACTS}, judge={**TWO, **FACTS}, planner={**ONE, **FACTS})
        roles = {'writer': TWO, 'judge': TWO, 'planner': ONE}
        self.host_is()
        self.host_is('https://other.invalid/v1', 'b52e', 'OpenRouter', paid=True)
        asked = self.refused(self.params(kept, roles), (None, 'a41d', 'one'), ('writer', 'b52e', 'two'), ('judge', 'b52e', 'two'),
                             ('planner', 'a41d', 'one'))
        self.assertEqual(self.words, '\n\n'.join((
            FIRST, '\n'.join((f'The model of this session: one on Local, at {FAR}', f'The role planner: one on Local, at {FAR}',
                              f'In place of the same model at {NEAR}.', AWAY)),
            '\n'.join(('The role writer: two on OpenRouter, at https://other.invalid/v1',
                       'The role judge: two on OpenRouter, at https://other.invalid/v1',
                       f'In place of the same model at {NEAR}.', AWAY, PAID)), LAST)))
        self.refused(self.params(kept, roles, agreed=asked[:1]), *[(item['role'], item['hostId'], item['model']) for item in asked])
        self.script = [answering(piece('Done.'), done())]
        task = self.ends(self.params(kept, roles, agreed=asked))
        self.assertEqual((task['status']['state'], self.hosts), (rec.COMPLETED, [FAR]))
        self.assertTrue(all(entry['yes'] for entry in self.kept(task['contextId'])['roles'].values()))

    def test_the_orchestrator_s_role_is_the_agent_s_model_where_it_names_none(self):
        kept = part(None, orchestrator={**TWO, **FACTS})
        self.host_is(host_id='b52e', name='OpenRouter')
        self.refused(self.params(kept, {'orchestrator': TWO}, target=None), ('orchestrator', 'b52e', 'two'))
        # The default's own was gone, so Preferences' stands there: judged by the one that is gone.
        self.engine.set_role({'name': 'orchestrator', **TWO})
        self.refused(self.params(part(None, orchestrator={'hostId': 'gone', 'model': 'x', **FACTS}), target=None),
                     ('orchestrator', 'b52e', 'two'))
        self.assertEqual(self.hosts, [])

    def test_a_sub_agent_of_a_role_whose_host_moved_as_the_agent_worked_is_sent_nothing(self):
        kept = part(KEPT, writer={**TWO, **FACTS})
        self.child('Look.', answering(piece('Looked.'), done()))

        def moved(kwargs):
            self.host_is(host_id='b52e', name='OpenRouter')
            return iter([piece(calls=[spawn('Look.', name='a', role='writer')]), done()])
        self.script = [moved, answering(piece(calls=[wait('a', seconds=30)]), done()), answering(piece('Done.'), done())]
        task = self.ends(self.params(kept, {'writer': TWO}))
        self.assertEqual((task['status']['state'], self.asked, self.left), (rec.COMPLETED, {}, []))
        self.refused(self.params(None, context_id=task['contextId']), ('writer', 'b52e', 'two'))

    def test_a_tool_that_asks_a_role_s_model_whose_host_moved_as_the_agent_worked_sends_nothing(self):
        roles = {'writer': TWO, 'judge': {'hostId': 'b52e', 'model': 'seeing'}, 'illustrator': {'hostId': 'b52e', 'model': 'painter'}}
        calls = [('generate_text', {'prompt': 'Hi'}),
                 ('decide', {'state': 'x', 'questions': {'bill': {'type': 'noul', 'criteria': 'Is it?'}}}),
                 ('generate_image', {'prompt': 'An owl.'})]

        def moved(kwargs):
            self.host_is(host_id='b52e', name='OpenRouter')
            return iter([piece(calls=[{'function': {'name': name, 'arguments': arguments}} for name, arguments in calls]), done()])
        self.script = [moved, answering(piece('Done.'), done())]
        kept = part(KEPT, **{role: {**model, **FACTS} for role, model in roles.items()})
        with provider_patch('decide') as decide, provider_patch('generate_image') as image, \
                patch.object(OllamaProvider, 'capabilities', test_image_run.IMAGING):
            task = self.ends(says(agent_params('Do it.', ONE, tools=[name for name, _given in calls], session_settings={'roles': roles}), kept))
            self.assertEqual((task['status']['state'], decide.call_count, image.call_count), (rec.COMPLETED, 0, 0))
        results = {self.starts(task['id'])[event['toolCallId']]['toolCallName']: event['content']
                   for event in self.stored_of(task['id'], ev.TOOL_CALL_RESULT)}
        self.assertEqual(set(results), {name for name, _given in calls})
        for name, words in results.items():
            with self.subTest(name=name):
                self.assertIn('the user has not agreed to it, so it was not asked', words)
        self.assertEqual((self.hosts, self.left), ([NEAR, NEAR], []))

    def test_a_role_the_person_binds_to_another_model_is_theirs(self):
        kept = part(KEPT, writer={**TWO, **FACTS})
        self.script = [answering(piece('Done.'), done()) for _each in range(2)]
        session = self.ends(self.params(kept, {'writer': TWO}))['contextId']
        self.host_is(host_id='b52e', name='OpenRouter')
        self.engine.update_session({'contextId': session, 'settingsChange': {'roles': {'writer': {'hostId': 'b52e', 'model': 'one'}}}})
        self.assertEqual(self.ends(self.params(None, context_id=session))['status']['state'], rec.COMPLETED)
        self.assertEqual(self.kept(session), {'project': 'p1', 'target': KEPT})

    def test_paid_hosts_asks_after_it_and_as_its_own_setting_says(self):
        kept, roles = part(KEPT, writer={**TWO, **FACTS}), {'writer': TWO}
        self.host_is(NEAR, 'b52e', 'OpenRouter', paid=True)
        for value, questions in (('never', 0), ('once_per_run', 1), ('always', 1)):
            with self.subTest(value=value):
                self.engine.set_setting({'key': 'approval.paid', 'value': value})
                self.child(value, answering(piece('Looked.'), done()))
                self.script = [answering(piece(calls=[spawn(value, name='a', role='writer')]), done()),
                               answering(piece(calls=[wait('a', seconds=30)]), done()), answering(piece('Done.'), done())]
                asked = self.refused(self.params(kept, roles), ('writer', 'b52e', 'two'))
                self.assertNotIn(value, self.asked)
                task, found = self.ends(self.params(kept, roles, agreed=asked)), 0
                while task['status']['state'] in rec.WAITING:
                    found += 1
                    self.assertNotIn(value, self.asked)
                    task = self.respond(task['id'], 'allow_once')
                self.assertEqual((task['status']['state'], found, len(self.asked[value])), (rec.COMPLETED, questions, 1))


class RecipeTests(Guarded, RecipeCase):
    def test_a_recipe_started_in_a_project_takes_none_of_its_defaults_and_is_not_asked(self):
        """The orchestrator's model of Preferences is the very model the default has, whose host has moved since."""
        self.db.settings.bind_role('orchestrator', 'a41d', 'one')
        project = self.engine.put_project({'name': 'Garden', 'defaults': {
            'agent': {'agentId': None, 'preset': saved.BUILT_IN, 'document': {
                'format': saved.FORMAT, 'name': saved.BUILT_IN, 'target': ONE}}}})['project']
        self.host_is()
        self.script = [answering(piece('Done.'), done())]
        task = self.ends(recipe_params(document=prompted('Look.'), project_id=project['id']))
        self.assertEqual((task['status']['state'], self.hosts), (rec.COMPLETED, [FAR]))
        session = self.engine.get_session({'contextId': task['contextId']})
        self.assertEqual((session['projectId'], self.kept(task['contextId'])), (project['id'], None))


class SummaryTests(Guarded, Other, NowCase):
    kept = NowCase.kept  # the context the model has

    def test_a_summary_inside_a_run_by_a_role_s_model_whose_host_moved_is_the_run_s_own_s(self):
        self.unknown()
        near = {**FACTS, 'address': URL}

        def moved(_kwargs):
            self.host_is(host_id=CHEAP, name='Cheap')
            return iter(reading(3))
        self.script = [answering(*reading(1)), answering(*reading(2)), moved, broken(message=TOO_LONG), answering(*summary()),
                       answering(piece('Done.'), done())]
        kept = part(None, writer={**NAMED, **near})
        task = self.ends(says(agent_params('Do it.', {'hostId': 'a41d', 'model': 'small'}, tools=TOOLS,
                                           session_settings={'roles': {'writer': NAMED}}), kept))
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual((self.writers(), set(self.hosts)), (['small'], {NEAR}))
        self.assertIn('Nothing was sent to it.', self.written(task['id'])['insteadOf']['error'])


class AutocompactTests(Guarded, CompactChatCase):
    def test_a_chat_s_carries_what_its_message_says(self):
        self.db.settings.set(CHAT_AUTOCOMPACT, True)
        turn = {'target': ONE, 'tokens': 20, 'fixed': 10, 'output': 0, 'limit': 2700}
        far = {**KEPT, 'near': False, 'address': FAR}
        for given, stays in (('modelsAgreed', {'project': 'p1', 'target': {**far, 'yes': True}}), ('modelChosen', None)):
            with self.subTest(given=given):
                self.host_is(NEAR)
                session, _tasks = self.talk()
                self.db.runs.set_session_settings(session, {project_models.PART: part()})
                self.host_is()
                asked = len(self.calls)
                with self.assertRaises(ProjectModelsError) as caught:
                    self.ask(session, turn=turn)
                said = project_models.answer(caught.exception.data['models']) if given == 'modelsAgreed' else far
                for holder in ('command', 'mcp'):
                    with self.assertRaisesRegex(InvalidParamsError, f'only the window may send {given}'):
                        test_tool_run.in_process(self.engine).compact_session({'contextId': session, 'turn': {**turn, given: said}},
                                                                              holder=Holder(holder))
                self.assertEqual(len(self.calls), asked)
                task = self.compact(session, turn={**turn, given: said})
                self.assertEqual((self.hosts[asked:], self.kept(session)), ([FAR], stays))
                self.assertNotIn(given, self.db.runs.get_run(task['id'])['request']['turn'])
                self.hosts.clear()
                self.calls.clear()


class DecisionTests(Guarded, test_decision_run.DecisionCase):
    def test_a_decision_s_default_is_asked_before_its_text_leaves(self):
        params = decision_params(self.settings(), 'The invoice was charged twice.')
        kept = part({'hostId': 'a41d', 'model': 'seeing', **FACTS})
        self.host_is()
        asked = self.refused(says(params, kept), (None, 'a41d', 'seeing'))
        self.decide.assert_not_called()
        self.assertEqual(self.ends(says(params, kept, agreed=asked))['status']['state'], rec.COMPLETED)
        self.decide.assert_called_once()


class ImageTests(Guarded, test_image_run.ImageCase):
    def test_an_image_s_default_is_asked_before_its_prompt_leaves(self):
        params = image_params(self.settings(), 'A lighthouse at dusk')
        kept = part({'hostId': 'a41d', 'model': 'painter', **FACTS})
        self.host_is(NEAR, paid=True)
        asked = self.refused(says(params, kept), (None, 'a41d', 'painter'))
        self.generate_image.assert_not_called()
        self.assertEqual(self.ends(says(params, kept, agreed=asked))['status']['state'], rec.COMPLETED)
        self.generate_image.assert_called_once()


class RenewedTests(Guarded, LoopCase):
    """Use This from Now On: the project's default is the model said yes to, with its host as it is now."""

    def test_the_default_and_its_facts_are_new_and_a_put_over_another_s_change_is_refused(self):
        project = self.engine.put_project({'name': MARKUP, 'defaults': {'models': {'chat': ONE}}})['project']
        kept = project_models.part(project['id'], KEPT)
        self.host_is()
        params = says(chat_params(self.settings(), 'Hello'), kept)
        asked = self.refused(params, (None, 'a41d', 'one'))
        with patch.object(project_giving, 'listed', return_value=True):
            put = {'id': project['id'], **project_giving.renewed(self.engine, project, 'chat', asked)}
            self.host_is('https://other.invalid/v1', name=MARKUP)  # it moved again as the question was open
            with self.assertRaises(ProjectRefusedError) as caught:
                self.engine.put_project(put)
            self.assertEqual((caught.exception.data['reason'], str(caught.exception)), ('moved', (
                f'{MARKUP} was changed while you were asked, so the project’s default was not changed.')))
            self.assertEqual(self.engine.get_project({'id': project['id']})['defaults'], project['defaults'])
            self.host_is()
            self.engine.put_project(put)
            now = self.engine.get_project({'id': project['id']})
            self.assertEqual(now['defaults']['models']['chat'], {**ONE, **FACTS, 'near': False, 'address': FAR})
            found = project_giving.given(self.engine, now, 'chat')
        self.ends(says(chat_params(self.settings(), 'Hello'), found.led))  # another new session of it is not asked
        self.assertEqual(self.hosts, [FAR])
        with self.assertRaises(Exception) as caught:
            self.engine.put_project(put)
        self.assertEqual(caught.exception.data['reason'], 'changed')

    def test_a_model_the_question_did_not_name_keeps_what_it_was_kept_with(self):
        """The agent's own model, as the default has it and as its saved agent does, beside a role's that was agreed to."""
        document = {'format': saved.FORMAT, 'name': 'Den', 'target': ONE}
        agent = self.engine.put_agent({'document': document})['agent']['id']
        for own in (document, {'format': saved.FORMAT, 'name': 'Den'}):
            with self.subTest(own='target' in own):
                self.host_is(NEAR)
                self.host_is(NEAR, 'b52e', 'OpenRouter')
                project = self.engine.put_project({'name': f'Heron {len(own)}', 'defaults': {
                    'agent': {'agentId': agent, 'preset': None, 'document': {**own, 'roles': {'writer': TWO}}}}})['project']
                self.host_is()
                self.host_is(host_id='b52e', name='OpenRouter')
                asked = [item for item in self.runtime_asks({project_models.PART: part(KEPT, writer={**TWO, **FACTS}), 'roles': {
                    'writer': TWO}}) if item['role'] == 'writer']  # the person chose another model for the session itself
                self.engine.put_project({'id': project['id'], **project_giving.renewed(self.engine, project, 'agent', asked)})
                now = self.engine.get_project({'id': project['id']})
                kept = now['defaults']['agent']
                self.assertEqual(kept['document']['roles']['writer'], {**TWO, **FACTS, 'near': False, 'address': FAR})
                self.assertEqual([part['target'] for part in (kept['document'], kept['models']) if 'target' in part],
                                 [KEPT] * (2 if 'target' in own else 1))
                with patch.object(project_giving, 'listed', return_value=True):
                    led = project_giving.given(self.engine, now, 'agent').led
                self.refused(says(agent_params('Do it.', ONE, session_settings={'roles': {'writer': TWO}}), led), (None, 'a41d', 'one'))

    def test_a_host_of_another_type_that_is_near_is_said_and_not_asked(self):
        project = self.engine.put_project({'name': 'Garden', 'defaults': {'models': {'chat': ONE}}})['project']
        self.db.hosts.update_host('a41d', 'Local', NEAR, False, provider='openai')
        with patch.object(project_giving, 'listed', return_value=True):
            found = project_giving.given(self.engine, project, 'chat')
        self.assertEqual(found.elsewhere, ['Local was {} at {} when this project’s default was saved. It is now {} at {}.'.format(
            provider_class('ollama').label, NEAR, provider_class('openai').label, NEAR)])
        self.ends(says(chat_params(self.settings(), 'Hello'), found.led))  # taken, and the host asked at once what the model can do
        self.assertTrue(self.left)
        self.assertEqual([url for url in self.left if not url.startswith(NEAR)], [])

    def test_an_agent_s_own_model_and_its_role_are_renewed_together(self):
        document = {'format': saved.FORMAT, 'name': saved.BUILT_IN, 'target': ONE, 'roles': {'writer': TWO}}
        project = self.engine.put_project({'name': 'Heron', 'defaults': {
            'agent': {'agentId': None, 'preset': saved.BUILT_IN, 'document': document}}})['project']
        for host_id, name in (('a41d', 'Local'), ('b52e', 'OpenRouter')):
            self.host_is(host_id=host_id, name=name)
        with patch.object(project_giving, 'listed', return_value=True):
            led = project_giving.given(self.engine, project, 'agent').led
        asked = self.runtime_asks({project_models.PART: led, 'roles': {'writer': TWO}})
        self.engine.put_project({'id': project['id'], **project_giving.renewed(self.engine, project, 'agent', asked)})
        now = self.engine.get_project({'id': project['id']})['defaults']['agent']['document']
        self.assertEqual([now['target'], now['roles']['writer']],
                         [{**each, **FACTS, 'near': False, 'address': FAR} for each in (ONE, TWO)])

    def runtime_asks(self, settings):
        inner = getattr(self.engine, 'inner', self.engine)
        found = [look.asked for look in inner.asking.looks(settings, {'kind': 'agent', 'target': ONE}) if look.asked]
        self.assertEqual([item['role'] for item in found], [None, 'writer'])
        return found


engine_modes.over_socket(globals(), test_decision_run.test_engine.EngineCase, {})


if __name__ == '__main__':
    unittest.main()
