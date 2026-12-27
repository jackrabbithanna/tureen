"""A compact rebuilt from the full history (step 15, WP-343, `sessions/compact`'s `rebuild`), through a real engine with a
scripted model (none is called): what a first summary lost put to the model again, in one request or in as many as were
said before, each with the summary of the parts before it; a rebuild stopped, failed or over the cost budget in the middle,
which leaves the earlier summary in use; another model than the session's own as the writer; an undo; what is refused; and
the words of it. The parts themselves, as a pure function."""
import json
import math
import threading
import unittest

from src.agent import context as contexts
from src.agent import summary as summaries
from src.engine import events as ev
from src.engine import records as rec
from src.engine.artifacts import read_whole
from src.engine.errors import InvalidParamsError, UnsupportedOperationError
from src.engine.reader import SessionReader
from src.cli.history import Shown
from src.run_words import marker_words, summary_words
from src.settings_registry import CHAT_AUTOCOMPACT
from test_agent_cost import BUDGET
from test_agent_summary import SAID, noted, reading, summary
from test_chat_run import answering, broken, done, piece, waiting
from test_compact_chat import CompactChatCase, answered, note, question, user
from test_compact_now import NowCase
from test_compact_writer import CONTEXT, NAMED, WRITER, Other

FACT = 'The door is blue, k-4711.'
NONE = 'There is no earlier summary to rebuild from.'


def sent(role, text, run='r', calls=0, note=False):
    message = {'role': role, 'content': text}
    if calls:
        message['tool_calls'] = [{'function': {'name': 'kit_read', 'arguments': {}}}] * calls
    if note:
        message[summaries.NOTE] = True
    return summaries.Sent(message, run, role, 1)


class PassesTests(unittest.TestCase):
    WAY = summaries.Way('Outline.', 'Asked:', 25, 'asked')

    def whole(self, turns=False, limit=1000):
        return summaries.Whole(contexts.Fullness(5000, limit, 100, 5000), 0, 100, limit, turns=turns)

    def parts(self, older, limit=1000, turns=False, earlier='x' * 40):
        """Where each part ends, as the requests are made with each part's summary `earlier`."""
        passes, ends, start = summaries.Passes(older, self.whole(turns), self.WAY), [], 0
        while start < len(older):
            start = passes.end(start, limit, None, summaries.Summary('', 0, {'text': earlier}) if start else None)
            ends.append(start)
        return passes, ends

    def test_a_part_ends_where_a_message_does_never_between_a_call_and_its_result(self):
        older = [sent('user', 'Do it.')]
        for _each in range(8):
            older += [sent('assistant', 'a' * 600, calls=2), sent('tool', 'b' * 300), sent('tool', 'c' * 300),
                      sent('user', 'Tureen says.', note=True)]
        passes, ends = self.parts(older)
        self.assertGreater(len(ends), 2)
        for end in ends[:-1]:
            self.assertEqual(older[end].role, 'assistant')
        self.assertEqual((passes.count(1000), ends[-1]), (len(ends), len(older)))

    def test_a_chat_s_ends_between_turns(self):
        older = [item for turn in range(6) for item in (
            sent('user', 'q' * 500, str(turn)), sent('assistant', 'a' * 500, str(turn)))]
        passes, ends = self.parts(older, turns=True)
        self.assertGreater(len(ends), 2)
        self.assertTrue(all(end % 2 == 0 for end in ends))
        self.assertEqual(passes.count(1000), len(ends))

    def test_every_part_fits_whole_and_one_too_large_alone_is_a_part(self):
        older = [sent('assistant', 'a' * size) for size in (400, 900, 9000, 300, 1200, 700, 1000, 800)]
        passes, ends = self.parts(older)
        start, earlier = 0, None
        for end in ends:
            messages, fitted = summaries.request(earlier, older[start:end], 900, 1.0, 'Outline.', 'Asked:')
            self.assertEqual(bool(fitted), older[start:end] == [older[2]], (start, end))
            self.assertLessEqual(math.ceil(contexts.estimate(messages)), 900)
            start, earlier = end, summaries.Summary('', 0, {'text': 'x' * 40})
        self.assertIn(older[2:3], [older[a:b] for a, b in zip([0, *ends], ends)])

    def test_only_a_summary_longer_than_its_cap_makes_them_more(self):
        older = [sent('assistant', 'a' * 700) for _each in range(20)]
        passes, short = self.parts(older, earlier='')
        self.assertEqual(passes.count(1000), len(short))
        self.assertGreater(len(self.parts(older, earlier='x' * 1500)[1]), len(short))

    def test_a_model_that_writes_less_leaves_more_room(self):
        older = [sent('assistant', 'a' * 300) for _each in range(40)]
        passes = summaries.Passes(older, self.whole(), self.WAY)
        self.assertLess(passes.count(1000, 10), passes.count(1000))


