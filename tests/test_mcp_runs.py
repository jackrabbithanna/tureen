"""Outside MCP servers' tools in runs (step 6, WP-158), against the scripted server (`mcp_server_script.py`) and the
chat's scripted host, with no model: an agent run and a chat each use an outside tool, the server started first as a
step of the run; a session with none chosen offers none, and a call of one is refused; over `mcp_client.max_tools` a
run and a chat still start (the search tool, WP-160: `test_find_tools.py`); a required server that does not start fails the run before its first request, and one that is
not required has its tools left out; a start out of time asks to try again with twice the time, or to go on without;
a start cancelled alone; a tool that asks a model inside the run sends that model no tools; the record names the
server of an outside call; a recipe naming an outside tool switched off, not accepted or gone says which; and the
windows are told when the tools change.

The waits are generous where a slow machine must start Python in time. Every server ends by itself at its script's
`life`; the tests end their connections and look at the end that no process of theirs is left."""
import json
import os
import sys
import threading
import time
import unittest
from unittest.mock import patch

from engine_kind import until
from host_kit import MemoryKeys
from src.cli import history
from src.engine import events as ev
from src.engine import own
from src.engine import records as rec
from src.mcp import client
from src.settings_registry import MCP_MAX_TOOLS
from src.tools import starting
from test_agent_loop import AgentCase, TARGET
from test_chat_run import answering, call, done, piece
from test_mcp_client_stdio import LIFE, SCRIPT, STARTED, gone
from test_mcp_tools import ACCEPTED, TOOLS, Holder, script_of
from src.agent.loop import send_params

WAIT = 60.0
ECHO = 'scripted__echo'


def tearDownModule():
    end = time.monotonic() + LIFE + 5
    while time.monotonic() < end and not all(gone(pid) for pid in STARTED):
        time.sleep(0.1)
    left = [pid for pid in STARTED if not gone(pid)]
    assert not left, f'Processes left running: {left}'


class Flaky(Holder):
    """The tests' holder, whose servers can be made down (`down`: their start fails at once), slow (`slow`: the
    next so many starts of the server are of a program that never answers, so they run out of time) or held (`held`:
    a start waits on the event given before it goes on)."""

    def __init__(self, *args, **options):
        super().__init__(*args, **options)
        self.down: set = set()
        self.slow: dict = {}
        self.held: dict = {}  # server id -> an Event its starts wait on (at most WAIT) before they go on
        self.waiting: set = set()  # the servers whose start has come to wait on its event

    def _made(self, server, seconds):
        if server['id'] in self.down:
            raise client.StartFailed(f'The server {server["name"]} could not be started: it is down for the test')
        gate = self.held.get(server['id'])
        if gate is not None:
            self.waiting.add(server['id'])
            gate.wait(WAIT)
        if self.slow.get(server['id']):
            self.slow[server['id']] -= 1
            server = dict(server, arguments=[str(SCRIPT), json.dumps({'life': LIFE, 'hang': True})])
        return super()._made(server, seconds)


