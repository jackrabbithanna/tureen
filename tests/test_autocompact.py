"""Autocompact (step 15, WP-339): an agent's run compacted before a request that would nearly fill its model's context,
through a real engine with a scripted model (none is called): when it is made for contexts small and large, as a table
worked out by the functions the loop calls; how much must be added before it is made again; a run of two hundred turns, and
one carried on after an answer and after a restart; one that failed, or has too little to win, not tried at every turn; what
every request holds reaching the share alone, said once; a sub-agent by its own model's context; switched off, or the
context not known; and a chat's, made for the message about to be sent (`sessions/compact`'s `turn`)."""
import threading
import unittest
import uuid
from types import SimpleNamespace
from unittest.mock import patch

from src.agent import context as contexts
from src.agent import loop
from src.agent import subagents
from src.agent import summary as summaries
from src.cli.runner import note_text
from src.engine import events as ev
from src.engine import records as rec
from src.engine.errors import InvalidParamsError, UnsupportedOperationError
from src.run_words import marker_words, summary_words
from src.settings_registry import AUTOCOMPACT, CHAT_AUTOCOMPACT, NEAR_FULL, switched
from engine_kind import until
from test_agent_cost import CAPABLE, CostCase
from test_agent_subagents import SubagentCase, spawn, wait
from test_agent_summary import OUT, SAID, TOOLS, SummaryCase, long, reading, summary
from test_chat_run import answering, broken, call, done, piece, waiting
from test_compact_chat import CompactChatCase, SAID as CHAT_SAID, note, user


