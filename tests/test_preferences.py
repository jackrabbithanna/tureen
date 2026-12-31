"""Preferences: rows built from descriptors, the default host row, the Tools page with the remembered answers to
approvals, the MCP clients page with HTTP's rows and its token, and how the dialog is opened."""
import os
import tempfile
import threading
import time
import unittest
import uuid
import xml.etree.ElementTree as ET
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from host_kit import MemoryKeys, with_engine
from src.credentials import CredentialError
from src.engine import attach
from src.engine.errors import CredentialRefusedError
from src.mcp.http_token import HttpToken
from src import drafts
from src.app_context import AppContext
from src import tool_run
from src.engine import events as ev
from src.engine import records as rec
from src.engine.client import EngineClient
from src.engine.settings import SettingCalls
from src.host_manager import HostEditDialog, HostManagerDialog
from src.main import TureenApplication
from src import flatpak
from src.preferences import (McpRulesList, ModelRow, PreferencesDialog, QuickAskKeyRow, QuickAskShortcutRow, RolesList,
                             RulesList)
from src import global_shortcut
from src.settings_store import BUILTIN_ROLES
from src.runtime import Runtime
from src import search_reader, settings_policy, settings_registry
from src.settings_descriptors import Descriptor, Group, Page, Registry
from src.settings_registry import (DELEGATING_INSTRUCTIONS, LATER_TASK_INSTRUCTIONS, MCP_COLLECTIONS, MCP_TOOLS,
                                   OWN_INSTRUCTIONS, OWN_INSTRUCTIONS_BYTES, PLANNING_INSTRUCTIONS, SUMMARY_INSTRUCTIONS)
from src.tools import RISKS
from src.widgets import setting_rows
from src.widgets import mcp_clients
from src.tools.diagram import client_tools
from src.tools.registry import CLIENTS
from src.widgets.mcp_clients import McpCollections, McpHttp, McpModels, McpTools
from src.widgets.own_instructions import AgentWords, OwnInstructions
from src.widgets.session_guards import RISK_ASKING
from src.widgets.setting_rows import SettingRow
from src.window import TureenWindow
from provider_fixture import provider_patch
from test_run_derived import Run, user
from test_tureen_tools import add_collection
from test_ui import pump_until
from tool_kit import kit_tools
import window_modes
import notify_service

ROOT = Path(__file__).resolve().parents[1]
GROUP = Group('test', Page('test', lambda: 'Test page'), lambda: 'Test group')


def _shown(key, kind, default, label, **more):
    return Descriptor(key, kind, default, label=lambda: label, help=lambda: f'Help for {label}', group=GROUP,
                      shown=True, imports='confirm', **more)


# One shown descriptor of each kind a row is built for, a policy one, nullable ones, a per-profile one, and some
# that are declared but not shown.
SHOWN = (
    _shown('t.switch', 'switch', False, 'A switch'),
    _shown('t.number', 'number', 5, 'A number', integer=True, minimum=1, maximum=10),
    _shown('t.text', 'text', 'hello', 'A text'),
    _shown('t.choice', 'choice', 'b', 'A choice', choices=('a', 'b', 'c'), choice_labels=lambda: ('Alpha', 'Beta', 'Gamma'),
           profile_defaults={'tab': 'c'}, per_profile=True, tighter='later'),
    _shown('t.budget', 'number', None, 'A budget', minimum=0, nullable=True, tighter='smaller'),
    _shown('t.note', 'text', None, 'A note', nullable=True),
)
HIDDEN = (
    Descriptor('t.hidden', 'switch', False, label=lambda: 'Placed but not shown', group=GROUP, imports='confirm'),
    Descriptor('t.unplaced', 'number', 3, label=lambda: 'Not placed', imports='confirm'),
    Descriptor('t.model', 'model', None, nullable=True, label=lambda: 'A model', group=GROUP, imports='confirm'),
)


def titles(widget):
    """The titles of the rows inside `widget`."""
    found = []
    child = widget.get_first_child()
    while child is not None:
        if isinstance(child, Adw.PreferencesRow):
            found.append(child.get_title())
        found.extend(titles(child))
        child = child.get_next_sibling()
    return found


def label_texts(widget):
    """What the labels inside `widget` show, in order."""
    found = []
    child = widget.get_first_child()
    while child is not None:
        if isinstance(child, Gtk.Label):
            found.append(child.get_text())
        found.extend(label_texts(child))
        child = child.get_next_sibling()
    return found


def strings(dropdown):
    model = dropdown.get_model()
    return [model.get_string(i) for i in range(model.get_n_items())]


def pick(picker, host, model):
    """Choose `host` (its name) and its `model` in a role's picker, as a person does: the host, then the model once
    its list has come."""
    pump_until(lambda: host in strings(picker.hosts))
    picker.hosts.set_selected(strings(picker.hosts).index(host))
    pump_until(lambda: model in strings(picker.models))
    picker.models.set_selected(strings(picker.models).index(model))


def groups(widget):
    """The titles of the groups inside `widget`, in order."""
    found = []
    child = widget.get_first_child()
    while child is not None:
        if isinstance(child, Adw.PreferencesGroup) and child.get_title():  # the dialog's search has one untitled
            found.append(child.get_title())
        found.extend(groups(child))
        child = child.get_next_sibling()
    return found


