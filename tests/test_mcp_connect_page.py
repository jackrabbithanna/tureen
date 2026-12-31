"""Connect on an outside MCP server's page in Preferences (step 24, WP-459; `widgets.mcp_servers`): a server reached by
an address added, signed in to and its tools accepted without leaving the page, and each way that ends early, after which
the server stays saved, what was typed stays, and Connect begins again. Over an engine in process against the scripted
servers of `test_mcp_sign_in_calls.Site`, with `test_mcp_sign_in_page.PageCase`'s stand-in for the browser.

Every wait is for what it asserts. A dialog is answered once, by its close response."""
import threading
import unittest
from unittest.mock import patch

from gi.repository import Adw

from src.credentials import ABSENT, LOCKED
from test_mcp_client_forms import tool
from test_mcp_client_http import Harness
from test_mcp_servers_page import LATER, WAIT
from test_mcp_sign_in import open_page
from test_mcp_sign_in_calls import Site
from test_mcp_sign_in_page import PageCase, texts
from test_ui import pump_until

ASKS = 'tracker asks you to sign in'
GIVEN_UP = ('Connect', 'The sign-in was given up.')
FOUND = ('1 tool found', '')
NAME_RULE = ('A server’s name may hold letters and digits, with single hyphens or underscores between them, up to 32 '
             'characters.')


def listed(listbox) -> list:
    found, row = [], listbox.get_first_child()
    while row is not None:
        found.append((row.get_title(), row.get_subtitle()))
        row = row.get_next_sibling()
    return found


class ConnectCase(PageCase):
    def form(self, name='tracker', url=None):
        """A new server's page, filled in."""
        editor = self.editor()
        if not self.flatpak:
            editor.transport.set_selected(1)
        editor.name.set_text(name)
        editor.url.set_text(url or self.site.url)
        return editor

    @staticmethod
    def stands(editor) -> tuple:
        return editor.connect_row.get_title(), editor.connect_row.get_subtitle()

    def until_stands(self, editor, *row):
        pump_until(lambda: self.stands(editor) == row, timeout=WAIT)

    @staticmethod
    def buttons(editor) -> list:
        return [button.get_label() for button in (editor.connect_button, editor.stop_button, editor.accept_button)
                if button.get_visible()]

    @staticmethod
    def suggested(editor) -> list:
        return [button.get_label() for button in (editor.connect_button, editor.save_button)
                if button.has_css_class('suggested-action')]

    @staticmethod
    def press(editor):
        assert editor.connect_button.get_visible() and editor.connect_button.get_sensitive()
        editor.connect_button.emit('clicked')

    @staticmethod
    def reply(dialog, response):
        """A dialog answered as its button does, once."""
        dialog.set_close_response(response)
        dialog.force_close()

    def dialog_of(self, editor):
        """Connect pressed, the server saved and the site found: the sign-in's dialog."""
        self.press(editor)
        pump_until(lambda: editor.sign_dialog is not None and editor.sign_dialog.dialog.has_response('open'), timeout=WAIT)
        return editor.sign_dialog

    def connected(self, editor):
        """Signed in from the dialog, and the tools found."""
        self.reply(self.dialog_of(editor).dialog, 'open')
        self.until_stands(editor, *FOUND)

    def accepted(self, editor, name='tracker') -> dict:
        """Accept Tools pressed, and the page left by itself: the server, each of its tools accepted."""
        self.assertTrue(editor.accept_button.get_visible())
        editor.accept_button.emit('clicked')
        pump_until(lambda: self.page.editor is None, timeout=WAIT)
        server = self.store.named(name)
        tools = self.store.tool_list(server['id'])
        self.assertTrue(tools)
        self.assertEqual([row['mark'] for row in tools], [None] * len(tools))
        return server

    def at_rest(self, editor, *row):
        """The way ended early, as the row says: the server saved, the page and what was typed there, Connect again."""
        self.until_stands(editor, *row)
        self.assertEqual((self.buttons(editor), editor.connect_button.get_sensitive(), editor.connect_spinner.get_visible()),
                         (['Connect'], True, False))
        self.assertIs(self.page.editor, editor)
        self.assertEqual((editor.name.get_text(), editor.url.get_text(), editor.url.get_sensitive()),
                         ('tracker', self.site.url, True))
        self.assertIsNotNone(self.store.named('tracker'))
        pump_until(lambda: editor.remove_group.get_visible(), timeout=WAIT)

    def leave(self):
        self.page.row.get_ancestor(Adw.PreferencesDialog).pop_subpage()
        pump_until(lambda: self.page.editor is None, timeout=WAIT)


