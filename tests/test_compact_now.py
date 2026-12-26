"""Compact as a person asks for it (step 15, WP-337): `sessions/compact` between an agent's session's runs and while one
works, through a real engine with a scripted model (none is called): the next request built from the summary, the words
in the summary's request, too little to win, what is refused, a look that does nothing; an asking taken before the run's
next request, replaced, left undone by the run's end, its stop, its pause and its question, and failed; the context it is
worked out for, as numbers; the plan document cleared after a summary kept it; what a compact cost; what the command, an
export and a rebuild make of it."""
import json
import os
import shutil
import tempfile
import threading
import unittest
import uuid
from types import SimpleNamespace
from unittest.mock import patch

import engine_modes
import frozen_derive
from src.agent import context as contexts
from src.agent import loop
from src.agent import plan as plans
from src.agent import subagents
from src.agent import summary as summaries
from src.cli.history import Shown
from src.cli.runner import note_text
from src.engine import events as ev
from src.engine import records as rec
from src.engine.artifacts import read_whole
from src.engine.calls import EngineService
from src.engine.client import EngineClient
from src.engine.connection import Connection, hello
from src.engine.errors import InvalidParamsError, SessionNotFoundError, UnsupportedOperationError
from src.engine.reader import SessionReader
from src.engine.server import Server
from src.run_derived import derive_run
from src.run_words import is_compact, spending
from src.settings_registry import SUMMARY_KEPT
from test_agent_cost import PRICES
from test_agent_subagents import SubagentCase, spawn, wait
from test_agent_summary import SAID, TOO_LONG, TOOLS, long, noted, reading, summary
from test_chat_run import answering, broken, call, done, piece, waiting
from test_compact_run import CompactCase, SMALL
from test_plan_document import writing
from test_recipe_run import RecipeCase, prompted
from test_socket import Checker

SHARE = summaries.ASKED_SHARE


class NowCase(CompactCase):
    def ask(self, session, words=None, **given):
        if words is not None:
            given['keepWords'] = words
        return self.engine.compact_session({'contextId': session, **given})

    def told(self, task_id):
        """What the run's log says of compacts that wrote no summary: (state, words) each."""
        return [(event['value']['state'], event['value']['text']) for event in self.stored_of(task_id, ev.CUSTOM)
                if event['name'] == ev.COMPACT]

    def begun(self):
        """A session with a finished run of three readings, for a run of now to compact."""
        return self.worked()['contextId']

    def during(self, session, *replies, ask=None, prompt='Again.', **fields):
        """A run of the session whose first reply is said once `ask` (of the engine, from the reply's own thread) was
        answered; (its task once it ended or waits, what `ask` gave, the number of the run's first call)."""
        given: list = []
        first, *rest = replies

        def chat(kwargs):
            given.append(ask())
            yield from first
        self.script += [chat, *(item if callable(item) else answering(*item) for item in rest)]
        begin = len(self.calls)
        task = self.sent(loop.send_params(prompt, SMALL, tools=fields.pop('tools', TOOLS), context_id=session, **fields))
        return self.reach(task['id'], *rec.TERMINAL, *rec.WAITING), given[0], begin

    def readers(self, session):
        return SessionReader.fold(self.engine.read_session({'contextId': session})['runs'])


