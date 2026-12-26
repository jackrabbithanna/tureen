"""Model-to-model conversations without widgets: the request a tab or a call fills in, what refuses one, and a
run through the engine, two participants answering in turn, from its request to its events, its rows and its
export."""
import contextlib
import json
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import engine_modes
import engine_kind as kit
import test_engine
import walkthroughs as walks
from engine_kind import WAIT, normal, until
from provider_fixture import provider_patch
from test_comparison_run import LISTED, ComparisonCase, done, piece, untimed, waiting
from src.engine import events as ev
from src.engine import records as rec
from src.engine.errors import ContentTypeNotSupportedError, EngineError, InvalidParamsError, UnsupportedOperationError
from src.engine.reader import Follower, SessionReader
from src.export import export_json, export_markdown
from src.engine.run import RunContext
from src.model_conversation import (ConversationKind, continue_params, conversation_messages, participants_of,
                                    request_from_arguments, request_record, run_from_tree, said_of, send_params,
                                    snapshot, status_of, steer_params, total_usage)
from src.providers import ProviderError
from src.records import ModelTarget, RequestSettings, WireOptions
from src.runtime import APP_KINDS, Runtime
from src.search_reader import SCHEMA_VERSION
import store_reads
from test_chat_run import AS_TEXT, DECLINED, DECLINED_PLAIN, HOST_CUT_WORDS, REPLAYED, carrying, declined

ROOT = Path(__file__).resolve().parents[1]
PROMPT = 'Discuss the best season.'


def strip(value):
    """Events with what a turn says of itself (its metadata) and what a stretch used left out, and timings."""
    if isinstance(value, dict):
        return {key: strip(inner) for key, inner in value.items() if key not in ('metadata', 'usage')}
    if isinstance(value, (list, tuple)):
        return [strip(inner) for inner in value]
    return value


class ConversationCase(ComparisonCase):
    """A runtime with the application's conversation kind and the scripted kinds under every other name, its
    hosts' model lists answered, and their chat replaced by `answers`, by model."""
    leave_out = ('conversation',)

    def people(self, *models, **wire):
        models = models or ('one', 'two')
        return [RequestSettings(ModelTarget(('a41d', 'b52e')[index % 2], None, model), WireOptions(**wire))
                for index, model in enumerate(models)]

    def send(self, prompt=PROMPT, rounds=2, models=(), context_id=None, people=None, **kwargs):
        return self.engine.send(send_params(people or self.people(*models), rounds, prompt, context_id, **kwargs))

    def run_of(self, task_id, position=0):
        return run_from_tree(self.tree(task_id), position)

    def turns(self, task_id):
        return [(t['turn'], t['participant'], t['attempt'], t['status'], t['text']) for t in self.run_of(task_id)['turns']]

    def asked(self, task_id):
        return self.stored(task_id)[-1][1]['outcome']['interrupts']

    def go_on(self, task_id, payload=None, status=ev.RESOLVED):
        task = self.task(task_id)
        interrupt, = self.asked(task_id)
        return self.engine.send(test_engine.answer(task_id, [ev.resume_entry(interrupt['id'], status, payload)],
                                                   int(task['generation'])))

    def go_on_from(self, task_id):
        """Continue the ended conversation `task_id` in its session: a new run."""
        row = self.db.runs.get_run(task_id)
        return self.engine.send(continue_params(row['request'], task_id, row['session_id'], 'Continue'))

    def session_trees(self, context_id):
        return [reader.tree() for reader in SessionReader.fold(self.db.runs.read_session(context_id)[0])]

    def conversation(self, context_id):
        """The session's conversation as its controls read it: its last run, back to the one that began it."""
        trees = {tree['fields']['taskId']: tree for tree in self.session_trees(context_id)}
        chain = [list(trees.values())[-1]]
        while (chain[0]['fields']['request'] or {}).get('continues') in trees:
            chain.insert(0, trees[chain[0]['fields']['request']['continues']])
        return status_of(chain)

    def all_turns(self, context_id):
        made = []
        for position, tree in enumerate(self.session_trees(context_id)):
            made += [(position, t['turn'], t['participant'], t['attempt'], t['status'], t['text'])
                     for t in run_from_tree(tree, position)['turns']]
        return made


def gated_checks():
    """Patch the run's checks of its hosts so each waits to be let through: (checked, go) events, cleared as
    each check passes."""
    from src import model_conversation
    checked, go = threading.Event(), threading.Event()
    check = model_conversation.validate_participants

    def slow(*args):
        checked.set()
        if not go.wait(WAIT):
            raise AssertionError('The check was never let through')
        go.clear()
        return check(*args)
    return patch.object(model_conversation, 'validate_participants', slow), checked, go


class RequestTests(ConversationCase):
    """The request a tab or a call makes, and what refuses one."""

    def test_the_record_round_trips_as_json_and_is_refused_when_malformed(self):
        people = self.people(system='Be brief.', thinking=True, options={'temperature': 0.5}, keep_alive=30,
                             logprobs=True, top_logprobs=2)
        record = request_record(people, 3, editor={'text': PROMPT, 'settings': {'rounds': 3}})
        self.assertEqual(json.loads(json.dumps(record)), record)
        self.assertEqual(record, {
            'kind': 'conversation', 'rounds': 3, 'editor': {'text': PROMPT, 'settings': {'rounds': 3}},
            'participants': [{'target': rec.target(host, model), 'system': 'Be brief.', 'thinking': True,
                              'options': {'temperature': 0.5}, 'keepAlive': 30, 'logprobs': True, 'topLogprobs': 2}
                             for host, model in (('a41d', 'one'), ('b52e', 'two'))]})
        # Read back, each participant is what was sent, with no host resolved.
        self.assertEqual([(p.target, p.wire) for p in participants_of(record)],
                         [(ModelTarget(p.target.host_id, None, p.target.model), p.wire) for p in people])
        params = send_params(people, 3, PROMPT, draft=('draft', 4))
        self.assertEqual(params['message']['metadata'], rec.draft_metadata('draft', 4))
        self.assertEqual(params['message']['parts'], [rec.text_part(PROMPT)])
        one = {'target': rec.target('a41d', 'one')}
        for broken in ({**record, 'rounds': 0}, {**record, 'rounds': 101}, {**record, 'participants': [one]},
                       {**record, 'participants': [one, {'name': 'B'}]}, {**record, 'editor': 'x'}):
            with self.subTest(broken=broken), self.assertRaises(rec.InvalidRequest):
                rec.check_request(broken)
        # What a conversation never sends is refused by the kind.
        for key, value in (('tools', [{'name': 'x', 'description': 'x', 'parameters': {}}]), ('format', 'json'),
                           ('knowledge', {})):
            with self.subTest(key=key):
                with self.assertRaisesRegex(EngineError, key):
                    self.engine.send(rec.send_params(params['message'] | {'messageId': key},
                                                     {**record, 'participants': [{**one, key: value}, one]}))

    def test_a_call_makes_the_request_the_tab_would(self):
        arguments = {'prompt': PROMPT, 'rounds': 1,
                     'participants': [{'hostId': 'a41d', 'model': 'one', 'system': 'Be brief.'},
                                      {'hostId': 'b52e', 'model': 'two', 'name': 'Critic'}]}
        params = request_from_arguments(arguments)
        record = params['metadata'][rec.EXT]
        self.assertEqual(record['participants'], [{'target': rec.target('a41d', 'one'), 'system': 'Be brief.'},
                                                  {'target': rec.target('b52e', 'two'), 'name': 'Critic'}])
        for broken in ({'prompt': PROMPT, 'rounds': 1}, {**arguments, 'prompt': ''}, {**arguments, 'rounds': 0},
                       {**arguments, 'participants': arguments['participants'][:1]},
                       {**arguments, 'participants': [{'hostId': 'a41d'}] * 2}, {**arguments, 'tools': []}):
            with self.subTest(broken=broken), self.assertRaises(rec.InvalidRequest):
                request_from_arguments(broken)
        task = self.reach(self.engine.send(params)['id'], *rec.TERMINAL)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        names = [m['name'] for m in self.db.runs.context_messages(task['contextId']) if m['role'] == 'assistant']
        self.assertEqual(names, ['A', 'Critic'])
        self.assertEqual(self.calls[0][1]['messages'][0], {'role': 'system', 'content': 'Be brief.'})

    def test_one_participant_not_allowed_refuses_the_whole_run(self):
        message = send_params(self.people(), 1, PROMPT)['message']
        record = {**request_record(self.people(), 1), 'allowedModels': [{'hostId': 'a41d', 'model': 'one'}]}
        task = self.reach(self.engine.send(rec.send_params(message, record))['id'], rec.REJECTED)
        self.assertEqual(task['status']['message']['parts'][0]['text'], 'This model is not allowed.')
        self.assertEqual(self.types(task['id']), [])
        self.assertEqual(self.run_of(task['id'])['status'], 'failed')
        self.chat.assert_not_called()

    def test_the_checks_refuse_what_a_participant_cannot_do_and_nothing_is_asked(self):
        details = {'one': {'capabilities': ['completion']}, 'two': {'capabilities': ['embedding']}}
        self.listed = lambda connection: [(name, details.get(name)) for name in LISTED]
        cases = [(dict(models=('one', 'gone')), 'Selected model is no longer available.'),
                 (dict(models=('one', 'two')), 'Embedding models cannot join a conversation.'),
                 (dict(people=self.people('one', 'three', thinking=True)),
                  'A participant does not support the selected thinking option.')]
        for kwargs, said in cases:
            with self.subTest(said=said):
                task = self.reach(self.send(**kwargs)['id'], *rec.TERMINAL)
                self.assertEqual((task['status']['state'], task['status']['message']['parts'][0]['text']),
                                 (rec.FAILED, said))
                self.assertEqual(self.types(task['id']), [ev.RUN_STARTED, ev.RUN_ERROR])
        self.chat.assert_not_called()