class RunsCase(AgentCase):
    """An agent's runs and a chat's turns over the scripted host, with outside servers of the scripted program kept
    through the repository and reached through the tests' holder (`Flaky`), as the daemon reaches them."""

    def setUp(self):
        self.records = 0
        self.credentials = MemoryKeys()  # never the desktop's keyring
        keys = patch('src.app_context.CredentialStore', lambda: self.credentials)
        keys.start()
        self.addCleanup(keys.stop)
        super().setUp()

    def open(self):
        runtime = super().open()
        self.outside = runtime.context.outside_tools
        holder = Flaky(self.folder, self.credentials, '0.0-test', start_seconds=lambda: WAIT, ending=(5.0, 5.0),
                       kill_seconds=5.0, keep=self._keep, remember=self._remember)
        self.holder = holder
        self.outside.attach(holder)
        self.addCleanup(self._ended, holder)
        return runtime

    def _keep(self, server_id, tools):
        store = self.db.servers
        self.engine.write(lambda: store.keep_tool_list(server_id, tools))
        self.outside.refresh(server_id)

    def _remember(self, server_id, revision):
        store = self.db.servers
        self.engine.write(lambda: store.remember_form(server_id, revision))

    def _ended(self, holder):
        holder.end_all()
        for made in holder.made:
            if getattr(made, 'pid', None) is not None:
                STARTED.append(made.pid)
                until(lambda: gone(made.pid), WAIT, 'A server was left running')

    def add(self, name='scripted', accept=ACCEPTED, **fields) -> str:
        """A server of the scripted program, never asking (`never_ask`), its list read and `accept` accepted, its
        connection then ended so that a run starts it: its id."""
        self.records += 1
        record = os.path.join(self.folder, f'record-{name}-{self.records}')
        store = self.db.servers
        given = dict({'name': name, 'transport': 'stdio', 'command': sys.executable, 'trust': 'never_ask',
                      'arguments': [str(SCRIPT), json.dumps(script_of(record))]}, **fields)
        server_id = self.engine.write(lambda: store.add(given))['id']
        self.outside.tools(store.get(server_id), WAIT)
        self.engine.write(lambda: store.accept(server_id, accept))
        self.outside.refresh(server_id)
        self.outside.end(server_id)
        self.recorded_at = record
        return server_id

    def called(self) -> list:
        try:
            with open(self.recorded_at, encoding='utf-8') as file:
                lines = [json.loads(line) for line in file if line.strip()]
        except FileNotFoundError:
            return []
        return [line['params']['name'] for line in lines if line.get('method') == 'tools/call']

    def reach(self, task_id, *states):
        return until(lambda: self.state(task_id) in states and self.task(task_id), WAIT,
                     f'The run did not reach {states}; it is {self.state(task_id)}')

    def go(self, *replies, tools=None, prompt='Do it.'):
        """An agent's run with `tools` on, its model giving `replies`; the task once it waits or ends."""
        fields = {'tools': tools} if tools is not None else {}
        return self.run_agent(*replies, prompt=prompt, **fields)

    def offered(self, index=0) -> list:
        return [tool['function']['name'] for tool in self.calls[index].get('tools') or ()]

    def server_starts(self, task_id) -> list:
        """Each outside server's start in the run: (its server, how it ended: `done` or its error's words, its
        seconds)."""
        found: dict = {}
        for _s, event in self.stored(task_id):
            ours = (event.get('metadata') or {}).get(ev.TUREEN) or {}
            if event['type'] == ev.SUBAGENT_STARTED and starting.START in ours:
                found[event['subagentRunId']] = [ours[starting.START]['server'], None,
                                                 ours[starting.START]['seconds']]
            elif event['type'] == ev.SUBAGENT_FINISHED and event['subagentRunId'] in found:
                found[event['subagentRunId']][1] = 'done'
            elif event['type'] == ev.SUBAGENT_ERROR and event['subagentRunId'] in found:
                found[event['subagentRunId']][1] = event['message']
        return [tuple(each) for each in found.values()]

    def stretch_tools(self, task_id) -> list:
        """What each stretch of the run said the model is offered (`RUN_STARTED.input.tools`), by name."""
        return [[tool['name'] for tool in event['input'].get('tools') or ()]
                for _s, event in self.stored(task_id) if event['type'] == ev.RUN_STARTED]

    def subagent_of(self, task_id):
        return until(lambda: next((event['subagentRunId'] for _s, event in self.stored(task_id)
                                   if event['type'] == ev.SUBAGENT_STARTED), None), WAIT, 'No start was shown')

    def outside_of(self, task_id) -> list:
        return [((event.get('metadata') or {}).get(ev.TUREEN) or {}).get('outside')
                for _s, event in self.stored(task_id) if event['type'] == ev.TOOL_CALL_START]


ECHO_CALL = dict(call(ECHO, q='hi'), id='call_1')


