"""Preferences: rows built from descriptors, the default host row, and how the dialog is opened."""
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
from src import drafts
from src.app_context import AppContext
from src.engine.client import EngineClient
from src.engine.settings import SettingCalls
from src.host_manager import HostEditDialog, HostManagerDialog
from src.main import TureenApplication
from src.preferences import PreferencesDialog
from src.runtime import Runtime
from src.settings_descriptors import Descriptor, Group, Page, Registry
from src.widgets import setting_rows
from src.widgets.setting_rows import SettingRow
from src.window import TureenWindow
from provider_fixture import provider_patch
from test_ui import pump_until
import window_modes

ROOT = Path(__file__).resolve().parents[1]
GROUP = Group('test', Page('test', lambda: 'Test page'), lambda: 'Test group')


def _shown(key, kind, default, label, **more):
    return Descriptor(key, kind, default, label=lambda: label, help=lambda: f'Help for {label}', group=GROUP,
                      shown=True, **more)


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
    Descriptor('t.hidden', 'switch', False, label=lambda: 'Placed but not shown', group=GROUP),
    Descriptor('t.unplaced', 'number', 3, label=lambda: 'Not placed'),
    Descriptor('t.model', 'model', None, nullable=True, label=lambda: 'A model', group=GROUP),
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

    def test_a_model_setting_has_no_row_yet(self):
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
                                    group=GROUP, shown=True) if d.key == 't.number' else d for d in SHOWN)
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
        self.assertEqual(len(self.context.directory._listeners['settings']), subscribers - 1)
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
        row, = self.dialog.column_rows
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
        self.make_views()

    def prepare(self):
        self.temp = tempfile.TemporaryDirectory()
        self.runtime = Runtime(self.temp.name).start()
        self.context = self.runtime.context
        self.storage = self.context.storage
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
        row, = dialog.column_rows
        return row

    def names(self, row):
        model = row.row.get_model()
        return [model.get_string(i) for i in range(model.get_n_items())]

    def test_the_action_opens_one_dialog_and_closing_it_leaves_nothing(self):
        subscribers = len(self.context.directory._listeners['settings'])
        dialog = self.open()
        self.window.lookup_action('preferences').activate(None)
        self.assertEqual(self.window.get_dialogs().get_n_items(), 1)
        self.assertIs(self.window.preferences, dialog)
        self.assertEqual(len(self.context.directory._listeners['settings']), subscribers + 1)
        # Nothing the app reads yet is shown: the General page, its Hosts group and the default host.
        self.assertEqual(titles(dialog), ['Default Host'])
        page = dialog.get_visible_page()
        self.assertEqual((page.get_name(), page.get_title()), ('general', 'General'))
        dialog.close()
        pump_until(lambda: self.window.preferences is None)
        self.assertEqual(len(self.context.directory._listeners['settings']), subscribers)
        self.assertEqual(self.window.get_dialogs().get_n_items(), 0)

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


# Preferences with no database connection (`window_modes`).
NO_DATABASE = {'SettingRowTests': window_modes.ALL, 'PreferencesWindowTests': window_modes.ALL}
NO_DATABASE_EXCLUDED: dict = {}
window_modes.no_database(globals(), NO_DATABASE, NO_DATABASE_EXCLUDED)
