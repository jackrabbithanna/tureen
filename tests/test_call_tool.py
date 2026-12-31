"""A tool found by `find_tools` called through the fixed tool `call_tool` (WP-454, step 24; `called`, `tools.finding`), against
the scripted server and the scripted host, with no model. The heart: such a call is the outside tool's own from the
executor's first check on, so each thing that holds of a call by its name (the question and its facts, an answer for the
run, an "always", a deny, a limit, When to Ask, a tool switched off, a server left out, a handle in the arguments, the
result and its record) is proved here to hold of one through `call_tool`, against the same call made directly. The tools
sent are the same bytes in every request of a run, whatever is found, asked, restarted or summarised, and in a sub-agent's
beside its parent's. Every reader of a log shows the call as the tool's: the reader the windows draw from, the outline, the
terminal, the check for a stuck run, a summary, a recipe saved from the run. A run of before, whose calls are by name, reads
as it did. The search's own answer is in `test_find_tools`."""
import io
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import test_mcp_runs
from src import called
from src.agent import presets, saving, stuck, summary
from src.agent.request import recipe_params
from src.chat_run import transcript
from src.cli import approver, history, options, runner
from src.cli.output import Output
from src.engine import events as ev
from src.engine import outline
from src.engine import reader as rd
from src.engine import records as rec
from src.settings_registry import MCP_MAX_TOOLS
from src.tools import finding, policy
from src.tools.types import ToolContext, result_bytes
from test_agent_loop import TARGET
from test_agent_subagents import ON, SubagentCase, spawn, wait
from test_chat_run import answering, call, done, piece
from test_find_tools import FIND, PICTURE, Stand, find
from test_mcp_client_forms import tool
from test_mcp_runs import ECHO, RunsCase, tearDownModule  # noqa: F401 -- no server is left running
from test_mcp_tools import ACCEPTED, READ_ONLY, script_of

CALL = called.CALL
CHANGE, MAKE, HUGE = 'scripted__change', 'scripted__make', 'scripted__huge'
MAKE_SCHEMA = {'type': 'object', 'properties': {'title': {'type': 'string'}, 'count': {'type': 'integer'}},
               'required': ['title'], 'additionalProperties': False}
HUGE_SCHEMA = {'type': 'object', 'required': ['title'], 'properties': {
    'title': {'type': 'string', 'description': 'é' * 20_000}}}
MORE = [tool('make', 'Makes a page.', annotations=READ_ONLY, inputSchema=MAKE_SCHEMA),
        tool('huge', 'Has a schema past any model.', annotations=READ_ONLY, inputSchema=HUGE_SCHEMA)]
RUN = {'threadId': 'c', 'runId': 'r', 'messages': [], 'tools': [], 'context': [], 'state': {}, 'forwardedProps': {}}
SAID = {'result': {'content': [{'type': 'text', 'text': 'made'}]}}


def scripted(record, **more):
    made = script_of(record, **more)
    return {**made, 'tools': [*made['tools'], *MORE], 'calls': {**made['calls'], 'make': SAID, 'huge': SAID}}


def through(name, arguments=None, call_id='call_1', **more):
    """A model's call of `call_tool` for `name`; `arguments` as given, left out where None."""
    given = {'name': name, **({} if arguments is None else {'arguments': arguments}), **more}
    return {'id': call_id, 'function': {'name': CALL, 'arguments': given}}


def direct(name, arguments):
    return {'id': 'call_1', 'function': {'name': name, 'arguments': arguments}}


class ReadingTests(unittest.TestCase):
    """`called`: the one reading."""

    def test_a_call_of_an_outside_tool_is_read_through_in_the_form_given(self):
        outer = {'name': ECHO, 'arguments': {'q': 'é'}}
        self.assertEqual(called.called(CALL, outer), (ECHO, {'q': 'é'}))
        self.assertEqual(called.called(CALL, json.dumps(outer)), (ECHO, '{"q": "é"}'))
        for given in (json.dumps(outer), outer):
            self.assertEqual(called.called('kit_read', given), ('kit_read', given))
        self.assertEqual(called.called(CALL, {'name': ' srv.look ', 'arguments': '{"q": 1}'}), ('srv.look', {'q': 1}))
        self.assertEqual(called.called(CALL, '{"name": "srv.look", "arguments": "{\\"q\\": 1}"}'), ('srv.look', '{"q": 1}'))
        self.assertEqual(called.called(CALL, {'name': ECHO}), (ECHO, {}))
        self.assertEqual(called.called(CALL, json.dumps({'name': ECHO})), (ECHO, ''))
        self.assertEqual(called.called(CALL, {'name': ECHO, 'arguments': [1]}), (ECHO, [1]))

    def test_a_call_that_names_no_outside_tool_stays_call_tool_s(self):
        for given in ({'name': 'shell', 'arguments': {}}, {'arguments': {}}, {'name': 3}, [], None, '{"name": "a__b', 'x', ''):
            with self.subTest(given=given):
                self.assertEqual(called.called(CALL, given), (CALL, given))

    def test_a_start_says_its_tool_before_its_arguments_are_read(self):
        event = {'toolCallName': CALL, 'metadata': ev.tureen_metadata(call=through(ECHO, {'q': 'x'}))}
        self.assertEqual(called.of_start(event), ECHO)
        self.assertEqual(called.of_start({'toolCallName': CALL}), CALL)
        self.assertEqual(called.of_start({'toolCallName': 'kit_read', 'metadata': None}), 'kit_read')

    def test_none_of_tureen_s_own_tools_has_the_form_of_an_outside_one(self):
        names = [*presets.LOOP_TOOLS, *presets.SKILL_TOOLS, *presets.FINDING_TOOLS, *presets.FILE_TOOLS]
        self.assertFalse([name for name in names if called.named(name)])
        self.assertEqual(presets.FINDING_TOOLS, (finding.NAME, CALL))