def button(widget, label):
    """The button labelled `label` inside `widget`."""
    child = widget.get_first_child()
    while child is not None:
        if isinstance(child, Gtk.Button) and child.get_label() == label:
            return child
        found = button(child, label)
        if found is not None:
            return found
        child = child.get_next_sibling()
    return None


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK smoke tests require a display')
class SettingRowTests(unittest.TestCase):
    def setUp(self):
        self.prepare()
        window_modes.connect(self)
        self.make_views()

    def prepare(self):
        self.temp = tempfile.TemporaryDirectory()
        self.context = AppContext(self.temp.name, credentials=MemoryKeys())
        with_engine(self.context)
        self.storage = self.context.storage
        self.settings = self.storage.db.settings
        self.settings.registry = Registry(SHOWN, HIDDEN)
        self.addCleanup(self.cleanup)

    def make_views(self):
        self.window = Adw.Window()
        self.window.set_content(Gtk.Box())
        self.window.present()
        self.dialog = PreferencesDialog(self.context, registry=self.settings.registry)
        self.dialog.present(self.window)
        pump_until(lambda: self.dialog.get_mapped() and self.dialog.loaded)

    def cleanup(self):
        if hasattr(self, 'dialog'):
            self.dialog.force_close()
        self.settle()
        if hasattr(self, 'window'):
            self.window.destroy()
        self.context.shutdown(wait=True)
        self.temp.cleanup()

    def settle(self):
        pump_until(lambda: self.context.services.idle and self.storage.writer.idle
                   and not self.storage.pending_callbacks and not drafts.writing())

    def shows(self, predicate):
        """Wait for what a row shows of a stored value: it follows the engine's notice, which comes after the
        write and from a thread `settle` knows nothing of."""
        pump_until(predicate)

    def row(self, key):
        return self.dialog.setting_rows[key]

    def stored(self, key):
        return {row['profile']: row['value'] for row in self.settings.rows(key)}

    def apply(self, row, text):
        """Type into an entry row and press Enter, as a user does: the row applies only what was typed in it."""
        row.grab_focus()
        row.set_text(text)
        row.get_delegate().emit('activate')
        self.settle()

    def test_only_shown_descriptors_have_rows_and_each_shows_its_default(self):
        self.assertEqual(list(self.dialog.setting_rows), [d.key for d in SHOWN])
        shown = titles(self.dialog)
        for label in ('Placed but not shown', 'Not placed', 'A model'):
            self.assertNotIn(label, shown)
        for label in ('Default Host', 'A switch', 'A number', 'A text', 'A choice', 'A budget', 'A note'):
            self.assertIn(label, shown)
        kinds = {'t.switch': Adw.SwitchRow, 't.number': Adw.SpinRow, 't.text': Adw.EntryRow, 't.choice': Adw.ComboRow,
                 't.budget': Adw.EntryRow, 't.note': Adw.EntryRow}
        for key, kind in kinds.items():
            with self.subTest(key=key):
                self.assertIsInstance(self.row(key).row, kind)
                self.assertFalse(self.row(key).reset.get_visible())
        self.assertEqual(self.row('t.switch').row.get_subtitle(), 'Help for A switch')
        self.assertFalse(self.row('t.switch').row.get_active())
        self.assertEqual(self.row('t.number').row.get_value(), 5)
        self.assertEqual(self.row('t.text').row.get_text(), 'hello')
        self.assertEqual(self.row('t.budget').row.get_text(), '')
        choice = self.row('t.choice').row
        self.assertEqual([choice.get_model().get_string(i) for i in range(3)], ['Alpha', 'Beta', 'Gamma'])
        # The `tab` profile's own default.
        self.assertEqual(choice.get_selected(), 2)
        self.assertEqual(self.settings.rows(), [])

    def test_a_model_setting_has_no_row_without_its_picker(self):
        with self.assertRaisesRegex(ValueError, 'no row for a model'):
            SettingRow(self.context.engine, self.context.services.control.submit, self.settings.registry.get('t.model'))

    def test_a_switch_and_a_choice_are_written_at_once(self):
        self.row('t.switch').row.set_active(True)
        self.settle()
        self.assertEqual(self.stored('t.switch'), {'': True})
        self.assertEqual(self.settings.rows('t.switch')[0]['set_by'], 'preferences')
        self.shows(lambda: self.row('t.switch').reset.get_visible())
        self.row('t.choice').row.set_selected(0)
        self.settle()
        self.assertEqual(self.stored('t.choice'), {'': 'a'})

    def test_text_is_written_when_applied_not_as_it_is_typed(self):
        row = self.row('t.text').row
        row.grab_focus()
        for text in ('w', 'wo', 'world'):
            row.set_text(text)
            self.settle()
        self.assertEqual(self.stored('t.text'), {})
        row.get_delegate().emit('activate')
        self.settle()
        self.assertEqual(self.stored('t.text'), {'': 'world'})
        self.shows(lambda: self.row('t.text').reset.get_visible())

    def test_a_spin_row_writes_once_its_edit_has_settled(self):
        changes = []
        self.addCleanup(self.settings.subscribe(changes.append))
        row = self.row('t.number').row
        for value in (6, 7, 8):
            row.set_value(value)
            self.settle()
        self.assertEqual(self.stored('t.number'), {})
        pump_until(lambda: self.stored('t.number'), timeout=setting_rows.SETTLE_MS / 1000 + 2)
        self.settle()
        self.assertEqual(self.stored('t.number'), {'': 8})
        self.assertEqual(len(changes), 1)
        # Closing the dialog writes an edit that has not settled.
        row.set_value(9)
        self.dialog.force_close()
        self.settle()
        self.assertEqual(self.stored('t.number'), {'': 9})

    def calls(self, row, **calls):
        """The row's engine, but for `calls`."""
        row.engine = SimpleNamespace(**dict({name: getattr(row.engine, name) for name in ('set_setting', 'clear_setting')},
                                            **calls))

    def test_writes_are_made_one_after_another_in_the_order_made(self):
        made, entered, release = [], threading.Event(), threading.Event()
        self.addCleanup(release.set)
        switch, choice = self.row('t.switch'), self.row('t.choice')
        real = switch.engine.set_setting

        def set_setting(params):
            made.append(params['key'])
            if params['key'] == 't.switch':
                entered.set()
                release.wait(10)
            return real(params)
        for row in (switch, choice):
            self.calls(row, set_setting=set_setting)
        switch.row.set_active(True)
        self.assertTrue(entered.wait(5))
        choice.row.set_selected(0)
        until = time.monotonic() + 0.5
        while time.monotonic() < until:
            GLib.MainContext.default().iteration(False)
        self.assertEqual(made, ['t.switch'])  # the second waits for the first
        release.set()
        self.settle()
        self.assertEqual(made, ['t.switch', 't.choice'])
        self.assertEqual((self.stored('t.switch'), self.stored('t.choice')), ({'': True}, {'': 'a'}))

    def test_a_write_that_fails_for_any_reason_is_shown_on_the_row(self):
        switch = self.row('t.switch')

        def lost(params):
            raise OSError('The connection to the engine was lost.')
        self.calls(switch, set_setting=lost)
        switch.row.set_active(True)
        self.settle()
        pump_until(lambda: switch.error is not None)
        self.assertEqual(switch.error, 'The connection to the engine was lost.')
        self.assertEqual(self.stored('t.switch'), {})

    def test_settings_that_cannot_be_read_say_so_and_can_still_be_set(self):
        self.dialog.force_close()
        self.settle()
        lost = OSError('The connection to the engine was lost.')
        with patch.object(SettingCalls, 'get_settings', side_effect=lost), \
                patch.object(EngineClient, 'get_settings', side_effect=lost):
            self.dialog = PreferencesDialog(self.context, registry=self.settings.registry)
            self.dialog.present(self.window)
            switch = self.row('t.switch')
            pump_until(lambda: switch.error is not None)
        self.assertEqual(switch.error, 'The connection to the engine was lost.')
        self.assertTrue(switch.row.get_sensitive())
        switch.row.set_active(True)
        self.settle()
        self.assertEqual(self.stored('t.switch'), {'': True})

    def test_a_setting_the_service_does_not_know_marks_its_row_alone(self):
        words = 'The background service that is running does not know this setting.'
        new = tuple(_shown(key, 'text', '', 'A newer one') for key in ('t.newer', 't.newest'))
        for count in (1, 2):
            with self.subTest(unknown=count):
                self.dialog.force_close()
                self.settle()
                # The engine's registry has none of `new`: it refuses each read that names one, as an older build does.
                self.dialog = PreferencesDialog(self.context, registry=Registry(new[:count], SHOWN, HIDDEN))
                self.dialog.present(self.window)
                known = [self.row(descriptor.key) for descriptor in SHOWN]
                unknown = [self.row(descriptor.key) for descriptor in new[:count]]
                pump_until(lambda: all(row.loaded for row in known) and all(row.error for row in unknown))
                self.assertEqual([row.error for row in unknown], [words] * count)
                self.assertEqual([row.error for row in known], [None] * len(known))
                self.assertEqual(self.row('t.number').row.get_value(), 5)

    def test_a_value_told_meanwhile_leaves_an_edit_that_has_not_settled(self):
        number = self.row('t.number')
        with patch.object(setting_rows, 'SETTLE_MS', 5000):
            number.row.set_value(8)
        self.storage.submit(self.settings.set, 't.number', 3, set_by='command')
        self.settle()
        pump_until(lambda: number.reset.get_visible())
        self.assertEqual(number.row.get_value(), 8)
        number.flush()
        self.settle()
        pump_until(lambda: self.stored('t.number') == {'': 8})

    def test_a_refused_value_is_shown_on_the_row_and_the_stored_value_stays(self):
        budget = self.row('t.budget')
        self.apply(budget.row, '3.5')
        self.assertEqual(self.stored('t.budget'), {'': 3.5})
        for text, message in (('abc', 't.budget must be a number.'), ('-1', 't.budget must be at least 0.')):
            with self.subTest(text=text):
                self.apply(budget.row, text)
                self.assertEqual(budget.error, message)
                self.assertTrue(budget.row.has_css_class('error'))
                self.assertEqual(self.stored('t.budget'), {'': 3.5})
        self.apply(budget.row, '4')
        self.assertIsNone(budget.error)
        self.assertFalse(budget.row.has_css_class('error'))
        self.assertEqual(self.stored('t.budget'), {'': 4})

    def test_the_stores_refusal_is_shown_and_the_writer_keeps_running(self):
        # The store's own registry has changed under the row: the row's check passes, the store's refuses.
        stricter = tuple(Descriptor(d.key, 'number', 5, integer=True, minimum=1, maximum=6, label=d.label,
                                    group=GROUP, shown=True, imports='confirm') if d.key == 't.number' else d
                         for d in SHOWN)
        self.settings.registry = Registry(stricter, HIDDEN)
        number = self.row('t.number')
        number.row.set_value(8)
        number.flush()
        self.settle()
        pump_until(lambda: number.error is not None)  # the refusal comes back from the call's own thread
        self.assertEqual(number.error, 't.number must be at most 6.')
        self.assertEqual(number.row.get_subtitle(), 't.number must be at most 6.')
        self.assertIsNone(self.storage.writer.error)
        self.assertEqual(self.stored('t.number'), {})

    def test_reset_returns_to_the_default(self):
        switch = self.row('t.switch')
        switch.row.set_active(True)
        self.settle()
        switch.reset.emit('clicked')
        self.settle()
        self.assertEqual(self.stored('t.switch'), {})
        self.shows(lambda: not switch.row.get_active() and not switch.reset.get_visible())
        number = self.row('t.number')
        number.row.set_value(2)
        number.flush()
        self.settle()
        number.reset.emit('clicked')
        self.settle()
        self.shows(lambda: number.row.get_value() == 5)
        self.assertEqual(self.stored('t.number'), {})

    def test_a_change_made_elsewhere_updates_the_row_until_the_dialog_closes(self):
        subscribers = len(self.context.directory._listeners['settings'])
        text = self.row('t.text')
        self.storage.submit(self.settings.set, 't.text', 'outside', set_by='command')
        self.settle()
        pump_until(lambda: text.row.get_text() == 'outside')
        self.assertTrue(text.reset.get_visible())
        self.storage.submit(self.settings.clear, 't.text')
        pump_until(lambda: text.row.get_text() == 'hello' and not text.reset.get_visible())
        self.dialog.force_close()
        # The dialog's and the Folders page's folder list's (which follows `agent.network_ports`, WP-192).
        self.assertEqual(len(self.context.directory._listeners['settings']), subscribers - 2)
        self.storage.submit(self.settings.set, 't.text', 'after', set_by='command')
        self.settle()
        self.assertEqual(text.row.get_text(), 'hello')

    def test_a_per_profile_setting_is_edited_for_every_profile(self):
        self.storage.submit(self.settings.set, 't.choice', 'a', profile='tab', set_by='command')
        self.settle()
        choice = self.row('t.choice').row
        choice.set_selected(1)
        self.settle()
        self.assertEqual(self.stored('t.choice'), {'': 'b', 'tab': 'a'})
        self.assertEqual(self.settings.resolve('t.choice', 'cli').value, 'b')
        self.assertEqual(self.settings.resolve('t.choice', 'tab').value, 'a')
        self.assertEqual(choice.get_selected(), 1)

    def test_choosing_a_host_removed_meanwhile_keeps_the_default(self):
        first = self.storage.get_all_hosts()[0]
        other = self.storage.add_host('Other', 'http://other:11434', False)
        row = self.dialog.column_rows[0]
        self.context.directory.load()  # the host the store was given straight, as its notice brings it
        row.refresh()
        self.storage.delete_host(other['id'])
        row.row.set_selected(1)
        self.settle()
        self.assertTrue(self.storage.get_host(first['id'])['default'])
        self.assertEqual([self.names(row)], [[first['name']]])

    def names(self, row):
        model = row.row.get_model()
        return [model.get_string(i) for i in range(model.get_n_items())]

    def test_a_nullable_number_or_text_can_be_emptied(self):
        budget, note = self.row('t.budget'), self.row('t.note')
        self.apply(budget.row, '2')
        self.apply(note.row, 'Remember')
        self.assertEqual((self.stored('t.budget'), self.stored('t.note')), ({'': 2}, {'': 'Remember'}))
        self.apply(budget.row, '')
        self.apply(note.row, '')
        self.assertEqual((self.stored('t.budget'), self.stored('t.note')), ({'': None}, {'': None}))
        self.shows(lambda: budget.reset.get_visible() and note.reset.get_visible())


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK smoke tests require a display')
class PreferencesWindowTests(unittest.TestCase):
    def setUp(self):
        self.prepare()
        window_modes.connect(self)
        self.make_views()

    def prepare(self):
        self.temp = tempfile.TemporaryDirectory()
        self.runtime = Runtime(self.temp.name).start()
        self.context = self.runtime.context
        self.storage = self.context.storage
        self.kit = {tool.name: tool for tool in kit_tools()}
        self.context.tools.register('kit', self.kit.values())
        self.stack = ExitStack()
        for name, value in [('list_models', ['test']), ('show_model', {'capabilities': ['completion']}),
                            ('list_decision_models', []), ('list_image_models', [])]:
            self.stack.enter_context(provider_patch(name, return_value=value))
        self.app = TureenApplication('0.0.0')
        self.app.set_application_id('io.github.jackrabbithanna.Tureen.Test' + uuid.uuid4().hex)
        self.app.set_flags(Gio.ApplicationFlags.NON_UNIQUE)
        self.app.register(None)
        self.addCleanup(self.cleanup)

    def make_views(self):
        self.window = TureenWindow(application=self.app, context=self.runtime.window_context())
        self.window.present()
        pump_until(lambda: self.window.get_mapped() and self.context.services.idle)

    def cleanup(self):
        for tab in self.window.tabs():
            tab.draft.close(discard=True)
            tab.chat_input.cancel_fetches()
        pump_until(lambda: self.context.services.idle and self.storage.writer.idle and not self.storage.pending_callbacks
                   and not drafts.writing())
        self.runtime.stop()
        self.window.destroy()
        self.stack.close()
        self.temp.cleanup()

    def settle(self):
        pump_until(lambda: self.context.services.idle and self.storage.writer.idle and not self.storage.pending_callbacks
                   and not drafts.writing())

    def open(self):
        self.window.lookup_action('preferences').activate(None)
        dialog = self.window.get_visible_dialog()
        self.assertIsInstance(dialog, PreferencesDialog)
        return dialog

    def default_row(self, dialog):
        return dialog.column_rows[0]

    def names(self, row):
        model = row.row.get_model()
        return [model.get_string(i) for i in range(model.get_n_items())]

    def test_the_action_opens_one_dialog_and_closing_it_leaves_nothing(self):
        subscribers = len(self.context.directory._listeners['settings'])
        dialog = self.open()
        self.window.lookup_action('preferences').activate(None)
        self.assertEqual(self.window.get_dialogs().get_n_items(), 1)
        self.assertIs(self.window.preferences, dialog)
        # The dialog's, the two models' rows (WP-209), quick ask's key's (WP-211), the MCP clients page's tool
        # switches', the instructions for every agent (WP-373), the texts an agent is given (WP-431), collections' (WP-361), agents' (WP-360) and HTTP's, and the Folders page's mode and folder list (which reads the folders again when
        # `agent.network_ports` changes, WP-192).
        self.assertEqual(len(self.context.directory._listeners['settings']), subscribers + 12)
        # What the app reads: the General page with the default host and the models, and the Tools page with the
        # built-in roles' models and the policy.
        roles = next(row for row in dialog.column_rows if isinstance(row, RolesList))
        offered = next(row for row in dialog.column_rows if isinstance(row, McpTools))
        models = next(row for row in dialog.column_rows if isinstance(row, McpModels))
        pump_until(lambda: roles.loaded and offered.loaded and models.loaded and dialog.loaded)
        asking = ['Paid hosts', 'Reading', 'Writing files', 'Running commands', 'Network access']
        # The MCP clients page: a switch for each tool, each host's every model, and the `mcp` profile's own rows.
        self.maxDiff = None
        self.assertEqual(titles(dialog), ['Default Host', 'Default model', 'Quick ask model',
                                          'To open quick ask with a key, add a custom shortcut in GNOME Settings, '
                                          'under Keyboard → View and Customize Shortcuts → Custom Shortcuts, with '
                                          'this command:', 'Quick ask shortcut',
                                          'A run waits for an answer', 'A run finished',
                                          'A reply finished', 'An agent sends a message', 'Show sessions in desktop search', 'Include message text',
                                          'Record commands', 'Keep activity for (days)',
                                          # The settings file (WP-229): its export, its import, and the imports
                                          # that wait, a row hidden while none does.
                                          'Export Settings', 'Import Settings', '0 imports wait for confirmation',
                                          *[name for name, _kind in BUILTIN_ROLES],
                                          # The texts an agent is given (WP-431): each a row that unfolds, whose title is
                                          # also that of the row it is headed by.
                                          *(title for title in ('Planning', 'Delegating', 'A Later Task', 'Summarising')
                                            for _row in range(2)), *asking,
                                          # A limit that may be unlimited has its warning's row under it, with
                                          # no title (WP-325).
                                          'Web search by the host', 'Project plans', 'Approval wait (seconds)', 'Plan first',
                                          # The limits, in their five groups (WP-328).
                                          'Maximum turns', '', 'Maximum tool calls', '', 'Tool calls at once',
                                          'Agents at once', 'Rounds of tool calls in a chat', '', 'Cost budget',
                                          'Run time limit', 'Host web searches in one request',
                                          'Commands left running in a run',
                                          'Maximum reply length (tokens)', 'Automatic reply share of the context (%)',
                                          'Automatic reply at most (tokens)', 'Assumed Context Size (tokens)',
                                          'Nearly full at this share of the context (%)',
                                          'Tool result share of the context (%)', 'Maximum tool result (tokens)',
                                          'Reading tools’ result (times a tool result)',
                                          'Skill list share of the context (%)', 'Project instructions at most (KiB)',
                                          'Autocompact in agents’ runs', 'Autocompact in chats',
                                          'Model for Compact', 'Recent work kept word for word (%)',
                                          'Memory',  # the Memory page's switch (WP-375); there is no note
                                          *[tool['title'] for tool in offered.tools],
                                          *[host['name'] for host in self.context.directory.hosts],
                                          *asking, 'Maximum tool calls', '', 'Cost budget', 'MCP over HTTP',
                                          'Port for MCP over HTTP', 'Status', 'Token', 'Make a New Token',
                                          'Client Configuration',
                                          # The MCP servers page: no server kept, its add row and time limits.
                                          'Add Server', 'Import Servers', 'Export Servers', 'Time for an MCP server to start (seconds)',
                                          'Time for an outside tool call (seconds)',
                                          'Close an idle MCP server after (seconds)',
                                          # The Folders page: where commands run, not known with no daemon, the
                                          # settings of commands, Add Folder, and the files that hold secrets.
                                          'Not Known Yet', 'Contain commands', 'Hide the home folder from commands',
                                          'Ports commands may connect to', 'Time for a command (seconds)', 'Longest time for a command (seconds)',
                                          'Add Folder…', 'Files that hold secrets'])
        self.assertEqual(groups(dialog), [*TOOLS_GROUPS, *MCP_GROUPS, *SERVERS_GROUPS, *FOLDERS_GROUPS])
        page = dialog.get_visible_page()
        self.assertEqual((page.get_name(), page.get_title()), ('general', 'General'))
        dialog.close()
        pump_until(lambda: self.window.preferences is None)
        self.assertEqual(len(self.context.directory._listeners['settings']), subscribers)
        self.assertEqual(self.window.get_dialogs().get_n_items(), 0)

    def rules(self, dialog):
        return next(row for row in dialog.column_rows if isinstance(row, RulesList))

    def words(self, rules):
        return [row.get_title() for row in rules.rows.values()]

    def test_a_rule_another_client_s_answer_makes_appears_and_is_removed_here(self):
        dialog = self.open()
        rules = self.rules(dialog)
        pump_until(lambda: rules.loaded)
        self.assertEqual(self.words(rules), [])
        # Another client of the engine, not the window's, runs a tool that asks, and answers Always Allow.
        engine = getattr(self.runtime.engine, 'inner', self.runtime.engine)
        task = engine.send(tool_run.send_params('kit_network', {'url': 'https://example.org'}))

        def state():
            return engine.get_task({'id': task['id']})['status']['state']
        pump_until(lambda: state() == rec.AUTH_REQUIRED)
        item, = self.storage.db.runs.read_events(task['id'])[-1]['event']['outcome']['interrupts']
        entry = ev.resume_entry(item['id'], payload={'optionId': 'allow_always'})
        engine.send(rec.send_params(rec.resume_message(str(uuid.uuid4()), task['id'], [entry])))
        pump_until(lambda: self.words(rules) == ['Always allow Fetch'])
        pump_until(lambda: state() == rec.COMPLETED)
        rule, = self.storage.db.rules.rules()
        self.assertEqual((rule['tool'], rule['added_by'], rule['added_ref']), ('kit_network', 'approval', task['id']))
        # Removed here: gone from the store and from the list.
        rules.buttons[str(rule['id'])].emit('clicked')
        pump_until(lambda: self.words(rules) == [])
        self.assertEqual(self.storage.db.rules.rules(), [])
        self.assertEqual(rules.placeholder.get_label(), 'No remembered rules')
        # The run's session notices came before the rule's: the window reads its sessions again after a pause, which
        # is let end before the test does.
        pump_until(lambda: not self.window.link._reload_source and self.context.services.idle)
        dialog.force_close()

    def test_a_host_removed_takes_its_rules_from_the_list(self):
        other = self.storage.add_host('Other', 'http://other:11434', False)
        pump_until(lambda: self.context.directory.host(other['id']) is not None)
        self.storage.submit(self.storage.db.rules.add, 'tool', 'allow', tool='generate_text', host_id=other['id'],
                            model='tiny')
        self.settle()
        dialog = self.open()
        rules = self.rules(dialog)
        pump_until(lambda: self.words(rules) == ['Always allow Generate Text to use tiny on Other'])
        # Removing a host removes its rules and tells only the hosts' notice: the list reads again on it.
        self.storage.delete_host(other['id'])
        pump_until(lambda: self.words(rules) == [])
        dialog.force_close()

    def test_the_accelerator_menu_item_and_shortcut(self):
        self.assertEqual(self.app.get_accels_for_action('win.preferences'), ['<Control>comma'])
        tree = ET.parse(ROOT / 'src/window.ui')
        section = next(s for s in tree.iter('section')
                       if any(a.text == 'app.shortcuts' for a in s.iter('attribute')))
        actions = [item.find("attribute[@name='action']").text for item in section.iter('item')]
        self.assertEqual(actions[-3:], ['win.preferences', 'app.shortcuts', 'app.about'])
        shortcuts = Gtk.Builder.new_from_file(str(ROOT / 'src/shortcuts-dialog.ui'))
        item = next(o for o in shortcuts.get_objects()
                    if isinstance(o, Adw.ShortcutsItem) and o.get_action_name() == 'win.preferences')
        self.assertEqual(item.get_title(), 'Preferences')

    def test_the_default_host_row_is_in_step_with_the_host_manager(self):
        first = self.storage.get_all_hosts()[0]
        other = self.storage.add_host('Other', 'http://other:11434', False)
        pump_until(lambda: self.context.directory.host(other['id']) is not None)  # by the store's notice
        self.settle()
        manager = HostManagerDialog(self.context)
        manager.present(self.window)
        dialog = self.open()
        row = self.default_row(dialog)
        self.assertEqual(self.names(row), [first['name'], 'Other'])
        self.assertEqual(row.row.get_selected(), 0)
        # Chosen here: stored, shown in the host manager, and the host a new tab starts with.
        row.row.set_selected(1)
        self.settle()
        self.assertTrue(self.storage.get_host(other['id'])['default'])
        self.assertFalse(self.storage.get_host(first['id'])['default'])
        subtitles = {r.get_title(): r.get_subtitle() for r in manager.host_rows}
        self.assertIn('Default', subtitles['Other'])
        self.assertNotIn('Default', subtitles[first['name']])
        self.window.new_chat_tab()
        tab = self.window.tabs()[-1]
        self.assertEqual(tab.options_panel.get_selected_host()['id'], other['id'])
        # A host added in the host manager as the default.
        manager.show_edit_dialog()
        edit = next(d for d in [self.window.get_dialogs().get_item(i) for i in range(self.window.get_dialogs().get_n_items())]
                    if isinstance(d, HostEditDialog))
        edit.name_entry.set_text('Third')
        edit.hostname_entry.set_text('http://third:11434')
        edit.default_check.set_active(True)
        edit.save_button.emit('clicked')
        pump_until(lambda: 'Third' in self.names(row))
        self.assertEqual(self.names(row)[row.row.get_selected()], 'Third')
        # A host removed in the host manager.
        target = next(r for r in manager.host_rows if r.get_title() == 'Other')
        host = next(h for h in self.storage.get_all_hosts() if h['name'] == 'Other')
        manager.on_delete_clicked(None, host, target)
        confirm = self.window.get_visible_dialog()
        self.assertIsInstance(confirm, Adw.AlertDialog)
        button(confirm, 'Delete').emit('clicked')
        pump_until(lambda: 'Other' not in self.names(row))
        self.assertEqual(self.names(row)[row.row.get_selected()], 'Third')
        dialog.force_close()
        manager.force_close()


