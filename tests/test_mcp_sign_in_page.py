"""Signing in to an outside MCP server from its page in Preferences (WP-358; `widgets.mcp_servers`): the row and its
button in each state, the site said before a browser opens, a sign-in given up from the dialog and from the row, a
browser that does not open, signing out confirmed and not, and the id and secret of a client of the person's own. Over an
engine in process (`test_mcp_servers_page.ServersPageCase`) against the scripted servers of `test_mcp_sign_in_calls.Site`.

No browser is opened: what opens an address is a stand-in, and the toolkit's launcher fails the test that reaches it."""
import threading
import unittest
from unittest.mock import patch

from gi.repository import Adw, GLib, Gtk

from src.widgets import mcp_servers as page
from test_mcp_servers_page import WAIT, ServersPageCase
from test_mcp_sign_in import open_page
from test_mcp_sign_in_calls import Site, keeping
from test_ui import pump_until

SIGNED_OUT = ('Signed out', 'This server asks you to sign in.')
WAITING = ('Signing in…', 'Finish in your browser, or give it up.')


def texts(widget) -> list:
    """The text of every label and the tooltip of every widget below `widget`, and itself."""
    found = [widget.get_label()] if isinstance(widget, Gtk.Label) else []
    found += [widget.get_tooltip_text() or '']
    child = widget.get_first_child()
    while child is not None:
        found += texts(child)
        child = child.get_next_sibling()
    return found


class PageCase(ServersPageCase):
    def setUp(self):
        super().setUp()
        self.site = Site(self)
        self.signing = self.site.signing
        self.host = self.signing.url.removeprefix('http://')
        self.holder._sign_in_options, self.holder._signed = Site.options(), keeping(self)
        self.opened: list = []  # the addresses handed to the browser's stand-in
        self.opens = True  # whether it opens
        self.follows = True  # whether the person signs in there
        browser = patch.object(page, 'open_address', self.browser)
        browser.start()
        self.addCleanup(browser.stop)
        launcher = patch.object(Gtk, 'UriLauncher', side_effect=AssertionError('The real launcher was reached'))
        self.launcher = launcher.start()
        self.addCleanup(launcher.stop)
        self.addCleanup(lambda: self.assertEqual(self.launcher.mock_calls, []))

    def browser(self, _window, address, done):
        self.opened.append(address)
        if self.opens and self.follows:
            threading.Thread(target=open_page, args=(address,), daemon=True).start()
        GLib.idle_add(lambda: done(self.opens) and False)

    def added(self, **fields) -> str:
        return self.engine.add_server(dict({'name': 'tracker', 'transport': 'http', 'url': self.site.url}, **fields))['id']

    def opened_editor(self, **fields):
        self.id = self.added(**fields)
        return self.editor(self.id)

    @staticmethod
    def row(editor) -> tuple:
        return editor.sign_row.get_title(), editor.sign_row.get_subtitle()

    @staticmethod
    def button(editor) -> list:
        return [button.get_label() for button in (editor.sign_in_button, editor.give_up_button, editor.sign_out_button)
                if button.get_visible()]

    def says(self, editor, *row):
        pump_until(lambda: self.row(editor) == row, timeout=WAIT)

    def asked(self, editor):
        """"Sign In…" pressed, and the site found: the sign-in's dialog."""
        editor.sign_in_button.emit('clicked')
        asking = editor.sign_dialog
        self.assertEqual((asking.dialog.get_heading(), asking.dialog.get_body()),
                         ('Sign In to tracker', 'Finding where to sign in…'))
        self.assertFalse(asking.dialog.has_response('open'))
        pump_until(lambda: asking.dialog.has_response('open'), timeout=WAIT)
        return asking

    @staticmethod
    def answer(dialog, response):
        """A dialog's button pressed: its answer, and the dialog closed."""
        dialog.emit('response', response)
        dialog.force_close()

    def signed_in(self, editor):
        self.answer(self.asked(editor).dialog, 'open')
        self.says(editor, 'Signed in', f'At {self.host}.')


