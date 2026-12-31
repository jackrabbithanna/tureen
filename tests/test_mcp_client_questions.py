"""An outside MCP server's questions (step 6, WP-159), against the scripted server (`mcp_server_script.py`), which
asks in the middle of a call in either form: the client declares form questions alone and gives each to the call it
belongs to, holding the call's time while it waits; a question with no call is declined, one that would open an
address refused, sampling refused as before. In runs: a window answers on a card (accept, decline, cancel, walking
away, the expiry), a command on its terminal, a command with no terminal and an outside client are declined at once,
an agent run with nobody there has its model answer when the server's switch is on and is declined when it is off, a
question whose form is not the restricted one is declined, and a question held across a restart is lost, saying so.

The waits are generous where a slow machine must start Python in time. Every server ends by itself at its script's
`life`; the tests end their connections and look at the end that no process of theirs is left."""
import io
import json
import os
import re
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import jsonschema

import test_engine
from engine_kind import until
from mcp_server_script import MODERN
from src.agent import questions as model_questions
from src.cli import approver, history
from src.cli import form as cli_form
from src.cli.output import Output
from src.engine import events as ev
from src.engine import records as rec
from src.engine.errors import InvalidParamsError
from src.mcp import client
from src.tools import executor
from src.tools import questions
from test_chat_run import answering, call, done, piece
from test_cli_approval import Asking, Screen, Terminal
from test_mcp_client_forms import check_written
from test_mcp_client_http import HttpCase
from test_mcp_client_stdio import LIFE, SCRIPT, STARTED, StdioCase, gone
from test_mcp_runs import RunsCase, WAIT
from test_mcp_tools import CALLS, TOOLS, script_of
from test_tool_run import in_process
from src import tool_run

FORM = {'type': 'object', 'properties': {
    'name': {'type': 'string', 'title': 'Name', 'description': 'Who to greet.', 'minLength': 1},
    'count': {'type': 'integer', 'title': 'How many', 'minimum': 1, 'maximum': 9},
    'loud': {'type': 'boolean', 'title': 'Loud'},
    'colour': {'type': 'string', 'title': 'Colour', 'oneOf': [{'const': 'r', 'title': 'Red'},
                                                              {'const': 'g', 'title': 'Green'}]}},
    'required': ['name']}
WORDS = 'Which name?‮ \x1b[31mred'
CLEANED = 'Which name? [31mred'
ASK = {'message': WORDS, 'requestedSchema': FORM}
NESTED = {'message': 'Where?', 'requestedSchema': {'type': 'object', 'properties': {
    'where': {'type': 'object', 'properties': {'street': {'type': 'string'}}}}}}
TAKEN = dict(FORM, additionalProperties=False)  # the form as the executor takes it
RATIO = {'message': 'How much?', 'requestedSchema': {'type': 'object', 'properties': {
    'ratio': {'type': 'number', 'title': 'Ratio'}, 'more': {'type': 'number'}}}}
FILLED = {'name': 'Ann', 'count': 2}
ACCEPTED_ANSWER = {'action': 'accept', 'content': FILLED}


def tearDownModule():
    end = time.monotonic() + LIFE + 5
    while time.monotonic() < end and not all(gone(pid) for pid in STARTED):
        time.sleep(0.1)
    left = [pid for pid in STARTED if not gone(pid)]
    assert not left, f'Processes left running: {left}'


def asking_calls(*asked, together=False) -> dict:
    return dict(CALLS, echo=dict(CALLS['echo'], elicit=list(asked), together=together))


def lines_of(path: str) -> list:
    try:
        with open(path, encoding='utf-8') as file:
            return [json.loads(line) for line in file if line.strip()]
    except FileNotFoundError:
        return []


def answers_in(lines: list) -> list:
    """What the server was answered, in order: the first form's responses to its questions, the second form's
    `inputResponses`."""
    made = []
    for line in lines:
        if str(line.get('id')).startswith('elicit-') and 'method' not in line:
            made.append(line.get('result', {'error': line.get('error')}))
        elif line.get('method') == 'tools/call':
            made += list(((line.get('params') or {}).get('inputResponses') or {}).values())
    return made


class Recorded:
    """A subagent of a fake run: how it ended, kept."""

    def __init__(self, records: list, name: str, fields: dict):
        self.records, self.name = records, name

    def fail(self, message, code=None):
        self.records.append((self.name, 'fail', code))

    def finish(self, outcome=None, result=None, metadata=None):
        self.records.append((self.name, 'finish', result))


class Together:
    """A call's questions answered by the test once `count` of them wait at once: each after `wait` seconds more,
    the first of `given` to the first asked."""

    def __init__(self, count: int, *given, wait=0.0):
        self.barrier = threading.Barrier(count, timeout=WAIT)
        self.given, self.wait, self.asked = list(given), wait, []
        self.lock = threading.Lock()

    def __call__(self, params):
        with self.lock:
            self.asked.append(params)
            answer = self.given.pop(0)
        self.barrier.wait()
        time.sleep(self.wait)
        return answer


class Answers:
    """A call's questions answered by the test: each kept, answered with the next of `given`, after `wait` seconds."""

    def __init__(self, *given, wait=0.0):
        self.given, self.wait, self.asked = list(given), wait, []

    def __call__(self, params):
        self.asked.append(params)
        time.sleep(self.wait)
        return self.given.pop(0)