# What a remembered rule's row says of when it was made and used.
WHEN = r'\d{4}-\d{2}-\d{2} \d{2}:\d{2}'
# The groups of the General and Tools pages and the Memory page (WP-375; its own tests are `test_memory_page`), then the MCP clients page's.
TOOLS_GROUPS = ['Hosts', 'Models', 'Notifications', 'Desktop Search', 'Command Line', 'Settings File',
                'Roles', 'Your Instructions', 'Instructions for Agents', 'When to Ask', 'Run Limits', 'Reply Limits', 'Tool Result Limits',
                'Skill and Instruction Limits', 'Compact Limits', 'Rules', 'Notes']
MCP_GROUPS = ['Tools', 'Models', 'Collections', 'Agents', 'When to Ask', 'Limits', 'Rules', 'HTTP']
# The MCP servers page's (WP-156; its own tests are `test_mcp_servers_page`).
SERVERS_GROUPS = ['Servers', 'Time Limits']
# The Folders page's (WP-183; its own tests are `test_agent_folders_page`).
FOLDERS_GROUPS = ['Commands', 'Granted Folders', 'Command Rules', 'Files']
ASKING_WORDS = ['Allow Without Asking', 'Ask Once per Run', 'Ask Every Time']


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK smoke tests require a display')
class PageCase(unittest.TestCase):
    """The dialog with the application's own descriptors, the kit's tools registered, and no window."""

    def setUp(self):
        self.prepare()
        window_modes.connect(self)
        self.make_views()

    def prepare(self):
        self.temp = tempfile.TemporaryDirectory()
        self.context = AppContext(self.temp.name, credentials=MemoryKeys())
        with_engine(self.context)
        self.kit = {tool.name: tool for tool in kit_tools()}
        self.context.tools.register('kit', self.kit.values())
        self.storage = self.context.storage
        self.settings = self.storage.db.settings
        self.host = self.storage.get_all_hosts()[0]
        self.addCleanup(self.cleanup)

    def make_views(self):
        self.window = Adw.Window()
        self.window.set_content(Gtk.Box())
        self.window.present()
        self.open()

    def open(self):
        self.dialog = PreferencesDialog(self.context)
        self.dialog.present(self.window)
        pump_until(lambda: self.dialog.get_mapped() and self.dialog.loaded and self.rules().loaded)

    def cleanup(self):
        if hasattr(self, 'dialog'):
            self.dialog.force_close()
        self.settle()
        if hasattr(self, 'window'):
            self.window.destroy()
        self.context.shutdown(wait=True)
        self.temp.cleanup()

    def settle(self):
        pump_until(lambda: self.context.services.idle and self.storage.writer.idle
                   and not self.storage.pending_callbacks and not drafts.writing())

    def row(self, key):
        return self.dialog.setting_rows[key]

    def stored(self, key):
        return {row['profile']: row['value'] for row in self.settings.rows(key)}

    def rules(self):
        return next(row for row in self.dialog.column_rows if isinstance(row, RulesList))

    def shown(self):
        """(title, subtitle) of each rule's row, in order."""
        return [(row.get_title(), row.get_subtitle()) for row in self.rules().rows.values()]

    def words(self):
        return [title for title, _subtitle in self.shown()]

    def add(self, *args, **kwargs):
        """A rule written as an answer writes one; its id."""
        made = self.storage.submit(self.storage.db.rules.add, *args, **kwargs)
        self.settle()
        return made.result(5)


