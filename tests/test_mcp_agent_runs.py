"""A saved agent's run as a tool of Tureen's MCP server (`mcp.agent_runs`, WP-359): `run_agent`, `wait_agent_run` and
`stop_agent_run`, driven by a scripted client over the bridge's socket and over HTTP, in both forms of the protocol, with
the loop's scripted host for a model and folders of the test's own. What both doors and both forms share is written once
(`Shared`) and run in each; tasks are the second form's, the lease HTTP's. Every wait has a deadline, and the lease and the
waits are patched short: no test waits for the real ones."""
import json
import os
import shutil
import tempfile
import threading
import time
import unittest
from dataclasses import replace
from unittest.mock import patch

import test_engine
from engine_kind import WAIT, until
from mcp_client import FIRST, SECOND, HttpMcpClient, McpClient
from provider_fixture import provider_patch
from src.agent import presets
from src.engine import events as ev
from src.engine import records as rec
from src.engine.calls import EngineService
from src.engine.client import EngineClient
from src.engine.connection import Connection, hello
from src.engine.server import Server
from src.mcp import agent_runs, http as mcp_http, jsonrpc, server as mcp_server
from src.settings_registry import MCP_AGENTS, MCP_COLLECTIONS, MCP_TOOLS
from src.tools import contain, shared
from test_agent_folders import Places
from test_agent_loop import TARGET, AgentCase
from test_chat_run import answering, bare, call, done, piece, waiting
from test_tool_run import calls_profile
from test_tureen_tools import TAG, add_collection
from tool_kit import LIMITS, Roled

TOKEN = 'a-token-of-the-tests'
CALLS, MINUTES = 'limits.max_tool_calls', 'limits.max_minutes'
NOBODY = 'needs approval, and nobody is there to approve it'
TASKS = {'extensions': {jsonrpc.TASKS: {}}}
PRODUCT = ['search_collection', 'list_models', 'view_image', 'read_result', 'generate_text', 'decide', 'generate_image',
           'read_document', 'fetch_url', 'render_diagram']


def answers(text, tokens=(10, 5)):
    return answering(piece(text), done(*tokens))


class Case(Places, AgentCase):
    """The agent's scripted runtime, served as the daemon serves it: the bridge's line, or HTTP (`over_http`)."""
    FORM = FIRST
    over_http = False

    def setUp(self):
        self.marked = False
        super().setUp()
        for key in LIMITS:  # an outside client's own
            self.db.settings.clear(key)
        self.make_places()
        self.db.folders.environ = self.environ
        self.granted = self.db.folders.add(self.work)
        self.db.settings.add_allowed_model('mcp', TARGET['hostId'], TARGET['model'])
        folder = tempfile.mkdtemp(prefix='ta')
        self.addCleanup(shutil.rmtree, folder, True)
        self.path = os.path.join(folder, 's')
        self.service = EngineService(self.engine, f'unix:{self.path}', '0.0-test')
        server = Server(self.path, self.service, marks=lambda _sock: self.marked).start()
        self.addCleanup(server.stop)
        self.listener = mcp_http.Listener(self.service, lambda: TOKEN, 0).start()
        self.addCleanup(self.listener.stop)

    def open(self):
        self.kit['kit_roled'] = self.__dict__.setdefault('roled', Roled())
        return super().open()

    @property
    def modern(self):
        return self.FORM == SECOND

    def client(self, name='scripted', marked=False, http=None):
        self.marked = marked
        try:
            made = (HttpMcpClient(self.listener.port, TOKEN, self.FORM, name=name)
                    if (self.over_http if http is None else http) else McpClient(self.path, self.FORM, name=name))
        finally:
            self.marked = False
        self.addCleanup(made.close)
        if not self.modern:
            made.initialize(name=name)
        return made

    def window(self) -> EngineClient:
        made = EngineClient(Connection.open(self.path, hello('test', '0', 'window')), profile=calls_profile('window'))
        self.addCleanup(made.close)
        return made

    def agent(self, name='Reviewer', **document) -> dict:
        """A saved agent, of the scripted model unless told otherwise."""
        made = {'format': 1, 'name': name, 'target': TARGET, **document}
        return self.engine.put_agent({'document': {key: value for key, value in made.items() if value is not None}})[
            'agent']

    def allow(self, *agents, folders=()):
        """The person's word: these agents as they are now, in the work folder."""
        self.engine.set_setting({'key': MCP_AGENTS, 'value': [self.entry(made, folders=list(folders)) for made in agents]})

    def entry(self, made, **fields) -> dict:
        """An entry of the setting for a saved agent as it is now, as Preferences writes it."""
        allowed, = [found['allowed'] for found in self.engine.agents_for_clients()['agents'] if found['id'] == made['id']]
        return {'agent': made['id'], 'folder': self.work, 'folders': [], 'allowed': allowed, **fields}

    def change(self, made, **document):
        """The saved agent `made` with these fields of its document changed, one given as None left out."""
        held = {**self.engine.get_agent({'id': made['id']})['document'], **document}
        self.engine.put_agent({'id': made['id'], 'document': {key: value for key, value in held.items()
                                                              if value is not None}})

    def names(self, client) -> list:
        return [tool['name'] for tool in client.result('tools/list')['tools']]

    def run_it(self, client, task='Do it.', agent='Reviewer', **params) -> dict:
        return client.tool('run_agent', {'agent': agent, 'task': task}, **params)['result']

    def said(self, result) -> str:
        return '\n'.join(part['text'] for part in result['content'])

    def refused(self, result, words):
        self.assertTrue(result['isError'], result)
        self.assertIn(words, self.said(result))
        self.assertNotIn('structuredContent', result)

    def agents_runs(self) -> list:
        rows, _total = self.db.runs.list_runs(limit=50)
        return [row for row in rows if row['kind'] == 'agent']

    def working(self, client, **params) -> str:
        """Start a run whose model does not answer until it is stopped; its id, answered while it works."""
        entered = threading.Event()
        self.script.append(waiting(entered))
        with patch.object(agent_runs, 'WAIT_SECONDS', 0.05):
            found = self.run_it(client, **params)['structuredContent']
        self.assertEqual(found['state'], 'working')
        self.assertTrue(entered.wait(WAIT))  # so that the next run's reply is not taken by this one
        return found['runId']

    def reject(self, window, task_id, option='reject_once'):
        self.reach(task_id, *rec.WAITING)
        window.send(test_engine.answer(task_id, [ev.resume_entry(self.asked(task_id)['id'], payload={
            'optionId': option})], int(self.task(task_id)['generation'])))


def failing_cancel(engine, times=1):
    """The engine's cancel, failing the first `times` it is asked."""
    kept, left = engine.cancel_task, [None] * times

    def cancel(params):
        if left:
            left.pop()
            raise RuntimeError('It could not be stopped')
        return kept(params)
    cancel.left = left
    return patch.object(engine, 'cancel_task', cancel)


