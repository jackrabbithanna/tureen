"""The warning on the first start after version 19 removed the old sessions, through the application's own start."""
import contextlib
import sqlite3
import unittest
import uuid
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from gi.repository import Adw, Gdk, Gio, Gtk

from legacy_schema import database_at
from provider_fixture import provider_patch
from src import database, runtime
from src.app_context import AppContext
from src.database import DatabaseManager
from src.main import TureenApplication
from test_ui import pump_until
from test_upgrade import UpgradeCase

HEADING = 'Earlier History Was Not Carried Over'
UPGRADED = 'Database Upgraded'
# A later version than 19, as a future upgrade would add.
LATER = database.MIGRATIONS + ['CREATE TABLE later(id INTEGER PRIMARY KEY);']


def widgets(widget):
    yield widget
    child = widget.get_first_child()
    while child is not None:
        yield from widgets(child)
        child = child.get_next_sibling()


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK smoke tests require a display')
class UpgradeWarningTests(UpgradeCase):
    def setUp(self):
        super().setUp()
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        for name, value in [('list_models', ['test']), ('show_model', {'capabilities': ['completion']}),
                            ('list_decision_models', []), ('list_image_models', [])]:
            self.stack.enter_context(provider_patch(name, return_value=value))

    def start(self, migrations=None):
        """Start the application as a user does, on the test's folder: its start-up window opens the database on
        its own thread, then the main window. Returns the window and the alert dialogs presented on it."""
        app = TureenApplication('0.0.0')
        app.set_application_id('io.github.jackrabbithanna.Tureen.Test' + uuid.uuid4().hex)
        app.set_flags(Gio.ApplicationFlags.NON_UNIQUE)
        app.register(None)
        presented = []
        present = Adw.AlertDialog.present

        def presenting(dialog, parent):
            presented.append(dialog)
            present(dialog, parent)

        def open_context(storage_dir=None, progress=None, credentials=None):
            return AppContext(str(self.folder), progress=progress, credentials=credentials)
        with contextlib.ExitStack() as patches:
            patches.enter_context(patch.object(runtime, 'AppContext', side_effect=open_context))
            patches.enter_context(patch('src.main.Adw.AlertDialog.present', presenting))
            if migrations is not None:
                patches.enter_context(patch.object(database, 'MIGRATIONS', migrations))
            app.activate()
            pump_until(lambda: app.main_window() is not None, timeout=30)
        window = app.main_window()
        self.addCleanup(self.quit, app)
        return window, presented

    def quit(self, app):
        """What the window's own shutdown leaves done: every write saved, the runtime stopped, the windows gone."""
        window = app.main_window()
        if window is None:
            return
        storage = window.context.storage
        for tab in window.tabs():
            tab.draft.close(discard=True)
            tab.chat_input.cancel_fetches()
            if hasattr(tab, 'picker'):
                tab.picker.input.cancel_fetches()
        pump_until(lambda: window.context.services.idle and storage.writer.idle and not storage.pending_callbacks)
        window.runtime.stop()
        for opened in app.get_windows():
            opened.destroy()

    def respond(self, window, dialog):
        """Click the dialog's one response, as the user does."""
        self.assertIs(window.get_visible_dialog(), dialog)
        button, = [widget for widget in widgets(dialog) if isinstance(widget, Gtk.Button) and widget.get_label() == 'Close']
        button.emit('clicked')
        storage = window.context.storage
        pump_until(lambda: window.get_visible_dialog() is None and storage.writer.idle and not storage.pending_callbacks)

    def assertWarning(self, window, presented, backup):
        self.assertEqual([dialog.get_heading() for dialog in presented], [HEADING])
        dialog, = presented
        body = dialog.get_body()
        for kept in ('Chats, comparisons, model conversations, decisions, images and unsent drafts',
                     'hosts, knowledge collections and API keys were kept', 'kept until you remove it',
                     'Older versions of Tureen cannot open'):
            self.assertIn(kept, body)
        path = dialog.get_extra_child()
        self.assertTrue(path.get_selectable())
        self.assertEqual(path.get_label(), backup)
        self.assertTrue(Path(backup).is_absolute())
        self.assertIn('.pre-v19-', backup)
        # The file named holds the old sessions.
        with contextlib.closing(sqlite3.connect(f'file:{backup}?mode=ro', uri=True)) as conn:
            self.assertEqual(conn.execute('SELECT count(*) FROM chats').fetchone()[0], 6)
        return dialog

    def test_an_upgraded_release_warns_once_naming_the_backup(self):
        self.release_0_21_0()
        window, presented = self.start()
        backup = window.context.storage.backup_path
        dialog = self.assertWarning(window, presented, backup)
        self.assertEqual(window.context.storage.owed_notice(), {'backup_path': backup})
        self.respond(window, dialog)
        self.assertIsNone(window.context.storage.owed_notice())
        self.quit(window.get_application())
        # Read once, it is not shown again.
        window, presented = self.start()
        self.assertEqual(presented, [])
        self.assertIsNone(window.get_visible_dialog())
        self.quit(window.get_application())
        # A later upgrade has its own notice, and only that.
        window, presented = self.start(LATER)
        later = window.context.storage.backup_path
        self.assertIn('.pre-v20-', later)
        self.assertEqual([dialog.get_heading() for dialog in presented], [UPGRADED])
        self.assertIn(later, presented[0].get_body())

    def test_a_warning_not_read_is_shown_at_the_next_start(self):
        self.release_0_21_0()
        # The start that upgraded ended before the window opened, as in a crash.
        upgraded = DatabaseManager(str(self.path))
        backup = upgraded.backup_path
        upgraded.close()
        window, presented = self.start()
        self.assertIsNone(window.context.storage.backup_path)
        self.assertWarning(window, presented, backup)
        # Quit without reading it.
        self.quit(window.get_application())
        window, presented = self.start()
        dialog = self.assertWarning(window, presented, backup)
        self.respond(window, dialog)
        self.quit(window.get_application())
        window, presented = self.start()
        self.assertEqual(presented, [])

    def test_a_warning_not_read_is_shown_in_place_of_a_later_upgrade_notice(self):
        self.release_0_21_0()
        DatabaseManager(str(self.path)).close()
        window, presented = self.start(LATER)
        self.assertIn('.pre-v20-', window.context.storage.backup_path)
        self.assertEqual(len(list(self.folder.glob('*.pre-v19-*.bak'))), 1)
        self.assertWarning(window, presented, str(next(self.folder.glob('*.pre-v19-*.bak'))))

    def test_a_new_database_warns_of_nothing(self):
        window, presented = self.start()
        self.assertEqual(presented, [])
        self.assertIsNone(window.context.storage.owed_notice())

    def test_an_upgrade_that_removes_no_sessions_shows_the_upgrade_notice(self):
        database_at(self.path, 19).close()
        window, presented = self.start(LATER)
        self.assertEqual([dialog.get_heading() for dialog in presented], [UPGRADED])
        self.assertIn(window.context.storage.backup_path, presented[0].get_body())
        self.assertIsNone(window.context.storage.owed_notice())


if __name__ == '__main__':
    unittest.main()
