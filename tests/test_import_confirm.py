"""The settings file in the window (step 9, WP-229): Preferences' General page exports it and imports it, and what an
import leaves waiting is confirmed in a dialog of its own, a change at a time, by its switch. A real window over a
real engine in process, its keys in memory, the file chooser stood in for (`Gtk.FileDialog`); no host, server or
model is reached. Needs a display.

An export writes a file the check reads and no secret is in; an import sets what applies at once, opens the
confirmation, applies only the changes switched on and says what came of each, and Preferences shows what changed
without being opened again; Dismiss applies nothing, and closing the dialog otherwise leaves the import waiting, the
General page's row offering it; a change that is not importable has no switch and says why, one refused as it is
applied says why too; a file the engine refuses, or one too large, is said in an alert, the latter before any call; a
command's import is told once and offered by a toast, an import missed is offered as the window becomes active, once,
and several are taken oldest first. A window attaching to its daemon again is `test_window_daemon`'s."""
import json
import os
import shutil
import tempfile
import unittest
import uuid
from contextlib import ExitStack
from unittest.mock import patch

from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from host_kit import MemoryKeys
from provider_fixture import provider_patch
from src import drafts, import_words, settings_changes, settings_file
from src.engine.artifacts import read_whole, write_whole
from src.main import TureenApplication
from src.preferences import PreferencesDialog, RulesList, SettingsFileRows
from src.runtime import Runtime
from src.settings_registry import default_registry
from src.widgets import import_confirm
from src.widgets.import_confirm import ImportConfirm
from src.window import TureenWindow
from test_preferences import groups, titles
from test_ui import pump_until

WAIT = 20
KEY = 'sk-window-planted-5e1f'
ENV_SECRET = 'env-window-secret-9b3c'
GHOST = {'name': 'Ghost', 'provider': 'ollama'}