class ToolsPageTests(PageCase):
    """The Tools page, and the remembered answers to approvals."""

    def test_every_class_has_a_row_and_only_what_something_reads_is_shown(self):
        classes = [f'approval.{name}' for name in RISKS]
        shown = [d.key for d in settings_policy.DESCRIPTORS if d.shown]
        self.assertEqual(sorted(set(classes) - set(shown)), [])
        # The policy's order within each group but the limits', which have their own; the groups in the pages' order: the
        # activity's on the General page.
        self.assertEqual(list(self.dialog.setting_rows),
                         [settings_registry.NOTIFY_APPROVAL, settings_registry.NOTIFY_RUN_FINISHED,
                          settings_registry.NOTIFY_REPLY_FINISHED, settings_registry.NOTIFY_AGENT_MESSAGE,
                          settings_registry.SEARCH_ENABLED,
                          settings_registry.SEARCH_MESSAGE_TEXT, settings_registry.RECORD_COMMANDS,
                          settings_registry.KEEP_DAYS]
                         + [key for key in shown if key.startswith('approval.')]
                         + list(settings_registry.LIMIT_KEYS) + [settings_registry.MEMORY]
                         + [settings_registry.MCP_HTTP, settings_registry.MCP_HTTP_PORT]
                         + [settings_registry.MCP_START_SECONDS, settings_registry.MCP_CALL_SECONDS,
                            settings_registry.MCP_IDLE_SECONDS]
                         + [settings_registry.CONTAIN, settings_registry.HIDE_HOME, settings_registry.NETWORK_PORTS,
                            settings_registry.COMMAND_SECONDS, settings_registry.COMMAND_SECONDS_MAX,
                            settings_registry.SECRET_PATTERNS])
        self.assertNotIn('default_model', self.dialog.setting_rows)
        self.assertNotIn('approval.remember', self.settings.registry)  # removed: an answer says how long it holds
        self.assertEqual(groups(self.dialog), [*TOOLS_GROUPS, *MCP_GROUPS, *SERVERS_GROUPS, *FOLDERS_GROUPS])
        for key in {*shown, *settings_registry.LIMIT_KEYS}:
            with self.subTest(key=key):
                descriptor = self.settings.registry.get(key)
                self.assertEqual(self.row(key).row.get_title(), descriptor.label())
                row = self.row(key).row
                # An entry's help is its tooltip: an entry row has no subtitle.
                said = row.get_tooltip_text() if isinstance(row, Adw.EntryRow) else row.get_subtitle()
                if key in settings_registry.LIMIT_KEYS:  # its default after it, by its own test
                    self.assertTrue(said.startswith(descriptor.help()), said)
                else:
                    self.assertEqual(said, descriptor.help())

    def test_the_limits_stand_in_five_groups_each_row_with_its_default_and_a_way_back_to_it(self):
        # WP-328: each row's title with the default it says: its help's own figure, or the words after its help.
        table = {
            'Run Limits': [('Maximum turns', 'Unlimited'), ('Maximum tool calls', 'Unlimited'), ('Tool calls at once', '4'),
                           ('Agents at once', '3'), ('Rounds of tool calls in a chat', '20'), ('Cost budget', 'None'),
                           ('Run time limit', 'None'), ('Host web searches in one request', 'The default is 5;'),
                           ('Commands left running in a run', 'The default is 4;')],
            'Reply Limits': [('Maximum reply length (tokens)', 'Automatic'),
                             ('Automatic reply share of the context (%)', 'The default is 25;'),
                             ('Automatic reply at most (tokens)', 'The default is 32,768;'),
                             ('Assumed Context Size (tokens)', '128000'),
                             ('Nearly full at this share of the context (%)', 'The default is 80;')],
            'Tool Result Limits': [('Tool result share of the context (%)', 'Automatic'),
                                   ('Maximum tool result (tokens)', 'Automatic'),
                                   ('Reading tools’ result (times a tool result)', 'The default is 2;')],
            'Skill and Instruction Limits': [('Skill list share of the context (%)', '2'),
                                             ('Project instructions at most (KiB)', 'The default is 32;')],
            'Compact Limits': [('Autocompact in agents’ runs', 'On'), ('Autocompact in chats', 'Off'),
                               ('Model for Compact', 'The session’s own'), ('Recent work kept word for word (%)', 'The default is 50;')]}
        groups_of = [self.dialog._groups[group.id] for group, _keys in settings_registry.LIMIT_ROWS]
        self.assertEqual([(group.get_title(), [title for title in titles(group) if title]) for group in groups_of],
                         [(name, [title for title, _said in rows]) for name, rows in table.items()])
        said_of = {title: said for rows in table.values() for title, said in rows}
        for key in settings_registry.LIMIT_KEYS:
            with self.subTest(key=key):
                setting = self.row(key)
                words = (setting.row.get_tooltip_text() if isinstance(setting.row, Adw.EntryRow)
                         else setting.row.get_subtitle())
                said = said_of[setting.row.get_title()]
                if said.startswith('The default'):
                    self.assertIn(said, words)
                    self.assertNotIn('Default:', words)  # said once
                else:
                    self.assertTrue(words.endswith(f' Default: {said}.'), words)
                self.assertFalse(setting.reset.get_visible())
                descriptor = setting.descriptor
                self.storage.submit(self.settings.set, key, 300 if key == settings_registry.MAX_RESULT
                                    else {'hostId': 'gone', 'model': 'small'} if descriptor.kind == 'model'
                                    else not descriptor.default if descriptor.kind == 'switch' else descriptor.minimum, set_by='command').result(5)
                pump_until(lambda: setting.reset.get_visible())
                setting.reset.emit('clicked')
                pump_until(lambda: self.stored(key) == {} and not setting.reset.get_visible())
        # The outside clients' own row says their profile's; a recipe's row, where nothing is no limit named, none.
        self.assertTrue(self.dialog.profile_rows['limits.max_tool_calls'].row.get_tooltip_text().endswith(
            ' Default: 50.'))
        alone = SettingRow(None, lambda work: None, self.settings.registry.get('limits.max_turns'), layer='recipe')
        self.assertEqual(alone.row.get_tooltip_text(), alone.descriptor.help())

    def test_each_approval_row_offers_every_value_the_policy_allows_in_words_and_writes_each(self):
        for key in [f'approval.{name}' for name in RISKS]:
            with self.subTest(key=key):
                row = self.row(key).row
                choices = self.settings.registry.get(key).choices
                self.assertEqual(choices, settings_policy.ASKING)
                model = row.get_model()
                self.assertEqual([model.get_string(i) for i in range(model.get_n_items())], ASKING_WORDS)
                current = row.get_selected()
                for index in [*(i for i in range(len(choices)) if i != current), current]:
                    row.set_selected(index)
                    self.settle()
                    self.assertEqual(self.stored(key), {'': choices[index]})
                    self.assertEqual(self.settings.resolve(key, 'tab').value, choices[index])

    def roles(self):
        found = next(row for row in self.dialog.column_rows if isinstance(row, RolesList))
        pump_until(lambda: found.loaded)
        return found

    def test_each_built_in_role_has_a_picker_that_binds_it_for_every_session(self):
        self.enterContext(provider_patch('list_models', return_value=['test', 'other']))
        roles = self.roles()
        self.assertEqual(list(roles.pickers), [name for name, _kind in BUILTIN_ROLES])
        # The planner's row says what the change of model at a plan's approval costs (WP-289), as the Models panel's.
        said = {}
        row = roles.list.get_first_child()
        while row is not None:
            said[row.get_title()] = row.get_subtitle()
            row = row.get_next_sibling()
        self.assertEqual(said['planner'], 'Chat\nUsed while a run plans first. At the approval the orchestrator’s model '
                                          'takes over, and the prompt cache and the planner’s reasoning are not carried '
                                          'over.')
        self.assertEqual(said['writer'], 'Chat')
        picker = roles.pickers['writer']
        self.assertEqual(strings(picker.hosts)[0], 'None')
        self.assertIsNone(picker.selection())
        pick(picker, self.host['name'], 'other')
        self.settle()
        pump_until(lambda: (self.settings.role('writer') or {}).get('model') == 'other')
        self.assertEqual(self.settings.role('writer')['host_id'], self.host['id'])
        # Bound elsewhere: shown here.
        made = self.context.engine.set_role({'name': 'judge', 'hostId': self.host['id'], 'model': 'test'})
        self.assertTrue(made['changed'])
        pump_until(lambda: roles.pickers['judge'].selection() == (self.host['id'], 'test'))
        # None unbinds it.
        picker.hosts.set_selected(0)
        self.settle()
        pump_until(lambda: self.settings.role('writer')['model'] is None)
        self.assertIsNone(picker.selection())

    def test_only_the_models_a_tab_may_use_are_offered(self):
        self.enterContext(provider_patch('list_models', return_value=['test', 'other']))
        self.settings.set_allowed_models('tab', [(self.host['id'], 'test')])
        roles = self.roles()
        picker = roles.pickers['writer']
        # The list is read again on the notice of the change, which comes from a thread of its own.
        pump_until(lambda: picker.allowed == [(self.host['id'], 'test')])
        pick(picker, self.host['name'], 'test')
        self.assertEqual(strings(picker.models), ['Choose a Model', 'test'])
        pump_until(lambda: (self.settings.role('writer') or {}).get('model') == 'test')
        self.assertFalse(roles.notice.get_visible())

    def test_the_turns_and_the_budget_are_written_and_an_empty_budget_is_none(self):
        turns = self.row('limits.max_turns').row
        self.assertIsInstance(turns, Adw.EntryRow)
        turns.grab_focus()
        turns.set_text('20')
        turns.get_delegate().emit('activate')
        self.settle()
        self.assertEqual(self.stored('limits.max_turns'), {'': 20})
        budget = self.row('limits.cost_budget').row
        self.assertIsInstance(budget, Adw.EntryRow)
        budget.grab_focus()
        budget.set_text('2.5')
        budget.get_delegate().emit('activate')
        self.settle()
        self.assertEqual(self.stored('limits.cost_budget'), {'': 2.5})
        budget.grab_focus()
        budget.set_text('')
        budget.get_delegate().emit('activate')
        self.settle()
        pump_until(lambda: self.settings.resolve('limits.cost_budget', 'tab').value is None)
        # The run's time limit (WP-263): whole minutes, empty for none, as the budget is.
        minutes = self.row('limits.max_minutes').row
        self.assertIsInstance(minutes, Adw.EntryRow)
        self.assertEqual(minutes.get_title(), 'Run time limit')
        minutes.grab_focus()
        minutes.set_text('30')
        minutes.get_delegate().emit('activate')
        self.settle()
        pump_until(lambda: self.stored('limits.max_minutes') == {'': 30})
        minutes.grab_focus()
        minutes.set_text('')
        minutes.get_delegate().emit('activate')
        self.settle()
        pump_until(lambda: self.settings.resolve('limits.max_minutes', 'tab').value is None)

    def test_the_output_cap_reads_automatic_while_empty_and_returns_to_it(self):
        # WP-106, WP-240: beside the limits, a number of tokens; empty, automatic, until changed, and the empty row
        # says so, dim at its end. Emptied and applied, or reset, it is automatic again; 0 is kept, and sends none.
        key = settings_registry.MAX_OUTPUT
        descriptor = self.settings.registry.get(key)
        self.assertEqual(descriptor.group.id, 'reply_limits')
        self.assertIsNone(self.settings.resolve(key, 'tab').value)
        # The word waits for the value, and is not shown beside an error; a row whose descriptor has no word has none.
        alone = SettingRow(None, lambda work: None, descriptor)
        self.assertTrue(alone.empty.is_ancestor(alone.row))
        self.assertFalse(alone.empty.get_visible())
        alone.failed('Not read.')
        self.assertFalse(alone.empty.get_visible())
        alone = SettingRow(None, lambda work: None, descriptor)
        alone.refresh(None, 'default')
        self.assertTrue(alone.empty.get_visible())
        self.assertIsNone(SettingRow(None, lambda work: None, self.settings.registry.get('limits.cost_budget')).empty)
        setting = self.row(key)
        row = setting.row
        self.assertIsInstance(row, Adw.EntryRow)
        self.assertEqual(setting.empty.get_label(), 'Automatic')
        self.assertTrue(setting.empty.has_css_class('dim-label'))
        self.assertTrue(setting.empty.is_ancestor(row))

        def automatic():
            """The word drawn at the row's end, the field empty and nothing stored to reset."""
            return (row.get_text() == '' and setting.empty.get_visible() and setting.empty.is_ancestor(row)
                    and setting.empty.get_child_visible() and not setting.reset.get_visible())
        pump_until(automatic)
        for text, kept in (('2000', 2000), ('0', 0)):
            row.grab_focus()
            row.set_text(text)
            row.get_delegate().emit('activate')
            self.settle()
            self.assertEqual(self.stored(key), {'': kept})
            pump_until(lambda: setting.reset.get_visible() and not setting.empty.get_visible())
        row.grab_focus()
        row.set_text('')
        row.get_delegate().emit('activate')
        # The 0 stored is gone (null, automatic) before the row is read: emptying the field shows the word at once.
        pump_until(lambda: self.stored(key) == {'': None} and self.settings.resolve(key, 'tab').value is None)
        self.settle()
        pump_until(lambda: row.get_text() == '' and setting.empty.get_visible() and setting.empty.is_ancestor(row))
        row.grab_focus()
        row.set_text('3000')
        row.get_delegate().emit('activate')
        self.settle()
        self.assertEqual(self.stored(key), {'': 3000})
        pump_until(lambda: setting.reset.get_visible() and row.get_text() == '3000' and not setting.empty.get_visible())
        setting.reset.emit('clicked')
        pump_until(lambda: self.stored(key) == {})
        self.settle()
        pump_until(automatic)
        self.assertIsNone(self.settings.resolve(key, 'tab').value)

    def test_what_a_model_reads_of_a_result_is_automatic_while_empty_and_written_within_its_bounds(self):
        # WP-278: the share of the context, a percent that need not be whole, from 1 to 100; the most tokens, a whole
        # number from 256. Each empty is automatic and says so; a value out of its bounds is refused on the row.
        for key, kept, refused in ((settings_registry.RESULT_SHARE, ('12.5', 12.5), ('0.5', '101')),
                                   (settings_registry.MAX_RESULT, ('4096', 4096), ('255', '1.5'))):
            with self.subTest(key=key):
                setting, descriptor = self.row(key), self.settings.registry.get(key)
                row = setting.row
                self.assertEqual((descriptor.group.id, descriptor.per_profile, descriptor.session),
                                 ('result_limits', True, True))
                self.assertIsInstance(row, Adw.EntryRow)
                pump_until(lambda: row.get_text() == '' and setting.empty.get_visible()
                           and setting.empty.get_label() == 'Automatic')
                for text in refused:
                    row.grab_focus()
                    row.set_text(text)
                    row.get_delegate().emit('activate')
                    self.settle()
                    self.assertIsNotNone(setting.error, text)
                    self.assertEqual(self.stored(key), {})
                row.grab_focus()
                row.set_text(kept[0])
                row.get_delegate().emit('activate')
                self.settle()
                self.assertEqual(self.stored(key), {'': kept[1]})
                pump_until(lambda: setting.reset.get_visible() and setting.error is None)
                setting.reset.emit('clicked')
                pump_until(lambda: self.stored(key) == {})
                self.settle()
                pump_until(lambda: row.get_text() == '' and setting.empty.get_visible())

    def test_the_context_assumed_is_a_number_within_its_bounds_and_is_never_empty(self):
        # WP-324: beside what a model reads of a result, 128,000 until changed.
        key = settings_registry.ASSUMED_CONTEXT
        setting = self.row(key)
        row = setting.row
        self.assertIsInstance(row, Adw.SpinRow)
        pump_until(lambda: setting.loaded and row.get_value() == 128000 and not setting.reset.get_visible())
        adjustment = row.get_adjustment()
        self.assertEqual((adjustment.get_lower(), adjustment.get_upper()),
                         (settings_registry.CONTEXT_LEAST, settings_registry.CONTEXT_MOST))
        self.assertIn('Context Size in Manage Models takes its place', row.get_subtitle())
        row.set_value(32000)
        pump_until(lambda: self.stored(key) == {'': 32000} and setting.reset.get_visible())
        setting.reset.emit('clicked')
        pump_until(lambda: self.stored(key) == {} and row.get_value() == 128000 and not setting.reset.get_visible())

    def test_each_figure_that_shapes_what_a_model_is_sent_has_a_row_held_to_its_bounds(self):
        # WP-326: each at the figure that was fixed until then, a whole number, and never empty.
        for key, least, default, most in (
                (settings_registry.NEAR_FULL, 50, 80, 95), (settings_registry.AUTO_OUTPUT_SHARE, 5, 25, 50),
                (settings_registry.AUTO_OUTPUT_MOST, 1024, 32768, 1_000_000), (settings_registry.SUMMARY_KEPT, 10, 50, 80),
                (settings_registry.READING_FACTOR, 1, 2, 4), (settings_registry.INSTRUCTIONS_KIB, 4, 32, 256),
                (settings_policy.HOST_SEARCHES, 1, 5, 20), (settings_policy.RUNNING_COMMANDS, 1, 4, 16)):
            with self.subTest(key=key):
                setting = self.row(key)
                row = setting.row
                self.assertIsInstance(row, Adw.SpinRow)
                pump_until(lambda: setting.loaded and row.get_value() == default and not setting.reset.get_visible())
                self.assertEqual((row.get_adjustment().get_lower(), row.get_adjustment().get_upper()), (least, most))
                self.assertIn(f'The default is {default:,}', row.get_subtitle())
                # A number out of the bounds is never stored: the nearest within them is.
                for asked, kept in ((most - 1, most - 1), (most + 1, most), (least - 1, least)):
                    row.set_value(asked)
                    pump_until(lambda: self.stored(key) == {'': kept} and setting.reset.get_visible())
                setting.reset.emit('clicked')
                pump_until(lambda: self.stored(key) == {} and row.get_value() == default
                           and not setting.reset.get_visible())

    def test_a_share_is_written_with_a_comma_or_a_dot_and_a_whole_one_shown_whole(self):
        # WP-278: the registry's first number that need not be whole. A comma before its decimals is read as many
        # languages write it, a dot always; a whole value is kept whole and shown without its `.0`, one stored as a
        # float (as a settings file may hold it) too.
        key = settings_registry.RESULT_SHARE
        setting = self.row(key)
        row = setting.row
        pump_until(lambda: row.get_text() == '' and setting.empty.get_visible())
        # More than one comma, a comma and a dot, or words: not a number, refused on the row.
        for text in ('1,2,3', '12,5.5', 'twelve'):
            with self.subTest(text=text):
                row.grab_focus()
                row.set_text(text)
                row.get_delegate().emit('activate')
                self.settle()
                pump_until(lambda: setting.error is not None)
                self.assertEqual(self.stored(key), {})
        for text, kept, shown in (('12,5', 12.5, '12.5'), ('6.25', 6.25, '6.25'), ('12', 12, '12'),
                                  (' 50,0 ', 50, '50')):
            with self.subTest(text=text):
                row.grab_focus()
                row.set_text(text)
                row.get_delegate().emit('activate')
                self.settle()
                pump_until(lambda: self.stored(key) == {'': kept} and setting.error is None)
                self.assertIs(type(self.stored(key)['']), type(kept))
                pump_until(lambda: row.get_text() == shown)
        # A whole share written as a float elsewhere (a settings file, the command line) is shown whole.
        self.storage.submit(self.settings.set, key, 25.0, set_by='command').result(5)
        self.settle()
        self.dialog.force_close()
        self.open()
        setting = self.row(key)
        pump_until(lambda: setting.row.get_text() == '25' and setting.error is None)

    def test_the_limits_and_the_wait_are_written_within_their_bounds(self):
        bounds = {'limits.parallel_tool_calls': (1, 4), 'limits.agents_at_once': (1, 8),
                  'approval.wait_seconds': (1, 10 ** 9)}
        for key, (low, high) in bounds.items():
            with self.subTest(key=key):
                setting = self.row(key)
                row = setting.row
                self.assertEqual((row.get_adjustment().get_lower(), row.get_adjustment().get_upper()), (low, high))
                for asked, kept in ((low, low), (high, high), (high + 1, high), (low - 1, low), (low + 1, low + 1)):
                    row.set_value(asked)
                    setting.flush()
                    self.settle()
                    self.assertEqual(self.stored(key), {'': kept})

    def enter(self, row, text):
        row.grab_focus()
        row.set_text(text)
        row.get_delegate().emit('activate')

    def test_a_limit_that_may_be_unlimited_keeps_its_bounds_and_empty_is_no_limit(self):
        # WP-325: a number within its bounds, 0 tool calls among them; empty says Unlimited, and reset is the default.
        cases = {'limits.max_tool_calls': ('', '0', '-1'), 'limits.max_turns': ('', '1', '0'),
                 'limits.chat_tool_rounds': ('20', '50', '51')}
        for key, (default, good, bad) in cases.items():
            with self.subTest(key=key):
                setting = self.row(key)
                row = setting.row
                pump_until(lambda: setting.loaded and row.get_text() == default
                           and setting.empty.get_visible() == (not default))
                self.assertEqual(setting.empty.get_label(), 'Unlimited')
                said = row.get_tooltip_text()
                self.assertTrue(said.startswith(setting.descriptor.help()) and said.endswith(
                    f' Default: {default or "Unlimited"}.'), said)
                self.enter(row, bad)
                pump_until(lambda: setting.error is not None)
                self.assertEqual(self.stored(key), {})
                self.enter(row, good)
                pump_until(lambda: self.stored(key) == {'': int(good)} and setting.error is None
                           and row.get_text() == good)
                self.assertFalse(setting.empty.get_visible())
                self.enter(row, '')
                pump_until(lambda: self.stored(key) == {'': None} and setting.empty.get_visible()
                           and setting.reset.get_visible())
                self.assertIsNone(self.settings.resolve(key, 'tab').value)
                setting.reset.emit('clicked')
                pump_until(lambda: self.stored(key) == {} and row.get_text() == default
                           and setting.empty.get_visible() == (not default) and not setting.reset.get_visible())

    def test_an_unlimited_limit_warns_until_a_budget_or_a_time_limit_is_set(self):
        self.dialog.set_visible_page_name('tools')
        notes = self.dialog.unstopped.notes
        self.assertEqual(list(notes), ['limits.max_turns', 'limits.max_tool_calls', 'limits.chat_tool_rounds'])
        self.assertFalse(any(note.get_visible() for note in notes.values()))
        for key, note in notes.items():
            with self.subTest(key=key):
                # Under its own row.
                self.assertIs(self.row(key).row.get_next_sibling(), note)
                self.assertEqual(label_texts(note), [settings_policy.unstopped_words(key)])
                # Empty by Tureen's own default, no warning (WP-410): a person sets a number, then empties it.
                self.enter(self.row(key).row, '6')
                pump_until(lambda: self.stored(key) == {'': 6} and self.row(key).row.get_text() == '6')
                self.assertFalse(note.get_visible())
                self.enter(self.row(key).row, '')
                pump_until(lambda: note.get_visible())
                self.assertEqual([other for other in notes if notes[other].get_visible()], [key])
                for stop, value in (('limits.cost_budget', '2.5'), ('limits.max_minutes', '30')):
                    # A time limit is an agent's run's: a chat's rounds still warn.
                    hides = stop == 'limits.cost_budget' or key != 'limits.chat_tool_rounds'
                    limit = self.row(stop)
                    self.enter(limit.row, value)
                    pump_until(lambda: limit.reset.get_visible())  # read back, the warnings told with it
                    self.assertEqual(note.get_visible(), not hides)
                    limit.reset.emit('clicked')
                    pump_until(lambda: not limit.reset.get_visible())
                    self.assertTrue(note.get_visible())
                # At the narrowest the warning wraps, and the page asks for no more than 360 pixels.
                self.assertLessEqual(note.measure(Gtk.Orientation.HORIZONTAL, -1)[0], 300)
                page = self.dialog._pages['tools']
                self.assertLessEqual(page.measure(Gtk.Orientation.HORIZONTAL, -1)[0], 360)
                # Set elsewhere, it is followed.
                self.storage.submit(self.settings.set, key, 5, set_by='command')
                pump_until(lambda: not note.get_visible())

    def test_the_notifications_switches_are_on_the_general_page_and_write_what_is_read(self):
        keys = (settings_registry.NOTIFY_APPROVAL, settings_registry.NOTIFY_RUN_FINISHED,
                settings_registry.NOTIFY_REPLY_FINISHED, settings_registry.NOTIFY_AGENT_MESSAGE)
        for key, default in zip(keys, (True, True, False, True)):
            with self.subTest(key=key):
                descriptor = self.settings.registry.get(key)
                self.assertEqual((descriptor.group.id, descriptor.group.page.id), ('notifications', 'general'))
                row = self.row(key).row
                self.assertIsInstance(row, Adw.SwitchRow)
                self.assertEqual((row.get_title(), row.get_subtitle()), (descriptor.label(), descriptor.help()))
                self.assertIs(row.get_active(), default)
                row.set_active(not default)
                self.settle()
                self.assertEqual(self.stored(key), {'': not default})
                self.assertIs(self.settings.resolve(key, 'tab').value, not default)

    def search_rows(self):
        return (self.row(settings_registry.SEARCH_ENABLED).row, self.row(settings_registry.SEARCH_MESSAGE_TEXT).row)

    def turn(self, row, active):
        """`row`'s switch turned to `active` as a click does, and its value stored. With animations a switch turns
        only at its animation's end, which a display with no frames may never reach."""
        settings = Gtk.Settings.get_default()
        if settings.get_property('gtk-enable-animations'):
            self.addCleanup(settings.set_property, 'gtk-enable-animations', True)
            settings.set_property('gtk-enable-animations', False)
        self.assertIsNot(row.get_active(), active)
        self.assertTrue(row.get_sensitive())
        row.activate()
        key = next(key for key, setting in self.dialog.setting_rows.items() if setting.row is row)
        pump_until(lambda: row.get_active() is active and self.stored(key) == {'': active})

    def test_the_desktop_search_s_switches_are_off_and_the_second_waits_for_the_first(self):
        enabled, text = self.search_rows()
        for key, row in zip((settings_registry.SEARCH_ENABLED, settings_registry.SEARCH_MESSAGE_TEXT), (enabled, text)):
            with self.subTest(key=key):
                descriptor = self.settings.registry.get(key)
                self.assertEqual((descriptor.group.id, descriptor.group.page.id), ('desktop_search', 'general'))
                self.assertEqual((descriptor.per_profile, descriptor.session), (False, False))
                self.assertIsInstance(row, Adw.SwitchRow)
                self.assertEqual((row.get_title(), row.get_subtitle()), (descriptor.label(), descriptor.help()))
                # Off in a new data folder, and nothing stored.
                self.assertIs(row.get_active(), False)
                self.assertEqual(self.stored(key), {})
                self.assertIs(self.settings.resolve(key, 'tab').value, False)
        self.assertEqual(groups(self.dialog)[:5],
                         ['Hosts', 'Models', 'Notifications', 'Desktop Search', 'Command Line'])
        self.assertTrue(enabled.get_sensitive())
        self.assertFalse(text.get_sensitive())
        self.turn(enabled, True)
        pump_until(text.get_sensitive)
        self.turn(text, True)
        # The first off: the second cannot be changed, and keeps its value.
        self.turn(enabled, False)
        pump_until(lambda: not text.get_sensitive())
        self.assertIs(text.get_active(), True)
        self.assertEqual(self.stored(settings_registry.SEARCH_MESSAGE_TEXT), {'': True})
        # Turned on elsewhere: told, and followed.
        self.context.engine.set_setting({'key': settings_registry.SEARCH_ENABLED, 'value': True})
        pump_until(lambda: enabled.get_active() and text.get_sensitive())
        self.context.engine.set_setting({'key': settings_registry.SEARCH_ENABLED, 'value': False})
        pump_until(lambda: not enabled.get_active() and not text.get_sensitive())

    def test_the_models_rows_are_on_the_general_page_and_write_their_settings(self):
        # The default model (a model of the default host) and quick ask's own (any host's), WP-209.
        self.enterContext(provider_patch('list_models', return_value=['test', 'other']))
        other = self.storage.add_host('Other', 'http://other:11434', False)
        pump_until(lambda: self.context.directory.host(other['id']) is not None)
        rows = {row.setting: row for row in self.dialog.column_rows if isinstance(row, ModelRow)}
        self.assertEqual(list(rows), [settings_registry.DEFAULT_MODEL.key, settings_registry.QUICK_ASK_MODEL])
        self.assertEqual(groups(self.dialog)[:2], ['Hosts', 'Models'])
        for key, row in rows.items():
            with self.subTest(key=key):
                descriptor = self.settings.registry.get(key)
                self.assertEqual((row.row.get_title(), row.row.get_subtitle()), (descriptor.label(), descriptor.help()))
                self.assertEqual(self.stored(key), {})
        pump_until(lambda: all(row.loaded for row in rows.values()))
        default, quick = rows['default_model'], rows['quick_ask.model']
        self.assertEqual(strings(default.picker.hosts), ['None', self.host['name']])
        self.assertEqual(strings(quick.picker.hosts), ['Default model', self.host['name'], 'Other'])
        pick(default.picker, self.host['name'], 'other')
        pump_until(lambda: self.stored('default_model') == {'': 'other'})
        pick(quick.picker, 'Other', 'test')
        pump_until(lambda: self.stored('quick_ask.model') == {'': {'hostId': other['id'], 'model': 'test'}})
        # The default again: no value of its own.
        quick.picker.hosts.set_selected(0)
        pump_until(lambda: self.stored('quick_ask.model') == {})
        # Written elsewhere: shown here.
        self.context.engine.set_setting({'key': 'default_model', 'value': 'test'})
        pump_until(lambda: default.picker.selection() == (self.host['id'], 'test'))

    def test_beside_quick_ask_s_model_the_words_to_bind_a_key_and_the_command_natively_and_in_the_flatpak(self):
        # WP-210: Tureen binds no key; it says where GNOME makes one, and what the key is to run.
        words = ('To open quick ask with a key, add a custom shortcut in GNOME Settings, under Keyboard → View and '
                 'Customize Shortcuts → Custom Shortcuts, with this command:')

        def shown():
            found = [row for row in self.dialog.column_rows if isinstance(row, QuickAskKeyRow)]
            self.assertEqual(len(found), 1)
            row = found[0].row
            pump_until(lambda: row.get_mapped())
            self.assertEqual(row.get_title(), words)
            self.assertTrue(row.get_subtitle_selectable())
            group = row.get_ancestor(Adw.PreferencesGroup)
            self.assertEqual(group.get_title(), 'Models')
            listed = titles(group)
            quick = self.settings.registry.get(settings_registry.QUICK_ASK_MODEL).label()
            self.assertEqual(listed.index(words), listed.index(quick) + 1)
            return row.get_subtitle()
        with patch.dict(os.environ):
            os.environ.pop('FLATPAK_ID', None)
            self.assertEqual(shown(), 'tureen quick-ask')
            info = os.path.join(self.temp.name, 'flatpak-info')
            Path(info).write_text('[Application]\nname=io.github.jackrabbithanna.Tureen\n')
            with patch.object(flatpak, 'FLATPAK_INFO', info):
                self.dialog.force_close()
                self.open()
                self.assertEqual(shown(), 'flatpak run io.github.jackrabbithanna.Tureen quick-ask')

    def chat(self, title, asked):
        """A chat of the window's with one exchange, written on the store's writer as a run writes it; its id."""
        session = str(uuid.uuid4())
        writer = SimpleNamespace(runs=self.storage.db.runs, tick=time.time, events=[], check=lambda *args: None)

        def write():
            writer.runs.create_session(session, 'chat', title, at=writer.tick())
            run = Run(writer, session)
            run.start(user(str(uuid.uuid4()), asked))
            run.text(str(uuid.uuid4()), 'Fairly.', role='assistant')
            run.finish()
        self.storage.submit(write).result(5)
        return session

    def test_a_desktop_search_switch_turned_on_is_what_the_reader_reads(self):
        path = self.storage.db.db_path
        self.assertTrue(path.startswith(self.temp.name))
        chat = self.chat('Kestrel notes', 'Where do ptarmigans nest?')

        def found(query):
            return [result.session_id for result in search_reader.search(query, path)]
        self.assertEqual((found('kestrel'), found('ptarmigans')), ([], []))
        enabled, text = self.search_rows()
        self.turn(enabled, True)
        pump_until(lambda: found('kestrel') == [chat])
        self.assertEqual(found('ptarmigans'), [])
        self.turn(text, True)
        pump_until(lambda: found('ptarmigans') == [chat])
        self.turn(enabled, False)
        pump_until(lambda: found('kestrel') == [] and found('ptarmigans') == [])
        self.assertEqual(self.stored(settings_registry.SEARCH_MESSAGE_TEXT), {'': True})

    def test_the_activity_s_rows_are_on_the_general_page_and_write_what_the_daemon_reads(self):
        for key in (settings_registry.RECORD_COMMANDS, settings_registry.KEEP_DAYS):
            with self.subTest(key=key):
                descriptor = self.settings.registry.get(key)
                self.assertEqual((descriptor.group.id, descriptor.group.page.id), ('activity', 'general'))
                row = self.row(key).row
                self.assertEqual((row.get_title(), row.get_subtitle()), (descriptor.label(), descriptor.help()))
        record = self.row(settings_registry.RECORD_COMMANDS).row
        self.assertIsInstance(record, Adw.SwitchRow)
        self.assertTrue(record.get_active())
        record.set_active(False)
        self.settle()
        self.assertEqual(self.stored(settings_registry.RECORD_COMMANDS), {'': False})
        self.assertIs(self.settings.resolve(settings_registry.RECORD_COMMANDS, 'cli').value, False)
        days = self.row(settings_registry.KEEP_DAYS)
        adjustment = days.row.get_adjustment()
        self.assertEqual((days.row.get_value(), adjustment.get_lower(), adjustment.get_upper()),
                         (30, 0, settings_registry.MOST_DAYS))
        for asked, kept in ((0, 0), (settings_registry.MOST_DAYS + 1, settings_registry.MOST_DAYS), (7, 7)):
            days.row.set_value(asked)
            days.flush()
            self.settle()
            self.assertEqual(self.stored(settings_registry.KEEP_DAYS), {'': kept})
        self.assertEqual(self.settings.resolve(settings_registry.KEEP_DAYS, 'cli').value, 7)

    def test_stored_values_are_shown_on_opening(self):
        self.dialog.force_close()
        self.settle()
        values = {'approval.read': 'always', 'approval.network': 'never', 'approval.paid': 'once_per_run',
                  'limits.max_tool_calls': 7, 'limits.parallel_tool_calls': 3, 'limits.chat_tool_rounds': 12,
                  'approval.wait_seconds': 60}
        for key, value in values.items():
            self.storage.submit(self.settings.set, key, value, set_by='command')
        self.settle()
        self.open()
        for key, value in values.items():
            with self.subTest(key=key):
                row = self.row(key)
                if isinstance(value, str):
                    self.assertEqual(row.row.get_selected(), settings_policy.ASKING.index(value))
                else:
                    shown = row.row.get_value() if isinstance(row.row, Adw.SpinRow) else int(row.row.get_text())
                    self.assertEqual(shown, value)
                self.assertTrue(row.reset.get_visible())

    def test_no_rule_shows_the_placeholder(self):
        self.dialog.set_visible_page_name('tools')
        pump_until(lambda: self.rules().placeholder.get_mapped())
        self.assertEqual(self.shown(), [])
        self.assertEqual(self.rules().placeholder.get_label(), 'No remembered rules')
        self.assertTrue(self.rules().placeholder.get_mapped())

    def test_each_kind_of_rule_in_words_with_when_and_where_it_came_from(self):
        self.add('tool', 'allow', tool='kit_read')
        self.add('tool', 'deny', tool='kit_write', added_profile='cli')
        self.add('site', 'allow', tool='kit_network', site='Example.org')
        self.add('site', 'deny', tool='kit_network', site='other.example')
        self.add('tool', 'allow', tool='kit_paid', host_id=self.host['id'], model='tiny', added_profile='tab')
        used = self.add('tool', 'deny', tool='kit_paid', host_id=self.host['id'], model='large', added_profile='agent')
        self.add('tool', 'allow', profile='mcp', tool='gone_tool', added_profile='mcp')
        self.add('command', 'allow', prefix=['git', 'status'])
        self.storage.submit(self.storage.db.rules.mark_used, [used])
        self.settle()
        host = self.host['name']
        # Each answer was told by its notice: the list read them with nothing reopened.
        pump_until(lambda: len(self.shown()) == 8)
        self.rules().refresh()  # the use is told to nobody: read when listed
        pump_until(lambda: 'Last used' in self.shown()[5][1])
        self.assertEqual(self.words(), [
            'Always allow Look', 'Never allow Note', 'Always allow Fetch to reach example.org',
            'Never allow Fetch to reach other.example', f'Always allow Spend to use tiny on {host}',
            f'Never allow Spend to use large on {host}', 'Always allow gone_tool',
            'Always allow commands starting with git status'])
        details = [subtitle.split('\n') for _title, subtitle in self.shown()]
        for lines in details:
            self.assertRegex(lines[0], f'^Added {WHEN}$')
        self.assertEqual([lines[1:] for lines in details], [
            ['Never used'], ['Never used', 'Added from the command line'], ['Never used'], ['Never used'],
            ['Never used'], [details[5][1], 'Added from an agent run'],
            ['Never used', 'Added from an MCP client', 'For MCP clients only'], ['Never used']])
        self.assertRegex(details[5][1], f'^Last used {WHEN}$')
        for button in self.rules().buttons.values():
            self.assertEqual(button.get_tooltip_text(), 'Remove Rule')
            # The button's accessible name says which rule (`Remove the rule: …`); GTK reads back only that it has one.
            if hasattr(Gtk, 'test_accessible_has_property'):
                self.assertTrue(Gtk.test_accessible_has_property(button, Gtk.AccessibleProperty.LABEL))

    def test_a_rule_for_an_outside_tool_names_its_server_and_follows_a_rename(self):
        server = self.context.engine.add_server({'name': 'files', 'transport': 'stdio', 'command': 'not-run'})
        self.add('mcp_tool', 'allow', tool='look.up', server_id=server['id'])
        pump_until(lambda: self.words() == ['Always allow look.up of the server files'])
        self.context.engine.update_server({'id': server['id'], 'name': 'documents'})
        pump_until(lambda: self.words() == ['Always allow look.up of the server documents'])

    def test_text_from_outside_is_plain_and_a_host_removed_is_named_so(self):
        self.add('site', 'allow', tool='kit_network', site='evil\u202eexample.org<b>x</b>')
        self.add('tool', 'deny', tool='kit_paid', host_id=self.host['id'], model='m\x1b[31m<i>x</i>\u2066')
        pump_until(lambda: len(self.shown()) == 2)
        site, model = self.words()
        self.assertEqual(site, 'Always allow Fetch to reach evil\ufffdexample.org<b>x</b>')
        self.assertEqual(model, f'Never allow Spend to use m\ufffd[31m<i>x</i>\ufffd on {self.host["name"]}')
        for row in self.rules().rows.values():
            self.assertFalse(row.get_use_markup())
        # The directory has not yet heard of the host's removal: the rule names the host as removed.
        directory = self.context.directory
        kept = directory.hosts
        directory.hosts = [host for host in kept if host['id'] != self.host['id']]
        self.addCleanup(setattr, directory, 'hosts', kept)
        self.dialog.hosts_changed()
        pump_until(lambda: self.words()[1].endswith(' on a host that was removed'))

    def test_removing_a_rule_sends_its_id_and_the_row_goes_when_the_list_says_so(self):
        first = self.add('tool', 'allow', tool='kit_read')
        second = self.add('site', 'allow', tool='kit_network', site='example.org')
        pump_until(lambda: len(self.shown()) == 2)
        rules = self.rules()
        sent = []
        real = rules.engine

        def delete_rule(params):
            sent.append(params)
            return real.delete_rule(params)
        rules.engine = SimpleNamespace(list_rules=real.list_rules, delete_rule=delete_rule)
        rules.buttons[str(first)].emit('clicked')
        pump_until(lambda: self.words() == ['Always allow Fetch to reach example.org'])
        self.assertEqual(sent, [{'id': str(first)}])
        self.assertEqual([rule['id'] for rule in self.storage.db.rules.rules()], [second])
        rules.buttons[str(second)].emit('clicked')
        pump_until(lambda: self.shown() == [])
        self.assertEqual(self.storage.db.rules.rules(), [])
        self.assertEqual(rules.placeholder.get_label(), 'No remembered rules')

    def test_a_removal_that_fails_leaves_the_row_and_says_so(self):
        rule_id = self.add('tool', 'allow', tool='kit_read')
        pump_until(lambda: len(self.shown()) == 1)
        rules = self.rules()
        real = rules.engine

        def lost(params):
            raise OSError('The connection to the engine was lost.')
        rules.engine = SimpleNamespace(list_rules=real.list_rules, delete_rule=lost)
        rules.buttons[str(rule_id)].emit('clicked')
        pump_until(lambda: 'could not be removed' in self.shown()[0][1])
        self.assertEqual(self.shown(), [('Always allow Look',
                                         'The rule could not be removed: The connection to the engine was lost.')])
        self.assertTrue(rules.rows[str(rule_id)].has_css_class('error'))
        self.assertTrue(rules.buttons[str(rule_id)].get_sensitive())
        self.assertEqual(len(self.storage.db.rules.rules()), 1)
        # Tried again, and it works.
        rules.engine = real
        rules.buttons[str(rule_id)].emit('clicked')
        pump_until(lambda: self.shown() == [])