class ConversationRunTests(ConversationCase):
    """A conversation through the engine with no widgets: its turns, its events, its rows and its export."""

    def test_a_conversation_is_walk_through_six(self):
        # Two rounds, each one turn of each participant, as the tab has always said.
        walk = kit.fresh(walks.conversation())
        self.assertEqual(walk.sent[0]['metadata'][rec.EXT]['rounds'], 2)
        said = {'qwen3.5:0.8b': iter(['Spring, for the light.', 'Spring, still.']),
                'google/gemma-3-4b-it': iter(['Autumn, for the colour.', 'Autumn, still.'])}
        paused = []

        def chat(kwargs):
            if kwargs['model'] == 'google/gemma-3-4b-it' and not paused:
                paused.append(self.engine.pause({'taskId': self.task_id}))  # asked while the second turn is said
            yield piece(next(said[kwargs['model']]))
            yield done()
        self.answers.update(dict.fromkeys(said, chat))
        self.listed = lambda connection: [(name, None) for name in said]
        task = self.engine.send(walk.sent[0])
        self.task_id = task['id']
        waiting_task = self.reach(task['id'], rec.INPUT_REQUIRED)
        self.assertEqual(waiting_task['status']['message']['parts'][0]['text'], 'Paused')
        self.assertEqual(paused, [{}])
        self.go_on(task['id'])
        self.reach(task['id'], rec.COMPLETED)
        self.assertEqual(normal(strip(untimed(self.stored(task['id'])))), normal(strip(walk.stored_events())))
        rows = self.db.runs.read_events(task['id'])
        self.assertEqual([row['content'] for row in rows if row['type'] == ev.TEXT_MESSAGE_START],
                         ['Spring, for the light.', 'Autumn, for the colour.', 'Spring, still.', 'Autumn, still.'])
        self.assertEqual(normal(self.changes(task['id'])), normal(walk.changes))
        self.assertWellFormed(task['id'])
        # Each turn's end says whose it was.
        ends = [e['metadata'][ev.TUREEN] for _s, e in self.stored(task['id']) if e['type'] == ev.TEXT_MESSAGE_END]
        self.assertEqual([(m['participant'], m['turn'], m['attempt'], m['status']) for m in ends],
                         [(0, 0, 1, 'complete'), (1, 1, 1, 'complete'), (0, 2, 1, 'complete'), (1, 3, 1, 'complete')])

    def test_each_participant_is_sent_the_conversation_from_its_side(self):
        people = self.people(system='You are A.')
        people[1] = RequestSettings(people[1].target, WireOptions(system='You are B.'))
        self.answers.update(one=lambda kwargs: iter([piece(f'A{len(self.calls)}'), done()]),
                            two=lambda kwargs: iter([piece(f'B{len(self.calls)}'), done()]))
        task = self.reach(self.send(people=people, rounds=2)['id'], rec.COMPLETED)
        self.assertEqual([(kwargs['model'], kwargs['messages']) for _host, kwargs in self.calls], [
            ('one', [{'role': 'system', 'content': 'You are A.'}, {'role': 'user', 'content': PROMPT}]),
            ('two', [{'role': 'system', 'content': 'You are B.'}, {'role': 'user', 'content': 'A1'}]),
            ('one', [{'role': 'system', 'content': 'You are A.'}, {'role': 'user', 'content': PROMPT},
                     {'role': 'assistant', 'content': 'A1'}, {'role': 'user', 'content': 'B2'}]),
            ('two', [{'role': 'system', 'content': 'You are B.'}, {'role': 'user', 'content': 'A1'},
                     {'role': 'assistant', 'content': 'B2'}, {'role': 'user', 'content': 'A3'}])])
        self.assertEqual(self.turns(task['id']), [(0, 0, 1, 'complete', 'A1'), (1, 1, 1, 'complete', 'B2'),
                                                   (2, 0, 1, 'complete', 'A3'), (3, 1, 1, 'complete', 'B4')])
        self.assertEqual([e['stepName'] for _s, e in self.stored(task['id']) if e['type'] == ev.STEP_STARTED],
                         ['turn-1', 'turn-2', 'turn-3', 'turn-4'])
        # The same model on both sides is allowed, each with its own settings.
        self.calls.clear()
        same = [RequestSettings(ModelTarget('a41d', None, 'one'), WireOptions(options={'temperature': t})) for t in (0, 1)]
        self.reach(self.send(people=same, rounds=1)['id'], rec.COMPLETED)
        self.assertEqual([kwargs['options'] for _host, kwargs in self.calls], [{'temperature': 0}, {'temperature': 1}])

    def test_the_turns_end_at_the_limit_and_an_answer_cut_by_its_length_counts(self):
        for rounds in (1, 3):
            with self.subTest(rounds=rounds):
                self.calls.clear()
                self.answers['two'] = lambda kwargs: iter([piece('Cut sh'), dict(done(), done_reason='length')])
                task = self.reach(self.send(rounds=rounds)['id'], rec.COMPLETED)
                self.assertEqual(len(self.calls), 2 * rounds)
                run = self.run_of(task['id'])
                self.assertEqual((run['status'], run['next_turn']), ('complete', 2 * rounds))
                self.assertEqual(run['turns'][1]['done_reason'], 'length')

    def test_a_pause_finishes_the_turn_and_is_resumed_after_a_restart(self):
        entered, go = threading.Event(), threading.Event()

        def slow(kwargs):
            yield piece('Half ')
            entered.set()
            go.wait(WAIT)
            yield piece('done.')
            yield done(5, 2)
        self.answers['one'] = slow
        task = self.send(rounds=2)
        self.assertTrue(entered.wait(WAIT))
        self.assertEqual(self.engine.pause({'taskId': task['id']}), {})
        go.set()
        task = self.reach(task['id'], rec.INPUT_REQUIRED)
        self.assertEqual(self.turns(task['id']), [(0, 0, 1, 'complete', 'Half done.')])
        interrupt, = self.asked(task['id'])
        # A pause does not expire: it waits for as long as the person takes.
        self.assertEqual((interrupt['reason'], interrupt.get('expiresAt')), (ev.PAUSED, None))
        self.assertEqual(self.run_of(task['id'])['status'], 'paused')
        closing = self.stored(task['id'])[-1][1]
        self.assertEqual(closing['usage'], [ev.token_usage('ollama', 'one', 5, 2)])
        # The run's row holds what it has used, waiting as it is.
        self.assertEqual(self.db.runs.get_run(task['id'])['usage'], [ev.token_usage('ollama', 'one', 5, 2)])
        self.restart()
        self.assertEqual(self.state(task['id']), rec.INPUT_REQUIRED)
        self.answers['one'] = lambda kwargs: iter([piece('Again.'), done(7, 3)])
        self.go_on(task['id'])
        task = self.reach(task['id'], rec.COMPLETED)
        self.assertEqual([t[4] for t in self.turns(task['id'])], ['Half done.', 'answer two', 'Again.', 'answer two'])
        self.assertEqual(self.calls[-2][1]['messages'][-1], {'role': 'user', 'content': 'answer two'})
        # Each stretch's end says what that stretch used; the run's row and its reader, what the run did.
        self.assertEqual(self.stored(task['id'])[-1][1]['usage'], [ev.token_usage('ollama', 'one', 7, 3)])
        self.assertEqual(self.run_of(task['id'])['usage'], [ev.token_usage('ollama', 'one', 12, 5)])
        self.assertEqual(self.db.runs.get_run(task['id'])['usage'], [ev.token_usage('ollama', 'one', 12, 5)])
        self.assertEqual(store_reads.export_snapshot(self.storage, task['contextId'])['run']['usage'],
                         [ev.token_usage('ollama', 'one', 12, 5)])

    def test_a_pause_asked_as_the_last_turn_is_said_ends_the_run_done(self):
        entered, go = threading.Event(), threading.Event()
        self.answers['two'] = lambda kwargs: (entered.set(), go.wait(WAIT), iter([piece('Last.'), done()]))[2]
        task = self.send(rounds=1)
        self.assertTrue(entered.wait(WAIT))
        self.engine.pause({'taskId': task['id']})
        go.set()
        self.assertEqual(self.reach(task['id'], *rec.TERMINAL)['status']['state'], rec.COMPLETED)
        self.assertEqual(len(self.calls), 2)

    def test_a_paused_run_is_stopped_without_asking_and_keeps_its_cost(self):
        entered, go = threading.Event(), threading.Event()
        self.answers['one'] = lambda kwargs: (entered.set(), go.wait(WAIT), iter([piece('Spring.'), done(9, 3)]))[2]
        task = self.send(rounds=2)
        self.assertTrue(entered.wait(WAIT))
        self.engine.pause({'taskId': task['id']})
        go.set()
        self.reach(task['id'], rec.INPUT_REQUIRED)
        self.engine.cancel_task({'id': task['id']})
        self.reach(task['id'], rec.CANCELED)
        self.assertEqual(len(self.calls), 1)
        run = self.run_of(task['id'])
        spent = [ev.token_usage('ollama', 'one', 9, 3)]
        # The stop's own stretch used nothing, and wipes nothing of what the run used.
        self.assertEqual((run['status'], run['usage']), ('stopped', spent))
        self.assertNotIn('usage', self.stored(task['id'])[-1][1])
        self.assertEqual(self.db.runs.get_run(task['id'])['usage'], spent)
        made = store_reads.export_snapshot(self.storage, task['contextId'])
        self.assertEqual((made['run']['usage'], made['conversations'][0]['usage']), (spent, spent))
        self.assertEqual(self.conversation(task['contextId'])['usage'], spent)

    def test_an_answer_that_abandons_the_pause_or_the_retry_ends_the_run_stopped(self):
        from src.engine.errors import EngineError as Refused
        self.answers['two'] = lambda kwargs: (_ for _ in ()).throw(ProviderError('Down'))
        for asked in ('pause', 'retry'):
            with self.subTest(asked=asked):
                self.calls.clear()
                if asked == 'pause':
                    entered, go = threading.Event(), threading.Event()
                    self.answers['one'] = lambda kwargs: (entered.set(), go.wait(WAIT), iter([piece('A.'), done()]))[2]
                    task = self.send(rounds=2)
                    self.assertTrue(entered.wait(WAIT))
                    self.engine.pause({'taskId': task['id']})
                    go.set()
                else:
                    self.answers.pop('one', None)
                    task = self.send(rounds=1)
                self.reach(task['id'], rec.INPUT_REQUIRED)
                asked_before = len(self.calls)
                self.go_on(task['id'], status=ev.CANCELLED)
                self.reach(task['id'], rec.CANCELED)
                self.assertEqual(len(self.calls), asked_before)
                self.assertEqual(self.run_of(task['id'])['status'], 'stopped')
                self.assertWellFormed(task['id'])
                with self.assertRaises(Refused):
                    self.engine.send(steer_params(task['id'], task['contextId'], 'After it ended.'))

    def test_a_pause_before_the_first_turn_asks_nothing(self):
        from src import model_conversation
        checked, go = threading.Event(), threading.Event()
        check = model_conversation.validate_participants

        def slow(*args):
            checked.set()
            go.wait(WAIT)
            return check(*args)
        with patch.object(model_conversation, 'validate_participants', slow):
            task = self.send()
            self.assertTrue(checked.wait(WAIT))
            self.engine.pause({'taskId': task['id']})
            go.set()
            self.reach(task['id'], rec.INPUT_REQUIRED)
        self.assertEqual(self.calls, [])
        self.assertEqual(self.types(task['id']), [ev.RUN_STARTED, ev.RUN_FINISHED])

    def test_what_the_person_sends_a_working_run_is_given_to_both_from_the_next_turn(self):
        entered, go = threading.Event(), threading.Event()
        self.answers['one'] = lambda kwargs: (entered.set(), go.wait(WAIT), iter([piece('A says.'), done()]))[2]
        task = self.send(rounds=1)
        self.assertTrue(entered.wait(WAIT))
        sent = self.engine.send(steer_params(task['id'], task['contextId'], 'Talk about winter.'))
        self.assertEqual(sent['id'], task['id'])
        # Only text, and not to a run that waits or has ended.
        message = steer_params(task['id'], task['contextId'], 'x')
        message['message']['parts'] = [rec.data_part({'x': 1})]
        with self.assertRaises(ContentTypeNotSupportedError):
            self.engine.send(message)
        go.set()
        self.reach(task['id'], rec.COMPLETED)
        self.assertEqual(self.calls[1][1]['messages'], [{'role': 'user', 'content': 'A says.'},
                                                        {'role': 'user', 'content': 'Talk about winter.'}])
        self.assertEqual(self.run_of(task['id'])['steered'], ['Talk about winter.'])
        with self.assertRaises(UnsupportedOperationError):
            self.engine.send(steer_params(task['id'], task['contextId'], 'Too late.'))
        # While paused, a message is refused: the pause is answered first.
        entered.clear()
        go.clear()
        task = self.send(rounds=2)
        self.assertTrue(entered.wait(WAIT))
        self.engine.pause({'taskId': task['id']})
        go.set()
        self.reach(task['id'], rec.INPUT_REQUIRED)
        with self.assertRaises(InvalidParamsError):
            self.engine.send(steer_params(task['id'], task['contextId'], 'While paused.'))
        self.engine.cancel_task({'id': task['id']})
        self.reach(task['id'], rec.CANCELED)
        self.assertNotIn('While paused.', json.dumps(self.stored(task['id'])))

    def test_a_message_taken_is_never_lost_whatever_ends_the_stretch(self):
        """Sent as the last turn is said, as a turn fails, and with a pause: each is in the log before the
        stretch's end, given to the models from the next turn, and exported where it was taken."""
        for ending in ('finish', 'retry', 'pause'):
            with self.subTest(ending=ending):
                self.calls.clear()
                entered, go = threading.Event(), threading.Event()
                failing = [ending == 'retry']

                def two(kwargs, failing=failing, entered=entered, go=go):
                    entered.set()
                    go.wait(WAIT)
                    if failing[0]:
                        failing[0] = False
                        raise ProviderError('Down')
                    return iter([piece('B.'), done()])
                self.answers['two'] = two
                task = self.send(rounds=1 if ending != 'pause' else 2)
                self.assertTrue(entered.wait(WAIT))
                self.engine.send(steer_params(task['id'], task['contextId'], f'Said at {ending}.'))
                if ending == 'pause':
                    self.engine.pause({'taskId': task['id']})
                go.set()
                ended = self.reach(task['id'], rec.COMPLETED, rec.INPUT_REQUIRED)
                events = [event for _s, event in self.stored(task['id'])]
                taken = next(index for index, event in enumerate(events)
                             if event['type'] == ev.TEXT_MESSAGE_START and event['role'] == 'user')
                first_end = next(index for index, event in enumerate(events) if event['type'] == ev.RUN_FINISHED)
                self.assertLess(taken, first_end)
                self.assertEqual(self.run_of(task['id'])['steered'], [f'Said at {ending}.'])
                if ending != 'finish':
                    self.assertEqual(ended['status']['state'], rec.INPUT_REQUIRED)
                    self.go_on(task['id'], {'optionId': 'retry'} if ending == 'retry' else None)
                    self.reach(task['id'], rec.COMPLETED)
                    # The next turn is sent it, after what was said before it was taken.
                    self.assertEqual(self.calls[2][1]['messages'][-1], {'role': 'user', 'content': f'Said at {ending}.'})
                else:
                    self.assertEqual(ended['status']['state'], rec.COMPLETED)
                made = store_reads.export_snapshot(self.storage, task['contextId'])
                order = [m['content'] for m in made['messages'] if m['content']][:4]
                if ending == 'retry':  # taken as the turn failed, before it was asked again
                    self.assertEqual(order, [PROMPT, 'answer one', 'Said at retry.', 'B.'])
                else:  # taken after the turn it was sent during
                    self.assertEqual(order, [PROMPT, 'answer one', 'B.', f'Said at {ending}.'])

    def test_a_failed_turn_is_kept_left_out_and_retried_by_an_answer(self):
        attempts = iter([ProviderError('Connection refused'), [piece('   '), done()], [piece('B, at last.'), done(4, 2)]])

        def flaky(kwargs):
            outcome = next(attempts)
            if isinstance(outcome, Exception):
                yield piece('Half')
                raise outcome
            yield from outcome
        self.answers['two'] = flaky
        task = self.reach(self.send(rounds=1)['id'], rec.INPUT_REQUIRED)
        self.assertEqual(task['status']['message']['parts'][0]['text'], 'Connection refused')
        run = self.run_of(task['id'])
        self.assertEqual((run['status'], run['retry'], run['next_turn'], run['attempt']), ('paused', True, 1, 2))
        interrupt, = self.asked(task['id'])
        self.assertEqual((interrupt['reason'], interrupt.get('expiresAt'), interrupt['metadata'][ev.TUREEN]['options'][0]['name']),
                         (ev.PAUSED, None, 'Retry turn'))
        self.go_on(task['id'], {'optionId': 'retry'})
        task = self.reach(task['id'], rec.INPUT_REQUIRED)
        # An answer with no text is no answer: the turn is not handed on.
        self.assertEqual(task['status']['message']['parts'][0]['text'],
                         'The model returned no usable text answer. Retry this turn.')
        self.go_on(task['id'], {'optionId': 'retry'})
        task = self.reach(task['id'], rec.COMPLETED)
        self.assertEqual(self.turns(task['id']), [(0, 0, 1, 'complete', 'answer one'), (1, 1, 1, 'failed', 'Half'),
                                                   (1, 1, 2, 'failed', '   '), (1, 1, 3, 'complete', 'B, at last.')])
        # Each attempt was sent what the one before was: the failed ones are not in it.
        self.assertEqual([kwargs['messages'] for _host, kwargs in self.calls[1:]],
                         [[{'role': 'user', 'content': 'answer one'}]] * 3)
        failed = self.run_of(task['id'])['turns'][1]
        self.assertEqual(failed['error'], 'Connection refused')
        self.assertEqual([e['stepName'] for _s, e in self.stored(task['id']) if e['type'] == ev.STEP_STARTED],
                         ['turn-1', 'turn-2', 'turn-2', 'turn-2'])
        self.assertWellFormed(task['id'])

    def test_a_turn_the_model_declined_fails_in_its_words_and_is_retried_by_hand(self):
        # WP-245: a turn has no code; it fails as any turn does, in the provider's words, what it said kept.
        for before, text, words in (((), '', DECLINED), ((carrying('', 'Hmm.'), carrying('Part')), 'Part',
                                                        DECLINED_PLAIN)):
            with self.subTest(text=text):
                asked = len(self.calls)
                attempts = iter([declined(*before, message=words), lambda kwargs: iter([piece('B.'), done()])])
                self.answers['two'] = lambda kwargs: next(attempts)(kwargs)
                task = self.reach(self.send(rounds=1)['id'], rec.INPUT_REQUIRED)
                self.assertEqual(task['status']['message']['parts'][0]['text'], words)
                self.assertEqual(len(self.calls), asked + 2)  # not asked again by itself
                failed = self.run_of(task['id'])['turns'][1]
                self.assertEqual((failed['status'], failed['error'], failed['text']), ('failed', words, text))
                self.assertEqual(self.stored_of(task['id'], ev.REASONING_ENCRYPTED_VALUE), [])
                self.go_on(task['id'], {'optionId': 'retry'})
                task = self.reach(task['id'], rec.COMPLETED)
                self.assertEqual(self.turns(task['id'])[1:], [(1, 1, 1, 'failed', text), (1, 1, 2, 'complete', 'B.')])
                self.assertWellFormed(task['id'])

    def test_a_turn_another_model_answered_names_it_in_its_figures(self):
        self.answers['two'] = lambda kwargs: iter([piece('B.'), dict(done(9, 4), answered_by='claude-sonnet-5')])
        task = self.reach(self.send(rounds=1)['id'], rec.COMPLETED)
        one, two = self.run_of(task['id'])['turns']
        self.assertEqual(two['metrics'], {'prompt_eval_count': 9, 'eval_count': 4, 'answered_by': 'claude-sonnet-5'})
        self.assertNotIn('answered_by', one['metrics'] or {})

    def test_a_turn_cut_off_as_it_reasoned_fails_with_words_that_say_why(self):
        # WP-241: the stored run's second turn, replayed; the turn fails as any with no answer, and is retried by hand.
        attempts = iter([[piece('', REPLAYED), dict(done(4, 900), done_reason='length')], [piece('B.'), done()]])
        self.answers['two'] = lambda kwargs: iter(next(attempts))
        task = self.reach(self.send(rounds=1, people=self.people(thinking=True))['id'], rec.INPUT_REQUIRED)
        words = HOST_CUT_WORDS + AS_TEXT
        self.assertEqual(task['status']['message']['parts'][0]['text'], words)
        self.assertEqual(len(self.calls), 2)  # not asked again by itself
        failed = self.run_of(task['id'])['turns'][1]
        self.assertEqual((failed['status'], failed['error'], failed['done_reason']), ('failed', words, 'length'))
        self.go_on(task['id'], {'optionId': 'retry'})
        task = self.reach(task['id'], rec.COMPLETED)
        self.assertEqual(self.turns(task['id']), [(0, 0, 1, 'complete', 'answer one'), (1, 1, 1, 'failed', ''),
                                                   (1, 1, 2, 'complete', 'B.')])
        # With the cap the tab named, the words name it.
        self.answers['two'] = lambda kwargs: iter([piece('', 'Hmm.'), dict(done(4, 64), done_reason='length')])
        task = self.reach(self.send(rounds=1, people=self.people(options={'num_predict': 64}))['id'],
                          rec.INPUT_REQUIRED)
        self.assertEqual(task['status']['message']['parts'][0]['text'],
                         'The reply was cut off at its length limit of 64 tokens while the model was still reasoning, '
                         'so it gave no answer. Raise Maximum output tokens, or turn thinking off.')
        self.assertWellFormed(task['id'])

    def test_a_stop_mid_stream_keeps_the_text_and_what_was_spent(self):
        entered = threading.Event()
        self.answers['two'] = waiting(entered, [piece('', 'Hmm. '), piece('Autu')])
        self.answers['one'] = lambda kwargs: iter([piece('Spring.'), done(9, 3)])
        task = self.send(rounds=2)
        self.assertTrue(entered.wait(WAIT))
        self.assertEqual(self.busy(), [False, True])
        self.engine.cancel_task({'id': task['id']})
        task = self.reach(task['id'], rec.CANCELED)
        until(lambda: self.busy() == [False, False])
        self.assertWellFormed(task['id'])
        run = self.run_of(task['id'])
        self.assertEqual(run['status'], 'stopped')
        self.assertEqual(self.turns(task['id']), [(0, 0, 1, 'complete', 'Spring.'), (1, 1, 1, 'stopped', 'Autu')])
        self.assertEqual(run['turns'][1]['thinking'], 'Hmm. ')
        closing = self.stored(task['id'])[-1][1]
        self.assertEqual((closing['outcome'], closing['usage']), (ev.cancelled(), [ev.token_usage('ollama', 'one', 9, 3)]))
        self.assertEqual([m['content'] for m in self.db.runs.context_messages(task['contextId'])],
                         [PROMPT, 'Spring.', 'Autu'])

    def test_a_stop_that_comes_with_a_last_chunk_keeps_what_the_turn_cost(self):
        """Two windows, each held open by a gate: a stop that has closed the run before the answer's hold is
        taken, and one that waits for the hold and closes the run as it is left. Either way the run keeps what
        the turn cost; in the second the answer is written whole."""
        holding = RunContext.holding
        for window in ('before the hold', 'as the hold is left'):
            with self.subTest(window=window):
                stopped = []

                @contextlib.contextmanager
                def gated(context, window=window, stopped=stopped):
                    if window == 'before the hold' and not stopped:
                        stopped.append(self.engine.cancel_task({'id': context.task_id}))
                        with holding(context):
                            yield
                        return
                    with holding(context):
                        yield
                        if not stopped:
                            run = self.engine._runs[context.task_id]
                            stopped.append(test_engine.in_thread(self.engine.cancel_task, {'id': context.task_id}))
                            until(run.stop.is_set)  # the stop is asked, and waits for the hold
                self.answers['one'] = lambda kwargs: iter([piece('Spring'), dict(done(12, 5), message={'content': '.'})])
                with patch.object(RunContext, 'holding', gated):
                    task = self.reach(self.send(rounds=2)['id'], rec.CANCELED)
                spent = [ev.token_usage('ollama', 'one', 12, 5)]
                self.assertEqual(self.stored(task['id'])[-1][1]['usage'], spent)
                self.assertEqual(self.db.runs.get_run(task['id'])['usage'], spent)
                self.assertEqual(self.run_of(task['id'])['usage'], spent)
                self.assertEqual(len(self.calls), 1)
                self.assertNotIn(ev.STEP_STARTED, self.types(task['id'])[3:])
                self.assertWellFormed(task['id'])
                if window == 'before the hold':
                    # What came with the last chunk came after the stop: the text so far is kept, the rest is not.
                    self.assertEqual(self.turns(task['id']), [(0, 0, 1, 'stopped', 'Spring')])
                else:
                    (thread, outcome), = stopped
                    self.assertEqual(test_engine.joined(thread, outcome)['status']['state'], rec.CANCELED)
                    self.assertEqual(self.turns(task['id']), [(0, 0, 1, 'complete', 'Spring.')])
                    ended, = [e for _s, e in self.stored(task['id']) if e['type'] == ev.TEXT_MESSAGE_END]
                    self.assertEqual(ended['metadata'][ev.TUREEN]['usage'], spent[0])
                self.calls.clear()

    def test_usage_is_each_turns_and_totalled_by_model(self):
        # What was read from a cache and written to one within the prompt's count; a count above it is left out.
        self.answers.update(one=lambda kwargs: iter([piece('A.'), done(10, 2, 4, 1)]),
                            two=lambda kwargs: iter([piece('B.'), done(8, 3, written=9)]))
        task = self.reach(self.send(rounds=2)['id'], rec.COMPLETED)
        expected = [ev.token_usage('ollama', 'one', 20, 4, cached_input_tokens=8, cache_write_input_tokens=2),
                    ev.token_usage('ollama', 'two', 16, 6)]
        self.assertEqual(self.stored(task['id'])[-1][1]['usage'], expected)
        self.assertEqual(self.run_of(task['id'])['usage'], expected)
        self.assertEqual([t['usage'] for t in self.run_of(task['id'])['turns']],
                         [ev.token_usage('ollama', 'one', 10, 2, cached_input_tokens=4, cache_write_input_tokens=1),
                          ev.token_usage('ollama', 'two', 8, 3)] * 2)
        self.assertEqual(total_usage([None]), None)

    def test_reasoning_is_streamed_apart_from_the_answer(self):
        self.answers['one'] = lambda kwargs: iter([piece('', 'The sky '), piece('', 'is blue. '), piece('Blue.'), done()])
        task = self.reach(self.send(rounds=1, people=self.people(thinking=True))['id'], rec.COMPLETED)
        self.assertEqual(self.calls[0][1]['thinking'], True)
        first, second = self.run_of(task['id'])['turns']
        self.assertEqual((first['thinking'], first['text'], second['thinking']), ('The sky is blue. ', 'Blue.', ''))
        self.assertWellFormed(task['id'])

    def test_two_runs_in_a_session_are_in_order_and_each_its_own_conversation(self):
        first = self.reach(self.send('First topic.', rounds=1)['id'], rec.COMPLETED)
        second = self.reach(self.send('Second topic.', rounds=1, context_id=first['contextId'])['id'], rec.COMPLETED)
        runs, before = self.db.runs.read_session(first['contextId'])
        self.assertEqual(([run['id'] for run in runs], before), ([first['id'], second['id']], None))
        self.assertEqual([run_from_tree(r.tree(), i)['prompt'] for i, r in enumerate(SessionReader.fold(runs))],
                         ['First topic.', 'Second topic.'])
        # The second is sent nothing of the first.
        self.assertEqual(self.calls[2][1]['messages'], [{'role': 'user', 'content': 'Second topic.'}])
        made = store_reads.export_snapshot(self.storage, first['contextId'])
        self.assertEqual([(m['role'], m['content']) for m in made['messages']],
                         [('user', 'First topic.'), ('assistant', 'answer one'), ('assistant', 'answer two'),
                          ('user', 'Second topic.'), ('assistant', 'answer one'), ('assistant', 'answer two')])

    def test_the_derived_rows_are_what_search_and_export_need(self):
        self.answers.update(one=lambda kwargs: iter([piece('Spring has cherry blossom.'), done(9, 3)]),
                            two=lambda kwargs: iter([piece('Autumn has maple leaves.'), done()]))
        task = self.reach(self.send('Name the best season\nfor walking', rounds=1)['id'], rec.COMPLETED)
        session = task['contextId']
        user, one, two = self.db.runs.context_messages(session)
        self.assertEqual([(m['role'], m['name'], m['content']) for m in (user, one, two)],
                         [('user', None, 'Name the best season\nfor walking'), ('assistant', 'A', 'Spring has cherry blossom.'),
                          ('assistant', 'B', 'Autumn has maple leaves.')])
        run = self.run_of(task['id'])
        self.assertEqual(run['messages'], [user['uid']])
        self.assertEqual([t['message_id'] for t in run['turns']], [one['uid'], two['uid']])
        modes = dict(kinds=('conversation',), modes=('conversation',))
        for query, uid in (('walki', user['uid']), ('blossom', one['uid']), ('maple', two['uid'])):
            with self.subTest(query=query):
                found = store_reads.sidebar_snapshot(self.storage, query, **modes)['groups']['conversation']
                self.assertEqual([(row['id'], row['match_uid'], row['kind']) for row in found],
                                 [(session, uid, 'conversation')])
        self.assertEqual(store_reads.conversation_page(self.storage, session)['kind'], 'conversation')
        self.assertEqual(store_reads.get_chat(self.storage, session)['kind'], 'conversation')
        made = store_reads.export_snapshot(self.storage, session)
        self.assertEqual(made, snapshot(self.db.runs.get_session(session), self.db.runs.read_session(session)[0],
                                        None, lambda host_id: dict(test_engine.HOSTS)[host_id]))
        text = export_markdown(made)
        self.assertTrue(text.startswith('# Name the best season\n\nRounds: 1\n\nStatus: complete\n\n## Model A\n\none — Local'))
        self.assertIn('## Round 1 · Model A · Attempt 1 · one\n\nSpring has cherry blossom.\n', text)
        self.assertIn('## Round 1 · Model B · Attempt 1 · two\n\nAutumn has maple leaves.\n', text)
        exported = json.loads(export_json(made))['conversation']
        self.assertEqual(exported['messages'][1]['api_details']['host_name'], 'Local')
        self.assertEqual(exported['messages'][1]['response_metadata']['metrics']['eval_count'], 3)
        # Renamed, pinned and deleted through the seam: its rows and search entries go with it.
        store_reads.update_title(self.storage, session, 'Renamed seasons').result()
        self.assertEqual(store_reads.get_chat(self.storage, session)['title'], 'Renamed seasons')
        store_reads.update_chat_pinned(self.storage, session, True).result()
        self.assertEqual(store_reads.sidebar_snapshot(self.storage, kinds=('conversation',))['groups']['pinned'][0]['id'], session)
        self.assertIn(session, store_reads.listed_sessions(self.storage).result())
        self.engine.delete_session({'contextId': session})
        self.assertIsNone(store_reads.get_chat(self.storage, session))
        self.assertEqual(self.db.runs.context_messages(session), [])
        self.assertEqual(store_reads.sidebar_snapshot(self.storage, 'maple')['groups']['conversation'], [])

    def test_a_paused_run_and_a_working_one_are_deleted_by_the_engine(self):
        entered, go = threading.Event(), threading.Event()

        def blocked(kwargs):
            entered.set()
            go.wait(WAIT)  # answers only after the delete
            yield piece('Too late.')
            yield done(3, 3)
        self.answers['one'] = blocked
        working = self.send(rounds=1)
        self.assertTrue(entered.wait(WAIT))
        self.answers['three'] = lambda kwargs: iter([piece('x'), done()])
        self.answers['two'] = lambda kwargs: (_ for _ in ()).throw(ProviderError('Down'))
        paused = self.reach(self.send(rounds=1, models=('three', 'two'))['id'], rec.INPUT_REQUIRED)
        for task in (working, paused):
            self.assertEqual(self.engine.delete_session({'contextId': task['contextId']}), {'deleted': True})
            self.assertIsNone(store_reads.get_chat(self.storage, task['contextId']))
        go.set()
        until(lambda: self.context.services.models.active == {} and self.engine.idle)
        # The model that answered after the delete brought nothing back.
        for task in (working, paused):
            self.assertIsNone(self.db.runs.get_run(task['id']))
            self.assertIsNone(self.db.runs.get_session(task['contextId']))
            self.assertEqual(self.db.runs.context_messages(task['contextId']), [])
        self.assertEqual(self.db.runs.list_runs()[1], 0)
        self.assertEqual(store_reads.sidebar_snapshot(self.storage, 'late')['groups']['conversation'], [])

    def test_a_models_is_busy_only_while_it_answers(self):
        seen = []

        def answering(model):
            def chat(kwargs):
                seen.append((model, self.busy()))
                yield piece(model)
                yield done()
            return chat
        self.answers.update(one=answering('one'), two=answering('two'))
        self.reach(self.send(rounds=1)['id'], rec.COMPLETED)
        self.assertEqual(seen, [('one', [True, False]), ('two', [False, True])])
        until(lambda: self.context.services.models.active == {})
        # And none is held after a failure or a stop.
        self.answers['two'] = lambda kwargs: (_ for _ in ()).throw(ProviderError('Down'))
        task = self.reach(self.send(rounds=1)['id'], rec.INPUT_REQUIRED)
        until(lambda: self.context.services.models.active == {})
        self.engine.cancel_task({'id': task['id']})
        self.reach(task['id'], rec.CANCELED)

    def test_a_reader_joining_mid_stream_sees_what_a_replay_does(self):
        said, go = threading.Event(), threading.Event()

        def gated(kwargs):
            yield piece('', 'Hmm. ')
            yield piece('Spring')
            said.set()
            go.wait(WAIT)
            yield piece(' wins.')
            yield done(2, 2)
        self.answers['two'] = gated
        task = self.send(rounds=1)
        self.assertTrue(said.wait(WAIT))
        follower = Follower(self.engine, task['id']).start()
        until(lambda: [(t['thinking'], t['text']) for t in run_from_tree(follower.reader.tree())['turns']] ==
              [('', 'answer one'), ('Hmm. ', 'Spring')], message='The reader did not see the text so far')
        go.set()
        self.reach(task['id'], *rec.TERMINAL)
        self.assertEqual(follower.wait(WAIT), Follower.FINISHED)
        replayed, = SessionReader.fold([self.db.runs.get_run(task['id']) | {'events': self.db.runs.read_events(task['id'])}])
        self.assertEqual(follower.reader.tree(), replayed.tree())
        self.assertEqual([t['text'] for t in run_from_tree(follower.reader.tree())['turns']], ['answer one', 'Spring wins.'])


