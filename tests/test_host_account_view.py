"""The host editor's part Account (WP-354), over the socket and a loopback gateway: read once as the editor of a saved
gateway opens and again by its button, never otherwise; each figure said, an unknown one as unknown, and why a request
failed."""
import unittest

from gi.repository import Adw, Gdk, Gtk

import window_modes
from host_kit import with_engine
from src.host_manager import HostEditDialog, HostManagerDialog
from src.providers import PROVIDERS
from test_cloud import CloudStorageFixture
from test_host_account import (BALANCE, CREDIT, GATE, LEFT, LIMIT, LIMITED, NOT_READ, NO_LIMIT, OPEN, REFUSAL, SPENT,
                               Accounts)
from test_ui import pump_until

ASKING = 'Asking the host…'


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK smoke tests require a display')
class AccountPartTests(Accounts, CloudStorageFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.serve_accounts()
        with_engine(self.context)
        window_modes.connect(self)
        self.window = Adw.Window()
        self.window.set_content(Gtk.Box())
        self.window.present()
        self.manager = HostManagerDialog(self.context)
        self.manager.present(self.window)

    def tearDown(self):
        self.server.free.set()
        self.manager.force_close()
        self.window.destroy()
        pump_until(lambda: self.context.services.idle)
        super().tearDown()

    def save(self, kind):
        return self.storage.save_host('Gate', self.url, provider=kind, api_key='gateway-secret')

    def edit(self, host=None):
        self.context.directory.load()  # what the store was given straight, as its notice would bring it
        self.manager.show_edit_dialog(self.context.directory.host(host['id']) if host else None)
        dialog = self.window.get_visible_dialog()
        self.assertIsInstance(dialog, HostEditDialog)
        return dialog

    def parts(self, dialog):
        """The figures as they stand: a list for each part, of (title, value)."""
        found, part = [], dialog.account_parts.get_first_child()
        while part is not None:
            rows, row = [], part.get_first_child()
            while row is not None:
                rows.append((row.get_title(), row.get_subtitle()))
                row = row.get_next_sibling()
            found.append(rows)
            part = part.get_next_sibling()
        return found

    def read(self, dialog):
        pump_until(dialog.account_button.get_sensitive)
        return self.parts(dialog)

    def test_it_is_asked_once_as_the_editor_opens_and_again_by_the_button_and_never_otherwise(self):
        host = self.save('openrouter')
        self.tell(LIMITED, {'data': CREDIT})
        self.server.free.clear()
        dialog = self.edit(host)
        self.assertTrue(dialog.account_box.get_visible())
        self.assertEqual((dialog.account_status.get_text(), dialog.account_status.get_visible(), self.parts(dialog),
                          dialog.account_button.get_sensitive()), (ASKING, True, [], False))
        self.server.free.set()
        self.assertEqual(self.read(dialog), [SPENT + LIMIT, LEFT])
        self.assertFalse(dialog.account_status.get_visible())
        once = ['/api/v1/key', '/api/v1/credits']
        self.assertEqual(self.asked, once)
        # Another type chosen shows none, and the host's own again asks nothing.
        for kind in ('vercel', 'ollama', 'openrouter'):
            dialog.provider_dropdown.set_selected(list(PROVIDERS).index(kind))
            self.assertIs(dialog.account_box.get_visible(), kind == 'openrouter')
        dialog.name_entry.set_text('Renamed')
        self.assertEqual(self.parts(dialog), [SPENT + LIMIT, LEFT])
        self.tell(OPEN, {'data': CREDIT})
        dialog.account_button.emit('clicked')
        self.assertEqual((dialog.account_status.get_text(), self.parts(dialog)), (ASKING, []))
        self.assertEqual(self.read(dialog), [SPENT + NO_LIMIT, LEFT])
        self.assertEqual(self.asked, once * 2)

    def test_a_key_refused_the_balance_and_a_figure_not_given(self):
        host = self.save('openrouter')
        self.tell(LIMITED, refused=403)
        dialog = self.edit(host)
        self.assertEqual(self.read(dialog), [SPENT + LIMIT, NOT_READ])
        self.tell(dict(LIMITED, usage_daily=None, limit_remaining='some'), {'data': {}})
        dialog.account_button.emit('clicked')
        key, account = self.read(dialog)
        self.assertEqual([title for title, value in key if value == 'Unknown'],
                         ['This key has spent today (UTC)', 'Left of this key’s limit'])
        self.assertEqual(account, [('Account balance', 'Unknown'), ('The account has spent', 'Unknown')])

    def test_vercel_s_and_a_failure_said_in_the_part_while_the_editor_works_on(self):
        host = self.save('vercel')
        self.tell(refused=500)
        dialog = self.edit(host)
        self.assertEqual(self.read(dialog), [])
        self.assertEqual(dialog.account_status.get_text(), f'The account could not be read: {REFUSAL}')
        self.assertTrue(dialog.account_status.has_css_class('error'))
        self.assertTrue(dialog.get_response_enabled('save'))
        self.tell(credits=BALANCE)
        dialog.account_button.emit('clicked')
        self.assertFalse(dialog.account_status.has_css_class('error'))
        self.assertEqual(self.read(dialog), [GATE])

    def test_a_host_being_added_and_one_of_another_type_have_none(self):
        dialog = self.edit()
        for kind in PROVIDERS:
            dialog.provider_dropdown.set_selected(list(PROVIDERS).index(kind))
            self.assertFalse(dialog.account_box.get_visible(), kind)
        dialog.force_close()
        dialog = self.edit(self.storage.get_all_hosts()[0])
        self.assertFalse(dialog.account_box.get_visible())
        pump_until(lambda: self.context.services.idle)
        self.assertEqual(self.server.received, [])


if __name__ == '__main__':
    unittest.main()