@unittest.skipUnless(notify_service.available(), 'dbus-daemon is not installed')
class QuickAskShortcutTests(PageCase):
    """Quick ask's key through the desktop's portal (WP-211), in the Models group after the command's words: the row
    shown only where the portal offers global shortcuts, Set Shortcut… asking the desktop, Turn Off closing the
    session. The application's client, pointed at a fake portal on a private bus of the test's own."""

    def make_views(self):
        self.window = Adw.Window()
        self.window.set_content(Gtk.Box())
        self.window.present()
        info = patch.object(flatpak, 'FLATPAK_INFO', os.path.join(self.temp.name, 'no-flatpak-info'))
        info.start()
        self.addCleanup(info.stop)

    def opened(self, client=True, **wanted):
        """Preferences with the application's client, on a private bus served by a fake portal as `wanted` says (none,
        if nothing is wanted); the row, once the client has said whether the portal offers the interface."""
        self.answers: list = []
        self.client = None
        seconds = wanted.pop('seconds', 30)
        if client:
            bus = notify_service.PrivateBus().start()
            self.addCleanup(bus.stop)
            self.assertNotEqual(bus.address, os.environ.get('DBUS_SESSION_BUS_ADDRESS'))
            self.fake = notify_service.FakeServices(bus.address, **wanted).start() if wanted else None
            if self.fake is not None:
                self.addCleanup(self.fake.stop)
            self.client = global_shortcut.GlobalShortcut(bus.address, dialog_seconds=seconds)
            self.addCleanup(self.client.close)
            available = self.client.available
            self.client.available = lambda done: available(lambda found: (self.answers.append(found), done(found)))
        self.dialog = PreferencesDialog(self.context, shortcut=(lambda: self.client) if client else None)
        self.dialog.present(self.window)
        pump_until(lambda: self.dialog.get_mapped() and self.dialog.loaded)
        row, = [row for row in self.dialog.column_rows if isinstance(row, QuickAskShortcutRow)]
        if client:
            pump_until(lambda: self.answers)
        return row

    def ready(self, row, label):
        pump_until(lambda: row.button.get_sensitive() and row.button.get_label() == label)

    def test_the_states_are_the_client_s_own(self):
        # Spelt apart so that nothing of the client loads at start, and held together here.
        from src import main, preferences
        self.assertEqual((main.BOUND, main.CANCELLED), (global_shortcut.BOUND, global_shortcut.CANCELLED))
        self.assertEqual((preferences.SHORTCUT_BOUND, preferences.SHORTCUT_CANCELLED, preferences.SHORTCUT_NO_ANSWER),
                         (global_shortcut.BOUND, global_shortcut.CANCELLED, global_shortcut.NO_ANSWER))

    def test_hidden_where_the_portal_does_not_offer_it(self):
        for wanted in ({}, {'portal': True}):
            with self.subTest(wanted=wanted):
                row = self.opened(**wanted)
                self.assertEqual(self.answers, [False])
                self.assertFalse(row.row.get_visible())
                self.dialog.force_close()
        row = self.opened(client=False)
        self.assertFalse(row.row.get_visible())

    def test_set_shortcut_bound_writes_the_setting_and_shows_the_key_as_the_desktop_words_it(self):
        row = self.opened(shortcuts=True)
        self.assertEqual(self.answers, [True])
        self.assertTrue(row.row.get_visible())
        descriptor = self.settings.registry.get(settings_registry.QUICK_ASK_SHORTCUT)
        self.assertEqual((row.row.get_title(), row.row.get_subtitle()), (descriptor.label(), descriptor.help()))
        self.assertIn('the desktop’s settings', descriptor.help())
        group = row.row.get_ancestor(Adw.PreferencesGroup)
        self.assertEqual(group.get_title(), 'Models')
        self.assertEqual(titles(group)[-1], 'Quick ask shortcut')
        self.ready(row, 'Set Shortcut…')
        self.assertEqual(self.stored(settings_registry.QUICK_ASK_SHORTCUT), {})
        row.button.emit('clicked')
        pump_until(lambda: self.stored(settings_registry.QUICK_ASK_SHORTCUT) == {'': True})
        self.ready(row, 'Turn Off')
        self.assertEqual(row.row.get_subtitle(), f'{notify_service.TRIGGER}\n{descriptor.help()}')
        self.assertEqual(len(self.fake.named('dialog', 'BindShortcuts')), 1)
        # The desktop's words are not markup: on screen as given.
        self.assertFalse(row.row.get_use_markup())
        self.assertIn(f'{notify_service.TRIGGER}\n{descriptor.help()}', label_texts(row.row))
        self.assertIn('Press <Control><Alt>q', notify_service.TRIGGER)

    def test_cancelled_changes_nothing(self):
        row = self.opened(shortcuts=True, bind=notify_service.CANCELLED)
        self.ready(row, 'Set Shortcut…')
        row.button.emit('clicked')
        pump_until(lambda: self.fake.named('dialog', 'BindShortcuts'))
        self.ready(row, 'Set Shortcut…')
        self.settle()
        self.assertEqual(self.stored(settings_registry.QUICK_ASK_SHORTCUT), {})
        self.assertEqual(row.row.get_subtitle(), row.help)
        self.assertFalse(row.row.has_css_class('error'))

    def test_refused_is_said_in_the_desktop_s_words(self):
        row = self.opened(shortcuts=True, bind_refuses=True)
        self.fake.refusal = 'No <Control> & no key'
        self.ready(row, 'Set Shortcut…')
        row.button.emit('clicked')
        words = 'The desktop did not set the shortcut: No <Control> & no key'
        pump_until(lambda: row.row.get_subtitle() == words)
        self.assertTrue(row.row.has_css_class('error'))
        pump_until(lambda: words in label_texts(row.row))
        self.ready(row, 'Set Shortcut…')
        self.settle()
        self.assertEqual(self.stored(settings_registry.QUICK_ASK_SHORTCUT), {})

    def test_while_the_desktop_s_dialog_waits_only_the_button_waits(self):
        row = self.opened(shortcuts=True, bind=notify_service.NEVER, seconds=2)
        self.ready(row, 'Set Shortcut…')
        row.button.emit('clicked')
        pump_until(lambda: self.fake.named('dialog', 'BindShortcuts'))
        self.assertEqual(row.row.get_subtitle(), 'Waiting for the desktop…')
        self.assertFalse(row.button.get_sensitive())
        # The rest of Preferences is used meanwhile.
        switch = self.row(settings_registry.NOTIFY_REPLY_FINISHED).row
        self.assertTrue(switch.get_sensitive() and row.row.get_sensitive() and self.dialog.get_sensitive())
        switch.set_active(True)
        pump_until(lambda: self.stored(settings_registry.NOTIFY_REPLY_FINISHED) == {'': True})
        self.assertFalse(row.button.get_sensitive())
        # No answer at the deadline: said.
        pump_until(lambda: row.row.get_subtitle() == 'The desktop did not answer.', timeout=10)
        self.ready(row, 'Set Shortcut…')
        self.assertEqual(self.stored(settings_registry.QUICK_ASK_SHORTCUT), {})

    def test_on_the_key_is_bound_again_silently_and_turn_off_writes_false_and_closes_the_session(self):
        self.context.engine.set_setting({'key': settings_registry.QUICK_ASK_SHORTCUT, 'value': True})
        row = self.opened(shortcuts=True, remembered=('quick-ask',))
        self.ready(row, 'Turn Off')
        pump_until(lambda: row.row.get_subtitle().startswith(notify_service.TRIGGER))
        self.assertEqual(self.fake.named('dialog', 'BindShortcuts'), [])
        session, = self.fake.sessions
        row.button.emit('clicked')
        pump_until(lambda: self.stored(settings_registry.QUICK_ASK_SHORTCUT) == {'': False})
        pump_until(lambda: self.fake.named('session', 'Close'))
        self.assertEqual(self.fake.sessions, [])
        self.ready(row, 'Set Shortcut…')
        self.assertIsNone(self.client.trigger)
        # Turned on elsewhere (another window's Preferences): followed, with the key bound again.
        self.context.engine.set_setting({'key': settings_registry.QUICK_ASK_SHORTCUT, 'value': True})
        self.ready(row, 'Turn Off')
        pump_until(lambda: self.client.trigger == notify_service.TRIGGER)
        self.assertEqual(len(self.fake.sessions), 1)