class QuestionTests(unittest.TestCase):
    """The parts alone: the restricted schema, the server's words, the answer shapes."""

    def test_the_restricted_schema_is_taken_and_anything_else_declined_saying_why(self):
        self.assertEqual(questions.accepted(dict(FORM, **{'$schema': 'x'}))[0], TAKEN)
        self.assertEqual(questions.accepted(TAKEN)[0], TAKEN)
        multi = {'type': 'object', 'properties': {'tags': {'type': 'array', 'minItems': 1, 'items': {
            'anyOf': [{'const': 'a', 'title': 'A'}]}}, 'old': {'type': 'string', 'enum': ['x', 'y'],
                                                                'enumNames': ['X', 'Y']},
            'when': {'type': 'string', 'format': 'date', 'default': '2026-01-01'},
            'n': {'type': 'number', 'minimum': 0.5}}}
        self.assertIsNone(questions.accepted(multi)[1])
        for schema, why in ((NESTED['requestedSchema'], 'the field where is of a kind a form does not hold'),
                            ({'type': 'object', 'properties': {'x': {'type': 'string', 'pattern': 'a'}}},
                             'the field x has pattern, which a form does not hold'),
                            ({'type': 'object', 'properties': {'x': {'type': 'array', 'items': {'type': 'integer'}}}},
                             'the field x is a list of something other than choices of text'),
                            ({'type': 'object', 'properties': {}, '$ref': '#/x'},
                             'the form has $ref, which a form does not hold'),
                            ({'type': 'object', 'properties': {}, 'required': ['y']},
                             'the form requires a field it does not have'),
                            ({'type': 'string'}, 'the form is not an object of fields'),
                            ({'type': 'object', 'properties': {}, 'additionalProperties': True},
                             'the form allows fields it does not name'),
                            ({'type': 'object', 'properties': {'x': {'type': 'integer', 'default': 1.5}}},
                             'the field x holds whole numbers and has a bound or a default that is not one'),
                            ({'type': 'object', 'properties': {'x': {'type': 'integer', 'maximum': 2.5}}},
                             'the field x holds whole numbers and has a bound or a default that is not one'),
                            ({'type': 'object', 'properties': {'x': {'type': 'number', 'minimum': 3, 'maximum': 1}}},
                             'the field x has a minimum above its maximum'),
                            ({'type': 'object', 'properties': {'x': {'type': 'number', 'default': float('nan')}}},
                             'the field x has a bound or a default that is not a number')):
            with self.subTest(why=why):
                self.assertEqual(questions.accepted(schema), (None, why))

    def test_the_server_s_words_are_cleaned_and_cut(self):
        self.assertEqual(questions.words(WORDS), CLEANED)
        self.assertEqual(questions.words('a‏b⁦c\x07'), 'abc')
        self.assertEqual(questions.words('a\u200bb\u200cc\u200dd\u2060e\ufefff'), 'abcdef')
        long = questions.words('x' * 5000)
        self.assertEqual((len(long), long[-1]), (questions.WORDS_MOST, '…'))
        self.assertEqual(questions.words(None), '')

    def test_the_response_schema_and_what_fits(self):
        made = questions.response_schema(TAKEN)
        self.assertEqual(made['properties'], {'action': {'enum': ['accept', 'decline', 'cancel']}, 'content': TAKEN})
        # Accept carries its content; decline and cancel none.
        loose = questions.response_schema(questions.accepted({'type': 'object', 'properties': {
            'x': {'type': 'string'}}})[0])
        for payload, fits in (({'action': 'accept', 'content': {}}, True), ({'action': 'accept'}, False),
                              ({'action': 'decline'}, True), ({'action': 'cancel', 'content': {}}, False),
                              ({'action': 'decline', 'content': {'x': 'a'}}, False),
                              ({'action': 'accept', 'content': {'x': 'a', 'y': 1}}, False)):
            with self.subTest(payload=payload):
                self.assertEqual(jsonschema.Draft202012Validator(loose).is_valid(payload), fits)
        self.assertIsNone(questions.misfit(FILLED, TAKEN))
        self.assertIn('name', questions.misfit({'count': 2}, TAKEN))
        self.assertIsNotNone(questions.misfit({'name': 'A', 'count': 20}, TAKEN))
        # Nothing outside the form, and nothing of another kind.
        self.assertIn('extra', questions.misfit(dict(FILLED, extra=1), TAKEN))
        self.assertIsNotNone(questions.misfit({'name': 'A', 'count': 'two'}, TAKEN))
        self.assertIsNotNone(questions.misfit({'name': 'A', 'loud': 1}, TAKEN))
        ratio = questions.accepted(RATIO['requestedSchema'])[0]
        self.assertIn('not a finite number', questions.misfit({'ratio': float('inf')}, ratio))
        # A whole number is sent as an integer, a fraction as it is.
        self.assertEqual(questions.sent({'ratio': 3.0, 'more': 2.5}, ratio), {'ratio': 3, 'more': 2.5})
        self.assertEqual(questions.sent({'name': 'A', 'count': 2.0}, TAKEN), {'name': 'A', 'count': 2})

    def test_how_an_answer_is_sent(self):
        item = {'expiresAt': '2999-01-01T00:00:00Z', 'metadata': {ev.TUREEN: {'elicitation': {
            'requestedSchema': FORM}}}}
        resolved = ev.resume_entry('i', payload=ACCEPTED_ANSWER)
        self.assertEqual(executor._action_of(item, resolved), ('accept', FILLED))
        self.assertEqual(executor._action_of(item, ev.resume_entry('i', payload={'action': 'cancel'})),
                         ('cancel', None))
        walked = ev.resume_entry('i', ev.CANCELLED)
        self.assertEqual(executor._action_of(item, walked), ('cancel', None))
        expired = dict(item, expiresAt='2000-01-01T00:00:00Z')
        self.assertEqual(executor._action_of(expired, walked), ('decline', None))
        unattended = dict(walked, metadata=ev.tureen_metadata(unattended=True))
        self.assertEqual(executor._action_of(item, unattended), ('decline', None))

    def test_a_model_s_reply_is_read_for_its_object(self):
        self.assertEqual(model_questions.read('Sure: {"action": "decline"} done'), {'action': 'decline'})
        self.assertIsNone(model_questions.read('no'))
        # The first whole object from a brace, whatever follows it.
        self.assertEqual(model_questions.read('{not json} then {"action": "accept", "content": {"a": "}"}} {"b": 1}'),
                         {'action': 'accept', 'content': {'a': '}'}})
        self.assertIsNone(model_questions.read('{"action": "decline"'))
        question = questions.Question('s1', 'scripted', 'echo', ASK)
        sent = model_questions.prompt(question)
        self.assertEqual(sent[0], {'role': 'system', 'content': model_questions.SYSTEM})
        given = json.loads(sent[1]['content'].split('\n', 1)[1])
        self.assertEqual(given, {'server': 'scripted', 'tool': 'echo', 'words': CLEANED, 'form': TAKEN})

    def test_a_question_held_and_let_go(self):
        question = questions.Question('s1', 'scripted', 'echo', ASK)
        questions.hold('t', 'c', question)
        self.assertIs(questions.take('t', 'c'), question)
        self.assertIsNone(questions.take('t', 'c'))
        self.assertIsNone(questions.forgotten('t', 'c'))  # never let go: what a restart leaves
        # Held past the safety bound: declined, let go, and that remembered.
        questions.hold('t', 'c', question)
        self.assertEqual(question.wait(0.05), {'action': 'decline'})
        self.assertIsNone(questions.take('t', 'c'))
        self.assertIn('longer than Tureen keeps one', questions.forgotten('t', 'c'))
        self.assertIsNone(questions.forgotten('t', 'c'))
        question.answer('accept', FILLED)  # once answered, it stays so
        self.assertEqual(question.wait(0), {'action': 'decline'})

    def test_a_run_let_go_of_answers_each_of_its_questions_cancel_and_stops_their_calls(self):
        halted: list = []
        made = []
        for task_id, call_id in (('t2', 'a'), ('t2', 'b'), ('t3', 'a')):
            question = questions.Question('s1', 'scripted', 'echo', ASK)
            question.halt = lambda key=(task_id, call_id): halted.append(key)
            questions.hold(task_id, call_id, question)
            made.append(question)
        self.assertEqual(questions.release('t2'), 2)
        self.assertEqual([each.wait(0) for each in made[:2]], [{'action': 'cancel'}] * 2)
        self.assertEqual(halted, [('t2', 'a'), ('t2', 'b')])
        self.assertFalse(made[2].answered)
        self.assertIs(questions.take('t3', 'a'), made[2])
        self.assertEqual(questions.release('t2'), 0)

    def test_a_number_typed_on_the_terminal_is_finite(self):
        for typed in ('nan', 'inf', '-Infinity'):
            with self.subTest(typed=typed):
                self.assertEqual(cli_form.value_of(typed, {'type': 'number'}, True), (None, 'That is not a number.'))
        self.assertEqual(cli_form.value_of('2.5', {'type': 'number'}, True), (2.5, None))


