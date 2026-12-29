"""The quick ask window (step 8, WP-209): `app.quick-ask` opens it with no main window, a question's answer streams
beneath it as Markdown, a follow-up is asked in the same hidden session, Escape and closing delete that session, and
Continue in Tureen moves it to the history and opens it in the main window. The model is `quick_ask.model`, else the
default model, and the window's picker offers the allowed models alone. The real application object, an engine in
process and a scripted model; the window's context is the test's, so that what the window lets go of is seen. Needs a
display."""
import os
import socket
import tempfile
import threading
import time
import unittest
import uuid
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from gi.repository import Adw, Gdk, Gio, Gtk

import notify_service
import store_reads
import window_modes
from provider_fixture import provider_patch
from host_kit import MemoryKeys
from src import chatgpt_oauth as oauth
from src.chatgpt_records import Records, Registration
from src.providers.chatgpt import LIMIT
from test_chatgpt_provider import DELTA, FINISH, SECRET, SLUG, URL
from test_chatgpt_tools import HOST, Script
from src import flatpak
from src import notifications as notes
from src import window_notices
from src import chat_run
from src.engine import plans
from src.engine import reader as rd
from src.engine import records as rec
from src.main import TureenApplication
from src.preferences import PreferencesDialog
from src.providers import ProviderError, RequestCancelled
from src.quick_ask import QuickAskWindow
from src.runtime import Runtime
from src.settings_registry import QUICK_ASK_MODEL, QUICK_ASK_SHORTCUT
from src.window import TureenWindow
from src.window_context import WindowContext
from test_chat_run import REPLAYED
from test_chat_view import done, piece
from test_quick_session import FakeSender
from test_rejoin import shown
from test_ui import pump_until
from test_daemon import gone, signal_exactly
from test_window_daemon import WAIT as DAEMON_WAIT
from test_window_daemon import VERSION, DaemonCase, said, setUpModule, tearDownModule  # noqa: F401

WAIT = 15
# The models the scripted host lists.
MODELS = ['test', 'other']


def strings(dropdown):
    model = dropdown.get_model()
    return [model.get_string(i) for i in range(model.get_n_items())]


class ShortcutDouble:
    """The desktop portal's client as the application meets it (`global_shortcut.GlobalShortcut`): each bind kept,
    for the test to answer."""
    trigger = None

    def __init__(self):
        self.binds: list = []

    def bind(self, done, parent=''):
        self.binds.append(done)

    def close(self):
        pass


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class QuickCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.runtime = Runtime(self.temp.name).start()
        self.context = self.runtime.context
        self.storage = self.context.storage
        self.stack = ExitStack()
        for name, value in [('list_models', MODELS), ('show_model', {'capabilities': ['completion']}),
                            ('list_decision_models', []), ('list_image_models', [])]:
            self.stack.enter_context(provider_patch(name, return_value=value))
        # The scripted model: each call takes the next of `script`, a function of the call's keywords that yields its
        # chunks, or answers `answer N`.
        self.script: list = []
        self.calls: list = []
        self.stack.enter_context(provider_patch('chat', side_effect=self.answer))
        self.app = TureenApplication('0.0.0')
        # Its own name, so that the test never reaches a running Tureen.
        self.app.set_application_id('io.github.jackrabbithanna.Tureen.Test' + uuid.uuid4().hex)
        self.app.set_flags(Gio.ApplicationFlags.NON_UNIQUE)
        self.app.register(None)
        self.closed: list = []
        self.attach_errors: list = []
        self.stack.enter_context(patch.object(self.app, 'open_context', self.open_context))
        self.host = self.storage.get_all_hosts()[0]
        window_modes.connect(self)
        self.addCleanup(self.close)

    def open_context(self):
        """The window's context over this test's engine, whose closing is counted rather than stopping the engine; or
        the first of `attach_errors` raised, as an attach that fails raises it."""
        if self.attach_errors:
            raise self.attach_errors.pop(0)
        base = self.runtime.window_context()
        self.made = WindowContext(base.engine, close=lambda: self.closed.append(True), services=base.services,
                                  directory=base.directory)
        return self.made

    def close(self):
        for gate in getattr(self, 'gates', ()):
            gate.set()
        main = self.app.main_window()
        tabs = main.tabs() if main else []
        for tab in tabs:
            tab.draft.close(discard=True)
            tab.chat_input.cancel_fetches()
            if not tab.closing and not tab._shutting_down and hasattr(tab, 'close_session'):
                tab.stop()
        engine = self.runtime.engine
        pump_until(lambda: engine.idle or all(task['status']['state'] in rec.TERMINAL + rec.WAITING
                                               for task in engine.list_tasks({'pageSize': 100})['tasks']),
                   timeout=WAIT)
        pump_until(lambda: self.context.services.idle and all(getattr(t, 'request', None) is None for t in tabs),
                   timeout=WAIT)
        pump_until(lambda: store_reads.settled(self.storage) and not self.storage.pending_callbacks, timeout=WAIT)
        if main is not None:
            main.link.close()
        self.runtime.stop()
        for window in self.app.get_windows():
            window.destroy()
        self.stack.close()
        self.temp.cleanup()

    # The scripted model.

    def answer(self, host=None, **kwargs):
        self.calls.append({'model': kwargs.get('model'), 'messages': [(message['role'], message['content'])
                                                                      for message in kwargs.get('messages') or []],
                           'cancellable': kwargs.get('cancellable')})
        if self.script:
            return self.script.pop(0)(kwargs)
        return iter([piece(f'answer {len(self.calls)}'), done()])

    def held(self, first='# Partly', rest=' and wholly'):
        """A host that says `first`, waits for its gate (or a stop), then says `rest`; the gate."""
        gate = threading.Event()
        self.gates = [*getattr(self, 'gates', []), gate]

        def chat(kwargs):
            yield piece(first)
            while not gate.wait(0.02):
                if kwargs['cancellable'].is_cancelled():
                    raise RequestCancelled()
            yield piece(rest)
            yield done()
        self.script.append(chat)
        return gate

    # Helpers.

    def set_default_model(self, model='test'):
        self.runtime.engine.set_setting({'key': 'default_model', 'value': model})

    def opened(self):
        """Quick ask, opened by its action and ready to ask."""
        self.app.activate_action('quick-ask', None)
        quick = self.app.quick
        self.assertIsInstance(quick, QuickAskWindow)
        pump_until(lambda: quick.context is not None and quick.picker is not None and not quick._attaching, timeout=WAIT)
        return quick

    def ask(self, quick, question):
        before = len(quick.exchanges)
        quick.entry.set_text(question)
        quick.entry.emit('activate')  # Enter
        pump_until(lambda: len(quick.exchanges) == before + 1 and quick.sending is None, timeout=WAIT)
        return quick.exchanges[-1]

    def answered(self, quick, question):
        exchange = self.ask(quick, question)
        pump_until(lambda: exchange.state == rd.FINISHED_STATE and exchange.follower is None, timeout=WAIT)
        return exchange

    def escape(self, quick):
        """Escape pressed: the window's own shortcut."""
        for controller in list(quick.observe_controllers()):
            if isinstance(controller, Gtk.ShortcutController):
                for shortcut in list(controller):
                    if shortcut.get_trigger().to_string() == 'Escape':
                        shortcut.get_action().activate(Gtk.ShortcutActionFlags(0), quick, None)
                        return
        self.fail('No Escape shortcut')

    def gone(self, quick):
        pump_until(lambda: self.app.quick is None and quick not in self.app.get_windows(), timeout=WAIT)

    def quick_sessions(self):
        with self.storage.db._get_conn() as conn:
            return [row[0] for row in conn.execute("SELECT id FROM sessions WHERE origin='quick'")]

    def listed(self):
        return [session['contextId'] for session in self.runtime.engine.list_sessions({})['sessions']]

    def tasks(self, session):
        return self.runtime.engine.list_tasks({'contextId': session, 'pageSize': 100})['tasks']

    def main_window(self):
        window = TureenWindow(application=self.app, context=self.open_context())
        window.present()
        pump_until(lambda: self.context.services.idle, timeout=WAIT)
        return window

    def plan(self, default=False):
        self.keys = MemoryKeys()
        self.storage.credentials = self.context.providers.credentials = self.keys
        self.sessions = self.context.chatgpt
        self.sessions._keys = self.keys
        self.transport = self.context.providers.transport = Script(self)
        # Every reply over HTTP, which `Script` answers; the WebSockets are `test_chatgpt_lines`'.
        self.enterContext(patch.object(plans.Access, '_seat', return_value=None))
        self.sent = self.stack.enter_context(patch.object(self.transport, 'response', wraps=self.transport.response))
        self.stack.enter_context(patch.object(oauth, 'fetch', side_effect=AssertionError('unscripted OAuth')))
        self.stack.enter_context(patch.object(oauth, 'revoke', return_value=True))
        self.storage.db.hosts.add_host(HOST, 'Work', URL, False, 'chatgpt')
        records = Records(Path(self.temp.name), self.keys, HOST)
        tokens = oauth.Tokens('test-id', SECRET, 'refresh-test', (oauth.PLAN,), time.time(), 3600, None)
        records.save(records.slot, Registration(subject='subject', client_id='test-client', tokens=tokens))
        records.mark('signedIn')
        if default:
            self.storage.set_default_host(HOST)
            self.set_default_model(SLUG)
        else:
            self.choose(HOST)
        self.context.directory.load()
        self.read_key = self.stack.enter_context(patch.object(self.keys, 'chatgpt_record', wraps=self.keys.chatgpt_record))

    def choose(self, host, model=SLUG):
        self.runtime.engine.set_setting(dict(key=QUICK_ASK_MODEL, value=dict(hostId=host, model=model)))

    def dialog(self, quick):
        pump_until(lambda: isinstance(quick.get_visible_dialog(), Adw.AlertDialog)
                   and quick.get_visible_dialog().get_mapped(), timeout=WAIT)
        return quick.get_visible_dialog()

    def confirm(self, quick, answer='allow'):
        dialog = self.dialog(quick)
        self.assertTrue(dialog.has_response(answer))
        if answer == 'allow':
            self.assertIn(self.sessions.snapshot(HOST).label, dialog.get_body())
            self.assertIsInstance(dialog.get_extra_child().get_first_child(), Gtk.LinkButton)
        # One answer, as a press of the button gives. A response emitted by hand and then a close gave two, the close's
        # 'cancel' after it on another worker, and now and then that one reached the engine first (CI, 2026-12-28).
        dialog.set_close_response(answer)
        dialog.force_close()
        pump_until(lambda: quick.get_visible_dialog() is not dialog, timeout=WAIT)