class RowTests(PageCase):
    def test_a_server_is_signed_in_to_and_out_of_from_its_page(self):
        editor = self.opened_editor()
        self.assertEqual((self.row(editor), self.button(editor)),
                         (('Sign-in', 'This server has not asked you to sign in.'), ['Sign In…']))
        self.assertEqual((self.signing.seen, self.site.harness.posts), ([], []))  # opening the page asks nothing
        asking = self.asked(editor)
        self.assertEqual(asking.dialog.get_body(),
                         f'Tureen will open {self.host} in your browser to sign in to tracker.')
        self.assertEqual((asking.dialog.get_default_response(), asking.dialog.get_close_response(),
                          asking.dialog.get_response_appearance('open')),
                         ('open', 'cancel', Adw.ResponseAppearance.SUGGESTED))
        self.assertEqual(self.opened, [])
        address = asking.opens
        self.assertIn('state=', address)
        self.assertFalse([text for text in texts(self.dialog) if 'state=' in text])  # it is on no widget
        self.answer(asking.dialog, 'open')
        self.says(editor, 'Signed in', f'At {self.host}.')
        self.assertEqual((self.opened, asking.opens, editor.sign_dialog), ([address], None, None))
        self.assertEqual(self.button(editor), ['Sign Out'])
        editor.sign_out_button.emit('clicked')
        pump_until(lambda: editor.sign_note.get_text(), timeout=WAIT)
        self.assertEqual(editor.sign_note.get_text(),
                         f'Signed out. {self.host} confirmed that it took the sign-in back.')
        self.says(editor, *SIGNED_OUT)
        self.assertEqual(self.button(editor), ['Sign In…'])
        pump_until(lambda: self.subtitle(self.id).startswith('Asks you to sign in'), timeout=WAIT)
        self.asked(editor)
        self.assertEqual(editor.sign_note.get_text(), '')  # what was said of the last one goes with the next

    def test_a_sign_out_not_confirmed_says_so(self):
        self.signing.metadata.pop('revocation_endpoint')
        editor = self.opened_editor()
        self.signed_in(editor)
        editor.sign_out_button.emit('clicked')
        pump_until(lambda: editor.sign_note.get_text(), timeout=WAIT)
        self.assertEqual(editor.sign_note.get_text(), f'Signed out here. {self.host} did not confirm that it took the '
                                                      'sign-in back: it may still count there until it ends.')

    def test_each_state_s_words_and_button(self):
        editor = self.opened_editor()
        failed = {'code': 'refused', 'words': 'It said no <b>.'}
        for sign_in, row, button in (
                ({'state': None, 'waiting': False}, ('Sign-in', 'This server has not asked you to sign in.'), 'Sign In…'),
                ({'state': 'signedOut', 'waiting': False}, SIGNED_OUT, 'Sign In…'),
                ({'state': 'again', 'why': 'ended', 'waiting': False}, ('Sign in again', 'Your sign-in has ended.'),
                 'Sign In…'),
                ({'state': 'again', 'why': 'moved', 'waiting': False},
                 ('Sign in again', 'This server now signs in at another site.'), 'Sign In…'),
                ({'state': 'again', 'why': 'rights', 'waiting': False},
                 ('Sign in again', 'This server asks for more rights than you gave.'), 'Sign In…'),
                ({'state': 'signedIn', 'site': 'as.example', 'waiting': False}, ('Signed in', 'At as.example.'), 'Sign Out'),
                ({'state': 'again', 'why': 'ended', 'waiting': True}, WAITING, 'Give Up'),
                ({'state': 'signedOut', 'waiting': False, 'failed': failed}, ('Signed out', 'It said no <b>.'),
                 'Sign In…')):
            with self.subTest(sign_in=sign_in):
                editor.server = dict(editor.server, signIn=sign_in)
                editor._fill_sign_in()
                self.assertEqual((self.row(editor), self.button(editor)), (row, [button]))
        for state, words in (('signedOut', 'Asks you to sign in'), ('again', 'Asks you to sign in'),
                             ('signedIn', 'Not started')):
            server = dict(editor.server, signIn={'state': state, 'waiting': False})
            self.assertEqual(page.state_words(server), words)
        self.assertEqual(page.state_words(dict(server, state={'state': 'off'})), 'Off')

    def test_only_a_saved_server_over_http_without_its_own_header_has_the_row(self):
        editor = self.opened_editor(headers={'Authorization': 'Bearer x'})
        self.assertFalse(editor.sign_row.get_visible())
        self.assertTrue(editor.header_note.get_visible())
        self.assertEqual(editor.header_note.get_text(), 'A server given an Authorization header is not signed in to.')
        editor = self.editor()
        self.assertFalse(editor.sign_group.get_visible())
        editor.transport.set_selected(1)
        pump_until(lambda: editor.sign_group.get_visible())
        self.assertEqual((editor.sign_row.get_visible(), editor.header_note.get_visible(),
                          editor.client_row.get_visible(), editor.client_row.get_expanded()), (False, False, True, False))


