"""What a model is told of the outside MCP servers whose tools it does not have (step 24, WP-456; `tools.switched_off`): how many
of a server's tools are switched off in an agent's run and in a chat, how many wait in Preferences, and that a server was left
out of the run, with the kind of reason alone, in the log's code and in the words; the same bytes in every request of a run and
after a restart; a sub-agent's as its parent's; nothing in a run an outside client starts; and no path and no word of a server's
in any request. Against the scripted server and the scripted host, with no model. The button and What Is Sent in the window are
in `test_mcp_runs_view` and `test_what_is_sent`."""
import json
import os
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import test_mcp_agent_runs
from engine_kind import until
from mcp_client import SECOND
from src.agent.loop import send_params
from src.chat_run import send_params as chat_params
from src.engine import events as ev
from src.engine import records as rec
from src.mcp import client
from src.providers import OllamaProvider
from src.tools import starting, switched_off
from src.tools.types import CHAT_USES, chat_may_choose
from test_agent_loop import TARGET
from test_agent_subagents import ON, SubagentCase, spawn, wait
from provider_fixture import provider_patch
from test_chat_run import answering, call, done, piece
from test_exact_count import COUNTS
from test_mcp_client_stdio import LIFE, SCRIPT
from test_mcp_runs import ECHO, WAIT, RunsCase, tearDownModule  # noqa: F401 -- no server is left running

PANEL = 'the user can switch it on in the Tools panel.'
CHAT = 'the user can switch it on under Tools, on the pages below the chat\'s message.'
SAY = 'Say so in your answer if the task needed'


def tool(name, read_only=True):
    return {'name': name, 'description': f'The tool {name}.', 'inputSchema': {'type': 'object', 'properties': {}},
            'annotations': {'readOnlyHint': read_only}}


class Kept:
    """Servers kept with a tool list as if read, none started; and what a request was told."""

    def serve(self, name, *tools, accept=None, **fields):
        """A server named `name` with `tools`, all of them accepted or those `accept` names: its id."""
        store = self.db.servers
        server_id = self.engine.write(lambda: store.add({'name': name, 'transport': 'stdio', 'command': 'absent-program',
                                                         'trust': 'never_ask', **fields}))['id']
        self.engine.write(lambda: store.keep_tool_list(server_id, {each['name']: (each, f'{name}-{each["name"]}') for each in tools}))
        self.engine.write(lambda: store.accept(server_id, [each['name'] for each in tools] if accept is None else accept))
        self.context.outside_tools.refresh(server_id)
        return server_id

    def switch(self, server_id, name, on):
        self.engine.write(lambda: self.db.servers.set_tool(server_id, name, on))
        self.context.outside_tools.refresh(server_id)

    def told(self, index=-1):
        """The lines of outside servers in a request's system prompt."""
        return self.lines(self.calls[index])

    @staticmethod
    def lines(request):
        first = request['messages'][0]
        return [line for line in first['content'].split('\n') if line.startswith(('The server ', 'The MCP server '))] \
            if first['role'] == 'system' else []

    def system(self, index=-1):
        return self.calls[index]['messages'][0]['content']

    def off_events(self, task_id):
        return [event['value'] for event in self.stored_of(task_id, ev.CUSTOM) if event['name'] == ev.TOOLS_OFF]