class Growing:
    """A run whose messages grow, one of `step` tokens at a time, against a context of `limit` tokens with the automatic
    reply cap and `fixed` tokens of system prompt and tools, judged as `AgentKind._early` judges it."""

    def __init__(self, limit, fixed):
        self.limit, self.fixed = limit, fixed
        self.output = contexts.output_cap(None, contexts.Window(limit), {}, True)
        self.step = max(24, limit // 400)
        self.rows, self.found = [], None

    def add(self):
        number = len(self.rows)
        text = 'x' * (4 * (self.step - contexts.estimate([{'role': 'user', 'content': ''}])))
        self.rows.append(dict(uid=f'm{number}', run_id='r', position=number, role='assistant' if number % 2 else 'user',
                              name=None, content=text, tool_calls=None, tool_call_id=None, artifacts=[]))

    def request(self):
        """(the request as it would be measured, the session's details)."""
        details = {'messages': self.rows, 'runs': {'r': rec.COMPLETED}, 'events': [],
                   'given': {row['uid']: index + 1 for index, row in enumerate(self.rows)}}
        messages = [item.message for item in summaries.sent(summaries.without(details, self.found), None)]
        if self.found is not None:
            messages.insert(0, summaries.note(self.found.text))
        return contexts.Fullness(self.fixed + contexts.estimate(messages), self.limit, self.output), details

    def next(self):
        """Messages added until a summary is made early: (the request it is made for, what it held after), or None where
        the request does not fit before that."""
        while True:
            self.add()
            size, details = self.request()
            if size.over:
                return None
            if not size.near or summaries.fixed_alone(size, self.fixed) or \
                    size.used < summaries.grown_to(size, summaries.left(self.found)):
                continue
            whole = summaries.Whole(size, self.fixed, self.output, summaries.early_limit(size))
            made, older, least = summaries.older_part(details, self.found, None, whole,
                                                      summaries.share_kept(summaries.AUTO, {}))
            if made is None or older < least:
                continue
            text = 'y' * (4 * (summaries.cap(self.output, whole.limit) - contexts.estimate([summaries.note('')])))
            shown = contexts.estimate([summaries.note(text)])
            figures = {'after': size.used - older + shown}
            self.found = summaries.Summary('r', 0, summaries.value(text, False, summaries.AUTO, made, figures, {}, {}))
            return size, figures['after']


class TableTests(unittest.TestCase):
    """Where it is made: the context, what every request holds; the percent of the context reached, what the request held
    then, after, and how much is added before it is made again, each within three hundredths of the context."""
    AT_THE_SHARE = ((8192, 2000, 80, 4508, 3446, 1832), (32768, 2000, 80, 18032, 9286, 8752),
                    (131072, 2000, 80, 72135, 32645, 39455), (131072, 10000, 80, 72140, 38648, 33475),
                    (400000, 2000, 80, 287400, 106118, 181200), (400000, 10000, 80, 287400, 112118, 175200),
                    (1000000, 2000, 80, 767500, 226143, 541500), (1000000, 10000, 80, 767500, 232143, 535500))

    def check(self, limit, fixed, percent, held, after, more):
        growing, near = Growing(limit, fixed), 3 * limit // 100
        size, came = growing.next()
        self.assertAlmostEqual(size.percent, percent, delta=2)
        self.assertAlmostEqual(size.used, held, delta=near)
        self.assertAlmostEqual(came, after, delta=near)
        again, _came = growing.next()
        self.assertAlmostEqual(again.used - came, more, delta=near)
        # Never sooner than the least an older part must hold.
        self.assertGreaterEqual(again.used - came, summaries.least_worth(size.output, summaries.early_limit(size)))

    def test_at_the_share_with_the_automatic_cap(self):
        for case in self.AT_THE_SHARE:
            with self.subTest(limit=case[0], fixed=case[1]):
                self.check(*case)

    def test_32768_tokens_with_10000_fixed_wait_past_the_share_for_enough_to_win(self):
        self.check(32768, 10000, 83, 19104, 15688, 7968)

    def test_8192_tokens_with_10000_fixed_hold_no_request_at_all(self):
        self.assertIsNone(Growing(8192, 10000).next())

    def test_what_every_request_holds_at_the_share_alone_is_never_compacted(self):
        self.assertIsNone(Growing(32768, 18100).next())
        size = contexts.Fullness(20000, 32768, 8192)
        self.assertEqual([summaries.fixed_alone(size, fixed) for fixed in (18000, 18100)], [False, True])

    def test_the_setting_as_a_run_reads_it(self):
        self.assertEqual([switched(values, key) for key in (AUTOCOMPACT, CHAT_AUTOCOMPACT)
                          for values in (None, {}, {key: 'yes'}, {key: True}, {key: False})],
                         [True, True, True, True, False, False, False, False, True, False])


class AutoCase(SummaryCase):
    def setUp(self):
        super().setUp()
        self.db.settings.clear(AUTOCOMPACT)

    def told(self, task_id):
        return [(event['value']['state'], event.get('subagentRunId')) for event in self.stored_of(task_id, ev.CUSTOM)
                if event['name'] == ev.COMPACT]

    def fixed(self):
        """What every request of these runs holds: the last one's system prompt and tools."""
        return contexts.estimate(self.calls[-1]['messages'][:1], self.calls[-1]['tools'])

    def between(self, sizes, fits):
        """A context whose share the request after the first `fits` of `sizes` is the first to reach."""
        return ((sizes[fits - 1] + sizes[fits]) // 2 + OUT) * 100 // 80

    def reasons(self, task_id):
        return [made['reason'] for made in self.summaries(task_id)]

    def requests(self, task_id):
        """The size of each of the run's requests: its tokens with the room kept for its reply."""
        return [end[loop.CONTEXT]['tokens'] + end[loop.CONTEXT]['output'] for end in self.ends(task_id)]


class RunTests(AutoCase):
    def test_it_is_made_before_the_request_that_would_reach_the_share_and_that_request_is_built_from_it(self):
        self.three()
        task = self.go(reading(1), reading(2), reading(3), summary(), [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        value, = self.summaries(task['id'])
        self.assertEqual(value['reason'], 'auto')
        self.assertLess(value['tokens']['after'], value['tokens']['before'])
        self.assertEqual(self.step_names(task['id']), ['turn 1', 'turn 2', 'turn 3', 'summary', 'turn 4'])
        self.assertNotIn(True, [end.get(loop.NEAR_FULL) for end in self.ends(task['id'])])  # nothing to warn of
        asked, sent = self.calls[self.first:][3:]
        self.assertEqual((asked['tools'], asked['messages'][0]['content']), (None, summaries.OUTLINE))
        self.assertEqual([message['content'] for message in sent['messages'][1:3]],
                         [summaries.note(SAID)['content'], 'Do it.'])
        self.assertNotIn(long(1), str(sent))
        self.assertEqual(self.told(task['id']), [])
        said = summary_words(value)
        self.assertIn('before the model’s context was full', said)
        self.assertWellFormed(task['id'])

    def test_switched_off_for_the_session_the_run_is_warned_and_one_that_does_not_fit_is_compacted(self):
        fourth = self.three()
        settings = {'overrides': {AUTOCOMPACT: False}}
        task = self.go(reading(1), reading(2), reading(3), [piece('Done.'), done()], session_settings=settings)
        self.assertEqual((self.summaries(task['id']), self.told(task['id'])), ([], []))
        self.assertEqual(self.calls[-1]['messages'], fourth)
        self.assertIs(self.ends(task['id'])[-1].get(loop.NEAR_FULL), True)
        self.kept(self.requests(task['id'])[-1] - 1)
        task = self.go(reading(1), reading(2), reading(3), summary(), [piece('Done.'), done()], session_settings=settings)
        self.assertEqual(self.reasons(task['id']), ['full'])

    def test_a_context_not_known_is_never_compacted_early(self):
        self.db.settings.set(NEAR_FULL, 50)
        task = self.go(reading(1), reading(2), reading(3), [piece('Done.'), done()])  # an Ollama host that names no size
        self.assertNotIn('limit', self.ends(task['id'])[-1][loop.CONTEXT])
        self.assertEqual(self.summaries(task['id']), [])

    def test_too_little_to_win_asks_no_model_says_nothing_and_is_not_measured_at_every_turn(self):
        system = 'Read what is asked for. ' * 700
        self.sizes([piece('Done.'), done()], system=system)
        limit = 2 * self.fixed()
        self.kept(limit)
        self.db.settings.set('agent.max_output_tokens', limit // 4)
        measured: list = []
        real = summaries.older_part
        with patch.object(summaries, 'older_part', lambda *args, **kwargs: (measured.append(1), real(*args, **kwargs))[1]):
            task = self.go(*[[piece('', calls=[call('kit_read', key=f'k{number}')]), done()] for number in range(12)],
                           [piece('Done.'), done()], system=system)
        self.assertEqual((self.summaries(task['id']), self.told(task['id'])), ([], []))
        near = [end for end in self.requests(task['id']) if end * 100 >= 80 * limit]
        self.assertGreaterEqual(len(near), 5)
        self.assertGreater(len(measured), 0)
        self.assertEqual(sum(end.get(loop.NEAR_FULL) is True for end in self.ends(task['id'])), 1)  # warned as before
        self.assertLessEqual(len(measured), len(near) // 2)

    def test_what_every_request_holds_at_the_share_alone_is_said_once_after_a_restart_too(self):
        self.sizes([piece('Done.'), done()])
        limit = (self.fixed() + OUT) * 100 // 81
        self.kept(limit + 400)
        self.db.settings.set(NEAR_FULL, (self.fixed() + OUT) * 100 // (limit + 400))
        task = self.go([piece('', calls=[call('kit_read', key='a')]), done()],
                       [piece('', calls=[call('kit_network', url='https://example.org')]), done()])
        self.assertEqual(self.told(task['id']), [('fixed', None)])
        event, = [event for event in self.stored_of(task['id'], ev.CUSTOM) if event['name'] == ev.COMPACT]
        self.assertIn('Autocompact does nothing here', event['value']['text'])
        self.assertIn('Autocompact does nothing here', note_text(event))
        self.restart()
        self.script.append(answering(piece('Done.'), done()))
        self.assertEqual(self.respond(task['id'], 'allow_once')['status']['state'], rec.COMPLETED)
        self.assertEqual((self.told(task['id']), self.summaries(task['id'])), ([('fixed', None)], []))

    def test_a_message_that_no_longer_fits_right_after_one_is_compacted_for_as_ever(self):
        self.three()
        entered, go = threading.Event(), threading.Event()

        def writes(kwargs):
            entered.set()
            go.wait(20)
            yield from answering(*summary())(kwargs)
        self.script += [answering(*reading(number)) for number in (1, 2, 3)] + [writes]
        self.script += [answering(*summary('Again.')), answering(piece('Done.'), done())]
        task = self.sent(loop.send_params('Do it.', rec.target('a41d', 'small'), tools=TOOLS))
        self.assertTrue(entered.wait(20))
        self.steer(task['id'], 'word ' * 700)
        go.set()
        task = self.reach(task['id'], *rec.TERMINAL)
        self.assertEqual((task['status']['state'], self.reasons(task['id'])[0]), (rec.COMPLETED, 'auto'))
        self.assertNotIn('still does not fit', str(self.closing(task['id'])))


class FailedTests(AutoCase):
    """One that could not be made: said, the request sent as it is, and not tried again before enough was added."""

    def failing(self, *after):
        self.three()
        self.script += [answering(*reading(number)) for number in (1, 2, 3)] + [broken(), broken()]
        self.script += [item if callable(item) else answering(*item) for item in after]
        return self.reach(self.sent(loop.send_params('Do it.', rec.target('a41d', 'small'), tools=TOOLS))['id'],
                          *rec.TERMINAL, *rec.WAITING)

    def test_the_run_goes_on_and_the_next_request_does_not_try_again(self):
        task = self.failing([piece('', calls=[call('kit_read', key='z')]), done()], [piece('Done.'), done()])
        self.assertEqual((task['status']['state'], self.told(task['id'])), (rec.COMPLETED, [('failed', None)]))
        self.assertEqual(len(self.calls) - self.first, 7)  # three turns, two tries, two turns
        self.assertEqual(sum(end.get(loop.NEAR_FULL) is True for end in self.ends(task['id'])), 1)
        self.assertEqual(self.summaries(task['id']), [])

    def test_right_after_one_asked_for_that_failed_none_is_tried_before_a_request_was_sent(self):
        self.three()
        session, given = str(uuid.uuid4()), []

        def asks(kwargs):
            given.append(self.engine.compact_session({'contextId': session})['state'])
            yield from answering(*reading(3))(kwargs)
        self.script += [answering(*reading(1)), answering(*reading(2)), asks, broken(), broken(),
                        answering(piece('Done.'), done())]
        sent = self.sent(loop.send_params('Do it.', rec.target('a41d', 'small'), tools=TOOLS, context_id=session))
        task = self.reach(sent['id'], *rec.TERMINAL)
        self.assertEqual((given, task['status']['state']), (['waits'], rec.COMPLETED))
        # The request that reaches the share is the next one sent, with no try of Autocompact's own before it.
        self.assertEqual(self.told(task['id']), [('failed', None)])
        self.assertEqual(self.step_names(task['id']), ['turn 1', 'turn 2', 'turn 3', summaries.STEP, 'turn 4'])
        self.assertIs(self.ends(task['id'])[-1].get(loop.NEAR_FULL), True)
        self.assertEqual((self.summaries(task['id']), len(self.calls) - self.first), ([], 6))

    def test_nor_after_a_restart_until_enough_was_added(self):
        task = self.failing([piece('', calls=[call('kit_network', url='https://example.org')]), done()])
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
        self.restart()
        self.kept(200_000)
        self.db.settings.set(NEAR_FULL, 50)
        self.kept(self.requests(task['id'])[-1] * 100 // 81)
        self.script += [answering(piece('', calls=[call('kit_read', key='y')]), done()),
                        answering(piece(long(9, 900), calls=[call('kit_read', key='x')]), done()),
                        answering(*summary()), answering(piece('Done.'), done())]
        task = self.respond(task['id'], 'allow_once')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        names = self.step_names(task['id'])
        # The answered turn goes on in a step of its own, and two requests past the share are sent before one is made.
        self.assertEqual(names, ['turn 1', 'turn 2', 'turn 3', 'summary', 'turn 4', 'turn 4', 'turn 5', 'turn 6',
                                 'summary', 'turn 7'])
        self.assertEqual(self.told(task['id']), [('failed', None)])
        self.assertEqual(self.reasons(task['id']), ['auto'])


class SinceTests(unittest.TestCase):
    """What the log says of the compact before, as a stretch carried on right after it reads it."""

    def since(self, *events, found=None):
        context = SimpleNamespace(history=lambda: list(enumerate(events)))
        return loop._since_compact(context, found)

    def test_after_one_that_failed_none_is_tried_before_a_request_was_sent_and_then_it_counts_from_that_one(self):
        failed = summaries.not_made(ev.COMPACT_FAILED, 'Why.', auto=True)
        end = ev.text_message_end('m', metadata={ev.TUREEN: {loop.CONTEXT: {'tokens': 900}}})
        fixed = summaries.not_made(ev.COMPACT_FIXED, auto=True, percent=80)
        self.assertEqual(self.since(), (False, None))
        self.assertEqual(self.since(end, fixed), (False, None))
        self.assertEqual(self.since(end, failed), (True, None))
        self.assertEqual(self.since(failed, end, dict(end, messageId='n')), (False, 900))
        found = summaries.Summary('r', 0, {'tokens': {'after': 700}})
        made = ev.custom(ev.SUMMARY, found.value)
        self.assertEqual(self.since(failed, end, made, end, found=found), (False, 700))


class LongRunTests(AutoCase):
    """Two hundred turns on a context a few of them fill."""
    TURNS, LIMIT = 200, 9000

    def setUp(self):
        super().setUp()
        self.db.settings.set('limits.max_turns', 400)
        self.db.settings.set('limits.max_tool_calls', 400)
        self.kept(self.LIMIT)
        self.turn, self.pause = 0, None

    def model(self, kwargs):
        if kwargs['messages'][0]['content'] == summaries.OUTLINE:
            yield from answering(*summary())(kwargs)
            return
        self.turn += 1
        if self.turn == self.pause:
            yield from answering(piece('', calls=[call('kit_network', url='https://example.org')]), done())(kwargs)
        elif self.turn >= self.TURNS:
            yield from answering(piece('Done.'), done())(kwargs)
        else:
            yield from answering(*reading(self.turn))(kwargs)

    def reach(self, task_id, *states, seconds=240):
        return until(lambda: self.state(task_id) in states and self.task(task_id), seconds)

    def played(self, turns=200, pause=None):
        self.TURNS, self.pause = turns, pause
        self.script += [self.model] * (2 * turns)
        task = self.sent(loop.send_params('Do it.', rec.target('a41d', 'small'), tools=TOOLS))
        return self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)

    def check(self, task):
        """No request reached the context, and between two compacts the request grew by the least worth it."""
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        made = self.summaries(task['id'])
        self.assertEqual({value['reason'] for value in made}, {'auto'})
        self.assertLess(max(self.requests(task['id'])), self.LIMIT)
        for one, two in zip(made, made[1:]):
            now = two['tokens']['before'] + OUT
            self.assertGreaterEqual(two['tokens']['before'] - one['tokens']['after'],
                                    summaries.least_worth(OUT, min(now, self.LIMIT)))
            self.assertGreaterEqual(100 * now, 80 * self.LIMIT)  # nor before the share was reached again
        names = self.step_names(task['id'])
        self.assertNotIn((summaries.STEP, summaries.STEP), list(zip(names, names[1:])))
        self.assertEqual(self.told(task['id']), [])
        return made

    def test_two_hundred_turns_are_compacted_no_oftener_than_the_table_says(self):
        task = self.played()
        made = self.check(task)
        self.assertEqual(len([name for name in self.step_names(task['id']) if name != summaries.STEP]), self.TURNS)
        # What a compact leaves, up to the share again, over what a turn adds.
        room = 80 * self.LIMIT // 100 - OUT - max(value['tokens']['after'] for value in made)
        turn = contexts.estimate([{'role': 'assistant', 'content': long(1)}])
        self.assertGreater(len(made), 5)
        self.assertLessEqual(len(made), self.TURNS / (room // (turn + 200)))

    def test_carried_on_after_an_answer_and_after_a_restart_it_goes_by_the_same(self):
        for restart in (False, True):
            with self.subTest(restart=restart):
                self.turn = 0
                self.script.clear()
                task = self.played(40, pause=21)
                self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
                if restart:
                    self.restart()
                self.script += [self.model] * 80
                self.respond(task['id'], 'allow_once')
                self.check(self.reach(task['id'], *rec.TERMINAL))


class ChildTests(SubagentCase, CostCase):
    def test_a_sub_agent_on_a_smaller_model_is_compacted_by_its_own_context(self):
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
        self.assertEqual({(event['value']['reason'], event['subagentRunId']) for event in made}, {('auto', child)})

    def answer(self, host=None, **kwargs):
        if kwargs['messages'][0]['content'] == summaries.OUTLINE:  # a summary's request, whichever agent's
            return answering(*summary())(kwargs)
        return super().answer(host, **kwargs)


class ChatTests(CompactChatCase):
    """A chat's, made for the message its window is about to send."""

    def setUp(self):
        super().setUp()
        self.db.settings.set(CHAT_AUTOCOMPACT, True)

    def turn(self, model='one', host='a41d', limit=2700, **more):
        return {'target': {'hostId': host, 'model': model}, 'tokens': 20, 'fixed': 10, 'output': 0, 'limit': limit, **more}

    def test_it_is_made_where_the_message_reaches_the_share_and_the_message_is_sent_after_it(self):
        session, _tasks = self.talk()
        asked = len(self.calls)
        self.assertEqual(self.ask(session, turn=self.turn(limit=100_000))['state'], 'nothing')  # below the share
        self.assertEqual(self.ask(session, turn=self.turn(), dryRun=True)['state'], 'ready')
        self.assertEqual(len(self.calls), asked)
        task = self.compact(session, turn=self.turn(contextSize=2700, keepAlive='5m'))
        record = self.record(task)
        self.assertEqual(record['reason'], 'auto')
        self.assertIn('before the model’s context was full', marker_words(record))
        wrote = self.calls[-1]
        self.assertEqual((wrote['model'], wrote['options']['num_ctx'], wrote['keep_alive']), ('one', 2700, '5m'))
        self.assertEqual(self.next(session)[1][0], user(note(CHAT_SAID)))
        # The next message does not make another: too little was added.
        self.assertEqual(self.ask(session, turn=self.turn(limit=record['tokens']['after']))['state'], 'nothing')

    def test_the_model_of_the_message_writes_it_and_not_the_last_turn_s(self):
        session, _tasks = self.talk()
        self.compact(session, turn=self.turn('two'))
        self.assertEqual(self.calls[-1]['model'], 'two')

    def test_switched_off_here_or_for_the_session_nothing_is_made(self):
        session, _tasks = self.talk()
        self.engine.update_session({'contextId': session, 'settingsChange': {'overrides': {CHAT_AUTOCOMPACT: False}}})
        self.assertEqual(self.ask(session, turn=self.turn())['state'], 'nothing')
        self.db.settings.clear(CHAT_AUTOCOMPACT)
        self.engine.update_session({'contextId': session, 'settingsChange': {'overrides': {CHAT_AUTOCOMPACT: True}}})
        self.assertEqual(self.ask(session, turn=self.turn(), dryRun=True)['state'], 'ready')

    def test_one_that_failed_or_was_stopped_is_not_tried_again_before_enough_was_added(self):
        for stopped in (False, True):
            with self.subTest(stopped=stopped):
                session, _tasks = self.talk()
                entered = threading.Event()
                self.script += [waiting(entered)] if stopped else [broken(), broken()]
                task_id = self.ask(session, turn=self.turn(limit=5000))['taskId']
                if stopped:
                    self.assertTrue(entered.wait(20))
                    self.engine.cancel_task({'id': task_id})
                self.reach(task_id, *rec.TERMINAL)
                self.assertEqual(self.ask(session, turn=self.turn(limit=5000))['state'], 'nothing')  # none sent since
                self.say(5, session)
                self.restart()
                self.assertEqual(self.ask(session, turn=self.turn(limit=5000))['state'], 'nothing')  # too little since
                for number in (6, 7, 8):
                    self.say(number, session)
                self.assertEqual(self.ask(session, turn=self.turn(limit=5000), dryRun=True)['state'], 'ready')

    def test_what_is_refused(self):
        session, _tasks = self.talk(2)
        agent = self.engine.send(loop.send_params('Do it.', rec.target('a41d', 'one')))
        self.reach(agent['id'], *rec.TERMINAL)
        wrong = [dict(self.turn(), **{key: value}) for key, value in (
            ('tokens', -1), ('tokens', 1.5), ('tokens', rec.TOKENS_MOST + 1), ('fixed', -1), ('output', '1'), ('limit', 0),
            ('contextSize', 0), ('keepAlive', ''), ('more', 1), ('target', {'hostId': 'a41d'}))]
        for given in (*({'turn': turn} for turn in wrong), {'turn': self.turn(), 'keepWords': 'x'},
                      {'turn': self.turn(), 'target': rec.target('a41d', 'one')}):
            with self.subTest(given=given), self.assertRaises(InvalidParamsError):
                self.ask(session, **given)
        with self.assertRaises(InvalidParamsError):
            self.ask(agent['contextId'], turn=self.turn())
        self.db.settings.set_allowed_models('tab', [('a41d', 'two')])
        with self.assertRaises(UnsupportedOperationError):
            self.ask(session, turn=self.turn(limit=1300))


if __name__ == '__main__':
    unittest.main()