def chooser(method, path):
    """`Gtk.FileDialog`'s `method` (open or save) stood in for: it answers `path` at once, or a cancel for None."""
    def finish(dialog, result):
        if path is None:
            raise GLib.Error('Dismissed by user')
        return Gio.File.new_for_path(path)
    return (patch.object(Gtk.FileDialog, method, lambda dialog, parent, cancel, done: done(dialog, None)),
            patch.object(Gtk.FileDialog, f'{method}_finish', finish))


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK smoke tests require a display')
class ImportWindowCase(unittest.TestCase):
    def setUp(self):
        writable = os.path.isdir('/var/tmp') and os.access('/var/tmp', os.W_OK)
        self.root = os.path.realpath(tempfile.mkdtemp(prefix='tureen-import-window-',
                                                      dir='/var/tmp' if writable else None))
        self.addCleanup(shutil.rmtree, self.root, True)
        self.home = os.path.join(self.root, 'home')
        os.makedirs(self.home)
        self.runtime = Runtime(os.path.join(self.root, 'data'), credentials=MemoryKeys()).start()
        self.context = self.runtime.context
        self.storage = self.context.storage
        self.db = self.storage.db
        self.db.folders.environ = {'HOME': self.home}
        self.engine = self.runtime.engine
        self.stack = ExitStack()
        for name, value in [('list_models', ['test']), ('show_model', {'capabilities': ['completion']}),
                            ('list_decision_models', []), ('list_image_models', [])]:
            self.stack.enter_context(provider_patch(name, return_value=value))
        self.toasts: list = []
        added = Adw.ToastOverlay.add_toast
        self.stack.enter_context(patch.object(Adw.ToastOverlay, 'add_toast',
                                              lambda overlay, toast: (self.toasts.append(toast.get_title()),
                                                                      added(overlay, toast))[1]))
        self.app = TureenApplication('0.0.0')
        self.app.set_application_id('io.github.jackrabbithanna.Tureen.Test' + uuid.uuid4().hex)
        self.app.set_flags(Gio.ApplicationFlags.NON_UNIQUE)
        self.app.register(None)
        self.addCleanup(self.cleanup)
        self.window = TureenWindow(application=self.app, context=self.runtime.window_context())
        self.window.present()
        pump_until(lambda: self.window.get_mapped() and self.context.services.idle, timeout=WAIT)
        self.imports = self.window.imports

    def cleanup(self):
        for dialog in (self.imports.view.dialog if self.imports.view else None, self.imports.alert):
            if dialog is not None:
                dialog.force_close()
        for tab in self.window.tabs():
            tab.draft.close(discard=True)
            tab.chat_input.cancel_fetches()
        self.settle()
        self.runtime.stop()
        self.window.destroy()
        self.stack.close()

    def settle(self):
        pump_until(lambda: self.context.services.idle and self.storage.writer.idle
                   and not self.storage.pending_callbacks and not drafts.writing(), timeout=WAIT)

    # What a test does.

    def click(self, widget):
        """A button as the person meets it: on screen and sensitive, then clicked."""
        pump_until(lambda: widget.get_mapped() and widget.get_sensitive(), timeout=WAIT)
        widget.emit('clicked')

    def switch_on(self, view, change_id, by_row=False):
        """A change's switch turned on as a person does: the switch, or the row it activates."""
        switch = view.switches[change_id]
        pump_until(lambda: switch.get_mapped() and switch.get_sensitive(), timeout=WAIT)
        (view.rows[change_id] if by_row else switch).activate()
        pump_until(lambda: switch.get_active(), timeout=WAIT)

    def preferences(self) -> PreferencesDialog:
        dialog = self.window.show_preferences()
        pump_until(lambda: dialog.get_mapped() and dialog.loaded, timeout=WAIT)
        return dialog

    @staticmethod
    def file_rows(dialog) -> SettingsFileRows:
        return next(row for row in dialog.column_rows if isinstance(row, SettingsFileRows))

    def document(self, **members) -> dict:
        """A settings file of the stores as they are, with `members` in place of theirs."""
        made = json.loads(read_whole(self.engine, self.engine.export_settings()['artifactId'])[0])
        made.update(members)
        return made

    def written(self, document, name='tureen-settings.json') -> str:
        path = os.path.join(self.root, name)
        with open(path, 'wb') as file:
            file.write(document if isinstance(document, bytes) else json.dumps(document).encode('utf-8'))
        return path

    def command_import(self, document, filename='from-a-command.json') -> dict:
        """An import another client makes, as `tureen settings import` does."""
        data = json.dumps(document).encode('utf-8')
        artifact = write_whole(self.engine, data, 'application/json')['artifactId']
        return self.engine.import_settings({'artifactId': artifact, 'filename': filename})

    def import_in_window(self, dialog, path):
        """Import… clicked on the General page and `path` chosen."""
        rows = self.file_rows(dialog)
        with ExitStack() as stack:
            for stood in chooser('open', path):
                stack.enter_context(stood)
            self.click(rows.import_button)
        return rows

    def opened(self) -> ImportConfirm:
        pump_until(lambda: self.imports.view is not None and self.imports.view.dialog.get_mapped(), timeout=WAIT)
        return self.imports.view

    def waiting(self) -> list:
        return [entry['importId'] for entry in self.engine.waiting_imports()['imports']]

    def turns(self):
        return [row['value'] for row in self.db.settings.rows('limits.max_turns')]