class StdioTests(StdioCase):
    def ask_script(self, *asked, together=False, **more) -> dict:
        self.record = self.path('record')
        return script_of(self.record, calls=asking_calls(*asked, together=together), **more)

    def test_the_first_form_asks_in_the_middle_of_a_call_and_gets_each_answer(self):
        made = self.start(self.ask_script(ASK, ASK))
        answers = Answers(ACCEPTED_ANSWER, {'action': 'cancel'})
        result = made.call('tools/call', {'name': 'echo', 'arguments': {}}, WAIT, asked=answers)
        self.assertEqual(answers.asked, [ASK, ASK])
        self.assertEqual(result['structuredContent'], {'answers': [ACCEPTED_ANSWER, {'action': 'cancel'}]})
        lines = lines_of(self.record)
        check_written(lines)
        initialize, = [line for line in lines if line.get('method') == 'initialize']
        self.assertEqual(initialize['params']['capabilities'], {'elicitation': {'form': {}}})

    def test_the_second_form_answers_input_required_and_sends_the_call_again(self):
        made = self.start(self.ask_script(ASK, ASK, form='second'))
        answers = Answers(ACCEPTED_ANSWER, {'action': 'decline'})
        result = made.call('tools/call', {'name': 'echo', 'arguments': {'q': 1}}, WAIT, asked=answers)
        self.assertEqual(result['structuredContent'], {'answers': [ACCEPTED_ANSWER, {'action': 'decline'}]})
        lines = lines_of(self.record)
        check_written(lines)
        calls = [line['params'] for line in lines if line.get('method') == 'tools/call']
        self.assertEqual(len(calls), 3)
        self.assertEqual([each['arguments'] for each in calls], [{'q': 1}] * 3)
        self.assertNotIn('requestState', calls[0])
        self.assertEqual(calls[1]['inputResponses'], {'q0': ACCEPTED_ANSWER})
        self.assertEqual(json.loads(calls[2]['requestState']), {'answers': [ACCEPTED_ANSWER]})
        self.assertEqual(calls[0]['_meta'][client.jsonrpc.META_CAPABILITIES], client.CAPABILITIES)
        self.assertEqual(calls[0]['_meta'][client.jsonrpc.META_VERSION], MODERN)

    def test_the_time_a_question_waits_is_not_the_call_s(self):
        for form in ('first', 'second'):
            with self.subTest(form=form):
                made = self.start(self.ask_script(ASK, form=form))
                answers = Answers(ACCEPTED_ANSWER, wait=2.5)
                result = made.call('tools/call', {'name': 'echo', 'arguments': {}}, 1.5, asked=answers)
                self.assertEqual(result['structuredContent'], {'answers': [ACCEPTED_ANSWER]})
                made.close()

    def test_two_questions_at_once_on_one_call_are_both_answered_and_neither_counts_against_its_time(self):
        made = self.start(self.ask_script(ASK, RATIO, together=True))
        answers = Together(2, ACCEPTED_ANSWER, {'action': 'decline'}, wait=2.5)
        result = made.call('tools/call', {'name': 'echo', 'arguments': {}}, 1.5, asked=answers)
        self.assertEqual(sorted(json.dumps(each, sort_keys=True) for each in result['structuredContent']['answers']),
                         sorted(json.dumps(each, sort_keys=True) for each in (ACCEPTED_ANSWER, {'action': 'decline'})))
        self.assertEqual(len(answers.asked), 2)
        check_written(lines_of(self.record))

    def test_a_number_field_s_answer_is_sent_as_a_number_and_a_whole_one_as_an_integer(self):
        for form in ('first', 'second'):
            with self.subTest(form=form):
                made = self.start(self.ask_script(RATIO, RATIO, form=form))
                given = []
                for content in ({'ratio': 2.5, 'more': 3.0}, {'ratio': 0.125}):
                    answer = questions.Question('s1', 'scripted', 'echo', RATIO)
                    answer.answer('accept', content)
                    given.append(answer.wait(0))
                result = made.call('tools/call', {'name': 'echo', 'arguments': {}}, WAIT, asked=Answers(*given))
                self.assertEqual(result['structuredContent']['answers'], [
                    {'action': 'accept', 'content': {'ratio': 2.5, 'more': 3}},
                    {'action': 'accept', 'content': {'ratio': 0.125}}])
                check_written(lines_of(self.record))  # a fraction too: see check_written
                made.close()

    def test_a_first_form_question_while_two_calls_ask_on_one_connection_is_declined(self):
        made = self.start(self.ask_script(ASK))
        stop = threading.Event()
        waiting = threading.Thread(target=lambda: self.assertRaises(
            client.RequestCancelled, made.call, 'tools/call', {'name': 'wait', 'arguments': {}}, WAIT, stop=stop,
            asked=Answers(ACCEPTED_ANSWER)), daemon=True)
        waiting.start()
        until(lambda: any((line.get('params') or {}).get('name') == 'wait' for line in lines_of(self.record)),
              WAIT, 'The first call was not made')
        answers = Answers(ACCEPTED_ANSWER)
        result = made.call('tools/call', {'name': 'echo', 'arguments': {}}, WAIT, asked=answers)
        stop.set()
        waiting.join(WAIT)
        self.assertFalse(waiting.is_alive())
        self.assertEqual(answers.asked, [])
        self.assertEqual(result['structuredContent'], {'answers': [{'action': 'decline'}]})
        self.assertIn('a question was declined: several calls were running', self.logged(made))

    def test_a_question_with_no_call_is_declined_one_that_opens_an_address_refused_and_sampling_as_before(self):
        url = {'mode': 'url', 'message': 'Sign in.', 'url': 'https://example.org/x', 'elicitationId': 'e1'}
        made = self.start(self.ask_script(ask=[{'method': 'elicitation/create', 'params': ASK},
                                               {'method': 'elicitation/create', 'params': url},
                                               {'method': 'sampling/createMessage', 'params': {}},
                                               {'method': 'roots/list'}]))
        until(lambda: len([line for line in lines_of(self.record) if 'method' not in line]) >= 4, WAIT,
              'The server was not answered')
        answered = {line['id']: line for line in lines_of(self.record) if 'method' not in line}
        self.assertEqual(answered['asked-0']['result'], {'action': 'decline'})
        self.assertEqual(answered['asked-1']['error']['code'], -32602)
        self.assertEqual(answered['asked-2']['error']['code'], -32601)
        self.assertEqual(answered['asked-3']['error']['code'], -32601)
        self.assertIn('a question that belongs to none of Tureen\'s calls was declined', self.logged(made))


