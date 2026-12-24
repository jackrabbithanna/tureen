"""A run's folders told to an outside MCP server (step 9, WP-232), against the scripted server (`mcp_server_script.py`),
which asks for them in the middle of a call in either form. With the server's switch on the client declares
`roots` in both forms and answers a request that belongs to a call with that call's folders, a request that belongs to
none or to several with none; with it off it declares nothing more and refuses as before, the folders never looked at.
Nothing sends `notifications/roots/list_changed`. What a run is told: an agent's run with a working folder that folder
first and then its others, each once, by its real path, encoded; a recipe's run in a folder its folder; a folder
granted for the run alone; a chat's turn, an agent's run without a working folder, a recipe's in none and a typed call
none. A switch changed while the server's
connection is open ends it, and the next call is told as the switch now says.

Every folder is one the test made under a temporary folder; no model is called (the chat's scripted host). The waits
are generous where a slow machine must start Python in time. Every server ends by itself at its script's `life`; the
tests end their connections and look at the end that no process of theirs is left."""
import json
import os
import threading
import time
import unittest
import uuid
from types import SimpleNamespace

import test_tool_run
from engine_kind import until
from src import tool_run
from src.agent import presets
from src.engine import records as rec
from src.engine.errors import InvalidParamsError
from src.mcp import client
from src.tools import executor, paths
from src.tools import mcp as outside
from test_chat_run import answering, call, done, piece
from test_mcp_client_forms import check_written
from test_mcp_client_http import HttpCase
from test_mcp_client_questions import ACCEPTED_ANSWER, ASK, Answers, answers_in, asking_calls, lines_of
from test_mcp_client_stdio import LIFE, SCRIPT, STARTED, StdioCase, gone
from test_agent_loop import TARGET
from test_mcp_runs import RunsCase, WAIT
from test_mcp_tools import TOOLS, script_of
from test_new_agent import BY_RULE, NewAgentCase
from test_recipe_agent import ORCHESTRATOR, for_agent
from test_recipe_run import RecipeCase

ROOTS_ASK = {'request': {'method': 'roots/list'}}
DECLARED = {'elicitation': {'form': {}}, 'roots': {'listChanged': False}}
FOLDERS = [{'uri': 'file:///srv/work', 'name': 'work'}, {'uri': 'file:///srv/other', 'name': 'other'}]
LIST_CHANGED = 'notifications/roots/list_changed'
NOT_FOUND = -32601


def tearDownModule():
    end = time.monotonic() + LIFE + 5
    while time.monotonic() < end and not all(gone(pid) for pid in STARTED):
        time.sleep(0.1)
    left = [pid for pid in STARTED if not gone(pid)]
    assert not left, f'Processes left running: {left}'


class Told:
    """A call's folders as the test gives them: each time they were looked at, kept."""

    def __init__(self, folders):
        self.folders, self.looked = folders, 0

    def __call__(self):
        self.looked += 1
        return self.folders


def sent_methods(lines: list) -> list:
    return [line.get('method') for line in lines if 'method' in line]