class WholeWayTests(ConnectCase):
    def test_a_server_that_asks_for_no_sign_in_is_connected_to_and_its_tools_accepted(self):
        harness = Harness({'form': 'second', 'tools': [tool('look', 'Looks <i>.', title='Look <b> & see'),
                                                       tool('add', 'Adds.')]})
        self.addCleanup(harness.stop)
        editor = self.form('notes', harness.url)
        self.assertEqual((self.stands(editor), self.buttons(editor), self.suggested(editor)),
                         (('Connect', ''), ['Connect'], ['Connect']))
        self.press(editor)
        self.assertEqual((self.stands(editor), self.buttons(editor), editor.url.get_sensitive()),
                         (('Connecting…', ''), ['Cancel'], False))
        self.until_stands(editor, '2 tools found', '')
        self.assertEqual(listed(editor.connect_list), [('add', 'Adds.'), ('Look <b> & see', 'Looks <i>.')])
        shown = texts(editor.connect_list)
        self.assertTrue('Look <b> & see' in shown and 'Looks <i>.' in shown)  # as plain text
        self.assertEqual((self.store.servers(), self.suggested(editor)), ([], ['Save']))  # nothing is kept yet
        self.assertEqual(self.buttons(editor), ['Accept Tools'])
        self.accepted(editor, 'notes')
        pump_until(lambda: self.registered() == ['notes__add', 'notes__look'], timeout=WAIT)
        self.assertEqual(self.opened, [])

    def test_a_server_that_asks_for_a_sign_in_is_saved_signed_in_to_and_its_tools_accepted(self):
        editor = self.form()
        said: list = []
        editor.connect_row.connect('notify::title', lambda row, _spec: said.append(row.get_title()))
        asking = self.dialog_of(editor)
        self.assertEqual((self.stands(editor), self.buttons(editor), self.opened), ((ASKS, 'Saved.'), [], []))
        self.assertEqual(self.store.named('tracker')['url'], self.site.url)
        self.assertEqual(asking.dialog.get_body(), f'Tureen will open {self.host} in your browser to sign in to tracker.\n'
                                                   'The server was saved.')
        self.reply(asking.dialog, 'open')
        self.until_stands(editor, *FOUND)
        self.assertEqual(said, ['Connecting…', ASKS, 'Finish in your browser', 'Signed in. Reading its tools…',
                                '1 tool found'])
        self.assertEqual((len(self.opened), listed(editor.connect_list)), (1, [('look', 'Looks.')]))
        self.says(editor, 'Signed in', f'At {self.host}.')
        self.assertEqual(self.button(editor), ['Sign Out'])
        self.accepted(editor)
        self.assertEqual(len(self.store.servers()), 1)

    def test_a_line_over_the_tools_found_says_which_the_server_marks_for_chats(self):
        read_only = {'readOnlyHint': True}
        for name, tools, line in (
                ('none', [tool('look'), tool('add', annotations={'readOnlyHint': False})],
                 'The server hasn’t marked these tools read-only. You can use them in Agents.' + LATER),
                ('some', [tool('look', annotations=read_only), tool('see', annotations=read_only), tool('add')],
                 'The server marks 2 of 3 tools read-only for chats.' + LATER),
                ('all', [tool('look', annotations=read_only), tool('see', annotations=read_only)], None),
                ('empty', [], None)):
            with self.subTest(name=name):
                harness = Harness({'form': 'second', 'tools': tools})
                self.addCleanup(harness.stop)
                editor = self.form(name, harness.url)
                self.press(editor)
                self.assertIsNone(self.line(editor))
                self.until_stands(editor, f'{len(tools)} tools found' if tools else 'The server started and offers no tools.',
                                  '')
                self.assertEqual(self.line(editor), line)
                self.assertEqual(self.store.servers(), [])  # said before anything is accepted
                self.leave()

    @staticmethod
    def line(editor):
        return editor.connect_note.get_text() if editor.connect_note.get_visible() else None

    def test_no_such_line_stands_while_a_sign_in_is_asked_nor_after_a_failure(self):
        self.site.harness.script.versions = [[tool('look', 'Looks.')]]
        editor = self.form()
        asking = self.dialog_of(editor)
        self.assertEqual((self.stands(editor), self.line(editor)), ((ASKS, 'Saved.'), None))
        self.reply(asking.dialog, 'open')
        self.until_stands(editor, *FOUND)
        self.assertEqual(self.line(editor), 'The server hasn’t marked this tool read-only. You can use it in Agents.'
                         + LATER)
        # Another address, at which nothing answers: what was found goes, its line too.
        editor.url.set_text('http://127.0.0.1:9/mcp')
        pump_until(lambda: self.buttons(editor) == ['Connect'], timeout=WAIT)
        self.assertIsNone(self.line(editor))
        self.press(editor)
        pump_until(lambda: not editor.connecting and editor.connect_row.get_subtitle(), timeout=WAIT)
        self.assertTrue(editor.connect_row.get_subtitle().startswith('The server could not be reached: '))
        self.assertIsNone(self.line(editor))

    def test_a_server_saved_and_signed_out_is_connected_to(self):
        editor = self.opened_editor()
        self.connected(editor)
        self.accepted(editor)
        pump_until(lambda: self.page.server(self.id)['toolCounts']['accepted'] == 1, timeout=WAIT)
        editor = self.editor(self.id)
        self.assertEqual(self.suggested(editor), ['Save'])  # it was connected to before
        editor.sign_out_button.emit('clicked')
        self.says(editor, 'Signed out', 'This server asks you to sign in.')
        self.connected(editor)
        self.accepted(editor)

    def test_save_alone_keeps_a_new_server_s_page_open_and_leaves_a_saved_one_s(self):
        editor = self.form()
        editor.headers.add('X-Key', 'hush', True, False)
        editor.save_button.emit('clicked')
        self.at_rest(editor, 'Connect', 'Saved. Connect to sign in, if it asks, and to choose its tools.')
        self.assertEqual((editor.page.get_title(), self.suggested(editor), self.site.harness.posts),
                         ('tracker', ['Connect'], []))
        server = self.store.named('tracker')
        self.assertEqual(self.keys.server_secret(server['id'], 'headers', 'X-Key'), 'hush')
        _row, _name, value, secret, kept = editor.headers.entries[0]
        self.assertEqual((value.get_text(), secret.get_active(), kept), ('', True, True))  # not shown again
        pump_until(lambda: server['id'] in self.page.rows and self.subtitle(server['id']) == 'Not started\nNo tool is '
                           'accepted yet: connect to the server to accept its tools.', timeout=WAIT)
        self.saved(editor, 'tracker')

    def test_the_way_a_server_is_started_swaps_test_and_connect(self):
        editor = self.editor()
        self.assertEqual((editor.test_group.get_visible(), editor.connect_group.get_visible(), self.suggested(editor)),
                         (True, False, ['Save']))
        editor.transport.set_selected(1)
        self.assertEqual((editor.test_group.get_visible(), editor.connect_group.get_visible(), self.suggested(editor)),
                         (False, True, ['Connect']))
        editor.transport.set_selected(0)
        self.assertEqual((editor.test_group.get_visible(), editor.connect_group.get_visible()), (True, False))

    def test_another_address_typed_takes_back_what_was_found(self):
        editor = self.opened_editor()
        self.connected(editor)
        editor.url.set_text(self.site.url + '/other')
        self.assertEqual((self.stands(editor), self.buttons(editor), editor.tested, self.suggested(editor)),
                         (('Connect', ''), ['Connect'], None, ['Connect']))