class HttpTests(HttpCase):
    def test_both_forms_over_http_ask_on_the_call_s_stream_and_hold_its_time(self):
        for form in ('first', 'second'):
            with self.subTest(form=form):
                harness = self.harness({'form': form, 'tools': TOOLS, 'calls': asking_calls(ASK)})
                made = self.start(self.add(harness))
                answers = Answers(ACCEPTED_ANSWER, wait=2.5)
                result = made.call('tools/call', {'name': 'echo', 'arguments': {}}, 1.5, asked=answers)
                self.assertEqual(result['structuredContent'], {'answers': [ACCEPTED_ANSWER]})
                self.assertEqual(answers.asked, [ASK])
                bodies = harness.bodies()
                check_written(bodies)
                self.assertEqual(answers_in(bodies), [ACCEPTED_ANSWER])

    def test_a_question_paused_after_its_stream_is_read_on_holds_that_read_as_long_as_it_waits(self):
        """The stream is read on while its question waits: the pause may come after that read began (a busy machine
        orders the threads so), and the read then waits as long as the question does, not the call's time."""
        harness = self.harness({'form': 'first', 'tools': TOOLS, 'calls': asking_calls(ASK)})
        made = self.start(self.add(harness))
        pause = made._pause

        def late(request_id):
            time.sleep(0.5)  # the stream's read is under way by now
            pause(request_id)
        answers = Answers(ACCEPTED_ANSWER, wait=2.5)
        with patch.object(made, '_pause', late):
            result = made.call('tools/call', {'name': 'echo', 'arguments': {}}, 1.5, asked=answers)
        self.assertEqual(result['structuredContent'], {'answers': [ACCEPTED_ANSWER]})
        self.assertEqual(answers_in(harness.bodies()), [ACCEPTED_ANSWER])

    def test_a_stream_that_drops_while_its_question_waits_is_taken_up_with_the_call_s_time_held(self):
        harness = self.harness({'form': 'first', 'tools': TOOLS, 'calls': asking_calls(ASK), 'drop_asking': True})
        made = self.start(self.add(harness))
        answers = Answers(ACCEPTED_ANSWER, wait=2.5)
        result = made.call('tools/call', {'name': 'echo', 'arguments': {}}, 1.5, asked=answers)
        self.assertEqual(result['structuredContent'], {'answers': [ACCEPTED_ANSWER]})
        resumed, = [headers for verb, headers, _body in harness.posts if verb == 'GET']
        self.assertEqual(resumed['Last-Event-ID'], 'q0')
        check_written(harness.bodies())

    def test_the_second_form_s_other_requests_end_the_call_in_words_and_an_address_is_declined(self):
        url = {'mode': 'url', 'message': 'Sign in.', 'url': 'https://example.org/x', 'elicitationId': 'e1'}
        for method, said in (('sampling/createMessage', 'to have a model write something for it during the call '
                                                        '(sampling), which Tureen does not do'),
                             ('roots/list', 'which folders Tureen shares with it during the call (roots)'),
                             ('other/thing', 'asked for other/thing during the call; Tureen answers only questions '
                                             'with a form there')):
            with self.subTest(method=method):
                asked = {'request': {'method': method, 'params': {}}}
                made = self.start(self.add(self.harness({'form': 'second', 'tools': TOOLS,
                                                         'calls': asking_calls(asked)})))
                with self.assertRaisesRegex(client.ClientError, re.escape(said)):
                    made.call('tools/call', {'name': 'echo', 'arguments': {}}, WAIT, asked=Answers())
        made = self.start(self.add(self.harness({'form': 'second', 'tools': TOOLS, 'calls': asking_calls(url)})))
        answers = Answers()
        result = made.call('tools/call', {'name': 'echo', 'arguments': {}}, WAIT, asked=answers)
        self.assertEqual((answers.asked, result['structuredContent']), ([], {'answers': [{'action': 'decline'}]}))