class QuickAskTests(QuickCase):
    def test_plan_reconnect_and_sign_out_between_turns(self):
        from src.engine.client import EngineClient
        from src.engine.connection import Connection, hello
        self.plan()
        path = self.runtime.engine.client.connection.path

        def client():
            return EngineClient(Connection.open(path, hello('test', '0', 'window')))

        context = WindowContext(client(), connect=client)
        self.addCleanup(context.close)
        self.stack.enter_context(patch.object(self.app, 'open_context', return_value=context))
        quick = self.opened()
        self.transport.replies = [[DELTA, FINISH], [DELTA, FINISH]]
        exchange = self.ask(quick, 'Before loss')
        self.confirm(quick)
        pump_until(lambda: exchange.state == rd.FINISHED_STATE and not exchange.follower, timeout=WAIT)
        session = quick.session
        context.engine.connection._sock.shutdown(socket.SHUT_RDWR)
        pump_until(lambda: quick.lost and context.lost, timeout=WAIT)
        quick.entry.set_text('After loss')
        quick.send()
        pump_until(lambda: not quick.lost and not quick.sending and 'changed' in quick.status_label.get_text(),
                   timeout=WAIT)
        self.assertEqual(quick.entry.get_text(), 'After loss')
        self.assertEqual(len(self.transport.posts), 1)
        second = self.ask(quick, 'After loss')
        self.confirm(quick)
        pump_until(lambda: second.state == rd.FINISHED_STATE, timeout=WAIT)
        self.assertEqual(quick.session, session)
        self.assertIn('Before loss', str(self.transport.posts[1]['input']))
        self.runtime.engine.sign_out_host(dict(id=HOST, generation=0))
        pump_until(lambda: 'Manage Hosts' in quick.plan_use.using.words.get_text(), timeout=WAIT)
        quick.entry.set_text('Keep this')
        quick.send()
        pump_until(lambda: not quick.sending and 'Manage Hosts' in quick.status_label.get_text(), timeout=WAIT)
        self.assertEqual(quick.entry.get_text(), 'Keep this')
        self.assertEqual(len(self.transport.posts), 2)
        self.assertEqual(len(self.tasks(session)), 2)
        quick.close()
        self.gone(quick)
        self.assertEqual(self.quick_sessions(), [])

    def test_plan_default_questions_and_continue(self):
        self.plan(default=True)
        quick = self.opened()
        bar = quick.plan_use.using
        pump_until(lambda: bar.get_mapped() and quick.picker.selection() is None, timeout=WAIT)
        self.assertIn(self.sessions.snapshot(HOST).label, bar.words.get_text())
        self.assertIn(SLUG, bar.words.get_text())
        self.assertIn('Work', bar.words.get_text())
        self.sent.assert_not_called()
        self.read_key.assert_not_called()
        self.transport.replies = [[DELTA, FINISH], [DELTA, FINISH]]
        for index, question in enumerate(('First plan turn', 'Next turn')):
            exchange = self.ask(quick, question)
            self.dialog(quick)
            self.assertEqual(len(self.transport.posts), index)
            self.assertFalse(quick.continue_button.get_sensitive())
            self.confirm(quick)
            pump_until(lambda: exchange.state == rd.FINISHED_STATE and exchange.answer._text == 'hello'
                       and bar.get_mapped() and 'Using ChatGPT plan' in bar.words.get_text(), timeout=WAIT)
            post = self.transport.posts[index]
            self.assertNotIn('tools', post)
            self.assertNotIn('include', post)
            self.assertIn('First plan turn', str(post['input']))
            self.assertNotIn(self.sessions.snapshot(HOST).label, str(post))
        self.assertIn('hello', str(post['input']))
        session = quick.session
        quick.continue_in_tureen()
        quick.continue_in_tureen()
        self.gone(quick)
        pump_until(lambda: self.app.main_window() and session in self.app.main_window().chat_rows, timeout=WAIT)
        self.assertEqual(self.listed(), [session])
        self.assertEqual(len(self.tasks(session)), 2)
        self.assertEqual(len(self.transport.posts), 2)

    def test_plan_with_asking_off_goes_through_with_its_line_and_no_question(self):
        self.plan()
        self.assertTrue(self.sessions.state(HOST).plan)
        self.runtime.engine.client.set_plan_use(dict(id=HOST, generation=0, ask=False))
        quick = self.opened()
        bar = quick.plan_use.using
        self.transport.replies = [[DELTA, FINISH], [DELTA, FINISH]]
        for question in ('First plan turn', 'Next turn'):
            exchange = self.ask(quick, question)
            pump_until(lambda: exchange.state == rd.FINISHED_STATE and exchange.answer._text == 'hello'
                       and bar.get_mapped() and 'Using ChatGPT plan' in bar.words.get_text(), timeout=WAIT)
            self.assertIsNone(quick.get_visible_dialog())
        self.assertEqual(len(self.transport.posts), 2)
        quick.close()
        self.gone(quick)

    def test_plan_picker_preferences_and_limit_retry(self):
        self.plan()
        quick = self.opened()
        bar = quick.plan_use.using
        quick.open_preferences()
        dialog = quick.preferences
        pump_until(lambda: dialog.loaded, timeout=WAIT)
        row, = [row for row in dialog.column_rows if getattr(row, 'setting', '') == QUICK_ASK_MODEL]
        pump_until(lambda: row.picker.selection() == (HOST, SLUG) and row.picker.list_plan.get_visible(), timeout=WAIT)
        self.read_key.assert_not_called()
        self.sent.assert_not_called()
        dialog.force_close()
        pump_until(lambda: quick.preferences is None and quick.picker.list_plan.get_mapped(), timeout=WAIT)
        quick.picker.list_plan.emit('clicked')
        self.sent.assert_not_called()
        self.confirm(quick)
        pump_until(lambda: strings(quick.picker.models) == ['Choose a Model', 'Visible', 'Other'], timeout=WAIT)
        self.transport.replies = [[DELTA, dict(type='error', code=LIMIT, message=SECRET)], [DELTA, FINISH]]
        exchange = self.ask(quick, 'Limit')
        self.confirm(quick)
        pump_until(lambda: exchange.state == rd.FAILED and exchange.answer._text == 'hello'
                   and exchange.retry.get_visible() and bar.link.has_css_class('suggested-action'), timeout=WAIT)
        exchange.retry.emit('clicked')
        pump_until(lambda: quick.sending is None and 'Manage usage' in quick.status_label.get_text(), timeout=WAIT)
        self.assertEqual(exchange.answer._text, 'hello')
        self.assertEqual(len(self.transport.posts), 1)
        bar.button.emit('clicked')
        self.assertFalse(self.dialog(quick).get_response_enabled('reviewed'))
        self.confirm(quick, 'cancel')
        self.runtime.engine.review_host_usage(dict(id=HOST, generation=0))
        pump_until(lambda: not bar.host['plan_state']['limited'], timeout=WAIT)
        self.assertEqual(len(self.transport.posts), 1)
        exchange.retry.emit('clicked')
        self.confirm(quick)
        pump_until(lambda: exchange.state == rd.FINISHED_STATE, timeout=WAIT)
        self.assertEqual(len(self.transport.posts), 2)
        quick.close()
        self.gone(quick)

    def test_plan_change_while_pending_then_sign_out(self):
        self.plan(default=True)
        self.main_window()
        quick = self.opened()
        exchange = self.ask(quick, 'Keep my question')
        self.dialog(quick)
        self.storage.set_default_host(self.host['id'])
        self.context.directory.load()
        pump_until(lambda: not quick.plan_use.dialogs and exchange.retry.get_visible(), timeout=WAIT)
        self.assertEqual(exchange.prompt, 'Keep my question')
        self.sent.assert_not_called()
        self.choose(HOST)
        pump_until(lambda: quick.picker.selection() == (HOST, SLUG), timeout=WAIT)
        self.runtime.engine.sign_out_host(dict(id=HOST, generation=0))
        pump_until(lambda: 'Manage Hosts' in quick.plan_use.using.words.get_text(), timeout=WAIT)
        exchange.retry.emit('clicked')
        self.assertIn('changed', quick.status_label.get_text())
        exchange.retry.emit('clicked')
        pump_until(lambda: quick.sending is None and 'Manage Hosts' in quick.status_label.get_text(), timeout=WAIT)
        self.assertEqual(self.calls, [])
        self.sent.assert_not_called()
        quick.close()
        self.gone(quick)

    def test_plan_stop_then_close_on_shared_connection(self):
        self.plan()
        window = self.main_window()
        quick = self.opened()
        self.transport.replies = [[DELTA, FINISH], [DELTA, FINISH]]
        lines, cancels = self.transport.stream_lines, []

        def held(url, data, timeout, cancel, **kw):
            cancels.append(cancel)
            stream = lines(url, data, timeout, cancel, **kw)
            yield next(stream)
            until = time.monotonic() + WAIT
            while time.monotonic() < until and not cancel.is_cancelled():
                time.sleep(.01)
            stream.close()
            raise RequestCancelled()

        self.stack.enter_context(patch.object(self.transport, 'stream_lines', held))
        exchange = self.ask(quick, 'Stop')
        self.confirm(quick)
        pump_until(lambda: exchange.answer._text == 'hello', timeout=WAIT)
        quick.stop()
        pump_until(lambda: exchange.state == rd.CANCELLED and cancels[0].is_cancelled(), timeout=WAIT)
        self.assertEqual(exchange.answer._text, 'hello')
        next_turn = self.ask(quick, 'Close')
        self.confirm(quick)
        pump_until(lambda: next_turn.answer._text == 'hello', timeout=WAIT)
        quick.close()
        self.gone(quick)
        self.assertTrue(cancels[1].is_cancelled())
        self.assertEqual(self.quick_sessions(), [])
        self.assertEqual(self.listed(), [])
        self.assertIs(self.app.main_window(), window)

    def test_plan_early_notice_and_close_before_decision(self):
        self.plan()
        self.main_window()
        quick = self.opened()
        gate = threading.Event()
        self.gates = [gate]
        send = self.runtime.engine.send

        def held(params):
            task = send(params)
            gate.wait(WAIT)
            return task

        self.stack.enter_context(patch.object(self.runtime.engine, 'send', side_effect=held))
        quick.entry.set_text('Early')
        quick.send()
        pump_until(lambda: quick.sending is not None and self.context.directory.plan_questions, timeout=WAIT)
        gate.set()
        self.dialog(quick)
        quick.close()
        self.gone(quick)
        self.assertFalse(quick.plan_use.dialogs)
        self.assertEqual(self.quick_sessions(), [])
        self.read_key.assert_not_called()
        self.sent.assert_not_called()

    def test_plan_to_key_and_back_needs_fresh_action(self):
        from src.providers.openai_platform import OpenAIProvider
        self.plan()
        api = self.runtime.engine.add_host(dict(name='API', provider='openai_official', url=URL, apiKey='fake-key'))
        self.choose(api['id'], 'gpt-4o')
        listed = self.stack.enter_context(patch.object(OpenAIProvider, 'list_models', return_value=[dict(name='gpt-4o')]))
        self.stack.enter_context(patch.object(OpenAIProvider, 'show_model', return_value={'capabilities': ['completion']}))
        api_chat = self.stack.enter_context(patch.object(OpenAIProvider, 'chat', return_value=iter([piece('API'), done()])))
        quick = self.opened()
        pump_until(lambda: quick.target.get_mapped() and 'API' in quick.target.get_text(), timeout=WAIT)
        listed.assert_not_called()
        quick.entry.set_text('Hold this')
        self.choose(HOST)
        pump_until(lambda: quick.plan_use.using.get_mapped(), timeout=WAIT)
        quick.send()
        self.assertEqual(quick.entry.get_text(), 'Hold this')
        self.assertIn('changed', quick.status_label.get_text())
        self.choose(api['id'], 'gpt-4o')
        pump_until(lambda: quick.target.get_mapped(), timeout=WAIT)
        quick.send()
        self.assertEqual(quick.entry.get_text(), 'Hold this')
        api_chat.assert_not_called()
        self.sent.assert_not_called()
        self.assertEqual(self.answered(quick, 'Hold this').answer._text, 'API')
        api_chat.assert_called_once()
        self.sent.assert_not_called()
        quick.close()
        self.gone(quick)

    # Opening.

    def test_the_action_opens_quick_ask_alone_and_presents_the_same_one_again(self):
        self.set_default_model()
        with patch.object(self.app, 'hold', wraps=self.app.hold) as hold:
            quick = self.opened()
            hold.assert_called_once()
        self.assertIsNone(self.app.main_window())
        self.assertEqual(self.app.get_windows(), [quick])
        self.assertFalse(quick.status.get_visible())
        with patch.object(quick, 'present', wraps=quick.present) as present:
            self.app.activate_action('quick-ask', None)
            present.assert_called_once()
        self.assertIs(self.app.quick, quick)
        self.assertEqual(self.app.get_windows(), [quick])
        self.assertIsNone(self.app.main_window())
        # Opening sends nothing.
        self.assertEqual(self.calls, [])
        self.assertEqual(self.runtime.engine.list_tasks({'pageSize': 100})['tasks'], [])

    # Asking.

    def test_an_answer_streams_as_markdown_and_stop_stops_it(self):
        self.set_default_model()
        quick = self.opened()
        gate = self.held('# Partly', ' and **wholly**')
        exchange = self.ask(quick, 'How does it stream?')
        pump_until(lambda: exchange.answer._text == '# Partly' and quick.stop_button.get_visible(), timeout=WAIT)
        self.assertTrue(exchange.answer.get_first_child() is not None)
        self.assertIn('Partly', shown(quick))
        self.assertEqual(quick.entry.get_text(), '')
        gate.set()
        pump_until(lambda: exchange.state == rd.FINISHED_STATE and not quick.stop_button.get_visible(), timeout=WAIT)
        self.assertEqual(exchange.answer._text, '# Partly and **wholly**')
        self.assertIn('Partly and wholly', shown(quick))  # drawn as Markdown: no marks left
        self.assertNotIn('**', shown(quick))
        self.assertEqual(self.calls[0]['model'], 'test')
        # A second question, stopped while it answers.
        self.held('Half', ' never')
        second = self.ask(quick, 'And stopped?')
        pump_until(lambda: second.answer._text == 'Half' and quick.stop_button.get_sensitive(), timeout=WAIT)
        quick.stop_button.emit('clicked')
        pump_until(lambda: second.state == rd.CANCELLED and not quick.stop_button.get_visible(), timeout=WAIT)
        self.assertTrue(self.calls[1]['cancellable'].is_cancelled())
        self.assertEqual(second.note.get_text(), 'Stopped')
        self.assertFalse(second.retry.get_visible())
        self.assertEqual([task['status']['state'] for task in self.tasks(quick.session)],
                         [rec.CANCELED, rec.COMPLETED])

    def test_a_follow_up_has_the_first_exchange_as_its_context_in_the_same_session(self):
        self.set_default_model()
        quick = self.opened()
        first = self.answered(quick, 'Why is the sky blue?')
        session = quick.session
        second = self.answered(quick, 'And at sunset?')
        self.assertEqual(quick.session, session)
        self.assertEqual(self.calls[1]['messages'], [('user', 'Why is the sky blue?'), ('assistant', 'answer 1'),
                                                     ('user', 'And at sunset?')])
        tasks = self.tasks(session)
        self.assertEqual({task['id'] for task in tasks}, {first.task_id, second.task_id})
        self.assertEqual({task['contextId'] for task in tasks}, {session})
        self.assertEqual(self.runtime.engine.get_session({'contextId': session})['origin'], 'quick')
        self.assertNotIn(session, self.listed())
        # Both exchanges are still shown, the first above the second.
        self.assertEqual([exchange.prompt for exchange in quick.exchanges], ['Why is the sky blue?', 'And at sunset?'])
        self.assertEqual([exchange.box.get_parent() for exchange in quick.exchanges], [quick.answers] * 2)

    # Closing.

    def test_escape_leaves_no_session_and_lets_the_application_go(self):
        self.set_default_model()
        with patch.object(self.app, 'release', wraps=self.app.release) as release:
            quick = self.opened()
            self.answered(quick, 'Gone soon?')
            session = quick.session
            self.assertEqual(self.quick_sessions(), [session])
            self.escape(quick)
            self.gone(quick)
            release.assert_called_once()
        self.assertEqual(self.quick_sessions(), [])
        self.assertIsNone(self.runtime.engine.get_session({'contextId': session}))
        self.assertEqual(self.tasks(session), [])
        self.assertNotIn(session, self.listed())
        self.assertEqual(self.closed, [True])  # its context, let go of with no main window to keep it
        self.assertEqual(self.app.get_windows(), [])
        self.assertIsNone(self.app.main_window())

    def test_closing_while_it_answers_stops_the_run_and_deletes_the_session(self):
        self.set_default_model()
        quick = self.opened()
        self.held('Still going', ' on')
        exchange = self.ask(quick, 'Long answer?')
        pump_until(lambda: exchange.answer._text == 'Still going', timeout=WAIT)
        session = quick.session
        quick.close()  # the window manager's close
        # The window stays until its delete has been made.
        self.assertIn(quick, self.app.get_windows())
        self.assertFalse(quick.content_box.get_sensitive())
        self.gone(quick)
        self.assertTrue(self.calls[0]['cancellable'].is_cancelled())
        self.assertIsNone(self.runtime.engine.get_session({'contextId': session}))
        self.assertEqual(self.quick_sessions(), [])
        self.assertEqual(self.closed, [True])

    def test_escape_while_it_answers_stops_and_closes(self):
        self.set_default_model()
        quick = self.opened()
        self.held('Going', ' on')
        exchange = self.ask(quick, 'Escape now?')
        pump_until(lambda: exchange.answer._text == 'Going', timeout=WAIT)
        self.escape(quick)
        self.gone(quick)
        self.assertTrue(self.calls[0]['cancellable'].is_cancelled())
        self.assertEqual(self.quick_sessions(), [])

    # Continue in Tureen.

    def test_continue_leaves_one_chat_in_the_history_and_the_main_window_showing_it(self):
        self.set_default_model()
        quick = self.opened()
        self.assertFalse(quick.continue_button.get_visible())  # nothing to continue yet
        self.answered(quick, 'Tides at the harbour')
        self.answered(quick, 'And the next one?')
        session = quick.session
        self.assertTrue(quick.continue_button.get_visible() and quick.continue_button.get_sensitive())
        quick.continue_button.emit('clicked')
        self.gone(quick)
        pump_until(lambda: self.app.main_window() is not None, timeout=WAIT)
        window = self.app.main_window()
        pump_until(lambda: any(getattr(tab.strategy, 'chat_id', None) == session for tab in window.tabs())
                   and session in window.chat_rows, timeout=WAIT)
        tab, = [tab for tab in window.tabs() if getattr(tab.strategy, 'chat_id', None) == session]
        section = window.visible_section()
        self.assertIs(section.tab_view.get_selected_page().get_child(), tab)
        self.assertEqual(self.listed(), [session])
        moved = self.runtime.engine.get_session({'contextId': session})
        self.assertEqual((moved['origin'], moved['kind'], moved['title']), ('window', 'chat', 'Tides at the harbour'))
        self.assertEqual(len(self.tasks(session)), 2)
        pump_until(lambda: 'answer 2' in shown(tab) and 'And the next one?' in shown(tab), timeout=WAIT)
        self.assertEqual(self.quick_sessions(), [])
        self.assertEqual(self.closed, [])  # the main window holds the context now
        self.assertIs(window.context, self.made)

    def test_continue_while_it_answers_shows_the_run_going_in_the_tab_and_its_end_once(self):
        self.set_default_model()
        quick = self.opened()
        gate = self.held('Partial', ' answer')
        exchange = self.ask(quick, 'Continue mid-answer?')
        pump_until(lambda: exchange.answer._text == 'Partial' and quick.continue_button.get_sensitive(), timeout=WAIT)
        session, task_id = quick.session, exchange.task_id
        quick.continue_button.emit('clicked')
        self.gone(quick)
        pump_until(lambda: self.app.main_window() is not None, timeout=WAIT)
        window = self.app.main_window()
        pump_until(lambda: any(getattr(tab.strategy, 'chat_id', None) == session for tab in window.tabs()),
                   timeout=WAIT)
        tab, = [tab for tab in window.tabs() if getattr(tab.strategy, 'chat_id', None) == session]
        pump_until(lambda: tab.task_id == task_id and tab.state == rd.WORKING and 'Partial' in shown(tab), timeout=WAIT)
        self.assertFalse(self.calls[0]['cancellable'].is_cancelled())
        gate.set()
        pump_until(lambda: tab.state == rd.FINISHED_STATE, timeout=WAIT)
        reader = tab.timeline.session.runs[task_id]
        pump_until(lambda: said(reader) == 'Partial answer' and shown(tab).count('Partial answer') == 1, timeout=WAIT)
        self.assertEqual(self.runtime.engine.get_task({'id': task_id})['status']['state'], rec.COMPLETED)
        self.assertEqual(self.listed(), [session])

    # The model.

    def test_with_no_model_the_words_and_the_button_open_preferences(self):
        quick = self.opened()
        pump_until(lambda: quick.status.get_visible() and quick.status_button.get_visible(), timeout=WAIT)
        self.assertIn('“Quick ask model” or “Default model”', quick.status_label.get_text())
        self.assertIn('Preferences', quick.status_label.get_text())
        self.assertEqual(quick.status_button.get_label(), 'Open Preferences')
        # A question is not sent: it stays in the entry.
        quick.entry.set_text('Anyone there?')
        quick.entry.emit('activate')
        pump_until(lambda: quick.sending is None and self.context.services.idle, timeout=WAIT)
        self.assertEqual(self.calls, [])
        self.assertEqual(quick.exchanges, [])
        self.assertEqual(quick.entry.get_text(), 'Anyone there?')
        self.assertTrue(quick.status.get_visible())
        quick.status_button.emit('clicked')
        dialog = quick.get_visible_dialog()
        self.assertIsInstance(dialog, PreferencesDialog)
        self.assertEqual(dialog.get_visible_page_name(), 'general')
        pump_until(lambda: dialog.loaded, timeout=WAIT)
        rows = [row for row in dialog.column_rows if getattr(row, 'setting', None) in ('default_model', QUICK_ASK_MODEL)]
        self.assertEqual([row.row.get_title() for row in rows], ['Default model', 'Quick ask model'])
        dialog.force_close()

    def test_with_only_the_default_model_it_is_asked(self):
        self.set_default_model('other')
        quick = self.opened()
        self.answered(quick, 'Which model?')
        self.assertEqual(self.calls[0]['model'], 'other')
        self.assertEqual(self.runtime.engine.get_run({'taskId': quick.exchanges[0].task_id})['request']['target'],
                         {'hostId': self.host['id'], 'model': 'other', 'hostName': self.host['name'],
                          'hostUrl': self.host['hostname']})
        pump_until(lambda: strings(quick.picker.hosts)[0] == 'Default model (other)', timeout=WAIT)

    def test_the_picker_lists_only_the_allowed_models_and_writes_the_setting_the_next_question_uses(self):
        self.set_default_model('test')
        other = self.storage.add_host('Other', 'http://other:11434', False)
        self.runtime.engine.set_allowed_models({'profile': 'tab', 'models': [{'hostId': self.host['id'],
                                                                                'model': 'other'}]})
        quick = self.opened()
        picker = quick.picker
        pump_until(lambda: picker.allowed == [(self.host['id'], 'other')], timeout=WAIT)
        self.assertEqual(strings(picker.hosts), ['Default model (test)', self.host['name']])
        self.assertNotIn(other['name'], strings(picker.hosts))
        picker.hosts.set_selected(1)
        pump_until(lambda: strings(picker.models) == ['Choose a Model', 'other'], timeout=WAIT)
        picker.models.set_selected(1)
        pump_until(lambda: self.runtime.engine.get_settings({'keys': [QUICK_ASK_MODEL]})['values'][QUICK_ASK_MODEL]
                   ['value'] == {'hostId': self.host['id'], 'model': 'other'}, timeout=WAIT)
        self.answered(quick, 'Asked of the one chosen?')
        self.assertEqual(self.calls[-1]['model'], 'other')
        # The default again: the setting is cleared.
        picker.hosts.set_selected(0)
        pump_until(lambda: self.runtime.engine.get_settings({'keys': [QUICK_ASK_MODEL]})['values'][QUICK_ASK_MODEL]
                   ['value'] is None, timeout=WAIT)

    # A failure.

    def test_a_failing_host_is_said_with_retry_which_asks_again(self):
        self.set_default_model()
        quick = self.opened()

        def failing(kwargs):
            raise ProviderError('The host did not answer.')
        self.script.append(failing)
        exchange = self.ask(quick, 'Will it fail?')
        pump_until(lambda: exchange.state == rd.FAILED and exchange.retry.get_visible(), timeout=WAIT)
        self.assertIn('The host did not answer.', exchange.note.get_text())
        self.assertTrue(exchange.note.has_css_class('error'))
        exchange.retry.emit('clicked')
        pump_until(lambda: exchange.state == rd.FINISHED_STATE and exchange.answer._text == 'answer 2', timeout=WAIT)
        self.assertFalse(exchange.note.get_visible())
        self.assertFalse(exchange.retry.get_visible())
        self.assertEqual(len(self.calls), 2)
        # Asked again in place of the failed turn: the model is asked the question once.
        self.assertEqual(self.calls[1]['messages'], [('user', 'Will it fail?')])
        self.assertEqual(len(quick.exchanges), 1)
        self.assertEqual(len(self.tasks(quick.session)), 2)

    def test_a_reply_cut_off_as_it_reasoned_is_said_in_words_with_retry(self):
        # WP-241: quick ask follows the chat: failed at once, in words, and Retry asks again.
        self.set_default_model()
        quick = self.opened()
        self.script.append(lambda kwargs: iter([piece(thinking=REPLAYED),
                                                dict(done(eval_count=4096), done_reason='length')]))
        exchange = self.ask(quick, 'Make it executable.')
        pump_until(lambda: exchange.state == rd.FAILED and exchange.retry.get_visible(), timeout=WAIT)
        self.assertIn(chat_run.cut_reasoning_words(None, True), exchange.note.get_text())
        self.assertEqual(len(self.calls), 1)
        exchange.retry.emit('clicked')
        pump_until(lambda: exchange.state == rd.FINISHED_STATE and exchange.answer._text == 'answer 2', timeout=WAIT)
        self.assertEqual(len(self.calls), 2)

    def test_the_waiting_state_is_drawn_as_a_failure_in_words_with_no_retry(self):
        # The mapping alone: a plain chat with no tools never waits, so the state read is set by hand.
        self.set_default_model()
        quick = self.opened()
        exchange = self.answered(quick, 'Waiting?')
        with exchange._lock:
            exchange.read = ('answer 1', rd.WAITING, None, False)
        quick._draw(exchange, True, exchange.reader)
        self.assertIn('cannot take. Continue in Tureen to answer it.', exchange.note.get_text())
        self.assertTrue(exchange.note.has_css_class('error'))
        self.assertFalse(exchange.retry.get_visible())
        # Drawn for a reader no longer the exchange's (asked again since): nothing changes.
        with exchange._lock:
            exchange.read = ('', rd.FAILED, 'stale', False)
        quick._draw(exchange, True, object())
        self.assertIn('cannot take', exchange.note.get_text())

    # Accessibility.

    def test_the_prompt_the_answer_each_button_and_the_picker_have_accessible_names(self):
        if not hasattr(Gtk, 'test_accessible_has_property'):
            self.skipTest('SKIPPED LOUDLY: this GTK has no Gtk.test_accessible_has_property; accessible names untested')
        # No model yet: the status's button, reached through the settings.
        quick = self.opened()
        pump_until(lambda: quick.status_button.get_visible(), timeout=WAIT)
        self.set_default_model()
        pump_until(lambda: not quick.status.get_visible(), timeout=WAIT)
        exchange = self.answered(quick, 'Named?')
        for widget in (quick.entry, exchange.answer, quick.picker.hosts, quick.picker.models):
            with self.subTest(widget=type(widget).__name__):
                self.assertTrue(Gtk.test_accessible_has_property(widget, Gtk.AccessibleProperty.LABEL))
        # A button is named by its label.
        for button, label in ((quick.stop_button, 'Stop'), (quick.continue_button, 'Continue in Tureen'),
                              (exchange.retry, 'Retry'), (quick.status_button, 'Open Preferences')):
            with self.subTest(button=label):
                self.assertEqual(button.get_label(), label)
                self.assertEqual(button.get_accessible_role(), Gtk.AccessibleRole.BUTTON)

    # An attach that fails, and a refused choice.

    def test_an_attach_that_fails_is_said_with_retry_which_attaches(self):
        from src.engine.attach import DaemonFailed
        self.set_default_model()
        self.attach_errors.append(DaemonFailed(1))
        self.assertIsNone(self.app.data)  # as it ships: the folder is found, not given
        self.app.activate_action('quick-ask', None)
        quick = self.app.quick
        pump_until(lambda: not quick._attaching and quick.status_button.get_visible(), timeout=WAIT)
        self.assertIsNone(quick.context)
        self.assertIn('Could Not Start Tureen', quick.status_label.get_text())
        self.assertNotIn('None', quick.status_label.get_text())
        self.assertEqual(quick.status_button.get_label(), 'Retry')
        quick.status_button.emit('clicked')
        pump_until(lambda: quick.context is not None and quick.picker is not None and not quick._attaching,
                   timeout=WAIT)
        self.assertFalse(quick.status.get_visible())
        self.answered(quick, 'Attached now?')

    def test_a_refused_choice_is_said_and_the_picker_shows_what_is_stored(self):
        self.set_default_model()
        self.runtime.engine.set_allowed_models({'profile': 'tab', 'models': [{'hostId': self.host['id'],
                                                                                'model': 'other'}]})
        quick = self.opened()
        picker = quick.picker
        pump_until(lambda: picker.allowed == [(self.host['id'], 'other')], timeout=WAIT)
        refused = self.stack.enter_context(patch.object(self.runtime.engine, 'set_setting',
                                                        side_effect=ValueError('Not this one.')))
        picker.hosts.set_selected(1)
        pump_until(lambda: strings(picker.models) == ['Choose a Model', 'other'], timeout=WAIT)
        picker.models.set_selected(1)
        pump_until(lambda: refused.called and quick.status_label.get_text() == 'Not this one.'
                   and picker.selection() is None, timeout=WAIT)
        self.assertTrue(quick.status.get_visible())
        self.assertIsNone(self.runtime.engine.get_settings({'keys': [QUICK_ASK_MODEL]})['values'][QUICK_ASK_MODEL]
                          ['value'])
        # Its idle source ends whether the window is there or gone.
        self.assertIs(quick._refused('Again.'), False)
        quick._done = True
        self.assertIs(quick._refused('Gone.'), False)
        quick._done = False

    # A send in flight.

    def held_send(self, after=None):
        """The engine's send held until the gate opens, then made; then `after(task)` if given (to fail it on the
        client after the engine took it). The gate."""
        gate, send = threading.Event(), self.runtime.engine.send
        self.gates = [*getattr(self, 'gates', []), gate]

        def held(params, *args, **kwargs):
            gate.wait(WAIT)
            task = send(params, *args, **kwargs)
            if after is not None:
                after(task)
            return task
        self.stack.enter_context(patch.object(self.runtime.engine, 'send', side_effect=held))
        return gate

    def test_escape_while_a_question_is_sent_stops_it_once_the_engine_has_it_and_leaves_no_session(self):
        self.set_default_model()
        quick = self.opened()
        gate = self.held_send()
        self.held('Never', ' seen')
        quick.entry.set_text('Sent as I leave')
        quick.entry.emit('activate')
        pump_until(lambda: quick.sending is not None, timeout=WAIT)
        self.assertIsNone(quick.session)
        self.assertEqual(len(quick._made), 1)  # remembered before the engine answered
        self.escape(quick)
        # The window waits for the send.
        pump_until(lambda: quick.closing, timeout=WAIT)
        self.assertIn(quick, self.app.get_windows())
        gate.set()
        self.gone(quick)
        self.assertEqual(self.quick_sessions(), [])
        self.assertIsNone(self.runtime.engine.get_session({'contextId': quick._made[0]}))
        self.assertTrue(all(call['cancellable'].is_cancelled() for call in self.calls))

    def test_stop_while_a_question_is_sent_stops_the_run_once_the_engine_has_it(self):
        self.set_default_model()
        quick = self.opened()
        gate = self.held_send()
        self.held('Never', ' seen')
        quick.entry.set_text('Stopped before it went')
        quick.entry.emit('activate')
        pump_until(lambda: quick.sending is not None and quick.stop_button.get_visible(), timeout=WAIT)
        quick.stop_button.emit('clicked')
        self.assertFalse(quick.stop_button.get_sensitive())
        gate.set()
        exchange = quick.exchanges[0]
        pump_until(lambda: exchange.state == rd.CANCELLED and exchange.task_id is not None, timeout=WAIT)
        self.assertEqual(self.runtime.engine.get_task({'id': exchange.task_id})['status']['state'], rec.CANCELED)
        self.assertEqual(exchange.note.get_text(), 'Stopped')
        self.assertFalse(quick.stop_button.get_visible())

    def test_a_send_whose_answer_was_lost_after_the_engine_took_it_is_deleted_on_closing(self):
        self.set_default_model()
        quick = self.opened()

        def lost(task):
            raise ConnectionError('The answer was lost.')
        gate = self.held_send(after=lost)
        gate.set()
        exchange = self.ask(quick, 'Taken, then lost')
        pump_until(lambda: exchange.state == rd.FAILED, timeout=WAIT)
        self.assertIsNone(quick.session)  # never answered: nothing to continue
        self.assertFalse(quick.continue_button.get_visible())
        made, = quick._made
        pump_until(lambda: self.quick_sessions() == [made], timeout=WAIT)
        quick.close()
        self.gone(quick)
        self.assertEqual(self.quick_sessions(), [])

    def test_a_close_that_comes_before_the_send_s_answer_deletes_what_the_send_made(self):
        # The send outlives the close's wait for it: the delete is asked, then the send made; its answer asks again.
        self.set_default_model()
        quick = self.opened()
        gate = self.held_send()
        quick.entry.set_text('Too slow')
        quick.entry.emit('activate')
        pump_until(lambda: quick.sending is not None, timeout=WAIT)
        with patch('src.quick_ask.CLOSE_SECONDS', 0.2):
            quick.close()
            pump_until(lambda: quick._delete_asked, timeout=WAIT)
        self.assertIsNotNone(quick.sending)
        gate.set()
        self.gone(quick)
        pump_until(lambda: self.quick_sessions() == [] and self.context.services.idle, timeout=WAIT)

    # Retry and Continue.

    def test_retry_then_continue_keeps_both_runs_and_the_second_takes_the_firsts_place(self):
        self.set_default_model()
        quick = self.opened()

        def failing(kwargs):
            raise ProviderError('The host did not answer.')
        self.script.append(failing)
        exchange = self.ask(quick, 'Once only?')
        pump_until(lambda: exchange.state == rd.FAILED and exchange.retry.get_visible(), timeout=WAIT)
        first_reader = exchange.reader
        exchange.retry.emit('clicked')
        pump_until(lambda: exchange.state == rd.FINISHED_STATE and exchange.answer._text == 'answer 2', timeout=WAIT)
        self.assertIsNot(exchange.reader, first_reader)
        session = quick.session
        quick.continue_button.emit('clicked')
        self.gone(quick)
        pump_until(lambda: self.app.main_window() is not None, timeout=WAIT)
        window = self.app.main_window()
        pump_until(lambda: any(getattr(tab.strategy, 'chat_id', None) == session for tab in window.tabs()),
                   timeout=WAIT)
        tab, = [tab for tab in window.tabs() if getattr(tab.strategy, 'chat_id', None) == session]
        pump_until(lambda: 'answer 2' in shown(tab), timeout=WAIT)
        runs = self.runtime.engine.read_session({'contextId': session})['runs']
        self.assertEqual(len(runs), 2)
        self.assertEqual([run['id'] for run in runs][1:], [exchange.task_id])
        self.assertEqual(rec.supersedes(self.runtime.engine.get_run({'taskId': exchange.task_id})['request']),
                         chat_run.turn_of(first_reader.tree())[2])
        # The continued chat draws the turn that took the failed one's place alone (WP-225): every row shown is its
        # run's, with one question, and under its reply a line says there is one earlier version. The failed turn's
        # rows are kept, hidden. Read from the rows, not the screen, whose size says how much of a turn is seen.
        failed = runs[0]['id']
        pump_until(lambda: tab.timeline.complete and {row.task_id for row in tab.timeline.shown} == {exchange.task_id},
                   timeout=WAIT)
        self.assertEqual([kind for _row_id, kind in tab.timeline.rows()].count('user'), 1)
        self.assertEqual({row.task_id for row in tab.timeline.store}, {failed, exchange.task_id})
        reply_id = [row_id for row_id, kind in tab.timeline.rows() if kind == 'assistant'][-1]
        pump_until(lambda: tab.timeline.row_widget(reply_id) is not None
                   and getattr(tab.timeline.row_widget(reply_id), 'earlier_button', None) is not None
                   and tab.timeline.row_widget(reply_id).earlier_button.get_visible(), timeout=WAIT)
        self.assertEqual(tab.timeline.row_widget(reply_id).earlier_button.get_label(), '1 earlier version')
        self.assertIn('Once only?', shown(tab))

    def gated_update(self, fail=False):
        gate, update = threading.Event(), self.runtime.engine.update_session
        self.gates = [*getattr(self, 'gates', []), gate]

        def held(params, *args, **kwargs):
            gate.wait(WAIT)
            if fail:
                raise ValueError('Not moved.')
            return update(params, *args, **kwargs)
        self.stack.enter_context(patch.object(self.runtime.engine, 'update_session', side_effect=held))
        return gate

    def test_escape_while_continue_is_asked_still_opens_the_chat_and_deletes_nothing(self):
        self.set_default_model()
        quick = self.opened()
        self.answered(quick, 'Moving on')
        session = quick.session
        gate = self.gated_update()
        quick.continue_button.emit('clicked')
        self.escape(quick)
        pump_until(lambda: quick.closing, timeout=WAIT)
        self.assertFalse(quick._delete_asked)  # waiting for the Continue
        gate.set()
        self.gone(quick)
        pump_until(lambda: self.app.main_window() is not None, timeout=WAIT)
        window = self.app.main_window()
        pump_until(lambda: session in window.chat_rows, timeout=WAIT)
        self.assertEqual(self.listed(), [session])
        self.assertEqual(self.runtime.engine.get_session({'contextId': session})['origin'], 'window')

    def test_escape_while_continue_is_asked_and_refused_deletes_the_session(self):
        self.set_default_model()
        quick = self.opened()
        self.answered(quick, 'Not moving')
        session = quick.session
        gate = self.gated_update(fail=True)
        quick.continue_button.emit('clicked')
        self.escape(quick)
        gate.set()
        self.gone(quick)
        self.assertIsNone(self.runtime.engine.get_session({'contextId': session}))
        self.assertIsNone(self.app.main_window())
        self.assertEqual(self.listed(), [])

    # Quitting.

    def test_quitting_with_quick_ask_alone_deletes_the_session_and_lets_the_application_go(self):
        self.set_default_model()
        with patch.object(self.app, 'release', wraps=self.app.release) as release:
            quick = self.opened()
            self.held('Mid', ' answer')
            exchange = self.ask(quick, 'Quit now?')
            pump_until(lambda: exchange.answer._text == 'Mid', timeout=WAIT)
            session = quick.session
            self.app.activate_action('quit', None)
            self.gone(quick)
            release.assert_called_once()
        self.assertIsNone(self.runtime.engine.get_session({'contextId': session}))
        self.assertTrue(self.calls[0]['cancellable'].is_cancelled())
        self.assertEqual(self.app.get_windows(), [])

    # Beside the main window.

    def test_beside_the_main_window_closing_quick_ask_leaves_it_and_its_tabs(self):
        self.set_default_model()
        window = self.main_window()
        tabs = window.tabs()
        quick = self.opened()
        self.assertIs(quick.context, window.context)
        self.answered(quick, 'Beside?')
        session = quick.session
        self.assertEqual(window.working_runs(), [])
        quick.close()
        self.gone(quick)
        self.assertIs(self.app.main_window(), window)
        self.assertEqual(window.tabs(), tabs)
        self.assertFalse(window._shutting_down)
        self.assertEqual(self.closed, [])  # the main window's context, kept
        self.assertIsNone(self.runtime.engine.get_session({'contextId': session}))
        self.assertNotIn(session, window.chat_rows)

    def test_quitting_the_main_window_closes_quick_ask_and_deletes_its_session_and_asks_nothing_of_it(self):
        self.set_default_model()
        window = self.main_window()
        self.made.runs_outlive = True  # as the daemon's: working runs are asked about as the window quits
        quick = self.opened()
        self.held('Working', ' still')
        exchange = self.ask(quick, 'Quit around me?')
        pump_until(lambda: exchange.answer._text == 'Working', timeout=WAIT)
        session = quick.session
        # The quick ask's run is no run of the window's: not counted, and not asked about.
        self.assertEqual(window.working_runs(), [])
        window.request_shutdown()
        self.assertIsNone(window._runs_question)
        pump_until(lambda: self.app.quick is None and not self.app.get_windows(), timeout=WAIT)
        self.assertTrue(self.calls[0]['cancellable'].is_cancelled())
        self.assertIsNone(self.runtime.engine.get_session({'contextId': session}))
        self.assertEqual(self.closed, [True])  # once, by the main window

    def test_no_notice_is_sent_for_a_quick_run(self):
        self.set_default_model()
        sender = FakeSender()
        notices = notes.Notices(self.runtime.engine.inner, sender, lambda: True).start()
        self.addCleanup(notices.close)
        window = self.main_window()
        self.runtime.engine.set_setting({'key': 'notify.reply_finished', 'value': True})
        shown_notices: list = []
        self.stack.enter_context(patch.object(window_notices, 'FINISHED_SECONDS', 0.0))
        self.stack.enter_context(patch.object(window, 'is_active', return_value=False))
        self.stack.enter_context(patch.object(window.notices, 'show', side_effect=shown_notices.append))
        quick = self.opened()
        gate = self.held('Quiet', ' please')
        exchange = self.ask(quick, 'Tell nobody')
        pump_until(lambda: exchange.answer._text == 'Quiet' and window.notices.reading == 0, timeout=WAIT)
        gate.set()
        pump_until(lambda: exchange.state == rd.FINISHED_STATE, timeout=WAIT)
        pump_until(lambda: window.notices.reading == 0 and self.context.services.idle, timeout=WAIT)
        self.assertEqual(shown_notices, [])
        self.assertEqual(sender.added, [])
        # A window's own chat is told of, by the same window: the check above can fail.
        from src.chat_run import send_params
        from src.records import ModelTarget, RequestSettings
        gate = self.held('Loud', ' please')
        task = self.runtime.engine.send(send_params(RequestSettings(ModelTarget(self.host['id'], None, 'test')),
                                                    'Tell me'))
        # Seen working by the window first: a run it first reads as ended is one it never saw work, and not told of.
        pump_until(lambda: task['id'] in window.notices._working, timeout=WAIT)
        gate.set()
        pump_until(lambda: [notice.session_id for notice in shown_notices] == [task['contextId']], timeout=WAIT)

    # The desktop's key (WP-211).

    def shortcut_double(self):
        """The clients the application makes, each a double."""
        made: list = []

        def make():
            made.append(ShortcutDouble())
            return made[-1]
        self.stack.enter_context(patch.object(self.app, 'make_shortcut', make))
        return made

    def shortcut_stored(self):
        return self.runtime.engine.get_settings({'keys': [QUICK_ASK_SHORTCUT]})['values'][QUICK_ASK_SHORTCUT]['value']

    def test_with_the_key_set_the_start_binds_it_once_and_a_cancelled_bind_turns_it_off(self):
        self.runtime.engine.set_setting({'key': QUICK_ASK_SHORTCUT, 'value': True})
        made = self.shortcut_double()
        quick = self.opened()
        pump_until(lambda: made and made[0].binds, timeout=WAIT)
        # Once a process.
        self.app.context_made(quick.context)
        pump_until(lambda: self.context.services.idle, timeout=WAIT)
        self.assertEqual((len(made), len(made[0].binds)), (1, 1))
        made[0].binds[0]('cancelled', None)
        pump_until(lambda: self.shortcut_stored() is False, timeout=WAIT)

    def test_a_bind_that_failed_leaves_the_key_set(self):
        self.runtime.engine.set_setting({'key': QUICK_ASK_SHORTCUT, 'value': True})
        made = self.shortcut_double()
        self.opened()
        pump_until(lambda: made and made[0].binds, timeout=WAIT)
        with self.assertLogs('src.main', 'WARNING') as said:
            made[0].binds[0]('failed', 'Shortcuts refused')
        self.assertIn('Shortcuts refused', '\n'.join(said.output))
        pump_until(lambda: self.context.services.idle, timeout=WAIT)
        self.assertIs(self.shortcut_stored(), True)

    def test_with_the_key_not_set_no_client_is_made(self):
        made = self.shortcut_double()
        self.opened()
        pump_until(lambda: self.app._shortcut_read and self.context.services.idle, timeout=WAIT)
        self.assertEqual(made, [])
        self.assertIsNone(self.app.shortcut)

    def test_the_desktop_s_key_presents_quick_ask_with_its_token_with_none_open_and_one_open(self):
        # The real client, on a private bus of the test's own with a fake portal that remembers the key.
        bus = notify_service.PrivateBus().start()
        self.addCleanup(bus.stop)
        self.assertNotEqual(bus.address, os.environ.get('DBUS_SESSION_BUS_ADDRESS'))
        fake = notify_service.FakeServices(bus.address, shortcuts=True, remembered=('quick-ask',)).start()
        self.addCleanup(fake.stop)
        self.app.shortcut_address = bus.address
        self.stack.enter_context(patch.object(flatpak, 'APP_ID', self.app.get_application_id()))
        self.stack.enter_context(patch.object(flatpak, 'FLATPAK_INFO', os.path.join(self.temp.name, 'none')))
        self.set_default_model()
        self.runtime.engine.set_setting({'key': QUICK_ASK_SHORTCUT, 'value': True})
        given: list = []
        real = QuickAskWindow.set_startup_id

        def set_startup_id(window, token):
            given.append((token, window.get_mapped()))
            real(window, token)
        self.stack.enter_context(patch.object(QuickAskWindow, 'set_startup_id', set_startup_id))
        # Tureen starts: its main window, built as a start builds it, binds the key again, with no dialog.
        self.app._context_ready(self.open_context())
        pump_until(lambda: self.app.shortcut is not None and self.app.shortcut.trigger == notify_service.TRIGGER,
                   timeout=WAIT)
        self.addCleanup(self.app.shortcut.close)
        self.assertEqual(fake.named('registry', 'Register'), [(self.app.get_application_id(), {})])
        self.assertEqual(fake.named('dialog', 'BindShortcuts'), [])
        session, = fake.sessions
        self.assertIsNone(self.app.quick)
        fake.activate(session, token='gnome-shell//1')
        pump_until(lambda: self.app.quick is not None and self.app.quick.get_mapped(), timeout=WAIT)
        self.assertEqual(given, [('gnome-shell//1', False)])  # given before it was presented
        quick = self.app.quick
        fake.activate(session, token='gnome-shell//2')
        pump_until(lambda: len(given) == 2, timeout=WAIT)
        self.assertEqual(given[1], ('gnome-shell//2', True))
        self.assertIs(self.app.quick, quick)
        # The key only opens it.
        self.assertEqual(self.calls, [])
        self.assertEqual(self.runtime.engine.list_tasks({'pageSize': 100})['tasks'], [])



