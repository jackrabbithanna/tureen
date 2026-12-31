"""Outside MCP servers' tools in the windows (step 6, WP-158): the tool panel's group for each server, with its switch
and its count, sorted by name; the panel read again when the tools change; a tool its server does not mark
read-only listed in a chat and not to be turned on, and what a chat's folded group says of that (WP-462); over the limit, the panel saying the model searches among them
and Run staying on (WP-160); and a
server's start for a run shown as a step with its time and a Cancel that stops that start alone; a chat's answer to a
start out of time; and an outside call's step saying where it comes from.

No server's program is started: a server is kept in the store with its tool list as if read, and accepted; the start
step's connection is a stand-in that waits until it is ended. Needs a display."""
import gettext
import json
import os
from pathlib import Path
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from gi.repository import Adw, Gtk

from src.engine import records as rec
from src.settings_registry import MCP_MAX_TOOLS
from src.mcp import client
from src.widgets import timeline as tl
from src.widgets.mcp_servers import McpServers
from src.widgets.tool_switches import ToolGroup
from test_agent_view import AgentCase, WAIT, made
from test_chat_view import ViewCase, answer, calls, texts
import test_mcp_client_forms as forms
from test_ui import pump_until

SCHEMA = {'type': 'object', 'properties': {'q': {'type': 'string'}}}


def tool(name, read_only=True):
    return {'name': name, 'description': f'The tool {name}.', 'inputSchema': SCHEMA,
            'annotations': {'readOnlyHint': read_only}}


# A call of the tool `find` of the server `alpha` through `call_tool` (WP-454).
THROUGH = {'function': {'name': 'call_tool', 'arguments': {'name': 'alpha__find', 'arguments': {'q': 'lanterns'}}}}


class Connected:
    """A connection the stand-in holder gives: its list read, and a call answered with what it was given."""

    def tools(self, seconds=None):
        return {}

    def call(self, method, params, seconds, progress=None, stop=None, **_more):
        return {'content': [{'type': 'text', 'text': f'found {params["arguments"].get("q")}'}]}


class Waiting:
    """Stands in for the daemon's connections. A start waits, at most `WAIT` seconds, until its server is ended, then
    fails as an ended start does; with `late`, the next so many starts run out of time at once, and after them a
    start connects; with `running`, the server is connected already and a call is answered."""

    def __init__(self, late=0, running=False):
        self.ended = threading.Event()
        self.starting = threading.Event()
        self.late = late
        self.running = running
        self.starts: list = []  # each start's seconds
        self.sign_ins = SimpleNamespace(state=lambda _row: None, forget=lambda _id: None)

    def state(self, server_id):
        return (client.CONNECTED if self.running else client.NOT_STARTED, None)

    def start_seconds(self):
        return 30.0

    def connection(self, row):
        if self.running:
            return Connected()
        self.starts.append(row.get('start_seconds'))
        if self.late:
            self.late -= 1
            raise client.StartTimedOut(f'The server {row["name"]} did not finish starting within '
                                       f'{row.get("start_seconds"):g} seconds.')
        if len(self.starts) > 1:
            self.running = True
            return Connected()
        self.starting.set()
        if not self.ended.wait(WAIT):
            raise client.StartFailed('The stand-in was never ended.')
        raise client.StartFailed(f'The connection to {row["name"]} was ended.')

    def end(self, server_id, wait=True, tell=True):
        self.ended.set()


class OutsideViewCase(AgentCase):
    def serve(self, name, *tools):
        """A server named `name` kept with `tools` as read and accepted (none started): its id. The windows hear of
        it as the engine tells them."""
        engine, store = self.runtime.engine, self.storage.db.servers
        server_id = engine.write(lambda: store.add({'name': name, 'transport': 'stdio', 'command': 'absent-program',
                                                    'trust': 'never_ask'}))['id']
        listed = {each['name']: (each, f'{name}-{each["name"]}') for each in tools}
        engine.write(lambda: store.keep_tool_list(server_id, listed))
        engine.accept_server_tools({'id': server_id, 'tools': list(listed)})
        return server_id

    def held(self, **options):
        """The stand-in holder, attached to the runtime's outside tools for the test."""
        servers = Waiting(**options)
        outside = self.runtime.context.outside_tools
        outside.attach(servers)
        self.addCleanup(outside.attach, None)
        self.addCleanup(servers.ended.set)
        return servers

    def group(self, switches, server_id):
        pump_until(lambda: server_id in switches.groups, timeout=WAIT)
        return switches.groups[server_id]

    def titles(self, switches):
        """The headings of the panel's rows in order: a tool's title, or a group's name (a server's; in the agent
        tab, which draws its groups under its list, the file tools' too, WP-268)."""
        found, child = [], switches.list.get_first_child()
        while child is not None:
            if isinstance(child, (Adw.ExpanderRow, Adw.SwitchRow)):
                found.append(child.get_title())
            child = child.get_next_sibling()
        child = switches.flat.get_first_child() if switches.flat is not None else None
        while child is not None:
            found.append(child.get_title())
            child = child.get_next_sibling()
        return found