class CallCase(RunsCase):
    """A run over the most outside tools (1), its server's tools those of the script and `make` and `huge`."""
    TOOLS = (ECHO, PICTURE, CHANGE, MAKE, HUGE, 'kit_read')

    def setUp(self):
        made = patch.object(test_mcp_runs, 'script_of', scripted)
        made.start()
        self.addCleanup(made.stop)
        super().setUp()
        self.server_id = self.add(accept=[*ACCEPTED, 'make', 'huge'])
        self.engine.set_setting({'key': MCP_MAX_TOOLS, 'value': 1})

    def one(self, made, *more, tools=None, **fields):
        """A run whose model makes the call `made`, then those of `more`, a reply each, and answers."""
        return self.run_agent(*[[piece(calls=[each]), done()] for each in (made, *more)], [piece('Done.'), done()],
                              tools=list(tools or self.TOOLS), **fields)

    def answered(self, task_id, index=0):
        """The result `index` of the run: (what the model read, its metadata under Tureen's key)."""
        event = self.stored_of(task_id, ev.TOOL_CALL_RESULT)[index]
        return event['content'], self.ours(event)

    def wires(self, calls=None):
        return [json.dumps(made.get('tools')) for made in (self.calls if calls is None else calls)]

    def trust(self, level):
        self.engine.update_server({'id': self.server_id, 'trust': level})


class SameToolsTests(CallCase):
    def assert_same(self, last, count):
        wires = self.wires()
        self.assertEqual(len(wires), count)
        self.assertEqual(len(set(wires)), 1)
        self.assertEqual(self.offered(0)[-len(last):], last)

    def test_the_tools_sent_are_the_same_bytes_through_searches_a_question_and_a_restart(self):
        self.trust('ask')
        task = self.run_agent([piece(calls=[find('say it back')]), done()], [piece(calls=[find('make a page')]), done()],
                              [piece(calls=[through(ECHO, {'q': 'hi'})]), done()], tools=list(self.TOOLS))
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
        self.restart()
        self.script += [answering(piece(calls=[find('say it back')]), done()), answering(piece('Done.'), done())]
        task = self.respond(task['id'], 'allow_once')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assert_same([FIND, CALL], 5)
        self.assertEqual(self.offered(0), ['kit_read', FIND, CALL])
        self.assertEqual(self.called(), ['echo'])
        # What is sent of the call is as the model wrote it, in each later request, before and after the restart.
        for made in self.calls[3:]:
            sent = [each for message in made['messages'] for each in message.get('tool_calls') or ()
                    if each['function']['name'] == CALL]
            self.assertEqual(sent, [through(ECHO, {'q': 'hi'})])
            answers = [message for message in made['messages'] if message.get('tool_name') == CALL]
            self.assertEqual([message['tool_call_id'] for message in answers], ['call_1'])
        # Each request begins with the one before it, whole.
        for before, after in zip(self.calls, self.calls[1:]):
            self.assertEqual(json.dumps(after['messages'])[:len(json.dumps(before['messages'])) - 1],
                             json.dumps(before['messages'])[:-1])
        # A tool found twice is given twice, the same.
        found = [event['content'] for event in self.stored_of(task['id'], ev.TOOL_CALL_RESULT) if 'inputSchema' in event['content']]
        self.assertEqual(found[0], found[2])

    def test_a_run_after_a_summary_is_sent_the_same_tools_and_calls_what_was_found_before_it(self):
        long = [[piece(f'{number} ' + 'heron ' * 3000, calls=[find(f'say it back {number}')]), done()] for number in range(4)]
        task = self.run_agent(*long, [piece('Done.'), done()], tools=list(self.TOOLS))
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        before = len(self.calls)
        self.script.append(answering(piece(f'Call {ECHO} through call_tool.'), done()))
        made = self.engine.compact_session({'contextId': task['contextId']})
        self.assertEqual(made['state'], 'started')
        self.assertEqual(self.reach(made['taskId'], *rec.TERMINAL)['status']['state'], rec.COMPLETED)
        self.assertIsNone(self.calls[before]['tools'])
        self.script.clear()
        self.one(through(ECHO, {'q': 'on'}), context_id=task['contextId'])
        self.assertTrue(any('Call scripted__echo through call_tool.' in message['content'] for message in self.calls[-1]['messages']))
        self.assertEqual(self.called(), ['echo'])
        self.assertEqual({*self.wires(self.calls[:before]), *self.wires(self.calls[before + 1:])}, {self.wires()[0]})

    def test_a_restart_between_a_search_s_result_and_the_call_that_uses_it(self):
        self.trust('ask_writes')
        task = self.run_agent([piece(calls=[find('make a page'), through(CHANGE, {'q': 'x'})]), done()], tools=list(self.TOOLS))
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
        self.restart()
        self.script += [answering(piece(calls=[through(MAKE, {'title': 'Heron'}, 'call_2')]), done()), answering(piece('Done.'), done())]
        task = self.respond(task['id'], 'allow_once')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.called(), ['change', 'make'])
        self.assertIn(json.dumps(MAKE_SCHEMA, separators=(',', ':')), json.dumps(self.calls[1]['messages']).replace('\\"', '"'))
        self.assert_same([FIND, CALL], 3)

    def test_after_a_summary_a_call_that_does_not_fit_is_answered_with_the_schema(self):
        long = [[piece(f'{number} ' + 'heron ' * 3000, calls=[call('kit_read', key=str(number))]), done()] for number in range(4)]
        task = self.run_agent([piece(calls=[find('make a page')]), done()], *long, [piece('Done.'), done()], tools=list(self.TOOLS))
        self.script.append(answering(piece(f'Call {MAKE} through call_tool.'), done()))
        made = self.engine.compact_session({'contextId': task['contextId']})
        self.assertEqual(self.reach(made['taskId'], *rec.TERMINAL)['status']['state'], rec.COMPLETED)
        self.script.clear()
        task = self.one(through(MAKE, {'count': 2}), through(MAKE, {'title': 'a', 'count': 2}), context_id=task['contextId'])
        schema = f'The inputSchema of {MAKE}: ' + json.dumps(MAKE_SCHEMA, separators=(',', ':'))
        # The definition the search gave is no longer among what the model is sent.
        self.assertNotIn('inputSchema', json.dumps(self.calls[-3]['messages']))
        self.assertTrue(self.answered(task['id'])[0].endswith(schema))
        self.assertIn(schema, self.calls[-2]['messages'][-1]['content'])
        self.assertEqual(self.called(), ['make'])

    def test_a_chat_s_are_after_a_question_and_a_restart(self):
        self.trust('ask')
        names = (ECHO, PICTURE, MAKE)
        task = self.turn([piece(calls=[find('say it back')]), done()], [piece(calls=[through(ECHO, {'q': 'hi'})]), done()], names=names)
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
        self.restart()
        self.script.append(answering(piece('Echoed.'), done()))
        task = self.respond(task['id'], 'allow_once')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.restart()
        self.turn([piece('Fine.'), done()], names=names, context_id=task['contextId'])
        self.assert_same([FIND, CALL], 4)
        self.assertEqual(self.called(), ['echo'])

    def test_a_chat_s_are_too_through_its_turns(self):
        task = self.turn([piece(calls=[find('say it back')]), done()], [piece(calls=[through(ECHO, {'q': 'hi'})]), done()],
                         [piece('Echoed.'), done()], names=(ECHO, PICTURE, MAKE))
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        # The next turn needs no search: what was found stands in the conversation.
        task = self.turn([piece(calls=[through(MAKE, {'title': 'a'})]), done()], [piece('Made.'), done()],
                         names=(ECHO, PICTURE, MAKE), context_id=task['contextId'])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assert_same([FIND, CALL], 5)
        self.assertEqual(self.offered(0), [FIND, CALL])
        self.assertIn('inputSchema', json.dumps(self.calls[3]['messages']))
        self.assertEqual(self.called(), ['echo', 'make'])


