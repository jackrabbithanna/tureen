"""Preferences' MCP servers page (step 6, WP-156), against the scripted server (`mcp_server_script.py`), over an engine
in process with a holder of connections of the test's own attached, as the daemon attaches its own: a server added,
tested and saved, its tools listed and accepted; a changed description shown beside the one accepted, and accepted;
a failed start in words; a secret hidden once saved; the warning before a change of command removes what the server
earned (S21); the Flatpak's words, with the sandbox check faked; a test cancelled; the log read from a row; a tool
switched off kept off by Accept All and by a saved test; a marked tool turned on by its switch; a server removed, and
one that offers no tools; and a connection that drops by itself shown failed with no other change.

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
from src import drafts, flatpak
from src.app_context import AppContext
from src.mcp import client
from src.preferences import PreferencesDialog
from src.widgets.mcp_servers import McpServers, ServerEditor
from test_mcp_client_forms import tool
from test_mcp_client_stdio import ENDING, LIFE, SCRIPT, STARTED, gone
from test_ui import pump_until

WAIT = 60.0
READ_ONLY = {'readOnlyHint': True}
TOOLS = [tool('echo', 'Says it back.', annotations=READ_ONLY), tool('change', 'Changes something.')]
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

    def trial(self, server, secrets=None):
        made = super().trial(server, secrets)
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
        self.assertEqual(editor.switches.switches['echo'].get_subtitle(), 'Says it back.')
        # A tool switched off leaves the registry; its own level is kept.
        editor.switches.switches['change'].set_active(False)
        pump_until(lambda: self.registered() == ['scripted__echo'])
        self.assertEqual([(row['tool'], row['is_enabled']) for row in self.store.tool_switches(server['id'])],
                         [('change', False)])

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
                                                      'is_enabled': False}).result(5)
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

if __name__ == '__main__':
    unittest.main()
