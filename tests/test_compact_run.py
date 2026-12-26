"""A compact between an agent's session's runs (step 15, WP-336, `agent.compact_run`), through a real engine with a
scripted model (none is called): the next run's first request built from its summary, after a restart too; its cost; its
stop, its failure and a restart in the middle of it; too little to win; what may not be compacted; a second compact and a
run's own summary after one; what goes with it; what each reader shows of it; and a summary whose turn was replaced, as
pure functions. A recipe's run is one of the session's agent's runs; and the steps of a recipe's run whose own summary
could not be made, with its check."""
import contextlib
import json
import threading
import unittest
import uuid
from types import SimpleNamespace
from unittest.mock import patch

from engine_kind import WAIT, until
from pdf_kit import HERON, pdf
from provider_fixture import READING
from src.agent import compact_run, loop
from src.agent import context as contexts
from src.agent import plan as plans
from src.agent import plan_document
from src.agent import summary as summaries
from src.cli.history import Shown
from src.chat_run import context_of, summary_holds
from src.engine import events as ev
from src.engine import records as rec
from src.engine.artifacts import read_whole
from src.engine.engine import Holder
from src.engine.reader import SessionReader
from src.engine.errors import InvalidParamsError, SessionNotFoundError, TaskNotFoundError, UnsupportedOperationError
from src.providers import PROVIDERS
from src.run_words import spending
from test_agent_plan import planning
from test_agent_cost import PRICES
from test_agent_summary import SAID, TOOLS, SummaryCase, long, noted, reading, row, summary
from test_chat_run import answering, broken, call, done, piece, waiting
from test_plan_document import writing
from test_recipe_agent import CHECK, CheckCase
from test_recipe_run import RecipeCase, prompted, steps
from test_skill_summary import END, RunCase, using
from test_skill_tools import loading

SMALL = rec.target('a41d', 'small')


class CompactCase(SummaryCase):
    def setUp(self):
        super().setUp()
        self.kept(20000)  # nothing here fills it

    def change(self, statement, *values):
        with self.db.runs._get_conn() as conn:
            conn.execute(statement, values)
            conn.commit()

    def runs(self, session):
        """The session's runs, in order."""
        return [self.db.runs.get_run(task['id']) for task in
                reversed(self.engine.list_tasks({'contextId': session})['tasks'])]

    def worked(self, *more, **fields):
        """A run of three reading turns that answered `Done.`."""
        task = self.go(reading(1), reading(2), reading(3), [piece('Done.'), done()], **fields)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        return task

    def compact(self, session, *scripted, target=SMALL, **given):
        """Compact the session with the model scripted; the compact's task once it ended."""
        self.script += [item if callable(item) else answering(*item) for item in scripted]
        given.setdefault('share', 0)
        task = self.engine.compact(session, target, **given)['task']
        return self.reach(task['id'], *rec.TERMINAL)

    def look(self, session, **given):
        return compact_run.CompactKind(self.context).look(given, self.db.runs.context_details(session), self.db.runs)

    def next(self, session, text='And next?', reply='Next.'):
        """The session's next run, one turn; (its task, the messages its request was sent, without the system prompt)."""
        task = self.go([piece(reply), done()], prompt=text, context_id=session)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.given()[0]['role'], 'system')
        return task, self.given()[1:]

    def summary_of(self, task):
        value, = self.summaries(task['id'])
        return value


