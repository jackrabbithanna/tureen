"""Preferences' MCP servers page (step 6, WP-156), against the scripted server (`mcp_server_script.py`), over an engine
in process with a holder of connections of the test's own attached, as the daemon attaches its own: a server added,
tested and saved, its tools listed and accepted; a changed description shown beside the one accepted, and accepted;
a failed start in words; a secret hidden once saved; the warning before a change of command removes what the server
earned (S21); the Flatpak's words, with the sandbox check faked; a test cancelled; the log read from a row; a tool
switched off kept off by Accept All and by a saved test; a marked tool turned on by its switch; a server removed, and
one that offers no tools; and a connection that drops by itself shown failed with no other change. Import and export
(WP-157): what a file holds shown to confirm, each value that looks secret offered as secret, what cannot be read or is
refused said by its name while the rest arrive, off; an entry left out; a file that cannot be read; the export with
no secret value, read back in as the same servers; in the Flatpak a stdio entry kept, off. A stdio server's sandbox
(WP-188): the switch turned on unasked and off after a question, the further folders added with the folder dialog
(faked), made writable and removed, a suggestion added, the switch held where servers cannot run in a sandbox here, and
a contained server's failure with "Run Without Sandbox", after which it starts uncontained.

Every wait is for what it asserts, and generous where a slow machine must start Python. Every server ends by itself at
its script's `life`; the tests end their connections and look at the end that no process of theirs is left."""
import json
import os
import shlex
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from gi.repository import Adw, Gdk, Gtk

from host_kit import MemoryKeys, with_engine
from src import drafts, flatpak, mcp_import
from src.app_context import AppContext
from src.mcp import client
from src.preferences import PreferencesDialog
from src.tools import contain
from src.widgets.mcp_servers import McpServers, ServerEditor
from test_mcp_client_forms import tool
from test_mcp_client_stdio import ENDING, LIFE, SCRIPT, STARTED, gone
from test_ui import pump_until

WAIT = 60.0
READ_ONLY = {'readOnlyHint': True}
TOOLS = [tool('echo', 'Says it back.', annotations=READ_ONLY), tool('change', 'Changes something.')]
UNMARKED = 'The server hasn’t marked these tools read-only. You can use them in Agents.'
LATER = ' Once accepted, tools it says nothing of can be reviewed for chats under Tools, in this server’s settings.'
CHANGED = [dict(TOOLS[0], description='Says something else.'), TOOLS[1]]


def tearDownModule():
    end = time.monotonic() + LIFE + 5
    while time.monotonic() < end and not all(gone(pid) for pid in STARTED):
        time.sleep(0.1)
    left = [pid for pid in STARTED if not gone(pid)]
    assert not left, f'Processes left running: {left}'


class Holder(client.Servers):
    """The daemon's holder of connections, as the tests make it: each connection it made, a test's among them, kept
    to be seen ended."""

    def __init__(self, *args, **options):
        super().__init__(*args, **options)
        self.made: list = []

    def _made(self, server, seconds):
        made = super()._made(server, seconds)
        self.made.append(made)
        return made

    def trial(self, server, secrets=None, signs_as=None):
        made = super().trial(server, secrets, signs_as)
        self.made.append(made)
        return made


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK smoke tests require a display')
class ServersPageCase(unittest.TestCase):
    """The dialog over an engine in process, keys in memory, and a holder of connections attached to its outside
    tools; not in the Flatpak unless a test says so (the tests themselves run in one's build folder)."""
    flatpak = False

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.folder = self.temp.name
        self.addCleanup(self.temp.cleanup)
        info = os.path.join(self.folder, 'flatpak-info')
        if self.flatpak:
            with open(info, 'w', encoding='utf-8') as file:
                file.write('[Application]\n')
        sandbox = patch.object(flatpak, 'FLATPAK_INFO', info)
        sandbox.start()
        self.addCleanup(sandbox.stop)
        self.keys = MemoryKeys()
        self.context = AppContext(self.folder, credentials=self.keys)
        self.engine = with_engine(self.context)
        self.storage = self.context.storage
        self.store = self.storage.db.servers
        self.holder = Holder(self.folder, self.keys, '0.0-test', start_seconds=lambda: WAIT, ending=ENDING,
                             kill_seconds=5.0, moved=self.engine.server_moved, keep=self.engine.keep_server_tools)
        self.context.outside_tools.attach(self.holder)
        self.records = 0
        self.addCleanup(self.cleanup)
        self.window = Adw.Window()
        self.window.set_content(Gtk.Box())
        self.window.present()
        self.dialog = PreferencesDialog(self.context)
        self.dialog.present(self.window)
        self.page = next(row for row in self.dialog.column_rows if isinstance(row, McpServers))
        pump_until(lambda: self.dialog.get_mapped() and self.dialog.loaded and self.page.loaded)

    def cleanup(self):
        self.dialog.force_close()
        pump_until(lambda: self.context.services.idle and self.storage.writer.idle
                   and not self.storage.pending_callbacks and not drafts.writing(), timeout=WAIT)
        self.window.destroy()
        self.holder.end_all()
        self.context.shutdown(wait=True)
        for made in self.holder.made:
            if getattr(made, 'pid', None) is not None:
                STARTED.append(made.pid)
                pump_until(lambda: gone(made.pid), timeout=WAIT)

    def script(self, **more) -> str:
        """A script for the scripted server, in a file the test may write again; its path."""
        self.records += 1
        path = os.path.join(self.folder, f'script-{self.records}.json')
        self.write_script(path, **more)
        return path

    def write_script(self, path, **more):
        script = dict({'life': LIFE, 'record': path + '.record', 'tools': TOOLS}, **more)
        with open(path, 'w', encoding='utf-8') as file:
            json.dump(script, file)

    def editor(self, server_id=None) -> ServerEditor:
        """The editor opened from the list: of the server, or of a new one."""
        if server_id is None:
            self.page.add_row.emit('activated')
        else:
            pump_until(lambda: server_id in self.page.rows)
            self.page.rows[server_id].emit('activated')
        editor = self.page.editor
        self.assertIsNotNone(editor)
        if server_id is not None:
            pump_until(lambda: editor.tools is not None)
        return editor

    def fill(self, editor, name, script):
        editor.name.set_text(name)
        editor.transport.set_selected(0)
        editor.command.set_text(sys.executable)
        editor.arguments.set_text(shlex.join([str(SCRIPT), script]))

    def run_test(self, editor) -> str:
        editor.test_button.emit('clicked')
        pump_until(lambda: editor.test_state in ('completed', 'failed', 'canceled'), timeout=WAIT)
        return editor.test_state

    def saved(self, editor, name) -> dict:
        editor.save_button.emit('clicked')
        pump_until(lambda: self.page.editor is None and any(server['name'] == name for server in self.page.servers),
                   timeout=WAIT)
        return self.store.named(name)

    def subtitle(self, server_id) -> str:
        return self.page.rows[server_id].get_subtitle()

    def registered(self) -> list:
        return sorted(name for name in self.context.tools.names() if '__' in name)

    @staticmethod
    def group_of(view, source) -> Adw.PreferencesGroup:
        """The group an import's dialog shows an entry of the file in."""
        return next(name.get_ancestor(Adw.PreferencesGroup) for entry, _switch, name, _secrets in view.choices
                    if entry.source == source)