class McpClientsPageTests(PageCase):
    """The MCP clients page (step 5, WP-135): the tools offered to outside clients, the models they may use, and the
    `mcp` profile's own asking, limits and rules. Each row changes its setting for the `mcp` profile and no other."""

    def mcp_row(self, key):
        return self.dialog.profile_rows[key]

    def column(self, kind):
        found = next(row for row in self.dialog.column_rows if type(row) is kind)
        pump_until(lambda: found.loaded)
        return found

    def test_the_page_has_its_groups_and_the_mcp_profile_s_own_rows(self):
        self.assertEqual(groups(self.dialog), [*TOOLS_GROUPS, *MCP_GROUPS, *SERVERS_GROUPS, *FOLDERS_GROUPS])
        self.assertEqual(list(self.dialog.profile_rows), [*RISK_ASKING, 'limits.max_tool_calls', 'limits.cost_budget'])
        page = next(page for page in self.dialog._pages.values() if page.get_name() == 'mcp')
        self.assertEqual(page.get_title(), 'MCP Clients')
        # No row for calls at once: a client's calls run one at a time.
        self.assertNotIn('Tool calls at once', titles(page))
        for key in RISK_ASKING:
            self.assertEqual(self.mcp_row(key).profile, 'mcp')
        calls = self.mcp_row('limits.max_tool_calls')
        self.assertEqual((calls.row.get_text(), calls.reset.get_visible()), ('50', False))
        self.assertEqual(calls.row.get_tooltip_text(),
                         'How many tools one outside client may call before its calls are refused. Empty means no '
                         'limit. Default: 50.')
        self.assertEqual(self.mcp_row('limits.cost_budget').row.get_tooltip_text(),
                         'The most one outside client may spend on paid hosts. Empty means no budget. Default: None.')

    def test_each_row_writes_the_mcp_profile_s_value_and_no_other(self):
        for key in RISK_ASKING:
            with self.subTest(key=key):
                before = self.settings.resolve(key, 'tab').value
                row = self.mcp_row(key)
                index = (settings_policy.ASKING.index(row._choice()) + 1) % len(settings_policy.ASKING)
                row.row.set_selected(index)
                pump_until(lambda: self.stored(key) == {'mcp': settings_policy.ASKING[index]})
                self.assertEqual(self.settings.resolve(key, 'mcp').value, settings_policy.ASKING[index])
                self.assertEqual(self.settings.resolve(key, 'tab').value, before)
                pump_until(lambda: row.reset.get_visible())
                row.reset.emit('clicked')
                pump_until(lambda: self.stored(key) == {} and not row.reset.get_visible())
        calls = self.mcp_row('limits.max_tool_calls')
        calls.row.grab_focus()
        calls.row.set_text('7')
        calls.row.get_delegate().emit('activate')
        pump_until(lambda: self.stored('limits.max_tool_calls') == {'mcp': 7})
        self.assertEqual(self.settings.resolve('limits.max_tool_calls', 'tab'), (None, 'default'))
        budget = self.mcp_row('limits.cost_budget').row
        budget.grab_focus()
        budget.set_text('2.5')
        budget.get_delegate().emit('activate')
        pump_until(lambda: self.stored('limits.cost_budget') == {'mcp': 2.5})
        self.assertIsNone(self.settings.resolve('limits.cost_budget', 'tab').value)
        # The rows for every profile are not touched.
        self.assertEqual(self.row('limits.max_tool_calls').row.get_text(), '')

    def test_an_outside_client_s_calls_may_be_unlimited_with_the_warning_by_its_profile_s_values(self):
        # WP-325: a time limit, which is not checked for these calls, does not hide it.
        calls, budget = self.mcp_row('limits.max_tool_calls'), self.mcp_row('limits.cost_budget')
        note, = self.dialog.profile_unstopped.notes.values()
        self.assertEqual(label_texts(note), [settings_policy.unstopped_words('limits.max_tool_calls', 'mcp')])
        self.settings.set('limits.max_minutes', 30, profile='mcp')
        self.dialog.set_visible_page_name('mcp')

        def enter(row, text):
            row.grab_focus()
            row.set_text(text)
            row.get_delegate().emit('activate')
        enter(calls.row, '')
        pump_until(lambda: self.stored('limits.max_tool_calls') == {'mcp': None} and note.get_visible()
                   and calls.empty.get_visible())
        self.assertIs(calls.row.get_next_sibling(), note)
        self.assertEqual(self.settings.resolve('limits.max_tool_calls', 'tab'), (None, 'default'))
        self.assertFalse(any(other.get_visible() for other in self.dialog.unstopped.notes.values()))
        enter(budget.row, '3')
        pump_until(lambda: not note.get_visible())
        budget.reset.emit('clicked')
        pump_until(lambda: note.get_visible())
        calls.reset.emit('clicked')
        pump_until(lambda: self.stored('limits.max_tool_calls') == {} and calls.row.get_text() == '50')
        self.assertFalse(note.get_visible())

    def test_a_value_for_every_profile_shows_until_the_profile_has_its_own(self):
        calls = self.mcp_row('limits.max_tool_calls')
        self.storage.submit(self.settings.set, 'limits.max_tool_calls', 30, set_by='command')
        pump_until(lambda: calls.row.get_text() == '30')
        self.assertFalse(calls.reset.get_visible())
        self.storage.submit(self.settings.set, 'limits.max_tool_calls', 9, profile='mcp', set_by='command')
        pump_until(lambda: calls.row.get_text() == '9' and calls.reset.get_visible())
        self.assertEqual(self.row('limits.max_tool_calls').row.get_text(), '30')

    def test_a_switch_for_each_tool_writes_the_names_switched_off(self):
        tools = self.column(McpTools)
        names = [tool['name'] for tool in self.context.directory.tools]
        self.assertEqual(list(tools.switches.switches), names)
        # The one for outside clients alone (WP-400), which the window's other lists do not have.
        self.context.tools.register(CLIENTS, client_tools())
        tools.refresh()
        pump_until(lambda: list(tools.switches.switches) == [*names, 'render_diagram'])
        self.assertEqual([tool['name'] for tool in self.context.directory.tools], names)
        self.assertTrue(all(row.get_active() for row in tools.switches.switches.values()))
        self.assertTrue(tools.list.get_sensitive())
        self.assertEqual(self.stored(MCP_TOOLS), {})
        switches = tools.switches.switches
        switches['kit_write'].set_active(False)
        pump_until(lambda: self.stored(MCP_TOOLS) == {'': ['kit_write']})
        switches['kit_read'].set_active(False)
        pump_until(lambda: self.stored(MCP_TOOLS) == {'': ['kit_read', 'kit_write']})
        switches['kit_write'].set_active(True)
        pump_until(lambda: self.stored(MCP_TOOLS) == {'': ['kit_read']})
        # Switched elsewhere: shown here.
        self.storage.submit(self.settings.set, MCP_TOOLS, ['kit_paid', 'gone_tool'], set_by='command')
        pump_until(lambda: not switches['kit_paid'].get_active() and switches['kit_read'].get_active())
        # A name no tool has is kept as it is when a switch is changed.
        switches['kit_write'].set_active(False)
        pump_until(lambda: self.stored(MCP_TOOLS) == {'': ['gone_tool', 'kit_write', 'kit_paid']})
        self.assertFalse(tools.notice.get_visible())

    def test_nothing_is_allowed_until_a_model_is_added_and_a_paid_one_is_said(self):
        self.enterContext(provider_patch('list_models', return_value=['test', 'other']))
        models = self.column(McpModels)
        host_id = self.host['id']
        self.assertEqual(models.allowed, [])
        self.assertTrue(models.empty.get_visible())
        self.assertEqual(models.empty.get_text(),
                         'Nothing is allowed yet: an outside client may use no model until one is added here.')
        self.assertFalse(models.paid.get_visible())
        tab = self.settings.allowed_models('tab')
        # A host's every model.
        models.whole[host_id].set_active(True)
        pump_until(lambda: [(row['host_id'], row['model']) for row in self.settings.allowed_models('mcp')]
                   == [(host_id, None)])
        pump_until(lambda: models.allowed == [(host_id, None)] and not models.empty.get_visible())
        self.assertEqual(self.settings.allowed_models('tab'), tab)
        # One model of it, from the picker.
        pick(models.adding, self.host['name'], 'test')
        pump_until(lambda: models.add_button.get_sensitive())
        models.add_button.emit('clicked')
        pump_until(lambda: [(row['host_id'], row['model']) for row in self.settings.allowed_models('mcp')]
                   == [(host_id, None), (host_id, 'test')] and (host_id, 'test') in models.removers)
        models.whole[host_id].set_active(False)
        models.removers[(host_id, 'test')].emit('clicked')
        pump_until(lambda: self.settings.allowed_models('mcp') == [] and models.empty.get_visible())
        self.assertFalse(models.notice.get_visible())

    def test_a_line_says_an_outside_client_s_user_may_approve_a_paid_model(self):
        models = self.column(McpModels)
        directory = self.context.directory
        kept = directory.hosts
        self.addCleanup(setattr, directory, 'hosts', kept)

        def paid(value):
            directory.hosts = [dict(host, paid=value) for host in kept]
            self.dialog.hosts_changed()
        paid(True)
        pump_until(lambda: models.loaded and not models._reading)
        self.assertFalse(models.paid.get_visible())  # nothing allowed, nothing paid
        self.storage.submit(self.settings.set_allowed_models, 'mcp', [(self.host['id'], 'test')])
        pump_until(lambda: models.paid.get_visible())
        self.assertEqual(models.paid.get_text(), 'A paid model is allowed: the user of an outside client may approve '
                                                 'its use, which may cost money.')
        paid(False)
        pump_until(lambda: not models.paid.get_visible())
        # An entry of every host is paid where any host is.
        self.storage.submit(self.settings.set_allowed_models, 'mcp', [(None, None)])
        pump_until(lambda: models.allowed == [(None, None)])
        self.assertFalse(models.paid.get_visible())
        paid(True)
        pump_until(lambda: models.paid.get_visible())
        self.assertIn((None, None), models.removers)

    def test_the_rules_made_for_mcp_clients_alone_are_listed_and_removable(self):
        mcp = self.column(McpRulesList)
        self.assertEqual(mcp.placeholder.get_label(), 'No rules for MCP clients')
        self.add('tool', 'allow', tool='kit_read')
        made = self.add('tool', 'deny', profile='mcp', tool='kit_write', added_profile='mcp')
        pump_until(lambda: len(self.shown()) == 2 and len(mcp.rows) == 1)
        (row,) = mcp.rows.values()
        self.assertEqual(row.get_title(), 'Never allow Note')
        self.assertIn('For MCP clients only', row.get_subtitle())
        mcp.buttons[str(made)].emit('clicked')
        pump_until(lambda: not mcp.rows and len(self.shown()) == 1)
        self.assertEqual([rule['profile'] for rule in self.storage.db.rules.rules()], [''])