class Rebuilding:
    """What the cases of an agent's session and of a chat share."""

    def values(self, session):
        """The records of the session's summaries, in order."""
        return [event['event']['value'] for run in reversed(self.db.runs.list_runs(session)[0])
                for event in self.db.runs.read_events(run['id']) if event['event'].get('name') == ev.SUMMARY]

    def rebuilt(self, session, *scripted, state=rec.COMPLETED, **given):
        """(the compact's task, the requests it made)."""
        begin = len(self.calls)
        self.script += [item if callable(item) else answering(*item) for item in scripted]
        made = self.ask(session, rebuild=True, **given)
        self.assertEqual(made['state'], 'started')
        task = self.reach(made['taskId'], *rec.TERMINAL)
        self.assertEqual(task['status']['state'], state)
        return task, self.calls[begin:]

    def left(self, session, task, first):
        """The rebuild `task` wrote no summary, and the one of before, `first`, is what the next request is sent."""
        self.assertEqual([value['text'] for value in self.values(session)], [first])
        self.assertEqual([event['name'] for event in self.stored_of(task['id'], ev.CUSTOM)], [])
        self.assertIn(first, self.next(session)[1][0]['content'])

    def exported(self, session, form='markdown'):
        made = self.engine.export_session({'contextId': session, 'format': form})['artifactId']
        return read_whole(self.engine, made)[0].decode()

    def history(self, session):
        runs = self.engine.read_session({'contextId': session})['runs']
        trees = [(run, reader.tree()) for run, reader in zip(runs, SessionReader.fold(runs))]
        return '\n'.join(Shown(self.engine.get_session({'contextId': session}), str).lines(trees))


class AgentCase(Rebuilding, NowCase):
    LOST = 'Goal: read them all.'

    def lost(self, turns=3, limit=None):
        """A session whose first turn's fact its one summary leaves out; with `limit`, its model then has a context of so
        many tokens, as its last request says."""
        task = self.go(*[reading(number) for number in range(1, turns + 1)], [piece('Done.'), done()], prompt=FACT)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        session = task['contextId']
        self.compact(session, summary(self.LOST))
        if limit is not None:
            self.kept(limit)
            self.next(session)
        return session