class CarryingOnTests(ConversationCase):
    """A retry while a host is still down, what a participant is sent once a pause is answered, and a
    conversation that ended before its last round continued by a new run of its session."""

    def test_a_retry_while_the_host_is_down_waits_again_and_carries_on_once_it_is_back(self):
        attempts = iter([ProviderError('Connection refused'), [piece('B, at last.'), done()]])

        def flaky(kwargs):
            outcome = next(attempts)
            if isinstance(outcome, Exception):
                raise outcome
            return iter(outcome)
        self.answers['two'] = flaky
        task = self.reach(self.send(rounds=1)['id'], rec.INPUT_REQUIRED)
        down = [True]

        def listed(connection):
            if down[0]:
                raise ProviderError('The host cannot be reached.')
            return [(name, None) for name in LISTED]
        self.listed = listed
        self.go_on(task['id'], {'optionId': 'retry'})
        until(lambda: len([e for _s, e in self.stored(task['id']) if e['type'] == ev.RUN_FINISHED]) == 2)
        task = self.reach(task['id'], rec.INPUT_REQUIRED)
        self.assertEqual(task['status']['message']['parts'][0]['text'], 'The host cannot be reached.')
        run = self.run_of(task['id'])
        self.assertEqual((run['status'], run['retry'], run['next_turn']), ('paused', True, 1))
        interrupt, = self.asked(task['id'])
        self.assertEqual(interrupt['metadata'][ev.TUREEN]['options'][0]['optionId'], 'retry')
        self.assertEqual(len(self.calls), 2)
        down[0] = False
        self.go_on(task['id'], {'optionId': 'retry'})
        self.reach(task['id'], rec.COMPLETED)
        self.assertEqual(self.turns(task['id']), [(0, 0, 1, 'complete', 'answer one'), (1, 1, 1, 'failed', ''),
                                                   (1, 1, 2, 'complete', 'B, at last.')])

    def test_a_message_taken_after_a_pause_before_the_first_turn_is_said_once(self):
        """Started, paused at once, resumed, then told something before the first turn: each participant is sent
        exactly what is printed here, nothing twice."""
        checks, checked, go = gated_checks()
        with checks:
            task = self.send()
            self.assertTrue(checked.wait(WAIT))
            checked.clear()
            self.engine.pause({'taskId': task['id']})
            go.set()
            self.reach(task['id'], rec.INPUT_REQUIRED)
            self.go_on(task['id'])
            self.assertTrue(checked.wait(WAIT))
            self.engine.send(steer_params(task['id'], task['contextId'], 'Keep it short.'))
            go.set()
            self.reach(task['id'], rec.COMPLETED)
        sent = [(kwargs['model'], kwargs['messages']) for _host, kwargs in self.calls]
        print('\nWhat each participant was sent:', json.dumps(sent, indent=1))
        self.assertEqual(sent, [
            ('one', [{'role': 'user', 'content': PROMPT}, {'role': 'user', 'content': 'Keep it short.'}]),
            ('two', [{'role': 'user', 'content': 'Keep it short.'}, {'role': 'user', 'content': 'answer one'}]),
            ('one', [{'role': 'user', 'content': PROMPT}, {'role': 'user', 'content': 'Keep it short.'},
                     {'role': 'assistant', 'content': 'answer one'}, {'role': 'user', 'content': 'answer two'}]),
            ('two', [{'role': 'user', 'content': 'Keep it short.'}, {'role': 'user', 'content': 'answer one'},
                     {'role': 'assistant', 'content': 'answer two'}, {'role': 'user', 'content': 'answer one'}])])
        users = [e for _s, e in self.stored(task['id']) if e['type'] == ev.TEXT_MESSAGE_START and e['role'] == 'user']
        self.assertEqual(len(users), 1)
        self.assertEqual(self.run_of(task['id'])['steered'], ['Keep it short.'])

    def test_a_conversation_stopped_mid_turn_is_continued_by_a_new_run_from_the_cut_turn(self):
        entered = threading.Event()
        self.answers['two'] = waiting(entered, [piece('Autu')])
        self.answers['one'] = lambda kwargs: iter([piece('Spring.'), done(9, 3)])
        first = self.send(rounds=2)
        self.assertTrue(entered.wait(WAIT))
        self.engine.cancel_task({'id': first['id']})
        self.reach(first['id'], rec.CANCELED)
        until(lambda: self.context.services.models.active == {})
        made = self.conversation(first['contextId'])
        self.assertEqual((made['status'], made['continued'], made['next_turn'], made['attempt']), ('stopped', True, 1, 2))
        self.answers['two'] = lambda kwargs: iter([piece('Autumn.'), done(4, 1)])
        second = self.go_on_from(first['id'])
        self.assertEqual(second['contextId'], first['contextId'])
        self.assertNotEqual(second['id'], first['id'])
        self.reach(second['id'], rec.COMPLETED)
        message = self.db.runs.read_changes(second['id'])[1][2]['messageUpdate']['message']
        self.assertEqual(message['referenceTaskIds'], [first['id']])
        self.assertEqual(self.db.runs.get_run(second['id'])['request']['continues'], first['id'])
        # The cut turn is asked again, sent what was said before it and not its partial text.
        self.assertEqual(self.calls[2][1]['messages'], [{'role': 'user', 'content': 'Spring.'}])
        self.assertEqual(self.all_turns(first['contextId']), [
            (0, 0, 0, 1, 'complete', 'Spring.'), (0, 1, 1, 1, 'stopped', 'Autu'), (1, 1, 1, 2, 'complete', 'Autumn.'),
            (1, 2, 0, 1, 'complete', 'Spring.'), (1, 3, 1, 1, 'complete', 'Autumn.')])
        self.assertEqual([e['stepName'] for _s, e in self.stored(second['id']) if e['type'] == ev.STEP_STARTED],
                         ['turn-2', 'turn-3', 'turn-4'])
        made = self.conversation(first['contextId'])
        self.assertEqual((made['status'], made['continued'], made['next_turn'], made['prompt']),
                         ('complete', False, 4, PROMPT))
        # One conversation's totals across its runs, in its export and for its summary.
        total = [ev.token_usage('ollama', 'one', 18, 6), ev.token_usage('ollama', 'two', 8, 2)]
        self.assertEqual(made['usage'], total)
        exported = store_reads.export_snapshot(self.storage, first['contextId'])
        self.assertEqual(exported['run'], {'status': 'complete', 'usage': total})
        self.assertEqual([c['usage'] for c in exported['conversations']],
                         [[ev.token_usage('ollama', 'one', 9, 3)],
                          [ev.token_usage('ollama', 'two', 8, 2), ev.token_usage('ollama', 'one', 9, 3)]])
        # The cut turn is in the export and in search; the message that asked to go on is neither.
        self.assertEqual([(m['role'], m['content']) for m in exported['messages']],
                         [('user', PROMPT), ('assistant', 'Spring.'), ('assistant', 'Autu'), ('assistant', 'Autumn.'),
                          ('assistant', 'Spring.'), ('assistant', 'Autumn.')])
        self.assertEqual(exported['messages'][2]['response_metadata']['status'], 'stopped')
        found = store_reads.sidebar_snapshot(self.storage, 'autu', kinds=('conversation',),
                                              modes=('conversation',))['groups']['conversation']
        self.assertEqual([row['id'] for row in found], [first['contextId']])
        # A finished conversation is not continued again.
        self.assertFalse(self.conversation(first['contextId'])['continued'])

    def test_a_conversation_the_engine_stopped_as_it_worked_is_continued_after_the_restart(self):
        entered = threading.Event()
        self.answers['one'] = waiting(entered, [piece('Half')])
        task = self.send(rounds=1)
        self.assertTrue(entered.wait(WAIT))
        self.restart()  # the engine stops it, keeping what was said
        self.assertEqual(self.state(task['id']), rec.CANCELED)
        self.assertTrue(self.conversation(task['contextId'])['continued'])
        self.answers.pop('one')
        second = self.reach(self.go_on_from(task['id'])['id'], rec.COMPLETED)
        self.assertEqual(self.all_turns(task['contextId']), [
            (0, 0, 0, 1, 'stopped', 'Half'), (1, 0, 0, 2, 'complete', 'answer one'), (1, 1, 1, 1, 'complete', 'answer two')])
        self.assertEqual(second['contextId'], task['contextId'])

    def test_a_conversation_continued_twice_goes_on_from_each(self):
        entered = threading.Event()
        cut = {2, 4}  # the second and the fourth call are stopped as they are answered

        def chat(kwargs):
            number = len(self.calls)
            if number in cut:
                yield from waiting(entered, [piece('cut')])(kwargs)
                return
            yield piece(f"{kwargs['model']} {number}")
            yield done(1, 1)
        self.answers.update(one=chat, two=chat)
        runs = []
        for _stop in cut:
            entered.clear()
            task = self.send(rounds=2) if not runs else self.go_on_from(runs[-1])
            runs.append(task['id'])
            self.assertTrue(entered.wait(WAIT))
            self.engine.cancel_task({'id': task['id']})
            self.reach(task['id'], rec.CANCELED)
            until(lambda: self.context.services.models.active == {})
        last = self.reach(self.go_on_from(runs[-1])['id'], rec.COMPLETED)
        self.assertEqual(self.db.runs.get_run(last['id'])['request']['continues'], runs[1])
        self.assertEqual(self.db.runs.get_run(runs[1])['request']['continues'], runs[0])
        self.assertEqual(self.all_turns(last['contextId']), [
            (0, 0, 0, 1, 'complete', 'one 1'), (0, 1, 1, 1, 'stopped', 'cut'),
            (1, 1, 1, 2, 'complete', 'two 3'), (1, 2, 0, 1, 'stopped', 'cut'),
            (2, 2, 0, 2, 'complete', 'one 5'), (2, 3, 1, 1, 'complete', 'two 6')])
        self.assertEqual(self.conversation(last['contextId'])['status'], 'complete')
        # The last turn was sent everything said in the runs before it, and none of what was cut.
        self.assertEqual(self.calls[-1][1]['messages'], [{'role': 'user', 'content': 'one 1'},
                                                         {'role': 'assistant', 'content': 'two 3'},
                                                         {'role': 'user', 'content': 'one 5'}])

    def test_a_run_continues_only_an_ended_conversation_of_its_own_session(self):
        other = self.reach(self.send(rounds=1)['id'], rec.COMPLETED)
        here = self.reach(self.send(rounds=1)['id'], rec.COMPLETED)
        record = self.db.runs.get_run(here['id'])['request']
        before = len(self.calls)
        for named, context_id in ((other['id'], here['contextId']), ('gone', here['contextId'])):
            with self.subTest(named=named):
                params = continue_params(record, named, context_id, 'Continue')
                task = self.reach(self.engine.send(params)['id'], *rec.TERMINAL)
                self.assertEqual((task['status']['state'], task['status']['message']['parts'][0]['text']),
                                 (rec.FAILED, 'Conversation no longer exists.'))
        # A record that continues a run its message does not name is refused alike.
        params = continue_params(record, here['id'], here['contextId'], 'Continue')
        del params['message']['referenceTaskIds']
        task = self.reach(self.engine.send(params)['id'], *rec.TERMINAL)
        self.assertEqual(task['status']['state'], rec.FAILED)
        self.assertEqual(len(self.calls), before)