class OwnInstructionsTests(PageCase):
    """The group Your Instructions of the Tools page (step 17, WP-373)."""

    @property
    def own(self):
        found = next(row for row in self.dialog.column_rows if type(row) is OwnInstructions)
        pump_until(lambda: found.loaded)
        return found

    def typed(self, text):
        self.own.field.get_buffer().set_text(text)

    def test_a_text_is_applied_counted_shown_again_and_cleared(self):
        own = self.own
        descriptor = self.settings.registry.get(OWN_INSTRUCTIONS)
        self.assertEqual((descriptor.group.id, descriptor.group.page.id), ('own_instructions', 'tools'))
        self.assertEqual((own.text(), own.count.get_text(), own.apply.get_sensitive()),
                         ('', '0 of 8,192 bytes used', False))
        self.typed('Größe in cm.\nBe brief.')
        self.assertEqual((own.count.get_text(), self.stored(OWN_INSTRUCTIONS)), ('24 of 8,192 bytes used', {}))
        own.apply.emit('clicked')
        pump_until(lambda: self.stored(OWN_INSTRUCTIONS) == {'': 'Größe in cm.\nBe brief.'}
                   and not own.apply.get_sensitive())
        self.dialog.force_close()
        self.settle()
        self.open()
        own = self.own
        self.assertEqual((own.text(), own.count.get_text()), ('Größe in cm.\nBe brief.', '24 of 8,192 bytes used'))
        # Changed elsewhere: shown, unless an edit is not applied yet.
        self.context.engine.set_setting({'key': OWN_INSTRUCTIONS, 'value': 'From elsewhere.'})
        pump_until(lambda: own.text() == 'From elsewhere.')
        self.typed('Mine.')
        self.context.engine.set_setting({'key': OWN_INSTRUCTIONS, 'value': 'Again.'})
        pump_until(lambda: own.stored == 'Again.')
        self.assertEqual((own.text(), own.apply.get_sensitive()), ('Mine.', True))
        # White space alone is none.
        self.typed(' \n ')
        own.apply.emit('clicked')
        pump_until(lambda: self.stored(OWN_INSTRUCTIONS) == {} and own.stored == '')
        self.assertEqual((own.text(), own.apply.get_sensitive()), ('', False))

    def test_a_text_refused_stays_in_the_field_with_why(self):
        own = self.own
        for text, why in (('x' * (OWN_INSTRUCTIONS_BYTES + 1),
                           'agent.own_instructions must be at most 8192 bytes of text; this is 8193.'),
                          ('a\u202eb', 'agent.own_instructions: holds a hidden character, U+202E. Remove it.')):
            with self.subTest(why=why):
                self.typed(text)
                self.assertEqual(own.count.has_css_class('error'), len(text) > OWN_INSTRUCTIONS_BYTES)
                own.apply.emit('clicked')
                pump_until(lambda: own.notice.get_visible() and own.notice.get_text() == why)
                self.assertEqual((own.text(), own.apply.get_sensitive(), self.stored(OWN_INSTRUCTIONS)), (text, True, {}))