class BetweenTests(NowCase):
    def test_a_finished_session_is_compacted_and_its_next_request_is_shorter_by_what_was_said(self):
        session = self.begun()
        look = self.ask(session, dryRun=True)
        self.assertEqual(look['state'], 'ready')
        self.assertEqual((len(self.runs(session)), len(self.calls)), (1, 4))  # nothing started, no model asked
        self.script.append(answering(*summary()))
        made = self.ask(session, '  The door is blue.  ')
        self.assertEqual(made['state'], 'started')
        task = self.reach(made['taskId'], *rec.TERMINAL)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        asked = self.calls[-1]
        self.assertEqual((asked['model'], asked['tools']), ('small', None))
        self.assertEqual(asked['messages'][0]['content'],
                         summaries.OUTLINE + '\n\n' + summaries.KEEP.format('The door is blue.'))
        value = self.summary_of(task)
        self.assertEqual((value['reason'], value['tokens']['before']), ('asked', look['figures']['tokens']))
        # A quarter of what the session holds is its last reading's round and its last reply.
        second, sent = self.next(session)
        self.assertEqual((sent[0], [message['content'] for message in sent[1:]]),
                         (noted(), [long(3), sent[2]['content'], 'Done.', 'And next?']))
        self.assertEqual(sent[2]['role'], 'tool')
        held = self.ends(second['id'])[0][loop.CONTEXT]['estimate']
        self.assertLessEqual(abs(held - value['tokens']['after']), 25)
        self.assertLess(value['tokens']['after'], value['tokens']['before'])

    def test_too_little_to_win_starts_no_run_and_asks_no_model(self):
        task = self.go([piece('Hello.'), done()])
        session, asked = task['contextId'], len(self.calls)
        for given in ({}, {'dryRun': True}):
            found = self.ask(session, **given)
            self.assertEqual((found['state'], 'taskId' in found), ('nothing', False))
            self.assertLess(found['figures']['older'], found['figures']['least'])
        self.assertEqual((len(self.calls), len(self.runs(session))), (asked, 1))

    def test_what_is_refused(self):
        with self.assertRaises(SessionNotFoundError):
            self.ask(str(uuid.uuid4()))
        other = self.turn([piece('Hi.'), done()])['contextId']
        self.change("UPDATE sessions SET kind='comparison' WHERE id=?", other)
        for given in ({}, {'dryRun': True}):
            with self.assertRaisesRegex(UnsupportedOperationError, 'Only a chat or an agent’s session'):
                self.ask(other, **given)
        session = self.begun()
        for wrong in ({'keepWords': 'x' * 2001}, {'share': 10}, {'target': {'model': 'small'}}):
            with self.assertRaises(InvalidParamsError):
                self.ask(session, **wrong)
        self.assertEqual(len(self.runs(session)), 1)
        # At its bound the words are taken; and with a model named, that one writes.
        self.extra['priced'] = dict(self.extra['priced'], pricing=PRICES)
        self.script.append(answering(*summary()))
        made = self.ask(session, 'x' * 2000, target=rec.target('a41d', 'priced'))
        self.reach(made['taskId'], *rec.TERMINAL)
        self.assertEqual(self.calls[-1]['model'], 'priced')

    def test_a_compact_under_way_is_said(self):
        session = self.begun()
        entered = threading.Event()
        self.script.append(waiting(entered))
        made = self.ask(session)
        self.assertTrue(entered.wait(10))
        with self.assertRaisesRegex(UnsupportedOperationError, 'being compacted already'):
            self.ask(session)
        self.engine.cancel_task({'id': made['taskId']})
        self.reach(made['taskId'], *rec.TERMINAL)