class NameTests(ConnectCase):
    def test_a_name_that_cannot_be_saved_is_said_before_anything_is_sent(self):
        self.added(name='Notes')
        pump_until(lambda: self.page.servers, timeout=WAIT)
        editor = self.form('')
        for name, words in (('', NAME_RULE), ('two  words', NAME_RULE),
                            ('Tureen', 'The name tureen is Tureen’s own; choose another name for this server.'),
                            ('nOTES', 'Another server is already named Notes.')):
            with self.subTest(name=name):
                editor.name.set_text(name)
                self.press(editor)
                self.assertEqual((self.stands(editor), editor.test_job), (('Connect', words), None))
        self.assertEqual((self.site.harness.posts, self.opened, len(self.store.servers())), ([], [], 1))

    def test_a_name_only_the_engine_knows_is_taken_is_said_in_the_same_place(self):
        editor = self.form()
        self.added()
        pump_until(lambda: self.page.servers, timeout=WAIT)
        with patch.object(self.page, 'servers', []):
            self.press(editor)
            self.until_stands(editor, 'Connect', 'Another server is already named tracker.')
        self.assertEqual((self.opened, len(self.store.servers()), editor.server), ([], 1, None))

    def test_a_name_taken_as_the_tools_are_accepted_leaves_them_found(self):
        editor = self.opened_editor()
        self.connected(editor)
        self.added(name='notes')
        pump_until(lambda: len(self.page.servers) == 2, timeout=WAIT)
        editor.name.set_text('notes')
        editor.accept_button.emit('clicked')
        self.assertEqual(self.stands(editor), ('1 tool found', 'Another server is already named notes.'))
        editor.name.set_text('tracker-2')
        self.accepted(editor, 'tracker-2')