class UseTests(RunsCase):
    def test_an_agent_run_starts_the_server_as_a_step_and_uses_its_tool(self):
        server_id = self.add()
        task = self.go([piece(calls=[ECHO_CALL]), done()], [piece('It said echoed.'), done()],
                       tools=['kit_read', ECHO])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.offered(), ['kit_read', ECHO])
        self.assertEqual(self.called(), ['echo'])
        self.assertEqual(self.server_starts(task['id']), [('scripted', 'done', WAIT)])
        # The record names the server and the tool's own name, whatever becomes of the server.
        self.assertEqual(self.outside_of(task['id']), [{'serverId': server_id, 'server': 'scripted', 'tool': 'echo'}])
        sent = self.calls[1]['messages'][-1]
        self.assertEqual(sent['role'], 'tool')
        self.assertIn('echoed', sent['content'])

    def test_a_server_already_running_is_not_started_again(self):
        server_id = self.add()
        self.outside.start(self.db.servers.get(server_id))
        task = self.go([piece('Nothing to do.'), done()], tools=[ECHO])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.server_starts(task['id']), [])

    def test_a_chat_uses_a_read_only_outside_tool(self):
        self.add()
        task = self.turn([piece(calls=[ECHO_CALL]), done()], [piece('Echoed.'), done()], names=(ECHO,))
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual([tool['function']['name'] for tool in self.calls[0]['tools']], [ECHO])
        self.assertEqual(self.called(), ['echo'])
        self.assertEqual(self.server_starts(task['id']), [('scripted', 'done', WAIT)])

    def test_a_session_with_none_chosen_offers_none_and_a_call_of_one_is_refused(self):
        self.add()
        task = self.go([piece(calls=[ECHO_CALL]), done()], [piece('I could not.'), done()])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertFalse([name for name in self.offered() if name.startswith('scripted')])
        self.assertTrue(self.offered())  # Tureen's and the kit's, by the default
        self.assertEqual(self.called(), [])
        self.assertEqual(self.ended(task['id']), [(ECHO, ev.ENDED_REFUSED, 'switched_off')])
        self.assertEqual(self.server_starts(task['id']), [])
        # A new session lists none of them either, by the default.
        listed = self.engine.list_tools({'preset': 'agent'})['tools']
        self.assertFalse([tool for tool in listed if 'outside' in tool])

    def test_tools_list_says_where_an_outside_tool_comes_from(self):
        server_id = self.add()
        found = {tool['name']: tool for tool in self.engine.list_tools()['tools']}
        self.assertEqual(found[ECHO]['outside'], {'serverId': server_id, 'server': 'scripted', 'tool': 'echo',
                                                  'readOnly': True, 'chat': 'marked'})
        change = found['scripted__change']['outside']
        self.assertEqual((change['readOnly'], change['chat']), (False, 'unmarked'))
        self.assertNotIn('outside', found['kit_read'])


class LimitTests(RunsCase):
    def test_over_the_limit_a_run_and_a_chat_start_with_the_search_tool(self):
        self.add()
        self.engine.set_setting({'key': MCP_MAX_TOOLS, 'value': 1})
        task = self.go([piece('Done.'), done()], tools=[ECHO, 'scripted__picture', 'kit_read'])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.offered(), ['kit_read', 'find_tools', 'call_tool'])
        task = self.turn([piece('Done.'), done()], names=(ECHO, 'scripted__picture'))
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual([tool['function']['name'] for tool in self.calls[-1]['tools']], ['find_tools', 'call_tool'])
        # At the limit, every definition is sent.
        task = self.go([piece('Done.'), done()], tools=[ECHO, 'kit_read'])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.offered(-1), [ECHO, 'kit_read'])


