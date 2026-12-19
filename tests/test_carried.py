"""What a provider wants back from a reply, kept unread and given back (WP-243): a part a reply carries is written as
`REASONING_ENCRYPTED_VALUE` on its message with the host, type and model that made it; `chat_run.context_of` gives it
back with its reply, and `providers.carried_for`, the one place, sends it only to that host, type and model, and not
past an agent's summary unless the type says so. A scripted host refuses a request where a part it made is missing or
changed: a chat of three turns, an agent's run with calls, a comparison's column, a model-to-model turn. A change of
model, of host and of type, a branch, and a provider whose type takes nothing back. What is carried is in no export,
search, tool's result or answer.

Tureen's notes to an agent's model (the nudge, the two cut-off notes, the stuck loop's warning) stay in every later
request at their place once sent, read from the log: across a restart and a later run of the session, and gone with
what a summary takes."""
import json
import unittest
from dataclasses import replace
from unittest.mock import patch

import engine_modes
import test_engine
from provider_fixture import CARRIED_LEAKS, CARRYING, CarryingProvider
from src.agent import context as contexts
from src.agent import loop, stuck
from src.agent import questions as model_questions
from src.agent import summary as summaries
from src.chat_run import NOTE, context_of, edit_params, regenerate_params
from src.engine import events as ev
from src.engine import records as rec
from src.engine.artifacts import read_whole
from src.engine.schema import validate_event
from src.model_conversation import conversation_messages
from src.providers import LOCAL_SERVER, Capabilities, OllamaProvider, ProviderError, RequestCancelled, carried_for
from src.providers import registry
from test_agent_cost import CostCase
from test_agent_stuck import calling
from test_agent_summary import SummaryCase, reading, summary
from test_chat_run import LoopCase, answering, bare, broken, call, cut_reply, done, piece, REPLAYED
from test_comparison_run import ComparisonCase
from test_mcp_client_questions import ACCEPTED_ANSWER, ASK, asking_calls, answers_in, lines_of
from test_mcp_client_stdio import SCRIPT
from test_mcp_runs import RunsCase
from test_mcp_tools import script_of
from test_model_conversation_run import ConversationCase

# Ollama as a type that takes back what it made, not past a summary; and past one too.
CARRY = replace(LOCAL_SERVER, carries_reasoning=True)
CARRY_ON = replace(CARRY, carries_past_summary=True)
# A host of another type that takes parts back (`provider_fixture.CarryingProvider`).
OTHER = ('c63f', 'Carrier')


def part(value, kind='thinking', call=None):
    """A part as a provider puts it on its chunk: `call` the place of a call among the chunk's tool calls."""
    made = {'value': value, 'type': kind}
    if call is not None:
        made['call'] = call
    return made


def sent(value, kind='thinking', call=None):
    """A part as the provider is sent it back."""
    return part(value, kind, call)


def carrying(text, *parts, calls=None, thinking='', last=None):
    """A reply that says `text` (with `calls`) and carries `parts` on its chunk."""
    chunk = piece(text, thinking, calls=calls)
    chunk['message']['carried'] = list(parts)
    return [chunk, last or done()]


def model_call(call_id, name='kit_read', **arguments):
    return {'id': call_id, 'function': {'name': name, 'arguments': arguments or {'key': 'a'}}}


def refusing(expected, chunks):
    """A host that answers `chunks` if the assistant messages it is sent are `expected` ((content, what it carries)
    each), else refuses the request, as a host whose part is missing or changed does."""
    def chat(kwargs):
        given = [(message['content'], message.get('carried')) for message in kwargs['messages']
                 if message['role'] == 'assistant']
        if given != expected:
            raise ProviderError(f'A part is missing or changed: {given}')
        return iter(chunks)
    return chat


def carried_anywhere(calls):
    """Whether any request recorded holds the key `carried`."""
    return any('carried' in message for made in calls for message in made['messages'])


class Leakless:
    """A case whose every test ends with no provider whose type takes nothing back sent `carried`: the fixture's
    chat refuses such a request (`refuse_carried`), which a run takes as a host's failure, so a leak is looked for
    here too, and cannot pass as a failure a test expected."""

    def setUp(self):
        CARRIED_LEAKS.clear()
        self.addCleanup(self.no_leak)
        super().setUp()

    def no_leak(self):
        self.assertEqual(CARRIED_LEAKS, [], 'A provider whose type takes nothing back was sent `carried`')