class Shared:
    """What a client sees in both forms and through both doors."""

    def test_with_no_agent_allowed_the_server_is_as_it_was(self):
        self.agent()
        client = self.client()
        self.assertEqual([name for name in self.names(client) if not name.startswith('kit_')], PRODUCT)
        for name, arguments in (('run_agent', {'agent': 'Reviewer', 'task': 'x'}), ('wait_agent_run', {'runId': 'x'}),
                                ('stop_agent_run', {'runId': 'x'})):
            with self.subTest(name=name):
                self.assertEqual(client.tool(name, arguments)['error'],
                                 {'code': -32602, 'message': f'Unknown tool: {name}'})
        self.assertEqual(self.agents_runs(), [])

    def test_a_run_ends_within_the_wait_and_its_answer_comes_back(self):
        self.allow(self.agent(description='Reads a change.'), self.agent('Writer'))
        client = self.client()
        listed = {tool['name']: tool for tool in client.result('tools/list')['tools']}
        self.assertEqual(list(listed)[-3:], list(agent_runs.NAMES))
        self.assertIn('- Reviewer: Reads a change.\n- Writer', listed['run_agent']['description'])
        self.script.append(answers('All is well.'))
        found = self.run_it(client, agent='REVIEWER')
        run, = self.agents_runs()
        self.assertEqual(found['structuredContent'], {'runId': run['id'], 'state': 'completed', 'answer': 'All is well.',
                                                      'spent': {'inputTokens': 10, 'outputTokens': 5}, 'changed': []})
        self.assertFalse(found['isError'])
        self.assertEqual(found['content'][0]['text'], 'All is well.')
        # A session of its own, whose title names both; the record is the agent's, in the folder the person chose.
        session = self.engine.get_session({'contextId': run['session_id']})
        self.assertEqual((session['origin'], session['kind'], session['title']), ('mcp', 'agent',
                                                                                 'MCP: scripted: Reviewer'))
        record = run['request']
        self.assertEqual((record['kind'], record['folder'], record.get('askClient')), ('agent', self.work, None))
        self.assertIn('read', record['tools'])
        self.assertEqual((record['settings'][CALLS]['value'], record['settings'][MINUTES]['value']), (50, 30))
        self.assertEqual(self.said(client.tool('wait_agent_run', {'runId': run['id']})['result']), self.said(found))

    def library(self) -> tuple:
        """Two collections, the first shared with outside clients: their ids."""
        ids = tuple(add_collection(self.runtime.context.storage, name) for name in ('Notes', 'Secret papers'))
        self.share_collections(ids[0])
        self.enterContext(provider_patch('list_models', return_value=[TAG]))
        self.enterContext(provider_patch('embed', return_value={'embeddings': [[1, 0]]}))
        return ids

    def share_collections(self, *collection_ids):
        self.engine.set_setting({'key': MCP_COLLECTIONS, 'value': list(collection_ids)})

    def test_a_client_lists_and_searches_the_shared_collections_alone(self):
        notes, secret = self.library()
        client = self.client()

        def searched(named):
            return client.tool('search_collection', {'collection': named, 'query': 'Alpha?'})['result']
        listed = client.tool('list_models', {'kind': 'collections'})
        self.assertEqual([each['id'] for each in listed['result']['structuredContent']['collections']], [notes])
        found = searched('Notes')
        self.assertEqual((found['isError'], len(found['structuredContent']['hits'])), (False, 2))
        for named, other in (('Secret papers', secret), (secret, 'Secret papers')):
            with self.subTest(named=named):
                refused = searched(named)
                self.refused(refused, f'There is no collection named {named}. The collections are: Notes.')
                self.assertNotIn(other, json.dumps(refused))
        self.assertNotIn('Secret', json.dumps(listed))
        self.share_collections()  # taken back: from the next call
        self.refused(searched('Notes'), f'There is no collection named Notes. {shared.NONE_SHARED}')

    def test_an_agent_a_client_starts_lists_and_searches_the_shared_collections_alone(self):
        _notes, secret = self.library()
        self.allow(self.agent())
        kept = self.db.knowledge.collection_documents(secret)[0]['id']  # in the collection not shared alone
        self.script += [answering(piece('Looking.', calls=[
            call('list_models', kind='collections'), call('search_collection', collection='Notes', query='x'),
            call('search_collection', collection='Secret papers', query='x'),
            call('read_document', collection='Notes'), call('read_document', document='Reference'),
            call('read_document', document=kept), call('read_document', collection='Secret papers')]), done()),
            answers('Done.')]
        found = self.run_it(self.client())
        self.assertFalse(found['isError'], found)
        logged = json.dumps(self.stored(found['structuredContent']['runId']))
        for words in ('1 collection.', '2 passages found in the collection Notes',
                      'There is no collection named Secret papers. The collections are: Notes.',
                      '1 document in the collection Notes, the newest first.',
                      'all 33 characters, page 1, in the collection Notes, stored as text#1:',
                      f'There is no document {kept} in the collections you can read.'):
            self.assertIn(words, logged)
        self.assertNotIn(secret, logged)

    def test_an_agent_not_offered_is_said_as_one_there_is_not(self):
        allowed, other = self.agent(), self.agent('Secret')
        self.allow(allowed)
        client = self.client()
        said = [self.said(self.run_it(client, agent=name)) for name in ('Secret', 'Nobody')]
        self.assertEqual(said[0].replace('Secret', '*'), said[1].replace('Nobody', '*'))
        self.assertEqual(said[0], 'No agent named Secret can be started here. The agents that can: Reviewer.')
        # One that has more since the person allowed it is one of them; allowed again, it is offered.
        self.change(other, tools=['read'])
        self.allow(allowed, other)
        self.change(other, tools=['read', 'write'])
        self.assertEqual(self.said(self.run_it(client, agent='Secret')), said[0])
        self.allow(allowed, other)
        self.assertIn('Secret', client.result('tools/list')['tools'][-3]['description'])
        self.engine.delete_agent({'id': other['id']})
        self.assertEqual(self.said(self.run_it(client, agent='Secret')), said[0])
        self.assertEqual(self.agents_runs(), [])

    def test_a_change_of_what_is_offered_is_met_at_the_next_call_and_seen_by_listing_again(self):
        made = self.agent(tools=['read'])
        client, other = self.client(), self.client('another')
        self.assertNotIn('run_agent', self.names(client))
        self.allow(made)
        for each in (client, other):
            self.assertIn('- Reviewer', each.result('tools/list')['tools'][-3]['description'])
        # No more than it had: the client meets it as it is now.
        self.change(made, name='Editor', system='Be brief.', settings={CALLS: 3})
        self.script.append(answers('Done.'))
        self.assertFalse(self.run_it(client, agent='Editor')['isError'])
        self.assertIn('- Editor', client.result('tools/list')['tools'][-3]['description'])
        # Widened, it is gone at once, and with it the tools of a client that has no run.
        self.change(made, tools=['read', 'write'])
        self.assertEqual(other.tool('run_agent', {'agent': 'Editor', 'task': 'x'})['error']['message'],
                         'Unknown tool: run_agent')
        self.assertNotIn('run_agent', self.names(client))
        self.allow(made)
        self.assertIn('run_agent', self.names(client))
        # So is one that another model would run, though it has no list of models and may use any.
        self.change(made, target={**TARGET, 'model': 'two'})
        self.assertNotIn('run_agent', self.names(client))
        self.allow(made)
        self.assertIn('run_agent', self.names(client))
        self.allow()
        self.assertNotIn('run_agent', self.names(client))
        # Neither form tells a client that its list changed; the newer one says how long a list may be kept.
        self.assertEqual((mcp_server.CAPABILITIES['tools'], mcp_server.MODERN_CAPABILITIES['tools']),
                         ({'listChanged': False}, {'listChanged': False}))
        self.assertEqual([notice for notice in client.notices if 'list_changed' in notice['method']], [])
        if self.modern:
            asked = client.request('tools/list')
            client.answer(asked)
            self.assertLessEqual(client.envelopes[asked]['ttlMs'], 60_000)

    def test_a_run_whose_agent_is_no_longer_allowed_is_stopped_and_no_other(self):
        made, other = self.agent(), self.agent('Writer')
        self.allow(made, other)
        client, second = self.client(), self.client('another')
        run_id, kept = self.working(client), self.working(second, agent='Writer')
        # An edit of the folders, a change of the agent and HTTP's switch leave it be.
        self.engine.set_setting({'key': MCP_AGENTS, 'value': [self.entry(made, folder=self.docs), self.entry(other)]})
        self.change(made, system='Another.', tools=None)
        self.engine.set_setting({'key': 'mcp_server.http', 'value': True})
        self.engine.set_setting({'key': 'mcp_server.http', 'value': False})
        time.sleep(0.2)
        self.assertEqual((self.state(run_id), self.state(kept)), (rec.WORKING, rec.WORKING))
        self.allow(other)
        self.reach(run_id, rec.CANCELED)
        found = client.tool('wait_agent_run', {'runId': run_id})['result']['structuredContent']
        self.assertEqual((found['state'], found['why']),
                         ('cancelled', 'It was stopped, as the user no longer lets clients start this agent.'))
        self.assertEqual(self.state(kept), rec.WORKING)
        self.engine.clear_setting({'key': MCP_AGENTS})
        self.reach(kept, rec.CANCELED)

    def test_an_agent_whose_folder_is_no_longer_granted_is_not_named_and_its_call_says_so(self):
        # The tools are listed as they can be called: while an agent is allowed, one that cannot be started too.
        self.allow(self.agent(), folders=[self.other])
        client = self.client()
        for grant in (lambda: None, lambda: (self.db.folders.add(self.other), self.db.folders.remove(self.granted['id']))):
            grant()
            tools = client.result('tools/list')['tools'][-3:]
            self.assertEqual([tool['name'] for tool in tools], list(agent_runs.NAMES))
            self.assertTrue(tools[0]['description'].endswith('The agents:\nnone can be started now'))
            self.refused(self.run_it(client), 'is no longer granted in Tureen')
            self.assertEqual(self.said(self.run_it(client, agent='Nobody')),
                             'No agent named Nobody can be started here. The agents that can: none.')
        self.db.folders.add(self.work)
        self.assertTrue(client.result('tools/list')['tools'][-3]['description'].endswith('The agents:\n- Reviewer'))
        self.assertEqual(self.agents_runs(), [])

    def test_arguments_that_do_not_fit_are_said(self):
        self.allow(self.agent())
        client = self.client()
        for name, arguments, words in (
                ('run_agent', {'agent': 'Reviewer', 'task': ' '}, 'task is text, and not empty'),
                ('run_agent', {'agent': 'Reviewer', 'task': 'x' * 32001}, 'task is at most 32000 characters'),
                ('run_agent', {'task': 'x'}, 'agent is text'),
                ('run_agent', {'agent': 'Reviewer', 'task': 'x', 'folder': '/'}, 'it takes no folder'),
                ('wait_agent_run', {'runId': 'x', 'seconds': 601}, 'seconds is a whole number from 0 to 600'),
                ('wait_agent_run', {'runId': 'x', 'seconds': True}, 'seconds is a whole number'),
                ('wait_agent_run', {'runId': 'x', 'offset': -1}, 'offset is a whole number from 0'),
                ('stop_agent_run', {}, 'runId is text')):
            with self.subTest(name=name, words=words):
                self.refused(client.tool(name, arguments)['result'], f'The arguments do not fit {name}: {words}')
        self.assertEqual(self.agents_runs(), [])

    def test_a_run_that_goes_on_is_waited_for_and_stopped_and_the_client_s_calls_go_on_meanwhile(self):
        self.allow(self.agent())
        client, other = self.client(), self.client('another')
        run_id = self.working(client)
        self.assertFalse(client.tool('kit_read', {'key': 'a'})['result']['isError'])
        asked = client.request('tools/call', {'name': 'wait_agent_run', 'arguments': {'runId': run_id, 'seconds': 1}})
        found = client.answer(asked)['result']
        self.assertEqual(found['structuredContent']['state'], 'working')
        said = (f'Call wait_agent_run within {agent_runs.LEASE_SECONDS} seconds, or the run is stopped.'
                if self.over_http else 'Call wait_agent_run with this runId to wait for its answer.')
        self.assertEqual(found['structuredContent']['next'], said)
        self.assertTrue(self.said(found).endswith(said))
        # Another client is told there is no such run, as of one there never was.
        for name in ('wait_agent_run', 'stop_agent_run'):
            for run in (run_id, 'x'):
                self.refused(other.tool(name, {'runId': run})['result'], f"This client has no agent's run {run}.")
        self.assertEqual(self.state(run_id), rec.WORKING)
        stopped = client.tool('stop_agent_run', {'runId': run_id})['result']
        self.assertEqual((stopped['structuredContent']['state'], stopped['structuredContent']['why'], stopped['isError']),
                         ('cancelled', 'It was stopped by this client.', False))
        self.assertEqual(self.state(run_id), rec.CANCELED)
        # The client's own session has its call alone.
        self.assertEqual(len({row['session_id'] for row in self.db.runs.list_runs(limit=9)[0]}), 2)

    def test_one_run_for_a_client_and_two_for_the_daemon(self):
        self.allow(self.agent())
        first, second, third = self.client('one'), self.client('two'), self.client('three')
        run_id = self.working(first)
        self.refused(self.run_it(first), f"This client already has an agent's run under way, the run {run_id}")
        other = self.working(second)
        found = self.run_it(third)
        self.refused(found, '2 agent runs of outside clients are under way')
        self.assertFalse(run_id in self.said(found) or other in self.said(found))
        first.tool('stop_agent_run', {'runId': run_id})
        self.script.append(answers('Now.'))
        self.assertEqual(self.run_it(third)['structuredContent']['answer'], 'Now.')
        second.tool('stop_agent_run', {'runId': other})

    def test_a_long_answer_comes_in_parts(self):
        self.allow(self.agent())
        client, text = self.client(), ''.join(f'{number:09} ' for number in range(1900))
        self.script.append(answers(text.strip()))
        found, parts = self.run_it(client)['structuredContent'], []
        while True:
            parts.append(found['answer'])
            if not found.get('more'):
                break
            found = client.tool('wait_agent_run', {'runId': found['runId'], 'offset': found['offset']})['result'][
                'structuredContent']
        self.assertEqual([len(part) for part in parts], [8000, 8000, 2999])
        self.assertEqual(''.join(parts), text.strip())
        self.assertNotIn('offset', found)

    def test_a_task_that_begins_with_a_slash_is_text(self):
        self.allow(self.agent())
        self.script.append(answers('Done.'))
        with patch('src.agent.by_name.begun', side_effect=AssertionError('A skill was looked for')):
            self.run_it(self.client(), task='/tidy the notes')
        run, = self.agents_runs()
        self.assertNotIn('loadSkills', run['request'])
        self.assertIn('/tidy the notes', json.dumps(self.calls[0]['messages']))

    def test_a_file_written_is_named_and_a_limit_reached_ends_the_run(self):
        self.db.folders.update(self.granted['id'], {'trust': 'trusted'})
        self.allow(self.agent(settings={CALLS: 1}))
        self.window()  # there to be asked, and asked no raise of a limit
        self.script += [answering(piece('Writing.', calls=[call('write', path='made.txt', content='x\n')]), done(1, 1)),
                        answering(piece('More.', calls=[call('kit_read', key='a')]), done(1, 1)), answers('Wrote it.')]
        found = self.run_it(self.client())['structuredContent']
        self.assertEqual((found['state'], found['changed']), ('completed', ['made.txt']))
        self.assertIn('It stopped at the limit limits.max_tool_calls (1), which is not raised', found['why'])
        self.assertTrue(os.path.exists(os.path.join(self.work, 'made.txt')))

    def test_a_model_s_failure_is_the_run_s(self):
        self.allow(self.agent())

        def broken(kwargs):
            raise RuntimeError('No model here')
        self.script += [broken] * 8
        found = self.run_it(self.client())
        self.assertEqual((found['isError'], found['structuredContent']['state']), (True, 'failed'))
        self.assertTrue(found['structuredContent']['why'])