class PanelTests(OutsideViewCase):
    def test_each_server_is_a_group_with_its_switch_and_count_sorted_by_name_and_none_on(self):
        beta = self.serve('beta', tool('look'))
        alpha = self.serve('alpha', tool('find'), tool('read'))
        window, _first = self.window()
        tab = self.conductor(window)
        switches = tab.switches
        self.group(switches, alpha)
        self.group(switches, beta)
        titles = self.titles(switches)
        self.assertEqual(titles[-2:], ['alpha', 'beta'])
        self.assertEqual(titles.index('alpha'), len(titles) - 2)  # after Tureen's own tools
        group = switches.groups[alpha]
        self.assertEqual(group.get_subtitle(), '0 of 2 chosen')
        self.assertEqual(switches.outside_on(), [])  # none chosen to begin with
        # The server's switch chooses all its tools; one switched off leaves the server's switch off.
        switches.server_switches[alpha].set_active(True)
        pump_until(lambda: switches.outside_on() == ['alpha__find', 'alpha__read'], timeout=WAIT)
        self.assertEqual(group.get_subtitle(), '2 of 2 chosen')
        switches.switches['alpha__read'].set_active(False)
        pump_until(lambda: group.get_subtitle() == '1 of 2 chosen', timeout=WAIT)
        self.assertFalse(switches.server_switches[alpha].get_active())
        self.assertEqual(switches.names[-1:], ['alpha__find'])

    def test_over_the_limit_the_panel_says_the_model_searches_and_run_stays_on(self):
        alpha = self.serve('alpha', tool('find'), tool('read'))
        self.runtime.engine.set_setting({'key': MCP_MAX_TOOLS, 'value': 1})
        window, _first = self.window()
        tab = self.conductor(window)
        switches = tab.switches
        pump_until(lambda: switches.limit == 1 and alpha in switches.groups, timeout=WAIT)
        self.type(tab, 'Look into it.')
        pump_until(lambda: tab.run_button.get_sensitive(), timeout=WAIT)
        switches.server_switches[alpha].set_active(True)
        said = ('Tools of outside servers chosen: 2. With more than 1, the model is not sent them all: it searches '
                'among them for the ones it needs.')
        pump_until(lambda: switches.over_row.get_visible() and switches.over_row.get_title() == said
                   and switches.outside_on() == ['alpha__find', 'alpha__read'] and tab.run_button.get_sensitive(),
                   timeout=WAIT)
        self.assertTrue(tab.run_button.get_sensitive())
        switches.switches['alpha__read'].set_active(False)
        pump_until(lambda: not switches.over_row.get_visible() and switches.outside_on() == ['alpha__find']
                   and tab.run_button.get_sensitive(), timeout=WAIT)
        self.assertTrue(tab.run_button.get_sensitive())

    def test_the_panels_are_read_again_when_the_tools_change(self):
        window, chat = self.window()
        tab = self.conductor(window)
        self.assertEqual(tab.switches.groups, {})
        alpha = self.serve('alpha', tool('find'))
        self.group(tab.switches, alpha)
        self.group(chat.options_panel.tool_switches, alpha)
        # A tool chosen stays chosen as the list is read again, and a chat's group opened stays open, the agent
        # tab's not opened stays folded (WP-458); a server switched off goes from the panel.
        tab.switches.switches['alpha__find'].set_active(True)
        chat.options_panel.tool_switches.groups[alpha].set_expanded(True)
        self.runtime.engine.write(lambda: self.storage.db.servers.keep_tool_list(alpha, {
            'find': (tool('find'), 'alpha-find'), 'more': (tool('more'), 'alpha-more')}))
        self.runtime.engine.accept_server_tools({'id': alpha, 'tools': ['more']})
        pump_until(lambda: 'alpha__more' in tab.switches.switches, timeout=WAIT)
        self.assertEqual(tab.switches.outside_on(), ['alpha__find'])
        self.assertTrue(chat.options_panel.tool_switches.groups[alpha].get_expanded())  # open as it was
        self.assertIsInstance(tab.switches.groups[alpha], ToolGroup)
        self.assertFalse(tab.switches.groups[alpha].get_expanded())
        self.assertEqual(tab.switches.groups[alpha].get_subtitle(), '1 of 2 chosen')
        self.runtime.engine.update_server({'id': alpha, 'isEnabled': False})
        pump_until(lambda: alpha not in tab.switches.groups and alpha not in chat.options_panel.tool_switches.groups,
                   timeout=WAIT)
        self.assertEqual(tab.switches.outside_on(), [])

    def test_in_a_chat_a_tool_not_marked_read_only_is_listed_and_cannot_be_turned_on(self):
        alpha = self.serve('alpha', tool('find'), tool('change', read_only=False))
        window, chat = self.window()
        switches = chat.options_panel.tool_switches
        self.group(switches, alpha)
        change = switches.switches['alpha__change']
        self.assertFalse(change.get_sensitive())
        self.assertEqual(change.get_subtitle(), 'Only in an agent run: its server does not mark it read-only.')
        switches.server_switches[alpha].set_active(True)
        pump_until(lambda: switches.outside_on() == ['alpha__find'], timeout=WAIT)
        self.assertTrue(switches.server_switches[alpha].get_active())  # all it may have
        self.assertEqual(switches.groups[alpha].get_subtitle(), '1 of 1 chosen for chat · 1 more in Agents')
        # A name given from elsewhere (a draft, a run) is not switched on either.
        switches.set_names(['alpha__change', 'alpha__find'])
        self.assertEqual(switches.outside_on(), ['alpha__find'])
        # The agent's panel offers it.
        tab = self.conductor(window)
        self.group(tab.switches, alpha)
        self.assertTrue(tab.switches.switches['alpha__change'].get_sensitive())