class RunQuestionTests(RunsCase):
    """In runs, through the engine as a window, a command and an outside client reach it."""

    def setUp(self):
        super().setUp()
        self.window = None

    def asking_server(self, *asked, form='first', together=False, **fields) -> str:
        """A server of a name of its own (`self.name`), whose echo (`self.tool`, called by `self.echo`) asks `asked`
        in turn, in `form`, recorded in a file of its own."""
        self.records += 1
        self.name = f'asker{self.records}'
        self.tool = f'{self.name}__echo'
        self.echo = dict(call(self.tool, q='hi'), id='call_1')
        record = os.path.join(self.folder, f'record-asking-{self.records}')
        script = script_of(record, calls=asking_calls(*asked, together=together), form=form)
        server_id = self.add(self.name, arguments=[str(SCRIPT), json.dumps(script)], **fields)
        self.recorded_at = record
        return server_id

    def call_id(self, task_id) -> str:
        start, = self.stored_of(task_id, ev.TOOL_CALL_START)
        return start['toolCallId']

    def got(self) -> list:
        return answers_in(lines_of(self.recorded_at))

    def attach_window(self):
        engine = in_process(self.engine)
        self.window = engine.holder('window')
        self.addCleanup(engine.let_go, self.window)

    def interrupt(self, task_id) -> dict:
        item, = self.closing(task_id)['outcome']['interrupts']
        return item

    def reply_to(self, task_id, payload):
        """Answer the run's question with `payload`, or walk away (None)."""
        item = self.interrupt(task_id)
        entry = ev.resume_entry(item['id'], ev.CANCELLED) if payload is None else ev.resume_entry(
            item['id'], payload=payload)
        self.engine.send(test_engine.answer(task_id, [entry], int(self.task(task_id)['generation'])))
        return self.reach(task_id, *rec.TERMINAL, *rec.WAITING)

    def records_of(self, task_id) -> list:
        """Each question put to nobody: (its server, how it ended: the result or the error's code, its metadata)."""
        found: dict = {}
        for _s, event in self.stored(task_id):
            ours = self.ours(event)
            if event['type'] == ev.SUBAGENT_STARTED and questions.KEY in ours:
                found[event['subagentRunId']] = [ours[questions.KEY]['server'], None, None]
            elif event['type'] == ev.SUBAGENT_FINISHED and event['subagentRunId'] in found:
                found[event['subagentRunId']][1:] = [event.get('result'), self.ours(event)]
            elif event['type'] == ev.SUBAGENT_ERROR and event['subagentRunId'] in found:
                found[event['subagentRunId']][1:] = [event.get('code'), event['message']]
        return [tuple(each) for each in found.values()]

    def told_model(self) -> str:
        return self.calls[-1]['messages'][-1]['content']

    def test_a_window_answers_on_a_card_of_its_own_in_both_forms(self):
        self.attach_window()
        for form in ('first', 'second'):
            for payload, sent in ((ACCEPTED_ANSWER, ACCEPTED_ANSWER), ({'action': 'decline'}, {'action': 'decline'}),
                                  ({'action': 'cancel'}, {'action': 'cancel'}), (None, {'action': 'cancel'})):
                with self.subTest(form=form, payload=payload):
                    server_id = self.asking_server(ASK, form=form)
                    task = self.go([piece(calls=[self.echo]), done()], tools=[self.tool])
                    self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
                    item = self.interrupt(task['id'])
                    self.assertEqual((item['reason'], item['toolCallId']), (ev.ELICITATION, self.call_id(task['id'])))
                    self.assertEqual(item['message'], f'The MCP server {self.name} asks a question during the call '
                                                      'of its tool echo.')
                    self.assertEqual(item['responseSchema'], questions.response_schema(TAKEN))
                    self.assertTrue(item['expiresAt'])
                    ours = self.ours(item)
                    self.assertEqual((ours['asker'], ours['elicitation']), ('server', {
                        'serverId': server_id, 'server': self.name, 'tool': 'echo', 'words': CLEANED,
                        'requestedSchema': TAKEN}))
                    self.script.append(answering(piece('Done.'), done()))
                    task = self.reply_to(task['id'], payload)
                    self.assertEqual(task['status']['state'], rec.COMPLETED)
                    self.assertEqual(self.got(), [sent])
                    self.assertIn('answers: ' + json.dumps([sent]), self.told_model())
                    self.assertEqual(self.ended(task['id']), [(self.tool, 'ok', None)])

    def test_content_that_does_not_fit_is_refused_and_the_question_stays_open(self):
        self.attach_window()
        self.asking_server(ASK)
        task = self.go([piece(calls=[self.echo]), done()], tools=[self.tool])
        item = self.interrupt(task['id'])
        for wrong in ({'action': 'accept', 'content': {'count': 'two'}}, {'action': 'maybe'},
                      {'action': 'decline', 'extra': 1},
                      # Nothing outside the form; accept with its content alone, the others with none.
                      {'action': 'accept', 'content': dict(FILLED, extra=1)}, {'action': 'accept'},
                      {'action': 'decline', 'content': {}}, {'action': 'cancel', 'content': FILLED}):
            entry = ev.resume_entry(item['id'], payload=wrong)
            with self.subTest(wrong=wrong), self.assertRaises(InvalidParamsError):
                self.engine.send(test_engine.answer(task['id'], [entry], int(self.task(task['id'])['generation'])))
        self.assertEqual(self.state(task['id']), rec.INPUT_REQUIRED)
        self.script.append(answering(piece('Done.'), done()))
        task = self.reply_to(task['id'], ACCEPTED_ANSWER)
        self.assertEqual(self.got(), [ACCEPTED_ANSWER])

    def test_an_expired_question_is_declined_in_both_forms(self):
        self.attach_window()
        self.db.settings.set('approval.wait_seconds', 1)
        for form in ('first', 'second'):
            with self.subTest(form=form):
                self.asking_server(ASK, form=form)
                task = self.go([piece(calls=[self.echo]), done()], [piece('Done.'), done()], tools=[self.tool])
                if task['status']['state'] == rec.INPUT_REQUIRED:
                    task = self.reach(task['id'], *rec.TERMINAL)
                self.assertEqual(task['status']['state'], rec.COMPLETED)
                self.assertEqual(self.got(), [{'action': 'decline'}])

    def held_of(self, task_id) -> list:
        return [key for key in questions._held if key[0] == task_id]

    def test_a_run_cancelled_or_deleted_while_its_questions_wait_answers_each_cancel_at_once(self):
        self.attach_window()
        for how in ('cancel', 'delete'):
            with self.subTest(how=how):
                # Two questions at once on one call: both are let go of.
                self.asking_server(ASK, ASK, together=True)
                task = self.go([piece(calls=[self.echo]), done()], tools=[self.tool])
                self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
                until(lambda: self.held_of(task['id']), WAIT, 'The question was not held')
                began = time.monotonic()
                if how == 'cancel':
                    self.engine.cancel_task({'id': task['id']})
                    self.assertEqual(self.state(task['id']), rec.CANCELED)
                else:
                    self.engine.delete_session({'contextId': task['contextId']})
                until(lambda: len(self.got()) == 2, WAIT, 'The server was not answered')
                self.assertEqual(self.got(), [{'action': 'cancel'}] * 2)
                self.assertLess(time.monotonic() - began, 10)
                self.assertEqual(self.held_of(task['id']), [])

    def test_a_question_held_past_the_safety_bound_is_declined_and_its_call_says_so_not_a_restart(self):
        self.attach_window()
        self.asking_server(ASK)
        bound = questions.bound
        questions.bound = lambda wait: 1.0
        self.addCleanup(setattr, questions, 'bound', bound)
        self.db.settings.set('approval.wait_seconds', 1000)
        task = self.go([piece(calls=[self.echo]), done()], tools=[self.tool])
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        # The question waits past its own run's wait as long as the run does; only the bound lets it go.
        until(lambda: self.got() == [{'action': 'decline'}], WAIT, 'The bound did not let it go')
        self.assertEqual(self.state(task['id']), rec.INPUT_REQUIRED)
        self.script.append(answering(piece('It was let go.'), done()))
        task = self.reply_to(task['id'], ACCEPTED_ANSWER)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.ended(task['id']), [(self.tool, 'error', executor.LET_GO)])
        self.assertIn('waited longer than Tureen keeps one', self.told_model())
        self.assertNotIn('daemon', self.told_model())

    def test_a_chat_asks_too_and_history_says_who_asked_and_the_answer(self):
        self.asking_server(ASK)
        task = self.turn([piece(calls=[self.echo]), done()], names=(self.tool,))
        self.assertEqual(self.interrupt(task['id'])['reason'], ev.ELICITATION)
        self.script.append(answering(piece('Echoed.'), done()))
        task = self.reply_to(task['id'], ACCEPTED_ANSWER)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.got(), [ACCEPTED_ANSWER])
        shown = '\n'.join(history.Shown({'kind': 'chat'}, str).run(1, {}, self.tree(task['id'])))
        self.assertIn(f'Asked: The MCP server {self.name} asks a question during the call of its tool echo.', shown)
        self.assertIn('The server’s words: ' + CLEANED, shown)
        self.assertIn('Answer: sent, the form filled in', shown)

    def test_a_call_that_waited_on_its_server_s_question_still_says_what_was_put_in(self):
        """And the call of a server that never asks says it too: the model reads a line, the log keeps the entry."""
        self.attach_window()
        self.add('plain')
        self.asking_server(ASK)
        put = dict(call(self.tool, q='{{text#1}}'), id='call_2')
        again = dict(call('plain__echo', q='{{text#1}}'), id='call_3')
        task = self.go([piece(calls=[dict(call('plain__echo', q='hi'), id='call_1')]), done()],
                       [piece(calls=[again]), done()], [piece(calls=[put]), done()], tools=['plain__echo', self.tool])
        line = 'text#1 (6 characters) was put in for {{text#1}}.'
        self.assertEqual(self.told_model().split('\n')[-1], line)  # nothing was asked of this one
        item = self.interrupt(task['id'])
        self.assertEqual((item['reason'], self.ours(item)['putIn'][0]['handle']), (ev.ELICITATION, 'text#1'))
        self.script.append(answering(piece('Done.'), done()))
        task = self.reply_to(task['id'], ACCEPTED_ANSWER)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.told_model().split('\n')[-1], line)
        results = [self.ours(event).get('putIn') for event in self.stored_of(task['id'], ev.TOOL_CALL_RESULT)]
        self.assertEqual(results, [None, self.ours(item)['putIn'], self.ours(item)['putIn']])

    def test_a_command_asks_on_its_terminal_in_both_forms(self):
        for form in ('first', 'second'):
            with self.subTest(form=form):
                self.asking_server(ASK, form=form)
                task = self.commanded_agent(canAnswer=True)
                self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
                item = self.interrupt(task['id'])
                screen = Screen(self)
                asking = Asking([item])
                terminal = approver.terminal(Output(io.StringIO(), Terminal()), screen.path)
                self.addCleanup(terminal.close)
                self.addCleanup(asking.over.set)
                box: dict = {}
                thread = threading.Thread(target=lambda: box.setdefault('entries', terminal.answer(asking.asked)),
                                          daemon=True)
                thread.start()
                # Each prompt at the start of a line: the field's own line above it says its title too.
                for needle, typed in (('Your answer [a/d/c, Enter = d]: ', b'a\n'), ('\nName: ', b'Ann\n'),
                                      ('\nHow many: ', b'2\n'), ('\nLoud: ', b'\n'), ('\nColour: ', b'2\n')):
                    screen.wait_for(needle)
                    screen.type(typed)
                thread.join(WAIT)
                text = screen.text()
                self.assertFalse(thread.is_alive(), text)
                self.assertIn(f'tureen: The MCP server {self.name} asks a question during the call of its tool echo.',
                              text)
                self.assertIn("  The server’s words: " + CLEANED, text)
                self.assertNotIn('‮', text)
                self.assertIn('tureen: Answered: sent, the form filled in.', text)
                entry, = box['entries']
                sent = {'action': 'accept', 'content': {'name': 'Ann', 'count': 2, 'colour': 'g'}}  # Loud left out
                self.assertEqual(entry['payload'], sent)
                self.script.append(answering(piece('Done.'), done()))
                self.engine.send(test_engine.answer(task['id'], [entry], int(self.task(task['id'])['generation'])))
                task = self.reach(task['id'], *rec.TERMINAL)
                self.assertEqual(self.got(), [sent])

    def commanded_agent(self, *after, **fields):
        """An agent's run a command starts, its record carrying `fields`, its model calling the echo and then
        giving `after`; the task once it waits or ends."""
        from src.agent.loop import send_params
        self.script += [answering(piece(calls=[self.echo]), done()), *(answering(*each) for each in after)]
        params = send_params('Do it.', self.target(), tools=[self.tool])
        params['metadata'][rec.EXT].update(fields)
        task = in_process(self.engine).send(params, 'cli')
        return self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)

    def target(self):
        from test_agent_loop import TARGET
        return TARGET

    def test_a_command_with_no_terminal_is_declined_at_once_in_both_forms(self):
        self.attach_window()  # a window there changes nothing for it
        for form in ('first', 'second'):
            with self.subTest(form=form):
                self.asking_server(ASK, form=form)
                task = self.commanded_agent([piece('Declined.'), done()])
                self.assertEqual(task['status']['state'], rec.COMPLETED)
                self.assertEqual(self.got(), [{'action': 'decline'}])
                self.assertEqual(self.records_of(task['id']), [(self.name, executor.NOBODY, (
                    'The question was declined: the command that started the run has no terminal to ask on.'))])

    def test_an_outside_client_never_reaches_the_server_and_would_be_declined_at_once(self):
        # An outside client's run never calls an outside tool (WP-158): its tool is never called, so no question
        # can come. Were one to come, it is declined at once, and recorded: that is checked on the executor alone.
        self.asking_server(ASK)
        made = in_process(self.engine).send(tool_run.send_params(self.tool, {'q': 'hi'}), 'mcp')
        self.assertEqual(self.reach(made['id'], *rec.TERMINAL)['status']['state'], rec.FAILED)
        self.assertEqual([line for line in lines_of(self.recorded_at) if line.get('method') == 'tools/call'], [])
        records: list = []
        context = SimpleNamespace(profile='mcp', request={'kind': 'tool'}, subagent=lambda name, **fields: Recorded(records, name, fields))
        question = questions.Question('s1', self.name, 'echo', ASK)
        done_call = SimpleNamespace(written=SimpleNamespace(call_id='c1'))
        self.assertTrue(executor.Executor.__new__(executor.Executor)._asked(context, done_call, question, None))
        self.assertEqual(question.wait(0), {'action': 'decline'})
        self.assertEqual(records, [(self.name, 'fail', executor.NOBODY)])

    def test_an_agent_s_run_an_outside_client_started_reaches_the_server_and_the_window_answers_it(self):
        # `run_agent` (WP-359): the agent's own outside tools are its to call, and what they ask is Tureen's window's to
        # answer, or with none there declined at once.
        from src.agent.loop import send_params
        self.db.settings.add_allowed_model('mcp', self.target()['hostId'], self.target()['model'])
        self.db.settings.set('approval.network', 'never', 'mcp')
        self.db.settings.set('approval.execute', 'never', 'mcp')
        for window in (False, True):
            with self.subTest(window=window):
                if window:
                    self.attach_window()
                self.asking_server(ASK)
                self.script += [answering(piece(calls=[self.echo]), done()), answering(piece('Done.'), done())]
                task = in_process(self.engine).send(send_params('Do it.', self.target(), tools=[self.tool]), 'mcp')
                task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
                if window:
                    self.assertEqual(self.interrupt(task['id'])['reason'], ev.ELICITATION)
                    task = self.reply_to(task['id'], ACCEPTED_ANSWER)
                self.assertEqual(task['status']['state'], rec.COMPLETED)
                self.assertEqual(self.got(), [ACCEPTED_ANSWER if window else {'action': 'decline'}])
                self.assertEqual([record[1] for record in self.records_of(task['id'])],
                                 [] if window else [executor.NOBODY])

    def test_an_agent_run_alone_has_its_model_answer_when_the_switch_is_on_in_both_forms(self):
        for form in ('first', 'second'):
            with self.subTest(form=form):
                before = len(self.calls)
                self.asking_server(ASK, form=form, model_answers=True)
                task = self.go([piece(calls=[self.echo]), done()], [piece(json.dumps(ACCEPTED_ANSWER)), done()],
                               [piece('Done.'), done()], tools=[self.tool])
                self.assertEqual(task['status']['state'], rec.COMPLETED)
                self.assertEqual(self.got(), [ACCEPTED_ANSWER])
                side = self.calls[before + 1]
                self.assertIsNone(side.get('tools'))
                self.assertEqual(side['messages'][0]['content'], model_questions.SYSTEM)
                self.assertIn('untrusted', side['messages'][1]['content'])
                self.assertIn(json.dumps(CLEANED), side['messages'][1]['content'])
                (server, result, metadata), = self.records_of(task['id'])
                self.assertEqual((server, result, metadata['answeredBy']), (self.name, ACCEPTED_ANSWER, 'model'))
                self.assertIn('answers: ' + json.dumps([ACCEPTED_ANSWER]), self.told_model())

    def test_a_model_s_answer_that_does_not_fit_and_its_refusal_are_declined_in_both_forms(self):
        for form in ('first', 'second'):
            for given, code in (({'action': 'accept', 'content': {'count': 3}}, executor.MISFIT),
                                ({'action': 'accept', 'content': dict(FILLED, extra=1)}, executor.MISFIT),
                                ({'action': 'accept'}, executor.MISFIT),
                                ({'action': 'decline'}, None)):
                with self.subTest(form=form, given=given):
                    self.asking_server(ASK, form=form, model_answers=True)
                    task = self.go([piece(calls=[self.echo]), done()], [piece(json.dumps(given)), done()],
                                   [piece('Done.'), done()], tools=[self.tool])
                    self.assertEqual(self.got(), [{'action': 'decline'}])
                    (_server, ended, said), = self.records_of(task['id'])
                    if code is None:
                        self.assertEqual((ended, said['answeredBy']), ({'action': 'decline'}, 'model'))
                    else:
                        self.assertEqual(ended, code)
                        self.assertIn('does not fit the form', said)

    def test_an_agent_run_alone_with_the_switch_off_is_declined_and_asks_no_model_in_both_forms(self):
        for form in ('first', 'second'):
            with self.subTest(form=form):
                before = len(self.calls)
                self.asking_server(ASK, form=form)
                task = self.go([piece(calls=[self.echo]), done()], [piece('Done.'), done()], tools=[self.tool])
                self.assertEqual(task['status']['state'], rec.COMPLETED)
                self.assertEqual(len(self.calls) - before, 2)
                self.assertEqual(self.got(), [{'action': 'decline'}])
                self.assertEqual([code for _server, code, _why in self.records_of(task['id'])], [executor.OFF])

    def test_a_form_of_a_kind_not_allowed_is_declined_at_once_saying_why_in_both_forms(self):
        self.attach_window()
        for form in ('first', 'second'):
            with self.subTest(form=form):
                self.asking_server(NESTED, form=form)
                task = self.go([piece(calls=[self.echo]), done()], [piece('Done.'), done()], tools=[self.tool])
                self.assertEqual(task['status']['state'], rec.COMPLETED)
                self.assertEqual(self.got(), [{'action': 'decline'}])
                self.assertEqual(self.records_of(task['id']), [(self.name, executor.UNFIT, (
                    'The question was declined: the field where is of a kind a form does not hold.'))])

    def test_a_question_held_across_a_restart_is_lost_and_the_call_says_so(self):
        self.attach_window()
        self.asking_server(ASK)
        task = self.go([piece(calls=[self.echo]), done()], tools=[self.tool])
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        # A new daemon is a new process: what this one held is gone with its servers.
        for held in list(questions._held.values()):
            held.answer(questions.CANCEL)
        questions._held.clear()
        self.restart()
        self.attach_window()
        self.script.append(answering(piece('It was lost.'), done()))
        task = self.reply_to(task['id'], ACCEPTED_ANSWER)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.ended(task['id']), [(self.tool, 'error', executor.LOST)])
        self.assertIn('Tureen’s daemon stopped'.replace('’', "'"), self.told_model())

if __name__ == '__main__':
    unittest.main()