class DownTests(RunsCase):
    def test_a_required_server_that_does_not_start_fails_the_run_before_its_first_request(self):
        server_id = self.add(is_required=True)
        self.holder.down.add(server_id)
        task = self.go([piece('Never sent.'), done()], tools=[ECHO, 'kit_read'])
        self.assertEqual(task['status']['state'], rec.FAILED)
        self.assertEqual(self.calls, [])
        words = ('The MCP server scripted is required, and it did not start: The server scripted could not be '
                 'started: it is down for the test')
        self.assertEqual(self.closing(task['id'])['message'], words)
        self.assertEqual(self.server_starts(task['id']), [('scripted', words, WAIT)])

    def test_a_server_that_is_not_required_and_does_not_start_has_its_tools_left_out(self):
        server_id = self.add()
        self.holder.down.add(server_id)
        task = self.go([piece(calls=[ECHO_CALL]), done()], [piece('Without it.'), done()], tools=[ECHO, 'kit_read'])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.offered(), ['kit_read'])
        words = ('The MCP server scripted did not start, so its tools are left out of this run: The server scripted '
                 'could not be started: it is down for the test')
        self.assertEqual(self.server_starts(task['id']), [('scripted', words, WAIT)])
        # A call of one left out is an unknown tool's, and the model is told which it has.
        self.assertEqual(self.ended(task['id'])[0][:2], (ECHO, ev.ENDED_INVALID))

    def test_a_chat_with_a_server_down_leaves_its_tools_out(self):
        server_id = self.add()
        self.holder.down.add(server_id)
        task = self.turn([piece('Without it.'), done()], names=(ECHO, 'kit_read'))
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual([tool['function']['name'] for tool in self.calls[0]['tools']], ['kit_read'])


class TimeTests(RunsCase):
    def slow(self, **fields):
        server_id = self.add(**fields)
        self.engine.write(lambda: self.db.servers.update(server_id, {'start_seconds': 1}))
        self.holder.slow[server_id] = 1
        return server_id

    def test_a_start_out_of_time_asks_and_is_tried_again_with_twice_the_time(self):
        self.slow()
        task = self.go([piece(calls=[ECHO_CALL]), done()], [piece('Echoed.'), done()], tools=[ECHO])
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        asked = self.asked(task['id'])
        self.assertEqual(asked['message'], 'The server scripted did not finish starting within 1 seconds.')
        options = asked['metadata'][ev.TUREEN]['options']
        self.assertEqual([option['name'] for option in options], ['Try Again With 2 Seconds', 'Go On Without Its Tools'])
        self.assertEqual(self.calls, [])
        task = self.respond(task['id'], starting.RETRY)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        found = self.server_starts(task['id'])
        self.assertEqual([(server, seconds) for server, _how, seconds in found], [('scripted', 1), ('scripted', 2)])
        self.assertEqual(found[1][1], 'done')
        self.assertEqual(self.called(), ['echo'])

    def test_go_on_without_leaves_the_tools_out(self):
        self.slow()
        task = self.go([piece('Without it.'), done()], tools=[ECHO, 'kit_read'])
        task = self.respond(task['id'], starting.WITHOUT)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.offered(), ['kit_read'])

    def test_a_required_server_out_of_time_offers_only_to_try_again_and_walking_away_fails_the_run(self):
        self.slow(is_required=True)
        task = self.go([piece('Never sent.'), done()], tools=[ECHO])
        options = self.asked(task['id'])['metadata'][ev.TUREEN]['options']
        self.assertEqual([option['optionId'] for option in options], [starting.RETRY])
        task = self.respond(task['id'], None)
        self.assertEqual(task['status']['state'], rec.FAILED)
        self.assertEqual(self.closing(task['id'])['message'],
                         'The MCP server scripted is required, and it did not start: It was not tried again.')
        self.assertEqual(self.calls, [])

    def test_a_start_cancelled_alone_leaves_the_tools_out_and_the_run_goes_on(self):
        server_id = self.add()
        self.holder.slow[server_id] = 1  # never answers, within the whole wait
        self.script += [answering(piece('Without it.'), done())]
        task = self.engine.send(send_params('Do it.', TARGET, tools=[ECHO, 'kit_read']))
        subagent = until(lambda: next((event['subagentRunId'] for _s, event in self.stored(task['id'])
                                       if event['type'] == ev.SUBAGENT_STARTED), None), WAIT, 'No start was shown')
        until(lambda: self.holder.state(server_id)[0] == client.STARTING, WAIT, 'The server did not start')
        self.engine.stop_subagent({'taskId': task['id'], 'subagentRunId': subagent})
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.offered(), ['kit_read'])
        self.assertEqual(self.server_starts(task['id']), [
            ('scripted', 'The MCP server scripted did not start, so its tools are left out of this run: The start '
                         'was cancelled.', WAIT)])