class OnceTests(AgentCase):
    def test_what_the_first_summary_lost_is_put_to_the_model_again_in_one_request(self):
        session = self.lost()
        plain = self.ask(session, dryRun=True)
        self.assertEqual((plain['state'], plain['earlier'], 'requests' in plain), ('nothing', True, False))
        look = self.ask(session, dryRun=True, rebuild=True)
        self.assertEqual((look['state'], look['requests'], look['figures']['tokens']),
                         ('ready', 1, plain['figures']['tokens']))
        task, (asked,) = self.rebuilt(session, summary(), words='The keys.')
        system, older = asked['messages']
        self.assertEqual(system['content'], summaries.OUTLINE + '\n\n' + summaries.KEEP.format('The keys.'))
        self.assertIn(FACT, older['content'])
        self.assertNotIn(self.LOST, older['content'])
        self.assertNotIn('Earlier summary', older['content'])
        value = self.summary_of(task)
        self.assertEqual((value['text'], value['reason'], value['rebuilt'], value['tokens']['before']),
                         (SAID, 'asked', 1, look['figures']['tokens']))
        next_, said = self.next(session)
        self.assertEqual(said[0], noted())
        self.assertNotIn(self.LOST, json.dumps(said))
        self.assertLessEqual(abs(self.ends(next_['id'])[0]['context']['estimate'] - value['tokens']['after']), 25)

    def test_a_compact_without_it_reads_the_earlier_summary_as_ever(self):
        session = self.lost()
        for number in (4, 5):
            self.go(reading(number), [piece('Done.'), done()], prompt='More.', context_id=session)
        task = self.compact(session, summary())
        self.assertIn('Earlier summary (written by a model, not by the user):\n' + self.LOST,
                      self.calls[-1]['messages'][1]['content'])
        self.assertNotIn('rebuilt', self.summary_of(task))

    def test_what_is_refused(self):
        session = self.begun()
        self.assertNotIn('earlier', self.ask(session, dryRun=True))
        for given in ({}, {'dryRun': True}):
            with self.assertRaisesRegex(UnsupportedOperationError, NONE):
                self.ask(session, rebuild=True, **given)
        self.assertEqual(len(self.runs(session)), 1)
        self.compact(session, summary())
        said = []

        def ask():
            for given in ({}, {'dryRun': True}):
                with self.assertRaises(UnsupportedOperationError) as raised:
                    self.ask(session, rebuild=True, **given)
                said.append(str(raised.exception))
            return self.ask(session, dryRun=True)
        task, look, _begin = self.during(session, [piece('Done.'), done()], ask=ask)
        self.assertEqual(said, ['A run of this session is under way. Wait for it or stop it, then rebuild from the full '
                                'history.'] * 2)
        self.assertEqual((look['state'], 'earlier' in look, self.told(task['id'])), ('waits', False, []))

    def test_undone_the_earlier_summary_is_in_use_again(self):
        session = self.lost()
        before = self.db.runs.context_details(session)
        task, _asked = self.rebuilt(session, summary())
        self.engine.undo_compact({'contextId': session, 'taskId': task['id']})
        self.assertEqual(self.db.runs.context_details(session), before)
        self.assertEqual(self.next(session)[1][0], noted(self.LOST))

    def test_the_words(self):
        value = {'reason': 'asked', 'tokens': {'summarised': 900, 'summary': 80, 'before': 1000, 'after': 180}}
        for words in (summary_words, marker_words):
            with self.subTest(words=words.__name__):
                own = words(value)
                self.assertEqual(words(dict(value, rebuilt=1)),
                                 own + '\nIt was rebuilt from the full history, in 1 request to the model.')
                self.assertEqual(words(dict(value, rebuilt=5, writer=WRITER)), own + (
                    '\nIt was rebuilt from the full history, in 5 requests to the model.'
                    '\nThe summary was written by tiny on Cheap.'))