class ExportTests(ImportWindowCase):
    def test_export_writes_a_file_the_check_reads_with_no_secret_and_says_where(self):
        self.engine.add_host({'name': 'Router', 'url': 'https://openrouter.ai/api', 'provider': 'openrouter',
                              'apiKey': KEY})
        self.engine.add_server({'name': 'local-files', 'transport': 'stdio', 'command': '/bin/true',
                                'environment': {'API_TOKEN': {'secret': ENV_SECRET}}, 'isEnabled': False})
        self.engine.set_setting({'key': 'limits.max_turns', 'value': 6})
        dialog = self.preferences()
        rows = self.file_rows(dialog)
        self.assertIn('Settings File', groups(dialog))
        # Cancelled: nothing is written and nothing said.
        cancel = chooser('save', None)
        with cancel[0], cancel[1]:
            self.click(rows.export_button)
        self.settle()
        self.assertEqual(rows.export_row.get_subtitle() or '', '')
        path = os.path.join(self.root, 'out', 'mine.json')
        os.makedirs(os.path.dirname(path))
        save = chooser('save', path)
        with save[0], save[1]:
            self.click(rows.export_button)
        pump_until(lambda: bool(rows.export_row.get_subtitle()), timeout=WAIT)
        self.assertEqual(rows.export_row.get_subtitle(), f'Written: {path}\nNo key or other secret is in the file.')
        with open(path, 'rb') as file:
            data = file.read()
        made = json.loads(data)
        settings_file.check(made)
        self.assertIn({'key': 'limits.max_turns', 'profile': '', 'value': 6}, made['settings'])
        for secret in (KEY, ENV_SECRET):
            self.assertNotIn(secret.encode(), data)
        self.assertEqual(next(host for host in made['hosts'] if host['name'] == 'Router')['apiKey'],
                         {'secret': True})

    def test_an_export_says_how_many_rules_of_projects_it_left_out(self):
        project = self.engine.put_project({'name': 'Heron'})['project']['id']
        self.db.rules.add('tool', 'deny', tool='kit_network', project_id=project)
        rows = self.file_rows(self.preferences())
        path = os.path.join(self.root, 'left.json')
        save = chooser('save', path)
        with save[0], save[1]:
            self.click(rows.export_button)
        pump_until(lambda: bool(rows.export_row.get_subtitle()), timeout=WAIT)
        self.assertEqual(rows.export_row.get_subtitle(), f'Written: {path}\nNo key or other secret is in the file.\n'
                                                         '1 approval rule of a project is not in the file.')