class MessagesTests(unittest.TestCase):
    """What each participant is sent, from what was said, with no engine."""

    def test_alternation_roles_and_what_is_left_out(self):
        said = [{'role': 'user', 'text': 'Open.', 'opening': True},
                {'role': 'turn', 'turn': 0, 'participant': 0, 'attempt': 1, 'status': 'complete', 'text': 'a0'},
                {'role': 'turn', 'turn': 1, 'participant': 1, 'attempt': 1, 'status': 'failed', 'text': 'bad'},
                {'role': 'turn', 'turn': 1, 'participant': 1, 'attempt': 2, 'status': None, 'text': 'cut'},
                {'role': 'turn', 'turn': 1, 'participant': 1, 'attempt': 3, 'status': 'complete', 'text': 'b1'},
                {'role': 'user', 'text': 'Steer.', 'opening': False}]
        self.assertEqual(conversation_messages(said, 0, 'Sys A'), [
            {'role': 'system', 'content': 'Sys A'}, {'role': 'user', 'content': 'Open.'},
            {'role': 'assistant', 'content': 'a0'}, {'role': 'user', 'content': 'b1'},
            {'role': 'user', 'content': 'Steer.'}])
        self.assertEqual(conversation_messages(said, 1), [
            {'role': 'user', 'content': 'a0'}, {'role': 'assistant', 'content': 'b1'},
            {'role': 'user', 'content': 'Steer.'}])
        self.assertEqual(said_of({'kind': 'run', 'id': 'r', 'fields': {}, 'children': []}), [])


