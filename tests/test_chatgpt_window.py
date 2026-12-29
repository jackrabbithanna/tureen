"""The window's plan host over the socket, with scripted browser, credentials and transport."""
import threading
import time
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from gi.repository import Adw, Gdk, Gtk

import test_agent_view
import test_chat_view
import test_chatgpt_sign_in
import test_recipe_view
from host_kit import MemoryKeys
from src import chatgpt_oauth as oauth
from src.chatgpt_records import Records, Registration
from src.credentials import ABSENT
from src.engine import plans
from src.engine import records as rec
from src.host_manager import HostEditDialog, HostManagerDialog
from src.settings_policy import PLAN_FIRST
from src.tools import host_search
from src.widgets import chatgpt, timeline
from src.widgets.mcp_clients import McpModels
from test_chatgpt_provider import DELTA, FINISH, SECRET, SLUG, URL
from test_chatgpt_tools import CITED, HOST, SEARCH, SOURCE, Script, call, events
from test_ui import pump_until, shown_row

WAIT = 15


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK smoke tests require a display')
class PlanTests(test_agent_view.AgentCase):
    STARTED = True

    def setUp(self):
        super().setUp()
        self.keys = MemoryKeys()
        self.storage.credentials = self.context.providers.credentials = self.keys
        self.sessions = self.context.chatgpt
        self.sessions._keys = self.keys
        self.transport = self.context.providers.transport = Script(self)
        # Every reply over HTTP, which `Script` answers; the WebSockets are `test_chatgpt_lines`'.
        self.enterContext(patch.object(plans.Access, '_seat', return_value=None))
        self.sent = self.stack.enter_context(patch.object(self.transport, 'response', wraps=self.transport.response))
        self.read_key = self.stack.enter_context(patch.object(self.keys, 'chatgpt_record', wraps=self.keys.chatgpt_record))
        self.stack.enter_context(patch.object(oauth, 'fetch', side_effect=AssertionError('unscripted OAuth')))
        self.stack.enter_context(patch.object(oauth, 'revoke', return_value=True))
        self.launcher = self.stack.enter_context(patch.object(Gtk, 'UriLauncher'))
        self.tokens = oauth.Tokens('id-test', SECRET, 'refresh-test', (oauth.PLAN,), time.time(), 3600, None)

    def registered(self):
        self.storage.db.hosts.add_host(HOST, 'Work', URL, False, 'chatgpt')
        records = Records(Path(self.temp.name), self.keys, HOST)
        records.save(records.slot, Registration(subject='test-subject', client_id='client-token', tokens=self.tokens))
        records.mark('signedIn')
        self.read_key.reset_mock()
        self.context.directory.load()

    def alert(self, window):
        pump_until(lambda: isinstance(window.get_visible_dialog(), Adw.AlertDialog)
                   and window.get_visible_dialog().get_mapped(), timeout=WAIT)
        return window.get_visible_dialog()

    def answer_dialog(self, window, response):
        dialog = self.alert(window)
        self.assertTrue(dialog.has_response(response))
        # One answer, as a press of the button gives. A response emitted by hand and then a close gave two, the close's
        # 'cancel' after it on another worker, and now and then that one reached the engine first (CI, 2026-12-28).
        dialog.set_close_response(response)
        dialog.force_close()
        pump_until(lambda: window.get_visible_dialog() is not dialog, timeout=WAIT)

    def pick_plan(self, window, panel, picker):
        panel.host_dropdown.set_selected(next(i for i, host in enumerate(panel.host_list) if host['id'] == HOST))
        pump_until(lambda: picker.plan_bar.get_mapped() and self.context.services.idle, timeout=WAIT)
        self.read_key.assert_not_called()
        self.sent.assert_not_called()
        self.click(picker.plan_bar.button)
        self.read_key.assert_not_called()
        self.answer_dialog(window, 'allow')
        pump_until(lambda: picker.get_selected_model() == SLUG and not picker.capabilities_loading
                   and picker.plan_bar.host.get('plan_state', {}).get('plan'), timeout=WAIT)
        self.assertEqual(test_agent_view.strings(picker.model_dropdown), ['Visible', 'Other'])
        self.assertEqual(picker.plan_bar.link.get_uri(), chatgpt.USAGE)

    def allow_task(self, window, tab):
        dialog = self.alert(window)
        self.assertIn(self.sessions.snapshot(HOST).label, dialog.get_body())
        self.assertIn(SLUG, dialog.get_body())
        self.assertFalse(dialog.get_extra_child().get_first_child().get_active())
        self.answer_dialog(window, 'allow')
        pump_until(lambda: tab.plan_use.using.get_mapped(), timeout=WAIT)

    def test_command_question_names_the_task_and_has_no_background_switch(self):
        from src.engine.client import EngineClient
        from src.engine.connection import Connection, hello
        from test_chatgpt_commands import message
        self.registered()
        window, _tab = self.window()
        # This test window has a socket but no reattachment, so register its listener explicitly.
        engine = self.context.engine
        engine.prepare_plan({'action': 'listen'})
        client = EngineClient(Connection.open(engine.client.connection.path, hello('test', '0', 'command')))
        self.addCleanup(client.close)
        self.transport.replies = [[DELTA, FINISH]]
        for response, state in [('cancel', rec.FAILED), ('allow', rec.COMPLETED)]:
            task = client.send(message(askWindow=True))
            dialog = self.alert(window)
            self.assertIn(task['id'], dialog.get_body())
            self.assertIn(SLUG, dialog.get_body())
            self.assertIn(self.sessions.snapshot(HOST).label, dialog.get_body())
            self.assertIsInstance(dialog.get_extra_child().get_first_child(), Gtk.LinkButton)
            self.read_key.assert_not_called()
            self.sent.assert_not_called()
            self.answer_dialog(window, response)
            pump_until(lambda: client.get_task({'id': task['id']})['status']['state'] == state, timeout=WAIT)
        self.assertEqual(len(self.transport.posts), 1)

    def test_chat_turns_discovery_and_limit(self):
        self.storage.db.settings.set('approval.host_search', 'always')
        self.registered()
        window, tab = self.window()
        self.pick_plan(window, tab.options_panel, tab.chat_input)
        tab.editor.show_page('tools')
        panel = tab.options_panel
        pump_until(lambda: panel.web_search_row.get_mapped() and panel.web_search_row.get_active(), timeout=WAIT)
        self.assertEqual(panel.web_search_row.get_subtitle(), host_search.plan_notice())
        tab.chat_input.select_model('alpha')
        pump_until(lambda: not panel.web_search_list.get_visible(), timeout=WAIT)
        tab.chat_input.select_model(SLUG)
        pump_until(lambda: panel.web_search_row.get_mapped(), timeout=WAIT)
        self.transport.replies = [[DELTA, FINISH], [DELTA, FINISH]]
        for i, text in enumerate(('First turn', 'Follow-up')):
            self.send(tab, text)
            self.allow_task(window, tab)
            if not i:
                self.allow_search(tab)
            test_chat_view.ViewCase.settled(self, tab)
            self.assertEqual(self.task(tab)['status']['state'], rec.COMPLETED)
            self.assertEqual(len(self.transport.posts), i + 1)
            self.assertEqual(self.transport.posts[-1]['model'], SLUG)
            self.assertIn(dict(type='web_search'), self.transport.posts[-1]['tools'])
            self.assertIn('First turn', str(self.transport.posts[-1]['input']))
            self.assertTrue(tab.editor.folded and tab.chat_input.plan_bar.get_mapped())
        self.sessions.usage_limit(HOST, 0)
        bar = tab.chat_input.plan_bar
        pump_until(lambda: bar.link.has_css_class('suggested-action'), timeout=WAIT)
        self.click(bar.button)
        self.assertFalse(self.alert(window).get_response_enabled('reviewed'))
        self.answer_dialog(window, 'cancel')
        self.assertTrue(self.sessions.usage_paused(HOST, 0))
        self.assertEqual(len(self.transport.posts), 2)
        self.launcher.assert_not_called()

    def allow_search(self, tab):
        def offered():
            for row in tab.timeline.store:
                if row.kind == timeline.TOOL and row.fields.get('name') == host_search.NAME:
                    card = shown_row(tab.timeline, row.id)
                    if card and host_search.plan_notice() in card.question.get_text():
                        return next((button for button in card.buttons if button.get_label() == 'Allow Once'
                                     and button.get_sensitive() and button.get_mapped()), None)
            return None
        pump_until(offered, timeout=WAIT)
        self.assertFalse(self.transport.posts)
        offered().emit('clicked')

    def test_plan_search_citations_reopen(self):
        import store_reads

        self.storage.db.settings.set('approval.network', 'never')
        self.registered()
        window, tab = self.window()
        self.pick_plan(window, tab.options_panel, tab.chat_input)
        pump_until(lambda: tab.options_panel.searches() and tab.options_panel.web_search_list.get_visible(),
                   timeout=WAIT)
        self.transport.replies = [events(SEARCH, CITED)]
        self.send(tab, 'Greet.')
        self.allow_task(window, tab)
        test_chat_view.ViewCase.settled(self, tab)
        self.assertEqual(self.task(tab)['status']['state'], rec.COMPLETED)
        self.assertIn(dict(type='web_search'), self.transport.posts[0]['tools'])
        session = tab.session_id

        def linked(widget):
            if isinstance(widget, Gtk.Label):
                return 'hello[1]' == widget.get_text() and SOURCE['url'] in widget.get_label()
            return any(linked(child) for child in widget)

        def found():
            replies = self.shown(tab, timeline.ASSISTANT)
            if replies and len(self.shown(tab, timeline.TOOL)) == 2:
                row = shown_row(tab.timeline, replies[0])
                return (row and row.bubble and linked(row.bubble.markdown_view)
                        and test_chat_view.link_buttons(row.bubble.bubble_box) == [(SOURCE['title'], SOURCE['url'])])

        pump_until(found, timeout=WAIT)
        self.close_tab(tab)
        tab = window.open_chat_tab(store_reads.conversation_page(self.storage, session))
        self.tabs.append(tab)
        pump_until(found, timeout=WAIT)
        self.assertEqual(len(self.transport.posts), 1)
        self.launcher.assert_not_called()

    def test_agent_uses_one_grant_for_tool_follow_up(self):
        # The search's own question, where a person set it so: the window's default allows it unasked (WP-410).
        self.storage.db.settings.set('approval.host_search', 'always')
        self.registered()
        window, _first = self.window()
        tab = self.conductor(window)
        self.pick_plan(window, tab.picker.panel, tab.picker.input)
        self.show_panel(tab, 'tools')
        search = tab.switches.switches[host_search.NAME]
        pump_until(lambda: search.get_mapped() and search.get_subtitle() == host_search.plan_notice(), timeout=WAIT)
        tab.picker.input.select_model('alpha')
        pump_until(lambda: not search.get_sensitive(), timeout=WAIT)
        tab.picker.input.select_model(SLUG)
        pump_until(search.get_sensitive, timeout=WAIT)
        self.transport.replies = [events(call('kit_read', args={'key': 'a'})), [DELTA, FINISH]]
        self.begin(tab, 'Read.', tools=('kit_read',))
        self.allow_task(window, tab)
        self.reach(tab, rec.AUTH_REQUIRED)
        self.assertIn(host_search.plan_notice(), self.question(tab).large.message.get_text())
        self.press(self.question(tab).large, 'Allow Once')
        self.settled(tab)
        self.assertTrue(tab.folded and tab.plan_bar.get_mapped())
        self.assertEqual(self.reach(tab, *rec.TERMINAL)['status']['state'], rec.COMPLETED)
        self.assertIn('function_call_output', str(self.transport.posts[1]))
        self.assertFalse(tab.spending.get_visible())
        tab.picker.panel.host_dropdown.set_selected(0)
        pump_until(lambda: search.get_tooltip_text() == host_search.listing()['description'], timeout=WAIT)

    def test_planner_asks_separately_from_local_orchestrator(self):
        self.registered()
        self.storage.db.settings.bind_role('planner', HOST, SLUG)
        self.storage.db.settings.set(PLAN_FIRST, True)
        window, _first = self.window()
        tab = self.conductor(window)
        # Ask about the planner alone, without the separate Network decision.
        tab.switches.switches[host_search.NAME].set_active(False)
        self.transport.replies = [[DELTA, FINISH]]
        self.begin(tab, 'Plan it.')
        self.assertIn('Plan first', self.alert(window).get_body())
        self.allow_task(window, tab)
        task = self.reach(tab, *rec.TERMINAL)
        # With nothing posted, how the run ended is what tells why.
        self.assertEqual(len(self.transport.posts), 1, task['status'])
        self.assertEqual(self.transport.posts[0]['model'], SLUG)

    def test_paused_after_grant_asks_again_after_rename(self):
        self.registered()
        window, _first = self.window()
        tab = self.conductor(window)
        self.pick_plan(window, tab.picker.panel, tab.picker.input)
        tab.switches.switches[host_search.NAME].set_active(False)
        self.transport.replies = [[DELTA, FINISH]]
        self.begin(tab, 'Answer.')
        self.alert(window)
        self.runtime.engine.pause(dict(taskId=self.newest(tab)))
        self.allow_task(window, tab)
        self.reach(tab, *rec.WAITING)
        self.status(tab, 'paused')
        self.runtime.engine.update_host(dict(id=HOST, name='Renamed'))
        pump_until(lambda: self.context.directory.host(HOST)['name'] == 'Renamed'
                   and tab.continue_button.get_sensitive(), timeout=WAIT)
        self.click(tab.continue_button)
        self.assertIn('Renamed', self.alert(window).get_body())
        self.allow_task(window, tab)
        self.assertEqual(self.reach(tab, *rec.TERMINAL)['status']['state'], rec.COMPLETED)
        self.assertEqual(len(self.transport.posts), 1)

    def choose(self, **choice):
        self.context.engine.set_plan_use(dict(id=HOST, generation=self.sessions.generation(HOST), **choice))
        pump_until(lambda: all((self.context.directory.host(HOST).get('plan_state') or {}).get(key) == value
                               for key, value in choice.items()), timeout=WAIT)

    def no_question(self, window):
        self.assertNotIsInstance(window.get_visible_dialog(), Adw.AlertDialog)

    def test_the_two_switches_of_a_registration(self):
        from src.engine.client import EngineClient
        from src.engine.connection import Connection, hello
        self.registered()
        self.assertTrue(self.sessions.state(HOST).plan)  # found by a check, as for a sign-in of an earlier build
        self.read_key.reset_mock()
        window, _tab = self.window()
        manager = HostManagerDialog(self.context)
        manager.present(window)
        self.context.directory.load()
        pump_until(lambda: (self.context.directory.host(HOST).get('plan_state') or {}).get('plan'), timeout=WAIT)
        manager.show_edit_dialog(self.context.directory.host(HOST))
        panel = window.get_visible_dialog().sign_in
        pump_until(panel.ask_row.get_mapped, timeout=WAIT)

        def shown():
            return panel.ask_row.get_active(), panel.after_row.get_active()

        def kept():
            state = self.sessions.snapshot(HOST)
            return state.ask, state.after_close
        self.assertEqual(shown(), (True, False))
        panel.ask_row.set_active(False)
        pump_until(lambda: kept() == (False, False) and not panel.saving, timeout=WAIT)
        # Pressed twice before the first is kept: the last press counts.
        panel.after_row.set_active(True)
        panel.ask_row.set_active(True)
        pump_until(lambda: kept() == (True, True) and not panel.saving, timeout=WAIT)
        self.assertEqual(shown(), (True, True))
        # Changed in another window.
        other = EngineClient(Connection.open(self.context.engine.client.connection.path, hello('test', '0', 'window')))
        self.addCleanup(other.close)
        other.set_plan_use(dict(id=HOST, generation=0, ask=False, afterClose=False))
        pump_until(lambda: shown() == (False, False), timeout=WAIT)
        with patch('src.chatgpt_records.os.replace', side_effect=OSError()):
            panel.ask_row.set_active(True)
            self.assertIn('could not be saved', self.alert(window).get_body())
        self.assertEqual((shown(), kept()), ((False, False), (False, False)))
        self.answer_dialog(window, 'close')
        self.read_key.assert_not_called()
        self.click(panel.end)
        self.answer_dialog(window, 'close')
        pump_until(lambda: not panel.choices.get_visible(), timeout=WAIT)
        words = [part.get_text() for part in panel if isinstance(part, Gtk.Label)]
        self.assertTrue(any(chatgpt.ask_title() in text for text in words))  # said before the next sign-in
        window.get_visible_dialog().force_close()
        manager.force_close()

    def test_with_asking_off_the_line_tells_of_the_plan_and_nothing_asks(self):
        self.storage.db.settings.set('approval.paid', 'never')
        self.storage.db.settings.set('approval.network', 'never')
        self.registered()
        window, tab = self.window()
        self.pick_plan(window, tab.options_panel, tab.chat_input)
        self.choose(ask=False)
        self.transport.replies = [[DELTA, FINISH]] * 3
        for turn in ('First turn', 'Follow-up'):
            self.send(tab, turn)
            pump_until(tab.plan_use.using.get_mapped, timeout=WAIT)
            self.assertIn(SLUG, tab.plan_use.using.words.get_text())
            test_chat_view.ViewCase.settled(self, tab)
            self.no_question(window)
        self.assertEqual(len(self.transport.posts), 2)
        # An agent whose own model is on another host, reaching the plan by a tool.
        agent = self.conductor(window)
        self.assertFalse(agent.plan_use.using.get_visible())
        self.begin(agent, 'Say.', test_chat_view.calls(test_agent_view.made(
            'generate_text', prompt='Say', model=dict(host=HOST, name=SLUG))), test_chat_view.answer('Done.'),
                   tools=('generate_text',))
        pump_until(agent.plan_use.using.get_mapped, timeout=WAIT)
        self.assertIn('Work', agent.plan_use.using.words.get_text())
        self.assertIn(SLUG, agent.plan_use.using.words.get_text())
        self.settled(agent)
        self.assertEqual(self.reach(agent, *rec.TERMINAL)['status']['state'], rec.COMPLETED)
        self.assertEqual(len(self.transport.posts), 3)
        self.no_question(window)

    def test_the_question_at_quit_says_a_plan_run_ends(self):
        self.storage.db.settings.set('approval.network', 'never')
        self.registered()
        window, tab = self.window()
        self.pick_plan(window, tab.options_panel, tab.chat_input)
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        @contextmanager
        def gate(*args, **kwargs):
            entered.set()
            release.wait(WAIT)
            with self.sent(*args, **kwargs) as out:
                yield out
        self.choose(ask=False)
        self.transport.replies = [[DELTA, FINISH]]
        with patch.object(self.transport, 'response', gate), patch.object(window.context, 'runs_outlive', True):
            self.send(tab, 'Wait here')
            pump_until(lambda: entered.is_set() and window.working_runs(), timeout=WAIT)
            window.request_shutdown()
            window.request_shutdown()  # Ctrl+Q twice: one question
            self.assertIn('ChatGPT plan', self.alert(window).get_body())
            self.assertNotIn('carry on', self.alert(window).get_body())
            self.answer_dialog(window, 'cancel')
            self.assertFalse(window._shutting_down)
            release.set()
            test_chat_view.ViewCase.settled(self, tab)
        self.assertEqual(self.task(tab)['status']['state'], rec.COMPLETED)

    def test_mcp_clients_cannot_choose_plan_but_can_remove_obsolete_entries(self):
        self.registered()
        page = McpModels(self.context)
        self.addCleanup(page.close)
        pump_until(lambda: page.loaded and self.context.services.idle, timeout=WAIT)
        self.assertNotIn(HOST, page.whole)
        self.assertNotIn(HOST, page.adding._host_ids)
        page._show([(HOST, None), (HOST, SLUG)])
        self.assertEqual(set(page.removers), {(HOST, None), (HOST, SLUG)})
        self.assertFalse(page.is_paid())
        self.read_key.assert_not_called()
        self.sent.assert_not_called()

    def test_prompt_recipe_shows_account_and_asks(self):
        self.registered()
        window, _tab = self.window()
        self.runtime.engine.put_recipe({'document': {'format': 1, 'name': 'Plan prompt', 'prompt': 'Say hi.',
                                                     'roles': {'orchestrator': {'hostId': HOST, 'model': SLUG}}}})
        self.listed = test_recipe_view.RecipeViewTests.listed.__get__(self)
        tab = test_recipe_view.RecipeViewTests.run_recipe(self, window, 'Plan prompt')
        pump_until(lambda: tab.plan_bar.get_mapped() and tab.run_button.get_sensitive(), timeout=WAIT)
        self.assertEqual(tab.plan_bar.link.get_uri(), chatgpt.USAGE)
        self.read_key.assert_not_called()
        self.sent.assert_not_called()
        self.transport.replies = [[DELTA, FINISH]]
        self.click(tab.run_button)
        self.assertIn('Recipe', self.alert(window).get_body())
        self.allow_task(window, tab)
        self.assertTrue(tab.folded and tab.plan_bar.get_mapped())
        self.assertEqual(self.reach(tab, *rec.TERMINAL)['status']['state'], rec.COMPLETED)
        self.assertEqual(self.transport.posts[0]['model'], SLUG)

    def test_plan_search_recipe_lists_terms(self):
        self.registered()
        window, _tab = self.window()
        self.runtime.engine.put_recipe({'document': {'format': 1, 'name': 'Look up', 'prompt': 'Check.',
                                                     'tools': ['fetch_url', 'web_search'],
                                                     'roles': {'orchestrator': {'hostId': HOST, 'model': SLUG}}}})
        self.listed = test_recipe_view.RecipeViewTests.listed.__get__(self)
        tab = test_recipe_view.RecipeViewTests.run_recipe(self, window, 'Look up')
        pump_until(lambda: tab.form.tools.rows and tab.form.tools.rows[0].get_mapped()
                   and tab.form.tools.rows[0].get_subtitle() == host_search.plan_notice(), timeout=WAIT)
        self.assertIn('Web search by the host', tab.form.tools.rows[0].get_title())
        self.sent.assert_not_called()

    def test_browser_wait_cancel_failure_and_grant(self):
        window, _tab = self.window()
        manager = HostManagerDialog(self.context)
        manager.present(window)
        manager.show_edit_dialog()
        editor = window.get_visible_dialog()
        editor.provider_dropdown.set_selected(list(editor.kinds).index('chatgpt'))
        editor.name_entry.set_text('Work')
        self.assertFalse(editor.key_box.get_visible())
        self.click(editor.save_button)
        pump_until(lambda: isinstance(window.get_visible_dialog(), HostEditDialog)
                   and hasattr(window.get_visible_dialog(), 'sign_in'), timeout=WAIT)
        editor = window.get_visible_dialog()
        panel = editor.sign_in
        self.launcher.assert_not_called()
        self.keys.refusing = ABSENT
        self.click(panel.sign)
        self.assertIn('keyring', self.alert(window).get_body())
        self.answer_dialog(window, 'close')
        self.launcher.assert_not_called()
        self.keys.refusing = None
        self.launcher.side_effect = RuntimeError('private URL')
        self.click(panel.sign)
        self.assertNotIn('private URL', self.alert(window).get_body())
        self.answer_dialog(window, 'close')
        self.launcher.assert_called_once()
        pump_until(lambda: panel.host['plan_state']['status'] == 'out' and self.context.services.idle, timeout=WAIT)
        self.launcher.side_effect = None
        self.click(panel.sign)
        pump_until(lambda: panel.attempt is not None or isinstance(window.get_visible_dialog(), Adw.AlertDialog),
                   timeout=WAIT)
        if panel.attempt is None:
            self.fail(window.get_visible_dialog().get_body())
        self.click(panel.stop)
        pump_until(lambda: panel.host['plan_state']['status'] == 'out' and self.context.services.idle, timeout=WAIT)

        def browser(**kwargs):
            self.query = {k: v[0] for k, v in parse_qs(urlsplit(kwargs['uri']).query).items()}
            self.redirect = urlsplit(self.query['redirect_uri'])
            self.assertEqual(test_chatgpt_sign_in.SignInTests.callback(self), 200)
            launch = self.launcher.return_value
            launch.launch.side_effect = lambda root, cancel, done: done(launch, None)
            return launch

        self.launcher.side_effect = browser
        with patch.object(oauth, 'exchange') as exchange:
            exchange.return_value = oauth.Verified(oauth.ISSUER, 'same', test_chatgpt_sign_in.CLIENT,
                                                   oauth.Tokens('id-test', SECRET, 'refresh', (), time.time(), 3600, None))
            self.click(panel.sign)
            pump_until(lambda: panel.consent and panel.attempt is None, timeout=WAIT)
            self.assertEqual(panel.sign.get_label(), 'Enable plan use')
            self.sent.assert_not_called()
            exchange.return_value = oauth.Verified(oauth.ISSUER, 'same', test_chatgpt_sign_in.CLIENT, self.tokens)
            self.click(panel.sign)
            self.assertIn('Eligible requests', self.alert(window).get_body())
            self.assertEqual(self.query['prompt'], 'consent')
            self.answer_dialog(window, 'close')
            pump_until(lambda: panel.host['plan_state']['plan'], timeout=WAIT)
        self.click(panel.end)
        self.assertIn('Signed out', self.alert(window).get_body())
        self.answer_dialog(window, 'close')
        pump_until(lambda: panel.host['plan_state']['status'] == 'out', timeout=WAIT)
        self.sent.assert_not_called()
        editor.force_close()
        manager.force_close()