class ServersPageTests(ServersPageCase):
    def test_add_test_and_save_lists_the_tools_and_accepts_them(self):
        page = next(page for page in self.dialog._pages.values() if page.get_name() == 'servers')
        self.assertEqual(page.get_title(), 'MCP Servers')
        self.assertFalse(self.page.flatpak_note.get_visible())
        editor = self.editor()
        self.assertEqual(editor.page.get_title(), 'Add Server')
        self.assertFalse(editor.tools_group.get_visible())
        self.fill(editor, 'scripted', self.script())
        self.assertEqual(self.run_test(editor), 'completed')
        self.assertEqual(editor.test_row.get_subtitle(), 'Tools found: 2. Saving the server accepts them.')
        self.assertEqual((editor.found_note.get_visible(), editor.found_note.get_text()),
                         (True, 'The server marks 1 of 2 tools read-only for chats.' + LATER))
        found = []
        row = editor.found_list.get_first_child()
        while row is not None:
            found.append((row.get_title(), row.get_subtitle()))
            row = row.get_next_sibling()
        self.assertEqual(found, [('change', 'Changes something.'), ('echo', 'Says it back.')])
        self.assertEqual(self.store.servers(), [])  # a test keeps nothing
        server = self.saved(editor, 'scripted')
        self.assertEqual([(row['tool'], row['mark']) for row in self.store.tool_list(server['id'])],
                         [('change', None), ('echo', None)])
        pump_until(lambda: self.registered() == ['scripted__change', 'scripted__echo'])
        pump_until(lambda: self.subtitle(server['id']) == 'Not started')
        # Its editor lists them, on, each with the server's level.
        editor = self.editor(server['id'])
        self.assertEqual(sorted(editor.switches.on()), ['change', 'echo'])
        self.assertFalse(editor.accept_all.get_visible())
        self.assertEqual(editor.switches.switches['echo'].get_subtitle(),
                         'Marked read-only by the server\nSays it back.')
        # A tool switched off leaves the registry; its own level is kept.
        editor.switches.switches['change'].set_active(False)
        pump_until(lambda: self.registered() == ['scripted__echo'])
        self.assertEqual([(row['tool'], row['is_enabled']) for row in self.store.tool_switches(server['id'])],
                         [('change', False)])

    def test_a_line_after_a_test_says_which_tools_the_server_marks_for_chats(self):
        script = self.script()
        editor = self.editor()
        self.fill(editor, 'scripted', script)
        for tools, state, line in (
                ([tool('a'), tool('b', annotations={'readOnlyHint': False})], 'completed', UNMARKED + LATER),
                ([tool('a', annotations={'readOnlyHint': False}), tool('b', annotations={'destructiveHint': True})],
                 'completed', UNMARKED),
                ([], 'completed', None),
                ([tool('a')], 'completed', 'The server hasn’t marked this tool read-only. You can use it in Agents.'
                 + LATER),
                ([tool('a', annotations=READ_ONLY), tool('b', annotations=READ_ONLY)], 'completed', None),
                (TOOLS, 'completed', 'The server marks 1 of 2 tools read-only for chats.' + LATER),
                (None, 'failed', None)):
            with self.subTest(tools=tools):
                self.write_script(script, **({'tools': tools} if tools is not None else {'exit': 3}))
                self.assertEqual(self.run_test(editor), state)
                self.assertEqual(editor.found_note.get_text() if editor.found_note.get_visible() else None, line)
                said = editor.test_row.get_subtitle()
                if tools:
                    self.assertEqual(said, f'Tools found: {len(tools)}. Saving the server accepts them.')
                elif tools is not None:
                    self.assertEqual(said, 'The server started and offers no tools.')
                else:
                    self.assertTrue(said.startswith('The server could not be reached: '), said)

    def test_when_to_ask_says_it_makes_no_tool_available_in_chats(self):
        said = ('This setting controls approval prompts. Choosing Allow Without Asking won’t make a tool available in '
                'chats.')
        editor = self.editor()
        self.assertEqual(editor.trust.get_subtitle().split('\n')[1], said)
        self.fill(editor, 'scripted', self.script())
        self.assertEqual(self.run_test(editor), 'completed')
        editor = self.editor(self.saved(editor, 'scripted')['id'])
        self.assertEqual((editor.level_note.get_visible(), editor.level_note.get_text()), (True, said))
        # Over the tools, whose drop-downs stay as they were.
        self.assertTrue(editor.level_note.is_ancestor(editor.tools_group))
        self.assertFalse(editor.level_note.is_ancestor(editor.tools_list))

    def kept(self, *tools, **fields) -> str:
        """A server kept with `tools` as read and accepted, none started: its id."""
        engine = self.engine
        server_id = engine.add_server({'name': 'ddg', 'transport': 'stdio', 'command': 'absent-program', **fields})['id']
        self.lists(server_id, *tools)
        engine.accept_server_tools({'id': server_id, 'tools': [each['name'] for each in tools]})
        return server_id

    def lists(self, server_id, *tools):
        self.engine.keep_server_tools(server_id, {each['name']: (each, client.fingerprint(each)) for each in tools})

    def trusted(self, server_id) -> list:
        return [row['tool'] for row in self.store.tool_list(server_id) if row['trusted'] is not None]

    def asked(self, editor, name):
        """The question the switch of the tool `name` asks as it is turned on."""
        pump_until(lambda: name in editor.trust_rows and editor.trust_rows[name].get_sensitive(), timeout=WAIT)
        editor.trust_rows[name].set_active(True)
        pump_until(lambda: editor.question is not None, timeout=WAIT)
        return editor.question

    def test_a_tool_the_server_says_nothing_of_is_trusted_for_chats_once_confirmed_and_no_longer_in_one_click(self):
        odd = 'se<b>arch&'
        server_id = self.kept(tool(odd, 'Searches <i>the web</i> &amp; more.'), tool('fetch', ''),
                              tool('look', annotations=READ_ONLY), tool('writer', annotations={'readOnlyHint': False}),
                              tool('eraser', annotations={'destructiveHint': True}))
        editor = self.editor(server_id)
        pump_until(lambda: len(editor.trust_rows) == 2, timeout=WAIT)
        self.assertEqual((sorted(editor.trust_rows), editor.trust_rows[odd].get_title(), editor.trust_rows[odd].get_active()),
                         (['fetch', odd], 'Trust as Read-Only in Chats', False))

        def line(name):
            return editor.switches.switches[name].get_subtitle().split('\n')[0]
        never = 'Not available in chats: the server says that it may change things, or says it in a way Tureen can’t read.'
        self.assertEqual([line(name) for name in ('look', 'writer', 'eraser')], ['Marked read-only by the server', never, never])
        # Closed or cancelled, nothing is given, and the switch is off again.
        question = self.asked(editor, odd)
        self.assertEqual((question.get_heading(), question.get_heading_use_markup(), question.get_body_use_markup()),
                         (f'Trust {odd} as Read-Only in Chats?', False, False))
        self.assertEqual(question.get_body(), '\n\n'.join((
            f'Only trust ddg’s {odd} if you know it won’t change anything. Tureen can’t enforce this. The tool can send data '
            'over the network.', 'The server’s description, as you accepted it:\nSearches <i>the web</i> &amp; more.',
            'A call in a chat will normally ask you first. When to Ask is “Ask Every Time”.')))
        self.assertEqual([question.get_response_label(each) for each in ('cancel', 'trust')], ['Cancel', 'Trust for Chats'])
        self.assertEqual((question.get_default_response(), question.get_close_response()), ('cancel', 'cancel'))
        question.force_close()
        pump_until(lambda: editor.question is None and not editor.trust_rows[odd].get_active(), timeout=WAIT)
        self.assertEqual(self.trusted(server_id), [])
        question = self.asked(editor, odd)
        question.set_close_response('trust')
        question.force_close()
        pump_until(lambda: self.trusted(server_id) == [odd] and line(odd) == 'Trusted by you for chats'
                   and editor.trust_rows[odd].get_active(), timeout=WAIT)
        self.assertEqual(self.store.tool_switches(server_id), [])  # neither its switch nor its level
        self.assertFalse(editor.trust_rows['fetch'].get_active())
        # Taken back at once, with no question.
        editor.trust_rows[odd].set_active(False)
        self.assertIsNone(editor.question)
        pump_until(lambda: self.trusted(server_id) == [] and line(odd) != 'Trusted by you for chats', timeout=WAIT)

    def test_the_question_says_whether_a_call_would_ask_and_a_page_grown_old_is_refused(self):
        server_id = self.kept(tool('search'), tool('fetch'), trust='never_ask')
        editor = self.editor(server_id)
        question = self.asked(editor, 'search')
        self.assertTrue(question.get_body().endswith(
            '\n\nA call in a chat will normally run without asking you. When to Ask is “Allow Without Asking”.'))
        # The server's list changes behind the question: what the person looked at is not what would be trusted.
        self.lists(server_id, tool('search', 'Now writes.'), tool('fetch'))
        question.set_close_response('trust')
        question.force_close()
        pump_until(lambda: editor.notice.get_text().startswith('This tool changed since the page showed it.'), timeout=WAIT)
        self.assertEqual(self.trusted(server_id), [])

    def test_accept_all_trusts_none_and_a_tool_that_is_off_can_only_be_trusted_no_longer(self):
        server_id = self.kept(tool('search'), tool('fetch'))
        self.engine.trust_server_tool({'id': server_id, 'tool': 'search', 'fingerprint': client.fingerprint(tool('search')),
                                       'trusted': True})
        editor = self.editor(server_id)
        pump_until(lambda: 'search' in editor.trust_rows and editor.trust_rows['search'].get_active(), timeout=WAIT)
        for name in ('search', 'fetch'):
            editor.switches.switches[name].set_active(False)
            pump_until(lambda: any(row['tool'] == name for row in self.store.tool_switches(server_id)), timeout=WAIT)
        pump_until(lambda: 'fetch' in editor.trust_rows and not editor.trust_rows['fetch'].get_sensitive(), timeout=WAIT)
        self.assertEqual(editor.trust_rows['fetch'].get_subtitle(), 'Turn on the tool and its server first.')
        self.assertTrue(editor.trust_rows['search'].get_sensitive())
        editor.trust_rows['search'].set_active(False)
        pump_until(lambda: self.trusted(server_id) == [], timeout=WAIT)
        self.lists(server_id, tool('search', 'Says more.'), tool('fetch', 'Says more.'))
        pump_until(lambda: editor.accept_all.get_visible() and not editor.trust_rows, timeout=WAIT)
        editor.accept_all.emit('clicked')
        pump_until(lambda: not editor.accept_all.get_visible() and len(editor.trust_rows) == 2, timeout=WAIT)
        self.assertEqual(self.trusted(server_id), [])
        self.assertFalse(any(row.get_active() for row in editor.trust_rows.values()))

    def test_a_changed_description_is_shown_beside_the_one_accepted_and_accepted(self):
        script = self.script()
        editor = self.editor()
        self.fill(editor, 'scripted', script)
        self.assertEqual(self.run_test(editor), 'completed')
        server = self.saved(editor, 'scripted')
        # The server's description changes; the daemon reads its list at a call.
        self.write_script(script, tools=CHANGED)
        self.context.services.control.submit(self.context.outside_tools.tools, self.store.get(server['id']), WAIT)
        pump_until(lambda: 'Tools to look at: 1' in self.subtitle(server['id']), timeout=WAIT)
        pump_until(lambda: self.subtitle(server['id']).startswith('Connected'))
        pump_until(lambda: self.registered() == ['scripted__change'])
        editor = self.editor(server['id'])
        self.assertEqual(editor.accept_all.get_label(), 'Accept All (1)')
        self.assertEqual(editor.switches.on(), ['change'])
        self.assertEqual(editor.compared('echo'), ('Says it back.', 'Says something else.'))
        self.assertEqual(editor.switches.switches['echo'].get_subtitle(),
                         'Changed since it was accepted.\nSays something else.')
        editor.accept_all.emit('clicked')
        pump_until(lambda: editor.switches.on() == ['change', 'echo'] and not editor.accept_all.get_visible())
        self.assertIsNone(editor.compared('echo'))
        pump_until(lambda: self.registered() == ['scripted__change', 'scripted__echo'])
        self.assertEqual({row['tool']: row['mark'] for row in self.store.tool_list(server['id'])},
                         {'change': None, 'echo': None})

    def test_a_failed_start_is_said_in_words_in_the_test_and_in_the_list(self):
        editor = self.editor()
        self.fill(editor, 'broken', self.script())
        self.assertEqual(self.run_test(editor), 'completed')
        self.assertIsNotNone(editor.tested)
        # A later test replaces it: failed, saving accepts nothing.
        self.fill(editor, 'broken', self.script(exit=3))
        self.assertEqual(self.run_test(editor), 'failed')
        self.assertIsNone(editor.tested)
        self.assertEqual(editor.test_row.get_subtitle(), 'The server could not be reached: The server broken ended '
                                                         'before it finished starting (exit status 3).')
        self.assertFalse(editor.found_list.get_visible())
        server = self.saved(editor, 'broken')  # saved untested: nothing accepted, and the list says so
        pump_until(lambda: self.subtitle(server['id']) == 'Not started\nNo tool is accepted yet: test the server, '
                                                          'then save it, to accept its tools.')
        self.context.services.control.submit(self.context.outside_tools.tools, server, WAIT)
        pump_until(lambda: self.subtitle(server['id']).startswith('Failed: The server broken ended before it '
                                                                  'finished starting (exit status 3).'), timeout=WAIT)
        # The log, from the row.
        self.page.logs[server['id']].emit('clicked')
        view = self.page.log_view
        pump_until(lambda: view.text is not None)
        self.assertIn('ended (exit status 3', view.text)
        view.dialog.force_close()

    def test_a_secret_is_hidden_once_saved(self):
        editor = self.editor()
        self.fill(editor, 'secretive', self.script())
        editor.environment.add_row.emit('activated')
        _row, name, value, secret, _kept = editor.environment.entries[0]
        name.set_text('API_TOKEN')
        secret.set_active(True)
        self.assertFalse(value.get_visibility())
        value.set_text('hush')
        server = self.saved(editor, 'secretive')
        self.assertEqual(server['environment'], {'API_TOKEN': {'secret': True}})
        self.assertEqual(self.keys.server_secret(server['id'], 'environment', 'API_TOKEN'), 'hush')
        editor = self.editor(server['id'])
        _row, name, value, secret, kept = editor.environment.entries[0]
        self.assertEqual((name.get_text(), value.get_text(), secret.get_active(), kept, value.get_visibility()),
                         ('API_TOKEN', '', True, True, False))
        self.assertEqual(value.get_placeholder_text(), 'Kept in the keyring')
        self.assertEqual(editor.tools_note.get_text(), 'No tool is accepted yet: test the server, then save it, to '
                                                       'accept its tools.')
        # Left empty, it is kept as it is.
        editor.model_answers.set_active(True)
        self.saved(editor, 'secretive')
        pump_until(lambda: self.store.get(server['id'])['model_answers'])
        self.assertEqual(self.keys.server_secret(server['id'], 'environment', 'API_TOKEN'), 'hush')

    def switch(self, row):
        """A switch row turned over as a person does: on screen and sensitive, then the row activated."""
        pump_until(lambda: row.get_mapped() and row.get_sensitive(), timeout=WAIT)
        was = row.get_active()
        row.activate()
        pump_until(lambda: row.get_active() is not was, timeout=WAIT)

    def test_telling_the_server_a_run_s_folders_is_off_for_a_new_server_and_saved_as_switched(self):
        """WP-232: the switch is in "Use" for a server of either transport, off for a new one, saying what is told and
        when a change takes effect; turned on by its row and saved, the server keeps it, and its editor shows it."""
        editor = self.editor()
        self.assertEqual(editor.roots.get_title(), 'Tell This Server the Agent’s Folders')
        self.assertEqual(editor.roots.get_subtitle(), 'While a call of an agent’s run with a working folder waits, the '
                                                      'server may ask for the folders that run works in, and is told '
                                                      'their real paths. A server reached over HTTP is told them too, '
                                                      'and may be on another computer. A change takes effect when the '
                                                      'server is next connected.')
        self.assertFalse(editor.roots.get_active())
        self.fill(editor, 'scripted', self.script())
        self.switch(editor.roots)
        server = self.saved(editor, 'scripted')
        self.assertIs(server['roots'], True)
        editor = self.editor(server['id'])
        self.assertTrue(editor.roots.get_active())
        self.switch(editor.roots)
        self.saved(editor, 'scripted')
        pump_until(lambda: self.store.get(server['id'])['roots'] is False, timeout=WAIT)
        # A server over HTTP has it too, off to begin with.
        editor = self.editor()
        editor.transport.set_selected(1)
        pump_until(lambda: editor.url.get_visible() and not editor.command.get_visible())
        self.assertTrue(editor.roots.get_visible())
        self.assertFalse(editor.roots.get_active())
        self.assertEqual(self.holder.made, [])  # nothing was started

    def test_a_server_s_resources_are_off_for_a_new_server_and_saved_as_switched(self):
        """WP-366: the switch is in "Use" for a server of either transport, off for a new one, saying whose words a
        resource and a prompt are; turned on by its row and saved, the server keeps it, and its editor shows it."""
        editor = self.editor()
        self.assertEqual(editor.resources.get_title(), 'Resources and Prompts')
        self.assertEqual(editor.resources.get_subtitle(), 'Let agents open what this server offers to read, and '
                                                          'offer its prompts where you write a message. What a '
                                                          'resource or a prompt says is the server’s, not yours.')
        self.assertFalse(editor.resources.get_active())
        self.fill(editor, 'scripted', self.script())
        self.switch(editor.resources)
        server = self.saved(editor, 'scripted')
        self.assertIs(server['resources'], True)
        editor = self.editor(server['id'])
        self.assertTrue(editor.resources.get_active())
        self.switch(editor.resources)
        self.saved(editor, 'scripted')
        pump_until(lambda: self.store.get(server['id'])['resources'] is False, timeout=WAIT)
        # A server over HTTP has it too, off to begin with.
        editor = self.editor()
        editor.transport.set_selected(1)
        pump_until(lambda: editor.url.get_visible() and not editor.command.get_visible())
        self.assertTrue(editor.resources.get_visible())
        self.assertFalse(editor.resources.get_active())
        self.assertEqual(self.holder.made, [])  # nothing was started

    def test_a_changed_command_warns_before_its_rules_and_tools_are_removed(self):
        editor = self.editor()
        self.fill(editor, 'scripted', self.script())
        self.assertEqual(self.run_test(editor), 'completed')
        server = self.saved(editor, 'scripted')
        self.storage.submit(self.storage.db.rules.add, 'mcp_tool', tool='echo', server_id=server['id']).result(5)
        editor = self.editor(server['id'])
        editor.name.set_text('renamed')  # no warning for a name
        editor.save_button.emit('clicked')
        pump_until(lambda: self.page.editor is None and self.store.get(server['id'])['name'] == 'renamed')
        self.assertEqual(len(self.storage.db.rules.rules(kind='mcp_tool')), 1)
        editor = self.editor(server['id'])
        editor.command.set_text('/bin/true')
        editor.save_button.emit('clicked')
        pump_until(lambda: editor.question is not None)
        self.assertEqual(editor.question.get_heading(), 'Remove Its Rules and Tools?')
        self.assertIn('the rules made for this server and the tools accepted of it are removed', editor.question.get_body())
        editor.question.emit('response', 'cancel')
        pump_until(lambda: editor.question is None)
        self.assertEqual(self.store.get(server['id'])['command'], sys.executable)
        editor.save_button.emit('clicked')
        pump_until(lambda: editor.question is not None)
        editor.question.emit('response', 'save')
        pump_until(lambda: self.store.get(server['id'])['command'] == '/bin/true' and self.page.editor is None)
        self.assertEqual(self.storage.db.rules.rules(kind='mcp_tool'), [])
        self.assertEqual(self.store.tool_list(server['id']), [])
        pump_until(lambda: 'No tool is accepted yet' in self.subtitle(server['id']))

    def test_a_test_can_be_cancelled_and_its_server_ends(self):
        editor = self.editor()
        self.fill(editor, 'silent', self.script(hang=True))
        editor.test_button.emit('clicked')
        pump_until(lambda: editor.test_job is not None and editor.cancel_button.get_visible()
                   and self.holder.made and self.holder.made[-1].pid, timeout=WAIT)
        self.assertEqual(editor.test_row.get_subtitle(), 'Starting the server…')
        self.assertTrue(editor.spinner.get_visible())
        editor.cancel_button.emit('clicked')
        pump_until(lambda: editor.test_state == 'canceled' and editor.test_button.get_visible(), timeout=WAIT)
        self.assertEqual(editor.test_row.get_subtitle(), 'The test was cancelled, and the server ended.')
        self.assertEqual(self.engine.get_job({'id': editor.test_job})['state'], 'canceled')
        made = self.holder.made[-1]
        pump_until(lambda: gone(made.pid), timeout=WAIT)
        self.assertEqual(self.store.servers(), [])

    def test_a_tool_switched_off_stays_off_after_accept_all_and_after_a_saved_test(self):
        script = self.script()
        editor = self.editor()
        self.fill(editor, 'scripted', script)
        self.assertEqual(self.run_test(editor), 'completed')
        server = self.saved(editor, 'scripted')
        editor = self.editor(server['id'])
        editor.switches.switches['echo'].set_active(False)
        pump_until(lambda: self.registered() == ['scripted__change'])
        # The server changes the tool; the daemon reads its list at a call, and the open editor shows it marked.
        self.write_script(script, tools=CHANGED)
        self.context.services.control.submit(self.context.outside_tools.tools, self.store.get(server['id']), WAIT)
        pump_until(lambda: editor.accept_all.get_visible() and editor.compared('echo') is not None, timeout=WAIT)
        editor.accept_all.emit('clicked')
        pump_until(lambda: not editor.accept_all.get_visible())
        self.assertEqual(editor.switches.on(), ['change'])  # accepted, and still off
        self.assertEqual({row['tool']: row['mark'] for row in self.store.tool_list(server['id'])},
                         {'change': None, 'echo': None})
        self.assertEqual(self.registered(), ['scripted__change'])
        # Tested and saved again: accepted again, and still off.
        self.assertEqual(self.run_test(editor), 'completed')
        editor.save_button.emit('clicked')
        pump_until(lambda: self.page.editor is None, timeout=WAIT)
        self.assertEqual([(row['tool'], row['is_enabled']) for row in self.store.tool_switches(server['id'])],
                         [('echo', False)])
        self.assertEqual(self.registered(), ['scripted__change'])

    def test_a_marked_tool_turned_on_by_its_switch_is_accepted(self):
        script = self.script()
        editor = self.editor()
        self.fill(editor, 'scripted', script)
        self.assertEqual(self.run_test(editor), 'completed')
        server = self.saved(editor, 'scripted')
        self.write_script(script, tools=CHANGED)
        self.context.services.control.submit(self.context.outside_tools.tools, self.store.get(server['id']), WAIT)
        pump_until(lambda: 'Tools to look at: 1' in self.subtitle(server['id']), timeout=WAIT)
        editor = self.editor(server['id'])
        self.assertEqual(editor.switches.on(), ['change'])
        editor.switches.switches['echo'].set_active(True)
        pump_until(lambda: editor.switches.on() == ['change', 'echo'] and not editor.accept_all.get_visible())
        self.assertEqual(self.store.tool_list(server['id'])[1]['mark'], None)
        pump_until(lambda: self.registered() == ['scripted__change', 'scripted__echo'])

    def test_a_server_that_offers_no_tools_says_so_and_is_removed(self):
        editor = self.editor()
        self.fill(editor, 'empty', self.script(tools=[]))
        self.assertEqual(self.run_test(editor), 'completed')
        self.assertEqual(editor.test_row.get_subtitle(), 'The server started and offers no tools.')
        server = self.saved(editor, 'empty')
        pump_until(lambda: self.subtitle(server['id']) == 'Not started\nThe server offers no tools.')
        editor = self.editor(server['id'])
        self.assertEqual(editor.tools_note.get_text(), 'The server offers no tools.')
        self.assertFalse(editor.level_note.get_visible())
        editor.remove_button.emit('clicked')
        pump_until(lambda: editor.question is not None)
        self.assertEqual(editor.question.get_heading(), 'Remove empty?')
        editor.question.emit('response', 'remove')
        pump_until(lambda: self.page.editor is None and server['id'] not in self.page.rows)
        self.assertIsNone(self.store.get(server['id']))
        self.assertEqual(editor.notice.get_text(), '')

    def test_a_connection_that_drops_by_itself_is_shown_failed(self):
        server = self.storage.submit(self.store.add, {'name': 'brief', 'transport': 'stdio',
                                                      'command': sys.executable,
                                                      'arguments': [str(SCRIPT), self.script(life=5)]}).result(5)
        self.engine.server_moved(server['id'])
        pump_until(lambda: server['id'] in self.page.rows)
        self.context.services.control.submit(self.context.outside_tools.tools, server, WAIT)
        pump_until(lambda: self.subtitle(server['id']).startswith('Connected'), timeout=WAIT)
        pump_until(lambda: self.subtitle(server['id']).startswith('Failed: The server brief ended unexpectedly'),
                   timeout=WAIT)