class OffTests(Kept, RunsCase):
    leave_out = ('chat', 'agent', 'recipe')

    def ran(self, *tools, **fields):
        task = self.run_agent([piece('Done.'), done()], tools=['kit_read', *tools], **fields)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        return task

    def test_none_off_changes_no_byte_and_some_all_and_one_are_said_by_their_number(self):
        self.holder.state = lambda _server_id: (client.CONNECTED, None)
        self.ran()
        without = self.system()
        self.serve('Notion', tool('find'), tool('read'), tool('write', False))
        every = ['Notion__find', 'Notion__read', 'Notion__write']
        task = self.ran(*every)
        self.assertEqual((self.system(), self.off_events(task['id'])), (without, []))
        for on, words in ((every[:1], 'has 2 more tools that are switched off. If the task needs one, say so: ' + PANEL),
                          (every[:2], 'has 1 more tool that is switched off. If the task needs it, say so: ' + PANEL),
                          ([], 'has 3 tools, all switched off. If the task needs one, say so: ' + PANEL)):
            with self.subTest(on=on):
                task = self.ran(*on)
                self.assertEqual(self.told(), [f'The server Notion {words}'])
                self.assertEqual(self.system().replace(f'The server Notion {words}\n\n', ''), without)
                self.assertNotRegex(self.told()[0], 'find|read|write')
                self.assertEqual(len(self.off_events(task['id'])), 1)

    def test_a_tool_switched_on_between_two_runs_is_one_less_in_the_second(self):
        self.holder.state = lambda _server_id: (client.CONNECTED, None)
        self.serve('Notion', tool('find'), tool('read'), tool('write'))
        first = self.ran('Notion__find')
        self.assertIn('has 2 more tools', self.told()[0])
        self.ran('Notion__find', 'Notion__read', context_id=first['contextId'])
        self.assertIn('has 1 more tool that', self.told()[0])

    def test_tools_that_wait_in_preferences_are_told_apart_and_one_that_cannot_be_read_is_counted_nowhere(self):
        bad = dict(tool('bad'), inputSchema={'type': 'object', 'properties': {'x': {'$ref': '#/$defs/nowhere'}}})
        server_id = self.serve('one', tool('find'), tool('new'), bad, accept=['find', 'bad'])
        kept = {each['tool']: each['left_out'] for each in self.db.servers.tool_list(server_id)}
        self.assertEqual((kept['find'], bool(kept['bad'])), (None, True))
        self.ran()
        line = 'The server one has 1 tool, which is switched off. If the task needs it, say so: ' + PANEL
        self.assertEqual(self.told(), [line + ' 1 more waits in Preferences, under MCP Servers, to be accepted or switched on.'])
        # One accepted and switched off there waits too.
        self.engine.write(lambda: self.db.servers.accept(server_id, ['new']))
        self.switch(server_id, 'new', False)
        self.engine.write(lambda: self.db.servers.keep_tool_list(server_id, {
            each['name']: (each, f'one-{each["name"]}') for each in (tool('find'), tool('new'), tool('newer'), bad)}))
        self.context.outside_tools.refresh(server_id)
        self.ran()
        self.assertEqual(self.told(), [line + ' 2 more wait in Preferences, under MCP Servers, to be accepted or switched on.'])

    def test_two_servers_have_a_line_each_and_one_off_or_removed_or_with_nothing_to_choose_has_none(self):
        self.serve('beta', tool('look'))
        self.serve('Alpha', tool('find'), tool('read'))
        self.serve('waits', tool('look'), accept=[])
        self.serve('off', tool('look'), is_enabled=False)
        gone = self.serve('gone', tool('look'))
        self.engine.write(lambda: self.db.servers.remove(gone))
        self.context.outside_tools.refresh(gone)
        self.ran()
        self.assertEqual([line.split(' has ')[0] for line in self.told()], ['The server Alpha', 'The server beta'])

    def test_the_part_is_kept_and_previewed_after_the_skills_and_before_planning_and_the_preview_starts_nothing(self):
        server_id = self.serve('Notion', tool('find'), tool('read'))
        self.holder.down.add(server_id)
        params = send_params('-', TARGET, tools=['kit_read', 'Notion__find'], system='Be brief.')
        preview = self.engine.instructions_preview(params)
        parts = {part['kind']: part['text'] for part in preview['parts']}
        line = 'The server Notion has 1 more tool that is switched off. If the task needs it, say so: ' + PANEL
        self.assertEqual((parts['servers'], self.holder.made), (line, []))
        task = self.ran('Notion__find', system='Be brief.')
        shown = self.engine.run_instructions({'contextId': task['contextId']})
        self.assertEqual([part['kind'] for part in shown['parts']], ['rules', 'servers', 'agent'])
        self.assertEqual(shown['parts'][1]['text'], f'{line}\nThe MCP server Notion did not start, so its 1 tool is not available in '
                                                    f'this run. {SAY} it.')

    def test_a_recipe_is_told_of_no_switch_and_of_a_server_left_out(self):
        from src.agent.request import recipe_params
        server_id = self.serve('Notion', tool('find'), tool('read'))
        self.holder.down.add(server_id)
        self.script += [answering(piece('Done.'), done())]
        document = {'format': 1, 'name': 'Look', 'prompt': 'Look.', 'tools': ['Notion__find'],
                    'roles': {'orchestrator': TARGET}}
        task = self.sent(recipe_params(document=document, session_settings={'request': {
            'tools': ['kit_read', 'Notion__find']}}))
        task = self.reach(task['id'], *rec.TERMINAL, *rec.WAITING)
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.closing(task['id']))
        self.assertEqual((self.told(), self.off_events(task['id'])), (
            [f'The MCP server Notion did not start, so its 1 tool is not available in this run. {SAY} it.'], []))