NONE = 'The server hasn’t marked these tools read-only. Review them for chats or use them in Agents.'
ONE = 'The server hasn’t marked this tool read-only. Review it for chats or use it in Agents.'
NEVER = 'The server hasn’t marked these tools read-only. You can use them in Agents.'
REASON = 'Only in an agent run: its server does not mark it read-only.'
REVIEW = 'Only in an agent run until you trust it for chats: its server does not mark it read-only.'


def header(group):
    """The row of an `Adw.ExpanderRow` that has its name and is pressed to open it."""
    waiting = [group.get_first_child()]
    while waiting:
        widget = waiting.pop(0)
        if isinstance(widget, Adw.ActionRow):
            return widget
        child = widget.get_first_child()
        while child is not None:
            waiting.append(child)
            child = child.get_next_sibling()
    raise AssertionError('The group has no heading.')


def labels(widget):
    found, child = [widget] if isinstance(widget, Gtk.Label) else [], widget.get_first_child()
    while child is not None:
        found += labels(child)
        child = child.get_next_sibling()
    return found


class ChatGroupTests(OutsideViewCase):
    """What a server's group says and does on a chat's Tools page, by which of its tools a chat can use (WP-462). Every
    server is at Allow Without Asking (`serve`), which changes none of it."""

    def chat_switches(self):
        window, chat = self.window()
        return window, chat, chat.options_panel.tool_switches

    def switches_in(self, group):
        """The switches shown on the group's heading (an `Adw.ExpanderRow` has one of its own, hidden)."""
        found, waiting = [], [header(group)]
        while waiting:
            widget = waiting.pop()
            if isinstance(widget, Gtk.Switch) and widget.get_visible():
                found.append(widget)
            child = widget.get_first_child()
            while child is not None:
                waiting.append(child)
                child = child.get_next_sibling()
        return found

    def test_with_no_tool_marked_the_group_says_why_has_no_switch_and_agents_can_choose_each(self):
        ddg = self.serve('ddg', forms.tool('search'), tool('fetch', read_only=False),
                         forms.tool('expand', annotations={'readOnlyHint': 'true'}))
        single = self.serve('single', forms.tool('search'))
        self.assertEqual(self.storage.db.servers.get(ddg)['trust'], 'never_ask')
        window, _chat, switches = self.chat_switches()
        group = self.group(switches, ddg)
        self.assertEqual((group.get_subtitle(), self.group(switches, single).get_subtitle()), (NONE, ONE))
        self.assertFalse(group.get_expanded())
        self.assertEqual((self.switches_in(group), ddg in switches.server_switches), ([], False))
        # What a screen reader is told of the heading: its words describe it.
        self.assertTrue(Gtk.test_accessible_has_relation(header(group), Gtk.AccessibleRelation.DESCRIBED_BY))
        for name, why in (('ddg__search', REVIEW), ('ddg__fetch', REASON), ('ddg__expand', REASON)):
            row = switches.switches[name]
            self.assertEqual((row.get_sensitive(), row.get_active(), row.get_subtitle()), (False, False, why))
        self.assertEqual((ddg in switches.review_rows, single in switches.review_rows), (True, True))
        switches.set_names(['ddg__search', 'ddg__fetch', 'ddg__expand'])
        self.assertEqual((switches.on(), group.get_subtitle()), ([], NONE))
        # In the agent's panel the same server's switch chooses all three.
        tab = self.conductor(window)
        self.assertEqual(self.group(tab.switches, ddg).get_subtitle(), '0 of 3 chosen')
        tab.switches.server_switches[ddg].set_active(True)
        self.assertEqual((sorted(tab.switches.outside_on()), tab.switches.groups[ddg].get_subtitle()),
                         (['ddg__expand', 'ddg__fetch', 'ddg__search'], '3 of 3 chosen'))

    def test_a_group_with_no_switch_opens_by_the_mouse_and_by_the_keys(self):
        from test_tools_folded import KEYS, key, unanimated  # which imports this module
        unanimated(self)
        ddg = self.serve('ddg', forms.tool('search'))
        _window, chat, switches = self.chat_switches()
        group = self.group(switches, ddg)
        heading, row = header(group), switches.switches['ddg__search']
        pump_until(heading.get_mapped, timeout=WAIT)
        pressed = SimpleNamespace(get_root=group.get_root, heading=heading)
        for way in (lambda: heading.get_parent().emit('row-activated', heading),
                    *(lambda each=each: key(pressed, each) for each in KEYS)):
            way()
            pump_until(lambda: group.get_expanded() and row.get_mapped(), timeout=WAIT)
            way()
            pump_until(lambda: not group.get_expanded() and not row.get_mapped(), timeout=WAIT)
        self.assertEqual(chat.options_panel.tool_switches.outside_on(), [])

    def test_with_some_marked_the_count_and_the_switch_are_of_those_a_chat_can_use(self):
        names = []
        real = Gtk.Switch.update_property

        def told(switch, properties, values):
            names.extend(values)
            return real(switch, properties, values)
        with patch.object(Gtk.Switch, 'update_property', told):
            notion = self.serve('notion', tool('find'), tool('read'), forms.tool('write'))
            whole = self.serve('whole', tool('find'), tool('read'))
            _window, _chat, switches = self.chat_switches()
            group, full = self.group(switches, notion), self.group(switches, whole)
        self.assertEqual({each for each in names if 'notion' in each or 'whole' in each},
                         {'All chat tools from notion', 'Every tool of whole'})
        switch = switches.server_switches[notion]
        self.assertEqual((self.switches_in(group), self.switches_in(full)), ([switch], [switches.server_switches[whole]]))
        self.assertEqual((group.get_subtitle(), full.get_subtitle()),
                         ('0 of 2 chosen for chat · 1 more in Agents', '0 of 2 chosen'))
        self.assertTrue(switch.get_sensitive())
        switch.set_active(True)
        self.assertEqual((switches.on(), group.get_subtitle()),
                         (['notion__find', 'notion__read'], '2 of 2 chosen for chat · 1 more in Agents'))
        switches.switches['notion__read'].set_active(False)
        self.assertEqual((group.get_subtitle(), switch.get_active()), ('1 of 2 chosen for chat · 1 more in Agents', False))
        switch.set_active(True)
        switch.set_active(False)
        self.assertEqual(switches.on(), [])
        # With every tool marked, as it was.
        switches.server_switches[whole].set_active(True)
        self.assertEqual(full.get_subtitle(), '2 of 2 chosen')

    def test_one_tool_of_three_trusted_can_be_chosen_and_the_others_are_counted_in_agents(self):
        engine = self.runtime.engine
        ddg = self.serve('ddg', forms.tool('search'), forms.tool('fetch'), forms.tool('expand'))
        window, _chat, switches = self.chat_switches()
        self.assertEqual(self.group(switches, ddg).get_subtitle(), NONE)
        given = {'id': ddg, 'tool': 'search', 'fingerprint': 'ddg-search'}
        engine.trust_server_tool({**given, 'trusted': True})
        pump_until(lambda: ddg in switches.server_switches, timeout=WAIT)
        group, row = switches.groups[ddg], switches.switches['ddg__search']
        self.assertEqual(group.get_subtitle(), '0 of 1 chosen for chat · 2 more in Agents')
        self.assertEqual((row.get_sensitive(), row.get_active(), row.get_subtitle()), (True, False, 'Trusted by you for chats'))
        self.assertEqual([switches.switches[name].get_subtitle() for name in ('ddg__fetch', 'ddg__expand')], [REVIEW, REVIEW])
        # The server's switch chooses the one a chat may use.
        switches.server_switches[ddg].set_active(True)
        self.assertEqual((switches.on(), group.get_subtitle()),
                         (['ddg__search'], '1 of 1 chosen for chat · 2 more in Agents'))
        # In Agents nothing is said of it.
        tab = self.conductor(window)
        self.assertEqual(self.group(tab.switches, ddg).get_subtitle(), '0 of 3 chosen')
        self.assertNotEqual(tab.switches.switches['ddg__search'].get_subtitle(), 'Trusted by you for chats')
        self.assertEqual(tab.switches.review_rows, {})
        # Taken back: it is chosen no longer, and cannot be.
        engine.trust_server_tool({**given, 'trusted': False})
        pump_until(lambda: switches.groups[ddg].get_subtitle() == NONE, timeout=WAIT)
        self.assertEqual((switches.on(), switches.switches['ddg__search'].get_sensitive()), ([], False))

    def test_review_tools_opens_the_server_s_page_and_leaves_the_chat_and_its_draft(self):
        self.serve('alpha', tool('find'))
        ddg = self.serve('ddg', forms.tool('search'))
        window, chat, switches = self.chat_switches()
        self.type(chat, 'Which herons are there?')
        self.group(switches, ddg).set_expanded(True)
        self.assertEqual(list(switches.review_rows), [ddg])
        row = switches.review_rows[ddg]
        self.assertEqual((row.get_title(), row.get_activatable()), ('Review Tools…', True))
        row.emit('activated')
        pump_until(lambda: window.preferences is not None, timeout=WAIT)
        dialog = window.preferences
        page = next(each for each in dialog.column_rows if isinstance(each, McpServers))
        pump_until(lambda: page.editor is not None and 'search' in page.editor.trust_rows, timeout=WAIT)
        editor = page.editor
        self.assertEqual((editor.server['id'], dialog.get_visible_page_name()), (ddg, 'servers'))
        # Trusted there, the chat under it says so, its draft as it was.
        editor.trust_rows['search'].set_active(True)
        pump_until(lambda: editor.question is not None, timeout=WAIT)
        editor.question.set_close_response('trust')
        editor.question.force_close()
        pump_until(lambda: switches.groups[ddg].get_subtitle() == '0 of 1 chosen', timeout=WAIT)
        self.assertTrue(switches.groups[ddg].get_expanded())
        self.assertEqual(switches.review_rows, {})
        dialog.force_close()
        pump_until(lambda: window.preferences is None, timeout=WAIT)
        self.assertIs(window.tab_view.get_selected_page().get_child(), chat)
        self.assertEqual(chat.chat_input.entry.get_text(), 'Which herons are there?')
        self.assertEqual(switches.on(), [])

    def test_a_draft_and_a_session_naming_a_tool_nobody_trusts_turn_it_on_nowhere_and_grant_nothing(self):
        engine, store = self.runtime.engine, self.storage.db.servers
        ddg = self.serve('ddg', forms.tool('search'))
        self.held(running=True)
        given = {'id': ddg, 'tool': 'search', 'fingerprint': 'ddg-search'}
        engine.trust_server_tool({**given, 'trusted': True})
        window, chat, switches = self.chat_switches()
        self.group(switches, ddg)
        # A session whose last turn had it on, and a draft over it that has it on too.
        switches.switches['ddg__search'].set_active(True)
        self.chat.side_effect = answer('Done.')
        self.send(chat, 'Look it up.')
        ViewCase.settled(self, chat)
        session = chat.session_id
        self.assertEqual(switches.on(), ['ddg__search'])
        draft = chat.read_draft()
        self.assertIn('ddg__search', json.dumps(draft['settings']))
        self.close_tab(chat)
        engine.trust_server_tool({**given, 'trusted': False})
        opened = ViewCase.reopen(self, window, session)
        ViewCase.settled(self, opened)
        again = opened.options_panel.tool_switches
        self.group(again, ddg)
        drafted = window.new_chat_tab()
        self.tabs.append(drafted)
        self.group(drafted.options_panel.tool_switches, ddg)
        drafted.restore_draft(draft)
        for found in (again, drafted.options_panel.tool_switches):
            pump_until(lambda: found.groups[ddg].get_subtitle() == ONE, timeout=WAIT)
            row = found.switches['ddg__search']
            self.assertEqual((found.on(), row.get_active(), row.get_sensitive()), ([], False, False))
        self.assertIsNone(store.kept_tool(ddg, 'search')['trusted'])

    def test_a_server_with_no_tools_has_no_group(self):
        engine, store = self.runtime.engine, self.storage.db.servers
        empty = engine.write(lambda: store.add({'name': 'empty', 'transport': 'stdio', 'command': 'absent-program'}))['id']
        engine.write(lambda: store.keep_tool_list(empty, {}))
        alpha = self.serve('alpha', tool('find'))
        _window, _chat, switches = self.chat_switches()
        self.group(switches, alpha)
        self.assertNotIn(empty, switches.groups)

    def test_a_server_s_name_and_the_words_under_it_are_plain_text(self):
        _window, _chat, switches = self.chat_switches()
        pump_until(lambda: switches.tools is not None, timeout=WAIT)
        switches.set_tool_list([{'name': f's__{name}', 'title': name, 'description': '', 'outside': {
            'serverId': 'id-s', 'server': '<b>&amp;</b>', 'tool': name, 'readOnly': name == 'find',
            'chat': 'marked' if name == 'find' else 'unmarked'}}
            for name in ('find', 'write')])
        shown = [label.get_text() for label in labels(header(switches.groups['id-s'])) if label.get_text()]
        self.assertEqual(shown, ['<b>&amp;</b>', '0 of 1 chosen for chat · 1 more in Agents'])

    def test_the_words_are_whole_in_a_narrow_page_and_make_it_no_wider_in_english_and_german(self):
        po = Path(os.environ['TUREEN_TEST_RESOURCE']).parents[1] / 'po'
        domain, folder = gettext.textdomain(), gettext.bindtextdomain('tureen')
        self.addCleanup(gettext.textdomain, domain)
        self.addCleanup(gettext.bindtextdomain, 'tureen', folder)
        gettext.bindtextdomain('tureen', str(po))
        gettext.textdomain('tureen')
        window, _first = self.window()
        for language, none, some in (
                ('en', NONE, '0 of 1 chosen for chat · 1 more in Agents'),
                ('de', 'Der Server hat diese Werkzeuge nicht als nur lesend gekennzeichnet. Prüfen Sie sie für Chats oder '
                       'verwenden Sie sie unter „Agenten“.', '0 von 1 für den Chat gewählt · 1 weitere unter „Agenten“')):
            with self.subTest(language=language), patch.dict(os.environ, LANGUAGE=language):
                chat = window.new_chat_tab()
                self.tabs.append(chat)
                panel = chat.options_panel
                pump_until(lambda: panel.tool_list is not None and not panel.tool_switches.groups, timeout=WAIT)

                def least(widget):
                    return widget.measure(Gtk.Orientation.HORIZONTAL, -1).minimum
                before = least(panel.tools_box)
                ids = [self.serve(f'{language}-{"m" * 29}', forms.tool('a'), forms.tool('b')),
                       self.serve(f'{language}-some', tool('a'), forms.tool('b'))]
                groups = [self.group(panel.tool_switches, each) for each in ids]
                self.assertEqual([group.get_subtitle() for group in groups], [none, some])
                self.assertEqual(least(panel.tools_box), before)
                for group, words in zip(groups, (none, some)):
                    # At the page's least width the heading is as high as all its words need.
                    self.assertGreater(group.measure(Gtk.Orientation.VERTICAL, before).minimum,
                                       group.measure(Gtk.Orientation.VERTICAL, 2000).minimum)
                    label, = (each for each in labels(header(group)) if each.get_text() == words)
                    self.assertTrue(label.get_wrap() and label.get_lines() <= 0, words)
                    self.assertFalse(label.get_layout().is_ellipsized())
                for each in ids:
                    self.runtime.engine.remove_server({'id': each})
                pump_until(lambda: not any(tab.options_panel.tool_switches.groups for tab in self.tabs), timeout=WAIT)


