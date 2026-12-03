"""An agent's session and its tool set (WP-102), without widgets: what a run records of its preset, its tools and its
system prompt, from the request, the session's settings or the preset; the model offered the tools switched on and a
call to one switched off refused in words it reads; `tools/list` by session; and the session kind in the history: listed,
by preset, found, exported, and a command's in the activity."""
import json
import unittest

import engine_modes
import test_engine
from src.agent import presets
from src.agent.loop import KIND, send_params
from src.engine import events as ev
from src.engine import records as rec
from src.engine.artifacts import read_whole
from src.engine.errors import InvalidParamsError, SessionNotFoundError
from test_agent_loop import TARGET, AgentCase
from test_chat_run import answering, call, done, piece

TWO = ['kit_read', 'kit_counted']
READ = 'kit_read ran\n{"tool":"kit_read","arguments":{"key":"a"}}'


class SessionCase(AgentCase):
    def settle(self, context_id, **request):
        """Give the session `request` as its settings' request, an agent's."""
        self.engine.update_session({'contextId': context_id, 'settings': {'request': {'kind': KIND, **request}}})

    def offered(self, index=-1):
        return [tool['function']['name'] for tool in self.calls[index].get('tools') or []]

    def echoed(self, task_id):
        """The tools the run's first stretch echoed to the model, by name."""
        return [tool['name'] for tool in self.stored_of(task_id, ev.RUN_STARTED)[0]['input'].get('tools') or []]

    def kept(self, task_id):
        return self.db.runs.get_run(task_id)['request']

    def listed(self, **params):
        return [tool['name'] for tool in self.engine.list_tools(params)['tools']]

    def session_ids(self, **params):
        return [session['contextId'] for session in self.engine.list_sessions(params)['sessions']]