class LeftTests(Kept, RunsCase):
    def codes(self, task_id):
        return [event.get('code') for event in self.stored_of(task_id, ev.SUBAGENT_ERROR)]

    def asks_sign_in(self, server_id):
        made = self.holder._made

        def refusing(server, seconds):
            if server['id'] == server_id:
                raise client.SignInNeeded(client.asks_you(server['name']))
            return made(server, seconds)
        self.holder._made = refusing

    def test_each_kind_of_reason_is_a_code_in_the_log_and_a_line_of_its_own(self):
        down, late, signs = (self.serve(name, tool('one'), tool('two')) for name in ('down', 'late', 'signs'))
        self.holder.down.add(down)
        self.asks_sign_in(signs)
        self.engine.write(lambda: self.db.servers.update(late, {
            'start_seconds': 1, 'command': sys.executable, 'arguments': [str(SCRIPT), json.dumps({'life': LIFE, 'hang': True})]}))
        # Nobody can answer: a start out of time is not asked about.
        self.script += [answering(piece(calls=[call('kit_read')]), done()), answering(piece('Done.'), done())]
        named = ['kit_read', *(f'{name}__{each}' for name in ('down', 'late', 'signs') for each in ('one', 'two'))]
        task = self.go(tools=named)
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        task = self.respond(task['id'], starting.WITHOUT)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.codes(task['id']), [starting.LEFT, starting.TIMEOUT, starting.SIGN_IN])
        self.assertEqual(self.told(), [f'The MCP server {name} {why}, so its 2 tools are not available in this run. {SAY} them.'
                                       for name, why in (('down', 'did not start'), ('late', 'did not start in time'),
                                                         ('signs', 'asks the user to sign in'))])
        self.assertEqual(self.system(0), self.system(1))

    def test_a_start_the_person_stopped(self):
        server_id = self.add(accept=['echo'])
        self.holder.slow[server_id] = 1
        self.script += [answering(piece('Without it.'), done())]
        task = self.engine.send(send_params('Do it.', TARGET, tools=[ECHO, 'kit_read']))
        subagent = self.subagent_of(task['id'])
        until(lambda: self.holder.state(server_id)[0] == client.STARTING, WAIT, 'The server did not start')
        self.engine.stop_subagent({'taskId': task['id'], 'subagentRunId': subagent})
        self.assertEqual(self.reach(task['id'], *rec.TERMINAL)['status']['state'], rec.COMPLETED)
        self.assertEqual(self.codes(task['id']), [starting.STOPPED])
        self.assertEqual(self.told(), [f'The MCP server scripted was stopped by the user as it started, so its 1 tool is not '
                                       f'available in this run. {SAY} it.'])

    def test_one_tried_again_that_then_starts_is_not_said(self):
        server_id = self.add(accept=['echo'])
        self.engine.write(lambda: self.db.servers.update(server_id, {'start_seconds': 1}))
        self.holder.slow[server_id] = 1
        task = self.go([piece('Done.'), done()], tools=[ECHO])
        self.assertEqual(task['status']['state'], rec.INPUT_REQUIRED)
        self.engine.write(lambda: self.db.servers.update(server_id, {'start_seconds': WAIT}))
        task = self.respond(task['id'], starting.RETRY)
        self.assertEqual((task['status']['state'], self.codes(task['id']), self.told()), (rec.COMPLETED, [starting.TIMEOUT], []))
        self.assertEqual(self.offered(), [ECHO])

    def test_a_restart_in_the_middle_sends_the_same_bytes_whatever_changed_since(self):
        self.serve('Notion', tool('find'), tool('read'))
        down = self.serve('ddg', tool('look'), tool('open'))
        self.holder.down.add(down)
        fetch = dict(call('kit_network', url='https://example.org'), id='call_9')
        task = self.go([piece(calls=[call('kit_read')]), done()], [piece(calls=[fetch]), done()],
                       tools=['kit_read', 'kit_network', 'ddg__look', 'ddg__open'])
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
        self.assertEqual(self.told(), ['The server Notion has 2 tools, all switched off. If the task needs one, say so: ' + PANEL,
                                       f'The MCP server ddg did not start, so its 2 tools are not available in this run. {SAY} them.'])
        # More tools, and one of those left out gone, by the time it goes on.
        self.serve('later', tool('find'))
        self.engine.write(lambda: self.db.servers.keep_tool_list(down, {'look': (tool('look'), 'ddg-look')}))
        self.restart()
        self.script += [answering(piece('Done.'), done())]
        task = self.respond(task['id'], 'allow_once')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(len(self.calls), 3)
        self.assertEqual({self.system(index) for index in range(3)}, {self.system(0)})

    def test_no_path_and_no_word_of_the_server_s_is_in_any_request(self):
        place = os.path.join(self.folder, 'heronplace')
        os.mkdir(place)
        lost = self.serve('lost', tool('one'))
        spoke = self.serve('spoke', tool('one'))
        self.engine.write(lambda: self.db.servers.update(lost, {'command': os.path.join(place, 'nothing')}))
        self.engine.write(lambda: self.db.servers.update(spoke, {'command': sys.executable, 'arguments': [
            str(SCRIPT), json.dumps({'life': LIFE, 'stderr': ['bitternword'], 'exit': 3})]}))
        task = self.go([piece(calls=[call('kit_read')]), done()], [piece('Done.'), done()],
                       tools=['kit_read', 'lost__one', 'spoke__one'])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        said = str(self.server_starts(task['id']))
        self.assertIn('heronplace', said)  # the person's step has it whole
        self.assertEqual((len(self.calls), len(self.told())), (2, 2))
        for request in self.calls:
            for word in ('heronplace', 'bitternword', self.folder, str(SCRIPT)):
                self.assertNotIn(word, json.dumps(request, default=str))

    def test_a_log_from_before_is_read_as_did_not_start_with_the_tools_by_the_server_s_name(self):
        meta = ev.tureen_metadata(**{starting.START: {'serverId': 's', 'server': 'ddg', 'seconds': 60, 'required': False}})
        events = [ev.subagent_started('c', 'ddg', metadata=meta),
                  ev.subagent_error('c', 'ddg asks you to sign in at /home/me.', 'leftOut')]
        self.assertEqual(starting.left_out_of(events), {'s'})
        self.assertEqual(switched_off.words(events, ['ddg__look', 'ddg__open', 'ddgs__x', 'kit_read']),
                         f'The MCP server ddg did not start, so its 2 tools are not available in this run. {SAY} them.')
        self.assertIsNone(switched_off.words(events, ['kit_read']))