class ConfirmTests(ImportWindowCase):
    def test_three_changes_wait_one_is_set_two_switched_on_are_applied_and_preferences_shows_them(self):
        dialog = self.preferences()
        rules = next(row for row in dialog.column_rows if isinstance(row, RulesList))
        pump_until(lambda: rules.loaded, timeout=WAIT)
        turns = dialog.setting_rows['limits.max_turns']
        self.assertEqual(turns.row.get_text(), '')  # no limit, by default
        document = self.document(
            settings=[{'key': 'notify.approval', 'profile': '', 'value': False},
                      {'key': 'limits.max_turns', 'profile': '', 'value': 7}],
            rules=[{'kind': 'command', 'effect': 'allow', 'profile': '', 'prefix': ['ls', '-l']}],
            roles=[{'name': 'critic', 'kind': 'decision', 'binding': None}])
        self.import_in_window(dialog, self.written(document, 'carried.json'))
        view = self.opened()
        # The notice of the window's own import is not offered as a toast.
        self.assertEqual(self.toasts, [])
        self.assertEqual(self.db.settings.rows('notify.approval')[0]['value'], False)
        self.assertEqual(view.dialog.get_title(), 'Import Settings')
        self.assertEqual(groups(view.page), ['carried.json', 'Applied', 'Settings', 'Rules', 'Roles'])
        self.assertEqual(titles(view.applied_group), ['A run waits for an answer (notify.approval): Off'])
        self.assertEqual([view.rows[change_id].get_title() for change_id in ('settings[2]', 'rules[1]', 'roles[1]')],
                         ['Set Maximum turns (limits.max_turns)',
                          'Add a rule: Always allow commands starting with ls -l', 'Add the role critic'])
        self.assertEqual(view.rows['settings[2]'].get_subtitle(), '7, was Unlimited')
        self.assertEqual([switch.get_active() for switch in view.switches.values()], [False, False, False])
        self.assertFalse(view.apply_button.get_sensitive())
        self.switch_on(view, 'settings[2]')
        self.switch_on(view, 'rules[1]', by_row=True)
        self.assertTrue(view.apply_button.get_sensitive())
        self.click(view.apply_button)
        pump_until(lambda: view.result is not None, timeout=WAIT)
        self.assertEqual(view.result, {'applied': ['settings[2]', 'rules[1]'], 'refused': [], 'unchanged': []})
        self.assertEqual(groups(view.result_page), ['2 changes applied'])
        self.assertEqual(titles(view.result_page), ['Set Maximum turns (limits.max_turns)',
                                                    'Add a rule: Always allow commands starting with ls -l'])
        self.assertFalse(view.apply_button.get_visible() or view.dismiss_button.get_visible())
        self.click(view.close_button)
        pump_until(lambda: self.imports.view is None, timeout=WAIT)
        # The stores hold just what was switched on; the role that was not is not made, and nothing waits.
        self.assertEqual(self.turns(), [7])
        self.assertEqual([(rule['kind'], rule['prefix']) for rule in self.db.rules.rules()],
                         [('command', ['ls', '-l'])])
        self.assertNotIn('critic', [role['name'] for role in self.engine.list_roles()['roles']])
        self.assertEqual(self.waiting(), [])
        # Preferences, open all along, shows them: the setting's row and the Tools page's rules.
        pump_until(lambda: turns.row.get_text() == '7', timeout=WAIT)
        pump_until(lambda: 'Always allow commands starting with ls -l'
                   in [row.get_title() for row in rules.rows.values()], timeout=WAIT)
        # Waited for, as the others above: the page hears that nothing waits from a notice of its own.
        waiting_row = self.file_rows(dialog).waiting_row
        pump_until(lambda: not waiting_row.get_visible(), timeout=WAIT)

    def test_dismiss_applies_nothing_and_closing_otherwise_leaves_the_import_waiting_and_offered_on_the_page(self):
        dialog = self.preferences()
        rows = self.file_rows(dialog)
        document = self.document(settings=[{'key': 'limits.max_turns', 'profile': '', 'value': 7}])
        self.import_in_window(dialog, self.written(document))
        view = self.opened()
        import_id = view.import_id
        view.dialog.close()  # as Escape or the close button do
        pump_until(lambda: self.imports.view is None, timeout=WAIT)
        self.assertEqual(self.waiting(), [import_id])
        pump_until(lambda: rows.waiting_row.get_visible(), timeout=WAIT)
        self.assertEqual(rows.waiting_row.get_title(), '1 import waits for confirmation')
        self.click(rows.review_button)
        view = self.opened()
        self.assertEqual(view.import_id, import_id)
        self.click(view.dismiss_button)
        pump_until(lambda: self.imports.view is None, timeout=WAIT)
        self.assertEqual((self.waiting(), self.turns()), ([], []))
        pump_until(lambda: not rows.waiting_row.get_visible(), timeout=WAIT)

    def test_a_change_not_importable_has_no_switch_and_one_refused_as_it_is_applied_says_why(self):
        gone = os.path.join(self.root, 'gone')
        document = self.document(
            folders=[{'path': gone}],
            rules=[{'kind': 'tool', 'effect': 'allow', 'profile': '', 'tool': 'generate_text', 'host': GHOST,
                    'model': 'g'}],
            settings=[{'key': 'limits.max_turns', 'profile': '', 'value': 4}])
        self.import_in_window(self.preferences(), self.written(document))
        view = self.opened()
        self.assertEqual(groups(view.page)[1:], ['Granted Folders', 'Settings', 'Rules'])
        self.assertNotIn('folders[1]', view.switches)
        self.assertEqual(view.rows['folders[1]'].get_subtitle(),
                         f'Cannot Be Imported: There is no folder at {gone}.')
        self.assertIn('It names the host Ghost (ollama), which is not here.', view.rows['rules[1]'].get_subtitle())
        self.switch_on(view, 'rules[1]')
        self.switch_on(view, 'settings[1]')
        self.click(view.apply_button)
        pump_until(lambda: view.result is not None, timeout=WAIT)
        self.assertEqual(groups(view.result_page), ['1 change applied', 'Not Applied'])
        self.assertEqual(titles(view.result_page),
                         ['Set Maximum turns (limits.max_turns)',
                          'Add a rule: Always allow Generate Text to use g on Ghost (ollama)'])
        self.assertIn('It names the host Ghost (ollama), which is not here.', _subtitles(view.result_page))
        self.assertEqual((self.turns(), self.db.rules.rules()), ([4], []))

    def test_a_file_the_engine_refuses_and_one_too_large_are_said_in_an_alert_the_latter_before_any_call(self):
        dialog = self.preferences()
        before = self.document()
        refused = dict(before, format='something-else')
        self.import_in_window(dialog, self.written(refused))
        pump_until(lambda: self.imports.alert is not None, timeout=WAIT)
        self.assertEqual(self.imports.alert.get_heading(), 'Settings File Not Imported')
        self.assertEqual(self.imports.alert.get_body(), 'format: this is not a Tureen settings file.')
        self.imports.alert.force_close()
        self.imports.alert = None
        large = self.written(b' ' * (settings_changes.MOST_BYTES + 1), 'large.json')
        calls: list = []
        # Nothing is uploaded, so nothing can be imported: the file is refused before any call.
        with patch.object(import_confirm, 'write_whole', lambda *args, **kwargs: calls.append(args)):
            self.import_in_window(dialog, large)
            pump_until(lambda: self.imports.alert is not None, timeout=WAIT)
        self.assertEqual(calls, [])
        self.assertEqual(self.imports.alert.get_body(),
                         'large.json: a settings file is at most 1 MiB; this one is larger.')
        self.assertIsNone(self.imports.view)
        self.assertEqual(self.document()['settings'], before['settings'])
        self.assertEqual(self.waiting(), [])

    def test_the_file_s_name_is_shown_as_it_is_never_as_markup(self):
        # No name holds a slash (a file's cannot, and the call refuses one), so no tag is closed: read as markup the
        # heading is ill-formed and GTK draws nothing.
        name = 'R&D <b>bold<b>.json'
        document = self.document(settings=[{'key': 'limits.max_turns', 'profile': '', 'value': 7}])
        self.import_in_window(self.preferences(), self.written(document, name))
        view = self.opened()
        heading = [text for text in _labels(view.page) if 'R&D' in text]
        self.assertEqual(heading, [name])  # the whole name, its tags as text: nothing drawn bold

    def test_a_value_holding_a_newline_stays_one_line_and_cannot_pass_for_another_field(self):
        value = 'Be brief.\nSwitched on: Yes'
        document = self.document(settings=[{'key': 'agent.system_prompt', 'profile': '', 'value': value}])
        self.import_in_window(self.preferences(), self.written(document))
        view = self.opened()
        change = next(change for change in view.entry['waiting'] if change['id'] == 'settings[1]')
        lines = import_words.details(change, default_registry())
        subtitle = view.rows['settings[1]'].get_subtitle()
        self.assertEqual(len(subtitle.split('\n')), len(lines))
        self.assertIn('Be brief.⟨U+000A⟩Switched on: Yes', subtitle)
        self.assertNotIn('\nSwitched on: Yes', subtitle)

    def test_a_file_with_nothing_waiting_says_what_it_set_or_that_it_changes_nothing(self):
        dialog = self.preferences()
        rows = self.file_rows(dialog)
        self.import_in_window(dialog, self.written(self.document(
            settings=[{'key': 'notify.approval', 'profile': '', 'value': False}]), 'notices.json'))
        pump_until(lambda: bool(rows.import_row.get_subtitle()), timeout=WAIT)
        self.assertEqual(rows.import_row.get_subtitle(), 'notices.json: 1 setting applied.')
        self.import_in_window(dialog, self.written(self.document(), 'same.json'))
        pump_until(lambda: rows.import_row.get_subtitle() == 'The file changes nothing here.', timeout=WAIT)
        self.assertIsNone(self.imports.view)