class PartsTests(unittest.TestCase):
    """The folders in a URI, the folders of a run, and which runs are told them, alone."""

    def test_a_path_is_a_file_uri_of_its_bytes_percent_encoded(self):
        for path, uri in (('/srv/work', 'file:///srv/work'),
                          ('/srv/a b#c%d é', 'file:///srv/a%20b%23c%25d%20%C3%A9'),
                          ('/srv/x?y&z', 'file:///srv/x%3Fy%26z'),
                          ('/', 'file:///')):
            with self.subTest(path=path):
                self.assertEqual(outside.file_uri(path), uri)
        # A name that is not UTF-8 is told by its bytes.
        self.assertEqual(outside.file_uri(os.fsdecode(b'/srv/\xff')), 'file:///srv/%FF')

    def test_the_folders_told_are_the_granted_ones_in_order_each_once_none_inside_another(self):
        folders = paths.Folders('/srv/work', (paths.Grant('/srv/work', 'trusted', 1),
                                              paths.Grant('/srv/work/inner', 'ask', 2),
                                              paths.Grant('/srv/other', 'ask', 3),
                                              paths.Grant('/srv/work', 'ask')), own=('/srv/own',))
        self.assertEqual(outside.roots_of(folders), FOLDERS)
        self.assertEqual(outside.roots_of(paths.Folders('/', (paths.Grant('/', 'ask'),))),
                         [{'uri': 'file:///', 'name': '/'}])
        self.assertEqual(outside.roots_of(paths.Folders()), [])
        self.assertEqual(outside.roots_of(None), [])

    def test_only_an_agent_s_or_a_recipe_s_run_with_a_working_folder_is_told_its_folders(self):
        for kind, request, told in (('agent', {'folder': '/srv/work'}, True), ('recipe', {'folder': '/srv/work'}, True),
                                    ('agent', {'folder': '/srv/work', 'preset': presets.CONDUCTOR}, True),
                                    ('agent', {'preset': presets.AGENT}, False), ('agent', {}, False),
                                    ('agent', {'folder': ''}, False), ('recipe', {'allowedFolders': ['/srv']}, False),
                                    ('chat', {'folder': '/srv/work'}, False), ('tool', {'folder': '/srv/work'}, False),
                                    ('decision', {'folder': '/srv/work'}, False)):
            with self.subTest(kind=kind, request=request):
                context = SimpleNamespace(kind=kind, request=request)
                self.assertIs(executor.works_in_folders(context), told)

    def test_a_pending_call_tells_its_context_s_folders_only_where_its_run_works_in_them(self):
        folders = paths.Folders('/srv/work', (paths.Grant('/srv/work', 'trusted'),))
        for works, told in ((True, [{'uri': 'file:///srv/work', 'name': 'work'}]), (False, [])):
            with self.subTest(works=works):
                pending = outside._Pending.__new__(outside._Pending)
                pending.ctx = SimpleNamespace(folders=folders, works_in_folders=works)
                self.assertEqual(pending.told(), told)