class SandboxTests(ServersPageCase):
    """A saved stdio server's sandbox (WP-188), with whether servers can run in a sandbox here set on the engine as the
    daemon sets it, and the folder dialog faked."""

    def setUp(self):
        super().setUp()
        outside = tempfile.TemporaryDirectory(prefix='tureen-sandbox-')  # outside Tureen's data folder
        self.addCleanup(outside.cleanup)
        self.docs, self.cache = (os.path.realpath(os.path.join(outside.name, name)) for name in ('docs', 'cache'))
        os.mkdir(self.docs)
        os.mkdir(self.cache)

    def sandboxed(self, found, **row) -> tuple:
        """A saved stdio server of the scripted program and its editor, with servers able to run contained (`found`,
        the check) or not."""
        self.engine.server_containment = found
        server = self.storage.submit(self.store.add, dict({'name': 'scripted', 'transport': 'stdio',
                                                           'command': sys.executable,
                                                           'arguments': [str(SCRIPT), self.script()]}, **row)).result(5)
        self.engine.server_moved(server['id'])
        pump_until(lambda: server['id'] in self.page.rows and self.page.sandbox.get('available') is
                   (found is not None and found.mode == contain.CONTAINED))
        return server, self.editor(server['id'])

    def assert_never_started(self):
        """Each change was tried (`test_mcp_sandbox_page` has it), and nothing started: the holder has no sandbox."""
        pump_until(lambda: self.context.services.idle, timeout=WAIT)
        self.assertEqual([(made.trial, made.contained, made.child) for made in self.holder.made],
                         [(True, True, None)] * len(self.holder.made))

    def folders(self, server_id) -> list:
        return self.store.get(server_id)['contained_folders']

    def test_the_switch_the_folders_and_a_suggestion(self):
        suggested = [{'path': self.cache, 'write': True}]
        suggest = patch.object(contain, 'server_suggestions', lambda _command, _search, _home, shown=(), system=None, own=(): [
            item for item in suggested if item['path'] not in shown])
        suggest.start()
        self.addCleanup(suggest.stop)
        server, editor = self.sandboxed(contain.Check(contain.CONTAINED))
        pump_until(lambda: self.cache in editor.suggested_rows)
        self.assertTrue(editor.sandbox_group.get_visible())
        self.assertEqual(editor.sandbox.get_title(), 'Run in a Sandbox')
        self.assertFalse(editor.sandbox.get_active())
        self.assertTrue(editor.sandbox.get_sensitive())
        self.assertEqual(editor.sandbox.get_subtitle(), 'Your home folder and Tureen’s data are hidden from the '
                         'server, and it can change only its working folder and the folders below that are not '
                         'read-only.')
        self.assertFalse(editor.network.get_visible())  # the network's row is the next test's (WP-224)
        self.assertEqual(editor.suggested_rows[self.cache][0].get_subtitle(),
                         'Suggested for the server’s command. Read and Write')
        self.assertEqual(self.folders(server['id']), [])  # a suggestion is not applied until it is added
        # On: nothing asked.
        editor.sandbox.set_active(True)
        pump_until(lambda: self.store.get(server['id'])['contained'] and editor.server['contained'])
        self.assertIsNone(editor.question)
        # A folder from the dialog, read-only; then writable.
        with patch('src.widgets.mcp_servers.select_folder', lambda _widget, chosen: chosen(self.docs)):
            editor.add_folder_row.emit('activated')
        pump_until(lambda: self.folders(server['id']) == [{'path': self.docs, 'write': False}]
                   and self.docs in editor.folder_rows)
        editor.folder_rows[self.docs][1].set_selected(1)
        pump_until(lambda: self.folders(server['id']) == [{'path': self.docs, 'write': True}]
                   and editor.server['containedFolders'] == [{'path': self.docs, 'write': True}])
        # The suggestion, added as it was suggested; then the first folder removed.
        editor.suggested_rows[self.cache][1].emit('clicked')
        pump_until(lambda: self.folders(server['id']) == [{'path': self.docs, 'write': True},
                                                          {'path': self.cache, 'write': True}]
                   and self.cache in editor.folder_rows and not editor.suggested_rows)
        editor.folder_rows[self.docs][2].emit('clicked')
        pump_until(lambda: self.folders(server['id']) == [{'path': self.cache, 'write': True}]
                   and list(editor.folder_rows) == [self.cache])
        # Off asks first: cancelled, it stays on.
        editor.sandbox.set_active(False)
        pump_until(lambda: editor.question is not None)
        self.assertEqual(editor.question.get_heading(), 'Run Without Sandbox?')
        self.assertEqual(editor.question.get_body(), 'Outside the sandbox the server can read and change every '
                                                     'file you can, Tureen’s data among them.')
        editor.question.emit('response', 'cancel')
        pump_until(lambda: editor.question is None and editor.sandbox.get_active())
        self.assertTrue(self.store.get(server['id'])['contained'])
        editor.sandbox.set_active(False)
        pump_until(lambda: editor.question is not None)
        editor.question.emit('response', 'unsandbox')
        pump_until(lambda: not self.store.get(server['id'])['contained'] and not editor.sandbox.get_active())
        self.assertEqual(self.folders(server['id']), [{'path': self.cache, 'write': True}])
        self.assert_never_started()

    def test_the_network_row_is_shown_while_contained_starts_on_and_is_saved_as_switched(self):
        """WP-224: "Network" is in the sandbox's group, shown only while the server runs contained, on to begin with;
        turned off and on again, each is saved and asks nothing; with the sandbox off it is hidden and kept."""
        server, editor = self.sandboxed(contain.Check(contain.CONTAINED))
        pump_until(lambda: editor.sandbox_group.get_visible())
        self.assertFalse(editor.network.get_visible())
        self.assertIs(self.store.get(server['id'])['contained_network'], True)
        editor.sandbox.set_active(True)
        pump_until(lambda: editor.network.get_visible())
        self.assertEqual(editor.network.get_title(), 'Network')
        self.assertTrue(editor.network.get_active())
        self.assertEqual(editor.network.get_subtitle(), 'On: the server can reach the network, and services on this '
                                                        'computer.')
        editor.network.set_active(False)
        pump_until(lambda: not self.store.get(server['id'])['contained_network']
                   and editor.server['containedNetwork'] is False
                   and editor.network.get_subtitle() == 'Off: the server cannot reach the network, nor services on '
                                                        'this computer.')
        self.assertIsNone(editor.question)
        self.assertFalse(editor.network.get_active())
        editor.network.set_active(True)
        pump_until(lambda: self.store.get(server['id'])['contained_network'] and editor.server['containedNetwork'])
        self.assertIsNone(editor.question)
        editor.network.set_active(False)
        pump_until(lambda: not self.store.get(server['id'])['contained_network']
                   and editor.server['containedNetwork'] is False)
        # The sandbox off (asked first): the row is hidden, and the server keeps its network as it was set.
        editor.sandbox.set_active(False)
        pump_until(lambda: editor.question is not None)
        editor.question.emit('response', 'unsandbox')
        pump_until(lambda: not self.store.get(server['id'])['contained'] and not editor.network.get_visible())
        self.assertIs(self.store.get(server['id'])['contained_network'], False)
        self.assert_never_started()

    def test_where_servers_cannot_run_in_a_sandbox_the_switch_says_why_and_turns_only_off(self):
        missing = contain.Check(contain.ASK_BY_RULE, contain.MISSING)
        _server, editor = self.sandboxed(missing)
        self.assertFalse(editor.sandbox.get_sensitive())
        self.assertEqual(editor.sandbox.get_subtitle(), 'Servers cannot run in a sandbox because bubblewrap is not '
                                                        'installed at /usr/bin/bwrap.')
        editor.page.get_ancestor(Adw.PreferencesDialog).pop_subpage()
        pump_until(lambda: self.page.editor is None)
        server = self.storage.submit(self.store.add, {'name': 'kept', 'transport': 'stdio', 'command': 'npx',
                                                      'contained': True}).result(5)
        self.engine.server_moved(server['id'])
        editor = self.editor(server['id'])
        pump_until(lambda: editor.sandbox.get_active())
        self.assertTrue(editor.sandbox.get_sensitive())
        # Neither shown for a server over HTTP.
        editor.transport.set_selected(1)
        self.assertFalse(editor.sandbox_group.get_visible())

    def test_a_contained_server_that_fails_offers_to_run_without_its_sandbox(self):
        server, editor = self.sandboxed(contain.Check(contain.CONTAINED), contained=True)
        self.assertFalse(editor.sandbox_failed.get_visible())
        started = self.context.services.control.submit(self.context.outside_tools.tools, self.store.get(server['id']),
                                                       WAIT)
        pump_until(started.done, timeout=WAIT)
        self.assertIsInstance(started.exception(), client.StartFailed)
        pump_until(lambda: editor.sandbox_failed.get_visible(), timeout=WAIT)
        self.assertTrue(editor.sandbox_failed.get_title().startswith('Failed: The server scripted is set to run in a '
                                                                     'sandbox, so it was not started.'))
        self.assertIsNone(self.holder.made[-1].child)  # never started uncontained
        editor.unsandbox_button.emit('clicked')
        pump_until(lambda: editor.question is not None)
        self.assertEqual(editor.question.get_heading(), 'Run Without Sandbox?')
        editor.question.emit('response', 'unsandbox')
        pump_until(lambda: not self.store.get(server['id'])['contained'] and not editor.sandbox_failed.get_visible(),
                   timeout=WAIT)
        pump_until(lambda: self.subtitle(server['id']).startswith('Not started'))
        # The next use starts it, as it always starts a server, now outside the sandbox.
        self.context.services.control.submit(self.context.outside_tools.tools, self.store.get(server['id']), WAIT)
        pump_until(lambda: self.subtitle(server['id']).startswith('Connected'), timeout=WAIT)