class DuringTests(NowCase):
    def test_it_is_made_before_the_next_request_with_the_words_and_that_request_is_built_from_it(self):
        session = self.begun()
        task, asked, begin = self.during(session, reading(4), summary(), [piece('End.'), done()],
                                         ask=lambda: self.ask(session, 'The keys.'))
        self.assertEqual((task['status']['state'], asked), (rec.COMPLETED, {'state': 'waits'}))
        self.assertEqual([run['kind'] for run in self.runs(session)], ['agent', 'agent'])  # no run of its own
        self.assertEqual(self.step_names(task['id']), ['turn 1', summaries.STEP, 'turn 2'])
        _first, wrote, after = self.calls[begin:]
        self.assertEqual(wrote['messages'][0]['content'], summaries.OUTLINE + '\n\n' + summaries.KEEP.format('The keys.'))
        self.assertIn(long(1), wrote['messages'][1]['content'])
        self.assertNotIn('Again.', wrote['messages'][1]['content'])
        value = self.summary_of(task)
        self.assertEqual(value['reason'], 'asked')
        # What follows is the summary, the run's own task and its last round.
        sent = after['messages'][1:]
        self.assertEqual((sent[0], sent[1]['content'], sent[2]['content']), (noted(), 'Again.', long(4)))
        self.assertEqual([message['role'] for message in sent], ['user', 'user', 'assistant', 'tool'])
        self.assertEqual(self.told(task['id']), [])

    def test_the_share_kept_is_a_quarter_where_the_setting_keeps_half(self):
        session = self.begun()
        shares: list = []
        real = summaries.make

        def make(app, context, details, found, task_id, whole, way, *args, **more):
            shares.append((way.share, way.reason, whole.limit == whole.size.used + whole.output))
            return real(app, context, details, found, task_id, whole, way, *args, **more)
        summaries.make = make
        self.addCleanup(setattr, summaries, 'make', real)
        self.during(session, reading(4), summary(), [piece('End.'), done()], ask=lambda: self.ask(session))
        self.assertEqual(shares, [(SHARE, 'asked', True)])

    def test_a_later_asking_replaces_the_words_and_a_look_during_a_run_hands_it_nothing(self):
        session = self.begun()
        looks: list = []

        def ask():
            self.ask(session, 'One.')
            looks.append(self.ask(session, 'No.', dryRun=True))
            return self.ask(session, 'Two.')
        task, _asked, begin = self.during(session, reading(4), summary(), [piece('End.'), done()], ask=ask)
        self.assertEqual(len(self.summaries(task['id'])), 1)
        self.assertTrue(self.calls[begin + 1]['messages'][0]['content'].endswith(summaries.KEEP.format('Two.')))
        self.assertEqual(looks[0]['state'], 'waits')
        self.assertGreater(looks[0]['figures']['tokens'], 0)

    def test_too_little_to_win_or_a_failure_is_said_and_the_run_goes_on(self):
        self.script.append(answering(piece('Hello.'), done()))
        small = self.reach(self.sent(loop.send_params('Hi.', SMALL, tools=TOOLS))['id'], *rec.TERMINAL)['contextId']
        task, _asked, begin = self.during(small, [piece('', calls=[call('kit_read', key='k')]), done()],
                                          [piece('End.'), done()], ask=lambda: self.ask(small))
        self.assertEqual((task['status']['state'], len(self.calls) - begin), (rec.COMPLETED, 2))
        self.assertEqual(self.told(task['id']), [('nothing', 'There was too little earlier work to compact.')])
        session = self.begun()
        task, _asked, begin = self.during(session, reading(4), broken(message='No.'), broken(message='No.'),
                                          [piece('End.'), done()], ask=lambda: self.ask(session))
        self.assertEqual((task['status']['state'], len(self.calls) - begin), (rec.COMPLETED, 4))
        (state, words), = self.told(task['id'])
        self.assertEqual(state, 'failed')
        self.assertRegex(words, r'^The run went on without the compact\.\nEarlier work could not be compacted .*No\.$')
        self.assertEqual(self.summaries(task['id']), [])

    def test_an_asking_the_run_s_end_leaves_undone_is_said_and_starts_nothing(self):
        session = self.begun()
        task, asked, _begin = self.during(session, [piece('End.'), done()], ask=lambda: self.ask(session))
        self.assertEqual((task['status']['state'], asked['state']), (rec.COMPLETED, 'waits'))
        self.assertEqual(self.told(task['id']),
                         [('left', 'Compact was not made: the run stopped or ended before its next request.')])
        self.assertEqual([run['kind'] for run in self.runs(session)], ['agent', 'agent'])
        # The next run is asked nothing of it.
        later, _sent = self.next(session)
        self.assertEqual((self.told(later['id']), self.summaries(later['id'])), ([], []))

    def test_a_stop_and_a_pause_while_it_waits(self):
        session = self.begun()
        entered = threading.Event()
        self.script.append(waiting(entered))
        task = self.sent(loop.send_params('Again.', SMALL, tools=TOOLS, context_id=session))
        self.assertTrue(entered.wait(10))
        self.ask(session)
        self.engine.cancel_task({'id': task['id']})
        self.reach(task['id'], rec.CANCELED)
        self.assertEqual([state for state, _words in self.told(task['id'])], ['left'])

        def ask():
            self.engine.pause({'taskId': self.runs(session)[-1]['id']})
            return self.ask(session)
        paused, _asked, _begin = self.during(session, reading(4), [piece('End.'), done()], ask=ask)
        self.assertEqual(paused['status']['state'], rec.INPUT_REQUIRED)
        self.assertEqual(self.told(paused['id']), [('left', 'Compact was not made: the run waits for an answer.')])
        for given in ({}, {'dryRun': True}):
            with self.assertRaisesRegex(UnsupportedOperationError, 'waits for an answer'):
                self.ask(session, **given)
        self.engine.cancel_task({'id': paused['id']})

    def test_a_stop_while_the_summary_is_written_is_the_run_s_stop(self):
        session = self.begun()
        entered = threading.Event()
        self.script += [lambda kwargs: (self.ask(session), answering(*reading(4))(kwargs))[1], waiting(entered)]
        task = self.sent(loop.send_params('Again.', SMALL, tools=TOOLS, context_id=session))
        self.assertTrue(entered.wait(10))
        self.engine.cancel_task({'id': task['id']})
        self.reach(task['id'], rec.CANCELED)
        self.assertEqual((self.told(task['id']), self.summaries(task['id'])), ([], []))
        self.assertEqual(self.step_names(task['id']), ['turn 1', summaries.STEP])

    def test_a_request_refused_as_too_long_is_tried_again_first_and_the_asking_waits_a_round(self):
        session = self.begun()
        given: list = []

        def refused(kwargs):
            given.append(self.ask(session))
            yield from broken(message=TOO_LONG)(kwargs)
        self.script += [answering(*reading(4)), refused, answering(*summary()), answering(*reading(5)), answering(*summary()),
                        answering(piece('End.'), done())]
        task = self.sent(loop.send_params('Again.', SMALL, tools=TOOLS, context_id=session))
        task = self.reach(task['id'], *rec.TERMINAL)
        self.assertEqual((task['status']['state'], given), (rec.COMPLETED, [{'state': 'waits'}]))
        self.assertEqual([value['reason'] for value in self.summaries(task['id'])], ['refused', 'asked'])
        self.assertEqual(self.step_names(task['id']),
                         ['turn 1', 'turn 2', summaries.STEP, 'turn 2', summaries.STEP, 'turn 3'])

    def test_an_approval_asked_while_it_waits_says_so_once_and_going_on_makes_none(self):
        session = self.begun()
        fetch = piece('Fetching.', calls=[call('kit_network', url='https://example.org')])
        task, asked, begin = self.during(session, [fetch, done()], ask=lambda: self.ask(session, 'The keys.'))
        self.assertEqual((task['status']['state'], asked), (rec.AUTH_REQUIRED, {'state': 'waits'}))
        left = [('left', 'Compact was not made: the run waits for an answer.')]
        self.assertEqual(self.told(task['id']), left)
        events = [event for _sequence, event in self.stored(task['id'])]
        at = next(index for index, event in enumerate(events) if event.get('name') == ev.COMPACT)
        self.assertLess(at, len(events) - 1)
        self.assertEqual(events[-1]['type'], ev.RUN_FINISHED)  # said before the stretch's own last event
        for given in ({}, {'dryRun': True}, {'keepWords': 'Now.'}):
            with self.assertRaisesRegex(UnsupportedOperationError, 'waits for an answer'):
                self.ask(session, **given)
        self.script.append(answering(piece('End.'), done()))
        task = self.respond(task['id'], 'allow_once')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.kit['kit_network'].calls[-1], {'url': 'https://example.org'})
        self.assertEqual((self.told(task['id']), self.summaries(task['id'])), (left, []))
        self.assertEqual(len(self.calls) - begin, 2)  # its two turns, and no request for a summary

    def test_one_that_comes_as_the_run_is_ending_is_refused_and_not_kept(self):
        session = self.begun()
        runs = self.engine.run_store
        # The run is seen open, and has let go of its worker and ended before the asking reaches it.
        count, log = len(self.runs(session)), self.stored(self.runs(session)[-1]['id'])
        for given in ({}, {'dryRun': True}):
            with patch.object(runs, 'has_open_run', side_effect=[True, False]) as open_run:
                with self.assertRaisesRegex(UnsupportedOperationError, 'just ending. Try again'):
                    self.ask(session, **given)
            self.assertEqual(open_run.call_count, 2)
        self.assertEqual((len(self.runs(session)), self.stored(self.runs(session)[-1]['id'])), (count, log))
        # It has its worker still, and ends between the first look and the run's lock: ended, stopped or its state moved.
        entered, go = threading.Event(), threading.Event()
        self.addCleanup(go.set)

        def held(kwargs):
            entered.set()
            go.wait(30)
            yield from [piece('End.'), done()]
        self.script.append(held)
        task = self.sent(loop.send_params('Again.', SMALL, tools=TOOLS, context_id=session))
        self.assertTrue(entered.wait(10))
        run, log = self.engine._runs[task['id']], self.stored(task['id'])
        stopped = threading.Event()
        stopped.set()
        real = runs.get_run
        for change in ({'terminal': True}, {'stop': stopped}, {'state': rec.COMPLETED}):
            with self.subTest(change=list(change)):
                kept, reads = {key: getattr(run, key) for key in change if key != 'state'}, []

                def get_run(run_id):
                    reads.append(run_id)
                    row = real(run_id)
                    if len(reads) == 2:  # the read made under the run's lock
                        for key in kept:
                            setattr(run, key, change[key])
                        row = dict(row, state=change.get('state', row['state']))
                    return row
                try:
                    with patch.object(runs, 'get_run', get_run):
                        with self.assertRaisesRegex(UnsupportedOperationError, 'just ending. Try again'):
                            self.ask(session, 'The keys.')
                finally:
                    for key, value in kept.items():
                        setattr(run, key, value)
                self.assertEqual(reads, [task['id']] * 2)
                self.assertIsNone(run._compact)
                self.assertEqual(self.stored(task['id']), log)
        go.set()
        self.assertEqual(self.reach(task['id'], *rec.TERMINAL)['status']['state'], rec.COMPLETED)
        self.assertEqual((self.told(task['id']), self.summaries(task['id'])), ([], []))

    def test_a_run_never_asked_writes_nothing_of_it(self):
        task = self.worked()
        self.assertEqual([event['name'] for event in self.stored_of(task['id'], ev.CUSTOM)], [])

    def test_a_log_with_the_event_is_derived_and_rebuilt_the_same(self):
        session = self.begun()
        task, _asked, _begin = self.during(session, [piece('End.'), done()], ask=lambda: self.ask(session))
        rows = self.db.runs.read_events(task['id'])
        self.assertIn(ev.COMPACT, [row['event'].get('name') for row in rows])
        before = self.db.runs.context_messages(session)
        self.db.runs.rebuild_session(session)
        self.assertEqual(self.db.runs.context_messages(session), before)
        self.assertEqual(self.next(session)[1][-2]['content'], 'End.')
        # The frozen derivation passes over it too.
        log = [(row['event']['type'], row['event'], row['event'].get('delta')) for row in rows]
        without = [item for item in log if item[1].get('name') != ev.COMPACT]
        self.assertEqual(len(log) - len(without), 1)

        def derived(events):
            made = [derive(task['id'], {}, events, 0, []) for derive in (derive_run, frozen_derive.derive_run)]
            return [json.dumps([vars(message) for message in one.messages], default=str) for one in made]
        self.assertEqual(derived(log), derived(without))