class QuestionTests:
    """Tureen's window answers every question of such a run: never the client, whatever it says it can."""

    def eliciting(self):
        if self.modern:
            made = self.client()
            made.capabilities = {'elicitation': {'form': {}}}
            return made
        made = (HttpMcpClient(self.listener.port, TOKEN, FIRST) if self.over_http else McpClient(self.path, FIRST))
        self.addCleanup(made.close)
        made.initialize(capabilities={'elicitation': {'form': {}}})
        return made

    def asks(self, *calls):
        self.script += [answering(piece('Let me.', calls=list(calls)), done(1, 1)), answers('It was refused.')]

    def test_a_path_outside_and_a_command_are_the_window_s_to_answer(self):
        self.engine.containment = contain.Check(contain.ASK_BY_RULE, contain.SWITCHED_OFF, 'Not contained.')
        self.allow(self.agent())
        client, window = self.eliciting(), self.window()
        for asked in (call('read', path=os.path.join(self.other, 'x.txt')), call('shell', command='touch made')):
            with self.subTest(tool=asked['function']['name']):
                self.asks(asked)
                with patch.object(agent_runs, 'WAIT_SECONDS', 0.05):
                    run_id = self.run_it(client)['structuredContent']['runId']
                self.reach(run_id, *rec.WAITING)
                found = until(lambda: next((made for made in [client.tool('wait_agent_run', {
                    'runId': run_id, 'seconds': 0})['result']] if made['structuredContent']['state'] == 'waiting'),
                    None))
                self.assertIn("it is waiting for an answer in Tureen's window", self.said(found))
                self.reject(window, run_id)
                found = client.tool('wait_agent_run', {'runId': run_id})['result']['structuredContent']
                self.assertEqual((found['state'], found['answer']), ('completed', 'It was refused.'))
        self.assertEqual(client.asked, [])
        self.assertFalse(os.path.exists(os.path.join(self.work, 'made')))

    def test_with_nobody_at_a_window_what_would_ask_is_refused_at_once(self):
        self.engine.containment = contain.Check(contain.ASK_BY_RULE, contain.SWITCHED_OFF, 'Not contained.')
        self.allow(self.agent())
        client = self.eliciting()
        self.asks(call('read', path=os.path.join(self.other, 'x.txt')), call('shell', command='touch made'))
        found = self.run_it(client)['structuredContent']
        self.assertEqual(found['state'], 'completed')
        results = [event['content'] for event in self.stored_of(found['runId'], ev.TOOL_CALL_RESULT)]
        self.assertEqual([NOBODY in result for result in results], [True, True], results)
        self.assertEqual(client.asked, [])

    def test_a_role_with_no_model_is_asked_about_in_the_window_alone(self):
        self.allow(self.agent())
        client = self.eliciting()
        for window in (None, self.window):
            with self.subTest(window=window is not None):
                if window is not None:
                    window()
                self.asks(bare('kit_roled'))
                with patch.object(agent_runs, 'WAIT_SECONDS', 5 if window is None else 0.05):
                    run_id = self.run_it(client)['structuredContent']['runId']
                self.reach(run_id, *(rec.TERMINAL if window is None else rec.WAITING))
                client.tool('stop_agent_run', {'runId': run_id})
        self.assertEqual(client.asked, [])