class StdioRootsTests(StdioCase):
    def told_server(self, *asked, roots=True, form='first', **more) -> client.Connection:
        """A started server whose echo asks `asked` in turn, in `form`, its switch as `roots` says."""
        self.record = self.path('record')
        script = script_of(self.record, calls=asking_calls(*asked), form=form, **more)
        made = self.connection(script, row=self.row(script, roots=roots)).start()
        STARTED.append(made.pid)
        return made

    def test_the_first_form_declares_roots_and_tells_a_call_its_folders(self):
        made = self.told_server(ROOTS_ASK, ASK)
        told, answers = Told(FOLDERS), Answers(ACCEPTED_ANSWER)
        result = made.call('tools/call', {'name': 'echo', 'arguments': {}}, WAIT, asked=answers, roots=told)
        self.assertEqual(result['structuredContent'], {'answers': [{'roots': FOLDERS}, ACCEPTED_ANSWER]})
        self.assertEqual((told.looked, answers.asked), (1, [ASK]))
        lines = lines_of(self.record)
        check_written(lines, DECLARED)
        initialize, = [line for line in lines if line.get('method') == 'initialize']
        self.assertEqual(initialize['params']['capabilities'], DECLARED)
        self.assertNotIn(LIST_CHANGED, sent_methods(lines))
        logged = self.logged(made)
        self.assertIn('the server asked for roots; 2 folders were told', logged)
        self.assertNotIn('/srv/', logged)

    def test_the_second_form_declares_roots_answers_them_and_sends_the_call_again(self):
        made = self.told_server(ROOTS_ASK, ROOTS_ASK, form='second')
        told = Told(FOLDERS)
        result = made.call('tools/call', {'name': 'echo', 'arguments': {'q': 1}}, WAIT, roots=told)
        self.assertEqual(result['structuredContent'], {'answers': [{'roots': FOLDERS}, {'roots': FOLDERS}]})
        self.assertEqual(told.looked, 2)
        lines = lines_of(self.record)
        check_written(lines, DECLARED)
        calls = [line['params'] for line in lines if line.get('method') == 'tools/call']
        self.assertEqual(len(calls), 3)
        self.assertEqual([each.get('inputResponses') for each in calls],
                         [None, {'q0': {'roots': FOLDERS}}, {'q1': {'roots': FOLDERS}}])
        self.assertEqual(calls[0]['_meta'][client.jsonrpc.META_CAPABILITIES], DECLARED)
        self.assertNotIn(LIST_CHANGED, sent_methods(lines))

    def test_with_the_switch_off_nothing_more_is_declared_and_roots_are_refused_as_before(self):
        made = self.told_server(ROOTS_ASK, roots=False)
        told = Told(FOLDERS)
        result = made.call('tools/call', {'name': 'echo', 'arguments': {}}, WAIT, asked=Answers(), roots=told)
        answer, = result['structuredContent']['answers']
        self.assertEqual(answer['error']['code'], NOT_FOUND)
        self.assertEqual(told.looked, 0)
        lines = lines_of(self.record)
        check_written(lines)
        initialize, = [line for line in lines if line.get('method') == 'initialize']
        self.assertEqual(initialize['params']['capabilities'], client.CAPABILITIES)
        self.assertNotIn('roots', self.logged(made))
        made.close()
        # The second form: the call ends in the words it ended in before.
        made = self.told_server(ROOTS_ASK, roots=False, form='second')
        with self.assertRaisesRegex(client.ClientError, 'which folders Tureen shares with it during the call '
                                                         r'\(roots\)'):
            made.call('tools/call', {'name': 'echo', 'arguments': {}}, WAIT, roots=told)
        self.assertEqual(told.looked, 0)
        lines = lines_of(self.record)
        check_written(lines)
        self.assertEqual(len([line for line in lines if line.get('method') == 'tools/call'
                              and client.jsonrpc.META_VERSION in line['params'].get('_meta', {})]), 1)

    def test_a_request_that_belongs_to_no_call_is_told_no_folder(self):
        made = self.told_server(ask=[{'method': 'roots/list'}, {'method': 'roots/list', 'params': {}}])
        until(lambda: len([line for line in lines_of(self.record) if 'method' not in line]) >= 2, WAIT,
              'The server was not answered')
        answered = {line['id']: line for line in lines_of(self.record) if 'method' not in line}
        self.assertEqual((answered['asked-0']['result'], answered['asked-1']['result']), ({'roots': []}, {'roots': []}))
        check_written(lines_of(self.record), DECLARED)
        logged = self.logged(made)
        self.assertIn('a request for roots that belongs to none of Tureen\'s calls was told no folder', logged)
        self.assertIn('the server asked for roots; 0 folders were told', logged)

    def test_a_request_while_two_calls_run_on_one_connection_is_told_no_folder(self):
        made = self.told_server(ROOTS_ASK)
        stop = threading.Event()
        other = Told(FOLDERS)
        waiting = threading.Thread(target=lambda: self.assertRaises(
            client.RequestCancelled, made.call, 'tools/call', {'name': 'wait', 'arguments': {}}, WAIT, stop=stop,
            roots=other), daemon=True)
        waiting.start()
        until(lambda: any((line.get('params') or {}).get('name') == 'wait' for line in lines_of(self.record)),
              WAIT, 'The first call was not made')
        told = Told(FOLDERS)
        result = made.call('tools/call', {'name': 'echo', 'arguments': {}}, WAIT, roots=told)
        stop.set()
        waiting.join(WAIT)
        self.assertFalse(waiting.is_alive())
        self.assertEqual(result['structuredContent'], {'answers': [{'roots': []}]})
        self.assertEqual((told.looked, other.looked), (0, 0))
        self.assertIn('a request for roots was told no folder: several calls were running', self.logged(made))

    def test_folders_that_cannot_be_given_are_told_as_none(self):
        made = self.told_server(ROOTS_ASK)

        def broken():
            raise RuntimeError('no folders')
        result = made.call('tools/call', {'name': 'echo', 'arguments': {}}, WAIT, roots=broken)
        self.assertEqual(result['structuredContent'], {'answers': [{'roots': []}]})