class ToolSetTests(SessionCase):
    def test_a_session_with_two_tools_on_offers_the_model_those_two_and_lists_them(self):
        first = self.run_agent([piece('Hello.'), done()])
        context_id = first['contextId']
        # The first run recorded the preset's default, which these tests' Conductor widens to the kit's tools.
        record = self.kept(first['id'])
        self.assertEqual(record['preset'], presets.CONDUCTOR)
        self.assertEqual(record['tools'], [*self.runtime.context.tools.names('tureen'), *self.kit])
        self.assertNotIn('system', record)
        self.assertEqual(self.listed(contextId=context_id), record['tools'])
        self.settle(context_id, preset=presets.CONDUCTOR, tools=TWO)
        self.assertEqual(self.listed(contextId=context_id), TWO)
        task = self.run_agent([piece('Done.'), done()], context_id=context_id)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.offered(), TWO)
        self.assertEqual(self.echoed(task['id']), TWO)
        self.assertEqual((self.kept(task['id'])['tools'], self.kept(task['id'])['preset']), (TWO, presets.CONDUCTOR))
        # The request's own set wins over the session's.
        task = self.run_agent([piece('Done.'), done()], context_id=context_id, tools=['kit_read'])
        self.assertEqual(self.offered(), ['kit_read'])
        self.assertEqual(self.kept(task['id'])['tools'], ['kit_read'])
        self.assertWellFormed(task['id'])

    def test_a_call_to_a_registered_tool_switched_off_is_refused_and_the_model_recovers(self):
        task = self.run_agent([piece(calls=[call('kit_write', key='a', lines=['x'])]), done()],
                              [piece(calls=[call('kit_read', key='a')]), done()],
                              [piece('Read it instead.'), done()], tools=TWO)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertNotIn('kit_write', self.offered(0))
        self.assertEqual(self.ended(task['id']), [('kit_write', 'refused', 'switched_off'), ('kit_read', 'ok', None)])
        refusal = self.stored_of(task['id'], ev.TOOL_CALL_RESULT)[0]['content']
        self.assertEqual(refusal, 'The tool kit_write is switched off.')
        self.assertEqual(self.calls[1]['messages'][-1], {'role': 'tool', 'content': refusal, 'tool_name': 'kit_write'})
        self.assertEqual(self.kit['kit_write'].calls, [])
        self.assertEqual(self.kit['kit_read'].calls, [{'key': 'a'}])
        self.assertWellFormed(task['id'])

    def test_a_name_no_tool_has_is_still_an_unknown_tool(self):
        task = self.run_agent([piece(calls=[call('nothing_of_the_kind', key='a')]), done()],
                              [piece('No such tool.'), done()], tools=TWO)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.ended(task['id']), [('nothing_of_the_kind', 'invalid', 'unknown')])
        said = self.stored_of(task['id'], ev.TOOL_CALL_RESULT)[0]['content']
        self.assertEqual(said, 'Unknown tool: nothing_of_the_kind. The tools available are: kit_read, kit_counted.')

    def test_the_run_s_set_survives_a_restart_while_it_waits_though_the_session_changed(self):
        fetch = call('kit_network', url='https://example.org')
        task = self.run_agent([piece('Fetching.', calls=[fetch]), done()], tools=['kit_network', 'kit_read'])
        self.assertEqual(task['status']['state'], rec.AUTH_REQUIRED)
        self.settle(task['contextId'], tools=['kit_read'])
        self.restart()
        self.script += [answering(piece(calls=[call('kit_read', key='a')]), done()),
                        answering(piece('Fetched and read.'), done())]
        task = self.respond(task['id'], 'allow_once')
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        self.assertEqual(self.kit['kit_network'].calls, [{'url': 'https://example.org'}])
        self.assertEqual(self.ended(task['id']), [('kit_network', 'ok', None), ('kit_read', 'ok', None)])
        self.assertEqual(self.offered(), ['kit_network', 'kit_read'])
        self.assertEqual(self.kept(task['id'])['tools'], ['kit_network', 'kit_read'])
        self.assertEqual(self.listed(contextId=task['contextId']), ['kit_read'])  # the session's, for its next run
        self.assertWellFormed(task['id'])

    def test_a_tool_not_registered_is_refused_in_words_and_a_bad_record_is_bad_params(self):
        task = self.run_agent(tools=['kit_read', 'kit_none'])
        self.assertEqual(task['status']['state'], rec.REJECTED)
        self.assertEqual(task['status']['message']['parts'], [rec.text_part('There is no tool named kit_none.')])
        self.assertEqual(self.calls, [])
        # A session's settings that name one are refused alike.
        first = self.run_agent([piece('Hello.'), done()])
        self.settle(first['contextId'], tools=['kit_none'])
        task = self.run_agent(context_id=first['contextId'])
        self.assertEqual(task['status']['state'], rec.REJECTED)
        self.assertEqual(len(self.calls), 1)
        with self.assertRaises(InvalidParamsError):
            self.engine.send(send_params('Do it.', TARGET, tools=['kit_read', 'kit_read']))
        params = send_params('Do it.', TARGET)
        params['metadata'][rec.EXT]['preset'] = 'nobody'
        with self.assertRaises(InvalidParamsError):
            self.engine.send(params)
        self.assertEqual(len(self.calls), 1)

    def test_the_system_prompt_is_the_request_s_then_the_session_s_then_the_setting_s(self):
        first = self.run_agent([piece('Hello.'), done()])
        context_id = first['contextId']
        self.settle(context_id, system='Answer in French.')
        task = self.run_agent([piece('Oui.'), done()], context_id=context_id)
        self.assertTrue(self.given()[0]['content'].endswith('\n\nAnswer in French.'))
        self.assertEqual(self.kept(task['id'])['system'], 'Answer in French.')
        self.run_agent([piece('Yes.'), done()], context_id=context_id, system='Answer in English.')
        self.assertTrue(self.given()[0]['content'].endswith('\n\nAnswer in English.'))
        # A session's settings that do not read as an agent's are left out: the setting's prompt.
        self.engine.update_session({'contextId': context_id, 'settings': {'request': {'system': 3, 'tools': 'x'}}})
        task = self.run_agent([piece('Hm.'), done()], context_id=context_id)
        self.assertNotIn('system', self.kept(task['id']))
        self.assertNotIn('French', self.given()[0]['content'])

    def test_tools_list_by_session(self):
        chat = self.turn([piece('A chat.'), done()], prompt='A chat')
        every = self.listed()
        self.assertEqual(self.listed(contextId=chat['contextId']), every)  # a session of another kind: every tool
        agent = self.run_agent([piece('Hello.'), done()])
        self.engine.update_session({'contextId': agent['contextId'], 'settings': {}})
        self.assertEqual(self.listed(contextId=agent['contextId']),
                         presets.default_tools(presets.PRESETS[presets.CONDUCTOR], self.runtime.context.tools))
        self.settle(agent['contextId'], tools=['kit_counted', 'kit_gone', 'kit_read'])
        self.assertEqual(self.listed(contextId=agent['contextId']), ['kit_counted', 'kit_read'])
        with self.assertRaises(SessionNotFoundError):
            self.engine.list_tools({'contextId': 'no-such-session'})

    def test_tools_list_by_preset_gives_what_a_new_session_starts_with(self):
        default = presets.default_tools(presets.PRESETS[presets.CONDUCTOR], self.runtime.context.tools)
        self.assertEqual(self.listed(preset=presets.CONDUCTOR), default)
        agent = self.run_agent([piece('Hello.'), done()])
        self.assertEqual(self.listed(contextId=agent['contextId']), self.listed(preset=presets.CONDUCTOR))
        with self.assertRaises(InvalidParamsError):
            self.engine.list_tools({'preset': 'no-such-preset'})