class GiveUpTests(PageCase):
    def test_given_up_from_the_dialog_and_from_the_row(self):
        editor = self.opened_editor()
        asking = self.asked(editor)
        self.answer(asking.dialog, 'cancel')
        self.says(editor, 'Signed out', 'The sign-in was given up.')
        self.assertEqual((asking.opens, editor.sign_dialog, self.opened), (None, None, []))
        self.assertEqual(self.signing.of('/authorize'), [])
        self.follows = False  # left in the browser
        self.answer(self.asked(editor).dialog, 'open')
        self.says(editor, *WAITING)
        self.assertEqual(self.button(editor), ['Give Up'])
        editor.give_up_button.emit('clicked')
        self.says(editor, 'Signed out', 'The sign-in was given up.')
        self.assertEqual(self.button(editor), ['Sign In…'])

    def test_given_up_while_it_is_finding(self):
        entered, let_go, guard = threading.Event(), threading.Event(), self.site.guard
        self.addCleanup(let_go.set)

        def held(handler):
            entered.set()
            let_go.wait(WAIT)
            return guard(handler)
        editor = self.opened_editor()
        self.site.harness.options['guard'] = held
        editor.sign_in_button.emit('clicked')
        pump_until(entered.is_set, timeout=WAIT)
        self.answer(editor.sign_dialog.dialog, 'cancel')
        pump_until(lambda: self.row(editor)[1] == 'The sign-in was given up.', timeout=WAIT)
        self.assertEqual(self.opened, [])

    def test_a_page_left_before_the_browser_gives_it_up_and_after_it_does_not(self):
        editor = self.opened_editor()
        asking = self.asked(editor)
        editor.close()
        self.assertTrue(asking.over)
        pump_until(lambda: not self.signs()['waiting'], timeout=WAIT)
        self.assertEqual(self.signs()['failed']['code'], 'givenUp')
        self.dialog.pop_subpage()
        pump_until(lambda: self.page.editor is None, timeout=WAIT)
        self.follows = False
        editor = self.editor(self.id)
        self.answer(self.asked(editor).dialog, 'open')
        self.says(editor, *WAITING)
        editor.close()
        self.assertEqual(open_page(self.opened[0]).count('Tureen is signed in.'), 1)
        pump_until(lambda: self.signs()['state'] == 'signedIn', timeout=WAIT)
        # A sign-in that ended well has the server's tools read once, on its own thread (WP-459): the test ends when that
        # read has, or its last write meets a storage that is closing (CI, 2026-12-31).
        pump_until(lambda: self.engine.get_server({'id': self.id})['state']['state'] not in ('notStarted', 'starting')
                   and self.storage.writer.idle, timeout=WAIT)

    def signs(self) -> dict:
        return self.engine.get_server({'id': self.id})['signIn']