class HttpRootsTests(HttpCase):
    def told(self, harness, roots=True) -> str:
        server_id = self.add(harness)
        self.store.update(server_id, {'roots': roots})
        return server_id

    def test_both_forms_over_http_declare_roots_and_tell_a_call_its_folders(self):
        for form in ('first', 'second'):
            with self.subTest(form=form):
                harness = self.harness({'form': form, 'tools': TOOLS, 'calls': asking_calls(ROOTS_ASK)})
                made = self.start(self.told(harness))
                told = Told(FOLDERS)
                result = made.call('tools/call', {'name': 'echo', 'arguments': {}}, WAIT, roots=told)
                self.assertEqual(result['structuredContent'], {'answers': [{'roots': FOLDERS}]})
                self.assertEqual(told.looked, 1)
                bodies = harness.bodies()
                check_written(bodies, DECLARED)
                self.assertEqual(harness.mismatches, [])
                self.assertEqual(answers_in(bodies), [{'roots': FOLDERS}])
                self.assertNotIn(LIST_CHANGED, sent_methods(bodies))
                if form == 'first':
                    initialize, = [body for body in bodies if body.get('method') == 'initialize']
                    self.assertEqual(initialize['params']['capabilities'], DECLARED)

    def test_with_the_switch_off_over_http_roots_are_refused_as_before(self):
        harness = self.harness({'form': 'first', 'tools': TOOLS, 'calls': asking_calls(ROOTS_ASK)})
        made = self.start(self.told(harness, roots=False))
        told = Told(FOLDERS)
        result = made.call('tools/call', {'name': 'echo', 'arguments': {}}, WAIT, roots=told)
        answer, = result['structuredContent']['answers']
        self.assertEqual((answer['error']['code'], told.looked), (NOT_FOUND, 0))
        check_written(harness.bodies())
        harness = self.harness({'form': 'second', 'tools': TOOLS, 'calls': asking_calls(ROOTS_ASK)})
        made = self.start(self.told(harness, roots=False))
        with self.assertRaisesRegex(client.ClientError, r'which folders Tureen shares with it during the call \(roots\)'):
            made.call('tools/call', {'name': 'echo', 'arguments': {}}, WAIT, roots=told)
        self.assertEqual(told.looked, 0)
        check_written(harness.bodies())