class LineTests(Shared, QuestionTests, Case):
    def test_a_connection_that_closes_ends_its_run(self):
        self.allow(self.agent())
        client = self.client()
        run_id = self.working(client)
        client.close()
        self.reach(run_id, rec.CANCELED)
        # And one whose call is not answered yet.
        client = self.client('later')
        entered = threading.Event()
        self.script.append(waiting(entered))
        client.request('tools/call', {'name': 'run_agent', 'arguments': {'agent': 'Reviewer', 'task': 'x'}})
        self.assertTrue(entered.wait(WAIT))
        client.close()
        for run in self.agents_runs():
            self.reach(run['id'], rec.CANCELED)

    def test_a_call_cancelled_before_its_answer_stops_its_run_and_a_wait_cancelled_does_not(self):
        self.allow(self.agent())
        client, entered = self.client(), threading.Event()
        self.script.append(waiting(entered))
        asked = client.request('tools/call', {'name': 'run_agent', 'arguments': {'agent': 'Reviewer', 'task': 'x'}})
        self.assertTrue(entered.wait(WAIT))
        client.notify('notifications/cancelled', {'requestId': asked})
        first, = self.agents_runs()
        self.reach(first['id'], rec.CANCELED)
        run_id = until(lambda: self.engine_idle() and self.working(client))
        asked = client.request('tools/call', {'name': 'wait_agent_run', 'arguments': {'runId': run_id}})
        client.barrier()
        client.notify('notifications/cancelled', {'requestId': asked})
        client.barrier()
        self.assertEqual(self.state(run_id), rec.WORKING)
        client.tool('stop_agent_run', {'runId': run_id})

    def engine_idle(self):
        """Whether no agent's run of a client counts as under way."""
        return not self.service.mcp_sessions.agent_runs._under_way

    def test_a_marked_connection_is_refused_each_of_the_three(self):
        self.allow(self.agent())
        client = self.client(marked=True)
        self.assertIn('run_agent', self.names(client))
        for name in agent_runs.NAMES:
            with self.subTest(name=name):
                refused = client.tool(name, {'agent': 'Reviewer', 'task': 'x'})['error']
                self.assertEqual((refused['code'], refused['data']), (-31050, {'reason': 'marked'}))
        self.assertEqual(self.agents_runs(), [])

    def test_the_agent_s_settings_only_tighten_and_a_run_is_never_unlimited(self):
        client = self.client()
        for given, kept in (({CALLS: 80, MINUTES: 90}, (50, 30)), ({CALLS: 7, MINUTES: 4}, (7, 4)),
                            ({CALLS: None, MINUTES: None}, (50, 30))):
            with self.subTest(given=given):
                made = self.agent(f'With {given[CALLS]}', settings=given)
                self.allow(made)
                self.script.append(answers('Done.'))
                self.run_it(client, agent=made['name'])
                settings = self.agents_runs()[0]['request']['settings']
                self.assertEqual((settings[CALLS]['value'], settings[MINUTES]['value']), kept)
        count = len(self.agents_runs())
        self.engine.set_setting({'key': CALLS, 'value': None, 'profile': 'mcp'})
        self.refused(self.run_it(client, agent=made['name']), 'This agent has no limit of tool calls')
        self.assertEqual(len(self.agents_runs()), count)
        self.engine.set_setting({'key': MINUTES, 'value': 12, 'profile': 'mcp'})
        limited = self.agent('Limited', settings={CALLS: 60})
        self.allow(limited)
        self.script.append(answers('Done.'))
        self.run_it(client, agent='Limited')
        settings = self.agents_runs()[0]['request']['settings']
        self.assertEqual((settings[CALLS]['value'], settings[MINUTES]['value']), (60, 12))

    def test_the_agent_s_tools_model_and_instructions_are_the_run_s_and_outside_models_stay_the_person_s(self):
        self.allow(self.agent(tools=['read', 'kit_read'], system='Be exact.', thinking=True),
                   self.agent('Dear', target={'hostId': 'b52e', 'model': 'one'}))
        client = self.client()
        self.script.append(answers('Done.'))
        self.run_it(client)
        record = self.agents_runs()[0]['request']
        self.assertEqual((record['tools'], record['system'], record['thinking'], record['target']['model']),
                         (['read', 'kit_read'], 'Be exact.', True, 'one'))
        self.refused(self.run_it(client, agent='Dear'), 'This model is not allowed')

    def test_the_tool_that_writes_a_skill_is_in_no_client_s_run_by_default_or_named_and_stays_in_the_person_s(self):
        """WP-422: in the one default, and an agent allowed before it was is still offered."""
        own = replace(presets.PRESETS[presets.AGENT], own=presets.OWN_TOOLS)
        with patch.dict(presets.PRESETS, {presets.AGENT: own}):
            plain = self.agent()
            entry = self.entry(plain)
        named = self.agent('Writer', tools=['kit_read', presets.CREATE_SKILL])
        self.enterContext(patch.dict(presets.PRESETS, {presets.AGENT: replace(own, own=(*presets.OWN_TOOLS, presets.CREATE_SKILL))}))
        kept = self.entry(named)
        kept['allowed'] = {**kept['allowed'], 'tools': sorted(['kit_read', presets.CREATE_SKILL])}  # as one kept before
        self.engine.set_setting({'key': MCP_AGENTS, 'value': [entry, kept]})
        self.assertEqual([each['state'] for each in self.engine.agents_for_clients()['entries']], ['offered', 'offered'])
        client = self.client()
        for name in ('Reviewer', 'Writer'):
            with self.subTest(agent=name):
                self.script.append(answers('Done.'))
                run_id = self.run_it(client, agent=name)['structuredContent']['runId']
                tools = self.db.runs.get_run(run_id)['request']['tools']
                self.assertIn('kit_read', tools)
                self.assertNotIn(presets.CREATE_SKILL, tools)
                self.assertNotIn(presets.CREATE_SKILL, [tool['function']['name'] for tool in self.calls[-1]['tools']])
        # The same agent's tools in a run of the person's own.
        self.run_agent([piece('Done.'), done()], tools=['kit_read', presets.CREATE_SKILL])
        self.assertIn(presets.CREATE_SKILL, [tool['function']['name'] for tool in self.calls[-1]['tools']])

    def test_the_plans_of_a_project_are_in_no_client_s_run_that_names_them(self):
        """WP-466, WP-468: the agent names the tools, the one that reads and the three that change, and the run's call of each is one of no tool."""
        names = ['project_plans', 'write_project_plan', 'update_project_tasks', 'draw_project_diagram']
        self.allow(self.agent(tools=['kit_read', *names]))
        client = self.client()
        self.script += [answering(piece(calls=[{'function': {'name': name, 'arguments': {}}} for name in names]), done()), answers('Done.')]
        run_id = self.run_it(client)['structuredContent']['runId']
        self.assertEqual([[tool['function']['name'] for tool in each['tools']] for each in self.calls[-2:]], [['kit_read']] * 2)
        self.assertFalse(set(names) & set(self.db.runs.get_run(run_id)['request']['tools']))
        self.assertEqual(self.ended(run_id), [(name, 'invalid', 'unknown') for name in names])

    def test_the_agent_s_level_of_thinking_reaches_the_host(self):
        self.allow(self.agent(thinking='high'), self.agent('Plain'))
        client = self.client()
        for name, asked, sent in (('Reviewer', 'high', 'high'), ('Plain', 'default', None)):
            self.script.append(answers('Done.'))
            self.run_it(client, agent=name)
            self.assertEqual((self.agents_runs()[0]['request']['thinking'], self.calls[-1]['thinking']), (asked, sent))

    def test_a_call_with_a_progress_token_is_told_what_the_agent_does_and_never_what_it_gives_a_tool(self):
        self.allow(self.agent())
        client = self.client()
        self.script += [answering(piece('Looking.', calls=[call('kit_read', key='private')]), done()), answers('Done.')]
        self.run_it(client, _meta={'progressToken': 'p'})
        told = client.progress('p')
        self.assertTrue(told)
        self.assertEqual([notice['progress'] for notice in told], list(range(1, len(told) + 1)))
        self.assertNotIn('private', json.dumps(told))

    def test_the_person_s_pause_and_stop_are_seen(self):
        self.allow(self.agent())
        client = self.client()
        run_id = self.working(client)
        self.engine.cancel_task({'id': run_id})
        found = client.tool('wait_agent_run', {'runId': run_id})['result']['structuredContent']
        self.assertEqual((found['state'], found['why']), ('cancelled', 'It was stopped in Tureen.'))

    def test_an_ended_run_is_forgotten_in_time(self):
        self.allow(self.agent())
        client = self.client()
        self.script.append(answers('Done.'))
        run_id = self.run_it(client)['structuredContent']['runId']
        with patch.object(agent_runs, 'REMEMBERED_SECONDS', 0.0):
            self.refused(client.tool('wait_agent_run', {'runId': run_id})['result'], "has no agent's run")

    def test_a_tool_switched_off_for_clients_is_off_for_the_agent_too(self):
        self.allow(self.agent())
        self.engine.set_setting({'key': MCP_TOOLS, 'value': ['kit_read']})
        self.script += [answering(piece('Looking.', calls=[call('kit_read', key='a')]), done()), answers('Done.')]
        self.run_it(self.client())
        self.assertEqual(self.kit['kit_read'].calls, [])

    def test_the_setting_is_checked_whole(self):
        made = self.agent()
        entry = self.entry(made)
        allowed = entry['allowed']
        for value in ('x', [entry, entry], [{**entry, 'folder': 'relative'}], [{**entry, 'folders': ['x']}],
                      [{**entry, 'folders': [f'/{number}' for number in range(17)]}], [{**entry, 'more': 1}],
                      [{**entry, 'agent': f'{number}'} for number in range(33)], [{**entry, 'agent': 'nobody'}],
                      [{**entry, 'agent': 'small'}],
                      [{**{key: value for key, value in entry.items() if key != 'allowed'}, 'updatedAt': 'x'}],
                      [{**entry, 'allowed': {**allowed, 'tools': ['b', 'a']}}],
                      [{**entry, 'allowed': {**allowed, 'tools': [f'{number:03}' for number in range(513)]}}]):
            with self.subTest(value=str(value)[:80]), self.assertRaises(Exception) as raised:
                self.engine.set_setting({'key': MCP_AGENTS, 'value': value})
            self.assertIn(MCP_AGENTS, str(raised.exception))
        self.engine.set_setting({'key': MCP_AGENTS, 'value': [entry]})
        # One whose agent is gone since keeps nobody from changing the others.
        self.engine.delete_agent({'id': made['id']})
        self.engine.set_setting({'key': MCP_AGENTS, 'value': [entry, self.entry(self.agent('Later'))]})

    def test_the_record_says_whom_the_run_was_started_for_and_no_other_run_may(self):
        self.allow(self.agent('Reviewer ' + 'r' * 60))
        client = self.client('An\u202eEditor\n' + 'x' * 60)
        self.script.append(answers('Done.'))
        self.run_it(client, agent='Reviewer ' + 'r' * 60)
        record = self.agents_runs()[0]['request']
        client_name, agent = rec.started_for(record)
        self.assertEqual((client_name[:10], len(client_name), len(agent)), ('An\ufffdEditor ', 40, 40))
        self.assertIsNone(rec.started_for({**record, 'profile': 'tab'}))
        for profile in ('tab', 'cli'):
            with self.subTest(profile=profile), self.assertRaisesRegex(Exception, 'startedFor'):
                self.engine.send(rec.send_params(rec.message('m1', rec.ROLE_USER, [
                    rec.text_part('x')]), rec.request_record('agent', target=TARGET, started_for={'client': 'a', 'agent': 'b'})), profile)

    def test_a_removed_agent_s_run_whose_stop_failed_is_stopped_soon_after(self):
        self.allow(self.agent())
        run_id = self.working(self.client())
        with patch.object(agent_runs, 'WITHDRAWN_SECONDS', 0.1), failing_cancel(self.engine, 2) as cancel:
            self.allow()
            self.reach(run_id, rec.CANCELED)
            self.assertEqual(cancel.left, [])
        self.assertLess(agent_runs.WITHDRAWN_SECONDS, 60)

    def test_an_agent_removed_as_its_run_is_being_started_is_not_run(self):
        self.allow(self.agent())
        made = agent_runs.request_of

        def slowly(*args):
            self.allow()
            return made(*args)
        with patch.object(agent_runs, 'request_of', slowly):
            self.refused(self.run_it(self.client()), 'No agent named Reviewer can be started here.')
        self.assertEqual(self.agents_runs(), [])
        self.assertTrue(self.engine_idle())

    def results(self, run_id) -> list:
        return [event['content'] for event in self.stored_of(run_id, ev.TOOL_CALL_RESULT)]

    def test_what_the_person_said_never_to_binds_a_client_s_run_and_what_they_allowed_does_not(self):
        self.engine.containment = contain.Check(contain.ASK_BY_RULE, contain.SWITCHED_OFF, 'Not contained.')
        self.db.folders.update(self.granted['id'], {'trust': 'trusted'})
        self.allow(self.agent())
        client = self.client()

        def ran(*calls_) -> list:
            self.script += [answering(piece('Now.', calls=list(calls_)), done()), answers('Done.')]
            return self.results(self.run_it(client)['structuredContent']['runId'])
        write = call('write', path='made.txt', content='x')
        self.assertNotIn('rule the user set', ran(write)[0])  # unasked, in a folder that is trusted
        rules = [self.db.rules.add('tool', effect='deny', tool='write'),
                 self.db.rules.add('command', effect='deny', prefix=['touch'])]
        os.remove(os.path.join(self.work, 'made.txt'))
        for result in ran(write, call('shell', command='nice touch made')):
            self.assertIn('A rule the user set refuses this call', result)
        self.assertEqual([name for name in os.listdir(self.work) if name.startswith('made')], [])
        for rule in rules:
            self.db.rules.remove(rule)
        # Always, said in the window, is the window's: here nobody is there to ask, so the call is refused.
        self.db.rules.add('tool', tool='kit_network')
        self.assertIn(NOBODY, ran(call('kit_network', url='https://example.org/'))[0])
        self.assertEqual(self.kit['kit_network'].calls, [])
        # The person's own run has it, and a rule of `mcp` is no matter to it.
        self.db.rules.add('tool', effect='deny', profile='mcp', tool='kit_network')
        self.run_agent([piece('Now.', calls=[call('kit_network', url='https://example.org/')]), done()],
                       [piece('Done.'), done()], tools=['kit_network'])
        self.assertEqual(len(self.kit['kit_network'].calls), 1)

    def test_a_client_s_own_call_is_not_bound_by_what_the_person_said_never_to(self):
        self.db.rules.add('tool', effect='deny', tool='kit_read')
        client = self.client()
        self.assertFalse(client.tool('kit_read', {'key': 'a'})['result']['isError'])
        self.db.rules.add('tool', effect='deny', profile='mcp', tool='kit_read')
        self.assertTrue(client.tool('kit_read', {'key': 'a'})['result']['isError'])

    def test_never_answered_during_a_client_s_run_is_a_rule_of_outside_clients(self):
        self.allow(self.agent())
        client, window = self.client(), self.window()
        self.script += [answering(piece('Now.', calls=[call('kit_network', url='https://example.org/')]), done()),
                        answers('Done.')]
        with patch.object(agent_runs, 'WAIT_SECONDS', 0.05):
            run_id = self.run_it(client)['structuredContent']['runId']
        self.reject(window, run_id, 'reject_always')
        self.reach(run_id, rec.COMPLETED)
        self.assertEqual([(rule['effect'], rule['profile'], rule['tool']) for rule in self.db.rules.rules()],
                         [('deny', 'mcp', 'kit_network')])

    def test_a_changed_file_is_named_from_its_folder_and_never_by_where_it_lies(self):
        link, further = os.path.join(self.root, 'link'), self.place('further')
        os.symlink(self.work, link)
        self.db.folders.update(self.granted['id'], {'trust': 'trusted'})
        self.db.folders.add(further, trust='trusted')
        made = self.agent()
        self.engine.set_setting({'key': MCP_AGENTS, 'value': [self.entry(made, folder=link, folders=[further])]})
        client, window = self.client(), self.window()
        outside = os.path.join(self.other, 'far.txt')
        self.script += [answering(piece('Now.', calls=[
            call('write', path='docs/in.txt', content='x'), call('write', path=os.path.join(further, 'a', 'b.txt'),
                                                                 content='x')]), done()),
                        answering(piece('And.', calls=[call('write', path=outside, content='x')]), done()),
                        answers('Done.')]
        with patch.object(agent_runs, 'WAIT_SECONDS', 0.05):
            run_id = self.run_it(client)['structuredContent']['runId']
        self.reject(window, run_id, 'allow_once')
        found = client.tool('wait_agent_run', {'runId': run_id})['result']
        self.assertTrue(os.path.exists(outside))
        self.assertEqual(sorted(found['structuredContent']['changed']), ['docs/in.txt', 'far.txt', 'further/a/b.txt'])
        self.assertNotIn(self.root, json.dumps(found))

    def test_at_most_so_many_changed_files_are_named(self):
        self.allow(self.agent())
        client = self.client()
        self.script.append(answers('Done.'))
        run_id = self.run_it(client)['structuredContent']['runId']
        changes = [{'path': os.path.join(self.work, f'{number}.txt'), 'reverted': False} for number in range(203)]
        changes += [dict(changes[0]), {'path': os.path.join(self.work, 'back.txt'), 'reverted': True}]
        with patch.object(type(self.engine), 'list_changes', lambda _engine, _params: {'changes': changes}):
            found = client.tool('wait_agent_run', {'runId': run_id})['result']
        self.assertEqual((len(found['structuredContent']['changed']), found['structuredContent']['changedMore']),
                         (200, 3))
        self.assertIn('199.txt, and 3 more.', self.said(found))

    def test_a_folder_s_trust_is_read_as_the_run_writes(self):
        self.allow(self.agent())
        client = self.client()
        for trust, written in (('read_only', False), ('trusted', True), ('read_only', False)):
            with self.subTest(trust=trust):
                self.db.folders.update(self.granted['id'], {'trust': trust})
                self.script += [answering(piece('Now.', calls=[call('write', path=f'{trust}.txt', content='x')]), done()),
                                answers('Done.')]
                found = self.run_it(client)['structuredContent']
                self.assertEqual(found['changed'], [f'{trust}.txt'] if written else [])
                self.assertEqual(os.path.exists(os.path.join(self.work, f'{trust}.txt')), written)

    def test_an_agent_s_description_is_cut_in_the_tool_s(self):
        self.allow(self.agent(description='d' * 250))
        said = self.client().result('tools/list')['tools'][-3]['description'].rsplit('\n', 1)[1]
        self.assertEqual(said, f'- Reviewer: {"d" * 199}…')

    def test_a_stop_that_failed_is_tried_again(self):
        self.allow(self.agent())
        for again in ('stop', 'close'):
            with self.subTest(again=again):
                client = self.client(again)
                run_id = self.working(client)
                run = self.service.mcp_sessions.agent_runs.find(
                    self.service.mcp_sessions.agent_runs._under_way[0].lane, run_id)
                with failing_cancel(self.engine) as cancel, patch.object(agent_runs, 'STOP_SECONDS', 0.05):
                    client.tool('stop_agent_run', {'runId': run_id})
                    until(lambda: not run.stopping)
                    self.assertEqual(cancel.left, [])
                self.assertEqual(self.state(run_id), rec.WORKING)
                if again == 'stop':
                    found = client.tool('stop_agent_run', {'runId': run_id})['result']['structuredContent']
                    self.assertEqual(found['state'], 'cancelled')
                else:
                    client.close()
                self.reach(run_id, rec.CANCELED)
                until(lambda: run.over)