class ChildTests(Kept, RunsCase, SubagentCase):
    def test_a_sub_agent_is_told_the_session_s_switches_and_a_server_left_out_only_where_it_had_its_tools(self):
        self.holder.down.add(self.serve('ddg', tool('look'), tool('open')))
        self.serve('Notion', tool('find'), tool('read'), tool('write'))
        down, = self.holder.down
        self.holder.state = lambda server_id: (client.NOT_STARTED if server_id == down else client.CONNECTED, None)
        self.child('Bare.', answering(piece('A.'), done()))
        self.child('Both.', answering(piece('B.'), done()))
        task = SubagentCase.go(self, [piece(calls=[spawn('Bare.', name='a', tools=['kit_read'])]), done()],
                               [piece(calls=[wait('a', seconds=30)]), done()],
                               [piece(calls=[spawn('Both.', name='b', tools=['kit_read', 'Notion__find'])]), done()],
                               [piece(calls=[wait('b', seconds=30)]), done()], [piece('Done.'), done()],
                               tools=[*ON, 'Notion__find', 'Notion__read', 'ddg__look'])
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        off = ['The server ddg has 1 more tool that is switched off. If the task needs it, say so: ' + PANEL,
               'The server Notion has 1 more tool that is switched off. If the task needs it, say so: ' + PANEL]
        left = f'The MCP server ddg did not start, so its 1 tool is not available in this run. {SAY} it.'
        self.assertEqual(self.told(0), [*off, left])
        for name in ('Bare.', 'Both.'):
            self.assertEqual(self.lines(self.asked[name][0]), off)
        # One whose record has the tool of the server left out is told of it.
        events = [event for _s, event in self.stored(task['id'])]
        self.assertEqual(switched_off.left_words(events, ['kit_read', 'ddg__look']), left)