class EndedEarlyTests(ConnectCase):
    def test_cancelled_while_it_is_tried(self):
        entered, let_go, guard = threading.Event(), threading.Event(), self.site.guard
        self.addCleanup(let_go.set)

        def held(handler):
            entered.set()
            let_go.wait(WAIT)
            return guard(handler)
        self.site.harness.options['guard'] = held
        editor = self.form()
        self.press(editor)
        pump_until(entered.is_set, timeout=WAIT)
        editor.stop_button.emit('clicked')
        self.until_stands(editor, 'Connect', 'Connecting was cancelled.')
        self.assertEqual((self.buttons(editor), self.store.servers()), (['Connect'], []))

    def test_given_up_at_each_step_and_then_gone_through(self):
        editor = self.form()
        # While it is found where to sign in: the first asking of the site is held.
        entered, let_go = threading.Event(), threading.Event()
        self.addCleanup(let_go.set)
        guard = self.site.guard

        def held(handler):
            if handler.path.startswith('/.well-known/'):
                entered.set()
                let_go.wait(WAIT)
            return guard(handler)
        self.site.harness.options['guard'] = held
        self.press(editor)
        pump_until(entered.is_set, timeout=WAIT)
        self.assertFalse(editor.sign_dialog.dialog.has_response('open'))
        self.reply(editor.sign_dialog.dialog, 'cancel')
        self.at_rest(editor, *GIVEN_UP)
        let_go.set()
        self.idle()
        # In the dialog, its site said.
        self.reply(self.dialog_of(editor).dialog, 'cancel')
        self.at_rest(editor, *GIVEN_UP)
        self.idle()
        self.assertEqual(self.opened, [])
        # With the browser open: by the sign-in's own row, then by Connect's.
        self.follows = False
        for button in (editor.give_up_button, editor.stop_button):
            self.reply(self.dialog_of(editor).dialog, 'open')
            self.until_stands(editor, 'Finish in your browser', '')
            pump_until(lambda: self.button(editor) == ['Give Up'], timeout=WAIT)
            self.assertEqual(self.buttons(editor), ['Cancel'])
            button.emit('clicked')
            self.at_rest(editor, *GIVEN_UP)
        self.follows = True
        self.connected(editor)
        self.accepted(editor)

    def idle(self):
        """Wait until no sign-in is under way."""
        server = self.store.named('tracker')
        pump_until(lambda: not self.engine.get_server({'id': server['id']})['signIn']['waiting'], timeout=WAIT)

    def test_a_refusal_at_the_site_is_said_and_connect_begins_again(self):
        self.signing.answer = {'code': None, 'error': 'access_denied', 'error_description': 'Not <b> today.'}
        editor = self.form()
        self.reply(self.dialog_of(editor).dialog, 'open')
        pump_until(lambda: 'Not <b> today.' in self.stands(editor)[1], timeout=WAIT)
        self.at_rest(editor, 'Connect', self.stands(editor)[1])
        self.signing.answer = {}
        self.connected(editor)

    def test_a_browser_that_does_not_open(self):
        self.opens = False
        editor = self.form()

        def address_shown():
            asking = self.dialog_of(editor)
            first = asking.dialog
            self.reply(first, 'open')
            pump_until(lambda: asking.dialog is not first and asking.copy_button.get_mapped(), timeout=WAIT)
            return asking
        asking = address_shown()
        self.assertEqual(asking.address.get_text(), self.opened[0])
        self.reply(asking.dialog, 'cancel')
        self.at_rest(editor, *GIVEN_UP)
        self.idle()
        self.reply(address_shown().dialog, 'close')
        self.assertEqual(self.stands(editor), ('Finish in your browser', ''))
        open_page(self.opened[1])
        self.until_stands(editor, *FOUND)

    def test_a_keyring_that_keeps_nothing(self):
        editor = self.form()
        for found, words in ((ABSENT, 'No keyring could be reached, and a sign-in is kept nowhere else, so you cannot '
                                      'sign in to a server.'),
                             (LOCKED, 'The keyring is locked, and a sign-in is kept nowhere else: unlock it and try '
                                      'again.')):
            with self.subTest(found=found):
                self.keys.refusing = found
                self.press(editor)
                self.at_rest(editor, 'Connect', words)
        self.assertEqual(self.opened, [])
        self.keys.refusing = None
        self.connected(editor)

    def test_a_server_given_an_authorization_header_is_led_to_no_browser(self):
        editor = self.form()
        editor.headers.add('Authorization', 'Bearer x', False, False)
        self.press(editor)
        self.until_stands(editor, 'Connect', 'The server tracker is given an Authorization header: remove that header '
                                             'first, then sign in.')
        self.assertEqual((self.opened, editor.sign_dialog, self.store.servers()), ([], None, []))

    def test_a_site_that_takes_no_unknown_program_asks_for_an_id_and_connect_goes_on_with_it(self):
        self.signing.metadata.pop('client_id_metadata_document_supported')
        self.signing.metadata.pop('registration_endpoint')
        editor = self.form()
        self.press(editor)
        pump_until(lambda: 'enter a client id' in self.stands(editor)[1], timeout=WAIT)
        self.at_rest(editor, 'Connect', self.stands(editor)[1])
        self.assertTrue(editor.client_row.get_expanded())
        editor.client_id.set_text('mine')
        editor.client_secret.set_text('marker-secret')
        self.connected(editor)
        self.assertEqual(self.signing.of('/authorize')[-1]['client_id'], ['mine'])
        server = self.store.named('tracker')
        self.assertIn('marker-secret', self.keys.server_secrets[(server['id'], 'signIn', 'client')])
        self.assertEqual((editor.client_id.get_text(), editor.client_secret.get_text()), ('mine', ''))
        self.accepted(editor)

    def test_another_address_of_a_server_signed_in_to_is_asked_about_before_it_is_saved(self):
        editor = self.opened_editor()
        self.connected(editor)
        other = Site(self)
        editor.url.set_text(other.url)
        self.press(editor)
        pump_until(lambda: editor.question is not None, timeout=WAIT)
        self.assertTrue(editor.question.get_body().endswith('are removed when it is saved. Your sign-in to it is '
                                                            'forgotten too.'))
        self.reply(editor.question, 'cancel')
        self.assertEqual(self.stands(editor), ('Connect', 'The server was not saved.'))
        self.assertEqual((editor.url.get_text(), self.store.get(self.id)['url'], len(self.opened)),
                         (other.url, self.site.url, 1))
        self.press(editor)
        pump_until(lambda: editor.question is not None, timeout=WAIT)
        self.reply(editor.question, 'save')
        pump_until(lambda: editor.sign_dialog is not None and editor.sign_dialog.dialog.has_response('open'), timeout=WAIT)
        self.assertEqual(self.store.get(self.id)['url'], other.url)
        self.reply(editor.sign_dialog.dialog, 'open')
        self.until_stands(editor, *FOUND)
        self.accepted(editor)


