"""A chat compacted (step 15, WP-338): `sessions/compact` between a chat's turns through a real engine with a scripted
model (none is called): what the next turn is sent, plain and to a host whose templates refuse two user messages in a
row, after a restart and with tools, pictures, a PDF and a collection; a turn refused as too long, compacted and asked
again; an edit and a turn made again before and after what a summary tells of; a second compact; too little to win and
what is refused; and an export."""
from dataclasses import replace
import json
import threading
import unittest
import uuid
from unittest.mock import patch

import engine_modes
from src import chat_run
from src.agent import compact_run
from src.agent import summary as summaries
from src.chat_run import edit_params, regenerate_params
from src.engine import events as ev
from src.engine import records as rec
from src.engine.errors import SessionNotFoundError, UnsupportedOperationError
from src.export import export_markdown
from src.providers import PROVIDERS
from src.records import ModelTarget, RequestSettings, ViewState, WireOptions
from pdf_kit import encoded
from provider_fixture import DOCUMENT_LEAKS, READING
from test_agent_summary import TOO_LONG
from test_chat_run import GIF, KNOWLEDGE, WEATHER, LoopCase, answering, broken, call, done, piece, waiting

SAID = 'What the user wants: four answers. Facts: the door is blue.'
FILLED = 'lorem ipsum ' * 160
NAMELESS = 'The request exceeds the context window.'  # a refusal as too long that names no number


def question(number):
    return f'Question {number}: {FILLED}'


def answered(number):
    return f'Answer {number}: {FILLED}'


def note(text=SAID):
    return summaries.note(text, prefix=summaries.CHAT_PREFIX)['content']


def user(text):
    return {'role': 'user', 'content': text}


def assistant(text):
    return {'role': 'assistant', 'content': text}


class CompactChatCase(LoopCase):
    READS = 'c63f'

    def setUp(self):
        registered = patch.dict(PROVIDERS, READING)
        registered.start()
        self.addCleanup(registered.stop)
        super().setUp()

    def open(self):
        runtime = super().open()
        if self.db.hosts.get_host(self.READS) is None:
            self.db.hosts.add_host(self.READS, 'Reading', 'http://127.0.0.1:9', False, provider='reading')
        listed = self.context.services.catalog.models.side_effect
        catalog = patch.object(self.context.services.catalog, 'models', side_effect=lambda connection, cancel=None,
                               refresh=False: [*listed(connection, cancel, refresh),
                                               ('reader', {'capabilities': ['completion', 'vision', 'documents']})])
        catalog.start()
        self.addCleanup(catalog.stop)
        return runtime

    def reading(self, model='one'):
        return RequestSettings(target=ModelTarget(self.READS, None, model), wire=WireOptions(), view=ViewState())

    def say(self, number, session=None, settings=None, **kwargs):
        """The turn `number`: a long question and a long answer."""
        self.script.append(answering(piece(answered(number)), done()))
        task = self.made(question(number), session, settings, **kwargs)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        return task

    def talk(self, count=4, settings=None, **first):
        """(the session, its tasks) of a chat of `count` long turns; `first` goes with the first one alone."""
        tasks = [self.say(1, settings=settings, **first)]
        session = tasks[0]['contextId']
        tasks += [self.say(number, session, settings) for number in range(2, count + 1)]
        return session, tasks

    def ask(self, session, **given):
        return self.engine.compact_session({'contextId': session, **given})

    def compact(self, session, text=SAID, **given):
        """The compact's task, once the scripted summary is written."""
        self.script.append(answering(piece(text), done(900, 30)))
        made = self.ask(session, **given)
        self.assertEqual(made['state'], 'started')
        task = self.reach(made['taskId'], *rec.TERMINAL)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        return task

    def record(self, task):
        value, = [event['value'] for event in self.stored_of(task['id'], ev.CUSTOM) if event['name'] == ev.SUMMARY]
        return value

    def next(self, session, text='And next?', settings=None, **kwargs):
        """The next turn's task, and what its first request was sent."""
        begin = len(self.calls)
        task = self.made(text, session, settings, **kwargs)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        return task, self.calls[begin]['messages']

    def replacing(self, params):
        begin = len(self.calls)
        task = self.reach(self.engine.send(params)['id'], *rec.TERMINAL)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        return task, self.calls[begin]['messages']

    def again(self, session, *tasks):
        return self.replacing(regenerate_params(self.settings(), [self.tree(task['id']) for task in tasks], session))

    def edited(self, session, text, *tasks):
        return self.replacing(edit_params(self.settings(), [self.tree(task['id']) for task in tasks], text, [], session))

    def look(self, session):
        return compact_run.CompactKind(self.context).look({}, self.db.runs.context_details(session), self.db.runs)

    def unasked(self, session):
        """A turn to a model that is gone: it fails before its host is asked."""
        asked = len(self.calls)
        task = self.made('Never asked.', session, self.settings('gone'))
        self.assertEqual((task['status']['state'], len(self.calls)), (rec.FAILED, asked))
        return task

    def refused(self, session=None, text='And next?', words=TOO_LONG, **kwargs):
        """A turn the host refuses as too long, for a context of 4,096 tokens unless its `words` name none."""
        self.script.append(broken(message=words))
        task = self.made(text, session, **kwargs)
        self.assertEqual(task['status']['state'], rec.FAILED)
        return task