class StartTests(OutsideViewCase):
    def test_the_start_is_a_step_with_its_time_and_its_cancel_stops_it_alone(self):
        alpha = self.serve('alpha', tool('find'))
        servers = self.held()
        window, _first = self.window()
        tab = self.conductor(window)
        self.group(tab.switches, alpha)
        self.begin(tab, 'Look into it.', answer('Done without it.'), tools=('alpha__find',))
        pump_until(servers.starting.is_set, timeout=WAIT)
        pump_until(lambda: self.rows(tab, tl.SUBAGENT), timeout=WAIT)
        row, = self.rows(tab, tl.SUBAGENT)
        drawn = self.widget(tab, row)
        pump_until(lambda: drawn.cancel.get_visible(), timeout=WAIT)
        self.assertEqual(drawn.name.get_text(), 'Starting the MCP server alpha')
        self.assertEqual(drawn.time.get_text(), 'It may take up to 30 seconds.')
        self.click(drawn.cancel)
        self.assertEqual(self.reach(tab, rec.COMPLETED)['status']['state'], rec.COMPLETED)
        self.settled(tab)
        drawn = self.widget(tab, self.rows(tab, tl.SUBAGENT)[0])
        pump_until(lambda: not drawn.cancel.get_visible() and drawn.error.get_visible(), timeout=WAIT)
        self.assertEqual(drawn.error.get_text(), 'The MCP server alpha did not start, so its tools are left out of '
                                                 'this run: The start was cancelled.')
        self.assertFalse(drawn.time.get_visible())
        self.assertNotIn('alpha__find', self.offered())  # the run went on without it
        # From there to the server's settings, in Preferences; once it is removed, to the list alone.
        self.assertTrue(drawn.settings.get_visible())
        self.click(drawn.settings)
        page = self.server_page(window)
        pump_until(lambda: page.editor is not None, timeout=WAIT)
        self.assertEqual((page.editor.server['id'], window.preferences.get_visible_page_name()), (alpha, 'servers'))
        window.preferences.force_close()
        pump_until(lambda: window.preferences is None, timeout=WAIT)
        self.runtime.engine.remove_server({'id': alpha})
        self.click(self.widget(tab, self.rows(tab, tl.SUBAGENT)[0]).settings)
        page = self.server_page(window)
        pump_until(lambda: page.wanted is None and page.row.get_mapped(), timeout=WAIT)
        self.assertEqual((page.servers, page.editor), ([], None))
        window.preferences.force_close()
        pump_until(lambda: window.preferences is None, timeout=WAIT)

    def server_page(self, window):
        pump_until(lambda: window.preferences is not None, timeout=WAIT)
        return next(row for row in window.preferences.column_rows if isinstance(row, McpServers))

    def test_a_chat_s_failed_start_leads_to_the_settings_too_and_a_good_start_has_no_button(self):
        alpha = self.serve('alpha', tool('find'))
        self.held().ended.set()
        window, chat = self.window()
        self.group(chat.options_panel.tool_switches, alpha)
        self.turn(chat, 'Look into it.', answer('Done.'), names=('alpha__find',))
        pump_until(lambda: chat.task_id is not None and self.task(chat)['status']['state'] == rec.COMPLETED, timeout=WAIT)
        ViewCase.settled(self, chat)
        step, = self.drawn(chat, tl.SUBAGENT)
        self.assertTrue(step.settings.get_visible())
        with patch.object(window, 'show_preferences') as opened:
            self.click(step.settings)
        opened.return_value.show_server.assert_called_once_with(alpha)
        self.held().starts.append(None)  # the next start connects
        self.turn(chat, 'And now?', answer('Found it.'), names=('alpha__find',))
        pump_until(lambda: self.task(chat)['status']['state'] == rec.COMPLETED and len(self.shown(chat, tl.SUBAGENT)) == 2, timeout=WAIT)
        ViewCase.settled(self, chat)
        self.assertEqual([step.settings.get_visible() for step in self.drawn(chat, tl.SUBAGENT)], [True, False])

    def test_the_button_makes_the_step_no_wider_at_its_least_in_german_too(self):
        _window, chat = self.window()
        for words in ('Server Settings…', 'Servereinstellungen…'):
            row = tl.SubagentRow(chat.timeline)
            row.error.set_text('The MCP server alpha did not start, so its tools are left out of this run.')
            least = row.measure(Gtk.Orientation.HORIZONTAL, -1).minimum
            row.settings.set_label(words)
            row.settings.set_visible(True)
            self.assertEqual(row.measure(Gtk.Orientation.HORIZONTAL, -1).minimum, least)


    def test_a_chat_answers_a_start_out_of_time_and_its_turn_goes_on(self):
        alpha = self.serve('alpha', tool('find'))
        self.runtime.engine.update_server({'id': alpha, 'startSeconds': 1})
        servers = self.held(late=1)
        _window, chat = self.window()
        self.group(chat.options_panel.tool_switches, alpha)
        self.turn(chat, 'Look into it.', answer('Found it.'), names=('alpha__find',))
        pump_until(lambda: chat.task_id is not None and self.task(chat)['status']['state'] == rec.INPUT_REQUIRED
                   and chat.answers.may_answer(chat.task_id) and chat.task_id in chat.answers.generations,
                   timeout=WAIT)
        pump_until(lambda: self.shown(chat, tl.INTERRUPT), timeout=WAIT)
        card, = self.drawn(chat, tl.INTERRUPT)
        pump_until(lambda: [button.get_label() for button in card.buttons] ==
                   ['Try Again With 2 Seconds', 'Go On Without Its Tools'], timeout=WAIT)
        self.assertEqual(card.message.get_text(), 'The server alpha did not finish starting within 1 seconds.')
        self.click(card.buttons[0])
        pump_until(lambda: self.task(chat)['status']['state'] == rec.COMPLETED, timeout=WAIT)
        ViewCase.settled(self, chat)  # a chat tab's, not an agent's
        self.assertEqual(servers.starts, [1, 2])
        self.assertIn('alpha__find', [tool['function']['name'] for tool in self.chat.call_args.kwargs['tools']])
        self.assertIn('Found it.', texts(chat.timeline))

    def test_an_outside_call_s_step_says_where_it_comes_from(self):
        alpha = self.serve('alpha', tool('find'))
        self.held(running=True)
        window, _first = self.window()
        tab = self.conductor(window)
        self.group(tab.switches, alpha)
        self.begin(tab, 'Look into it.', calls(made('alpha__find', q='lanterns')), answer('Found.'),
                   tools=('alpha__find',))
        self.assertEqual(self.reach(tab, rec.COMPLETED)['status']['state'], rec.COMPLETED)
        self.settled(tab)
        card = self.card(tab, 'alpha__find')
        line = 'From outside Tureen: the server alpha, its tool find'
        pump_until(lambda: any(line in text for text in texts(card)), timeout=WAIT)

    def test_a_call_through_call_tool_is_asked_about_drawn_and_saved_as_the_tool_s_own(self):
        """WP-454: over the most outside tools, a call written as `call_tool`'s is the tool's everywhere it is shown."""
        alpha = self.serve('alpha', tool('find'), tool('read'))
        self.runtime.engine.update_server({'id': alpha, 'trust': 'ask'})
        self.runtime.engine.set_setting({'key': MCP_MAX_TOOLS, 'value': 1})
        self.held(running=True)
        window, _first = self.window()
        tab = self.conductor(window)
        self.group(tab.switches, alpha)
        self.begin(tab, 'Look into it.', calls(made('find_tools', query='find')),
                   calls(THROUGH), answer('Found.'),
                   tools=('alpha__find', 'alpha__read'))
        self.assertEqual(self.reach(tab, rec.AUTH_REQUIRED)['status']['state'], rec.AUTH_REQUIRED)
        self.status(tab, 'waiting')
        asked = self.question(tab)
        pump_until(lambda: any('lanterns' in text for text in texts(asked)), timeout=WAIT)
        self.assertFalse([text for text in texts(asked) if 'call_tool' in text or 'Call Tool' in text])
        self.press(asked.large, 'Allow Once')
        self.assertEqual(self.reach(tab, rec.COMPLETED)['status']['state'], rec.COMPLETED)
        self.settled(tab)
        card = self.card(tab, 'alpha__find')
        line = 'From outside Tureen: the server alpha, its tool find'
        pump_until(lambda: any(line in text for text in texts(card)), timeout=WAIT)
        self.assertEqual(card.row.fields['arguments'], '{"q": "lanterns"}')
        self.assertNotIn('call_tool', [row.fields.get('name') for row in self.rows(tab, tl.TOOL)])
        # What a recipe is saved from: the tool's own call, and no search.
        saved = tab._run_calls(tab._newest())
        self.assertEqual([(each.tool, each.arguments) for each in saved], [('alpha__find', {'q': 'lanterns'})])

    def test_a_chat_s_row_is_the_tool_s_own(self):
        alpha = self.serve('alpha', tool('find'), tool('read'))
        self.runtime.engine.set_setting({'key': MCP_MAX_TOOLS, 'value': 1})
        self.held(running=True)
        _window, chat = self.window()
        self.group(chat.options_panel.tool_switches, alpha)
        self.turn(chat, 'Look into it.', calls(THROUGH),
                  answer('Found.'), names=('alpha__find', 'alpha__read'))
        pump_until(lambda: self.shown(chat, tl.TOOL), timeout=WAIT)
        card, = self.drawn(chat, tl.TOOL)
        line = 'From outside Tureen: the server alpha, its tool find'
        pump_until(lambda: any(line in text for text in texts(card)), timeout=WAIT)
        self.assertEqual((card.row.fields['name'], card.row.fields['arguments']), ('alpha__find', '{"q": "lanterns"}'))


if __name__ == '__main__':
    unittest.main()