class PureTests(unittest.TestCase):
    PARTS = [{'value': 'A', 'type': 'thinking', 'provider': 'ollama', 'hostId': 'h', 'model': 'm', 'summarised': False},
             {'value': 'B', 'provider': 'ollama', 'hostId': 'h', 'model': 'm', 'summarised': True, 'call': 0},
             {'value': 'C', 'provider': 'ollama', 'hostId': 'other', 'model': 'm', 'summarised': False},
             {'value': 'D', 'provider': 'openai', 'hostId': 'h', 'model': 'm', 'summarised': False},
             {'value': 'E', 'provider': 'ollama', 'hostId': 'h', 'model': 'n', 'summarised': False}]

    def messages(self):
        return [{'role': 'user', 'content': 'Q'}, {'role': 'assistant', 'content': 'R', 'carried': list(self.PARTS)}]

    def test_a_part_goes_only_to_its_host_type_and_model_and_past_a_summary_where_the_type_says(self):
        given = self.messages()
        self.assertEqual(carried_for(given, CARRY, 'h', 'ollama', 'm')[1],
                         {'role': 'assistant', 'content': 'R', 'carried': [{'value': 'A', 'type': 'thinking'}]})
        self.assertEqual(carried_for(given, CARRY_ON, 'h', 'ollama', 'm')[1]['carried'],
                         [{'value': 'A', 'type': 'thinking'}, {'value': 'B', 'call': 0}])
        for host, kind, model in (('other', 'ollama', 'm'), ('h', 'openai', 'm'), ('h', 'ollama', 'n')):
            kept = carried_for(given, CARRY, host, kind, model)[1]['carried']
            self.assertEqual(len(kept), 1)
        # A type that takes nothing back is never given the key, nor one with no part of its own.
        self.assertEqual(carried_for(given, LOCAL_SERVER, 'h', 'ollama', 'm')[1], {'role': 'assistant', 'content': 'R'})
        self.assertEqual(carried_for(given, CARRY, 'x', 'y', 'z')[1], {'role': 'assistant', 'content': 'R'})
        # No host id: a connection without one is given nothing, and a part without one matches none.
        nameless = [{'role': 'assistant', 'content': 'R', 'carried': [dict(self.PARTS[0], hostId=None)]}]
        for host in (None, ''):
            self.assertEqual(carried_for(nameless, CARRY, host, 'ollama', 'm'), [{'role': 'assistant', 'content': 'R'}])
            self.assertEqual(carried_for(given, CARRY, host, 'ollama', 'm')[1], {'role': 'assistant', 'content': 'R'})
        self.assertEqual(carried_for(nameless, CARRY, 'h', 'ollama', 'm'), [{'role': 'assistant', 'content': 'R'}])
        self.assertEqual(given, self.messages())  # what it was given is left as it was
        self.assertFalse(Capabilities().carries_reasoning or Capabilities().carries_past_summary)
        self.assertFalse(CARRY.both(LOCAL_SERVER).carries_reasoning)

    def test_the_event_keeps_who_made_a_part_under_tureen_s_key(self):
        event = ev.reasoning_encrypted_value('message', 'm1', 'opaque', metadata=ev.carried_metadata(
            'anthropic', 'h1', 'model', 'thinking', 'toolu_1'))
        validate_event(event)
        self.assertEqual(event, {'type': ev.REASONING_ENCRYPTED_VALUE, 'subtype': 'message', 'entityId': 'm1',
                                 'encryptedValue': 'opaque', 'metadata': {ev.TUREEN: {
                                     'provider': 'anthropic', 'hostId': 'h1', 'model': 'model',
                                     'encryptedValueType': 'thinking', 'call': 'toolu_1'}}})
        self.assertEqual(ev.carried_metadata('ollama', 'h', 'm'), {ev.TUREEN: {'provider': 'ollama', 'hostId': 'h',
                                                                                'model': 'm'}})

    def test_a_conversation_gives_a_participant_its_own_turns_parts(self):
        said = [{'role': 'user', 'text': 'Go', 'opening': True},
                {'role': 'turn', 'turn': 0, 'participant': 0, 'attempt': 1, 'status': 'complete', 'text': 'A0'},
                {'role': 'turn', 'turn': 1, 'participant': 1, 'attempt': 1, 'status': 'complete', 'text': 'B1'}]
        parts = {(0, 1): [self.PARTS[0]], (1, 1): [self.PARTS[2]]}
        made = conversation_messages(said, 0, None, parts)
        self.assertEqual(made[1], {'role': 'assistant', 'content': 'A0', 'carried': [self.PARTS[0]]})
        self.assertEqual(made[2], {'role': 'user', 'content': 'B1'})  # the other's turn is the user's: nothing


class CarryCase(Leakless, LoopCase):
    """The chat's scripted host as a type that takes back what it made (`CARRY`), beside a host of another type that
    takes parts back (`OTHER`); `carry` the patch, stopped to make the type take nothing."""
    capabilities = CARRY

    def setUp(self):
        types = patch.dict(registry.PROVIDERS, CARRYING)
        types.start()
        self.addCleanup(types.stop)
        self.carry = patch.object(OllamaProvider, 'capabilities', self.capabilities)
        self.carry.start()
        self.addCleanup(self.carry.stop)
        super().setUp()

    def open(self):
        runtime = super().open()
        if self.db.hosts.get_host(OTHER[0]) is None:
            self.db.hosts.add_host(*OTHER, 'http://127.0.0.1:9', False, provider=CarryingProvider.kind)
        return runtime

    def target(self, host='a41d', model='one'):
        return replace(self.settings(model), target=replace(self.settings(model).target, host_id=host))

    def parts_of(self, task_id):
        return [event for _s, event in self.stored(task_id) if event['type'] == ev.REASONING_ENCRYPTED_VALUE]

    def assistants(self, index=-1):
        return [(message['content'], message.get('carried')) for message in self.given(index)
                if message['role'] == 'assistant']