class SameCallTests(CallCase):
    """A call through `call_tool` against the same call by the tool's name."""
    def both(self, name, arguments, state=rec.COMPLETED, tools=None):
        """The two runs, direct first, each in `state`."""
        made = []
        for given in (direct(name, arguments), through(name, arguments)):
            self.script.clear()
            task = self.one(given, tools=tools)
            self.assertEqual(task['status']['state'], state)
            made.append(task['id'])
        return made

    def facts(self, task_id):
        item = self.asked(task_id)
        facts = dict(self.ours(item))
        # The id of the reply that made the call (WP-461), another in each run.
        reply = facts.pop('round')
        self.assertTrue(isinstance(reply, str) and reply, reply)
        return item['reason'], item['message'], item['responseSchema'], facts

    def record(self, task_id):
        """What the run's log keeps of its one call: its result's words and metadata, and whose tool it was."""
        content, ours = self.answered(task_id)
        start, = self.stored_of(task_id, ev.TOOL_CALL_START)
        kept = {key: value for key, value in ours.items() if key not in ('elapsedSeconds', 'artifactUrls', 'artifactUrl')}
        return content, kept, self.ours(start).get('outside')

    def test_a_call_that_runs_leaves_the_same_result_and_record(self):
        one, other = self.both(ECHO, {'q': 'hi'})
        self.assertEqual(self.record(one), self.record(other))
        self.assertEqual(self.record(other)[2], {'serverId': self.server_id, 'server': 'scripted', 'tool': 'echo'})
        self.assertEqual(self.called(), ['echo', 'echo'])
        # The log keeps the call as the model wrote it.
        start, = self.stored_of(other, ev.TOOL_CALL_START)
        written, = [row['content'] for row in self.db.runs.read_events(other) if row['type'] == ev.TOOL_CALL_START]
        self.assertEqual((start['toolCallName'], json.loads(written)), (CALL, {'name': ECHO, 'arguments': {'q': 'hi'}}))
        self.assertEqual(self.ours(start)['call'], through(ECHO, {'q': 'hi'}))

    def test_the_question_s_facts_are_the_same_member_for_member(self):
        self.trust('ask')
        for name in (ECHO, CHANGE):
            with self.subTest(name=name):
                one, other = self.both(name, {'q': 'hi'}, rec.AUTH_REQUIRED)
                self.assertEqual(self.facts(one), self.facts(other))
                self.assertEqual(self.facts(other)[3]['tool'], name)
        self.assertEqual(self.called(), [])
        self.respond(other, ('reject_once', 'Not now.'))
        self.assertEqual(self.ended(other), [(CALL, ev.ENDED_REFUSED, 'rejected')])
        self.assertIn('Not now.', self.answered(other)[0])
        self.assertIn(CHANGE, self.answered(other)[0])
        self.assertNotIn(CALL, self.answered(other)[0])

    def test_allowed_for_the_run_covers_the_later_ones_either_way(self):
        self.trust('ask')
        task = self.one(through(CHANGE, {'q': 'one'}), through(CHANGE, {'q': 'two'}), direct(CHANGE, {'q': 'three'}))
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
        task = self.respond(task['id'], 'allow_run')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.called(), ['change'] * 3)

    def test_an_always_writes_the_tool_s_own_rule_which_covers_both(self):
        self.trust('ask')
        task = self.one(through(ECHO, {'q': 'one'}))
        task = self.respond(task['id'], 'allow_always')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        rule, = self.db.rules.rules()
        self.assertEqual((rule['kind'], rule['effect'], rule['tool'], rule['server_id']),
                         ('mcp_tool', 'allow', 'echo', self.server_id))
        self.both(ECHO, {'q': 'again'})
        self.assertEqual(self.called(), ['echo'] * 3)
        # Never another tool of the server's.
        self.both(CHANGE, {'q': 'x'}, rec.AUTH_REQUIRED)

    def test_a_deny_rule_holds(self):
        self.engine.write(lambda: self.db.rules.add('mcp_tool', 'deny', tool='echo', server_id=self.server_id))
        one, other = self.both(ECHO, {'q': 'hi'})
        self.assertEqual(self.record(one), self.record(other))
        self.assertEqual(self.answered(other)[1]['code'], policy.DENY)
        self.assertEqual(self.called(), [])

    def test_when_to_ask_of_the_server_and_of_the_tool(self):
        for server, own, state in ((policy.ASK, policy.NEVER_ASK, rec.COMPLETED), (policy.NEVER_ASK, policy.ASK, rec.AUTH_REQUIRED),
                                   (policy.ASK_WRITES, None, rec.AUTH_REQUIRED), (policy.NEVER_ASK, None, rec.COMPLETED)):
            with self.subTest(server=server, own=own):
                self.trust(server)
                self.engine.write(lambda own=own: self.db.servers.set_tool(self.server_id, 'change', trust=own))
                self.context.outside_tools.refresh(self.server_id)
                self.both(CHANGE, {'q': 'x'}, state)

    def test_the_limit_of_calls_counts_and_stops_them(self):
        self.engine.set_setting({'key': policy.MAX_TOOL_CALLS, 'value': 1})
        task = self.one(through(ECHO, {'q': 'one'}), through(ECHO, {'q': 'two'}))
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        self.assertEqual(self.ours(self.asked(task['id']))['limit']['key'], policy.MAX_TOOL_CALLS)
        self.assertEqual(self.called(), ['echo'])

    def test_a_tool_not_chosen_or_of_a_server_left_out(self):
        one, other = self.both('scripted__files_read', {'q': 'x'})
        self.assertEqual(self.record(one), self.record(other))
        self.assertEqual(self.answered(other)[1]['code'], policy.SWITCHED_OFF)
        self.holder.down.add(self.server_id)
        self.outside.end(self.server_id)
        second = self.add('other')
        self.assertTrue(second)
        task = self.one(through(ECHO, {'q': 'x'}), tools=[ECHO, 'other__echo', 'other__picture'])
        content, ours = self.answered(task['id'])
        self.assertEqual((ours['ending'], ours['code']), (ev.ENDED_INVALID, 'unknown'))
        words = 'The server scripted is not available in this run, so {} cannot be called. Go on without it.'
        self.assertEqual(content, words.format(ECHO))
        # So too of one not chosen, of one written with a dot, and where what is left is not over the limit.
        for name, most in ((PICTURE, 1), ('scripted.echo', 1), (ECHO, 40)):
            with self.subTest(name=name, most=most):
                self.engine.set_setting({'key': MCP_MAX_TOOLS, 'value': most})
                self.script.clear()
                task = self.one(through(name, {'q': 'x'}), tools=[ECHO, 'other__echo', 'other__picture'])
                self.assertEqual(self.answered(task['id'])[0], words.format(name))
        self.assertEqual(self.called(), [])

    def test_a_handle_in_the_arguments_is_put_in_and_said(self):
        store = call('kit_store', kind='text', text='blue')
        records = []
        for given in (direct(ECHO, {'q': 'a {{text#1}} one'}), through(ECHO, {'q': 'a {{text#1}} one'}),
                      through(ECHO, '{"q": "a {{text#1}} one"}')):
            task = self.one(store, given, tools=[*self.TOOLS, 'kit_store'])
            self.assertEqual(task['status']['state'], rec.COMPLETED)
            content, ours = self.answered(task['id'], 1)
            put, = ours['putIn']
            self.assertEqual(put['handle'], 'text#1')
            records.append((content, {key: value for key, value in put.items() if key != 'artifactUrl'}))
        self.assertEqual(records[0], records[1])
        self.assertEqual(records[0], records[2])
        with open(self.recorded_at, encoding='utf-8') as file:
            sent = [json.loads(line)['params']['arguments'] for line in file if '"tools/call"' in line]
        self.assertEqual(sent, [{'q': 'a blue one'}] * 3)
        # One that names nothing is refused as a direct call's is.
        one, other = self.both(ECHO, {'q': '{{text#9}}'})
        self.assertEqual(self.record(one)[:2], self.record(other)[:2])
        self.assertEqual(self.answered(other)[1]['code'], 'arguments')

    def test_a_call_allowed_after_another_tool_was_switched_off_still_runs(self):
        # Over the limit by one: with one switched off as the question waits, the run no longer searches.
        self.engine.set_setting({'key': MCP_MAX_TOOLS, 'value': 4})
        self.trust('ask')
        made = []
        for given in (direct(ECHO, {'q': 'hi'}), through(ECHO, {'q': 'hi'})):
            self.engine.write(lambda: self.db.servers.set_tool(self.server_id, 'huge', is_enabled=True))
            self.outside.refresh(self.server_id)
            self.script.clear()
            task = self.one(given)
            self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
            self.assertEqual(self.offered(-1), ['kit_read', FIND, CALL])
            self.engine.write(lambda: self.db.servers.set_tool(self.server_id, 'huge', is_enabled=False))
            self.outside.refresh(self.server_id)
            task = self.respond(task['id'], 'allow_once')
            self.assertEqual(task['status']['state'], rec.COMPLETED)
            self.assertNotIn(CALL, self.offered(-1))
            made.append(self.record(task['id']))
        self.assertEqual(made[0], made[1])
        self.assertEqual(self.called(), ['echo', 'echo'])

    def test_a_later_run_that_does_not_search_runs_a_call_written_through_call_tool(self):
        task = self.one(find('make a page'), through(MAKE, {'title': 'a'}))
        self.engine.set_setting({'key': MCP_MAX_TOOLS, 'value': 40})
        records = []
        for given in (direct(MAKE, {'title': 'b'}), through(MAKE, {'title': 'b'})):
            later = self.one(given, context_id=task['contextId'])
            self.assertNotIn(CALL, self.offered(-1))
            # Each result is stored under the session's next handle.
            records.append(json.dumps(self.record(later['id'])).replace(f'text#{len(records) + 2}', 'text#N'))
        self.assertEqual(records[0], records[1])
        self.assertEqual(self.called(), ['make'] * 3)
        # What does not fit is said as of a direct call, and one switched off is refused as it.
        for name, arguments in ((MAKE, {'count': 2}), ('scripted__files_read', {'q': 'x'})):
            one, other = self.both(name, arguments)
            self.assertEqual(self.record(one), self.record(other))
        self.assertEqual(self.called(), ['make'] * 3)

    def test_a_direct_call_of_a_tool_held_back_still_runs_with_nothing_said(self):
        task = self.one(direct(ECHO, {'q': 'hi'}))
        self.assertEqual(self.ended(task['id']), [(ECHO, ev.ENDED_OK, None)])
        self.assertNotIn(CALL, self.answered(task['id'])[0])

    def test_a_server_s_tool_written_with_a_dot(self):
        task = self.one(through('scripted.files.read', {'q': 'x'}), tools=[*self.TOOLS, 'scripted__files_read'])
        self.assertEqual(self.ended(task['id']), [(CALL, ev.ENDED_OK, None)])
        self.assertEqual(self.called(), ['files.read'])