class NextTurnTests(CompactChatCase):
    def test_the_next_turn_is_sent_the_summary_and_the_recent_turns_after_a_restart_too(self):
        settings = self.settings(system='Be brief.')
        session, tasks = self.talk(settings=settings)
        look = self.ask(session, dryRun=True)
        self.assertEqual((look['state'], 'attached' in look), ('ready', False))
        self.assertEqual(len(self.calls), 4)
        made = self.compact(session, keepWords='  The door is blue. ')
        asked = self.calls[-1]
        self.assertEqual((asked['model'], asked['tools']), ('one', None))
        system, older = asked['messages']
        self.assertEqual(system['content'],
                         summaries.CHAT_OUTLINE + '\n\n' + summaries.CHAT_KEEP.format('The door is blue.'))
        self.assertTrue(older['content'].startswith(f'{summaries.CHAT_ASK}\n\nUser: {question(1)}'))
        self.assertIn(answered(3), older['content'])
        self.assertNotIn('Question 4', older['content'])
        value = self.record(made)
        self.assertEqual((value['runs'], value.get('taskId'), value['reason'], value['tokens']['before']),
                         ([task['id'] for task in tasks[:3]], None, 'asked', look['figures']['tokens']))
        expected = [{'role': 'system', 'content': 'Be brief.'}, user(note()), user(question(4)), assistant(answered(4))]
        _task, sent = self.next(session, settings=settings)
        self.assertEqual(sent, [*expected, user('And next?')])
        # What the window's estimate reads is the same, but for the system prompt.
        self.assertEqual([message['content'] for message in self.engine.session_context({'contextId': session})['messages']],
                         [message['content'] for message in [*sent[1:], assistant('answer 6')]])
        self.restart()
        _task, sent = self.next(session, 'And then?', settings=settings)
        self.assertEqual(sent, [*expected, user('And next?'), assistant('answer 6'), user('And then?')])

    def test_a_host_that_takes_turns_only_is_sent_the_summary_in_the_first_kept_question(self):
        settings = self.reading()
        session, _tasks = self.talk(settings=settings)
        self.compact(session)
        with patch.object(summaries, 'JOINED', frozenset({'reading'})):  # the scripted host, as one of those kinds
            _task, sent = self.next(session, settings=settings)
        self.assertEqual(sent, [user(note() + '\n\n' + question(4)), assistant(answered(4)), user('And next?')])

    def test_a_summary_before_a_reply_stands_alone(self):
        """What is kept begins with a reply, which no turn here does: the summary is the user's message before it."""
        details = {'marked': None}
        with patch.object(chat_run, 'context_of', lambda _details, _run=None: ([assistant('Kept.'), user('Now?')], None)), \
                patch.object(summaries, 'latest', lambda _details: summaries.Summary('t', 1, {'text': SAID})), \
                patch.object(summaries, 'without', lambda given, _found: given):
            said, _found = chat_run.sent_messages(details, joined=True)
        self.assertEqual(chat_run._joined(said), [user(note()), assistant('Kept.'), user('Now?')])

    def test_the_cut_never_falls_inside_a_turn_with_rounds_of_tools(self):
        session, _tasks = self.talk(2)
        self.script += [answering(piece(answered(number), calls=[call('kit_read', key=f'k{number}')]), done())
                        for number in range(3, 7)]
        self.script.append(answering(piece('Read.'), done()))
        rounds = self.made('Look it up.', session, tool_names=['kit_read'])
        self.assertEqual(rounds['status']['state'], rec.COMPLETED)
        value = self.record(self.compact(session))
        self.assertEqual((len(value['runs']), value.get('taskId')), (2, None))
        self.assertNotIn(rounds['id'], value['runs'])
        _task, sent = self.next(session)
        self.assertEqual([message['role'] for message in sent],
                         ['user', 'user', *['assistant', 'tool'] * 4, 'assistant', 'user'])
        self.assertEqual((sent[0]['content'], sent[1]['content']), (note(), 'Look it up.'))
        # The turn's own later requests are built from the summary too.
        self.script += [answering(piece('', calls=[call('kit_read', key='sky')]), done()), answering(piece('Blue.'), done())]
        begin = len(self.calls)
        self.made('And the sky?', session, tool_names=['kit_read'])
        self.assertEqual([call_['messages'][0]['content'] for call_ in self.calls[begin:]], [note()] * 2)

    def test_pictures_and_pdfs_of_the_summarised_turns_are_sent_no_more_and_the_look_says_so(self):
        for settings in (self.reading('reader'), self.reading()):  # one sent the PDF, one its text
            with self.subTest(model=settings.target.model):
                session, _tasks = self.talk(settings=settings, images=[GIF, encoded()])
                self.assertIs(self.ask(session, dryRun=True).get('attached'), True)
                self.compact(session)
                self.assertIn('[1 image(s), not shown] [1 PDF(s), not shown]', self.calls[-1]['messages'][1]['content'])
                _task, sent = self.next(session, settings=settings)
                self.assertEqual(sent[0], user(note()))
                self.assertFalse([message for message in sent if message.keys() - {'role', 'content'}])
                self.assertNotIn('heron', json.dumps(sent))
                self.assertNotIn('attached', self.ask(session, dryRun=True))
        self.assertEqual(DOCUMENT_LEAKS, [])

    def test_a_collection_s_passages_go_with_their_own_turn_alone(self):
        found = dict(query='Next?', hits=[dict(title='Reference', text='A shared passage.', id='passage')])
        session, _tasks = self.talk()
        self.compact(session)
        with patch.object(self.context.knowledge, 'retrieve', return_value=found), \
                patch.object(self.context.knowledge, 'hit_images', return_value=[]):
            _task, sent = self.next(session, settings=self.settings(view=ViewState(knowledge=KNOWLEDGE)))
        self.assertEqual([index for index, message in enumerate(sent) if 'A shared passage.' in message['content']],
                         [len(sent) - 1])
        self.assertEqual(sent[1], user(note()))
        self.assertNotIn('A shared passage.', json.dumps(self.next(session, 'So?')[1]))