class BetweenTestsOverSocket(engine_modes.OverSocket, BetweenTests):
    """The call as the window makes it."""


class DuringTestsOverSocket(engine_modes.OverSocket, DuringTests):
    """The same, of a run at work."""


class WireTests(NowCase):
    def client(self):
        """A window's client over a real socket, every message of it checked as `test_socket` checks its own."""
        folder = tempfile.mkdtemp(prefix='tc')
        self.addCleanup(shutil.rmtree, folder, True)
        path = os.path.join(folder, 's')
        server = Server(path, EngineService(self.engine, f'unix:{path}', '0.0-test'), marks=lambda _sock: False).start()
        self.addCleanup(server.stop)
        checker = Checker()
        made = EngineClient(Connection.open(path, hello('test', '0', 'window'), tap=checker))
        self.addCleanup(made.close)
        return made, checker

    def test_a_client_that_follows_the_run_is_given_the_event_and_its_task_is_as_any_other(self):
        session = self.begun()
        client, checker = self.client()
        entered, go, ended, over = (threading.Event() for _index in range(4))
        self.addCleanup(go.set)

        def held(kwargs):
            entered.set()
            go.wait(30)
            yield from [piece('End.'), done()]
        self.script.append(held)
        task = self.sent(loop.send_params('Again.', SMALL, tools=TOOLS, context_id=session))
        self.assertTrue(entered.wait(10))
        heard: list = []
        updates: list = []
        client.subscribe_events({'taskId': task['id']}, heard.append, lambda _record: ended.set())
        client.subscribe_task({'id': task['id']}, updates.append, lambda _record: over.set())
        self.assertEqual(client.compact_session({'contextId': session}), {'state': 'waits'})
        go.set()
        self.assertTrue(ended.wait(10) and over.wait(10))
        (_state, words), = self.told(task['id'])
        found, = [ev.parse_envelope(notice).event for notice in heard if ev.COMPACT in json.dumps(notice)]
        self.assertEqual((found['type'], found['name'], found['value']), (ev.CUSTOM, ev.COMPACT, {'state': 'left', 'text': words}))
        # A2A's task and its updates hold statuses and artifacts, and no custom event of any name.
        given = client.get_task({'id': task['id'], 'historyLength': 10})
        self.assertNotIn('history', given)
        self.assertEqual(given['status']['state'], rec.COMPLETED)
        self.assertEqual([artifact['parts'] for artifact in given['artifacts']], [[rec.text_part('End.')]])
        self.assertTrue(updates)
        for one in (given, updates, self.changes(task['id'])):
            self.assertNotIn(ev.COMPACT, json.dumps(one))
            self.assertNotIn(words, json.dumps(one, ensure_ascii=False))
        client.read_session({'contextId': session})
        checker.assertClean(self)


