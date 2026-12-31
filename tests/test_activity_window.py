"""The Activity window (WP-112, WP-136, WP-138): what commands and outside clients did, listed apart from the history,
from a real window over a real engine, the host's chat scripted and the kit's tools registered as in test_agent_view.py. The sessions are a
command's, made through the engine with the `cli` profile, as a command makes them; a command's run that waits for
the window is started by a test client of kind `command` over a socket of the same engine, with `askWindow`; an
outside client's calls (WP-136, WP-138) by a scripted MCP client (`mcp_client`) through the door of that socket.
Every wait has its own condition and deadline. Needs a display."""
from gettext import gettext as _, ngettext
import json
import os
import shutil
import tempfile
import threading
import unittest
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch

from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Pango

import store_reads
from src import activity_window, notifications, run_words
from src.activity_window import ActivityWindow
from src.agent.request import request_message, send_params as agent_params
from src.chat_run import send_params as chat_params
from src.engine import reader as rd
from src.engine import records as rec
from src.engine.calls import EngineService
from src.engine.client import EngineClient
from src.engine.connection import Connection, hello
from src.engine.server import Server
from src.main import TureenApplication
from src.model_manager import ModelDetailsView
from src.providers import ProviderError
from src.records import ModelTarget, RequestSettings
from src.settings_registry import KEEP_DAYS, MCP_AGENTS
from src.tool_run import send_params as tool_params
from src.widgets import agent_view, timeline as tl
from src.widgets.approval_card import ApprovalCard
from src.window import TureenWindow
from test_agent_view import AgentCase, made
from engine_kind import until
from test_chat_view import ToolCase, ViewCase, answer, calls, fetch, script, silent
from test_ui import pump_until
from mcp_client import McpClient