class BetweenTests(CompactCase):
    def test_the_next_run_s_request_is_built_from_the_summary_after_a_restart_too(self):
        first = self.worked()
        session = first['contextId']
        last = self.given()  # the first run's last request
        # Measured from the log alone, it knows what a request there holds beside its messages.
        whole = self.look(session).whole
        system, tools = self.calls[-1]['messages'][:1], self.calls[-1]['tools']
        self.assertEqual((whole.fixed, whole.limit, whole.output), (contexts.estimate(system, tools), 20000, 100))
        made = self.compact(session, summary())
        self.assertEqual(made['status']['state'], rec.COMPLETED)
        # What its model was asked: the outline, then all that came before the last reply, with no tools.
        asked = self.calls[-1]
        self.assertEqual((asked['tools'], asked['options']['num_predict']), (None, 100))
        system, older = asked['messages']
        self.assertEqual(system, {'role': 'system', 'content': summaries.OUTLINE})
        self.assertTrue(older['content'].startswith(summaries.ASK + '\n\nUser: Do it.\n\nAssistant: ' + long(1)))
        self.assertIn(long(3), older['content'])
        self.assertNotIn('Done.', older['content'])
        # The record: the range is the earlier run's, from its first message to what is before its last reply.
        value = self.summary_of(made)
        answer = self.assistants(first['id'])[-1]
        self.assertEqual({key: value[key] for key in ('text', 'reason', 'runs', 'taskId', 'from', 'through')},
                         {'text': SAID, 'reason': 'asked', 'runs': [], 'taskId': first['id'], 'from': 1,
                          'through': self.sequence_of(first['id'], answer) - 1})
        self.assertEqual(self.step_names(made['id']), [summaries.STEP])
        expected = [noted(), {'role': 'assistant', 'content': 'Done.'}, {'role': 'user', 'content': 'And next?'}]
        second, sent = self.next(session)
        self.assertEqual(sent, expected)
        self.assertLess(len(str(sent)), len(str(last)) // 3)
        # What the compact said the next request would hold, but for the person's new message, is what it held.
        after, held = value['tokens']['after'], self.ends(second['id'])[0][loop.CONTEXT]['estimate']
        self.assertLessEqual(abs(held - after), 25)
        self.restart()
        _third, sent = self.next(session, 'And then?')
        self.assertEqual(sent, [*expected, {'role': 'assistant', 'content': 'Next.'},
                                {'role': 'user', 'content': 'And then?'}])

    def test_the_share_kept_the_outline_the_reason_and_the_words_are_given(self):
        session = self.worked()['contextId']
        room = self.engine.compact(session, SMALL, share=100)
        self.assertIsNone(room['task'])  # all of it fits what is kept
        self.extra['small'] = dict(self.extra['small'], parameters='num_ctx 3000')
        self.next(session)  # its request measured against the smaller context
        made = self.compact(session, summary(), share=40, outline='Write a haiku.', reason='test', keep_words='The keys.')
        system, older = self.calls[-1]['messages']
        self.assertEqual(system['content'], 'Write a haiku.\n\n' + compact_run.KEEP.format('The keys.'))
        self.assertIn(long(1), older['content'])
        self.assertNotIn(long(2), older['content'])
        self.assertEqual(self.summary_of(made)['reason'], 'test')
        _task, sent = self.next(session, 'So?')
        self.assertEqual(sent[0], noted())
        self.assertEqual(sent[1]['content'], long(2))
        for wrong in ({'keep_words': 'x' * 2001}, {'share': 101}, {'outline': ''}):
            with self.assertRaises(InvalidParamsError):
                self.engine.compact(session, SMALL, **wrong)

    def test_its_cost_is_the_run_s_by_the_prices_of_the_model_that_wrote(self):
        session = self.worked()['contextId']
        self.extra['priced'] = dict(self.extra['priced'], pricing=PRICES)
        made = self.compact(session, summary(last=done(1000, 500)), target=rec.target('a41d', 'priced'))
        self.assertEqual(self.calls[-1]['model'], 'priced')
        closing = self.closing(made['id'])
        self.assertEqual((closing['usage'], self.ours(closing)['cost']),
                         ([ev.token_usage('ollama', 'priced', 1000, 500)], ev.cost(0.002)))
        spent = [spending(SimpleNamespace(root=self.root(run['id'])))
                 for run in self.runs(session)]
        self.assertAlmostEqual(sum(known or 0 for known, _unknown in spent), 0.002)
        self.assertEqual(self.db.runs.get_run(made['id'])['usage'], closing['usage'])

    def root(self, task_id):
        reader, = SessionReader.fold([self.db.runs.get_run(task_id) | {'events': self.db.runs.read_events(task_id)}])
        return reader.root

    def test_stopped_failed_or_cut_off_by_a_restart_nothing_of_it_is_read(self):
        session = self.worked()['contextId']
        details, messages = self.db.runs.context_details(session), self.db.runs.context_messages(session)
        entered = threading.Event()
        self.script.append(waiting(entered, [piece('Goal: re')]))
        task = self.engine.compact(session, SMALL, share=0)['task']
        self.assertTrue(entered.wait(10))
        # One run at a time: neither another compact nor a run of the agent's.
        with self.assertRaisesRegex(UnsupportedOperationError, 'a run that is not finished'):
            self.engine.compact(session, SMALL)
        with self.assertRaisesRegex(UnsupportedOperationError, 'a run that is not finished'):
            self.sent(loop.send_params('Go on.', SMALL, context_id=session))
        self.engine.cancel_task({'id': task['id']})
        self.assertEqual(self.reach(task['id'], *rec.TERMINAL)['status']['state'], rec.CANCELED)
        failed = self.compact(session, broken(message='No.'), broken(message='No.'))
        self.assertEqual(failed['status']['state'], rec.FAILED)
        self.assertIn('No.', failed['status']['message']['parts'][0]['text'])
        entered.clear()
        self.script.append(waiting(entered))
        task = self.engine.compact(session, SMALL, share=0)['task']
        self.assertTrue(entered.wait(10))
        self.restart()
        self.assertIn(self.state(task['id']), (rec.CANCELED, rec.FAILED))
        self.assertEqual(self.db.runs.context_details(session), details)
        self.assertEqual(self.db.runs.context_messages(session), messages)
        _task, sent = self.next(session)
        self.assertEqual((sent[0]['content'], len(sent)), ('Do it.', 9))

    def test_a_summary_written_in_a_run_that_did_not_complete_is_not_read(self):
        session = self.worked()['contextId']
        made = self.compact(session, summary())
        self.change("UPDATE runs SET state='TASK_STATE_FAILED' WHERE id=?", made['id'])
        self.assertEqual(self.next(session)[1][0]['content'], 'Do it.')

    def test_with_too_little_to_win_no_run_is_started_and_no_model_asked(self):
        task = self.go([piece('Hello.'), done()])
        session, asked = task['contextId'], len(self.calls)
        found = self.engine.compact(session, SMALL, share=0)
        nothing = found['nothing']
        self.assertEqual((found['task'], nothing['least'], nothing['limit']), (None, 162, 20000))
        # Twice a summary's cap, by what the session holds and not by the model's context (WP-337).
        self.assertLess(nothing['older'], nothing['least'])
        self.assertGreater(nothing['tokens'], nothing['older'])
        self.assertEqual((len(self.calls), len(self.runs(session))), (asked, 1))
        # Right after a compact there is nothing more to win.
        session = self.worked()['contextId']
        self.compact(session, summary())
        self.assertIsNone(self.engine.compact(session, SMALL, share=0)['task'])

    def test_with_no_context_known_the_share_is_of_what_the_session_holds(self):
        self.unknown()
        session = self.worked()['contextId']
        made = self.compact(session, summary(), share=50)
        self.assertEqual(made['status']['state'], rec.COMPLETED)
        _task, sent = self.next(session)
        # Half of the messages reaches into the second reading's round, which is not parted.
        self.assertEqual((sent[0], sent[1]['content']), (noted(), long(2)))

    def test_what_is_not_compacted_is_refused(self):
        with self.assertRaises(SessionNotFoundError):
            self.engine.compact(str(uuid.uuid4()), SMALL)
        other = self.turn([piece('Hi.'), done()])['contextId']
        self.change("UPDATE sessions SET kind='comparison' WHERE id=?", other)
        with self.assertRaisesRegex(UnsupportedOperationError, "only a chat or an agent's session"):
            self.engine.compact(other, SMALL)
        session = self.worked()['contextId']
        with self.assertRaises(UnsupportedOperationError):
            self.engine.compact(session, rec.target('none', 'small'))
        message = rec.message(str(uuid.uuid4()), rec.ROLE_USER, [rec.text_part('x')], context_id=session)
        params = {**rec.send_params(message), 'metadata': {rec.EXT: {'kind': 'compact', 'target': SMALL}}}
        with self.assertRaisesRegex(InvalidParamsError, 'a compact is started by the engine'):
            self.engine.send(params)

    def test_a_compact_after_a_run_s_own_summary_takes_in_the_task_that_one_kept(self):
        task, _fourth = self.filled([piece('Done.'), done()])
        own, session = self.summary_of(task), task['contextId']
        self.assertGreater(own['from'], 1)
        value = self.summary_of(self.compact(session, summary('Two.')))
        answer = self.sequence_of(task['id'], self.assistants(task['id'])[-1])
        self.assertEqual((value['runs'], value['taskId'], value['from'], value['through']), ([], task['id'], 1, answer - 1))
        asked = self.calls[-1]['messages'][1]['content']
        self.assertIn(SAID, asked)
        self.assertIn('User: Do it.', asked)
        self.assertEqual(self.next(session)[1], [noted('Two.'), {'role': 'assistant', 'content': 'Done.'},
                                                 {'role': 'user', 'content': 'And next?'}])

    def test_a_second_compact_and_a_run_s_own_summary_carry_the_first_on(self):
        first = self.worked()
        session = first['contextId']
        self.compact(session, summary('One.'))
        second = self.worked(context_id=session, prompt='Again.')
        made = self.compact(session, summary('Two.'))
        self.assertIn('Earlier summary (written by a model, not by the user):\nOne.', self.calls[-1]['messages'][1]['content'])
        value = self.summary_of(made)
        self.assertEqual((value['runs'], value['taskId']), ([first['id']], second['id']))
        third, sent = self.next(session)
        self.assertEqual(sent, [noted('Two.'), {'role': 'assistant', 'content': 'Done.'},
                                {'role': 'user', 'content': 'And next?'}])
        # The next run's own, once a request is refused as too long.
        self.script += [answering(*reading(1)), answering(*reading(2)), broken(message=TOO_LONG), answering(*summary('Three.')),
                        answering(piece('End.'), done())]
        task = self.reach(self.sent(loop.send_params('More.', SMALL, tools=TOOLS, context_id=session))['id'], *rec.TERMINAL)
        value = self.summary_of(task)
        self.assertEqual((value['runs'], value['taskId']), ([first['id'], second['id'], third['id']], task['id']))
        self.assertIn('Two.', self.calls[-2]['messages'][1]['content'])
        self.assertEqual(self.given()[1], noted('Three.'))


TOO_LONG = "This model's maximum context length is 4096 tokens. However, your messages resulted in 5000 tokens."


class BesideTests(CompactCase):
    """What goes with a compact's summary, as with a run's own."""

    def test_the_plan_and_the_plan_document_go_with_it(self):
        tools = [*TOOLS, plans.NAME]
        script = [[piece(long(1), calls=[planning(('Read', 'completed'), ('Write', 'pending'))]), done()],
                  [piece(long(2), calls=[call(plan_document.NAME, content='# The plan\n\nRead, then write.')]), done()],
                  reading(3), [piece('Done.'), done()]]
        task = self.agent('small', *script, tools=tools)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        session = task['contextId']
        value = self.summary_of(self.compact(session, summary()))
        self.assertEqual([step['status'] for step in value['plan']['plan']], ['completed', 'pending'])
        self.assertIn('# The plan\n\nRead, then write.', value['document']['content'])
        # The session's plan is current still: a compact is not the session's newest run.
        self.assertEqual(self.db.runs.newest_activity(session, plans.TYPE)['newest'], task['id'])
        self.agent('small', [piece('Next.'), done()], tools=tools, prompt='Go on.', context_id=session)
        self.assertEqual(self.given()[1], summaries.note(SAID, plan=value['plan'], document=value['document']))

    DOCUMENT = '# The plan\n\nRead, then write.'

    def written(self, then=()):
        """The session of a run that wrote the plan document in its second turn, and `then` in its third."""
        task = self.agent('small', reading(1), [piece(long(2), calls=[writing(self.DOCUMENT)]), done()],
                          [piece(long(3), calls=[*then, call('kit_read', key='k3')]), done()],
                          [piece('Done.'), done()], tools=[*TOOLS, plans.NAME])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        return task['contextId']

    def sent_after(self, session):
        self.agent('small', [piece('Next.'), done()], tools=[*TOOLS, plans.NAME], prompt='Go on.', context_id=session)
        return json.dumps(self.given())

    def test_a_plan_document_the_person_cleared_does_not_come_back(self):
        session = self.written()
        self.assertEqual(self.engine.clear_plan_document({'contextId': session}), {'cleared': True})
        value = self.summary_of(self.compact(session, summary()))
        self.assertIsNone(value.get('document'))
        self.assertNotIn('Read, then write.', self.sent_after(session))

    def test_one_not_cleared_is_kept(self):
        session = self.written()
        value = self.summary_of(self.compact(session, summary()))
        self.assertEqual((value['document']['version'], self.DOCUMENT in value['document']['content']), (1, True))
        self.assertIn('Read, then write.', self.sent_after(session))

    def test_one_a_later_run_was_given_and_the_person_cleared_since_does_not_either(self):
        session = self.written()
        self.agent('small', reading(4), reading(5), [piece('Done again.'), done()], tools=[*TOOLS, plans.NAME],
                   prompt='Go on.', context_id=session)
        self.assertIn('Read, then write.', json.dumps(self.given()))  # the note it began with
        self.assertEqual(self.engine.clear_plan_document({'contextId': session}), {'cleared': True})
        value = self.summary_of(self.compact(session, summary()))
        self.assertIsNone(value.get('document'))
        self.assertNotIn('Read, then write.', self.sent_after(session))


class RecipeTests(RecipeCase, CompactCase):
    """A recipe's run in the session is one of its agent's."""

    def recipe(self, *scripted, model='small', **fields):
        self.script += [answering(*chunks) for chunks in scripted]
        task = self.play(prompted('Read it all.', tools=TOOLS, roles={'orchestrator': {'hostId': 'a41d', 'model': model}}),
                         **fields)
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.said(task))
        return task

    def test_a_session_of_a_recipe_s_run_alone_is_compacted_and_its_next_run_built_from_the_summary(self):
        task = self.recipe(reading(1), reading(2), reading(3), [piece('Done.'), done()])
        session, look = task['contextId'], self.look(task['contextId'])
        # The model is its recipe's role's; the size is its last request's.
        self.assertEqual((look.last['kind'], look.target), ('recipe', {'hostId': 'a41d', 'model': 'small'}))
        system, tools = self.calls[-1]['messages'][:1], self.calls[-1]['tools']
        self.assertEqual((look.whole.fixed, look.limit),
                         (contexts.estimate(system if system[0]['role'] == 'system' else [], tools), 20000))
        made = self.compact(session, summary())
        self.assertEqual(made['status']['state'], rec.COMPLETED)
        self.assertIn('User: Read it all.', self.calls[-1]['messages'][1]['content'])
        self.assertEqual(self.next(session)[1], [noted(), {'role': 'assistant', 'content': 'Done.'},
                                                 {'role': 'user', 'content': 'And next?'}])

    def test_of_a_session_of_both_the_newest_run_s_is_taken(self):
        self.extra['priced'] = dict(self.extra['priced'], parameters='num_ctx 9000')
        session = self.worked()['contextId']
        played = self.recipe(reading(4), [piece('Read.'), done()], model='priced', context_id=session)
        look = self.look(session)
        self.assertEqual((look.last['id'], look.target, look.limit),
                         (played['id'], {'hostId': 'a41d', 'model': 'priced'}, 9000))
        # A recipe of fixed steps asked no model: it is the last run, and the size is of the last request there was.
        replayed = self.play(steps(('kit_read', {'key': 'sky'})), context_id=session)
        self.assertEqual(replayed['status']['state'], rec.COMPLETED, self.said(replayed))
        look = self.look(session)
        self.assertEqual((look.last['id'], look.target, look.limit),
                         (replayed['id'], {'hostId': 'a41d', 'model': 'priced'}, 9000))
        made = self.compact(session, summary())
        self.assertEqual(made['status']['state'], rec.COMPLETED)
        self.assertIn(played['id'], self.summary_of(made)['runs'])
        self.assertEqual(self.next(session)[1][0], noted())
        self.assertEqual(self.look(session).target, {'hostId': 'a41d', 'model': 'small'})