class RecipeTests(RecipeCase, NowCase):
    def test_a_prompt_recipe_s_run_makes_one_and_fixed_steps_take_none(self):
        session = self.begun()
        given: list = []

        def chat(kwargs):
            given.append(self.ask(session))
            yield from reading(4)
        self.script += [chat, answering(*summary()), answering(piece('End.'), done())]
        task = self.play(prompted('Read it.', tools=TOOLS, roles={'orchestrator': {'hostId': 'a41d', 'model': 'small'}}),
                         context_id=session)
        self.assertEqual((task['status']['state'], given), (rec.COMPLETED, [{'state': 'waits'}]), self.said(task))
        self.assertEqual(len(self.summaries(task['id'])), 1)
        kind = self.engine.kind('recipe')
        self.assertFalse(kind.compacts({'document': {'steps': []}}))


class ChildTests(SubagentCase):
    def test_a_sub_agent_leaves_the_asking_to_the_run_s_first_agent(self):
        def asks(kwargs):
            session, = {item['contextId'] for item in self.engine.list_tasks({'status': rec.WORKING})['tasks']}
            self.engine.compact_session({'contextId': session})
            yield from answering(piece('Look.', calls=[call('kit_read', key='k')]), done())(kwargs)
        self.child('Task A.', asks, answering(piece('A.'), done()))
        task = self.go([piece(calls=[spawn('Task A.', name='a')]), done()],
                       [piece(calls=[wait('a', seconds=30)]), done()], [piece('Done.'), done()],
                       tools=['kit_read', *subagents.NAMES])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(len(self.asked['Task A.']), 2)  # its own two turns, and no summary of its history
        told = [event for event in self.stored_of(task['id'], ev.CUSTOM) if event['name'] == ev.COMPACT]
        self.assertEqual([(event['value']['state'], event.get('subagentRunId')) for event in told], [('nothing', None)])