class AgentWordsTests(PageCase):
    """The group Instructions for Agents of the Tools page (step 22, WP-431): the four texts for every agent."""

    @property
    def four(self):
        found = next(row for row in self.dialog.column_rows if type(row) is AgentWords)
        pump_until(lambda: found.loaded)
        return found

    def test_each_of_the_four_is_started_from_tureen_s_applied_shown_again_and_cleared(self):
        four = self.four
        self.assertEqual(list(four.rows), [PLANNING_INSTRUCTIONS, DELEGATING_INSTRUCTIONS, LATER_TASK_INSTRUCTIONS,
                                           SUMMARY_INSTRUCTIONS])
        self.assertFalse(any(words.row.get_expanded() for words in four.rows.values()))
        self.dialog.set_visible_page_name('tools')
        for key, words in four.rows.items():
            with self.subTest(key=key):
                default = self.settings.registry.get(key).default
                apply, folded = four.apply[key], words.row.get_subtitle()
                words.row.set_expanded(True)
                pump_until(lambda: words.field.get_mapped() and words.from_default.get_mapped())
                self.assertEqual((words.text(), words.count.get_text(), words.whose.get_text(), apply.get_sensitive()),
                                 ('', '0 of 8,192 bytes used', 'Left empty, Tureen’s own text is used.', False))
                words.from_default.emit('clicked')
                self.assertEqual((words.text(), words.line.get_visible(), apply.get_sensitive(), self.stored(key)),
                                 (default, False, True, {}))
                words.field.get_buffer().set_text(f'Mine for {key}.')
                apply.emit('clicked')
                pump_until(lambda: self.stored(key) == {'': f'Mine for {key}.'} and not apply.get_sensitive())
                self.assertEqual(words.row.get_subtitle(), f'{folded} · Your own')
        self.dialog.force_close()
        self.settle()
        self.open()
        four = self.four
        for key, words in four.rows.items():
            with self.subTest(key=key, again=True):
                self.assertEqual(words.text(), f'Mine for {key}.')
                words.field.get_buffer().set_text(' \n ')
                self.assertTrue(words.line.get_visible())
                four.apply[key].emit('clicked')
                pump_until(lambda: self.stored(key) == {} and words.stored == '')
                self.assertEqual((words.text(), four.apply[key].get_sensitive()), ('', False))

    def test_a_text_refused_stays_in_its_field_with_why_and_a_change_made_elsewhere_leaves_an_edit(self):
        four = self.four
        words, other = four.rows[PLANNING_INSTRUCTIONS], four.rows[SUMMARY_INSTRUCTIONS]
        other.field.get_buffer().set_text('Not applied.')
        for text, why in (('x' * (OWN_INSTRUCTIONS_BYTES + 1),
                           'agent.planning_instructions must be at most 8192 bytes of text; this is 8193.'),
                          ('a\u202eb', 'agent.planning_instructions: holds a hidden character, U+202E. Remove it.')):
            with self.subTest(why=why):
                words.field.get_buffer().set_text(text)
                self.assertEqual(words.count.has_css_class('error'), len(text) > OWN_INSTRUCTIONS_BYTES)
                four.apply[PLANNING_INSTRUCTIONS].emit('clicked')
                pump_until(lambda: words.notice.get_visible() and words.notice.get_text() == why)
                self.assertEqual((words.text(), self.stored(PLANNING_INSTRUCTIONS), other.notice.get_visible()),
                                 (text, {}, False))
        self.context.engine.set_setting({'key': SUMMARY_INSTRUCTIONS, 'value': 'From elsewhere.'})
        pump_until(lambda: other.stored == 'From elsewhere.')
        self.assertEqual((other.text(), four.apply[SUMMARY_INSTRUCTIONS].get_sensitive()), ('Not applied.', True))


class McpCollectionsPageTests(PageCase):
    """The Collections group of the MCP clients page (step 17, WP-361): a switch for each collection of the library."""

    def prepare(self):
        super().prepare()
        self.notes, self.papers, self.twin = (add_collection(self.storage, name) for name in ('Notes', 'Papers', 'Notes'))
        self.engine = self.context.engine

    @property
    def page(self):
        found = next(row for row in self.dialog.column_rows if type(row) is McpCollections)
        pump_until(lambda: found.loaded)
        return found

    def on(self):
        return {collection_id for collection_id, row in self.page.rows.items() if row.get_active()}

    def test_each_collection_has_a_switch_that_writes_the_ids_shared(self):
        page = self.page
        self.assertEqual([(row.get_title(), row.get_subtitle()) for row in page.rows.values()],
                         [('Notes', '1/1 documents ready')] * 2 + [('Papers', '1/1 documents ready')])
        self.assertEqual((self.on(), self.stored(MCP_COLLECTIONS), page.empty.get_visible()), (set(), {}, False))
        page.rows[self.papers].set_active(True)
        page.rows[self.twin].set_active(True)
        pump_until(lambda: self.stored(MCP_COLLECTIONS) == {'': [self.papers, self.twin]})
        page.rows[self.papers].set_active(False)
        pump_until(lambda: self.stored(MCP_COLLECTIONS) == {'': [self.twin]} and not page._reading)
        self.assertEqual((self.on(), page.notice.get_visible()), ({self.twin}, False))
        # Shared elsewhere: shown here.
        self.engine.set_setting({'key': MCP_COLLECTIONS, 'value': [self.notes]})
        pump_until(lambda: self.on() == {self.notes})

    def test_a_collection_renamed_or_deleted_while_the_page_is_open_is_followed_and_its_id_goes_at_the_next_change(self):
        self.engine.set_setting({'key': MCP_COLLECTIONS, 'value': [self.notes, self.twin]})
        pump_until(lambda: self.on() == {self.notes, self.twin})
        page, kept = self.page, self.page.rows[self.papers]
        self.engine.update_collection({'id': self.papers, 'name': 'Zebra <b>'})
        pump_until(lambda: page.rows[self.papers].get_title() == 'Zebra <b>')
        self.assertIs(page.rows[self.papers], kept)
        self.engine.delete_collection({'id': self.notes})
        pump_until(lambda: list(page.rows) == [self.twin, self.papers])
        self.assertEqual((self.on(), self.stored(MCP_COLLECTIONS)), ({self.twin}, {'': [self.notes, self.twin]}))
        page.rows[self.papers].set_active(True)
        pump_until(lambda: self.stored(MCP_COLLECTIONS) == {'': [self.twin, self.papers]})
        for collection_id in (self.twin, self.papers):
            self.engine.delete_collection({'id': collection_id})
        pump_until(lambda: page.empty.get_visible())
        self.assertEqual((page.rows, page.list.get_visible(), page.empty.get_text()),
                         ({}, False, 'The library has no collections yet.'))

    def test_a_refused_write_is_said_and_the_switch_goes_back(self):
        page = self.page
        with patch.object(type(page.engine), 'set_setting', side_effect=RuntimeError('Not written.')):
            page.rows[self.papers].set_active(True)
            pump_until(lambda: page.notice.get_visible() and self.on() == set())
        self.assertEqual(page.notice.get_text(), 'Not written.')


class DaemonSide:
    """The daemon's calls on MCP over HTTP (`daemon/http`, `daemon/httpToken`, `daemon/newHttpToken`), which an engine
    in process has not, given to it for the page: the state the test sets, told as the daemon tells it, and a token held
    by `HttpToken` over keys in memory. What was asked is counted."""

    def __init__(self, directory):
        self.directory = directory
        self.keys = MemoryKeys()
        self.token = HttpToken(self.keys)
        self.state = {'state': 'off', 'port': 7750}
        self.asked: list = []

    def http_state(self, timeout=None):
        self.asked.append('state')
        return dict(self.state)

    def http_token(self, timeout=None):
        self.asked.append('token')
        self.token.load(make_one=False)
        return {'token': self.token.value(), 'keyring': self.token.keyring}

    def new_http_token(self, timeout=None):
        self.asked.append('new')
        try:
            return {'token': self.token.renew()}
        except CredentialError:
            raise CredentialRefusedError('The keyring is locked, so a new token could not be kept.') from None

    def tell(self, **state):
        """The daemon's notice that the listener is now as `state` says."""
        self.state = state
        GLib.idle_add(lambda: self.directory()._notice({'method': attach.HTTP_CHANGED, 'params': dict(state)}) and False)


class McpHttpPageTests(PageCase):
    """HTTP's group on the MCP clients page (step 5, WP-140): its switch and port, written for every profile; how the
    listener is, in words, as read and as told; the token hidden until shown, copied, and made anew after a question;
    and the lines a client's configuration needs."""

    def prepare(self):
        super().prepare()
        self.side = DaemonSide(lambda: self.context.directory)
        for name in ('http_state', 'http_token', 'new_http_token'):
            setattr(self.context.engine, name, getattr(self.side, name))
        self.copied: list = []

    def page(self) -> McpHttp:
        found = next(row for row in self.dialog.column_rows if type(row) is McpHttp)
        pump_until(lambda: found.loaded)
        return found

    def clipboard(self):
        """What the clipboard holds, read as a program would; emptied again after the test."""
        board = self.dialog.get_clipboard()
        self.addCleanup(board.set_content, None)
        read = []
        board.read_text_async(None, lambda source, result: read.append(source.read_text_finish(result)))
        pump_until(lambda: read)
        return read[0]

    def test_the_switch_and_the_port_are_written_for_every_profile_and_the_state_is_said(self):
        page = self.page()
        self.assertEqual(groups(self.dialog)[-1 - len(SERVERS_GROUPS) - len(FOLDERS_GROUPS)], 'HTTP')
        switch, port = self.row(settings_registry.MCP_HTTP), self.row(settings_registry.MCP_HTTP_PORT)
        self.assertEqual((switch.row.get_title(), port.row.get_title()), ('MCP over HTTP', 'Port for MCP over HTTP'))
        http = self.dialog._groups['mcp_http']
        self.assertEqual(titles(http), ['MCP over HTTP', 'Port for MCP over HTTP', 'Status', 'Token', 'Make a New Token',
                                        'Client Configuration'])
        self.assertEqual((port.row.get_adjustment().get_lower(), port.row.get_adjustment().get_upper()), (1024, 65535))
        self.assertEqual(page.status.get_subtitle(), 'Off')
        self.assertEqual(page.lines_row.get_subtitle(), f'http://127.0.0.1:7750/mcp\nAuthorization: Bearer {mcp_clients.HIDDEN}')
        asked = self.side.asked.count('state')
        switch.row.set_active(True)
        pump_until(lambda: self.stored(settings_registry.MCP_HTTP) == {'': True})
        pump_until(lambda: self.side.asked.count('state') > asked)  # a setting of HTTP changed: read again
        port.row.set_value(8123)
        port.flush()
        pump_until(lambda: self.stored(settings_registry.MCP_HTTP_PORT) == {'': 8123})
        self.assertEqual(self.side.asked.count('token'), 0)  # never asked until shown or copied
        for state, words in (
                ({'state': 'open', 'port': 8123}, 'Open at http://127.0.0.1:8123/mcp'),
                ({'state': 'portInUse', 'port': 8123}, 'Off: port 8123 is in use by another program. Choose another '
                                                       'port.'),
                ({'state': 'keyringLocked', 'port': 8123}, 'Off: the keyring is locked, so the token cannot be read. '
                                                           'Unlock it to use HTTP.'),
                ({'state': 'noKeyring', 'port': 8123}, 'Off: no keyring could be reached to keep the token. HTTP needs '
                                                       'one.'),
                ({'state': 'noToken', 'port': 8123}, 'Closed: there is no token yet'),
                ({'state': 'failed', 'port': 8123, 'message': 'Permission denied'},
                 'Off: the port could not be opened: Permission denied'),
                ({'state': 'off', 'port': 8123}, 'Off')):
            with self.subTest(state=state['state']):
                self.side.tell(**state)
                pump_until(lambda: page.status.get_subtitle() == words)
        self.assertEqual(page.lines_row.get_subtitle(), f'http://127.0.0.1:8123/mcp\nAuthorization: Bearer {mcp_clients.HIDDEN}')
        self.assertFalse(page.notice.get_visible())

    def test_the_token_is_hidden_until_shown_and_copied_whole(self):
        made = self.side.token.load()  # made as HTTP was switched on
        self.assertIsNone(made)
        token = self.side.keys.token
        page = self.page()
        self.side.tell(state='open', port=8124)
        pump_until(lambda: page.status.get_subtitle() == 'Open at http://127.0.0.1:8124/mcp')
        self.assertEqual(page.token_row.get_subtitle(), mcp_clients.HIDDEN)
        self.assertNotIn(token, page.lines_row.get_subtitle())
        page.reveal.set_active(True)
        pump_until(lambda: page.token_row.get_subtitle() == token)
        self.assertEqual(page.lines_row.get_subtitle(), f'http://127.0.0.1:8124/mcp\nAuthorization: Bearer {token}')
        self.assertEqual(page.reveal.get_tooltip_text(), 'Hide Token')
        page.reveal.set_active(False)
        pump_until(lambda: page.token_row.get_subtitle() == mcp_clients.HIDDEN)
        self.assertNotIn(token, page.lines_row.get_subtitle())
        page.copy.emit('clicked')
        self.assertEqual(self.clipboard(), token)
        page.copy_lines.emit('clicked')
        self.assertEqual(self.clipboard(), f'http://127.0.0.1:8124/mcp\nAuthorization: Bearer {token}')
        self.assertEqual(self.side.asked.count('token'), 1)

    def test_a_page_opened_before_any_token_says_so_and_copies_nothing(self):
        page = self.page()
        page.reveal.set_active(True)
        pump_until(lambda: page.token_row.get_subtitle() == 'No token yet: one is made when HTTP is switched on.')
        self.assertFalse(page.copy.get_sensitive() or page.copy_lines.get_sensitive())
        # Switched on, the daemon makes one and tells: the page asks again.
        self.side.token.load()
        self.side.tell(state='open', port=7750)
        pump_until(lambda: page.token_row.get_subtitle() == self.side.keys.token)
        self.assertTrue(page.copy.get_sensitive())
        # The keyring locked: said where the token is.
        self.dialog.force_close()
        self.side.token = HttpToken(self.side.keys)
        self.side.keys.refusing = 'locked'
        self.open()
        page = self.page()
        page.reveal.set_active(True)
        pump_until(lambda: page.token_row.get_subtitle() == 'Off: the keyring is locked, so the token cannot be read. '
                                                            'Unlock it to use HTTP.')

    def test_a_new_token_is_made_after_a_question_and_replaces_the_old(self):
        self.side.token.load()
        old = self.side.keys.token
        page = self.page()
        page.reveal.set_active(True)
        pump_until(lambda: page.token_row.get_subtitle() == old)
        presented: list = []
        with patch.object(mcp_clients.Adw.AlertDialog, 'present', lambda dialog, parent: presented.append(dialog)):
            page.renew.emit('clicked')
            (question,) = presented
            self.assertEqual(question.get_heading(), 'Make a New Token?')
            self.assertEqual(question.get_body(), 'Clients using the current token stop working until they are given '
                                                  'the new one.')
            question.emit('response', 'cancel')
            self.assertNotIn('new', self.side.asked)
            page.renew.emit('clicked')
            presented[-1].emit('response', 'renew')
        pump_until(lambda: self.side.keys.token != old and page.token_row.get_subtitle() == self.side.keys.token)
        self.assertEqual(self.side.asked.count('new'), 1)
        self.assertIn(self.side.keys.token, page.lines_row.get_subtitle())
        # The keyring locked: refused, said, and the old one kept.
        kept = self.side.keys.token
        self.side.keys.refusing = 'locked'
        with patch.object(mcp_clients.Adw.AlertDialog, 'present', lambda dialog, parent: presented.append(dialog)):
            page.renew.emit('clicked')
            presented[-1].emit('response', 'renew')
        pump_until(lambda: page.notice.get_visible())
        self.assertEqual(page.notice.get_text(), 'The keyring is locked, so a new token could not be kept.')
        self.assertEqual((self.side.keys.token, page.token_row.get_subtitle()), (kept, kept))
        self.assertTrue(page.renew.get_sensitive())