class SecondFormLineTests(LineTests):
    FORM = SECOND


class TaskTests(Case):
    """The second form's tasks (`io.modelcontextprotocol/tasks`), over the line."""
    FORM = SECOND

    def tasking(self, name='scripted', **how):
        made = self.client(name, **how)
        made.capabilities = TASKS
        return made

    def started(self, client) -> dict:
        found = self.run_it(client)
        self.assertEqual(found['status'], 'working')
        self.assertEqual((found['ttlMs'], found['pollIntervalMs']), (3_600_000, 5000))
        return found

    def test_discover_names_the_extension(self):
        self.assertEqual(self.client().result('server/discover')['capabilities'],
                         {'tools': {'listChanged': False}, 'resources': {}, **TASKS})

    def test_a_task_is_made_asked_after_and_answered(self):
        self.allow(self.agent())
        client, go = self.tasking(), threading.Event()

        def slow(kwargs):
            go.wait(WAIT)
            yield piece('Found it.')
            yield done(3, 2)
        self.script.append(slow)
        task_id = self.started(client)['taskId']
        found = client.result('tasks/get', {'taskId': task_id})
        self.assertEqual((found['status'], found['taskId']), ('working', task_id))
        self.assertTrue(found['statusMessage'].startswith('The agent is working, '))
        self.assertEqual(client.result('tasks/update', {'taskId': task_id, 'inputResponses': {}}), {})
        go.set()
        found = until(lambda: next((made for made in [client.result('tasks/get', {'taskId': task_id})]
                                    if made['status'] == 'completed'), None))
        self.assertEqual((found['result']['structuredContent']['answer'], found['result']['isError']),
                         ('Found it.', False))
        self.assertEqual(client.result('tasks/cancel', {'taskId': task_id}), {})  # ended: nothing to stop
        self.assertEqual(client.result('tasks/get', {'taskId': task_id})['status'], 'completed')

    def test_a_task_is_cancelled(self):
        self.allow(self.agent())
        client, entered = self.tasking(), threading.Event()
        self.script.append(waiting(entered))
        task_id = self.started(client)['taskId']
        self.assertTrue(entered.wait(WAIT))
        self.assertEqual(client.result('tasks/cancel', {'taskId': task_id}), {})
        found = until(lambda: next((made for made in [client.result('tasks/get', {'taskId': task_id})]
                                    if made['status'] == 'cancelled'), None))
        self.assertEqual(found['statusMessage'], 'It was stopped by this client.')

    def test_a_task_of_an_agent_no_longer_allowed_is_stopped(self):
        self.allow(self.agent())
        client, entered = self.tasking(), threading.Event()
        self.script.append(waiting(entered))
        task_id = self.started(client)['taskId']
        self.assertTrue(entered.wait(WAIT))
        client.close()
        self.allow()
        self.reach(task_id, rec.CANCELED)
        found = until(lambda: next((made for made in [self.tasking().result('tasks/get', {'taskId': task_id})]
                                    if made['status'] == 'cancelled'), None))
        self.assertEqual(found['statusMessage'], agent_runs.WITHDRAWN)

    def test_a_task_goes_on_once_its_connection_has_closed(self):
        self.allow(self.agent())
        client, go = self.tasking(), threading.Event()

        def slow(kwargs):
            go.wait(WAIT)
            yield piece('Found it.')
            yield done()
        self.script.append(slow)
        task_id = self.started(client)['taskId']
        client.close()
        later = self.tasking()
        self.assertEqual(later.result('tasks/get', {'taskId': task_id})['status'], 'working')
        go.set()
        self.reach(task_id, rec.COMPLETED)

    def test_a_task_not_the_client_s_is_not_found_and_a_client_with_no_tasks_is_told_what_it_lacks(self):
        self.allow(self.agent())
        client = self.tasking()
        self.script.append(waiting())
        task_id = self.started(client)['taskId']
        plain = self.client()
        for method in agent_runs.TASK_METHODS:
            with self.subTest(method=method):
                for asked, given in ((self.tasking('another'), task_id), (client, 'x')):
                    refused = asked.call(method, {'taskId': given})['error']
                    self.assertEqual((refused['code'], refused['message']),
                                     (-32602, 'Failed to retrieve task: Task not found'))
                self.assertEqual(client.call(method, {})['error']['code'], -32602)
                refused = plain.call(method, {'taskId': task_id})['error']
                self.assertEqual((refused['code'], refused['data']), (-32021, {'requiredCapabilities': TASKS}))
                marked = self.tasking(marked=True).call(method, {'taskId': task_id})['error']
                self.assertEqual((marked['code'], marked['data']), (-31050, {'reason': 'marked'}))
        self.assertEqual(self.state(task_id), rec.WORKING)
        client.result('tasks/cancel', {'taskId': task_id})
        self.reach(task_id, rec.CANCELED)

    def test_the_first_form_has_no_tasks(self):
        client = self.client()
        client.result('initialize', {'protocolVersion': FIRST, 'capabilities': TASKS,
                                     'clientInfo': {'name': 'old', 'version': '1'}}, form=FIRST)
        self.assertEqual(client.call('tasks/get', {'taskId': 'x'}, form=FIRST)['error']['code'], -32601)
        self.allow(self.agent())
        self.script.append(answers('Done.'))
        found = client.call('tools/call', {'name': 'run_agent', 'arguments': {'agent': 'Reviewer', 'task': 'x'}},
                            form=FIRST)['result']
        self.assertEqual(found['structuredContent']['state'], 'completed')

    def test_a_question_leaves_the_task_working_and_a_failure_is_its_result(self):
        self.allow(self.agent())
        client, window = self.tasking(), self.window()
        self.script += [answering(piece('Let me.', calls=[call('read', path=os.path.join(self.other, 'x'))]), done()),
                        answers('Refused.')]
        task_id = self.started(client)['taskId']
        self.reach(task_id, *rec.WAITING)
        found = until(lambda: next((made for made in [client.result('tasks/get', {'taskId': task_id})]
                                    if 'waiting' in made.get('statusMessage', '')), None))
        self.assertEqual((found['status'], found['statusMessage']),
                         ('working', "The agent is waiting for an answer in Tureen's window."))
        self.reject(window, task_id)
        self.reach(task_id, rec.COMPLETED)

        def broken(kwargs):
            raise RuntimeError('No model here')
        self.script += [broken] * 8
        task_id = until(lambda: next((made for made in [self.run_it(client)] if 'taskId' in made), None))['taskId']
        found = until(lambda: next((made for made in [client.result('tasks/get', {'taskId': task_id})]
                                    if made['status'] != 'working'), None))
        self.assertEqual((found['status'], found['result']['isError']), ('completed', True))