class LeftTests(ConnectCase):
    def test_a_page_left_before_the_browser_gives_the_sign_in_up(self):
        editor = self.form()
        self.dialog_of(editor)
        editor.close()
        server = self.store.named('tracker')
        pump_until(lambda: (self.engine.get_server({'id': server['id']})['signIn'].get('failed') or {}).get('code')
                   == 'givenUp', timeout=WAIT)
        self.assertEqual(self.opened, [])

    def test_a_page_left_with_the_browser_open_has_the_list_say_what_is_left(self):
        self.follows = False
        editor = self.form()
        self.reply(self.dialog_of(editor).dialog, 'open')
        self.until_stands(editor, 'Finish in your browser', '')
        self.leave()
        server = self.store.named('tracker')
        open_page(self.opened[0])
        pump_until(lambda: self.subtitle(server['id']) == 'Connected\nTools to look at: 1', timeout=WAIT)
        self.assertEqual(self.registered(), [])  # none is accepted by itself

    def test_a_page_opened_again_while_the_browser_is_open_goes_on_from_there(self):
        self.follows = False
        editor = self.form()
        self.reply(self.dialog_of(editor).dialog, 'open')
        self.until_stands(editor, 'Finish in your browser', '')
        self.leave()
        editor = self.editor(self.store.named('tracker')['id'])
        self.says(editor, 'Signing in…', 'Finish in your browser, or give it up.')
        self.press(editor)
        self.assertEqual(self.stands(editor), ('Finish in your browser', ''))
        open_page(self.opened[0])
        self.until_stands(editor, *FOUND)
        self.assertEqual(len(self.opened), 1)

    def test_connect_pressed_on_a_record_of_a_sign_in_that_is_over_begins_anew(self):
        """The page's record may lag behind: it still says that a sign-in is under way, and there is none."""
        editor = self.opened_editor()
        self.reply(self.dialog_of(editor).dialog, 'cancel')
        self.at_rest(editor, *GIVEN_UP)
        pump_until(lambda: not self.engine.get_server({'id': self.id})['signIn']['waiting']
                   and editor.server['signIn'].get('failed'), timeout=WAIT)
        editor.server = dict(editor.server, signIn=dict(editor.server['signIn'], waiting=True))
        self.connected(editor)

    def test_a_server_waits_for_another_s_sign_in_and_says_whose(self):
        first = self.added(name='first')
        self.engine.sign_in_server({'id': first})
        editor = self.form()
        self.press(editor)
        self.until_stands(editor, 'Connect', 'A sign-in to first is under way: finish it in the browser, or give it up.')
        self.assertFalse(editor.connect_button.get_sensitive())
        self.engine.give_up_sign_in({'id': first})
        self.at_rest(editor, 'Connect', 'The other sign-in has ended. You can connect now.')
        self.connected(editor)


class FlatpakTests(ConnectCase):
    flatpak = True

    def test_a_server_is_connected_to_where_no_program_can_be_started(self):
        editor = self.form()
        self.assertEqual((editor.test_group.get_visible(), editor.connect_group.get_visible(),
                          editor.transport.get_sensitive()), (False, True, False))
        self.connected(editor)
        self.assertFalse(editor.transport.get_sensitive())
        self.accepted(editor)


if __name__ == '__main__':
    unittest.main()