# A conversation left working when its process dies: the first turn streams a piece and waits.
CRASH = """
import sys, threading, time
from unittest.mock import patch
sys.path[:0] = [sys.argv[1], sys.argv[1] + '/tests']
from provider_fixture import provider_patch
from src.model_conversation import send_params
from src.records import ModelTarget, RequestSettings
from src.runtime import Runtime

def chat(host=None, **kwargs):
    yield dict(message={'content': 'Half'}, done=False)
    threading.Event().wait(60)
provider_patch('chat', side_effect=chat).start()
import runner_home
runner_home.skills_of_a_child()
runtime = Runtime(sys.argv[2]).start()
patch.object(runtime.context.services.catalog, 'models', return_value=[('one', None), ('two', None)]).start()
host = runtime.context.storage.get_all_hosts()[0]
people = [RequestSettings(ModelTarget(host['id'], None, model)) for model in ('one', 'two')]
task = runtime.engine.send(send_params(people, 2, 'Left working'))
print(task['id'], flush=True)
store = runtime.context.storage.db.runs
for _ in range(1000):
    if any(row['type'] == 'TEXT_MESSAGE_START' for row in store.read_events(task['id'])):
        break
    time.sleep(0.01)
print('waiting', flush=True)
threading.Event().wait(60)
"""