class HistoryTests(SessionCase):
    def test_an_agent_session_is_listed_under_its_kind_by_preset_and_found(self):
        chat = self.turn([piece('A chat.'), done()], prompt='Lantern chat')['contextId']
        agent = self.run_agent([piece('A lantern is described.'), done()], prompt='Describe the lantern')['contextId']
        self.assertEqual(self.session_ids(kinds=['agent']), [agent])
        self.assertEqual(self.session_ids(), [agent, chat])
        self.assertEqual(self.session_ids(preset=presets.CONDUCTOR), [agent])
        self.assertEqual(self.db.runs.get_session(agent)['kind'], 'agent')
        overview = self.engine.sessions_overview({'kinds': ['agent'], 'modes': ['agent']})
        sections = {section['name']: [row['contextId'] for row in section['items']] for section in overview['sections']}
        self.assertEqual(sections, {'drafts': [], 'pinned': [], 'agent': [agent]})
        # The window's sections ask for their own kinds, and show none of it.
        overview = self.engine.sessions_overview({'kinds': ['chat', 'comparison', 'conversation']})
        self.assertNotIn(agent, json.dumps(overview))
        found = self.engine.search_sessions({'query': 'lantern'})['hits']
        self.assertEqual({(hit['contextId'], hit['kind']) for hit in found if 'messageId' not in hit},
                         {(agent, 'agent'), (chat, 'chat')})
        found = self.engine.search_sessions({'query': 'lantern', 'preset': presets.CONDUCTOR})['hits']
        self.assertTrue(found)
        self.assertEqual({hit['contextId'] for hit in found}, {agent})
        with self.assertRaises(InvalidParamsError):
            self.engine.list_sessions({'preset': 'nobody'})
        self.engine.update_session({'contextId': agent, 'isPinned': True})
        self.assertTrue(self.engine.get_session({'contextId': agent})['isPinned'])

    def test_export_gives_its_markdown_and_json(self):
        task = self.run_agent([piece('Reading.', calls=[call('kit_read', key='a')]), done()],
                              [piece('It is read.'), done()], prompt='Read a', tools=TWO, system='Be brief.')
        context_id = task['contextId']
        made = self.engine.export_session({'contextId': context_id, 'format': 'markdown'})
        text = read_whole(self.engine, made['artifactId'])[0].decode('utf-8')
        self.assertTrue(text.startswith('# Read a\n'))
        for line in ('Preset: conductor', 'Tools: kit_read, kit_counted', '## System\n\nBe brief.', '## User\n\nRead a',
                     '## one\n\nReading.', '## Tool\n\n' + READ, '## one\n\nIt is read.'):
            self.assertIn(line, text)
        made = self.engine.export_session({'contextId': context_id, 'format': 'json'})
        conversation = json.loads(read_whole(self.engine, made['artifactId'])[0])['conversation']
        self.assertEqual((conversation['kind'], conversation['preset'], conversation['tools'], conversation['system']),
                         ('agent', 'conductor', TWO, 'Be brief.'))
        self.assertEqual([(message['role'], message['content']) for message in conversation['messages']],
                         [('user', 'Read a'), ('assistant', 'Reading.'), ('tool', READ), ('assistant', 'It is read.')])
        self.assertEqual(conversation['messages'][1]['tool_calls'], [call('kit_read', key='a')])

    def test_a_command_s_agent_session_is_the_activity_s_not_the_window_s(self):
        agent = self.run_agent([piece('From a command.'), done()], prompt='Lantern from a command',
                               profile='cli')['contextId']
        self.assertEqual(self.db.runs.get_session(agent)['origin'], 'cli')
        self.assertEqual(self.session_ids(origin='cli'), [agent])
        self.assertEqual(self.session_ids(origin='window'), [])
        overview = self.engine.sessions_overview({'kinds': ['agent']})
        self.assertNotIn(agent, json.dumps(overview))
        self.assertEqual(self.engine.search_sessions({'query': 'lantern'})['hits'], [])


# The tests that cannot apply over the socket: the mark in each one's source, and why (see `engine_modes`).
EXCLUDED: dict = {}
engine_modes.over_socket(globals(), test_engine.EngineCase, EXCLUDED)


if __name__ == '__main__':
    unittest.main()