class CheckOrderTests(CheckCase, CompactCase):
    def test_the_check_of_a_recipe_whose_summary_could_not_be_made_follows_the_summary_s_step(self):
        self.unknown()
        self.allowed()
        self.write('done.txt', 'ok\n')
        turns = [[piece(long(number), calls=[call('read', path='notes.txt')]), done()] for number in (1, 2, 3)]
        self.script += [*(answering(*turn) for turn in turns), broken(message=TOO_LONG), broken(message='No.'),
                        broken(message='Still no.')]
        task = self.play(self.checked(roles={'orchestrator': {'hostId': 'a41d', 'model': 'small'}}), folder=self.work)
        self.assertEqual((task['status']['state'], self.started), (rec.COMPLETED, [CHECK]), self.said(task))
        self.assertEqual(self.summaries(task['id']), [])
        steps = [(kind == ev.STEP_STARTED, name) for kind, name in self.steps(task['id'])]
        self.assertEqual(steps[-4:], [(True, 'summary'), (False, 'summary'), (True, 'check 1'), (False, 'check 1')])
        self.assertWellFormed(task['id'])


class DocumentTests(CompactCase):
    """A PDF in the session, on a host of a type that reads one for a model whose details say so, a page 100 tokens."""
    PAGES = 40
    READS = 'c63f'

    def setUp(self):
        registered = patch.dict(PROVIDERS, READING)
        registered.start()
        self.addCleanup(registered.stop)
        super().setUp()
        self.db.hosts.add_host(self.READS, 'Reading', 'http://127.0.0.1:9', False, provider='reading')
        services = self.context.services.catalog
        listed = services.models.side_effect
        self.details = {'reader': {'capabilities': ['completion', 'tools', 'documents']},
                        'blind': {'capabilities': ['completion', 'tools']}}
        catalog = patch.object(services, 'models', side_effect=lambda connection, cancel=None, refresh=False: [
            *listed(connection, cancel, refresh), *self.details.items()])
        catalog.start()
        self.addCleanup(catalog.stop)

    def attached(self, then):
        """The session of a run whose model was sent a PDF of `PAGES` pages, and of one of the model `then` after it, each
        answered in a word."""
        self.script.append(answering(piece('Grey.'), done()))
        params = loop.send_params('What colour?', rec.target(self.READS, 'reader'))
        params['message']['parts'].append(rec.raw_part(pdf(*[HERON] * self.PAGES), 'application/pdf', 'birds.pdf'))
        task = self.reach(self.sent(params)['id'], *rec.TERMINAL)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        later = self.run_agent([piece('Yes.'), done()], tools=TOOLS, prompt='Sure?', target=rec.target(self.READS, then),
                        context_id=task['contextId'])
        self.assertEqual(later['status']['state'], rec.COMPLETED)
        self.assertEqual(any('documents' in message for message in self.given()), then == 'reader')
        return task['contextId']

    def test_its_pages_are_counted_for_a_model_that_reads_one(self):
        session = self.attached('reader')
        look = self.look(session)
        self.assertGreater(look.older, self.PAGES * 100)
        value = self.summary_of(self.compact(session, summary()))
        self.assertGreater(value['tokens']['before'] - value['tokens']['after'], self.PAGES * 90)

    def test_and_not_for_one_that_reads_none(self):
        session, asked = self.attached('blind'), len(self.calls)
        found = self.engine.compact(session, rec.target(self.READS, 'blind'), share=0)
        self.assertEqual((found['task'], len(self.calls)), (None, asked))
        self.assertLess(found['nothing']['older'], 100)
        self.assertEqual(found['nothing']['tokens'], self.look(session).whole.size.used)

    def test_where_no_request_says_the_details_held_do_and_no_host_is_asked(self):
        kind, catalog = compact_run.CompactKind(self.context), self.context.services.catalog
        for details, pages in ((None, 0), (self.details['blind'], 0), (self.details['reader'], 100)):
            with self.subTest(details=details), patch.object(catalog, 'cached_details', return_value=details), \
                    patch.object(catalog, 'details', side_effect=AssertionError):
                self.assertEqual(kind._sent_to({'hostId': self.READS, 'model': 'x'}, None)[0], pages)