def crashed(folder):
    """The task id of a conversation left working in `folder` by a process that died during its first turn."""
    process = subprocess.Popen([sys.executable, '-c', CRASH, str(ROOT), folder], cwd=ROOT,
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    guard = threading.Timer(60, process.kill)
    guard.start()
    found = None
    try:
        for line in process.stdout:
            if kit.UUID.fullmatch(line.strip()):
                found = line.strip()
            elif found and line.strip() == 'waiting':
                break
        return found
    finally:
        process.kill()
        process.wait(10)
        guard.cancel()
        process.stdout.close()


class RestartTests(unittest.TestCase):
    def test_a_run_working_when_its_process_dies_is_failed_by_the_restart_and_continued(self):
        temp = tempfile.TemporaryDirectory(prefix='tureen-conversation-')
        self.addCleanup(temp.cleanup)
        task_id = crashed(temp.name)
        self.assertIsNotNone(task_id)
        runtime = Runtime(temp.name).start()
        self.addCleanup(runtime.stop)
        task = runtime.engine.get_task({'id': task_id})
        self.assertEqual(task['status']['state'], rec.FAILED)
        rows = runtime.context.storage.db.runs.read_events(task_id)
        self.assertEqual([row['type'] for row in rows][:3], [ev.RUN_STARTED, ev.STEP_STARTED, ev.TEXT_MESSAGE_START])
        self.assertEqual((rows[-1]['type'], rows[-1]['event']['code']), (ev.RUN_ERROR, 'interrupted'))
        reader, = SessionReader.fold([runtime.context.storage.db.runs.get_run(task_id) | {'events': rows}])
        run = run_from_tree(reader.tree())
        # What was open is closed as stopped; its text so far was not stored before the process died.
        self.assertEqual((run['status'], [t['status'] for t in run['turns']]), ('interrupted', ['stopped']))
        self.assertEqual(runtime.context.services.models.active, {})
        self.assertTrue(status_of([reader.tree()])['continued'])
        # Continued once the application is back: the cut turn is asked again, and the conversation ends.
        asked = []

        def chat(host=None, **kwargs):
            asked.append(kwargs['messages'])
            return iter([dict(message={'content': f'said {len(asked)}'}, done=True)])
        catalog = patch.object(runtime.context.services.catalog, 'models', return_value=[('one', None), ('two', None)])
        with provider_patch('chat', side_effect=chat), catalog:
            row = runtime.context.storage.db.runs.get_run(task_id)
            sent = runtime.engine.send(continue_params(row['request'], task_id, row['session_id'], 'Continue'))
            until(lambda: runtime.engine.get_task({'id': sent['id']})['status']['state'] in rec.TERMINAL)
        self.assertEqual(runtime.engine.get_task({'id': sent['id']})['status']['state'], rec.COMPLETED)
        self.assertEqual(asked, [[{'role': 'user', 'content': 'Left working'}],
                                 [{'role': 'user', 'content': 'said 1'}],
                                 [{'role': 'user', 'content': 'Left working'}, {'role': 'assistant', 'content': 'said 1'},
                                  {'role': 'user', 'content': 'said 2'}],
                                 [{'role': 'user', 'content': 'said 1'}, {'role': 'assistant', 'content': 'said 2'},
                                  {'role': 'user', 'content': 'said 3'}]])


class UpgradeTests(unittest.TestCase):
    def test_upgrade_from_version_11_goes_through_version_12_and_the_backup_keeps_the_chat(self):
        """Migration 12, which made the conversation tables before the move, still runs on an old database."""
        from legacy_schema import database_at, old_chat
        from src.database import DatabaseManager
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        path = temp.name + '/tureen.db'
        old = database_at(path, 11)
        with old._get_conn() as conn:
            old_chat(conn, 'chat', 'Kept', [dict(uid='existing', role='user', content='retained')])
            conn.commit()
        old.close()
        progress = []
        upgraded = DatabaseManager(path, progress=progress.append)
        self.addCleanup(upgraded.close)
        self.assertIn('Upgrading the database to version 12…', progress)
        with upgraded._get_conn() as conn:
            self.assertEqual(conn.execute('PRAGMA user_version').fetchone()[0], SCHEMA_VERSION)
            for table in ('model_conversation_runs', 'model_conversation_attempts'):
                self.assertIsNone(conn.execute('SELECT 1 FROM sqlite_master WHERE name=?', (table,)).fetchone())
        with sqlite3.connect(upgraded.backup_path) as backup:
            self.assertEqual(backup.execute('PRAGMA user_version').fetchone()[0], 11)
            self.assertEqual(backup.execute("SELECT content FROM messages WHERE uid='existing'").fetchone()[0], 'retained')


class KindTests(unittest.TestCase):
    def test_the_kind_is_the_applications_and_registered_by_the_runtime(self):
        self.assertIn(ConversationKind, APP_KINDS)
        self.assertEqual(ConversationKind.name, 'conversation')
        self.assertIn('conversation', rec.KINDS)


# The tests that cannot apply over the socket: the mark in each one's source, and why (see `engine_modes`).
EXCLUDED: dict = {}
engine_modes.over_socket(globals(), test_engine.EngineCase, EXCLUDED)


if __name__ == '__main__':
    unittest.main()