class PassesOfASessionTests(AgentCase):
    LIMIT = 3400

    def long(self):
        session = self.lost(30, self.LIMIT)
        return session, self.ask(session, dryRun=True, rebuild=True)['requests']

    def priced(self, count, cost=0.002):
        return [summary(f'Part {number}.', last=dict(done(1000, 50), cost=cost)) for number in range(1, count + 1)]

    def test_a_history_of_five_contexts_takes_the_requests_that_were_said(self):
        session, count = self.long()
        held = contexts.estimate([item.message for item in summaries.sent(self.db.runs.context_details(session), None)])
        self.assertGreater(held, 5 * self.LIMIT)
        self.assertGreater(count, 5)
        task, asked = self.rebuilt(session, *self.priced(count), words='The keys.')
        self.assertEqual(len(asked), count)
        outline = summaries.OUTLINE + '\n\n' + summaries.KEEP.format('The keys.')
        for number, call in enumerate(asked):
            system, older = call['messages']
            self.assertEqual(system['content'], outline)
            self.assertLessEqual(contexts.estimate(call['messages']) + call['options']['num_predict'], self.LIMIT)
            self.assertNotIn(self.LOST, older['content'])
            self.assertNotIn('left out', older['content'])
            first = older['content'].removeprefix(summaries.ASK + '\n\n')
            if number:
                earlier = f'{summaries.EARLIER}Part {number}.\n\n'
                self.assertTrue(first.startswith(earlier + 'Assistant: '), first[:200])
                self.assertNotIn(f'Part {number - 1}.', first)
            else:
                self.assertTrue(first.startswith('User: ' + FACT))
            self.assertEqual(first.count('Assistant called kit_read'), first.count('Result of kit_read'))
        # Every message of the older part is in one request, once.
        whole = '\n'.join(call['messages'][1]['content'] for call in asked)
        value = self.summary_of(task)
        self.assertEqual((value['text'], value['rebuilt'], 'fitted' in value), (f'Part {count}.', count, False))
        self.assertEqual(whole.count('Result of kit_read'), whole.count('Assistant called kit_read'))
        self.assertGreater(whole.count('Result of kit_read'), 25)
        # What all of them used is the summary's and the run's.
        self.assertAlmostEqual(value['cost']['amount'], count * 0.002)
        self.assertEqual(value['usage'], [ev.token_usage('ollama', 'small', 1000 * count, 50 * count)])
        self.assertAlmostEqual(self.ours(self.closing(task['id']))['cost']['amount'], count * 0.002)
        self.assertEqual(self.next(session)[1][0], noted(f'Part {count}.'))
        said = f'rebuilt from the full history, in {count} requests to the model.'
        self.assertIn('It was ' + said, self.history(session))
        self.assertIn('R' + said[1:], self.exported(session))
        self.assertEqual(json.loads(self.exported(session, 'json'))['conversation']['messages'][-3]['summary']['rebuilt'],
                         count)

    def test_stopped_at_the_second_request(self):
        session, _count = self.long()
        entered = threading.Event()
        self.script += [answering(*summary('Part 1.')), waiting(entered, [piece('Part')])]
        task_id = self.ask(session, rebuild=True)['taskId']
        self.assertTrue(entered.wait(10))
        self.engine.cancel_task({'id': task_id})
        task = self.reach(task_id, *rec.TERMINAL)
        self.assertEqual(task['status']['state'], rec.CANCELED)
        self.left(session, task, self.LOST)

    def test_failed_at_the_second_request(self):
        session, _count = self.long()
        task, asked = self.rebuilt(session, *self.priced(1), broken(message='Off.'), broken(message='Off.'),
                                   state=rec.FAILED)
        self.assertEqual(len(asked), 3)
        self.assertIn('Off.', task['status']['message']['parts'][0]['text'])
        self.assertAlmostEqual(self.ours(self.closing(task['id']))['cost']['amount'], 0.002)
        self.left(session, task, self.LOST)

    def test_the_cost_budget_is_held_before_each_request_but_the_first(self):
        session, _count = self.long()
        self.db.settings.set(BUDGET, 0.003)
        task, asked = self.rebuilt(session, *self.priced(2), state=rec.FAILED)
        self.assertEqual(len(asked), 2)
        self.assertEqual(task['status']['message']['parts'][0]['text'],
                         'The compact has spent $0.004, more than the cost budget of $0.003, so it was ended. The earlier '
                         'summary stays in use.')
        self.assertAlmostEqual(self.ours(self.closing(task['id']))['cost']['amount'], 0.004)
        self.left(session, task, self.LOST)

    def test_no_cost_reported_counts_nothing(self):
        session, count = self.long()
        self.db.settings.set(BUDGET, 0)
        _task, asked = self.rebuilt(session, *[summary('Part.')] * count)
        self.assertEqual(len(asked), count)