class SubagentTests(RunsCase):
    def test_a_tool_that_asks_a_model_sends_it_no_tools_though_the_run_has_outside_ones(self):
        self.add()
        asked = dict(call('generate_text', prompt='Say hi.', model={'host': 'a41d', 'name': 'one'}), id='call_2')
        self.script += [answering(piece(calls=[asked]), done()), answering(piece('hi'), done()),
                        answering(piece('Done.'), done())]
        task = self.sent(send_params('Do it.', TARGET, tools=[ECHO, 'generate_text']))
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.offered(0), [ECHO, 'generate_text'])
        self.assertEqual(self.calls[1].get('tools'), None)  # the tool's own request of its model
        self.assertIn(ECHO, self.offered(2))


class RecordTests(RunsCase):
    def test_the_history_names_the_server_of_an_outside_call_and_a_start(self):
        server_id = self.add()
        fields = {'metadata': {ev.TUREEN: {'outside': {'serverId': server_id, 'server': 'scripted',
                                                       'tool': 'files.read'}}}}
        self.assertEqual(history.came_from(fields, '  '),
                         ['  From outside Tureen: the server scripted, its tool files.read'])
        self.assertEqual(history.came_from({'metadata': {}}, '  '), [])
        self.assertEqual(history.started({'metadata': {ev.TUREEN: {starting.START: {'server': 'scripted'}}}}),
                         {'server': 'scripted'})


class RecipeTests(RunsCase):
    def findings(self, tool):
        document = {'format': 1, 'name': 'Echo', 'steps': [{'tool': tool, 'args': {'q': 'hi'}}]}
        return [found['message'] for found in self.engine.check_recipe({'document': document})['findings']]

    def test_a_recipe_naming_an_outside_tool_off_not_accepted_or_gone_says_which(self):
        server_id = self.add(accept=[name for name in ACCEPTED if name != 'change'])
        store = self.db.servers
        self.assertEqual(self.findings(ECHO), [])
        self.engine.write(lambda: store.set_tool(server_id, 'echo', False))
        self.outside.refresh(server_id)
        self.assertEqual(self.findings(ECHO), ['steps[1].tool: The outside tool scripted__echo is switched off in '
                                               'Preferences.'])
        self.assertEqual(self.findings('scripted__change'), [
            'steps[1].tool: The outside tool scripted__change is not accepted: it is new or changed, and waits to be '
            'looked at in Preferences.'])
        self.assertEqual(self.findings('scripted__nothing'), [
            'steps[1].tool: The outside tool scripted__nothing is gone: its server scripted no longer lists it.'])
        self.assertEqual(self.findings('elsewhere__echo'), [
            'steps[1].tool: The outside tool elsewhere__echo is gone: no outside server is named elsewhere.'])
        self.engine.write(lambda: store.update(server_id, {'is_enabled': False}))
        self.outside.refresh(server_id)
        self.assertEqual(self.findings('scripted__picture'), [
            'steps[1].tool: The outside tool scripted__picture is off: its server scripted is switched off.'])
        # A run of it is not started, saying the same.
        task = self.sent(self.recipe_params())
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.REJECTED)
        self.assertIn('scripted__picture is off: its server scripted is switched off.',
                      task['status']['message']['parts'][0]['text'])

    def recipe_params(self):
        from src.agent.request import recipe_params
        document = {'format': 1, 'name': 'Picture', 'steps': [{'tool': 'scripted__picture', 'args': {}}]}
        return recipe_params(document=document)