class SkillTests(RunCase):
    """The skills loaded in the earlier work are given again with a compact's summary."""

    def test_a_loaded_skill_goes_with_it_the_same_bytes_in_the_next_run(self):
        self.add('alpha')
        self.kept(20000)
        task, _sent = self.play(using(loading('alpha')), reading(1), reading(2), END)
        session = task['contextId']
        self.script.append(answering(*summary('S1')))
        made = self.reach(self.engine.compact(session, SMALL, share=0)['task']['id'], *rec.TERMINAL)
        value, = self.summaries(made['id'])
        self.assertEqual((value['skills']['given'], value['skills']['left']), (['alpha'], []))
        self.assertIn('BODY-OF-alpha', value['skills']['content'])
        _task, sent = self.play(END, prompt='Next.', context_id=session)
        self.assertEqual(sent[0][1], self.noted(1, value))
        self.assertEqual(json.dumps(sent[0]).count('BODY-OF-alpha'), 1)


class RoleTests(CompactCase):
    def test_a_run_that_named_no_model_is_measured_for_the_one_its_role_is_bound_to(self):
        self.engine.set_role({'name': 'orchestrator', 'hostId': 'a41d', 'model': 'small'})
        self.script += [answering(*chunks) for chunks in (reading(1), reading(2), [piece('Done.'), done()])]
        task = self.reach(self.sent(loop.send_params('Do it.', None, tools=TOOLS))['id'], *rec.TERMINAL)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.look(task['contextId']).target, {'hostId': 'a41d', 'model': 'small'})
        self.assertEqual(self.compact(task['contextId'], summary())['status']['state'], rec.COMPLETED)