class BrowserTests(PageCase):
    def test_a_site_that_signs_in_for_another_is_said(self):
        port = self.host.rpartition(':')[2]
        self.signing.metadata['authorization_endpoint'] = f'http://localhost:{port}/authorize'
        editor = self.opened_editor()
        self.assertEqual(self.asked(editor).dialog.get_body(),
                         f'Tureen will open localhost:{port} in your browser to sign in to tracker.\n'
                         f'localhost:{port} signs in for {self.host}.')

    def refused_to_open(self, editor):
        self.opens = False
        asking = self.asked(editor)
        first = asking.dialog
        self.answer(first, 'open')
        pump_until(lambda: asking.dialog is not first and asking.copy_button.get_mapped(), timeout=WAIT)
        return asking

    def test_a_browser_that_does_not_open_leaves_the_address_to_copy(self):
        editor = self.opened_editor()
        asking = self.refused_to_open(editor)
        address = asking.address
        self.assertEqual((asking.dialog.get_heading(), asking.dialog.get_body()),
                         ('The Browser Did Not Open',
                          'Open this address in your browser to go on. It is for you alone.'))
        self.assertEqual((address.get_text(), address.get_selectable()), (self.opened[0], True))
        with patch.object(Gtk.Button, 'get_clipboard') as clipboard:
            asking.copy_button.emit('clicked')
        clipboard.return_value.set.assert_called_once_with(self.opened[0])
        self.answer(asking.dialog, 'close')
        self.assertEqual((address.get_text(), asking.opens, editor.sign_dialog), ('', None, None))
        self.says(editor, *WAITING)  # closing it gives nothing up
        open_page(self.opened[0])
        self.says(editor, 'Signed in', f'At {self.host}.')

    def test_given_up_where_the_browser_does_not_open(self):
        editor = self.opened_editor()
        asking = self.refused_to_open(editor)
        self.answer(asking.dialog, 'cancel')
        self.says(editor, 'Signed out', 'The sign-in was given up.')
        self.assertIsNone(asking.opens)

    def test_the_launcher_s_failure_is_told_without_its_words(self):
        """The function itself, over a stand-in for the toolkit's launcher."""
        made: list = []

        class Launcher:
            def __init__(self, uri):
                self.uri = uri

            def launch(self, window, cancellable, done):
                done(self, None)

            def launch_finish(self, _result):
                if 'bad' in self.uri:
                    raise GLib.Error(f'cannot open {self.uri}')
                return True
        self.launcher.side_effect = Launcher
        real = open_address
        for uri in ('https://a.example/bad', 'https://a.example/good'):
            real(None, uri, made.append)
        self.assertEqual(made, [False, True])
        self.launcher.reset_mock()


class ClientTests(PageCase):
    def test_a_site_that_takes_no_unknown_program_opens_the_expander_and_an_id_signs_in(self):
        self.signing.metadata.pop('client_id_metadata_document_supported')
        self.signing.metadata.pop('registration_endpoint')
        editor = self.opened_editor()
        self.assertFalse(editor.client_row.get_expanded())
        editor.sign_in_button.emit('clicked')
        pump_until(lambda: 'enter a client id' in self.row(editor)[1], timeout=WAIT)
        self.assertEqual((self.row(editor)[0], editor.sign_dialog, editor.client_row.get_expanded()),
                         ('Signed out', None, True))
        editor.client_id.set_text('mine')
        editor.client_secret.set_text('marker-secret')
        server = self.saved(editor, 'tracker')
        self.assertEqual(server['client_id'], 'mine')
        self.assertIn('marker-secret', self.keys.server_secrets[(self.id, 'signIn', 'client')])
        pump_until(lambda: self.page.servers[0]['clientId'] == 'mine', timeout=WAIT)
        editor = self.editor(self.id)
        self.assertEqual((editor.client_id.get_text(), editor.client_secret.get_text(), editor.client_secret.get_title()),
                         ('mine', '', 'Client Secret (kept in the keyring)'))
        self.saved(editor, 'tracker')  # left empty, it stays
        self.assertIn('marker-secret', self.keys.server_secrets[(self.id, 'signIn', 'client')])
        editor = self.editor(self.id)
        self.signed_in(editor)
        self.assertEqual(self.signing.of('/authorize')[-1]['client_id'], ['mine'])


# Before any test puts its stand-in there.
open_address = page.open_address

if __name__ == '__main__':
    unittest.main()