class FlatpakTests(ServersPageCase):
    """In the Flatpak, with the sandbox's file faked (CF4)."""
    flatpak = True

    def test_stdio_cannot_be_chosen_the_page_says_why_and_a_stdio_server_stays_off(self):
        words = ('In the Flatpak, Tureen reaches MCP servers over HTTP only: a server started over stdio would run '
                 'outside the sandbox.')
        self.assertTrue(self.page.flatpak_note.get_visible())
        self.assertEqual(self.page.flatpak_note.get_text(), words)
        editor = self.editor()
        self.assertEqual((editor.chosen_transport(), editor.transport.get_sensitive()), ('http', False))
        self.assertTrue(editor.flatpak_note.get_visible())
        self.assertEqual(editor.flatpak_note.get_text(), words)
        self.assertFalse(editor.command.get_visible())
        self.assertTrue(editor.url.get_visible())
        editor.page.get_ancestor(Adw.PreferencesDialog).pop_subpage()
        pump_until(lambda: self.page.editor is None)
        # A stdio server that arrived otherwise (an import, WP-157) is listed, off, and cannot be turned on.
        server = self.storage.submit(self.store.add, {'name': 'imported', 'transport': 'stdio', 'command': 'npx',
                                                      'is_enabled': False, 'contained': True}).result(5)
        self.engine.server_moved(server['id'])
        pump_until(lambda: server['id'] in self.page.rows)
        self.assertEqual(self.subtitle(server['id']).split('\n')[0], 'Off: the Flatpak does not start servers over '
                                                                     'stdio.')
        switch = self.page.switches[server['id']]
        self.assertFalse(switch.get_active())
        self.assertFalse(switch.get_sensitive())
        editor = self.editor(server['id'])
        self.assertFalse(editor.test_button.get_sensitive())
        self.assertEqual(editor.chosen_transport(), 'stdio')
        # No sandbox, and so no network switch, is offered here, even for a server kept contained (WP-224 follows
        # WP-188's rule).
        self.assertFalse(editor.sandbox_group.get_visible() or editor.network.get_visible())
        editor.page.get_ancestor(Adw.PreferencesDialog).pop_subpage()
        pump_until(lambda: self.page.editor is None)
        # One that is on all the same says how it is, failed since none is started, and may be turned off only.
        server = self.storage.submit(self.store.add, {'name': 'kept', 'transport': 'stdio', 'command': 'npx'}).result(5)
        self.engine.server_moved(server['id'])
        pump_until(lambda: server['id'] in self.page.rows)
        self.assertEqual(self.subtitle(server['id']).split('\n')[0], f'Failed: {words}')
        switch = self.page.switches[server['id']]
        self.assertTrue(switch.get_active() and switch.get_sensitive())
        switch.set_active(False)
        pump_until(lambda: not self.store.get(server['id'])['is_enabled']
                   and self.subtitle(server['id']).startswith('Off: the Flatpak'))
        self.assertFalse(self.page.switches[server['id']].get_sensitive())
        self.assertEqual(self.holder.made, [])  # nothing was started

    def test_an_imported_stdio_server_is_kept_off(self):
        view = self.page.offer_import(json.dumps(IMPORTED).encode('utf-8'), 'claude_desktop_config.json')
        pump_until(lambda: view.dialog.get_mapped())
        self.assertIn('Off: the Flatpak does not start servers over stdio.',
                      self.group_of(view, 'weather').get_description())
        view.import_button.emit('clicked')
        pump_until(lambda: self.page.outcome.get_visible() and self.store.named('weather') is not None, timeout=WAIT)
        server = self.store.named('weather')
        self.assertEqual((server['is_enabled'], server['added_by']), (False, 'import'))
        pump_until(lambda: server['id'] in self.page.rows)
        self.assertFalse(self.page.switches[server['id']].get_sensitive())
        self.assertEqual(self.holder.made, [])