class WrongTests(CallCase):
    def said(self, made, code, ending=ev.ENDED_INVALID, tools=None):
        self.script.clear()
        task = self.one(made, tools=tools)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        content, ours = self.answered(task['id'])
        self.assertEqual((ours['ending'], ours.get('code')), (ending, code), content)
        # The model reads it as the answer of the call it made, whose words stay as written.
        self.assertEqual((self.calls[-1]['messages'][-1]['content'], self.calls[-1]['messages'][-1]['tool_name']),
                         (content, CALL))
        self.assertEqual(self.called(), [])
        return content

    def test_a_name_that_is_none(self):
        for name in ('scripted__nothing', 'make'):
            self.assertEqual(self.said(through(name, {'title': 'x'}), 'unknown'),
                             f'There is no outside tool named {name} in this run. Find the tool with find_tools, and call it '
                             'by the name given.')

    def test_one_of_tureen_s_own(self):
        for name in ('kit_read', FIND, CALL):
            self.assertEqual(self.said(through(name, {'key': 'a'}), 'arguments'),
                             f'{name} is one of your own tools: call it directly, by its name, not through call_tool.')
        self.assertEqual(self.kit['kit_read'].calls, [])

    def test_the_form_itself(self):
        words = f'The arguments of {MAKE} must be a JSON object, with what its inputSchema asks for.'
        self.assertEqual(self.said(through(MAKE, [1]), 'arguments'), words)
        self.assertEqual(self.said(through(MAKE, 'title'), 'arguments'), words)
        self.assertEqual(self.said(through(MAKE), 'arguments'),
                         f'call_tool needs the arguments of {MAKE}, as {{"name": "{MAKE}", "arguments": {{…}}}}: a JSON '
                         'object, {} where the tool takes none.')
        self.assertEqual(self.said(through(MAKE, {'title': 'a'}, count=2), 'arguments'),
                         'call_tool takes name and arguments alone: put count inside arguments.')
        for name in ('', None):
            self.assertEqual(self.said(through(name, {'title': 'x'}), 'arguments'),
                             'call_tool needs the name of the tool to call, as {"name": "…", "arguments": {…}}: a tool '
                             'find_tools gave, by its name.')

    def test_arguments_that_do_not_fit_are_answered_with_the_schema(self):
        content = self.said(through(MAKE, {'count': 2}), 'arguments')
        wrong, schema = content.split('\n')
        self.assertIn('title', wrong)
        self.assertEqual(schema, f'The inputSchema of {MAKE}: ' + json.dumps(MAKE_SCHEMA, separators=(',', ':')))
        # A direct call's words are as they were.
        task = self.one(direct(MAKE, {'count': 2}))
        self.assertEqual(self.answered(task['id'])[0], wrong)

    def test_the_schema_is_given_only_of_a_tool_the_search_would_give(self):
        # One switched off for the run, its schema short or too long to give.
        for name in (MAKE, HUGE):
            tools = [each for each in self.TOOLS if each != name] + ['read_result']
            content = self.said(through(name, {'count': 2}), 'arguments', tools=tools)
            self.script.clear()
            self.assertEqual(content, self.answered(self.one(direct(name, {'count': 2}), tools=tools)['id'])[0])
            self.assertNotIn('inputSchema', content)
            self.assertNotIn('text#', content)
        # One a chat may not choose: a chat does not start with one chosen, so the mark is gone as the search is made.
        made = []
        with patch.object(finding, 'chat_may_choose', lambda each: each.name != MAKE):
            for given in (direct(MAKE, {'count': 2}), through(MAKE, {'count': 2})):
                task = self.turn([piece(calls=[given]), done()], [piece('Done.'), done()], names=(ECHO, PICTURE, MAKE))
                made.append(self.answered(task['id'])[0])
        self.assertEqual(made[0], made[1])
        self.assertNotIn('inputSchema', made[1])

    def test_a_schema_too_long_is_stored_once_and_named_and_the_same_failure_is_seen_as_the_same(self):
        self.script.clear()
        wrong = [[piece(calls=[through(HUGE, {'nothing': 1})]), done()]] * 4
        task = self.run_agent(*wrong, tools=[*self.TOOLS, 'read_result'])
        self.assertEqual(self.ours(self.closing(task['id'])).get('stuck'), stuck.REPEATED_ERROR)
        said = {event['content'] for event in self.stored_of(task['id'], ev.TOOL_CALL_RESULT)}
        self.assertEqual(len(said), 1)
        content, = said
        self.assertTrue(content.endswith(f'\nThe definition of {HUGE} is too long to give here: read_result {{"result": '
                                         '{"ref": "text#1"}} reads it a page at a time.'), content)
        row = self.db.artifacts.find(task['contextId'], 'text#1')
        self.assertIsNotNone(row)
        self.assertIsNone(self.db.artifacts.find(task['contextId'], 'text#2'))

    def test_a_chat_s_tool_that_is_not_read_only_is_refused_as_a_direct_call_is(self):
        # A chat does not start with one chosen, so that a chat may use it is taken back once the run has begun.
        made = []
        for given in (direct(ECHO, {'q': 'x'}), through(ECHO, {'q': 'x'})):
            def chat(kwargs, given=given):
                for each in (self.context.tools.get(ECHO), self.context.tools.get(PICTURE)):
                    each.chat_use = lambda: 'unmarked'
                yield from (piece(calls=[given]), done())
            self.script += [chat]
            task = self.turn([piece('Done.'), done()], names=(ECHO, PICTURE))
            for each in (self.context.tools.get(ECHO), self.context.tools.get(PICTURE)):
                del each.chat_use
            self.assertEqual(task['status']['state'], rec.COMPLETED)
            made.append(self.answered(task['id']))
        self.assertEqual(made[0], made[1])
        self.assertEqual((made[1][1]['ending'], made[1][1]['code']), (ev.ENDED_REFUSED, policy.CHAT))

    def test_a_call_of_no_tool_in_a_run_that_does_not_search_is_an_unknown_tool_s(self):
        self.engine.set_setting({'key': MCP_MAX_TOOLS, 'value': 40})
        content = self.said(through('scripted__nothing', {'title': 'x'}), 'unknown')
        self.assertTrue(content.startswith('Unknown tool: call_tool. The tools available are: '), content)

    def test_arguments_of_call_tool_that_are_no_object_are_a_malformed_call(self):
        task = self.one({'id': 'call_1', 'function': {'name': CALL, 'arguments': 'not an object'}})
        self.assertEqual(self.ended(task['id']), [(CALL, ev.ENDED_INVALID, 'malformed')])