class WrittenByTests(CompactChatCase):
    """What the summary's request is sent beside its messages, on Ollama, which loads a model as each request says."""

    def compacted(self, session, target=None):
        """(the options the summary's request was sent, its keep-alive, the context it was fitted to)."""
        writers = []
        make = summaries.make

        def making(app, context, details, found, task_id, whole, way, by, *args, **kwargs):
            writers.append(by)
            return make(app, context, details, found, task_id, whole, way, by, *args, **kwargs)
        self.script.append(answering(piece(SAID), done()))
        with patch.object(summaries, 'make', making):
            made = self.engine.compact(session, target)
            task = self.reach(made['task']['id'], *rec.TERMINAL)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        return self.calls[-1]['options'], self.calls[-1]['keep_alive'], writers[0].limit

    def test_the_model_is_asked_as_the_last_turn_loaded_it(self):
        settings = self.settings(options={'num_ctx': 32768, 'temperature': 0.2, 'num_predict': 2000}, keep_alive=1800)
        session, _tasks = self.talk(settings=settings)
        options, keep_alive, limit = self.compacted(session)
        self.assertEqual((options.pop('num_predict') > 0, options, keep_alive), (True, {'num_ctx': 32768}, 1800))
        self.assertEqual(limit, 32768)

    def test_a_last_turn_with_no_size_of_its_own_is_not_measured_by_an_earlier_one_s(self):
        session, _tasks = self.talk(settings=self.settings(options={'num_ctx': 32768}))
        entered = threading.Event()
        self.script.append(waiting(entered))
        task = self.send('And?', session)  # stopped with nothing said: its request's estimate may not be kept
        self.assertTrue(entered.wait(10))
        self.engine.cancel_task({'id': task['id']})
        self.reach(task['id'], *rec.TERMINAL)
        options, keep_alive, limit = self.compacted(session)
        self.assertEqual((options.keys(), keep_alive, limit), ({'num_predict'}, None, None))

    def test_another_model_is_not_sent_the_chat_s(self):
        session, _tasks = self.talk(settings=self.settings(options={'num_ctx': 32768}, keep_alive=1800))
        options, keep_alive, _limit = self.compacted(session, rec.target('a41d', 'two'))
        self.assertEqual((self.calls[-1]['model'], options.keys(), keep_alive), ('two', {'num_predict'}, None))

    def test_a_turn_that_never_reached_its_host_is_not_the_last_turn(self):
        session, _tasks = self.talk(settings=self.settings(options={'num_ctx': 32768}))
        self.unasked(session)
        self.assertEqual(self.look(session).target, {'hostId': 'a41d', 'model': 'one'})
        self.compact(session)
        self.assertEqual((self.calls[-1]['model'], self.calls[-1]['options']['num_ctx']), ('one', 32768))

    def test_a_chat_whose_only_turn_never_reached_its_host_has_nothing_to_compact(self):
        task = self.made('Never asked.', None, self.settings('gone'))
        self.assertEqual(self.ask(task['contextId'])['state'], 'nothing')