class ChatTests(Kept, RunsCase):
    def asks_chat(self, *names, **settings):
        task = self.turn([piece('Done.'), done()], names=names, settings=self.settings(**settings))
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        return task

    def test_after_the_person_s_system_text_or_alone_and_only_tools_a_chat_can_choose(self):
        self.holder.state = lambda _server_id: (client.CONNECTED, None)
        self.serve('Notion', tool('find'), tool('read'), tool('write', False), tool('late'), tool('change', False),
                   accept=['find', 'read', 'write'])
        waits = ' 1 more waits in Preferences, under MCP Servers, to be accepted or switched on.'
        some = f'The server Notion has 1 more tool that is switched off. If the task needs it, say so: {CHAT}{waits}'
        self.asks_chat('Notion__find', system='Be kind.')
        self.assertEqual(self.system(), f'Be kind.\n\n{some}')
        self.asks_chat('Notion__find')
        self.assertEqual(self.system(), some)
        self.asks_chat()
        self.assertEqual(self.system(), f'The server Notion has 2 tools, all switched off. If the task needs one, say so: {CHAT}{waits}')
        self.asks_chat('Notion__find', 'Notion__read', system='Be kind.')  # what it cannot choose is not said
        self.assertEqual(self.system(), 'Be kind.')

    def test_a_model_that_calls_no_tools_and_a_quick_ask_are_told_nothing(self):
        self.serve('Notion', tool('find'))
        task = self.asks_chat(model='blind')
        self.assertEqual((self.calls[-1]['messages'][0]['role'], self.off_events(task['id'])), ('user', []))
        task = self.engine.send(chat_params(self.settings(), 'Why?', [], None, quick=True))
        self.reach(task['id'], rec.COMPLETED)
        self.assertEqual((self.calls[-1]['messages'][0]['role'], self.off_events(task['id'])), ('user', []))

    def test_a_server_left_out_is_said_and_the_estimate_counts_the_lines(self):
        self.holder.down.add(self.serve('ddg', tool('look')))
        task = self.asks_chat('ddg__look', 'kit_read', system='Be kind.')
        line = f'The MCP server ddg did not start, so its 1 tool is not available in this run. {SAY} it.'
        self.assertEqual(self.system(), f'Be kind.\n\n{line}')
        ours = [self.ours(event).get('contextEstimate') for event in self.stored_of(task['id'], ev.TEXT_MESSAGE_END)]
        estimate, = [found for found in ours if found]
        self.assertGreater(estimate['parts']['system'], len(line) // 5)

    def test_an_exact_count_is_of_the_lines_too_and_starts_nothing(self):
        self.serve('Notion', tool('find'), tool('read'))
        params = chat_params(self.settings(system='Be kind.'), 'Why?', [], None, tool_names=['Notion__find'])
        counted = []

        def count(_host=None, **given):
            counted.append(given)
            return 10
        with patch.object(OllamaProvider, 'capabilities', COUNTS), provider_patch('count', side_effect=count):
            self.engine.count_tokens(params)
        self.assertEqual(self.holder.made, [])
        self.holder.state = lambda _server_id: (client.CONNECTED, None)
        self.reach(self.engine.send(params)['id'], *rec.TERMINAL)
        self.assertIn('has 1 more tool that', self.system())
        self.assertEqual(counted[0]['messages'][0]['content'], self.system())


class ClientTests(Kept, test_mcp_agent_runs.Case):
    FORM = SECOND

    def test_a_run_an_outside_client_starts_is_told_nothing_and_its_log_names_no_server_for_it(self):
        self.serve('Notion', tool('find'), tool('read'))
        self.allow(self.agent(system='Review only.'))
        self.script.append(test_mcp_agent_runs.answers('Fine.'))
        self.assertFalse(self.run_it(self.client())['isError'])
        run, = self.agents_runs()
        self.assertNotIn('Notion', json.dumps(self.calls, default=str))
        self.assertNotIn('Notion', str(self.stored(run['id'])))
        self.assertEqual(self.off_events(run['id']), [])

    def test_either_half_says_it_the_profile_or_who_it_was_started_for(self):
        for profile, more, told in (('tab', {}, False), ('mcp', {}, True),
                                    ('agent', {'startedFor': {'client': 'c', 'agent': 'a'}, 'settings': {}}, None)):
            request = {'kind': 'agent', 'profile': 'mcp' if more else profile, **more}
            context = SimpleNamespace(profile=profile, request=request)
            self.assertEqual(switched_off.for_a_client(context), told if told is not None else rec.started_for(request) is not None)


class RuleTests(unittest.TestCase):
    def test_one_function_says_what_a_chat_may_choose_of_a_tool_and_of_its_entry(self):
        for found, may in ((SimpleNamespace(name='own'), True), ({'name': 'own'}, True)):
            self.assertIs(chat_may_choose(found), may)
        for use in CHAT_USES:
            may = use in ('marked', 'trusted')
            for found in (SimpleNamespace(server_id='s', chat_use=lambda use=use: use), {'outside': {'chat': use}}):
                with self.subTest(use=use, found=found):
                    self.assertIs(chat_may_choose(found), may)


if __name__ == '__main__':
    unittest.main()