class SmallTests(unittest.TestCase):
    """What a small model reads: the search's answer and an error with a schema fit the figure."""

    def test_an_error_with_its_schema_fits_or_says_where_it_is(self):
        stored = []

        def store(kind, **what):
            stored.append(what)
            return f'{kind}#{len(stored)}'
        stand = Stand('look', 'Looks.', schema={'type': 'object', 'properties': {'q': {'type': 'string',
                                                                                       'description': 'w' * 1200}}})
        caller = finding.CallTool(finding.FindTools([stand]))
        for figure, whole in ((1024, False), (4096, True), (None, True)):
            ctx = ToolContext(result_bytes=figure, store_artifact=store, reads_results=True)
            for _time in range(2):
                said = caller.schema(stand, 'q must be a string.', ctx)
                self.assertLessEqual(len(said.encode()), result_bytes(ctx))
                self.assertEqual('The inputSchema of srv__look: {' in said, whole)
        self.assertEqual(stored, [{'structured': finding.definition(stand)}])
        said = caller.schema(stand, 'q must be a string.', ToolContext(result_bytes=1024))
        self.assertEqual(said, 'q must be a string.\nThe inputSchema of srv__look is too long to give here.')


class ReadersTests(CallCase):
    def read(self, task):
        reader = rd.RunReader(task['id'])
        reader.feed_rows(self.db.runs.read_events(task['id']))
        self.assertIsNone(reader.fault)
        return reader

    def calls_in(self, tree):
        return [(item['fields']['name'], item['fields']['arguments']) for item in rd.find_all(tree, rd.TOOL_CALL)]

    def ran(self):
        task = self.one(find('make a page'), through(MAKE, {'title': 'Heron'}), through('kit_read', {'key': 'a'}))
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        return task

    def test_the_reader_the_outline_the_store_and_the_export_say_the_tool_called(self):
        task = self.ran()
        tree = self.read(task).tree()
        self.assertEqual(self.calls_in(tree)[1:], [(MAKE, '{"title": "Heron"}'),
                                                   (CALL, '{"name": "kit_read", "arguments": {"key": "a"}}')])
        run = self.db.runs.get_run(task['id'])
        found = outline.outline(run, self.db.runs.outline_events(task['id'], outline.KINDS))
        self.assertEqual([(each['name'], each['count'], each['failed']) for each in found['tools']],
                         [(FIND, 1, 0), (MAKE, 1, 0), (CALL, 1, 1)])
        self.assertEqual([each['tool'] for each in self.db.runs.calls_of(run_id=task['id'])], [FIND, MAKE, CALL])

    def test_the_reader_names_the_tool_while_the_call_is_written(self):
        reader = rd.RunReader('r')
        events = [ev.run_started('c', 'r', RUN), ev.tool_call_start('1', CALL, metadata=ev.tureen_metadata(
            call=through(ECHO, {'q': 'x'})))]
        text = json.dumps({'name': ECHO, 'arguments': {'q': 'x'}})
        events += [ev.tool_call_args('1', text[:9]), ev.tool_call_args('1', text[9:]), ev.tool_call_end('1')]
        seen = []
        number = 0
        for event in events:
            passing = event['type'] == ev.TOOL_CALL_ARGS  # a piece as it is written has no number
            number += not passing
            reader.feed(None if passing else number, event)
            seen += [each[0] for each in self.calls_in(reader.tree())]
        self.assertEqual(set(seen), {ECHO})
        self.assertEqual(self.calls_in(reader.tree()), [(ECHO, '{"q": "x"}')])

    def test_the_terminal_s_trace_steps_refusal_and_history(self):
        err = io.StringIO()
        printer = runner.Printer(Output(io.StringIO(), err), options.Options(trace=True), False)
        text = json.dumps({'name': ECHO, 'arguments': {'q': 'x'}})
        for event in (ev.tool_call_start('1', CALL, metadata=ev.tureen_metadata(call=through(ECHO, {'q': 'x'}))),
                      ev.tool_call_args('1', text), ev.tool_call_end('1'),
                      ev.tool_call_result('m', '1', 'No.', metadata=ev.tureen_metadata(ending=ev.ENDED_REFUSED, code='deny'))):
            printer.take(None, event)
        self.assertIn(f'Calls {ECHO} with {{"q": "x"}}', err.getvalue())
        self.assertNotIn(CALL, err.getvalue())
        self.assertEqual(printer.calls, {'1': [ECHO, '{"q": "x"}']})
        self.assertEqual((printer.refusal.tool, printer.refusal.arguments), (ECHO, '{"q": "x"}'))

    def test_the_terminal_s_question_and_history(self):
        self.trust('ask')
        said = []
        for given in (direct(ECHO, {'q': 'lanterns'}), through(ECHO, {'q': 'lanterns'})):
            self.script.clear()
            task = self.one(given)
            asked = self.asked(task['id'])
            printer = runner.Printer(Output(io.StringIO(), io.StringIO()), options.Options(), False)
            for row in self.db.runs.read_events(task['id']):  # what `Runner` hands the approver of the call asked about
                event = row['event']
                if row['type'] in (ev.TOOL_CALL_START, ev.TOOL_CALL_END):
                    printer.take(None, event)
                if row['type'] == ev.TOOL_CALL_START:
                    printer.take(None, ev.tool_call_args(event['toolCallId'], row['content']))
            name, arguments = printer.calls[asked['toolCallId']]
            shown = approver.question_lines(asked, {'name': name, 'arguments': arguments})
            tree = self.read(task).tree()
            lines = [line for line in history.Shown({'kind': 'agent'}, lambda one: '').lines([(self.db.runs.get_run(task['id']), tree)])
                     if ECHO in line or 'lanterns' in line or 'From outside' in line]
            self.assertTrue(lines)
            said.append((shown, lines))
        self.assertEqual(said[0], said[1])
        self.assertIn('lanterns', '\n'.join(map(str, said[1][0])))

    def test_a_stuck_run_and_a_summary_go_by_the_tool_called(self):
        start = ev.tool_call_start('1', CALL, metadata=ev.tureen_metadata(call=through(ECHO, {'q': 'x'})))
        same = ev.tool_call_start('1', ECHO, metadata=ev.tureen_metadata(call=direct(ECHO, {'q': 'x'})))
        self.assertEqual(stuck._call_of(start), stuck._call_of(same))
        other = ev.tool_call_start('1', CALL, metadata=ev.tureen_metadata(call=through(CHANGE, {'q': 'x'})))
        self.assertNotEqual(stuck._call_of(start), stuck._call_of(other))
        for ids in (True, False):
            made = through(ECHO, {'q': 'x'})
            answer = {'role': 'tool', 'content': 'echoed', 'tool_name': CALL, **({'tool_call_id': 'call_1'} if ids else {})}
            if not ids:
                del made['id']
            items = [SimpleNamespace(message=message) for message in (
                {'role': 'assistant', 'content': '', 'tool_calls': [made]}, answer)]
            self.assertEqual(summary._rendered(items),
                             [f'Assistant called {ECHO} with {{"q": "x"}}', f'Result of {ECHO}: echoed'])

    def test_a_run_saved_as_a_recipe_has_the_tool_s_own_step_and_plays_without_a_search(self):
        task = self.ran()
        calls = []
        results = {event['toolCallId']: self.ours(event) for event in self.stored_of(task['id'], ev.TOOL_CALL_RESULT)}
        for item in rd.find_all(self.read(task).tree(), rd.TOOL_CALL):  # as `AgentView._run_calls` gathers them
            fields = item['fields']
            if fields['ending'] == ev.ENDED_OK and fields['name'] not in presets.FINDING_TOOLS:
                ours = results[item['id'].rpartition(':')[2]]
                calls.append(saving.Call(fields['name'], fields['name'], json.loads(fields['arguments']), *saving.made_by(ours)))
        saved = saving.steps_document('Saved', '', calls, {})
        self.assertIsNone(saved.unsaved)
        self.assertEqual([(step['tool'], step['args']) for step in saved.document['steps']], [(MAKE, {'title': 'Heron'})])
        asked = len(self.calls)
        # Chosen in the tab it is played in, as any outside tool.
        played = self.engine.send(recipe_params(document=saved.document, session_settings={'request': {'tools': [MAKE]}}))
        self.assertEqual(self.reach(played['id'], *rec.TERMINAL, *rec.WAITING)['status']['state'], rec.COMPLETED,
                         self.closing(played['id']))
        self.assertEqual((self.called(), len(self.calls)), (['make', 'make'], asked))
        self.assertEqual(self.ended(played['id']), [(MAKE, ev.ENDED_OK, None)])

    def test_the_chat_s_export_gives_the_call_and_its_answer_as_the_tool_s(self):
        task = self.turn([piece(calls=[through(ECHO, {'q': 'hi'})]), done()], [piece('Echoed.'), done()], names=(ECHO, PICTURE))
        made = transcript(self.read(task).tree(), lambda one: None,
                          lambda text, thinking, metadata: {'role': 'assistant', 'content': text})
        self.assertEqual([each['function'] for message in made for each in message.get('tool_calls') or ()],
                         [{'name': ECHO, 'arguments': {'q': 'hi'}}])
        self.assertEqual([message['tool_name'] for message in made if message['role'] == 'tool'], [ECHO])

    def test_a_log_of_before_goes_on_with_its_call_by_name(self):
        """A run that waits on a call by a found tool's name, its log written over as it was before WP-454."""
        self.trust('ask')
        task = self.one(find('say it back'), direct(ECHO, {'q': 'hi'}))
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
        definition = {'name': ECHO, 'description': self.context.tools.get(ECHO).description,
                      'inputSchema': self.context.tools.get(ECHO).input_schema}
        old = (f'Found 1: {ECHO}. Each is now among your tools; call it by its name.\n'
               + json.dumps({'tools': [definition]}, separators=(',', ':')))
        find_tools = {'name': FIND, 'description': 'Finds tools of outside MCP servers you may use in this run: 5 of them, too many '
                      'to list here. Give words for what you need, or a tool\'s name; the best matches come back with their names, '
                      'descriptions and input schemas, and from then on each is among your tools, to call by its name.',
                      'parameters': finding.INPUT}
        changed = 0
        with self.db.runs._get_conn() as conn:
            session, ordinal = conn.execute('SELECT session_id, ordinal FROM runs WHERE id=?', (task['id'],)).fetchone()
            for row in self.db.runs.read_events(task['id']):
                event = row['event']
                if event['type'] == ev.RUN_STARTED:
                    event['input']['tools'] = [each for each in event['input']['tools'] if each['name'] not in (FIND, CALL)] + [find_tools]
                elif event['type'] == ev.TOOL_CALL_RESULT:
                    event['content'] = old
                    ours = event['metadata'][ev.TUREEN]
                    ours.update(facts={'found': [ECHO]}, structured={'tools': [definition]})
                else:
                    continue
                changed += 1
                conn.execute('UPDATE run_events SET event=? WHERE session_id=? AND ordinal=? AND sequence=?',
                             (json.dumps(event), session, ordinal, row['sequence']))
            conn.commit()
        self.assertEqual(changed, 2)
        self.assertNotIn(CALL, json.dumps([event for _s, event in self.stored(task['id'])]))
        self.db.runs.rebuild_session(session)
        self.restart()
        before = len(self.calls)
        self.script.clear()
        self.script += [answering(piece(calls=[direct(ECHO, {'q': 'again'})]), done()), answering(piece('Done.'), done())]
        task = self.respond(task['id'], 'allow_run')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.called(), ['echo'] * 2)
        self.assertIn(old, [message['content'] for message in self.calls[before]['messages']])
        for index in (before, before + 1):
            self.assertEqual(self.offered(index), ['kit_read', FIND, CALL])
        # Every reader takes it, and the session's next run goes on from it.
        self.assertEqual([name for name, _arguments in self.calls_in(self.read(task).tree())], [FIND, ECHO, ECHO])
        self.trust('never_ask')
        task = self.one(through(ECHO, {'q': 'more'}), context_id=task['contextId'])
        self.assertEqual((task['status']['state'], self.called()), (rec.COMPLETED, ['echo'] * 3))

    def test_calls_by_name_and_through_call_tool_stand_beside_each_other_in_a_session(self):
        task = self.one(find('say it back'), direct(ECHO, {'q': 'hi'}))
        task = self.one(direct(ECHO, {'q': 'again'}), through(ECHO, {'q': 'more'}), context_id=task['contextId'])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.called(), ['echo'] * 3)
        names = [each['function']['name'] for message in self.calls[-1]['messages'] for each in message.get('tool_calls') or ()]
        self.assertEqual(names, [FIND, ECHO, ECHO, CALL])