class RuleTests(unittest.TestCase):
    """The context a compact asked for is worked out for, held by numbers: a system prompt and tools of 10,000 tokens,
    the automatic reply's cap, messages of 500 tokens each. `after` is what the next request holds, within 1,500."""
    FIXED = 10000
    CASES = ((131072, 20000, None), (131072, 40000, 27000), (131072, 60000, 34000), (400000, 100000, 49000),
             (1000000, 20000, None), (1000000, 100000, 49000), (1000000, 200000, 87000), (1000000, 400000, 140000))

    def held(self, limit, now, early):
        output = min(32768, limit // 4)
        size = contexts.Fullness(now, limit, output, now)
        whole = summaries.early_limit(size) if early else limit
        count = (now - self.FIXED) // 500
        text = 'x' * (4 * (500 - contexts.estimate([{'role': 'user', 'content': ''}])))
        rows = [dict(uid=f'm{index}', run_id='r', position=index, role='assistant' if index % 2 else 'user', name=None,
                     content=text, tool_calls=None, tool_call_id=None, artifacts=[]) for index in range(count)]
        details = {'messages': rows, 'runs': {'r': rec.COMPLETED}, 'events': [], 'given': {
            row['uid']: index + 1 for index, row in enumerate(rows)}}
        share = summaries.share_kept(summaries.ASKED, {})
        made, older, least = summaries.older_part(details, None, None, summaries.Whole(size, self.FIXED, output, whole),
                                                  share)
        return None if made is None or older < least else now - older + summaries.cap(output, whole)

    def test_the_table(self):
        for limit, now, after in self.CASES:
            with self.subTest(limit=limit, now=now):
                found = self.held(limit, now, True)
                if after is None:
                    self.assertIsNone(found)
                else:
                    self.assertAlmostEqual(found, after, delta=1500)

    def test_by_the_model_s_context_alone_most_of_them_had_nothing_to_win(self):
        self.assertEqual([self.held(limit, now, False) is None for limit, now, _after in self.CASES],
                         [True] * 7 + [False])

    def test_the_context_and_the_share(self):
        for limit, used, output, expected in ((None, 100, 10, 110), (1000, 100, 10, 110), (105, 100, 10, 105)):
            self.assertEqual(summaries.early_limit(contexts.Fullness(used, limit, output)), expected)
        for reason, kept, share in (('asked', 50, 25), ('asked', 10, 10), ('full', 50, 50), ('refused', 10, 10)):
            self.assertEqual(summaries.share_kept(reason, {SUMMARY_KEPT: kept}), share)


class ClearedDocumentTests(NowCase):
    """A plan document a summary kept is no longer sent once it was cleared."""
    DOCUMENT = '# The plan\n\nRead, then write.'

    def written(self):
        task = self.agent('small', reading(1), [piece(long(2), calls=[writing(self.DOCUMENT)]), done()], reading(3),
                          [piece('Done.'), done()], tools=[*TOOLS, plans.NAME])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        return task['contextId']

    def go_on(self, session, *replies):
        begin = len(self.calls)
        task = self.agent('small', *replies, tools=[*TOOLS, plans.NAME], prompt='Go on.', context_id=session)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        return task, [json.dumps(asked['messages']) for asked in self.calls[begin:]]

    def kept_one(self):
        session = self.written()
        self.script.append(answering(*summary()))
        task = self.reach(self.ask(session)['taskId'], *rec.TERMINAL)
        self.assertIn('Read, then write.', self.summary_of(task)['document']['content'])
        return session, task

    def test_by_the_person_between_runs(self):
        session, task = self.kept_one()
        before = self.look(session).whole.size
        self.engine.clear_plan_document({'contextId': session})
        after = self.look(session).whole.size
        self.assertLess(after.used, before.used)  # the measure goes by it too, the rest of the request as it was
        run, (sent,) = self.go_on(session, [piece('Next.'), done()])
        self.assertNotIn('Read, then write.', sent)
        self.assertLess(self.ends(run['id'])[0][loop.CONTEXT]['estimate'], before.estimate)
        self.assertIn('document', self.summary_of(task))  # the record is as it was written

    def test_by_the_agent_in_the_run(self):
        session, _task = self.kept_one()
        begin = len(self.calls)
        self.go_on(session, [piece('Clear.', calls=[writing('')]), done()], [piece('Next.'), done()])
        # The summary's own message; what this run was given of the plan as it began stays with its task (WP-334).
        first, second = (asked['messages'][1]['content'] for asked in self.calls[begin:])
        self.assertIn('Read, then write.', first)
        self.assertEqual(second, noted()['content'])


class ShownTests(NowCase):
    def compacted(self, *scripted, model='small'):
        session = self.begun()
        self.script += [item if callable(item) else answering(*item) for item in scripted]
        task = self.reach(self.ask(session, target=rec.target('a41d', model))['taskId'], *rec.TERMINAL)
        return session, task

    def spent(self, session):
        return [spending(reader) for reader in self.readers(session) if is_compact(reader.root.fields)]

    def test_what_it_cost_is_counted_once_with_a_summary_or_without(self):
        self.extra['priced'] = dict(self.extra['priced'], pricing=PRICES)
        session, task = self.compacted(summary(last=done(1000, 500)), model='priced')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        (known, unknown), = self.spent(session)
        self.assertAlmostEqual(known, 0.002)
        self.assertFalse(unknown)
        session, task = self.compacted([piece(''), done(1000, 500)], model='priced')
        self.assertEqual(task['status']['state'], rec.FAILED)
        (known, unknown), = self.spent(session)
        self.assertAlmostEqual(known, 0.002)
        self.assertFalse(unknown)
        # A model with no prices: spending not known; and one never asked spent nothing.
        self.assertEqual(self.spent(self.compacted(summary())[0]), [(None, True)])
        reader = SimpleNamespace(root=SimpleNamespace(children=[], fields={
            'request': {'kind': 'compact'}, 'figures': {'asked': False}, 'usage': None}))
        self.assertEqual(spending(reader), (None, False))

    def lines(self, session):
        runs = self.engine.read_session({'contextId': session})['runs']
        trees = [(run, reader.tree()) for run, reader in zip(runs, SessionReader.fold(runs))]
        return Shown(self.engine.get_session({'contextId': session}), str).lines(trees)

    def test_the_command_s_history_and_an_export(self):
        session, task = self.compacted(summary())
        tokens = self.summary_of(task)['tokens']
        words = (f'Earlier work was compacted, as you asked: about {tokens["summarised"]} tokens became about '
                 f'{tokens["summary"]}. The next request holds about {tokens["after"]}, where it held {tokens["before"]}.')
        lines = self.lines(session)
        heading = next(index for index, line in enumerate(lines) if line.startswith('Compact 2 · '))
        self.assertTrue(lines[heading].endswith(' · completed'))
        self.assertEqual([line.strip() for line in lines[heading + 1:]], ['Model: small on a41d', words])
        made = self.engine.export_session({'contextId': session, 'format': 'markdown'})['artifactId']
        text = read_whole(self.engine, made)[0].decode()
        self.assertIn(f'## Summary\n\n{SAID}\n\nCompacted: about {tokens["summarised"]} tokens became about '
                      f'{tokens["summary"]}.', text)

    def test_one_left_undone_is_a_note_of_the_command_s(self):
        session = self.begun()
        task, _asked, _begin = self.during(session, [piece('End.'), done()], ask=lambda: self.ask(session))
        (_state, words), = self.told(task['id'])
        self.assertIn('  Note: ' + words, self.lines(session))
        event = next(event for event in self.stored_of(task['id'], ev.CUSTOM) if event['name'] == ev.COMPACT)
        self.assertEqual(note_text(event), words)
        made = self.engine.export_session({'contextId': session, 'format': 'json'})['artifactId']
        self.assertNotIn('Compact was not made', read_whole(self.engine, made)[0].decode())  # passed over


if __name__ == '__main__':
    unittest.main()