class NoticeTests(RunsCase):
    def test_the_windows_are_told_when_the_tools_change_and_not_when_nothing_did(self):
        server_id = self.add(accept=['echo'])
        notices: list = []
        lock = threading.Lock()

        def heard(item):
            with lock:
                notices.append(item)
        self.engine.listen_changes(heard)

        def told():
            with lock:
                return [item['params'] for item in notices if item['method'] == own.TOOLS_CHANGED]
        self.engine.accept_server_tools({'id': server_id, 'tools': ['picture']})
        self.engine.set_server_tool({'id': server_id, 'tool': 'picture', 'isEnabled': True})
        until(lambda: told(), WAIT, 'No notice of the tools came')
        self.assertIn('scripted__picture', [tool['name'] for tool in self.engine.list_tools()['tools']])
        count = len(told())
        self.engine.set_server_tool({'id': server_id, 'tool': 'picture', 'isEnabled': False})
        until(lambda: len(told()) > count, WAIT, 'No notice of a tool switched off came')
        count = len(told())
        self.engine.update_server({'id': server_id, 'trust': 'ask'})  # what tools/list gives is the same
        # A change known to be told comes after it: one notice more, so none came of the trust.
        self.engine.set_server_tool({'id': server_id, 'tool': 'picture', 'isEnabled': True})
        until(lambda: len(told()) > count, WAIT, 'No notice of a tool switched on came')
        self.assertEqual(len(told()), count + 1)
        self.assertEqual(told()[0], {'serverIds': [server_id]})

    def test_a_tool_list_read_again_tells_the_windows(self):
        server_id = self.add()
        notices: list = []
        lock = threading.Lock()

        def heard(item):
            with lock:
                notices.append(item)
        self.engine.listen_changes(heard)

        def told():
            with lock:
                return [item['params'] for item in notices if item['method'] == own.TOOLS_CHANGED]
        # The server no longer lists `picture`, as the daemon reads it.
        listed = {tool['name']: (tool, client.fingerprint(tool)) for tool in TOOLS if tool['name'] != 'picture'}
        self.engine.keep_server_tools(server_id, listed)
        until(lambda: told(), WAIT, 'No notice of the tools came')
        self.assertEqual(told(), [{'serverIds': [server_id]}])
        self.assertNotIn('scripted__picture', [tool['name'] for tool in self.engine.list_tools()['tools']])


def by_offer(kwargs):
    """A host that calls `scripted__echo` where it is offered and the call has not been answered, and else says what
    it did."""
    offered = [tool['function']['name'] for tool in kwargs.get('tools') or ()]
    if any(message.get('role') == 'tool' for message in kwargs.get('messages') or ()):
        return iter([piece('Echoed.'), done()])
    if ECHO in offered:
        return iter([piece(calls=[ECHO_CALL]), done()])
    return iter([piece('Without it.'), done()])