class ShownTests(CompactCase):
    """What each reader shows of a session with a compact, as it is today."""

    def test_the_turns_the_runs_the_tasks_and_an_export(self):
        first = self.worked()
        session = first['contextId']
        turns, messages = self.db.runs.current_turns(session), self.db.runs.context_messages(session)
        listed = self.engine.list_sessions({})['sessions']
        made = self.compact(session, summary())
        # No turn of the session, and no message of it.
        self.assertEqual(self.db.runs.current_turns(session), turns)
        self.assertEqual(self.db.runs.context_messages(session), messages)
        self.assertEqual([(one['contextId'], one['title'], one['kind']) for one in self.engine.list_sessions({})['sessions']],
                         [(one['contextId'], one['title'], one['kind']) for one in listed])
        # A run of it, with no message.
        self.assertEqual([(run['kind'], run['state']) for run in self.runs(session)],
                         [('agent', rec.COMPLETED), ('compact', rec.COMPLETED)])
        start, = self.stored_of(made['id'], ev.RUN_STARTED)
        self.assertEqual(start['input']['messages'], [])
        self.assertEqual(self.messages(made['id']), [])
        self.assertEqual([task['id'] for task in self.engine.list_tasks({'contextId': session})['tasks']],
                         [made['id'], first['id']])
        task = self.engine.get_task({'id': made['id']})
        self.assertEqual((task['status']['state'], task.get('history'), task.get('artifacts')), (rec.COMPLETED, None, None))
        # An export: the summary, in its place.
        text = read_whole(self.engine, self.engine.export_session({'contextId': session, 'format': 'json'})['artifactId'])[0]
        conversation = json.loads(text)['conversation']
        self.assertEqual([message['role'] for message in conversation['messages']],
                         ['user', *['assistant', 'tool'] * 3, 'assistant', 'summary'])
        self.assertEqual(conversation['messages'][-1]['content'], SAID)
        self.assertEqual(self.engine.read_session({'contextId': session})['runs'][1]['request']['target'], SMALL)
        text = read_whole(self.engine, self.engine.export_session({'contextId': session, 'format': 'markdown'})['artifactId'])[0]
        self.assertIn('## Summary\n\n' + SAID, text.decode())
        self.assertGreater(text.decode().index('## Summary'), text.decode().index('Done.'))
        self.assertEqual(conversation['tools'], TOOLS)  # the last agent's run's: a compact has none

    def test_what_a_command_and_sessions_read_give(self):
        first = self.worked()
        session = first['contextId']
        self.compact(session, summary())
        runs = self.engine.read_session({'contextId': session})['runs']
        self.assertEqual([(run['kind'], run['request']['kind'], run['state']) for run in runs],
                         [('agent', 'agent', rec.COMPLETED), ('compact', 'compact', rec.COMPLETED)])
        self.assertEqual([row['event']['type'] for row in runs[1]['events']],
                         [ev.RUN_STARTED, ev.STEP_STARTED, ev.CUSTOM, ev.STEP_FINISHED, ev.RUN_FINISHED])
        trees = [(run, reader.tree()) for run, reader in zip(runs, SessionReader.fold(runs))]
        shown = Shown(self.engine.get_session({'contextId': session}), str).lines(trees)
        last = shown[max(index for index, line in enumerate(shown) if line.startswith(('Run ', 'Compact '))):]
        # The summary itself is not shown, as a run's own is not.
        self.assertRegex(last[0], r'^Compact 2 · \d{4}-\d\d-\d\d \d\d:\d\d · completed$')
        self.assertEqual(last[1], '  Model: small on a41d')
        self.assertRegex(last[2], '^  Earlier work was compacted, as you asked: about ')
        self.assertEqual(len(last), 3)

    def test_a_session_not_kept_is_still_one_with_a_compact(self):
        task = self.worked()
        session = task['contextId']
        self.change("UPDATE sessions SET origin='cli' WHERE id=?", session)
        self.change("UPDATE runs SET request=json_set(request, '$.keep', 'none') WHERE id=?", task['id'])
        self.assertEqual(self.db.runs.unkept_sessions(session_id=session), [session])
        self.engine._unkept[session] = [Holder(), True, task['id']]  # its command is there still
        self.compact(session, summary())
        self.assertEqual(self.db.runs.unkept_sessions(session_id=session), [session])
        self.next(session)
        self.assertEqual(self.db.runs.unkept_sessions(session_id=session), [])

    def test_one_whose_command_goes_while_a_compact_works_is_deleted_as_that_ends(self):
        task = self.worked()
        session, holder = task['contextId'], Holder()
        self.change("UPDATE sessions SET origin='cli' WHERE id=?", session)
        self.change("UPDATE runs SET request=json_set(request, '$.keep', 'none') WHERE id=?", task['id'])
        self.engine._unkept[session] = [holder, True, task['id']]
        entered = threading.Event()
        self.script.append(waiting(entered))
        made = self.engine.compact(session, SMALL, share=0)['task']
        self.assertTrue(entered.wait(10))
        self.engine.let_go(holder)
        self.assertIsNotNone(self.db.runs.get_session(session))
        with contextlib.suppress(TaskNotFoundError):  # gone before it was answered
            self.engine.cancel_task({'id': made['id']})
        until(lambda: self.db.runs.get_session(session) is None, WAIT)