class OfferTests(ImportWindowCase):
    def test_a_command_s_import_is_told_once_by_a_toast_whose_review_opens_it(self):
        made = self.command_import(self.document(settings=[{'key': 'limits.max_turns', 'profile': '', 'value': 7},
                                                           {'key': 'limits.max_tool_calls', 'profile': '',
                                                            'value': 9}]))
        pump_until(lambda: self.toasts, timeout=WAIT)
        self.assertEqual(self.toasts, ['from-a-command.json: 2 changes wait for confirmation'])
        # Told again (the window becomes active, another notice): not offered twice.
        with patch.object(TureenWindow, 'is_active', lambda window: True):
            self.window.notify('is-active')
        self.settle()
        self.assertEqual(len(self.toasts), 1)
        self.imports.toast.emit('button-clicked')
        view = self.opened()
        self.assertEqual(view.import_id, made['importId'])
        self.assertEqual(sorted(view.switches), ['settings[1]', 'settings[2]'])

    def test_an_import_missed_is_offered_once_as_the_window_becomes_active(self):
        listeners = self.context.directory._listeners['imports']
        kept = list(listeners)
        listeners.clear()  # the notice missed, as by a window that was not told
        try:
            made = self.command_import(self.document(settings=[{'key': 'limits.max_turns', 'profile': '',
                                                                'value': 7}]), 'missed.json')
            self.settle()
        finally:
            listeners.extend(kept)
        self.assertEqual(self.toasts, [])
        with patch.object(TureenWindow, 'is_active', lambda window: True):
            self.window.notify('is-active')
            pump_until(lambda: self.toasts, timeout=WAIT)
            self.window.notify('is-active')
            self.settle()
        self.assertEqual(self.toasts, ['missed.json: 1 change waits for confirmation'])
        self.assertIn(made['importId'], self.imports.offered)

    def test_several_imports_are_taken_oldest_first(self):
        first = self.command_import(self.document(settings=[{'key': 'limits.max_turns', 'profile': '', 'value': 7}]),
                                    'first.json')
        second = self.command_import(self.document(settings=[{'key': 'limits.max_turns', 'profile': '',
                                                              'value': 8}]), 'second.json')
        pump_until(lambda: len(self.imports.waiting) == 2, timeout=WAIT)
        dialog = self.preferences()
        rows = self.file_rows(dialog)
        pump_until(lambda: rows.waiting_row.get_title() == '2 imports wait for confirmation', timeout=WAIT)
        self.click(rows.review_button)
        view = self.opened()
        self.assertEqual((view.import_id, groups(view.page)[0]), (first['importId'], 'first.json'))
        self.click(view.dismiss_button)
        pump_until(lambda: self.imports.view is not None and self.imports.view is not view, timeout=WAIT)
        view = self.opened()
        self.assertEqual((view.import_id, groups(view.page)[0]), (second['importId'], 'second.json'))
        self.switch_on(view, 'settings[1]')
        self.click(view.apply_button)
        pump_until(lambda: view.result is not None, timeout=WAIT)
        self.click(view.close_button)
        pump_until(lambda: self.imports.view is None, timeout=WAIT)
        self.settle()
        self.assertIsNone(self.imports.view)  # none is left to open
        self.assertEqual((self.waiting(), self.turns()), ([], [8]))
        pump_until(lambda: not rows.waiting_row.get_visible(), timeout=WAIT)


def _labels(widget):
    """What each label inside `widget` shows, as drawn (its text, markup taken out)."""
    found = []
    child = widget.get_first_child()
    while child is not None:
        if isinstance(child, Gtk.Label):
            found.append(child.get_text())
        found.extend(_labels(child))
        child = child.get_next_sibling()
    return found


def _subtitles(widget):
    found = []
    child = widget.get_first_child()
    while child is not None:
        if isinstance(child, Adw.ActionRow) and child.get_subtitle():
            found.append(child.get_subtitle())
        found.extend(_subtitles(child))
        child = child.get_next_sibling()
    return found


if __name__ == '__main__':
    unittest.main()