class ShareTests(RunsCase):
    def test_one_run_cancelling_its_start_leaves_the_connection_to_another_run_that_waits_on_it(self):
        server_id = self.add()
        gate = threading.Event()
        self.addCleanup(gate.set)
        self.holder.held[server_id] = gate
        self.script += [by_offer] * 4
        made = len(self.holder.made)
        first = self.engine.send(send_params('First.', TARGET, tools=[ECHO, 'kit_read']))
        first_start = self.subagent_of(first['id'])
        until(lambda: server_id in self.holder.waiting, WAIT, 'The server did not start')
        second = self.engine.send(send_params('Second.', TARGET, tools=[ECHO]))
        self.subagent_of(second['id'])
        uses = self.outside._uses
        until(lambda: server_id in uses and uses[server_id].busy == 2, WAIT, 'The second run does not wait on it')
        self.engine.stop_subagent({'taskId': first['id'], 'subagentRunId': first_start})
        first = self.reach(first['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(first['status']['state'], rec.COMPLETED)
        self.assertEqual(self.server_starts(first['id']), [
            ('scripted', 'The MCP server scripted did not start, so its tools are left out of this run: The start '
                         'was cancelled.', WAIT)])
        self.assertFalse(gate.is_set())
        gate.set()
        second = self.reach(second['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(second['status']['state'], rec.COMPLETED)
        self.assertEqual(self.server_starts(second['id']), [('scripted', 'done', WAIT)])
        self.assertEqual(self.called(), ['echo'])
        # One program served the second run: the start the first cancelled was not ended, nor started again.
        self.assertEqual(len(self.holder.made), made + 1)


class _Told:
    """A subagent as a stand-in run gives it: how it ended."""
    id = 'start-1'

    def __init__(self):
        self.ended = None

    def finish(self):
        self.ended = 'finished'

    def fail(self, message, code=None):
        self.ended = message


class CancelledStartTests(unittest.TestCase):
    """A cancel that comes while the start succeeds, before the run takes its result, is still a cancel."""

    def test_a_start_that_succeeds_as_it_is_cancelled_counts_as_cancelled(self):
        told = _Told()
        context = type('Context', (), {'subagent': lambda self, name, metadata=None: told,
                                       'on_cancel': lambda self, hook, subagent=None: None,
                                       'check': lambda self: None})()
        abandoned = []

        class Outside:
            def start(self, row, seconds, entered=None):
                entered()
                one.cancel()  # the cancel lands as the connection is made
                return None

            def abandon(self, server_id, started=True):
                abandoned.append((server_id, started))
                return True
        one = starting._Start(Outside(), context, {'id': 's1', 'name': 'scripted'}, 5.0)
        error = one.run()
        self.assertIsInstance(error, client.StartFailed)
        self.assertTrue(one.cancelled)
        self.assertIsNone(told.ended)  # the caller says how it ended: cancelled, its tools left out
        self.assertEqual(abandoned, [('s1', True)])


class StretchTests(RunsCase):
    def test_tools_left_out_stay_out_in_a_later_stretch(self):
        server_id = self.add()
        self.holder.down.add(server_id)
        fetch = dict(call('kit_network', url='https://example.org'), id='call_9')
        task = self.go([piece(calls=[fetch]), done()], tools=[ECHO, 'kit_network'])
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
        self.script += [answering(piece('Fetched.'), done())]
        task = self.respond(task['id'], 'allow_once')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual([self.offered(index) for index in range(len(self.calls))],
                         [['kit_network'], ['kit_network']])
        # The first stretch said what was chosen; the second says what is offered.
        self.assertEqual(self.stretch_tools(task['id']), [[ECHO, 'kit_network'], ['kit_network']])
        self.assertEqual(len(self.server_starts(task['id'])), 1)  # not tried again


class RefusalTests(RunsCase):
    def test_a_chat_naming_an_outside_tool_not_marked_read_only_is_refused(self):
        self.add()
        task = self.turn(names=('scripted__change',))
        self.assertEqual(task['status']['state'], rec.REJECTED)
        self.assertEqual(task['status']['message']['parts'], [rec.text_part(
            'The tool scripted__change is from the outside MCP server scripted, which does not mark it read-only. If you '
            'know that it changes nothing, trust it for chats in Preferences, under MCP Servers; or use it in an agent '
            'run, in the Agents section.')])
        self.assertEqual(self.calls, [])

    def test_a_run_whose_target_is_refused_starts_no_server(self):
        self.add(is_required=True)
        task = self.run_agent(target=None, tools=[ECHO])
        self.assertEqual(task['status']['state'], rec.FAILED)
        self.assertEqual(self.server_starts(task['id']), [])


class StepsRecipeTests(RunsCase):
    def steps(self, tool):
        from src.agent.request import recipe_params
        document = {'format': 1, 'name': 'Echo', 'steps': [{'tool': tool, 'args': {'q': 'hi'}}]}
        task = self.sent(recipe_params(document=document, session_settings={'request': {'tools': [tool]}}))
        return self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)

    def test_a_steps_recipe_starts_its_server_as_a_step_before_its_first(self):
        self.add()
        task = self.steps(ECHO)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.server_starts(task['id']), [('scripted', 'done', WAIT)])
        self.assertEqual(self.called(), ['echo'])
        types = self.types(task['id'])
        self.assertLess(types.index(ev.SUBAGENT_FINISHED), types.index(ev.TOOL_CALL_START))

    def test_a_steps_recipe_with_a_required_server_down_fails_before_its_first_step(self):
        server_id = self.add(is_required=True)
        self.holder.down.add(server_id)
        task = self.steps(ECHO)
        self.assertEqual(task['status']['state'], rec.FAILED)
        self.assertNotIn(ev.TOOL_CALL_START, self.types(task['id']))
        self.assertEqual(self.stored(task['id'])[-1][1]['message'],
                         'The MCP server scripted is required, and it did not start: The server scripted could not '
                         'be started: it is down for the test')


if __name__ == '__main__':
    unittest.main()