class HttpTests(Shared, QuestionTests, Case):
    over_http = True

    def test_a_run_nobody_waits_for_is_stopped_at_the_end_of_its_lease(self):
        self.allow(self.agent())
        with patch.object(agent_runs, 'LEASE_SECONDS', 0.3):
            client = self.client()
            run_id = self.working(client)
            self.reach(run_id, rec.CANCELED)
            found = client.tool('wait_agent_run', {'runId': run_id})['result']['structuredContent']
        self.assertEqual(found['why'], 'It was stopped, as its client did not call wait_agent_run within 0.3 seconds.')
        until(lambda: not [thread for thread in threading.enumerate() if thread.name == 'TureenMcpLease'])

    def watching(self) -> list:
        return [thread for thread in threading.enumerate() if thread.name == 'TureenMcpLease']

    def test_a_lease_whose_stop_failed_stops_its_run_at_its_next_end_and_another_s_run_at_its_own(self):
        self.allow(self.agent())
        with patch.object(agent_runs, 'LEASE_SECONDS', 0.4), failing_cancel(self.engine) as cancel:
            first, second = self.working(self.client('one')), self.working(self.client('two'))
            self.reach(first, rec.CANCELED)
            self.reach(second, rec.CANCELED)
            self.assertEqual(cancel.left, [])
        until(lambda: not self.watching())

    def test_a_watcher_that_broke_is_followed_by_another(self):
        self.allow(self.agent())
        runs, broken = self.service.mcp_sessions.agent_runs, threading.Event()

        def breaks():
            broken.set()
            raise SystemExit  # as a thread ends that nothing is said of
        client = self.client()
        with patch.object(runs, '_watch_leases', breaks):
            run_id = self.working(client)
            self.assertTrue(broken.wait(WAIT))
            until(lambda: not self.watching())
        self.assertFalse(runs._watching)
        with patch.object(agent_runs, 'LEASE_SECONDS', 0.3):
            client.tool('wait_agent_run', {'runId': run_id, 'seconds': 0})
            self.reach(run_id, rec.CANCELED)

    def test_a_run_waited_for_lives_past_its_lease(self):
        self.allow(self.agent())
        with patch.object(agent_runs, 'LEASE_SECONDS', 1.0):
            client = self.client()
            run_id = self.working(client)
            began = time.monotonic()
            while time.monotonic() - began < 2.5:  # one wait longer than the lease, then short ones
                client.tool('wait_agent_run', {'runId': run_id, 'seconds': 0 if time.monotonic() - began > 1.2 else 1})
                time.sleep(0.1)
                self.assertEqual(self.state(run_id), rec.WORKING)
            self.reach(run_id, rec.CANCELED)

    def test_a_run_that_waits_for_the_person_is_under_the_lease(self):
        self.allow(self.agent())
        self.window()
        self.script.append(answering(piece('Let me.', calls=[call('read', path=os.path.join(self.other, 'x'))]), done()))
        with patch.object(agent_runs, 'LEASE_SECONDS', 0.5), patch.object(agent_runs, 'WAIT_SECONDS', 0.05):
            run_id = self.run_it(self.client())['structuredContent']['runId']
            self.reach(run_id, rec.CANCELED)

    def test_the_end_of_a_session_ends_its_run(self):
        if self.modern:
            self.skipTest('The second form has no session')
        self.allow(self.agent())
        client = self.client()
        run_id = self.working(client)
        session, = self.listener._sessions.values()
        self.assertTrue(session.busy())
        self.assertEqual(client.delete(), 204)
        client.session = None
        self.reach(run_id, rec.CANCELED)

    def test_the_listener_s_end_ends_a_session_s_run(self):
        if self.modern:
            self.skipTest('The second form has no session: its lease ends it')
        self.allow(self.agent())
        run_id = self.working(self.client())
        self.listener.stop()
        self.reach(run_id, rec.CANCELED)


