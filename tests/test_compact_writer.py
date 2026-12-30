"""The model that writes a summary (step 15, WP-340, **Model for Compact**, `agent.summary_model`), through a real engine
with a scripted host for the session's model and another for the one the setting names (none is called): each kind of
compact written by it, of an agent's run, a sub-agent's, a session between runs and a chat; its request within its own,
smaller context, loaded as its own settings say; its cost, by its own prices; what the record and a person's words say of
it; nobody asked, on a paid host too; and where it cannot write, the session's own model in its place, once."""
import threading
import unittest
from unittest.mock import patch

from src.agent import context as contexts
from src.agent import subagents
from src.agent import summary as summaries
from src.cli.history import Shown
from src.engine import events as ev
from src.engine import records as rec
from src.engine.errors import UnsupportedOperationError
from src.engine.reader import SessionReader
from src.providers import ProviderError
from src.run_words import marker_words, summary_words
from src.settings_registry import AUTOCOMPACT, CHAT_AUTOCOMPACT, SUMMARY_MODEL
from test_agent_cost import CAPABLE, PRICES, CostCase
from test_agent_subagents import SubagentCase, spawn, wait
from test_agent_summary import OUT, SAID, TOO_LONG, noted, reading, summary
from test_chat_run import answering, broken, done, piece, waiting
from test_compact_chat import SAID as CHAT_SAID
from test_compact_chat import CompactChatCase, note, user
from test_compact_now import NowCase

CHEAP, URL = 'e810', 'http://127.0.0.1:10'
NAMED = {'hostId': CHEAP, 'model': 'tiny'}
WRITER = {**NAMED, 'hostName': 'Cheap'}
CONTEXT = 1200


class Other:
    """A second host, `Cheap`, whose models are `cheap` (a name's details; an exception where it cannot be asked), and
    the setting that names one of them."""

    def setUp(self):
        self.cheap = {'tiny': {'capabilities': ['completion', 'thinking'], 'pricing': PRICES,
                               'parameters': f'num_ctx {CONTEXT}'}}
        super().setUp()
        self.name(NAMED)

    def open(self):
        runtime = super().open()
        if self.db.hosts.get_host(CHEAP) is None:
            self.db.hosts.add_host(CHEAP, 'Cheap', URL, False)
        listed = self.context.services.catalog.models.side_effect

        def models(connection, cancel=None, refresh=False):
            if connection.host_id != CHEAP:
                return listed(connection, cancel, refresh)
            if isinstance(self.cheap, Exception):
                raise self.cheap
            return [(name, dict(details)) for name, details in self.cheap.items()]
        catalog = patch.object(self.context.services.catalog, 'models', side_effect=models)
        catalog.start()
        self.addCleanup(catalog.stop)
        return runtime

    def name(self, value):
        self.db.settings.set(SUMMARY_MODEL, value)

    def written(self, task_id):
        value, = [event['value'] for event in self.stored_of(task_id, ev.CUSTOM) if event['name'] == ev.SUMMARY]
        return value

    def writers(self, since=0):
        """The models asked for a summary since the call `since`, in order."""
        return [call['model'] for call in self.calls[since:]
                if call['messages'][0]['content'].startswith((summaries.OUTLINE, summaries.CHAT_OUTLINE))]


class ChosenTests(unittest.TestCase):
    OWN = {'hostId': 'h', 'model': 'm', 'hostName': 'Own'}

    def test_the_one_function(self):
        other = {'hostId': 'h', 'model': 'n'}
        for values, found in (({}, None), (None, None), ({SUMMARY_MODEL: None}, None), ({SUMMARY_MODEL: 'n'}, None),
                              ({SUMMARY_MODEL: {'hostId': 'h', 'model': 'm'}}, None),
                              ({SUMMARY_MODEL: other}, summaries.Choice(other, True))):
            with self.subTest(values=values):
                self.assertEqual(summaries.chosen(values, self.OWN, lambda *_model: True), found)
        self.assertEqual(summaries.chosen({SUMMARY_MODEL: other}, None, lambda *model: model != ('h', 'n')),
                         summaries.Choice(other, False))

    def test_the_words(self):
        value = {'tokens': {'summarised': 900, 'summary': 80}}
        for words in (summary_words, marker_words):
            with self.subTest(words=words.__name__):
                own = words(value)
                self.assertEqual(words(dict(value, writer=WRITER)), own + '\nThe summary was written by tiny on Cheap.')
                self.assertEqual(words(dict(value, writer=NAMED, fitted={'clippedTo': 500})).splitlines()[-2:],
                                 ['The summary was written by tiny.',
                                  'The older part was shortened to fit that model’s context.'])
                self.assertEqual(words(dict(value, fitted={'clippedTo': 500})), own)
                self.assertTrue(words(dict(value, insteadOf=dict(WRITER, error='It is\u202e off.'))).endswith(
                    '\ntiny on Cheap could not write the summary, so the session’s own model wrote it: It is⟨U+202E⟩ off.'))


