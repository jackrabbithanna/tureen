"""Plan commands on the private socket, with a pseudo-terminal and in-memory transports."""
import json
import queue
import shlex
import unittest
import threading
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

import test_cli_chat
from gi.repository import Gio, Soup
from engine_kind import WAIT, until
from src.agent import request
from src.chatgpt_sessions import Sessions
from src.cli import complete, statuses
from src.engine import events as ev
from src.engine import names, own, plans
from src.engine import records as rec
from src.engine.calls import EngineService
from src.engine.client import EngineClient
from src.engine.connection import Connection, hello
from src.engine.errors import ClientNotPermittedError
from src.engine.server import Server
from src.providers import OllamaProvider
from src.providers.chatgpt import LIMIT, USAGE
from test_chatgpt_plans import PROMPT, Fixture, answer
from test_chatgpt_provider import DELTA, FINISH, SECRET, SLUG, URL
from test_chatgpt_tools import HOST, TARGET
from test_cli_approval import Screen
from test_mcp_agent_runs import Case
from test_recipe_run import prompted

CHAT = ('chat', '--host', 'Personal', '--model', SLUG)


def message(**fields):
    return rec.send_params(request.request_message(PROMPT), dict(kind='chat', target=TARGET, **fields))


class CommandTests(Fixture, Case):
    leave_out = ('chat', 'agent', 'tool', 'recipe')

    def command(self):
        client = EngineClient(Connection.open(self.path, hello('test', '0', 'command')), profile='cli')
        self.addCleanup(client.close)
        return client

    def cold(self):
        self.sessions = self.context.chatgpt = Sessions(Path(self.folder), self.keys, self.storage.get_host)
        self.addCleanup(self.sessions.close)
        self.assertEqual(self.sessions.snapshot(HOST).status, 'unchecked')
        self.clear()

    def cli(self, *argv, typed=None, stdin=None):
        self.command_client = self.command()
        self.screen = Screen(self) if typed else None
        with patch.object(test_cli_chat, 'AT_PROMPT', 'Allow for This Run [y/N] '):
            status, out, err = test_cli_chat.Case.tureen(self, *argv, screen=self.screen,
                                                       steps=[typed] if typed else (), stdin=stdin)
        self.command_client.close()
        for secret in (SECRET, 'test-subject', 'client-' + HOST, 'test-refresh', self.sessions.snapshot(HOST).label,
                       'operationId', 'sessionGeneration', 'auth.openai.com', PROMPT):
            self.assertNotIn(secret, out + err)
        return status, out, err

    def test_pipes_rules_and_yes_do_not_answer(self):
        self.context.providers.credentials = self.keys
        saved = self.window().add_host(dict(name='API', provider='openai_official', url=URL, apiKey='only-this-key'))
        self.db.rules.add('tool', tool='generate_text', host_id=HOST, model=SLUG)
        provider = self.context.providers.connection(self.storage.get_host(saved['id']))
        calls = []

        def listed(address, data, method, timeout, cancel, prepare, **kwargs):
            message = Soup.Message.new(method, address())
            prepare(message, cancel)
            calls.append(message.get_request_headers().get_one('Authorization'))
            return dict(data=[dict(id='gpt-4o')])

        self.enterContext(patch.object(self.transport, 'request', listed))
        provider.list_models(cancellable=Gio.Cancellable())
        self.assertEqual(calls, ['Bearer only-this-key'])
        self.cold()
        self.assertEqual(self.cli(*CHAT, '--yes', 'paid', stdin=PROMPT)[0], statuses.REFUSED)
        self.silent()
        for typed in (None, b'n\n', b'\n'):
            status, out, err = self.cli(*CHAT, '--json', '--yes', 'paid', PROMPT, typed=typed, stdin='yes\n')
            self.assertEqual(status, statuses.REFUSED, err)
            self.assertEqual(json.loads(out.splitlines()[-1])['code'], names.REFUSED)
            self.assertIn('Manage Hosts', err)
            self.silent()
            self.assertFalse(self.calls)
            self.assertEqual(calls, ['Bearer only-this-key'])

    def test_terminal_consent_is_per_run_and_json_excludes_input(self):
        self.cold()
        self.transport.replies = [[DELTA, FINISH]]
        status, out, err = self.cli(*CHAT, '--json', PROMPT, typed=b'y\n', stdin='typed elsewhere')
        self.assertEqual(status, 0, err)
        self.assertIn('Personal', self.screen.text())
        self.assertIn(SLUG, self.screen.text())
        self.assertEqual(len(self.transport.posts), 1)
        self.assertIn(PROMPT, str(self.transport.posts[0]))
        self.assertIn('hello', out)
        self.assertNotIn('typed elsewhere', out)
        self.assertEqual(json.loads(out.splitlines()[-1])['type'], ev.RUN_FINISHED)
        self.clear()
        self.assertEqual(self.cli(*CHAT, '--trace', PROMPT, typed=b'n\n')[0], statuses.REFUSED)
        self.silent()

    def test_saved_agent_and_prompt_recipe(self):
        self.agent(target=TARGET, tools=[])
        self.db.settings.bind_role('orchestrator', HOST, SLUG)
        self.engine.put_recipe({'document': prompted(PROMPT)})
        for args in [('run', '--agent', 'Reviewer', PROMPT), ('recipe', 'run', 'Asked')]:
            with self.subTest(command=args[0]):
                self.clear()
                self.transport.replies = [[DELTA, FINISH]]
                status, out, err = self.cli(*args, '--json', typed=b'yes\n')
                self.assertEqual(status, 0, err)
                self.assertIn('hello', out)
                self.assertEqual(len(self.transport.posts), 1)

    def test_plan_search_terminal_question_is_separate(self):
        self.agent(target=TARGET, tools=['web_search'])
        self.transport.replies = [[DELTA, FINISH]]
        send = Screen.type

        def accept_then_decline(screen, typed):
            send(screen, typed)
            screen.wait_for('Your answer [')
            send(screen, b'n\n')

        with patch.object(Screen, 'type', accept_then_decline):
            status, out, err = self.cli('run', '--agent', 'Reviewer', '--json', PROMPT, typed=b'y\n')
        self.assertEqual(status, 0, err)
        shown = ' '.join(self.screen.text().split())
        self.assertIn('Searches use your ChatGPT plan.', shown)
        self.assertIn('Tureen cannot limit how many searches a single reply makes.', shown)
        self.assertNotIn('web_search', out)
        post, = self.transport.posts
        self.assertNotIn('include', post)

    def test_partial_quota_and_paused_discovery(self):
        self.transport.replies = [[DELTA, dict(type='response.failed', response=dict(error=dict(
            message=SECRET, code=LIMIT)))]]
        status, out, err = self.cli(*CHAT, '--json', PROMPT, typed=b'y\n')
        self.assertEqual(status, statuses.LIMIT, err)
        self.assertIn('hello', out)
        self.assertEqual(json.loads(out.splitlines()[-1])['code'], names.LIMIT)
        self.assertIn(USAGE, err)
        self.assertEqual(len(self.transport.posts), 1)
        self.clear()
        for args in [(*CHAT, PROMPT), ('models', '--host', 'Personal'), ('hosts', 'test', 'Personal')]:
            status, out, err = self.cli(*args, '--json')
            self.assertNotEqual(status, 0)
            if args[0] != 'chat':
                self.assertIn(USAGE, err)
            self.silent()

    def test_only_named_discovery_and_no_completion_traffic(self):
        self.cold()
        client = self.command()
        self.assertIn('Personal', complete.hosts(lambda method, params: client._call(method, params, WAIT)))
        self.assertEqual(self.cli('hosts', 'list', '--json')[0], 0)
        self.enterContext(patch.object(OllamaProvider, "probe", return_value="ok"))
        self.enterContext(patch.object(OllamaProvider, "list_models", return_value=[]))
        self.assertNotIn('Personal', self.cli('models')[1])
        self.assertNotIn('Personal', self.cli('hosts', 'test')[1])
        self.silent()
        status, out, err = self.cli('models', '--host', 'Personal', '--query', 'GPT', '--limit', '1', '--json')
        self.assertEqual(status, 0, err)
        self.assertEqual(json.loads(out)['hosts'][0]['models'][0]['name'], SLUG)
        status, out, err = self.cli('hosts', 'test', 'Personal', '--json')
        self.assertEqual(status, 0, err)
        self.assertTrue(json.loads(out)['results'][0]['ok'])
        self.assertEqual(self.sent_http.call_count, 2)
        self.assertFalse(self.transport.posts)

    def listening_window(self):
        window, notices = self.window(), queue.Queue()
        window.listen_changes(lambda event: notices.put(event['params']) if event['method'] == names.PLAN_ASK else None)
        window.prepare_plan({'action': 'listen'})
        return window, notices

    def test_only_the_chosen_window_can_answer_and_the_command_owns_the_run(self):
        other, command = self.window(), self.command()
        self.assertEqual(self.cli(*CHAT, '--ask-window', PROMPT)[0], statuses.REFUSED)
        window, notices = self.listening_window()
        with patch.object(plans, 'SECONDS', .15):
            self.assertEqual(self.cli(*CHAT, '--ask-window', PROMPT)[0], statuses.REFUSED)
            stale = notices.get(timeout=WAIT)
        self.assertRaises(ClientNotPermittedError, window.answer_plan, answer(stale))
        for after in (True, False):
            task = command.send(message(askWindow=True, canAnswer=True))
            item = notices.get(timeout=WAIT)
            self.assertIsNone(own.violation(names.PLAN_ASK, item))
            self.assertEqual(item['taskId'], task['id'])
            for wrong in (other, command):
                self.assertRaises(ClientNotPermittedError, wrong.answer_plan, answer(item))
            if after:
                self.assertRaises(ClientNotPermittedError, window.answer_plan, answer(item, afterClose=True))
            else:
                command.close()
                self.reach(task['id'], rec.FAILED)
                self.assertRaises(ClientNotPermittedError, window.answer_plan, answer(item))
            self.reach(task['id'], rec.FAILED)
            self.silent()

    def test_disconnect_or_stop_while_queued(self):
        window, notices = self.listening_window()
        for stop in (False, True):
            command = self.command()
            entered, release = threading.Event(), threading.Event()

            @contextmanager
            def gate(*args, **kwargs):
                entered.set()
                self.assertTrue(release.wait(WAIT))
                with self.sent_http(*args, **kwargs) as result:
                    yield result
            with patch.object(self.transport, 'response', gate):
                task = command.send(message(askWindow=True))
                window.answer_plan(answer(notices.get(timeout=WAIT)))
                try:
                    self.assertTrue(entered.wait(WAIT))
                    run = self.engine._runs[task['id']]
                    if stop:
                        window.cancel_task(dict(id=task['id']))
                    else:
                        command.close()
                    until(run.stop.is_set)
                finally:
                    release.set()
                self.reach(task['id'], rec.CANCELED)
                self.read.assert_not_called()
                self.assertFalse(self.transport.posts)

    def test_sign_out_before_answer_and_restart(self):
        window, notices = self.listening_window()
        command = self.command()
        task = command.send(message(askWindow=True))
        item = notices.get(timeout=WAIT)
        window.sign_out_host(dict(id=HOST, generation=item['generation']))
        self.clear()
        self.assertRaises(ClientNotPermittedError, window.answer_plan, answer(item))
        self.reach(task['id'], rec.FAILED)
        self.silent()
        command.close()
        window.close()
        self.restart()
        self.path += '2'
        server = Server(self.path, EngineService(self.engine, 'unix:' + self.path, '0'), marks=lambda sock: False).start()
        self.addCleanup(server.stop)
        self.register(HOST)
        self.connect()
        self.cold()
        self.assertRaises(ClientNotPermittedError, self.command().answer_plan, answer(item))
        self.assertEqual(self.cli(*CHAT, PROMPT, typed=b'n\n')[0], statuses.REFUSED)
        self.silent()
        self.transport.replies = [[DELTA, FINISH]]
        self.assertEqual(self.cli(*CHAT, PROMPT, typed=b'y\n')[0], 0)
        self.assertEqual(len(self.transport.posts), 1)

    def test_usable_model_name_in_plain_listing(self):
        status, out, err = self.cli('models', '--host', 'Personal')
        self.assertEqual(status, 0, err)
        self.assertIn(SLUG, out)

    def test_saved_runs_also_need_permission(self):
        self.agent(target=TARGET, tools=[])
        self.db.settings.bind_role('orchestrator', HOST, SLUG)
        self.engine.put_recipe({'document': prompted(PROMPT)})
        self.cold()
        for args in [('run', '--agent', 'Reviewer', PROMPT), ('recipe', 'run', 'Asked')]:
            with self.subTest(command=args[0]):
                status, out, err = self.cli(*args, '--json', typed=b'n\n')
                self.assertEqual(status, statuses.REFUSED, err)
                self.assertEqual(json.loads(out.splitlines()[-1])['code'], names.REFUSED)
                self.silent()