def told(run_id, sequence, value):
    return {'run_id': run_id, 'sequence': sequence, 'stretch_id': run_id, 'type': ev.CUSTOM, 'content': None,
            'message_id': None, 'role': None, 'owner': None, 'call_id': None, 'name': ev.SUMMARY, 'parent': None,
            'code': None, 'value': None, 'ours': value}


class HoldsTests(unittest.TestCase):
    """A summary of a turn that was replaced is passed over, whoever wrote it."""

    def details(self, *runs, told=()):
        """The session of `runs`, each a question and an answer, with the summaries `told` after them."""
        rows = [item for run in runs for item in (row(f'{run}-u', run, 1, 'user', f'{run}?'),
                                                  row(f'{run}-a', run, 2, 'assistant', f'{run}!'))]
        return {'messages': rows, 'runs': dict.fromkeys(runs, rec.COMPLETED), 'events': list(told), 'given': {}}

    def test_the_rule(self):
        runs = {'a': '', 'b': ''}
        for value, holds in (({'runs': ['a'], 'taskId': 'b'}, True), ({'runs': ['a', 'x']}, False),
                             ({'runs': [], 'taskId': 'x'}, False), ({'runs': [], 'taskId': None}, True), ({}, True)):
            with self.subTest(value=value):
                self.assertIs(summary_holds(value, runs), holds)

    def test_a_replaced_turn_s_summary_is_not_sent_and_the_newest_earlier_one_is(self):
        early = told('c1', 2, {'text': 'Early.', 'runs': ['a']})
        late = told('c2', 2, {'text': 'Late.', 'runs': ['a', 'b']})

        def sent(details):
            found = summaries.latest(details)
            return (found and found.text, [message['content'] for message in
                                           context_of(summaries.without(details, found), 'd')[0]])
        # Both hold: a compact's own run holds no message, and that says nothing.
        self.assertEqual(sent(self.details('a', 'b', 'c', told=[early, late])), ('Late.', ['c?', 'c!']))
        # The turn b made again, as b2: the later summary tells of what is gone.
        self.assertEqual(sent(self.details('a', 'b2', told=[early, late])), ('Early.', ['b2?', 'b2!']))
        # The turn a edited: neither holds.
        self.assertEqual(sent(self.details('a2', told=[early, late])), (None, ['a2?', 'a2!']))

    def test_a_run_s_own_summary_goes_with_the_run(self):
        own = told('b', 9, {'text': 'Own.', 'runs': ['a'], 'taskId': 'b', 'from': 2, 'through': 5})
        self.assertEqual(summaries.latest(self.details('a', 'b', told=[own])).text, 'Own.')
        self.assertIsNone(summaries.latest(self.details('a', 'b2', told=[own])))

    def test_what_was_carried_before_a_summary_that_no_longer_holds_is_before_none(self):
        part = {**told('a', 3, None), 'type': ev.REASONING_ENCRYPTED_VALUE, 'name': None, 'message_id': 'a-a',
                'value': 'v', 'ours': {'provider': 'anthropic', 'hostId': 'h', 'model': 'm'}}
        for gone, before in ((False, True), (True, False)):
            late = told('c1', 2, {'text': 'Late.', 'runs': ['x'] if gone else [], 'taskId': None})
            message = context_of(self.details('a', told=[part, late]), 'd')[0][1]
            self.assertEqual([item['summarised'] for item in message['carried']], [before])


class ReplacedTests(CompactCase):
    """The same through the store, whose messages say which turn was replaced."""

    def test_a_compact_is_kept_while_its_turns_stand_and_dropped_when_one_is_replaced(self):
        session = self.worked()['contextId']
        early = self.compact(session, summary('Early.'))
        second = self.worked(context_id=session, prompt='Again.')
        self.compact(session, summary('Late.'))
        runs = self.db.runs
        self.assertEqual(summaries.latest(runs.context_details(session)).text, 'Late.')
        # As a turn made again leaves them (`RunStore._supersede`).
        self.change('UPDATE messages SET is_current=0 WHERE run_id=?', second['id'])
        found = summaries.latest(runs.context_details(session))
        self.assertEqual((found.text, found.task_id), ('Early.', early['id']))
        self.assertEqual(self.next(session)[1][0], noted('Early.'))


if __name__ == '__main__':
    unittest.main()