class ChatTests(CarryCase):
    def test_a_chat_of_three_turns_sends_each_reply_back_with_its_parts_as_it_made_them(self):
        self.script += [answering(*carrying('First.', part('A'), part('redactedvalue', 'redacted'))),
                        refusing([('First.', [sent('A'), sent('redactedvalue', 'redacted')])],
                                 carrying('Second.', part('B'))),
                        refusing([('First.', [sent('A'), sent('redactedvalue', 'redacted')]), ('Second.', [sent('B')])],
                                 carrying('Third.'))]
        first = self.made('One?')
        session = first['contextId']
        self.assertEqual(self.made('Two?', session)['status']['state'], rec.COMPLETED)
        third = self.made('Three?', session)
        self.assertEqual(third['status']['state'], rec.COMPLETED)
        written, second = self.parts_of(first['id']), self.parts_of(third['id'])
        self.assertEqual(second, [])  # the third reply carried nothing
        reply, = [event['messageId'] for event in self.stored_of(first['id'], ev.TEXT_MESSAGE_START)
                  if event['role'] == 'assistant']
        self.assertEqual([(event['subtype'], event['entityId'], event['encryptedValue'], self.ours(event))
                          for event in written],
                         [('message', reply, 'A', {'provider': 'ollama', 'hostId': 'a41d', 'model': 'one',
                                                   'encryptedValueType': 'thinking'}),
                          ('message', reply, 'redactedvalue', {'provider': 'ollama', 'hostId': 'a41d', 'model': 'one',
                                                               'encryptedValueType': 'redacted'})])
        # Written on the reply before its end, and the reader marks the message, keeping no value.
        types = [event['type'] for _s, event in self.stored(first['id'])]
        self.assertLess(types.index(ev.REASONING_ENCRYPTED_VALUE), types.index(ev.TEXT_MESSAGE_END))
        message, = [item for item in self.messages(first['id']) if item['role'] == 'assistant']
        self.assertIs(message['encrypted'], True)
        self.assertNotIn('redactedvalue', json.dumps(self.tree(first['id'])))

    def test_a_part_goes_to_no_other_model_host_or_type_and_back_to_its_own(self):
        self.script.append(answering(*carrying('First.', part('A'))))
        session = self.made('One?')['contextId']
        for settings in (self.target(model='two'), self.target('b52e'), self.target(OTHER[0])):
            with self.subTest(target=settings.target):
                self.made('Again?', session, settings)
                self.assertEqual(self.assistants()[0], ('First.', None))
        self.made('Back?', session, self.target())
        self.assertEqual(self.assistants()[0], ('First.', [sent('A')]))
        # A type that takes nothing back is never given the key.
        self.carry.stop()
        self.made('Plain?', session, self.target())
        self.assertFalse(carried_anywhere(self.calls[-1:]))
        self.carry.start()

    def test_a_part_with_a_call_goes_with_its_call_and_one_whose_call_has_no_id_is_dropped(self):
        calls = [model_call('m1'), {'function': {'name': 'kit_read', 'arguments': {'key': 'b'}}}]
        task = self.turn(carrying('', part('T', call=0), part('S'), part('lost', call=1), part('none', call=7),
                                  calls=calls),
                         [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        reply, = self.assistants(1)[:1]
        self.assertEqual(reply[1], [sent('T', call=0), sent('S')])
        message = next(message for message in self.given(1) if message['role'] == 'assistant')
        self.assertEqual(message['tool_calls'][0]['id'], 'm1')
        self.assertEqual([self.ours(event).get('call') for event in self.parts_of(task['id'])], ['m1', None])

    def test_a_part_of_a_call_keeps_its_call_when_a_malformed_call_before_it_is_not_sent(self):
        bad = {'id': 'm1', 'function': {'name': 'kit_read', 'arguments': 'not an object'}}
        task = self.turn(carrying('Trying.', part('ofbad', call=0), part('ofgood', call=1),
                                  calls=[bad, model_call('m2')]),
                         [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        message = next(message for message in self.given(1) if message['role'] == 'assistant')
        self.assertEqual(([call_['id'] for call_ in message['tool_calls']], message['carried']),
                         (['m2'], [sent('ofgood', call=0)]))
        self.assertEqual([(event['encryptedValue'], self.ours(event)['call']) for event in self.parts_of(task['id'])],
                         [('ofbad', 'm1'), ('ofgood', 'm2')])

    def test_a_part_on_the_last_chunk_is_written_and_given_back(self):
        last = dict(done(), message={'content': '', 'carried': [part('lastchunkpart')]})
        self.script += [answering(piece('Hi.'), last), refusing([('Hi.', [sent('lastchunkpart')])], carrying('Bye.'))]
        task = self.made('One?')
        self.assertEqual([event['encryptedValue'] for event in self.parts_of(task['id'])], ['lastchunkpart'])
        self.assertEqual(self.made('Two?', task['contextId'])['status']['state'], rec.COMPLETED)

    def test_a_reply_the_host_stopped_or_that_failed_as_it_streamed_writes_no_part(self):
        def stopping(kwargs):
            yield carrying('Half', part('stoppedpart'))[0]
            raise RequestCancelled()
        self.script += [stopping, broken(carrying('Half', part('brokenpart'))[0])]
        stopped = self.made('One?')
        failed = self.made('Two?')
        self.assertEqual((stopped['status']['state'], failed['status']['state']), (rec.CANCELED, rec.FAILED))
        for task, value in ((stopped, 'stoppedpart'), (failed, 'brokenpart')):
            self.assertEqual(self.parts_of(task['id']), [])
            self.assertNotIn(value, json.dumps(self.stored(task['id'])))

    def test_an_edit_keeps_what_was_made_before_the_turn_it_replaces(self):
        self.script += [answering(*carrying('A1', part('P1'))), answering(*carrying('A2', part('P2'))),
                        answering(*carrying('A3', part('P3'))),
                        refusing([('A1', [sent('P1')])], carrying('B2', part('PB')))]
        first = self.made('Q1')
        session = first['contextId']
        second, third = self.made('Q2', session), self.made('Q3', session)
        task = self.engine.send(edit_params(self.settings(), [self.tree(second['id']), self.tree(third['id'])],
                                            'Q2 again', [], session))
        self.assertEqual(self.reach(task['id'], *rec.TERMINAL)['status']['state'], rec.COMPLETED)
        self.made('Q4', session)
        self.assertEqual(self.assistants(), [('A1', [sent('P1')]), ('B2', [sent('PB')])])

    def test_a_regenerate_keeps_what_was_made_before_the_turn_it_replaces(self):
        self.script += [answering(*carrying('A1', part('P1'))), answering(*carrying('A2', part('P2'))),
                        refusing([('A1', [sent('P1')])], carrying('A2 again', part('P3')))]
        first = self.made('Q1')
        session = first['contextId']
        second = self.made('Q2', session)
        task = self.engine.send(regenerate_params(self.settings(), [self.tree(second['id'])], session))
        self.assertEqual(self.reach(task['id'], rec.COMPLETED)['status']['state'], rec.COMPLETED)
        self.made('Q3', session)
        self.assertEqual(self.assistants(), [('A1', [sent('P1')]), ('A2 again', [sent('P3')])])

    def test_a_type_that_takes_none_back_still_keeps_them_with_the_reply_and_is_sent_none(self):
        self.carry.stop()
        self.script.append(answering(*carrying('Plain.', part('kept'))))
        task = self.made('One?')
        self.assertEqual(len(self.parts_of(task['id'])), 1)  # kept with the reply, sent to no provider
        self.assertEqual(self.made('Two?', task['contextId'])['status']['state'], rec.COMPLETED)
        self.assertFalse(carried_anywhere(self.calls))
        self.carry.start()

    def test_no_export_search_or_answer_holds_a_part(self):
        secret = 'opaquepartvalue'
        self.script.append(answering(*carrying('Blue.', part(secret))))
        task = self.made('Why?')
        session = task['contextId']
        for format in ('json', 'markdown'):
            made = self.engine.export_session({'contextId': session, 'format': format})
            data, _type = read_whole(self.engine, made['artifactId'])
            self.assertNotIn(secret, data.decode('utf-8'))
        with self.db.connections.connection() as conn:
            for table in ('message_search', 'title_search'):
                found = conn.execute(f'SELECT count(*) FROM {table} WHERE {table} MATCH ?', (secret,)).fetchone()[0]
                self.assertEqual(found, 0)
            self.assertNotIn(secret, json.dumps([list(row) for row in conn.execute('SELECT * FROM messages')]))
        changes = json.dumps(self.changes(task['id']))
        self.assertNotIn(secret, changes)  # the run's result and its artifacts: what an outside client is given
        self.assertIn(secret, json.dumps(self.stored(task['id'])))  # kept in the log alone


class AgentCarryCase(Leakless, CostCase):
    capabilities = CARRY

    def setUp(self):
        self.carry = patch.object(OllamaProvider, 'capabilities', self.capabilities)
        self.carry.start()
        self.addCleanup(self.carry.stop)
        super().setUp()

    def parts_of(self, task_id):
        return [event for _s, event in self.stored(task_id) if event['type'] == ev.REASONING_ENCRYPTED_VALUE]


class AgentTests(AgentCarryCase):
    def test_an_agent_s_turns_send_each_reply_back_with_its_parts_and_calls(self):
        self.script += [answering(*carrying('Reading.', part('T1', call=0), part('S1'), calls=[model_call('m1')])),
                        refusing([('Reading.', [sent('T1', call=0), sent('S1')])],
                                 carrying('', part('T2', call=0), calls=[model_call('m2', key='b')])),
                        refusing([('Reading.', [sent('T1', call=0), sent('S1')]), ('', [sent('T2', call=0)])],
                                 [piece('Done.'), done()])]
        task = self.run_agent()
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(len(self.parts_of(task['id'])), 3)
        self.assertEqual(self.answer_text(task['id']), [rec.text_part('Done.')])

    def test_a_reply_whose_calls_were_cut_off_takes_their_parts_with_them(self):
        cut = dict(done(), done_reason='length')
        task = self.run_agent(carrying('Half', part('kept'), part('cut', call=0), calls=[model_call('m1')], last=cut),
                              [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual([event['encryptedValue'] for event in self.parts_of(task['id'])], ['kept'])
        self.assertEqual([m.get('carried') for m in self.calls[1]['messages'] if m['role'] == 'assistant'],
                         [[sent('kept')]])

    def test_a_later_run_of_the_session_sends_the_earlier_run_s_parts(self):
        first = self.run_agent(carrying('First.', part('A')))
        self.script.append(refusing([('First.', [sent('A')])], [piece('Second.'), done()]))
        task = self.sent(loop.send_params('Again.', rec.target('a41d', 'one'), context_id=first['contextId']))
        self.assertEqual(self.reach(task['id'], *rec.TERMINAL)['status']['state'], rec.COMPLETED)


class SummaryTests(Leakless, SummaryCase):
    """After a summary: a type that takes nothing from before it (Anthropic's rule) is sent none of what was made
    before it, also with a reply kept word for word; one that does (Gemini's) is sent what came with a kept reply."""

    def run_summarised(self, capabilities):
        with patch.object(OllamaProvider, 'capabilities', capabilities):
            readings = [carrying_reading(number) for number in (1, 2, 3)]
            sizes, _sent = self.sizes(*readings, [piece('Done.'), done()])
            self.kept(self.between(sizes, 3))
            first = len(self.calls)
            task = self.go(*readings, summary(), [piece('Done.'), done()])
            self.assertEqual(task['status']['state'], rec.COMPLETED)
            self.assertEqual(len(self.summaries(task['id'])), 1)
            return self.calls[first:]

    def test_nothing_made_before_a_summary_is_sent_after_it_where_the_type_says_so(self):
        made = self.run_summarised(CARRY)
        summarising, after = made[3], made[4]
        self.assertFalse(carried_anywhere([summarising, after]))
        kept = [message for message in after['messages'] if message['role'] == 'assistant']
        self.assertTrue(kept)  # replies kept word for word, without their parts
        self.assertTrue(carried_anywhere(made[1:3]))  # before the summary, each went back

    def test_a_part_made_after_a_summary_goes_back_and_those_made_before_it_do_not(self):
        with patch.object(OllamaProvider, 'capabilities', CARRY):
            readings = [carrying_reading(number) for number in (1, 2, 3)]
            sizes, _sent = self.sizes(*readings, [piece('Done.'), done()])
            self.kept(self.between(sizes, 3))
            task = self.go(*readings, summary(), carrying('Short.', part('afterpart', call=0),
                                                          calls=[model_call('m4', key='k4')]),
                           [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.closing(task['id']))
        self.assertEqual(len(self.summaries(task['id'])), 1)
        last = self.calls[-1]['messages']
        self.assertEqual([message.get('carried') for message in last if message['role'] == 'assistant'][-1],
                         [sent('afterpart', call=0)])
        self.assertTrue([message for message in last if message['role'] == 'assistant'][:-1])
        self.assertFalse([value for value in ('R1', 'R2', 'R3') if json.dumps(value) in json.dumps(last)])

    def test_what_came_with_a_kept_reply_is_sent_with_it_where_the_type_takes_it(self):
        made = self.run_summarised(CARRY_ON)
        summarising, after = made[3], made[4]
        self.assertFalse(carried_anywhere([summarising]))  # the summary's request is text alone
        kept = [message for message in after['messages'] if message['role'] == 'assistant']
        self.assertTrue(kept)
        for message in kept:
            number = message['content'].split(':')[0].split()[-1]
            self.assertEqual(message['carried'], [sent(f'R{number}', call=0)])


def carrying_reading(number, value=None, carries=True):
    """`test_agent_summary.reading`, its call with an id and a part with it (`value`, else `R<number>`; none where
    it `carries` nothing)."""
    chunks = reading(number)
    chunk = dict(chunks[0], message=dict(chunks[0]['message']))
    chunk['message']['tool_calls'] = [dict(chunk['message']['tool_calls'][0], id=f'm{number}')]
    if carries:
        chunk['message']['carried'] = [part(value or f'R{number}', call=0)]
    return [chunk, *chunks[1:]]


# A part of a size that moves a cut where it is counted.
BIG = 'large opaque part ' * 400


class MeasureTests(Leakless, SummaryCase):
    """The summary's cut measures the messages as the request sends them: parts no host is given count for nothing,
    and those the host is given count."""

    def summarised(self, capabilities, readings):
        """A run of `readings` on `capabilities` whose fourth request does not fit: (its summary's figures, what the
        summary's request was sent)."""
        with patch.object(OllamaProvider, 'capabilities', capabilities):
            sizes, _sent = self.sizes(*readings, [piece('Done.'), done()])
            self.kept(self.between(sizes, 3))
            first = len(self.calls)
            task = self.go(*readings, summary(), [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.closing(task['id']))
        found, = self.summaries(task['id'])
        return found['tokens'], self.calls[first + 3]['messages']

    def test_the_summary_counts_only_the_parts_its_request_sends(self):
        plain = self.summarised(LOCAL_SERVER, [carrying_reading(number, carries=False) for number in (1, 2, 3)])
        big = [carrying_reading(number, BIG + str(number)) for number in (1, 2, 3)]
        # A type that takes nothing back: as if no part were made.
        self.assertEqual(self.summarised(LOCAL_SERVER, big), plain)
        # The model that made them, on a type that takes them: counted.
        made, _sent = self.summarised(CARRY_ON, big)
        self.assertGreater(made['summarised'], plain[0]['summarised'] + 1000)

    def test_a_part_another_model_made_counts_for_nothing_in_the_cut(self):
        with patch.object(OllamaProvider, 'capabilities', CARRY):
            self.unknown()
            task = self.go(*[carrying_reading(number, BIG + str(number)) for number in (1, 2, 3)],
                           [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        details = self.db.runs.context_details(task['contextId'])
        stripped = dict(details, events=[event for event in details['events']
                                         if event['type'] != ev.REASONING_ENCRYPTED_VALUE])
        notes = loop.told()

        def given(capabilities, model):
            return lambda messages: carried_for(messages, capabilities, 'a41d', 'ollama', model)

        room = contexts.estimate(context_of(stripped, task['id'])[0]) // 2

        def cut(found, capabilities, model):
            made = summaries.cut(found, None, task['id'], room, 1.0, notes, given(capabilities, model))
            return ([item.message for item in made.older], [item.message for item in made.kept],
                    summaries.older_size(made, None), summaries.worth(made, None, 1500))

        bare = cut(stripped, CARRY, 'small')
        self.assertTrue(bare[0])
        self.assertEqual(cut(details, CARRY, 'other'), bare)
        self.assertEqual(cut(details, LOCAL_SERVER, 'small'), bare)
        own = cut(details, CARRY, 'small')
        self.assertGreater(own[2], bare[2] + 1000)


def reads(key):
    return [piece(f'Reading {key}.', calls=[call('kit_read', key=key)]), done()]


# A reply of each kind that is told something, each but the last followed by a reply that calls a tool (three replies
# that call nothing running would be a stuck loop): the nudge after an empty one; the cut-off note after one whose
# call was cut off; the cut-reasoning note, plain and with calls written as text; the warning after a third call that
# failed the same way.
NOTED = [[done()], reads('a'),
         [piece('Half', calls=[call('kit_read', key='x')]), dict(done(), done_reason='length')], reads('b'),
         cut_reply('Hmm.'), reads('c'),
         cut_reply(REPLAYED), calling(bare('kit_raise')), calling(bare('kit_raise')), calling(bare('kit_raise'))]


class NoteTests(AgentCarryCase):
    """Each note is sent again in its place with every later request, read from the log."""

    def holds(self, first, later):
        """Whether request `later` begins with what request `first` was sent, word for word."""
        return self.calls[later]['messages'][:len(self.calls[first]['messages'])] == self.calls[first]['messages']

    def test_each_kind_of_note_stays_in_its_place_in_every_later_request(self):
        task = self.run_agent(*NOTED, [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.closing(task['id']))
        notes = [loop.NUDGE, loop.CUT_OFF, loop.CUT_REASONING,
                 loop.CUT_REASONING + ' ' + loop.CALLS_AS_TEXT_NOTE, stuck.WARNING]
        sent_in = [next(index for index, made in enumerate(self.calls) if note in json.dumps(made['messages']))
                   for note in notes]
        self.assertEqual(sent_in, [1, 3, 5, 7, 10])
        for first in sent_in:
            for later in range(first + 1, len(self.calls)):
                self.assertTrue(self.holds(first, later), (first, later))
        last = json.dumps(self.calls[-1]['messages'])
        self.assertEqual([last.count(json.dumps(note)[1:-1]) for note in notes], [1, 1, 2, 1, 1])
        # The warning is after the third failed call's result, and the nudge joined to the task beside it.
        self.assertEqual(self.calls[1]['messages'][-1]['content'], f'Do it.\n\n{loop.NUDGE}')
        self.assertEqual(self.calls[10]['messages'][-1], {'role': 'user', 'content': stuck.WARNING})
        self.assertEqual(self.calls[10]['messages'][-2]['role'], 'tool')

    def test_a_note_is_read_from_the_log_after_a_restart_and_in_a_later_run(self):
        self.db.settings.set('limits.max_turns', 2)
        task = self.run_agent([done()], [piece('Reading.', calls=[call('kit_read', key='a')]), done()])
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        self.restart()
        self.script.append(answering(piece('Done.'), done()))
        task = self.respond(task['id'], 'limit_raise')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertTrue(self.holds(1, 2))
        self.assertEqual(self.calls[2]['messages'][1]['content'], f'Do it.\n\n{loop.NUDGE}')
        # A later run of the session sends the earlier run's replies with their notes, in their places.
        self.script.append(answering(piece('Again.'), done()))
        later = self.sent(loop.send_params('More.', rec.target('a41d', 'one'), context_id=task['contextId']))
        self.reach(later['id'], *rec.TERMINAL)
        self.assertTrue(self.holds(2, 3))
        self.assertEqual(json.dumps(self.calls[3]['messages']).count(json.dumps(loop.NUDGE)[1:-1]), 1)

    def test_a_chat_has_no_notes_and_context_of_without_them_sends_none(self):
        task = self.run_agent([done()], [piece('Done.'), done()])
        details = self.db.runs.context_details(task['contextId'])
        plain = context_of(details, task['id'])[0]
        told = context_of(details, task['id'], notes=loop.told())[0]
        self.assertEqual(len(told), len(plain) + 1)
        self.assertEqual(told[1], {'role': 'user', 'content': loop.NUDGE, NOTE: True})


class SummaryNoteTests(Leakless, SummaryCase):
    def test_a_note_goes_with_what_a_summary_takes(self):
        readings = [reading(1), [done()], reading(2), reading(3)]
        sizes, _sent = self.sizes(*readings, [piece('Done.'), done()])
        self.kept(self.between(sizes, 4))
        first = len(self.calls)
        task = self.go(*readings, summary(), [piece('Done.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(len(self.summaries(task['id'])), 1)
        made = self.calls[first:]
        self.assertIn(loop.NUDGE, json.dumps(made[2]['messages']))  # sent, and kept, before the summary
        self.assertIn(loop.NUDGE, json.dumps(made[3]['messages']))
        summarising, after = made[4], made[5]
        self.assertIn('Note from Tureen: ' + loop.NUDGE, json.dumps(summarising['messages']))
        self.assertNotIn(loop.NUDGE, json.dumps(after['messages']))


class ComparisonTests(Leakless, ComparisonCase):
    def test_a_column_writes_its_part_on_its_answer_and_nothing_is_given_back(self):
        self.answers['one'] = lambda kwargs: iter(carrying('Rose.', part('P'), part('dropped', call=0)))
        task = self.made()
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        parts = self.stored_of(task['id'], ev.REASONING_ENCRYPTED_VALUE)
        self.assertEqual([(event['encryptedValue'], event['subagentRunId'] is not None,
                           event['metadata'][ev.TUREEN]) for event in parts],
                         [('P', True, {'provider': 'ollama', 'hostId': 'a41d', 'model': 'one',
                                       'encryptedValueType': 'thinking'})])
        self.assertFalse(any('carried' in message for _host, kwargs in self.calls for message in kwargs['messages']))


class ConversationTests(Leakless, ConversationCase):
    def test_a_participant_is_given_back_its_own_turns_parts_and_the_other_none(self):
        with patch.object(OllamaProvider, 'capabilities', CARRY):
            self.answers['one'] = lambda kwargs: iter(carrying(f'One {len(self.calls)}', part(f'P{len(self.calls)}')))
            self.answers['two'] = lambda kwargs: iter(carrying(f'Two {len(self.calls)}', part(f'Q{len(self.calls)}')))
            task = self.send(rounds=2)
            self.assertEqual(self.reach(task['id'], *rec.TERMINAL)['status']['state'], rec.COMPLETED)
        asked = [kwargs['messages'] for _host, kwargs in self.calls]
        # The first participant's second turn: its own first turn with its part; the other's as the user's.
        self.assertEqual([(m['role'], m.get('carried')) for m in asked[2] if m['role'] != 'system'],
                         [('user', None), ('assistant', [sent('P1')]), ('user', None)])
        self.assertEqual([(m['role'], m.get('carried')) for m in asked[3] if m['role'] != 'system'],
                         [('user', None), ('assistant', [sent('Q2')]), ('user', None)])
        self.assertEqual(len(self.stored_of(task['id'], ev.REASONING_ENCRYPTED_VALUE)), 4)

    def test_a_type_that_takes_nothing_back_is_given_no_key(self):
        self.answers['one'] = lambda kwargs: iter(carrying('One.', part('P')))
        task = self.send(rounds=2)
        self.assertEqual(self.reach(task['id'], *rec.TERMINAL)['status']['state'], rec.COMPLETED)
        self.assertFalse(any('carried' in m for _host, kwargs in self.calls for m in kwargs['messages']))

    def test_a_turn_that_failed_as_it_streamed_writes_no_part(self):
        self.answers['one'] = broken(carrying('One', part('brokenturnpart'))[0])
        task = self.send(rounds=1)
        self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(self.stored_of(task['id'], ev.REASONING_ENCRYPTED_VALUE), [])
        self.assertNotIn('brokenturnpart', json.dumps(self.stored(task['id'])))


class SweepTests(Leakless, CostCase):
    """A provider whose type takes nothing back is never sent `carried`, by any path: every reply of the scripted
    host carries a part, and the fixture's chat refuses a request that holds the key (`refuse_carried`). A chat is
    held by `ChatTests`, a comparison and a model-to-model turn by theirs, a summary by `SweepSummaryTests`."""

    def test_an_agent_s_turns_and_generate_text_s_request_send_no_part(self):
        task = self.run_agent(carrying('Writing.', part('A'), calls=[call(
                                  'generate_text', prompt='Say hi.', model={'host': 'a41d', 'name': 'one'})]),
                              carrying('Hi.', part('generatedpart')),  # generate_text's own request
                              carrying('Done.', part('C')))
        if task['status']['state'] == rec.INPUT_REQUIRED:
            task = self.respond(task['id'], 'allow_once')
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.closing(task['id']))
        self.assertEqual(len(self.calls), 3)
        self.assertFalse(carried_anywhere(self.calls))
        result, = self.stored_of(task['id'], ev.TOOL_CALL_RESULT)
        self.assertIn('Hi.', json.dumps(result))
        self.assertNotIn('generatedpart', json.dumps(result))


class SweepSummaryTests(Leakless, SummaryCase):
    def test_a_summarised_run_on_a_type_that_takes_nothing_back_sends_no_part(self):
        readings = [carrying_reading(number) for number in (1, 2, 3)]
        sizes, _sent = self.sizes(*readings, [piece('Done.'), done()])
        self.kept(self.between(sizes, 3))
        first = len(self.calls)
        task = self.go(*readings, summary(), carrying('Done.', part('D')))
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.closing(task['id']))
        self.assertEqual(len(self.summaries(task['id'])), 1)
        self.assertEqual(len(self.calls) - first, 5)  # three turns, the summary's request, the last turn
        self.assertFalse(carried_anywhere(self.calls))


class AnswererTests(Leakless, RunsCase):
    """The run's model answering an outside server's question asks a side request of its own: none of what the
    session's replies carried is in it, though the run's own requests carry it."""

    def test_the_answerer_s_request_holds_no_part_of_the_session(self):
        with patch.object(OllamaProvider, 'capabilities', CARRY):
            first = self.run_agent(carrying('First.', part('sessionpart')))
            self.assertEqual(first['status']['state'], rec.COMPLETED)
            self.records += 1
            name = f'asker{self.records}'
            tool = f'{name}__echo'
            record = f'{self.folder}/record-asking-{self.records}'
            self.add(name, arguments=[str(SCRIPT), json.dumps(script_of(record, calls=asking_calls(ASK)))],
                     model_answers=True)
            before = len(self.calls)
            task = self.run_agent(carrying('Asking.', part('askingpart', call=0),
                                           calls=[dict(call(tool, q='hi'), id='call_1')]),
                                  [piece(json.dumps(ACCEPTED_ANSWER)), done()], [piece('Done.'), done()],
                                  tools=[tool], context_id=first['contextId'])
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.closing(task['id']))
        self.assertEqual(answers_in(lines_of(record)), [ACCEPTED_ANSWER])
        asked, side, after = self.calls[before:before + 3]
        self.assertEqual(side['messages'][0]['content'], model_questions.SYSTEM)
        self.assertFalse(carried_anywhere([side]))
        self.assertFalse([value for value in ('sessionpart', 'askingpart') if value in json.dumps(side['messages'])])
        self.assertTrue(carried_anywhere([asked]) and carried_anywhere([after]))


class SizeTests(AgentCarryCase):
    """What a part of 4 KiB adds to `run_events` over 30 turns, and what five notes add to the requests over 30 turns,
    by the loop's own estimate: measured, and held below a bound."""

    def test_a_part_of_4_kib_over_30_turns(self):
        value = 'x' * 4096
        turns = [carrying(f'Turn {n}.', part(value, call=0), calls=[model_call(f'm{n}', key=f'k{n}')])
                 for n in range(29)] + [carrying('Done.', part(value))]
        self.db.settings.set('limits.max_turns', 40)
        self.db.settings.set('limits.max_tool_calls', 60)
        task = self.run_agent(*turns)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        with self.db.connections.connection() as conn:
            added = conn.execute("SELECT sum(length(event)) FROM run_events WHERE type='REASONING_ENCRYPTED_VALUE'"
                                 ).fetchone()[0]
        self.assertEqual(len(self.parts_of(task['id'])), 30)
        # Measured on 2026-12-13: 130,987 bytes, about 4,366 a part.
        self.assertLess(added, 30 * (4096 + 400))

    def test_five_notes_over_30_turns(self):
        replies = list(NOTED) + [reads(f'k{n}') for n in range(19)]
        replies.append([piece('Done.'), done()])
        self.db.settings.set('limits.max_turns', 40)
        self.db.settings.set('limits.max_tool_calls', 60)
        task = self.run_agent(*replies)
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.closing(task['id']))
        self.assertEqual(len(self.calls), 30)
        notes = [loop.NUDGE, loop.CUT_OFF, loop.CUT_REASONING + ' ' + loop.CALLS_AS_TEXT_NOTE, loop.CUT_REASONING,
                 stuck.WARNING]
        more = 0
        for index, made in enumerate(self.calls):
            today = [dict(message) for message in made['messages']]
            first = {note: next(number for number, asked in enumerate(self.calls)
                                if note in json.dumps(asked['messages'])) for note in notes}
            kept = []
            for message in today:
                content = message.get('content') or ''
                for note in notes:
                    if first[note] < index and note in content:
                        if content == note:
                            message = None
                            break
                        content = content.replace('\n\n' + note, '', 1)
                        message = dict(message, content=content)
                if message is not None:
                    kept.append(message)
            more += contexts.estimate(made['messages']) - contexts.estimate(kept)
        # Measured on 2026-12-13: 6,908 tokens over the run's 30 requests.
        self.assertGreater(more, 0)
        self.assertLess(more, 30 * 400)


# The tests that cannot apply over the socket: the mark in each one's source, and why (see `engine_modes`).
EXCLUDED: dict = {
    'AnswererTests.test_the_answerer_s_request_holds_no_part_of_the_session': (
        'model_answers=True', 'over the socket the test is a window, which a server\'s question goes to: the model '
                              'answers only where nobody is there'),
}
engine_modes.over_socket(globals(), test_engine.EngineCase, EXCLUDED)


if __name__ == '__main__':
    unittest.main()