class RefusedTests(CompactChatCase):
    def test_a_refusal_that_names_no_number_is_worked_out_for_three_quarters_of_what_was_sent(self):
        says_nothing = patch.object(READING['reading'], 'capabilities',
                                    replace(READING['reading'].capabilities, context_size=False, running_models=False))
        says_nothing.start()  # nor is it sent a size: Tureen's is assumed
        self.addCleanup(says_nothing.stop)
        for name, settings in (('assumed', self.reading()), ('set', self.settings(options={'num_ctx': 128000}))):
            with self.subTest(context=name):
                session, _tasks = self.talk(8, settings=settings)
                task = self.refused(session, words=NAMELESS, settings=settings)
                ours = [event for event in self.stored_of(task['id'], ev.TEXT_MESSAGE_END) if event.get('metadata')][-1]
                estimate = ours['metadata'][ev.TUREEN]['contextEstimate']
                self.assertEqual(estimate['explicit_context'], 128000)
                look = self.look(session)
                self.assertTrue(look.refused)
                self.assertGreaterEqual(look.whole.size.used, estimate['text_tokens'])
                self.assertLess(look.whole.size.used, estimate['text_tokens'] * 1.05)  # each message's own tokens
                self.assertEqual(look.whole.limit, look.whole.size.used * 3 // 4)
                value = self.record(self.compact(session))
                self.assertLess(value['tokens']['after'], look.whole.limit)
                self.assertLessEqual(self.calls[-1]['options']['num_predict'], look.whole.limit // 8)

    def test_a_refusal_that_names_its_number_says_that_as_much_was_sent(self):
        session, _tasks = self.talk(8)
        words = TOO_LONG.replace('4096', '20000')
        self.refused(session, words=words, settings=self.settings(options={'num_ctx': 128000}))
        look = self.look(session)
        self.assertAlmostEqual(look.whole.size.used, 20000, delta=2)
        self.assertAlmostEqual(look.whole.limit, 15000, delta=2)

    def test_a_turn_refused_before_one_that_never_reached_its_host_is_the_last_still(self):
        session, _tasks = self.talk(5)
        refused = self.refused(session)
        before = self.look(session)
        self.unasked(session)
        look = self.look(session)
        self.assertEqual((look.refused, look.last['id'], look.whole.limit), (True, refused['id'], before.whole.limit))
        self.assertNotIn(refused['id'], self.record(self.compact(session))['runs'])

    def test_a_turn_refused_as_too_long_is_compacted_and_answered(self):
        session, _tasks = self.talk(5)
        refused = self.refused(session)
        look = self.ask(session, dryRun=True)
        self.assertEqual((look['state'], look['figures']['limit']), ('ready', 4096))
        value = self.record(self.compact(session))
        self.assertNotIn(refused['id'], value['runs'])
        self.assertLess(value['tokens']['after'], 4096)
        self.assertLessEqual(self.calls[-1]['options']['num_predict'], 512)
        _task, sent = self.again(session, refused)
        self.assertEqual((sent[0], sent[-1]), (user(note()), user('And next?')))
        self.assertNotIn('Question 1', json.dumps(sent))

    def limits(self, session):
        look = self.look(session)
        return look.whole.limit, look.whole.fixed + (look.whole.size.used - look.whole.fixed) * 3 // 4

    def test_it_is_worked_out_for_the_smallest_of_the_context_known_the_one_named_and_three_quarters(self):
        # About 5,000 tokens are sent: three quarters are less than the 4,096 the host names.
        session, _tasks = self.talk(5)
        self.refused(session)
        limit, quarters = self.limits(session)
        self.assertEqual(limit, quarters)
        self.assertLess(limit, 4096)
        # The one named, where more is sent.
        session, _tasks = self.talk(8)
        self.refused(session)
        limit, quarters = self.limits(session)
        self.assertEqual(limit, 4096)
        self.assertGreater(quarters, 4096)
        # The one known, where it is less.
        self.refused(session, settings=self.settings(options={'num_ctx': 3000}))
        self.assertEqual(self.limits(session)[0], 3000)

    def test_a_refused_turn_too_large_alone_has_nothing_to_win(self):
        session, _tasks = self.talk(3)
        self.refused(session, FILLED * 12)
        asked, runs = len(self.calls), self.engine.list_tasks({'contextId': session})['totalSize']
        for given in ({'dryRun': True}, {}):
            self.assertEqual(self.ask(session, **given)['state'], 'nothing')
        self.assertEqual((len(self.calls), self.engine.list_tasks({'contextId': session})['totalSize']), (asked, runs))


class ReplacedTests(CompactChatCase):
    def test_a_turn_the_summary_tells_of_takes_it_along_and_a_later_one_does_not(self):
        session, tasks = self.talk()
        self.compact(session)
        kept = user(note())
        # Made again and edited, the last turn is asked with the summary still.
        fourth, sent = self.again(session, tasks[3])
        self.assertEqual(sent, [kept, user(question(4))])
        fourth, sent = self.edited(session, 'Another fourth.', fourth)
        self.assertEqual(sent, [kept, user('Another fourth.')])
        # The third is one the summary tells of: what is left is sent as it was said.
        third, sent = self.edited(session, 'Another third.', tasks[2], fourth)
        self.assertEqual(sent, [user(question(1)), assistant(answered(1)), user(question(2)), assistant(answered(2)),
                                user('Another third.')])
        self.assertEqual(self.next(session)[1][0], user(question(1)))

    def test_made_again_a_turn_the_summary_tells_of_is_sent_what_was_said_before_it(self):
        session, tasks = self.talk()
        self.compact(session)
        _task, sent = self.again(session, *tasks[1:])
        self.assertEqual(sent, [user(question(1)), assistant(answered(1)), user(question(2))])

    def test_a_second_compact_takes_the_first_in_and_an_edit_only_it_covers_falls_back_to_the_first(self):
        session, tasks = self.talk()
        self.compact(session, 'One.')
        tasks += [self.say(number, session) for number in range(5, 8)]
        second = self.compact(session, 'Two.')
        older = self.calls[-1]['messages'][1]['content']
        self.assertIn('Earlier summary (written by a model, not by the user):\nOne.', older)
        self.assertNotIn('Question 3', older)
        self.assertIn('Question 4', older)
        self.assertEqual(self.record(second)['runs'], [task['id'] for task in tasks[:6]])
        _task, sent = self.next(session)
        self.assertEqual(sent[:2], [user(note('Two.')), user(question(7))])
        last = _task
        _task, sent = self.edited(session, 'Another sixth.', *tasks[5:], last)
        self.assertEqual(sent, [user(note('One.')), user(question(4)), assistant(answered(4)), user(question(5)),
                                assistant(answered(5)), user('Another sixth.')])


class RefusalTests(CompactChatCase):
    def test_too_little_to_win_starts_no_run_and_asks_no_model(self):
        session = self.made('Hello.')['contextId']
        for given in ({}, {'dryRun': True}):
            found = self.ask(session, **given)
            self.assertEqual((found['state'], 'taskId' in found), ('nothing', False))
        self.assertEqual((len(self.calls), self.engine.list_tasks({'contextId': session})['totalSize']), (1, 1))

    def test_what_is_refused(self):
        with self.assertRaises(SessionNotFoundError):
            self.ask(str(uuid.uuid4()))
        session = self.made('Hello.')['contextId']
        quick = self.send('Hello.', quick=True)
        self.reach(quick['id'], rec.COMPLETED)
        with self.assertRaisesRegex(UnsupportedOperationError, "quick ask's"):
            self.ask(quick['contextId'])
        for kind in ('comparison', 'conversation', 'generate'):
            with self.subTest(kind=kind):
                with self.db.runs._get_conn() as conn:
                    conn.execute('UPDATE sessions SET kind=? WHERE id=?', (kind, session))
                    conn.commit()
                for given in ({}, {'dryRun': True}):
                    with self.assertRaisesRegex(UnsupportedOperationError, 'Only a chat or an agent’s session'):
                        self.ask(session, **given)
                with self.assertRaises(UnsupportedOperationError):
                    self.engine.compact(session)

    def test_a_reply_on_its_way_a_question_and_a_compact_under_way(self):
        session, _tasks = self.talk()

        def refused(words):
            for given in ({}, {'dryRun': True}):
                with self.assertRaisesRegex(UnsupportedOperationError, words):
                    self.ask(session, **given)
        entered = threading.Event()
        self.script.append(waiting(entered))
        task = self.send('And?', session)
        self.assertTrue(entered.wait(10))
        refused('A reply is on its way in this chat')
        self.engine.cancel_task({'id': task['id']})
        self.reach(task['id'], *rec.TERMINAL)
        entered.clear()
        self.script.append(waiting(entered))
        task_id = self.ask(session)['taskId']
        self.assertTrue(entered.wait(10))
        refused('compacted already')
        self.engine.cancel_task({'id': task_id})
        self.reach(task_id, *rec.TERMINAL)
        self.assertEqual(self.next(session)[1][0], user(question(1)))  # stopped, it left nothing
        self.script.append(answering(piece(calls=[call()]), done()))
        self.made('Weather?', session, self.settings(tools=[WEATHER]))
        refused('This chat waits for an answer')


class ExportTests(CompactChatCase):
    def test_an_export_holds_the_summary_where_it_was_made_and_the_messages_it_stands_for(self):
        settings = self.settings(system='Be brief.')
        session, _tasks = self.talk(settings=settings)
        self.compact(session)

        def made():
            runs, _before = self.db.runs.read_session(session)
            return chat_run.snapshot(self.db.runs.get_session(session), runs, self.db.artifacts.read)
        found = made()
        self.assertEqual([message['role'] for message in found['messages']], [*['user', 'assistant'] * 4, 'summary'])
        self.assertEqual((found['system'], found['messages'][-1]['content']), ('Be brief.', SAID))
        self.assertEqual(found['messages'][-1]['summary']['reason'], 'asked')
        self.next(session, settings=settings)
        found = made()
        self.assertEqual([message['role'] for message in found['messages']][-3:], ['summary', 'user', 'assistant'])
        written = export_markdown(found)
        self.assertIn(SAID, written)
        self.assertIn(question(1).strip(), written)

    def test_an_export_leaves_out_a_summary_that_tells_of_a_replaced_turn(self):
        session, tasks = self.talk()
        self.compact(session)

        def made():
            runs, _before = self.db.runs.read_session(session)
            return chat_run.snapshot(self.db.runs.get_session(session), runs, self.db.artifacts.read)
        # The last turn is none the summary tells of.
        fourth, _sent = self.edited(session, 'Another fourth.', tasks[3])
        said, = [message for message in made()['messages'] if message['role'] == 'summary']
        self.assertNotIn('replacedBy', said)
        self.assertIn(SAID, export_markdown(made()))
        third, _sent = self.edited(session, 'Another third.', tasks[2], fourth)
        said, = [message for message in made()['messages'] if message['role'] == 'summary']
        self.assertEqual((said['content'], said['replacedBy']), (SAID, third['id']))
        written = export_markdown(made())
        self.assertNotIn(SAID, written)
        self.assertNotIn('## Summary', written)
        self.assertIn('Another third.', written)


class NextTurnTestsOverSocket(engine_modes.OverSocket, NextTurnTests):
    """The same through a daemon's socket."""


if __name__ == '__main__':
    unittest.main()