class RunRootsTests(NewAgentCase, RecipeCase, RunsCase):
    """In runs, through the engine: an agent's working folder the test made granted `trusted`, a folder inside
    it and the `elsewhere` folder granted `ask`."""

    def setUp(self):
        super().setUp()
        self.mode(BY_RULE)
        self.inner = os.path.join(self.work, 'inner')
        os.makedirs(self.inner)
        self.db.folders.add(self.inner, trust='ask')
        self.db.folders.add(self.elsewhere, trust='ask')

    def told_server(self, form='first', roots=True) -> str:
        """A server of a name of its own whose echo (`self.tool`, called by `self.echo`) asks for roots, in `form`,
        recorded in a file of its own, its switch as `roots` says: its id."""
        self.records += 1
        self.name = f'teller{self.records}'
        self.tool = f'{self.name}__echo'
        self.echo = dict(call(self.tool, q='hi'), id='call_1')
        record = os.path.join(self.folder, f'record-roots-{self.records}')
        script = script_of(record, calls=asking_calls(ROOTS_ASK), form=form)
        server_id = self.add(self.name, arguments=[str(SCRIPT), json.dumps(script)], roots=roots)
        self.recorded_at = record
        return server_id

    def got(self) -> list:
        return answers_in(lines_of(self.recorded_at))

    @staticmethod
    def roots(*folders) -> dict:
        return {'roots': [{'uri': outside.file_uri(folder), 'name': os.path.basename(folder)} for folder in folders]}

    def calls_echo(self):
        return [piece(calls=[self.echo]), done()], [piece('Done.'), done()]

    def assertDone(self, task):
        self.assertEqual(task['status']['state'], rec.COMPLETED, self.results(task['id']))

    def server_log(self, server_id) -> str:
        with open(client.log_path(self.folder, server_id), encoding='utf-8', errors='replace') as file:
            return file.read()

    def test_a_new_agent_s_call_is_told_its_working_folder_then_its_others_in_both_forms(self):
        for form in ('first', 'second'):
            with self.subTest(form=form):
                server_id = self.told_server(form)
                task = self.new_agent(*self.calls_echo(), tools=['read', self.tool], allowed_folders=[self.elsewhere])
                self.assertDone(task)
                # The folder inside the working folder is told with it, not again.
                self.assertEqual(self.got(), [self.roots(self.work, self.elsewhere)])
                check_written(lines_of(self.recorded_at), DECLARED)
                self.assertNotIn(LIST_CHANGED, sent_methods(lines_of(self.recorded_at)))
                logged = self.server_log(server_id)
                self.assertIn('the server asked for roots; 2 folders were told', logged)
                self.assertNotIn(self.root, logged)

    def test_a_folder_through_a_link_is_told_by_its_real_path_and_its_name_encoded(self):
        odd = self.place('a b#c%d é')
        self.db.folders.add(odd, trust='ask')
        link = os.path.join(self.root, 'link')
        os.symlink(self.work, link)
        self.told_server()
        task = self.new_agent(*self.calls_echo(), folder=link, tools=[self.tool], allowed_folders=[odd])
        self.assertDone(task)
        told, = self.got()
        self.assertEqual(told, self.roots(self.work, odd))
        self.assertTrue(told['roots'][1]['uri'].endswith('/a%20b%23c%25d%20%C3%A9'), told)
        self.assertEqual(told['roots'][1]['name'], 'a b#c%d é')

    def test_a_folder_granted_for_a_command_s_run_alone_is_told(self):
        third = self.place('third')
        self.told_server()
        record = rec.request_record('agent', target=TARGET, folder=third,
                                    tools=[self.tool], run_grants=[{'path': third}])
        self.script += [answering(*chunks) for chunks in self.calls_echo()]
        params = rec.send_params(rec.message(str(uuid.uuid4()), rec.ROLE_USER, [rec.text_part('Do it.')]), record)
        task = self.reach(test_tool_run.in_process(self.engine).send(params, 'cli')['id'], *rec.TERMINAL,
                          *rec.WAITING)
        self.assertDone(task)
        self.assertEqual(self.got(), [self.roots(third)])

    def test_a_recipe_that_works_in_a_folder_is_told_its_folders(self):
        self.told_server()
        self.script += [answering(*chunks) for chunks in self.calls_echo()]
        # An outside tool is on in a run whose session has it on, the recipe's tools narrowing those.
        task = self.play(for_agent(tools=['read', self.tool]), folder=self.work, allowedFolders=[self.elsewhere],
                         session_settings={'request': {'tools': ['read', self.tool]}})
        self.assertDone(task)
        self.assertEqual(self.record(task['id'])['folder'], self.work)
        self.assertEqual(self.got(), [self.roots(self.work, self.elsewhere)],
                         (self.ended(task['id']), self.results(task['id']), self.offered()))

    def test_a_chat_a_run_and_a_recipe_without_a_working_folder_and_a_typed_call_are_told_no_folder(self):
        server_id = self.told_server()
        task = self.turn(*self.calls_echo(), names=(self.tool,))
        self.assertDone(task)
        self.assertEqual(self.got(), [{'roots': []}])
        task = self.go(*self.calls_echo(), tools=[self.tool])
        self.assertDone(task)
        self.assertEqual(self.got(), [{'roots': []}] * 2)
        self.script += [answering(*chunks) for chunks in self.calls_echo()]
        task = self.play({'format': 1, 'name': 'Plain', 'prompt': 'Do it.', 'roles': ORCHESTRATOR,
                          'tools': [self.tool]}, session_settings={'request': {'tools': [self.tool]}})
        self.assertDone(task)
        self.assertNotIn('folder', self.record(task['id']))
        self.assertEqual(self.got(), [{'roots': []}] * 3, self.ended(task['id']))
        made = test_tool_run.in_process(self.engine).send(tool_run.send_params(self.tool, {'q': 'hi'}), 'tab')
        self.assertEqual(self.reach(made['id'], *rec.TERMINAL)['status']['state'], rec.COMPLETED)
        self.assertEqual(self.got(), [{'roots': []}] * 4)
        self.assertEqual(self.server_log(server_id).count('the server asked for roots; 0 folders were told'), 4)

    def test_a_switch_changed_while_the_connection_is_open_ends_it_and_the_next_call_is_told_as_it_now_says(self):
        server_id = self.told_server(roots=False)
        task = self.new_agent(*self.calls_echo(), tools=[self.tool])
        self.assertDone(task)
        refused, = self.got()
        self.assertEqual(refused['error']['code'], NOT_FOUND)
        running = self.holder.started(server_id)
        self.assertIsNotNone(running)
        changed = self.engine.update_server({'id': server_id, 'roots': True})
        self.assertEqual((changed['server']['roots'], changed['reset']), (True, False))
        until(lambda: self.holder.started(server_id) is None and gone(running.pid), WAIT,
              'The connection was not ended')
        task = self.new_agent(*self.calls_echo(), tools=[self.tool])
        self.assertDone(task)
        self.assertEqual(self.got()[1:], [self.roots(self.work)])
        # Off again: refused again, and the folders not looked at.
        self.engine.update_server({'id': server_id, 'roots': False})
        task = self.new_agent(*self.calls_echo(), tools=[self.tool])
        self.assertDone(task)
        self.assertEqual(self.got()[2]['error']['code'], NOT_FOUND)
        with self.assertRaises(InvalidParamsError):
            self.engine.update_server({'id': server_id, 'roots': 'on'})


if __name__ == '__main__':
    unittest.main()