ROOT = Path(__file__).resolve().parents[1]
WAIT = 15
FETCH = (calls(made('kit_network', url='https://example.org/')), answer('Fetched.'))


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class ActivityTests(AgentCase):
    def setUp(self):
        super().setUp()
        self.host = self.storage.get_all_hosts()[0]
        self.opened_windows: list = []
        self.addCleanup(self.close_activity)

    def close_activity(self):
        for window in self.opened_windows:
            if window.page is not None:
                window.page.close()
            window.close()
        pump_until(lambda: self.context.services.idle, timeout=WAIT)

    # Sessions a command makes, each stored through the engine as the command sends it.

    def command(self, params):
        task = self.runtime.engine.inner.send(params, 'cli')  # by another client than the window
        pump_until(lambda: self.runtime.engine.get_task({'id': task['id']})['status']['state'] in rec.TERMINAL,
                   timeout=WAIT)
        return task['contextId']

    def chat_session(self, prompt='A command’s question'):
        self.chat.side_effect = answer('A command’s answer')
        return self.command(chat_params(RequestSettings(ModelTarget(self.host['id'], None, 'test')), prompt))

    def tool_session(self):
        return self.command(tool_params('kit_priced', {'cost': 0.25}))

    def agent_session(self, prompt='A command’s task'):
        self.chat.side_effect = answer('Done with it.')
        return self.command(agent_params(prompt, rec.target(self.host['id'], 'test'), tools=()))

    def origin(self, session):
        found = self.runtime.engine.get_session({'contextId': session})
        return found['origin'] if found else None

    # The window.

    def activity(self, window):
        made = window.show_activity()
        if made not in self.opened_windows:
            self.opened_windows.append(made)
        self.listed(made)
        return made

    def listed(self, activity):
        """The list read and drawn, with nothing more to read."""
        pump_until(lambda: not activity._reading and not activity._again and self.context.services.idle,
                   timeout=WAIT)

    def ids(self, activity):
        return [row.session_id for row in activity.shown]

    def row(self, activity, session):
        pump_until(lambda: activity.row(session) is not None, timeout=WAIT)
        return activity.row(session)

    def page(self, activity, session):
        activity.rows.emit('row-activated', self.row(activity, session))
        pump_until(lambda: activity.page is not None and activity.page.session_id == session
                   and activity.navigation.get_visible_page() is activity.page and activity.page.timeline.complete
                   and activity.page.session is not None, timeout=WAIT)
        return activity.page

    @staticmethod
    def texts(widget):
        def walk(node):
            yield node
            child = node.get_first_child()
            while child:
                yield from walk(child)
                child = child.get_next_sibling()
        for node in walk(widget):
            if isinstance(node, Gtk.Label):
                yield node.get_text()

    def question(self, page):
        def open_row():
            return next((row for row in page.timeline.store if row.kind == tl.INTERRUPT
                         and row.fields.get('state') == rd.OPEN), None)
        pump_until(lambda: open_row() is not None, timeout=WAIT)
        row = open_row()
        page.timeline.show_row(row.id)
        pump_until(lambda: page.timeline.row_widget(row.id) is not None, timeout=WAIT)
        return page.timeline.row_widget(row.id)

    # The list.

    def test_the_list_shows_each_command_session_with_its_words_newest_first(self):
        chat, tool, agent = self.chat_session(), self.tool_session(), self.agent_session()
        window, _tab = self.window()
        own = window.tabs()[0]
        self.chat.side_effect = answer('The window’s own.')
        self.send(own, 'A question of the window’s')
        pump_until(lambda: own.session_id is not None and self.origin(own.session_id) == 'window', timeout=WAIT)
        ViewCase.settled(self, own)
        activity = self.activity(window)
        self.assertEqual(self.ids(activity), [agent, tool, chat])
        self.assertEqual(activity.stack.get_visible_child_name(), 'list')
        sessions = {session: self.runtime.engine.get_session({'contextId': session}) for session in (chat, tool, agent)}
        expected = {chat: (_('Chat'), _('cost not known')), tool: ('Priced', _('${0}').format('0.25')),
                    agent: (_('Agent Run'), _('cost not known'))}
        for session, (kind, cost) in expected.items():
            with self.subTest(kind=sessions[session]['kind']):
                row = activity.row(session)
                self.assertEqual(row.words, [kind, _('From a command'), run_words.when(sessions[session]['createdAt']),
                                             cost])
                self.assertEqual(row.get_subtitle(), ' · '.join(row.words))
                self.assertEqual(row.get_title(), sessions[session]['title'])
                self.assertEqual(row.state.get_text(), _('completed'))
                self.assertFalse(row.waits)
                # How it ended on one line, cut at its end if it must be.
                self.assertEqual((row.state.get_wrap(), row.state.get_ellipsize()), (False, Pango.EllipsizeMode.END))
        self.assertIsNone(activity.row(own.session_id))

    def test_an_agent_s_run_an_outside_client_started_is_said_as_a_run_and_not_as_calls(self):
        """WP-359: a session of its own, of origin `mcp` and kind `agent`, titled by the client and the agent."""
        self.storage.db.settings.add_allowed_model('mcp', self.host['id'], 'test')
        self.chat.side_effect = answer('Done with it.')
        task = self.runtime.engine.inner.send(agent_params('Look.', rec.target(self.host['id'], 'test'), tools=()),
                                              'mcp', title='MCP: scripted: Reviewer')
        pump_until(lambda: self.runtime.engine.get_task({'id': task['id']})['status']['state'] in rec.TERMINAL,
                   timeout=WAIT)
        session = task['contextId']
        window, _tab = self.window()
        activity = self.activity(window)
        row = activity.row(session)
        self.assertEqual((row.get_title(), row.words[:2]), ('MCP: scripted: Reviewer',
                                                            [_('Agent Run'), _('From an MCP client')]))
        page = self.page(activity, session)
        pump_until(lambda: _('completed') in page.facts.get_text(), timeout=WAIT)
        self.assertTrue(page.facts.get_text().startswith(' · '.join([_('Agent Run'), _('From an MCP client')])))
        self.assertFalse(page.keep_button.get_visible())

    def test_the_list_comes_by_pages(self):
        made = [self.chat_session(f'Question {number}') for number in range(3)]
        window, _tab = self.window()
        with patch.object(activity_window, 'PAGE', 2):
            activity = self.activity(window)
            self.assertEqual(self.ids(activity), made[:0:-1])
            pump_until(lambda: activity.more.get_visible(), timeout=WAIT)
            self.click(activity.more)
            pump_until(lambda: len(activity.shown) == 3, timeout=WAIT)
            self.listed(activity)
            self.assertEqual(self.ids(activity), made[::-1])
            self.assertFalse(activity.more.get_visible())
            # Read again on the engine's notice, the list keeps as many as it showed.
            self.runtime.engine.update_session({'contextId': made[0], 'title': 'Renamed'})
            pump_until(lambda: activity.row(made[0]) is not None and activity.row(made[0]).get_title() == 'Renamed',
                       timeout=WAIT)
            self.assertEqual(self.ids(activity), made[::-1])

    def test_an_empty_list_says_so_and_the_foot_says_how_long_it_is_kept(self):
        window, _tab = self.window()
        activity = self.activity(window)
        self.assertEqual(activity.shown, [])
        self.assertEqual(activity.stack.get_visible_child_name(), 'empty')
        self.assertIn(_('Nothing is in the activity.'), list(self.texts(activity.stack.get_visible_child())))
        pump_until(lambda: activity.retention.get_visible(), timeout=WAIT)
        self.assertEqual(activity.retention.get_text(), ngettext(
            'Kept for {0} day after it was last active, then removed.',
            'Kept for {0} days after it was last active, then removed.', 30).format(30))
        for days, words in [(0, _('Kept for ever: nothing here is removed by its age.')),
                            (1, ngettext('Kept for {0} day after it was last active, then removed.',
                                         'Kept for {0} days after it was last active, then removed.', 1).format(1))]:
            with self.subTest(days=days):
                self.storage.db.settings.set(KEEP_DAYS, days)
                activity.reload()
                pump_until(lambda: activity.retention.get_text() == words, timeout=WAIT)
        # A session made, the list is read again on the engine's notice.
        session = self.chat_session()
        pump_until(lambda: activity.row(session) is not None and activity.stack.get_visible_child_name() == 'list',
                   timeout=WAIT)

    # A session's page.

    def test_a_run_with_sub_agents_says_how_many_in_its_facts_and_lists_them(self):
        from src.agent import presets
        from test_agent_subagents import spawn, wait
        parent = iter([calls(spawn('Look around.', name='scout', thinking='default'), spawn('Look again.', name='second')),
                       calls(wait('scout', seconds=30)), calls(wait('second', seconds=30))])

        def chat(**kwargs):
            # The child is offered no tools of sub-agents; the parent is.
            if 'spawn_agent' not in json.dumps(kwargs.get('tools') or [], default=str):
                return answer('Found it.')(**kwargs)
            return next(parent, answer('All done.'))(**kwargs)
        self.chat.side_effect = chat
        session = self.command(agent_params('Look for it.', rec.target(self.host['id'], 'test'),
                                            tools=list(presets.AGENT_TOOLS), thinking='high'))
        window, _tab = self.window()
        activity = self.activity(window)
        page = self.page(activity, session)
        words = ngettext('{0} sub-agent, {1} working', '{0} sub-agents, {1} working', 2).format(2, 0)
        pump_until(lambda: words in page.facts.get_text() and page.agents.get_visible(), timeout=WAIT)
        self.assertIn(' · ' + words + ' · ', page.facts.get_text())  # before what the runs cost
        said = list(self.texts(page.agents))
        # Each by its model and its thinking, that of the run where its start names none.
        self.assertIn('scout · test · Thinking: Model default', said)
        self.assertIn('second · test · Thinking: High', said)
        self.assertIn(_('Ended'), said)

    def test_a_diagram_a_run_drew_is_opened_from_its_line_and_closes_with_the_page(self):
        self.chat.side_effect = script(calls({'function': {'name': 'draw_diagram', 'arguments': {
            'name': 'flow', 'title': 'The flow', 'source': 'flowchart TD\n  A --> B'}}}), answer('Drawn.'))
        session = self.command(agent_params('Draw it.', rec.target(self.host['id'], 'test'), tools=('draw_diagram',)))
        window, _tab = self.window()
        page = self.page(self.activity(window), session)
        row = next(row for row in page.timeline.store if run_words.diagram_version_written(row.fields) == ('flow', 1))
        page.timeline.show_row(row.id)
        pump_until(lambda: page.timeline.row_widget(row.id) is not None, timeout=WAIT)
        self.click(page.timeline.row_widget(row.id).open)
        opened = page.rows.diagram_windows['flow']
        pump_until(lambda: opened.named.drawn == (1, None) and opened.get_mapped(), timeout=WAIT)
        self.assertEqual((opened.source, opened.get_transient_for()), ('flowchart TD\n  A --> B', page.get_root()))
        page.close()
        self.assertTrue(opened.closed)

    def test_a_row_opens_its_session_read_only_with_its_timeline(self):
        session = self.agent_session('Plan the trip.')
        window, _tab = self.window()
        activity = self.activity(window)
        page = self.page(activity, session)
        pump_until(lambda: any('Plan the trip.' in text for text in self.texts(page.timeline))
                   and any('Done with it.' in text for text in self.texts(page.timeline)), timeout=WAIT)
        record = self.runtime.engine.get_session({'contextId': session})
        self.assertEqual(page.get_title(), record['title'])
        self.assertEqual(page.facts.get_text(), ' · '.join([_('Agent Run'), _('From a command'),
                                                            run_words.when(record['createdAt']), _('completed'),
                                                            _('cost not known')]))
        # The facts are read, not selected: no caret in them.
        self.assertFalse(page.facts.get_selectable())
        # A row shown while the end of a session that fits is in view: nothing to jump to.
        first = next(row for row in page.timeline.store if not page.rows.hidden(row))
        page.timeline.show_row(first.id)
        pump_until(lambda: page.timeline.row_widget(first.id) is not None
                   and page.timeline.row_widget(first.id).get_mapped() and page.timeline.at_end(), timeout=WAIT)
        self.assertFalse(page.timeline.jump_button.get_visible())
        # Nothing to write in and nothing that sends: its two actions, and the reply's copy.
        for kind in (Gtk.Entry, Gtk.TextView):
            found = [widget for widget in self.find(page, kind) if widget.get_editable()]
            self.assertEqual(found, [])
        self.assertEqual(sorted(button.get_label() for button in self.find(page, Gtk.Button)
                                if button.get_label() and button.is_drawable()),
                         sorted([_('Copy Answer'), _('Delete'), _('Keep in History'), _('Show as Diagram')]))
        # Back to the list, the page let go.
        activity.navigation.pop()
        pump_until(lambda: activity.page is None and page.closed, timeout=WAIT)
        self.assertEqual(self.ids(activity), [session])

    def test_a_command_s_refusal_as_too_long_leads_to_the_model_s_size_in_the_main_window(self):
        """WP-324: the notice of a command's chat, whose button is the main window's action, reached from here."""
        def refusing(**kwargs):
            raise ProviderError('maximum context length is 8192 tokens', 400, 'status')
            yield
        self.chat.side_effect = refusing
        session = self.command(chat_params(RequestSettings(ModelTarget(self.host['id'], None, 'test')), 'Hi.'))
        window, _tab = self.window()
        page = self.page(self.activity(window), session)

        def notice():
            rows = [page.timeline.row_widget(row_id) for row_id, _kind in page.timeline.rows()]
            return next((row.refused.get_first_child() for row in rows if row is not None and row.refused is not None
                         and row.refused.get_visible()), None)
        pump_until(lambda: notice() is not None, timeout=WAIT)
        self.click(notice().button)
        pump_until(lambda: isinstance(window.get_visible_dialog(), ModelDetailsView), timeout=WAIT)
        view = window.get_visible_dialog()
        pump_until(lambda: view.context_size.row.get_text() == '8192', timeout=WAIT)
        pump_until(lambda: self.context.services.idle, timeout=WAIT)
        view.close()
        window.model_managers[-1].close()

    def test_a_session_opened_while_another_s_page_is_still_leaving_is_shown(self):
        first, second = self.agent_session('Plan the trip.'), self.agent_session('Book the train.')
        window, _tab = self.window()
        activity = self.activity(window)
        page = self.page(activity, first)
        activity.navigation.pop()  # the back transition has only begun
        activity.open_session(second)
        pump_until(lambda: activity.page is not None and activity.page.session_id == second
                   and activity.navigation.get_visible_page() is activity.page and page.closed, timeout=WAIT)
        # And the one just left, opened again at once.
        activity.navigation.pop()
        activity.open_session(second)
        pump_until(lambda: activity.page is not None and not activity.page.closed
                   and activity.navigation.get_visible_page() is activity.page, timeout=WAIT)
        self.assertEqual(activity.page.session_id, second)

    @staticmethod
    def find(widget, kind):
        found = []

        def walk(node):
            if isinstance(node, kind):
                found.append(node)
            child = node.get_first_child()
            while child:
                walk(child)
                child = child.get_next_sibling()
        walk(widget)
        return found

    def test_keep_in_history_moves_it_to_its_section_s_sidebar_and_off_the_list(self):
        chat, tool = self.chat_session(), self.tool_session()
        window, _tab = self.window()
        activity = self.activity(window)
        # A tool run has no section to go to: it is not offered.
        page = self.page(activity, tool)
        self.assertFalse(page.keep_button.get_visible())
        page = self.page(activity, chat)
        self.assertNotIn(chat, window.sections['chats'].history.chat_rows)
        pump_until(lambda: page.keep_button.get_visible(), timeout=WAIT)
        self.click(page.keep_button)
        pump_until(lambda: self.origin(chat) == 'window' and activity.row(chat) is None and activity.page is None,
                   timeout=WAIT)
        self.listed(activity)
        self.assertEqual(self.ids(activity), [tool])
        pump_until(lambda: chat in window.sections['chats'].history.chat_rows, timeout=WAIT)

    def test_delete_asks_first_and_cancelled_leaves_it(self):
        session, other = self.chat_session(), self.agent_session()
        window, _tab = self.window()
        activity = self.activity(window)
        page = self.page(activity, session)
        dialog = page.delete()
        self.assertIsInstance(dialog, Adw.AlertDialog)
        self.assertEqual(dialog.get_heading(), _('Delete Conversation?'))
        self.assertEqual(dialog.get_body(), _('Permanently delete “{0}” and its messages?').format(
            self.runtime.engine.get_session({'contextId': session})['title']))
        dialog.emit('response', 'cancel')
        pump_until(lambda: self.context.services.idle, timeout=WAIT)
        self.assertIsNotNone(self.runtime.engine.get_session({'contextId': session}))
        self.assertIs(activity.page, page)
        self.assertEqual(self.ids(activity), [other, session])
        page.delete().emit('response', 'delete')
        pump_until(lambda: self.runtime.engine.get_session({'contextId': session}) is None
                   and activity.row(session) is None and activity.page is None, timeout=WAIT)
        self.listed(activity)
        self.assertEqual(self.ids(activity), [other])
        self.assertIsNotNone(self.runtime.engine.get_session({'contextId': other}))

    # A command's run that waits for the window.

    def command_client(self):
        """A client of kind `command` over a socket of this engine: what `tureen run --ask-window` connects as."""
        folder = tempfile.mkdtemp(prefix='ta')
        self.addCleanup(shutil.rmtree, folder, True)
        path = os.path.join(folder, 's')
        engine = getattr(self.runtime.engine, 'inner', self.runtime.engine)
        server = Server(path, EngineService(engine, f'unix:{path}', '0.0-test'), marks=lambda _sock: False).start()
        self.addCleanup(server.stop)
        client = EngineClient(Connection.open(path, hello('test', '0', 'command')), profile='cli')
        self.addCleanup(client.close)
        return client

    def waiting_command(self, client, prompt='Fetch it.'):
        """A command's agent run that calls the kit's network tool, which asks, and waits for the window; its task.
        After the answer the model says 'Fetched.'."""
        self.chat.side_effect = script(*FETCH)
        record = rec.request_record('agent', target=rec.target(self.host['id'], 'test'), tools=['kit_network'],
                                    ask_window=True)
        task = client.send(rec.send_params(request_message(prompt), record))
        pump_until(lambda: self.runtime.engine.get_task({'id': task['id']})['status']['state'] in rec.WAITING,
                   timeout=WAIT)
        return task

    def drawn(self, page, row):
        page.timeline.show_row(row.id)
        pump_until(lambda: page.timeline.row_widget(row.id) is not None, timeout=WAIT)
        return page.timeline.row_widget(row.id)

    def test_a_session_is_drawn_as_the_agents_tab_draws_it(self):
        client = self.command_client()
        task = self.waiting_command(client)
        window, _tab = self.window()
        activity = self.activity(window)
        page = self.page(activity, task['contextId'])
        self.assertEqual(page.timeline.row_widgets, agent_view.ROW_WIDGETS)
        self.press(self.question(page).large, _('No'))
        pump_until(lambda: client.get_task({'id': task['id']})['status']['state'] == rec.COMPLETED, timeout=WAIT)
        pump_until(lambda: _('completed') in page.facts.get_text()
                   and any(row.fields.get('text') == 'Fetched.' for row in page.timeline.store), timeout=WAIT)
        shown = [row for row in page.timeline.store if not page.rows.hidden(row)]
        # The turn the answer opened again has one heading, in the tab's words.
        steps = [row for row in shown if row.kind == tl.STEP]
        self.assertEqual([page.rows.labels(row).get('heading') for row in steps],
                         [_('Turn {0}').format(1), _('Turn {0}').format(2)])
        heading = self.drawn(page, steps[0])
        self.assertIsInstance(heading, agent_view.AgentStepRow)
        pump_until(lambda: heading.name.get_text() == _('Turn {0}').format(1), timeout=WAIT)
        # No empty bubble for the reply that only called.
        self.assertEqual([row.fields.get('text') for row in shown if row.kind == tl.ASSISTANT], ['Fetched.'])
        # The call by its tool's title, and how it stands as the compact card says it.
        card = self.drawn(page, next(row for row in shown if row.kind == tl.TOOL))
        self.assertIsInstance(card, agent_view.AgentToolRow)
        pump_until(lambda: (card.name.get_text(), card.state.get_text()) == ('Fetch', _('Refused')), timeout=WAIT)

    def test_a_question_nobody_answered_says_so_in_the_list_and_on_the_page(self):
        self.storage.db.settings.set('approval.wait_seconds', 1)
        client = self.command_client()
        task = self.waiting_command(client)
        pump_until(lambda: client.get_task({'id': task['id']})['status']['state'] == rec.COMPLETED, timeout=WAIT)
        window, _tab = self.window()
        activity = self.activity(window)
        words = _('stopped: a question was not answered')
        self.assertEqual(self.row(activity, task['contextId']).state.get_text(), words)
        page = self.page(activity, task['contextId'])
        pump_until(lambda: words in page.facts.get_text(), timeout=WAIT)
        call = next(row for row in page.timeline.store if row.kind == tl.TOOL)
        card = self.drawn(page, call)
        pump_until(lambda: card.state.get_text() == _('Not answered'), timeout=WAIT)

    def test_the_card_may_be_answered_from_its_first_draw_and_an_early_answer_is_held(self):
        client = self.command_client()
        task = self.waiting_command(client)
        window, _tab = self.window()
        activity = self.activity(window)
        drawn: list = []
        draw = ApprovalCard.draw

        def drawing(card, fields, call=None, said=None):
            if fields.get('state') == rd.OPEN and activity.page is not None and not activity.page.answers.answering:
                drawn.append(bool((said or {}).get('ready')))
            return draw(card, fields, call, said)
        with patch.object(ApprovalCard, 'draw', drawing):
            activity.rows.emit('row-activated', self.row(activity, task['contextId']))
            page = activity.page
            call = page.answers.call

            def slow(work, then=None):  # the run's generation comes back a while after it is asked for
                call(work, None if then is None else lambda result, error: GLib.timeout_add(
                    1000, lambda *_: then(result, error) and False))
            page.answers.call = slow
            card = self.question(page).large
            pump_until(lambda: card.buttons and all(button.get_sensitive() for button in card.buttons), timeout=WAIT)
            self.assertNotIn(task['id'], page.answers.generations)  # still being read
            self.press(card, _('Allow Once'))
            pump_until(lambda: client.get_task({'id': task['id']})['status']['state'] == rec.COMPLETED, timeout=WAIT)
        self.assertTrue(drawn)
        self.assertNotIn(False, drawn)
        self.assertEqual(len(self.kit['kit_network'].calls), 1)

    def test_a_command_s_waiting_run_shows_its_card_and_is_answered_from_it(self):
        client = self.command_client()
        self.chat.side_effect = script(*FETCH)
        record = rec.request_record('agent', target=rec.target(self.host['id'], 'test'), tools=['kit_network'],
                                    ask_window=True)
        task = client.send(rec.send_params(request_message('Fetch it.'), record))
        session = task['contextId']
        pump_until(lambda: self.runtime.engine.get_task({'id': task['id']})['status']['state'] in rec.WAITING,
                   timeout=WAIT)
        window, _tab = self.window()
        activity = self.activity(window)
        row = self.row(activity, session)
        self.assertTrue(row.waits)
        self.assertEqual(row.state.get_text(), _('waiting for an answer'))
        self.assertTrue(row.state.has_css_class('accent'))
        page = self.page(activity, session)
        card = self.question(page).large
        self.assertTrue(card.get_visible())
        self.assertEqual(card.title.get_text(), 'Fetch')
        self.assertIn(_('waiting for an answer'), page.facts.get_text())
        # The page in view in a focused Activity window is the card in view: no notice is given of it.
        with patch.object(activity, 'is_active', lambda: True):
            self.assertTrue(window.notices.in_view(session))
        self.assertFalse(window.notices.in_view(str(uuid.uuid4())))
        self.press(card, _('Allow Once'))
        pump_until(lambda: client.get_task({'id': task['id']})['status']['state'] == rec.COMPLETED, timeout=WAIT)
        # The command that started the run reads its answer.
        self.assertIn('Fetched.', json.dumps(client.get_task({'id': task['id']})))
        self.assertEqual(len(self.kit['kit_network'].calls), 1)
        pump_until(lambda: activity.row(session) is not None and activity.row(session).state.get_text()
                   == _('completed') and not activity.row(session).waits, timeout=WAIT)
        pump_until(lambda: any('Fetched.' in text for text in self.texts(page.timeline)), timeout=WAIT)
        pump_until(lambda: _('completed') in page.facts.get_text(), timeout=WAIT)
        self.assertTrue(store_reads.settled(self.storage))

    def test_a_question_a_chat_s_tab_answered_first_is_refused_from_the_page_and_said(self):
        # A chat's tab and the page of its session answer through the same code (WP-222). After the answer the
        # model holds the turn working, so the run has not ended when the page answers: only its generation differs.
        window, tab = self.window()
        entered = threading.Event()
        self.turn(tab, 'Fetch it', calls(fetch()), silent(entered))
        task = ViewCase.reach(self, tab, rec.AUTH_REQUIRED)
        pump_until(lambda: tab.answers.may_answer(task['id']) and task['id'] in tab.answers.generations,
                   timeout=WAIT)
        activity = self.activity(window)
        activity.open_session(tab.session_id)
        page = activity.page
        pump_until(lambda: page.timeline.complete and page.answers.may_answer(task['id'])
                   and task['id'] in page.answers.generations, timeout=WAIT)
        read = page.answers.generations[task['id']]
        large = self.question(page).large
        pump_until(lambda: large.buttons and all(button.get_sensitive() for button in large.buttons), timeout=WAIT)
        pump_until(lambda: any(widget.row.fields.get('name') == 'kit_network'
                               for widget in ViewCase.drawn(self, tab, tl.TOOL)), timeout=WAIT)
        card = next(widget for widget in ViewCase.drawn(self, tab, tl.TOOL)
                    if widget.row.fields.get('name') == 'kit_network')
        self.click(ToolCase.button(self, card, _('Allow Once')))
        # The tab's answer is taken; the page, whose loop has not run since, still draws the run waiting.
        until(lambda: self.runtime.engine.get_task({'id': task['id']})['generation'] != read, timeout=WAIT)
        allow = next(button for button in large.buttons if button.get_label() == _('Allow Once'))
        self.assertTrue(allow.get_sensitive())
        allow.emit('clicked')
        pump_until(lambda: page.notice.get_visible()
                   and page.notice.get_text() == _('This question has already been answered.'), timeout=WAIT)
        pump_until(entered.is_set, timeout=WAIT)
        self.assertEqual(len(self.kit['kit_network'].calls), 1)
        self.assertEqual(tab.error, '')
        self.assertEqual(len(ToolCase.answers(self, tab)), 1, 'one answer taken, the tab\'s')
        tab.stop()
        ViewCase.reach(self, tab, rec.CANCELED)

    # An outside client's call that waits for the window (WP-136).

    def mcp_client(self, name, capabilities=None):
        """A scripted MCP client named `name`, through the door of a socket of this engine, with a window attached
        to the engine (the application's is a window client of the daemon): its calls that would ask wait for it."""
        folder = tempfile.mkdtemp(prefix='tm')
        self.addCleanup(shutil.rmtree, folder, True)
        path = os.path.join(folder, 's')
        engine = getattr(self.runtime.engine, 'inner', self.runtime.engine)
        server = Server(path, EngineService(engine, f'unix:{path}', '0.0-test'), marks=lambda _sock: False).start()
        self.addCleanup(server.stop)
        holder = engine.holder('window')
        self.addCleanup(engine.let_go, holder)
        client = McpClient(path)
        self.addCleanup(client.close)
        client.initialize(name=name, capabilities=capabilities)
        return client

    def waiting_session(self):
        """The session of the run that waits now, once one does."""
        def found():
            tasks = self.runtime.engine.list_tasks({'status': rec.AUTH_REQUIRED})['tasks']
            return tasks[0]['contextId'] if tasks else None
        pump_until(lambda: found() is not None, timeout=WAIT)
        return found()

    def test_an_outside_client_s_waiting_call_is_listed_by_its_name_and_answered_from_its_card(self):
        client = self.mcp_client('Editor')
        done = client.tool('kit_read', {'key': 'a'})  # a call that does not wait is not listed (WP-138's)
        self.assertFalse(done['result']['isError'])
        quiet = self.runtime.engine.list_tasks({})['tasks'][0]['contextId']
        asked = client.request('tools/call', {'name': 'kit_network', 'arguments': {'url': 'https://example.org/'}})
        session = self.waiting_session()
        self.assertEqual(session, quiet)  # one session for the connection's calls
        command = self.chat_session()
        window, _tab = self.window()
        activity = self.activity(window)
        row = self.row(activity, session)
        self.assertEqual(self.ids(activity), [session, command])  # the waiting call first
        self.assertTrue(row.waits)
        self.assertEqual(row.get_title(), 'MCP: Editor')
        self.assertIn(_('From an MCP client'), row.get_subtitle())
        self.assertEqual(row.state.get_text(), _('waiting for an answer'))
        page = self.page(activity, session)
        self.assertEqual(page.get_title(), 'MCP: Editor')
        self.assertFalse(page.keep_button.get_visible())
        self.assertFalse(self.question(page).started.get_visible())  # the call is the client's own: no agent asks
        card = self.question(page).large
        self.assertEqual([button.get_label() for button in card.buttons],
                         [_('Allow Once'), _('Allow for This Session'), _('Always Allow'), _('No'), _('Never Allow'),
                          _('Stop Run')])
        self.press(card, _('Allow Once'))
        pump_until(lambda: not self.runtime.engine.list_tasks({'status': rec.AUTH_REQUIRED})['tasks']
                   and self.runtime.engine.list_tasks({})['tasks'][0]['status']['state'] == rec.COMPLETED,
                   timeout=WAIT)
        self.assertFalse(client.answer(asked)['result']['isError'])
        self.assertEqual(len(self.kit['kit_network'].calls), 1)
        # Answered, it waits no more and takes its place by when it was made (WP-138); its page stays as it was opened.
        pump_until(lambda: self.ids(activity) == [command, session] and not activity.row(session).waits
                   and activity.row(session).state.get_text() == _('completed') and not activity._reading,
                   timeout=WAIT)
        self.assertIs(activity.page, page)

    def test_a_question_of_an_agent_a_client_started_says_whose_run_asks(self):
        """WP-360: on the card, by the names the run's record keeps, and in the notification's title."""
        self.storage.db.settings.add_allowed_model('mcp', self.host['id'], 'test')
        folder = os.path.realpath(self.enterContext(tempfile.TemporaryDirectory()))
        engine = self.runtime.engine.inner
        engine.add_folder({'path': folder})
        made = engine.put_agent({'document': {'format': 1, 'name': 'Reviewer', 'tools': ['kit_network'],
                                              'target': {'hostId': self.host['id'], 'model': 'test'}}})['agent']
        found, = engine.agents_for_clients()['agents']
        engine.set_setting({'key': MCP_AGENTS, 'value': [{'agent': made['id'], 'folder': folder, 'folders': [],
                                                          'allowed': found['allowed']}]})
        client = self.mcp_client('Edi\u202etor')
        asks = [{'function': {'name': 'kit_network', 'arguments': {'url': 'https://example.org/'}}}]
        replies = [{'message': {'content': '', 'tool_calls': asks}, 'done': True}, {'message': {'content': 'Done.'},
                                                                                    'done': True}]
        self.chat.side_effect = lambda **kwargs: iter([replies.pop(0)])
        asked = client.request('tools/call', {'name': 'run_agent', 'arguments': {'agent': 'Reviewer', 'task': 'Look.'}})
        session = self.waiting_session()
        task_id = self.runtime.engine.list_tasks({'status': rec.AUTH_REQUIRED})['tasks'][0]['id']
        self.assertEqual(notifications.question_notice(notifications.waiting_question(engine, task_id)).title,
                         _('{client}: {agent} asks').format(client='Edi\ufffdtor', agent='Reviewer'))
        window, _tab = self.window()
        row = self.question(self.page(self.activity(window), session))
        self.assertEqual((row.started.get_text(), row.started.get_visible()),
                         (_('{client} started {agent}, which asks:').format(client='Edi\ufffdtor', agent='Reviewer'),
                          True))
        self.assertIs(row.get_first_child(), row.started)
        self.press(row.large, _('Allow Once'))
        self.assertEqual(client.answer(asked)['result']['structuredContent']['state'], 'completed')
        pump_until(lambda: not row.started.get_visible(), timeout=WAIT)

    def test_a_call_its_client_asks_its_own_user_about_says_so_and_offers_no_answer(self):
        client = self.mcp_client('Asker', {'elicitation': {}})  # it may be asked by a form (WP-137)
        asked = client.request('tools/call', {'name': 'kit_network', 'arguments': {'url': 'https://example.org/'}})
        question = client.question()
        session = self.waiting_session()
        command = self.chat_session()
        window, _tab = self.window()
        activity = self.activity(window)
        # Listed in its place, not above as a call waiting for Tureen is, and saying whom it waits for.
        pump_until(lambda: self.ids(activity) == [command, session] and not activity._reading, timeout=WAIT)
        self.assertEqual(activity_window.waiting_outside(self.runtime.engine), [])
        row = activity.row(session)
        self.assertFalse(row.waits)
        self.assertEqual(row.state.get_text(), _('waiting for the client’s user'))
        self.assertFalse(row.state.has_css_class('accent'))
        page = self.page(activity, session)
        card = self.question(page)
        pump_until(lambda: [button.get_label() for button in card.large.buttons] == [_('Stop Run')]
                   and card.note is not None
                   and _('The MCP client asks its own user; only the client can answer.') in card.note.get_text(),
                   timeout=WAIT)
        self.assertIn(_('waiting for the client’s user'), page.facts.get_text())
        self.assertFalse(page.answers.may_answer(self.runtime.engine.list_tasks({})['tasks'][0]['id']))
        client.respond(question['id'], {'action': 'accept'})
        self.assertFalse(client.answer(asked)['result']['isError'])
        self.assertEqual(len(self.kit['kit_network'].calls), 1)
        pump_until(lambda: activity.row(session) is not None
                   and activity.row(session).state.get_text() == _('completed'), timeout=WAIT)

    # An outside client's sessions (WP-138).

    def test_an_outside_client_s_sessions_are_listed_beside_a_command_s_in_their_own_words(self):
        client = self.mcp_client('Editor')
        self.assertFalse(client.tool('kit_read', {'key': 'a'})['result']['isError'])
        self.assertTrue(client.tool('kit_raise', {})['result']['isError'])
        outside = self.runtime.engine.list_sessions({'origin': 'mcp'})['sessions'][0]['contextId']
        command = self.tool_session()
        window, _tab = self.window()
        activity = self.activity(window)
        self.assertEqual(self.ids(activity), [command, outside])
        record = self.runtime.engine.get_session({'contextId': outside})
        row = activity.row(outside)
        endings = ', '.join([_('{0}: {1}').format(_('completed'), 1), _('{0}: {1}').format(_('failed'), 1)])
        self.assertEqual(row.get_title(), 'MCP: Editor')
        self.assertEqual(row.words, [ngettext('{0} call', '{0} calls', 2).format(2), endings, _('From an MCP client'),
                                     run_words.when(record['createdAt']), _('no cost')])
        self.assertEqual(row.get_subtitle(), ' · '.join(row.words))
        self.assertEqual(row.state.get_text(), _('failed'))
        self.assertFalse(row.waits)
        # A command's keeps its own words.
        self.assertEqual(activity.row(command).words[1], _('From a command'))
        # Its page, read-only: how many calls and how they ended; a tool run's session has no Keep in History.
        page = self.page(activity, outside)
        self.assertEqual(page.get_title(), 'MCP: Editor')
        pump_until(lambda: page.facts.get_text() == ' · '.join(row.words), timeout=WAIT)
        self.assertFalse(page.keep_button.get_visible())
        self.assertTrue(page.delete_button.get_visible())
        # Deleted, it leaves the list, and the client's next call starts a session of its own, titled the same.
        page.delete().emit('response', 'delete')
        pump_until(lambda: self.runtime.engine.get_session({'contextId': outside}) is None
                   and activity.row(outside) is None and activity.page is None, timeout=WAIT)
        self.assertFalse(client.tool('kit_read', {'key': 'b'})['result']['isError'])
        again, = self.runtime.engine.list_sessions({'origin': 'mcp'})['sessions']
        self.assertNotEqual(again['contextId'], outside)
        self.assertEqual(again['title'], 'MCP: Editor')
        pump_until(lambda: self.ids(activity) == [again['contextId'], command] and not activity._reading,
                   timeout=WAIT)

    def test_open_session_of_an_outside_client_s_session_opens_the_activity_window_on_it(self):
        client = self.mcp_client('Editor')
        client.request('tools/call', {'name': 'kit_network', 'arguments': {'url': 'https://example.org/'}})
        session = self.waiting_session()
        window, _tab = self.window()
        tabs = window.tabs()
        window.open_session(session)  # as a notice's Open does
        pump_until(lambda: window.activity is not None, timeout=WAIT)
        activity = window.activity
        self.opened_windows.append(activity)
        pump_until(lambda: activity.page is not None and activity.page.session_id == session
                   and activity.navigation.get_visible_page() is activity.page, timeout=WAIT)
        self.listed(activity)
        self.assertEqual(window.tabs(), tabs)
        card = self.question(activity.page).large
        self.press(card, _('No'))
        pump_until(lambda: not self.runtime.engine.list_tasks({'status': rec.AUTH_REQUIRED})['tasks'], timeout=WAIT)
        self.assertEqual(self.kit['kit_network'].calls, [])

    # How the window reaches it.

    def test_open_session_of_a_command_s_session_opens_the_activity_window_on_it(self):
        session = self.chat_session()
        window, _tab = self.window()
        tabs = window.tabs()
        window.open_session(session)
        pump_until(lambda: window.activity is not None, timeout=WAIT)
        activity = window.activity
        self.opened_windows.append(activity)
        pump_until(lambda: activity.page is not None and activity.page.session_id == session
                   and activity.navigation.get_visible_page() is activity.page, timeout=WAIT)
        self.listed(activity)
        self.assertEqual(window.tabs(), tabs)
        # Again, the same window and the same page.
        page = activity.page
        window.open_session(session)
        pump_until(lambda: self.context.services.idle, timeout=WAIT)
        pump_until(lambda: True)
        self.assertIs(window.activity, activity)
        self.assertIs(activity.page, page)

    def unread(self):
        """The state of each command's session that is not read, by its id."""
        listed = self.runtime.engine.list_sessions({'origin': ['cli']})['sessions']
        return {session['contextId']: session['state'] for session in listed if session.get('state') is not None}

    def test_what_came_of_a_session_is_read_once_its_page_has_loaded_and_not_before(self):
        chosen, opened = self.chat_session(), self.chat_session()
        self.chat.side_effect = RuntimeError('It broke.')
        failed = self.command(chat_params(RequestSettings(ModelTarget(self.host['id'], None, 'test')), 'Hi.'))
        self.assertEqual(self.unread(), {chosen: 'finished', opened: 'finished', failed: 'failed'})
        window, _tab = self.window()
        held, arrived = [], tl.Timeline._piece_arrived

        def holding(timeline, piece):
            held.append((timeline, piece))
        # By a link or a project's page, and by its row in the window.
        for session, left in ((failed, {chosen: 'finished', opened: 'finished'}), (opened, {chosen: 'finished'}), (chosen, {})):
            with self.subTest(session=session), patch.object(tl.Timeline, '_piece_arrived', holding):
                before = self.unread()
                if session == chosen:
                    activity = self.activity(window)
                    activity.rows.emit('row-activated', self.row(activity, session))
                else:
                    window.open_session(session)
                pump_until(lambda: bool(held) and self.context.services.idle, timeout=WAIT)
                self.assertEqual(window.activity.page.session_id, session)
                self.assertFalse(window.activity.page.timeline.complete)
                self.assertEqual(self.unread(), before)
                while held:
                    arrived(*held.pop(0))
                pump_until(lambda: self.unread() == left, timeout=WAIT)
        self.opened_windows[:] = [window.activity]

    def test_the_menu_item_opens_the_window_and_again_presents_the_same_one(self):
        tree = ET.parse(ROOT / 'src/window.ui')
        actions = [item.find("attribute[@name='action']").text for item in tree.iter('item')]
        self.assertIn('win.activity', actions)
        app = TureenApplication('0.0.0')
        app.set_application_id('io.github.jackrabbithanna.Tureen.Test' + uuid.uuid4().hex)
        app.set_flags(Gio.ApplicationFlags.NON_UNIQUE)
        app.register(None)
        window = TureenWindow(application=app, context=self.runtime.window_context())
        self.windows.append(window)
        window.present()
        self.tabs.append(window.tabs()[0])
        window.activate_action('win.activity', None)
        pump_until(lambda: window.activity is not None, timeout=WAIT)
        activity = window.activity
        self.opened_windows.append(activity)
        self.assertIsInstance(activity, ActivityWindow)
        self.assertIs(activity.get_application(), app)
        self.assertIn(activity, app.get_windows())
        with patch.object(activity, 'present', wraps=activity.present) as present:
            window.activate_action('win.activity', None)
            present.assert_called_once()
        self.assertIs(window.activity, activity)
        self.assertEqual([each for each in app.get_windows() if isinstance(each, ActivityWindow)], [activity])
        # Closed, it is let go, and the next opens a new one.
        activity.close()
        pump_until(lambda: window.activity is None, timeout=WAIT)
        window.activate_action('win.activity', None)
        pump_until(lambda: window.activity is not None and window.activity is not activity, timeout=WAIT)
        self.opened_windows.append(window.activity)