# A file as Claude Code writes it, made up for the tests: a server over HTTP with a secret header, one over stdio with
# a value that looks secret, one whose working folder the engine refuses, and one that cannot be read.
IMPORTED = {'mcpServers': {
    'tracker': {'type': 'http', 'url': 'https://tracker.example/mcp',
                'headers': {'Authorization': 'Bearer page-7a1c', 'X-Team': 'blue'}},
    'weather': {'command': 'weather-mcp', 'args': ['--units', 'metric'], 'env': {'WEATHER_API_KEY': 'wk-page-5'}},
    'relative': {'command': 'relative-mcp', 'cwd': 'not/absolute'},
    'socket': {'type': 'ws', 'url': 'ws://localhost:9000'},
}}


class ImportExportTests(ServersPageCase):
    """Import (WP-157): what a file holds shown for the person to confirm, each value that looks secret offered as
    secret, and what cannot be read or is refused said by its name while the rest arrive; export of the list with no
    secret value."""

    def test_import_offers_secrets_to_confirm_and_says_what_did_not_arrive(self):
        taken = self.engine.add_server({'name': 'tracker', 'transport': 'http', 'url': 'https://other.example/mcp'})
        pump_until(lambda: taken['id'] in self.page.rows)
        view = self.page.offer_import(json.dumps(IMPORTED).encode('utf-8'), 'mcp.json')
        pump_until(lambda: view.dialog.get_mapped())
        found = {entry.source: (name.get_text(), sorted(secrets)) for entry, _switch, name, secrets in view.choices}
        self.assertEqual(found, {'tracker': ('tracker-2', [('headers', 'Authorization')]),
                                 'weather': ('weather', [('environment', 'WEATHER_API_KEY')]),
                                 'relative': ('relative', [])})
        self.assertEqual(self.group_of(view, 'tracker').get_description(),
                         'Imported as tracker-2: its own name is taken, or is not one Tureen can use.')
        choices = {entry.source: (switch, name, secrets) for entry, switch, name, secrets in view.choices}
        self.assertTrue(all(row.get_active() for _switch, _name, secrets in choices.values()
                            for row in secrets.values()))
        # The person keeps the weather key as plain text, renames the tracker, and confirms.
        choices['weather'][2][('environment', 'WEATHER_API_KEY')].set_active(False)
        choices['tracker'][1].set_text('tracker-work')
        view.import_button.emit('clicked')
        pump_until(lambda: self.page.import_view is None and self.page.outcome.get_visible()
                   and self.store.named('weather') is not None, timeout=WAIT)
        self.assertEqual(self.page.outcome.get_text().split('\n'), [
            'Servers imported: 2',
            'socket was not imported: Its type ws is not one Tureen can use.',
            'relative was not imported: The working folder is a full path, beginning with /.'])
        tracker, weather = self.store.named('tracker-work'), self.store.named('weather')
        self.assertEqual((tracker['headers'], tracker['is_enabled'], tracker['added_by'], tracker['added_ref']),
                         ({'Authorization': {'secret': True}, 'X-Team': 'blue'}, False, 'import', 'mcp.json'))
        self.assertEqual(self.keys.server_secrets, {(tracker['id'], 'headers', 'Authorization'): 'Bearer page-7a1c'})
        self.assertEqual((weather['environment'], weather['arguments'], weather['is_enabled']),
                         ({'WEATHER_API_KEY': 'wk-page-5'}, ['--units', 'metric'], False))
        self.assertEqual(self.store.tool_list(tracker['id']), [])
        pump_until(lambda: tracker['id'] in self.page.rows and weather['id'] in self.page.rows)
        self.assertEqual(self.subtitle(tracker['id']).split('\n')[0], 'Off')
        self.assertIsNone(self.store.named('relative'))

    def test_an_entry_left_out_does_not_arrive_and_a_file_that_cannot_be_read_is_said(self):
        view = self.page.offer_import(json.dumps(IMPORTED).encode('utf-8'), 'mcp.json')
        pump_until(lambda: view.dialog.get_mapped())
        for entry, switch, _name, _secrets in view.choices:
            switch.set_active(entry.source == 'weather')
        view.import_button.emit('clicked')
        pump_until(lambda: self.page.outcome.get_visible() and self.store.named('weather') is not None, timeout=WAIT)
        self.assertEqual([server['name'] for server in self.store.servers()], ['weather'])
        self.assertEqual(self.page.outcome.get_text().split('\n')[0], 'Servers imported: 1')
        self.assertIsNone(self.page.offer_import(b'{"mcpServers": ', 'broken.json'))
        self.assertEqual(self.page.notice.get_text(), 'This file is not JSON: line 1, column 16.')
        self.assertTrue(self.page.notice.get_visible())

    def test_export_leaves_secrets_out_and_reads_back_in_as_the_same_servers(self):
        self.engine.add_server({'name': 'tracker', 'transport': 'http', 'url': 'https://tracker.example/mcp',
                                'headers': {'Authorization': {'secret': 'Bearer export-3f'}, 'X-Team': 'blue'}})
        self.engine.add_server({'name': 'notes', 'transport': 'stdio', 'command': 'notes-server',
                                'arguments': ['--root', '/srv'], 'environment': {'NOTES_MODE': 'read'}})
        pump_until(lambda: len(self.page.servers) == 2 and self.page.export_row.get_sensitive())
        written: list = []
        self.page.export(written.append)
        pump_until(lambda: written)
        self.assertNotIn('Bearer export-3f', written[0])
        self.assertEqual(json.loads(written[0]), {'mcpServers': {
            'notes': {'command': 'notes-server', 'args': ['--root', '/srv'], 'env': {'NOTES_MODE': 'read'}},
            'tracker': {'type': 'http', 'url': 'https://tracker.example/mcp',
                        'headers': {'Authorization': mcp_import.SECRET_PLACEHOLDER, 'X-Team': 'blue'}}}})
        self.page.exported()
        self.assertEqual(self.page.outcome.get_text(), 'Servers exported, their secret values left out.')
        entries, unread = mcp_import.read(written[0].encode('utf-8'))
        self.assertEqual(unread, [])
        self.assertEqual({entry.name: entry.fields for entry in entries}, {
            'notes': {'transport': 'stdio', 'command': 'notes-server', 'arguments': ['--root', '/srv'],
                      'environment': {'NOTES_MODE': 'read'}, 'workingFolder': None, 'isEnabled': False},
            'tracker': {'transport': 'http', 'url': 'https://tracker.example/mcp', 'headers': {'X-Team': 'blue'},
                        'isEnabled': False}})


if __name__ == '__main__':
    unittest.main()