class ChildTests(CallCase, SubagentCase):
    def test_a_sub_agent_s_search_changes_neither_its_list_nor_its_parent_s(self):
        self.child('Look.', answering(piece(calls=[find('say it back')]), done()),
                   answering(piece(calls=[through(ECHO, {'q': 'hi'})]), done()), answering(piece('It echoed.'), done()))
        task = self.run_agent([piece(calls=[spawn('Look.', name='a')]), done()], [piece(calls=[wait('a', seconds=30)]), done()],
                              [piece(calls=[find('make a page')]), done()], [piece('Done.'), done()],
                              tools=list(dict.fromkeys([*ON, *self.TOOLS])))
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        child = self.asked['Look.']
        for calls in (self.calls, child):
            self.assertGreaterEqual(len(calls), 3)
            self.assertEqual(len(set(self.wires(calls))), 1)
            self.assertEqual([each['function']['name'] for each in calls[0]['tools']][-2:], [FIND, CALL])
        self.assertEqual(self.called(), ['echo'])

    def test_a_sub_agent_with_fewer_tools_is_refused_the_rest_as_by_name(self):
        for tools in ([ECHO, PICTURE], [ECHO]):  # it searches, and it does not
            task_words = f'Look with {len(tools)}.'
            self.child(task_words, answering(piece(calls=[direct(MAKE, {'title': 'a'})]), done()),
                       answering(piece(calls=[through(MAKE, {'title': 'a'})]), done()), answering(piece('No.'), done()))
            task = self.run_agent([piece(calls=[spawn(task_words, name='a', tools=tools)]), done()],
                                  [piece(calls=[wait('a', seconds=30)]), done()], [piece('Done.'), done()],
                                  tools=list(dict.fromkeys([*ON, *self.TOOLS])))
            self.assertEqual(task['status']['state'], rec.COMPLETED)
            self.assertEqual(CALL in json.dumps(self.asked[task_words][0]['tools']), len(tools) == 2)
            self.assert_refused_alike([event for event in self.stored_of(task['id'], ev.TOOL_CALL_RESULT)
                                       if event.get('subagentRunId')])

    def test_an_outside_client_s_agent_is_refused_as_by_name(self):
        self.db.settings.add_allowed_model('mcp', TARGET['hostId'], TARGET['model'])
        for tools, name in (([ECHO, PICTURE], MAKE), ([ECHO], MAKE)):
            with self.subTest(tools=tools, name=name):
                self.script.clear()
                task = self.one(direct(name, {'title': 'a'}), through(name, {'title': 'a'}), tools=tools, profile='mcp')
                self.assertEqual(task['status']['state'], rec.COMPLETED)
                self.assert_refused_alike(self.stored_of(task['id'], ev.TOOL_CALL_RESULT))

    def assert_refused_alike(self, results):
        one, other = [(event['content'], self.ours(event)['ending'], self.ours(event)['code']) for event in results]
        self.assertEqual(one, other)
        self.assertEqual(one[1:], (ev.ENDED_REFUSED, policy.SWITCHED_OFF))
        self.assertEqual(self.called(), [])


if __name__ == '__main__':
    unittest.main()