class SecondFormHttpTests(HttpTests):
    FORM = SECOND

    def test_a_stream_closed_before_the_answer_ends_the_run_and_a_wait_s_does_not(self):
        self.allow(self.agent())
        client, entered = self.client(), threading.Event()
        self.script.append(waiting(entered))

        def ask():
            client.request('tools/call', {'name': 'run_agent', 'arguments': {'agent': 'Reviewer', 'task': 'x'}},
                           request_id='r')
        asking = threading.Thread(target=ask, daemon=True)
        asking.start()
        self.assertTrue(entered.wait(WAIT))
        client.cancel('r')
        asking.join(WAIT)
        run, = self.agents_runs()
        self.reach(run['id'], rec.CANCELED)
        until(lambda: not self.service.mcp_sessions.agent_runs._under_way)
        run_id = self.working(client)
        client.request('tools/call', {'name': 'wait_agent_run', 'arguments': {'runId': run_id}}, request_id='w')
        client.cancel('w')
        self.assertEqual(self.state(run_id), rec.WORKING)
        client.tool('stop_agent_run', {'runId': run_id})

    def test_a_task_outlives_the_lease_and_its_name_is_held_to_its_header(self):
        self.allow(self.agent())
        client, go = self.client(), threading.Event()
        client.capabilities = TASKS

        def slow(kwargs):
            go.wait(WAIT)
            yield piece('Found it.')
            yield done()
        self.script.append(slow)
        with patch.object(agent_runs, 'LEASE_SECONDS', 0.2):
            task_id = self.run_it(client)['taskId']
            time.sleep(0.6)
            self.assertEqual(client.result('tasks/get', {'taskId': task_id})['status'], 'working')
        params = {'taskId': task_id, '_meta': client.meta()}
        for method in agent_runs.TASK_METHODS:
            message = {'jsonrpc': '2.0', 'id': 1, 'method': method, 'params': params}
            headers = client.headers(message, SECOND)
            for given in ('another', None):
                with self.subTest(method=method, given=given):
                    wrong = {name: value for name, value in {**headers, 'Mcp-Name': given}.items() if value is not None}
                    status, answered = client.post_now(json.dumps(message).encode(), wrong)
                    self.assertEqual((status, answered['error']['code']), (400, -32020))
        message = {'jsonrpc': '2.0', 'id': 1, 'method': 'tasks/get', 'params': {
            'taskId': task_id, '_meta': {**client.meta(), jsonrpc.META_CAPABILITIES: {}}}}
        status, answered = client.post_now(json.dumps(message).encode(), client.headers(message, SECOND))
        self.assertEqual((status, answered['error']['code']), (400, -32021))
        go.set()
        self.reach(task_id, rec.COMPLETED)
        found = until(lambda: next((made for made in [client.result('tasks/get', {'taskId': task_id})]
                                    if made['status'] == 'completed'), None))
        self.assertEqual(found['result']['structuredContent']['answer'], 'Found it.')


class ElsewhereTests(Case):
    """What a client's run of an agent leaves as it is for others."""

    def test_the_window_s_and_a_command_s_run_of_an_agent_load_a_skill_and_ask_as_before(self):
        with patch('src.agent.by_name.begun', side_effect=lambda record, message, *_rest: rec_begun(record, message)
                   ) as looked:
            for profile in ('tab', 'cli'):
                self.run_agent([piece('Done.'), done()], prompt='/tidy up', profile=profile)
        self.assertEqual(looked.call_count, 2)

    def test_no_other_list_of_tools_has_the_three(self):
        self.allow(self.agent())
        for params in ({}, {'preset': 'agent'}):
            self.assertFalse(set(agent_runs.NAMES) & {tool['name'] for tool in self.engine.list_tools(params)['tools']})
        self.assertFalse(set(agent_runs.NAMES) & set(self.context.tools.names()))


def rec_begun(record, message):
    from src.engine.run import Begun
    return Begun(record, message)


if __name__ == '__main__':
    unittest.main()