@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class QuickAskDaemonTests(DaemonCase):
    """Quick ask as it ships, a client of `daemon_child.py --app` started by its own attach (`test_window_daemon`): a
    connection lost under it, a daemon that started again, and a main window opened after a loss."""

    def tearDown(self):
        for app in self.apps:
            quick = app.quick
            if quick is not None:
                quick.close()
                pump_until(lambda: app.quick is None, timeout=DAEMON_WAIT)
        super().tearDown()

    def opened(self):
        app = TureenApplication(VERSION, runtime=self.runtime, data=self.data, command=self.command())
        app.set_application_id('io.github.jackrabbithanna.Tureen.Test' + uuid.uuid4().hex)
        app.set_flags(Gio.ApplicationFlags.NON_UNIQUE)
        app.register(None)
        self.apps.append(app)
        os.makedirs(self.data, 0o700, exist_ok=True)
        Path(self.data, 'open').touch()  # the scripted host answers at once
        app.activate_action('quick-ask', None)
        quick = app.quick
        pump_until(lambda: quick.context is not None and quick.picker is not None, timeout=DAEMON_WAIT)
        quick.context.engine.set_setting({'key': 'default_model', 'value': 'test'})
        pump_until(lambda: not quick.status.get_visible(), timeout=DAEMON_WAIT)
        return app, quick

    @staticmethod
    def answered(quick, question):
        before = len(quick.exchanges)
        quick.entry.set_text(question)
        quick.entry.emit('activate')
        pump_until(lambda: len(quick.exchanges) == before + 1 and quick.sending is None, timeout=DAEMON_WAIT)
        exchange = quick.exchanges[-1]
        pump_until(lambda: exchange.state == rd.FINISHED_STATE and exchange.follower is None, timeout=DAEMON_WAIT)
        return exchange

    @staticmethod
    def pid(quick):
        return quick.context.engine.connection.call('test/state', {}, DAEMON_WAIT)['pid']

    def lost(self, quick):
        pump_until(lambda: quick.lost and 'was lost' in quick.status_label.get_text(), timeout=DAEMON_WAIT)
        self.assertIsNotNone(quick.context.lost)

    def test_a_lost_connection_is_said_and_the_next_question_attaches_again_in_the_same_session(self):
        app, quick = self.opened()
        first = self.answered(quick, 'Before the loss')
        session, pid = quick.session, self.pid(quick)
        quick.context.engine.current.connection._sock.shutdown(socket.SHUT_RDWR)  # the daemon left serving
        self.lost(quick)
        second = self.answered(quick, 'After the loss')
        self.assertEqual(second.answer._text, 'Partial answer')
        self.assertEqual(quick.session, session)
        self.assertIsNone(quick.context.lost)
        self.assertFalse(quick.status.get_visible())
        self.assertEqual(self.pid(quick), pid)
        tasks = quick.context.engine.list_tasks({'contextId': session, 'pageSize': 10})['tasks']
        self.assertEqual({task['id'] for task in tasks}, {first.task_id, second.task_id})

    def test_a_daemon_that_started_again_is_said_and_the_next_question_starts_a_new_session(self):
        app, quick = self.opened()
        self.answered(quick, 'Before the restart')
        session, pid = quick.session, self.pid(quick)
        self.assertTrue(signal_exactly(pid, self.base))
        self.lost(quick)
        pump_until(lambda: gone(pid), timeout=DAEMON_WAIT)
        exchange = self.answered(quick, 'After the restart')
        self.assertIn('started again', quick.status_label.get_text())
        self.assertIn('starts afresh', quick.status_label.get_text())
        self.assertNotEqual(quick.session, session)
        self.assertNotEqual(self.pid(quick), pid)
        self.assertIsNone(quick.context.engine.get_session({'contextId': session}))
        self.assertEqual(quick.context.engine.get_session({'contextId': quick.session})['origin'], 'quick')
        self.assertEqual(exchange.answer._text, 'Partial answer')

    def test_a_main_window_opened_after_a_loss_has_its_own_context_and_quick_ask_attaches_again_itself(self):
        app, quick = self.opened()
        self.answered(quick, 'Before the loss')
        session = quick.session
        quick.context.engine.current.connection._sock.shutdown(socket.SHUT_RDWR)
        self.lost(quick)
        app.activate()
        window = self.window(app)
        self.assertIsNot(window.context, quick.context)
        self.assertIsNone(window.context.lost)
        self.answered(quick, 'Still mine')
        self.assertEqual(quick.session, session)
        self.assertIsNone(quick.context.lost)
        quick.close()
        pump_until(lambda: app.quick is None, timeout=DAEMON_WAIT)
        self.assertIsNone(window.context.engine.get_session({'contextId': session}))
        self.assertIs(app.main_window(), window)
        self.quit_now(window)


if __name__ == '__main__':
    unittest.main()