class WriterTests(Other, AgentCase):
    def lost(self, *args):
        self.name(None)
        session = super().lost(*args)
        self.name(NAMED)
        return session

    def test_the_model_the_setting_names_writes_the_parts_by_its_own_context(self):
        session = self.lost(8)
        look = self.ask(session, dryRun=True, rebuild=True)
        count = look['requests']
        self.assertEqual(look['writer'], WRITER)
        self.assertGreater(count, 3)
        task, asked = self.rebuilt(session, *[summary('Part.')] * count)
        self.assertEqual([call['model'] for call in asked], ['tiny'] * count)
        for call in asked:
            self.assertLessEqual(contexts.estimate(call['messages']) + call['options']['num_predict'], CONTEXT)
        value = self.summary_of(task)
        self.assertEqual((value['writer'], value['rebuilt'], 'insteadOf' in value), (WRITER, count, False))

    def test_from_the_part_it_fails_at_the_session_s_own_goes_on(self):
        session = self.lost(8)
        off = broken(message='It is off.')
        task, asked = self.rebuilt(session, summary('Part 1.'), off, off, summary())
        self.assertEqual([call['model'] for call in asked], ['tiny'] * 3 + ['small'])
        last = asked[-1]['messages'][1]['content']
        self.assertIn(summaries.EARLIER + 'Part 1.', last)
        self.assertNotIn(FACT, last)
        value = self.summary_of(task)
        self.assertEqual((value['insteadOf'], value['rebuilt'], 'writer' in value),
                         (dict(WRITER, error='It is off.'), 2, False))

    def test_where_it_cannot_be_asked_the_number_is_the_session_s_own_s(self):
        session = self.lost(8)
        self.cheap = {}
        self.assertEqual(self.ask(session, dryRun=True, rebuild=True)['requests'], 1)
        task, asked = self.rebuilt(session, summary())
        self.assertEqual([call['model'] for call in asked], ['small'])
        self.assertEqual(self.summary_of(task)['rebuilt'], 1)


class ChatTests(Rebuilding, CompactChatCase):
    LOST = 'What the user wants: answers.'

    def lost(self, count=4, settings=None):
        session, _tasks = self.talk(count, settings=settings)
        self.compact(session, self.LOST)
        return session

    def test_its_turns_are_read_again_and_no_summary(self):
        session = self.lost()
        look = self.ask(session, dryRun=True)
        self.assertEqual((look['earlier'], self.ask(session, dryRun=True, rebuild=True)['requests']), (True, 1))
        task, (asked,) = self.rebuilt(session, [piece('All four.'), done()])
        older = asked['messages'][1]['content']
        self.assertTrue(older.startswith(f'{summaries.CHAT_ASK}\n\nUser: {question(1)}'))
        self.assertNotIn(self.LOST, older)
        self.assertEqual(self.record(task)['rebuilt'], 1)
        _task, said = self.next(session)
        self.assertEqual(said[:2], [user(note('All four.')), user(question(4))])

    def test_a_part_ends_between_turns(self):
        session = self.lost(8, self.settings(options={'num_ctx': 32768}))
        self.say(9, session, self.settings(options={'num_ctx': 3000}))
        count = self.ask(session, dryRun=True, rebuild=True)['requests']
        self.assertGreater(count, 2)
        _task, asked = self.rebuilt(session, *[[piece('Part.'), done()]] * count)
        self.assertEqual(len(asked), count)
        for call in asked:
            older = call['messages'][1]['content']
            self.assertEqual(older.count('User: Question'), older.count('Assistant: Answer'))
            self.assertEqual((call['messages'][0]['content'], call['options']['num_ctx']), (summaries.CHAT_OUTLINE, 3000))
        self.assertIn(answered(1), asked[0]['messages'][1]['content'])

    def test_for_a_context_not_known_stands_the_most_the_chat_s_requests_held(self):
        session = self.lost()
        for number in (5, 6, 7):
            self.say(number, session)
        self.compact(session, self.LOST)
        look = self.ask(session, dryRun=True, rebuild=True)
        self.assertNotIn('limit', look['figures'])
        most = max(value['tokens']['before'] for value in self.values(session))
        self.assertGreater(most, look['figures']['tokens'])
        _task, asked = self.rebuilt(session, *[[piece('Part.'), done()]] * look['requests'])
        self.assertEqual(len(asked), look['requests'])
        self.assertGreater(len(asked), 1)
        for call in asked:
            self.assertLessEqual(contexts.estimate(call['messages']), most)

    def test_refused_beside_a_turn(self):
        session = self.lost()
        self.db.settings.set(CHAT_AUTOCOMPACT, True)
        turn = {'target': {'hostId': 'a41d', 'model': 'one'}, 'tokens': 20, 'fixed': 10, 'output': 0, 'limit': 2700}
        with self.assertRaisesRegex(InvalidParamsError, 'rebuild: not given with a turn'):
            self.ask(session, turn=turn, rebuild=True)


if __name__ == '__main__':
    unittest.main()