class BetweenTests(Other, NowCase):
    def made(self, session, *scripted, **given):
        """The session compacted as a person asks it; its run once it ended."""
        self.script += [item if callable(item) else answering(*item) for item in scripted]
        answer = self.ask(session, **given)
        self.assertEqual(answer['state'], 'started')
        return self.reach(answer['taskId'], *rec.TERMINAL, *rec.WAITING)

    def test_a_smaller_model_on_another_host_writes_and_the_next_request_is_built_from_it(self):
        self.db.settings.set_paid(CHEAP, True)  # the setting is the consent: nothing is asked of a host that was paid all along
        session = self.begun()
        self.assertEqual(self.ask(session, dryRun=True)['writer'], WRITER)
        begin = len(self.calls)
        task = self.made(session, summary(last=done(1000, 500)))
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        asked, = self.calls[begin:]
        self.assertEqual((asked['model'], self.hosts[-1]), ('tiny', URL))
        self.assertLessEqual(contexts.estimate(asked['messages']) + asked['options']['num_predict'], CONTEXT)
        self.assertGreater(contexts.estimate(asked['messages']), CONTEXT // 2)
        self.assertNotIn('num_ctx', asked['options'])
        value = self.written(task['id'])
        self.assertEqual((value['writer'], value['text']), (WRITER, SAID))
        self.assertIn('clippedTo', value['fitted'])
        self.assertNotIn('insteadOf', value)
        self.assertIn('written by tiny on Cheap.\nThe older part was shortened', summary_words(value))
        self.assertEqual(self.db.runs.get_run(task['id'])['request']['target'], WRITER)
        closing = self.closing(task['id'])
        self.assertEqual((closing['usage'], self.ours(closing)['cost']),
                         ([ev.token_usage('ollama', 'tiny', 1000, 500)], ev.cost(0.002)))
        _next, sent = self.next(session)
        self.assertEqual((sent[0], self.calls[-1]['model']), (noted(), 'small'))
        runs = self.engine.read_session({'contextId': session})['runs']
        trees = [(run, reader.tree()) for run, reader in zip(runs, SessionReader.fold(runs))]
        shown = '\n'.join(Shown(self.engine.get_session({'contextId': session}), str).lines(trees))
        self.assertIn('The summary was written by tiny on Cheap.', shown)

    def test_a_model_that_holds_it_all_is_sent_it_whole_within_its_own_most(self):
        self.cheap['tiny'].update(parameters='num_ctx 30000', max_completion_tokens=60)
        session = self.begun()
        value = self.written(self.made(session, summary())['id'])
        self.assertNotIn('fitted', value)
        self.assertEqual(self.calls[-1]['options']['num_predict'], 60)

    def test_a_session_s_own_value_holds_over_preferences_and_a_target_asked_for_over_both(self):
        session = self.begun()
        self.engine.update_session({'contextId': session, 'settingsChange': {'overrides': {SUMMARY_MODEL: None}}})
        self.assertNotIn('writer', self.ask(session, dryRun=True))
        target = {'hostId': 'a41d', 'model': 'priced'}
        self.extra['priced'] = dict(self.extra['small'])
        self.engine.update_session({'contextId': session, 'settingsChange': {'overrides': {SUMMARY_MODEL: NAMED}}})
        task = self.made(session, summary(), target=target)
        self.assertEqual(self.calls[-1]['model'], 'priced')
        self.assertFalse({'writer', 'insteadOf'} & set(self.written(task['id'])))

    def test_where_it_cannot_be_asked_the_session_s_own_writes_once_and_the_words_say_why(self):
        tiny = self.cheap['tiny']
        unsized = {key: value for key, value in tiny.items() if key != 'parameters'}
        for why, cheap, allowed in (
                ('Selected model is no longer available.', {}, None),
                ('Connection refused', ProviderError('Connection refused'), None),
                ('This model is not allowed.', {'tiny': tiny}, [{'hostId': 'a41d', 'model': None}]),
                ('Its context is not known: give the model its Context Size in Manage Models.', {'tiny': unsized}, None),
                ('Even shortened, the earlier work is too large for its context.',
                 {'tiny': dict(tiny, parameters='num_ctx 300')}, None)):
            with self.subTest(why=why):
                self.cheap = cheap
                session = self.begun()
                if allowed is not None:
                    self.engine.set_allowed_models({'contextId': session, 'models': allowed})
                    self.assertNotIn('writer', self.ask(session, dryRun=True))
                self.instead(session, why)

    def test_where_its_host_was_deleted(self):
        session = self.begun()
        self.db.hosts.delete_host(CHEAP)
        self.instead(session, 'No host configured.', target=NAMED)

    def instead(self, session, why, target=WRITER):
        begin = len(self.calls)
        task = self.made(session, summary())
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual([call['model'] for call in self.calls[begin:]], ['small'])
        value = self.written(task['id'])
        self.assertEqual(value['insteadOf'], dict(target, error=why))
        self.assertNotIn('writer', value)
        self.assertIn('could not write the summary, so the session’s own model wrote it: ' + why, summary_words(value))
        self.assertEqual(self.step_names(task['id']), [summaries.STEP])
        self.assertEqual(self.next(session)[1][0], noted())

    def test_where_its_request_fails_or_says_nothing(self):
        off = broken(message='It is off.')
        for replies, why in (((off, off), 'It is off.'), (([piece(''), done()],), 'It gave no summary.'),
                             ((broken(message=TOO_LONG),), TOO_LONG)):
            with self.subTest(why=why):
                session = self.begun()
                begin = len(self.calls)
                task = self.made(session, *replies, summary())
                self.assertEqual(task['status']['state'], rec.COMPLETED)
                self.assertEqual(self.writers(begin), ['tiny'] * len(replies) + ['small'])
                self.assertEqual(self.written(task['id'])['insteadOf'], dict(WRITER, error=why))

    def test_where_neither_can_the_compact_fails_after_one_fallback(self):
        session = self.begun()
        begin = len(self.calls)
        off = [broken(message='Off.')] * 2 + [broken(message='No.')] * 2
        task = self.made(session, *off)
        self.assertEqual(task['status']['state'], rec.FAILED)
        self.assertIn('No.', task['status']['message']['parts'][0]['text'])
        self.assertEqual(self.writers(begin), ['tiny', 'tiny', 'small', 'small'])

    def test_a_stop_while_it_writes_asks_no_other(self):
        session, entered = self.begun(), threading.Event()
        begin = len(self.calls)
        self.script.append(waiting(entered, [piece('Goal: re')]))
        task_id = self.ask(session)['taskId']
        self.assertTrue(entered.wait(10))
        self.engine.cancel_task({'id': task_id})
        self.assertEqual(self.reach(task_id, *rec.TERMINAL)['status']['state'], rec.CANCELED)
        self.assertEqual(self.writers(begin), ['tiny'])

    def test_the_session_s_own_must_be_allowed_only_where_it_writes(self):
        session = self.begun()
        self.engine.set_allowed_models({'contextId': session, 'models': [NAMED]})
        self.assertEqual(self.written(self.made(session, summary())['id'])['writer'], WRITER)
        self.engine.set_allowed_models({'contextId': session, 'models': []})
        with self.assertRaisesRegex(UnsupportedOperationError, 'not allowed'):
            self.engine.compact(session, share=0)


class RunTests(Other, NowCase):
    """In an agent's run: before a request that does not fit, after one refused, as asked, and early."""

    def check(self, task_id, reason):
        value = self.written(task_id)
        self.assertEqual((value['reason'], value['writer']), (reason, WRITER))
        self.assertEqual(self.writers(), ['tiny'])

    def test_full_and_its_cost_is_the_run_s(self):
        self.kept(3500)
        task = self.go(reading(1), reading(2), reading(3), reading(4), reading(5), reading(6),
                       *[[piece('Done.'), done()]] * 2)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertIn('tiny', self.writers())
        self.assertNotIn('small', self.writers())

    def answer(self, host=None, **kwargs):
        if kwargs['model'] == 'tiny':  # a summary's, whenever the run comes to make it
            self.calls.append({key: value for key, value in kwargs.items() if key != 'cancellable'})
            return self.tiny(kwargs)
        return super().answer(host, **kwargs)

    def tiny(self, kwargs):
        return answering(*summary(last=done(1000, 500)))(kwargs)

    def test_refused_as_too_long(self):
        self.unknown()
        task = self.start(reading(1), reading(2), reading(3), broken(message=TOO_LONG), [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.check(task['id'], 'refused')
        self.assertEqual(self.ours(self.closing(task['id']))['cost'], ev.cost(0.002))
        self.assertEqual([one['content'] for one in self.calls[-1]['messages'][1:3]], [noted()['content'], 'Do it.'])

    def test_asked_for_while_a_run_works_by_the_run_s_own_settings(self):
        session = self.begun()

        def ask():
            looked = self.ask(session, dryRun=True)
            self.name(None)  # a run goes by the settings it began with
            return looked, self.ask(session), self.ask(session, dryRun=True)
        task, (looked, asked, after), _begin = self.during(session, reading(4), [piece('Done.'), done()], ask=ask)
        self.assertEqual((looked['writer'], asked['state'], after['writer']), (WRITER, 'waits', WRITER))
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.check(task['id'], 'asked')

    def test_autocompact(self):
        self.kept(3600)
        self.db.settings.set(AUTOCOMPACT, True)
        task = self.go(*[reading(number) for number in range(1, 5)], [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        made = self.summaries(task['id'])
        self.assertTrue(made)
        self.assertEqual({(value['reason'], value['writer']['model']) for value in made}, {('auto', 'tiny')})

    def test_where_it_fails_in_a_run_the_run_s_own_writes_and_the_run_goes_on(self):
        self.unknown()
        self.tiny = broken(message='It is off.')
        task = self.start(reading(1), reading(2), reading(3), broken(message=TOO_LONG), summary(),
                          [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.writers(), ['tiny', 'tiny', 'small'])
        self.assertEqual(self.written(task['id'])['insteadOf'], dict(WRITER, error='It is off.'))


class ChildTests(Other, SubagentCase, CostCase):
    def test_a_sub_agent_s_is_written_by_it_too(self):
        self.db.settings.set('agent.max_output_tokens', OUT)
        self.extra['small'] = {'capabilities': CAPABLE, 'context_length': 100_000, 'parameters': 'num_ctx 5200'}
        self.child('Task A.', *[answering(*reading(number, size=4000)) for number in (1, 2, 3, 4)],
                   answering(piece('A.'), done()))
        task = self.go([piece(calls=[spawn('Task A.', name='a', model={'host': 'a41d', 'name': 'small'})]), done()],
                       [piece(calls=[wait('a', seconds=30)]), done()], [piece('Done.'), done()],
                       tools=['kit_read', *subagents.NAMES])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        child = self.child_id(task['id'], 'a')
        made = [event for event in self.stored_of(task['id'], ev.CUSTOM) if event['name'] == ev.SUMMARY]
        self.assertTrue(made)
        self.assertEqual({(event['subagentRunId'], event['value']['writer']['model']) for event in made}, {(child, 'tiny')})

    def answer(self, host=None, **kwargs):
        if kwargs['model'] == 'tiny':
            return answering(*summary())(kwargs)
        return super().answer(host, **kwargs)


class ChatTests(Other, CompactChatCase):
    def test_a_person_s_is_not_sent_the_chat_s_options(self):
        session, _tasks = self.talk(settings=self.settings(options={'num_ctx': 9000}, keep_alive='5m'))
        looked = self.ask(session, dryRun=True)
        self.assertEqual(looked['writer'], WRITER)
        task = self.compact(session)
        asked = self.calls[-1]
        self.assertEqual((asked['model'], self.hosts[-1]), ('tiny', URL))
        self.assertNotIn('num_ctx', asked['options'])
        self.assertIsNone(asked.get('keep_alive'))
        self.assertLessEqual(contexts.estimate(asked['messages']) + asked['options']['num_predict'], CONTEXT)
        value = self.record(task)
        self.assertEqual(value['writer'], WRITER)
        self.assertIn('The summary was written by tiny on Cheap.', marker_words(value))
        self.assertEqual(self.next(session)[1][0], user(note(CHAT_SAID)))

    def test_the_fallback_is_loaded_as_the_chat_loads_it(self):
        session, _tasks = self.talk(settings=self.settings(options={'num_ctx': 9000}, keep_alive='5m'))
        self.cheap = {}
        value = self.record(self.compact(session))
        asked = self.calls[-1]
        self.assertEqual((asked['model'], asked['options']['num_ctx'], asked['keep_alive']), ('one', 9000, '5m'))
        self.assertEqual(value['insteadOf'], dict(WRITER, error='Selected model is no longer available.'))

    def test_after_a_refusal_and_for_a_new_message(self):
        session, _tasks = self.talk()
        self.refused(session)
        self.assertEqual(self.record(self.compact(session))['writer'], WRITER)  # Compact and Try Again
        self.db.settings.set(CHAT_AUTOCOMPACT, True)
        session, _tasks = self.talk()
        turn = {'target': {'hostId': 'a41d', 'model': 'one'}, 'tokens': 20, 'fixed': 10, 'output': 0, 'limit': 2700,
                'contextSize': 2700}
        self.assertEqual(self.ask(session, turn=turn, dryRun=True)['writer'], WRITER)
        value = self.record(self.compact(session, turn=turn))
        self.assertEqual((value['reason'], value['writer'], self.calls[-1]['model']), ('auto', WRITER, 'tiny'))
        self.assertNotIn('num_ctx', self.calls[-1]['options'])


if __name__ == '__main__':
    unittest.main()