class PageTests(unittest.TestCase):
    def test_command_and_host_pages(self):
        from src.cli.main import parser
        from src.providers.chatgpt import ChatGPTProvider
        from src.providers.chatgpt_tools import NAMESPACE
        from test_step9_documentation import msgids, page, section

        commands = section('command-line.md', 'ChatGPT')
        examples = [line for line in commands.splitlines() if line.startswith('tureen ')]
        self.assertGreaterEqual(len(examples), 6)
        cli = parser('0')
        for line in examples:
            cli.parse_args(shlex.split(line)[1:])
        self.assertIn(f'{plans.SECONDS} seconds', commands)
        self.assertIn(USAGE, commands)
        self.assertIn(f'`{NAMESPACE}` namespace', page('model-updates.md'))
        hosts, labels = section('hosts-and-providers.md', 'ChatGPT'), msgids()
        self.assertIn(USAGE, hosts)
        for label in ('Manage Hosts', 'Continue with ChatGPT', 'Using ChatGPT plan', 'Refresh models list',
                      'Test Connection', 'I reviewed usage. Allow new requests.'):
            self.assertIn(f'**{label}**', hosts)
            self.assertIn(label, labels)
        matrix = section('hosts-and-providers.md', 'What each host type supports')
        header, _, *rows = [[cell.strip() for cell in line.split('|')[1:-1]]
                            for line in matrix.splitlines() if line.startswith('|')]
        index = header.index(ChatGPTProvider.label)
        for row in rows:
            self.assertEqual(len(row), len(header), row)
        for name, field in [('Structured output', 'structured_output'), ('Decisions', 'decisions'),
                            ('Embeddings for Knowledge', 'embeddings'), ('Image generation', 'image_generation'),
                            ('[Reasoning carried', 'carries_reasoning'), ('[PDFs sent', 'documents'),
                            ('[Web search', 'web_search'), ('[An exact count', 'exact_count')]:
            row, = [row for row in rows if row[0].startswith(name)]
            self.assertEqual(row[index] == '✓', getattr(ChatGPTProvider.capabilities, field), row)
