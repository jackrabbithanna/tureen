"""Preferences' Folders page (step 7, WP-183), over an engine in process with the keys in memory, in folders the test
made under a temporary folder (the folder store's home folder is the test's own; Tureen's data folder is the
context's, another temporary folder). The folder dialog is never opened: each grant is given a fake chooser.

A folder granted from Add Folder after the line that says what that allows, nothing granted when it is cancelled, one
granted already used as it is (told to `done`), one granted meanwhile used after the engine's `taken`, one inside a
grant asked about with a line saying so, a link granted as the folder it was shown to be, the home folder granted only
after the second question in the engine's words; nothing offered before the folders are read, and one grant at a
time; refusals in the engine's words; each of a folder's settings changed and seen in the engine's answer (its trust
level, raised to Write Without Asking after a question, the network turned on after its warning and off, commands let
read the files that may hold secrets after a question and stopped at once, a variable
added, changed and removed, a secret one saved and never shown again, a bind-back confirmed, Look Again, asked first
where something is held, a folder removed); a folder forgotten elsewhere closing its editor with a line; a line where
commands do not run in a folder granted; the command rules of the window's profile; the page's settings rows, turning
containment or the hidden home folder off asked first; where commands run, in each mode and with the home folder shown,
and a read that fails; a path with a direction mark, a newline or a tab shown with the marks; and the first-use lines
as the page's description.

Every wait is for what it asserts."""
import os
import tempfile
import unittest

import threading
from unittest.mock import patch

from gi.repository import Adw, Gdk, Gtk

from host_kit import MemoryKeys, with_engine
from src import drafts
from src.app_context import AppContext
from src.engine.errors import FolderRefusedError
from src.preferences import CommandRulesList, PreferencesDialog
from src.settings_descriptors import reach_words
from src.settings_policy import WRITE_ASKING
from src.settings_registry import (COMMAND_SECONDS, COMMAND_SECONDS_MAX, CONTAIN, HIDE_HOME, LIMIT_KEYS,
                                   NETWORK_PORTS, SECRET_PATTERNS)
from src.tools import contain
from src.tools import git as git_tool
from src.widgets import agent_folders
from src.widgets.agent_folders import AgentFolders, FolderEditor, FolderMode
from test_ui import pump_until

WAIT = 30.0


class Outside(contain.System):
    """The facts of a system that is not a Flatpak, or is one, for the mode's sentences; nothing is started."""

    def __init__(self, flatpak=False):
        self.flatpak = flatpak

    def in_flatpak(self):
        return self.flatpak

    def landlock_abi(self):
        return 0


def labels(widget):
    """The text of every label inside `widget`, and of every row's title and subtitle."""
    found = []
    child = widget.get_first_child()
    while child is not None:
        if isinstance(child, Gtk.Label):
            found.append(child.get_text())
        if isinstance(child, Adw.PreferencesRow):
            found.append(child.get_title())
        if isinstance(child, Adw.ActionRow):
            found.append(child.get_subtitle() or '')
        if isinstance(child, Gtk.Editable):
            found.append(child.get_text())
        found.extend(labels(child))
        child = child.get_next_sibling()
    return found


def groups(widget):
    """The titles of the groups inside `widget`, in order."""
    found = []
    child = widget.get_first_child()
    while child is not None:
        if isinstance(child, Adw.PreferencesGroup) and child.get_title():
            found.append(child.get_title())
        found.extend(groups(child))
        child = child.get_next_sibling()
    return found


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK smoke tests require a display')
class FoldersPageCase(unittest.TestCase):
    """The dialog over an engine in process, with a home folder, a work folder and another of the test's own."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='tureen-folders-page-')
        self.addCleanup(self.temp.cleanup)
        self.data = os.path.join(self.temp.name, 'data')
        os.makedirs(self.data)
        places = tempfile.TemporaryDirectory(prefix='tureen-folders-places-')
        self.addCleanup(places.cleanup)
        self.root = os.path.realpath(places.name)
        self.home, self.work, self.other = (self.place(name) for name in ('home', 'work', 'other'))
        self.keys = MemoryKeys()
        self.context = AppContext(self.data, credentials=self.keys)
        self.engine = with_engine(self.context)
        self.storage = self.context.storage
        self.store = self.storage.db.folders
        self.store.environ = {'HOME': self.home}
        self.addCleanup(self.cleanup)
        self.window = Adw.Window()
        self.window.set_content(Gtk.Box())
        self.window.present()
        self.open()

    def place(self, *parts):
        path = os.path.join(self.root, *parts)
        os.makedirs(path, exist_ok=True)
        return path

    def open(self):
        self.dialog = PreferencesDialog(self.context)
        self.dialog.present(self.window)
        self.page = next(row for row in self.dialog.column_rows if isinstance(row, AgentFolders))
        self.mode = next(row for row in self.dialog.column_rows if isinstance(row, FolderMode))
        pump_until(lambda: self.dialog.get_mapped() and self.dialog.loaded and self.page.loaded and self.mode.loaded,
                   timeout=WAIT)

    def cleanup(self):
        self.dialog.force_close()
        pump_until(lambda: self.context.services.idle and self.storage.writer.idle
                   and not self.storage.pending_callbacks and not drafts.writing(), timeout=WAIT)
        self.window.destroy()
        self.context.shutdown(wait=True)

    def written(self, call, *args, **given):
        """A write to the store, made on its writer as the engine makes its own; its answer."""
        return self.storage.submit(lambda: call(*args, **given)).result(5)

    def choose(self, granting, path):
        """`granting` given a fake folder dialog that chooses `path`, then asked to choose; what `done` was told."""
        asked, told = [], []

        def chooser(widget, chosen):
            asked.append(widget)
            chosen(path)
        granting.chooser = chooser
        done = granting.done
        granting.done = lambda folder, chosen: (told.append((folder, chosen)), done(folder, chosen))
        granting.choose()
        self.assertEqual(len(asked), 1)
        return told

    def listed(self):
        return [(folder['path'], folder['trust']) for folder in self.engine.list_folders()['folders']]

    def granted(self, path, trust='ask', **given):
        return self.engine.add_folder({'path': path, 'trust': trust, **given})

    def editor(self, folder) -> FolderEditor:
        pump_until(lambda: folder['id'] in self.page.rows, timeout=WAIT)
        self.page.rows[folder['id']].emit('activated')
        editor = self.page.editor
        self.assertIsNotNone(editor)
        pump_until(lambda: editor.page.get_mapped(), timeout=WAIT)
        return editor

    def stored(self, folder_id):
        return next(folder for folder in self.engine.list_folders()['folders'] if folder['id'] == folder_id)

    def settings_page(self):
        return next(page for page in self.dialog._pages.values() if page.get_name() == 'folders')


class GrantTests(FoldersPageCase):
    def test_the_page_says_what_the_agent_reaches_and_lists_its_groups(self):
        page = self.settings_page()
        self.assertEqual((page.get_title(), page.get_description()), ('Folders', reach_words()))
        # It says only what holds whatever the mode and the settings: where commands run is the mode row's to say.
        for claim in ('sandbox', 'hidden', 'network', 'each command asks'):
            self.assertNotIn(claim, reach_words())
        self.assertIn('as Preferences says under Folders, at the head of Commands', reach_words())
        # A read of Tureen's own folders asks every time (`paths.Folders.where`, `policy.check`): it is reached.
        self.assertNotIn('never reach', reach_words())
        self.assertIn('They ask every time before reading Tureen’s own data and settings', reach_words())
        self.assertEqual(groups(page), ['Commands', 'Granted Folders', 'Command Rules', 'Files'])

    def test_add_folder_grants_after_saying_what_that_allows_and_cancel_grants_nothing(self):
        self.choose(self.page.granting, self.work)
        question = self.page.granting.question
        pump_until(lambda: question.get_mapped(), timeout=WAIT)
        self.assertEqual(question.get_heading(), 'Grant This Folder?')
        self.assertEqual(question.get_body(), f'{self.work}\n\n{agent_folders.grant_words(True, "trusted")}')
        self.assertIn('as the head of Commands above says', question.get_body())
        # The level is Writing files' (WP-410), named with what it means.
        self.assertIn(f'“{agent_folders.trust_title("trusted")}”', question.get_body())
        self.assertIn(agent_folders.trust_meaning('trusted'), question.get_body())
        # One grant at a time: while the question is open nothing more can be chosen.
        self.assertTrue(self.page.granting.busy)
        self.assertFalse(self.page.add_row.get_sensitive())
        question.emit('response', 'cancel')
        pump_until(lambda: self.page.granting.question is None and not self.page.granting.busy
                   and self.page.add_row.get_sensitive() and self.context.services.idle, timeout=WAIT)
        self.assertEqual(self.listed(), [])
        self.choose(self.page.granting, self.work)
        self.page.granting.question.emit('response', 'grant')
        pump_until(lambda: len(self.page.rows) == 1 and not self.page.granting.busy, timeout=WAIT)
        self.assertEqual(self.listed(), [(self.work, 'trusted')])
        row, = self.page.rows.values()
        self.assertEqual((row.get_title(), row.get_subtitle()), (self.work, 'Write Without Asking'))
        # A folder granted already is used as it is: nothing is asked, and the folder is told.
        told = self.choose(self.page.granting, self.work)
        self.assertIsNone(self.page.granting.question)
        self.assertEqual([(folder['path'], path) for folder, path in told], [(self.work, self.work)])
        self.assertFalse(self.page.granting.busy)

    def test_nothing_is_offered_before_the_folders_are_read(self):
        self.dialog.force_close()
        gate, real = threading.Event(), self.engine.list_folders

        def held(params=None):
            gate.wait(WAIT)
            return real(params)
        with patch.object(self.engine, 'list_folders', held):
            self.dialog = PreferencesDialog(self.context)
            self.dialog.present(self.window)
            self.page = next(row for row in self.dialog.column_rows if isinstance(row, AgentFolders))
            pump_until(lambda: self.dialog.get_mapped(), timeout=WAIT)
            self.assertFalse(self.page.loaded)
            self.assertEqual((self.page.add_row.get_sensitive(), self.page.add_row.get_subtitle()),
                             (False, 'Loading…'))
            self.page.granting.chooser = lambda widget, chosen: self.fail('The folder dialog was opened')
            self.page.granting.choose()
            self.assertFalse(self.page.granting.busy)
            gate.set()
            pump_until(lambda: self.page.loaded and self.page.add_row.get_sensitive()
                       and self.page.add_row.get_subtitle() == '', timeout=WAIT)

    def test_a_folder_granted_meanwhile_is_used_after_the_engine_says_so(self):
        # Granted where no notice tells the page (the store itself): the page's list is old, the engine says `taken`.
        self.written(self.store.add, self.work)
        self.assertEqual(self.page.folders, [])
        told = self.choose(self.page.granting, self.work)
        self.page.granting.question.emit('response', 'grant')
        pump_until(lambda: told and not self.page.granting.busy, timeout=WAIT)
        self.assertEqual([(folder['path'], path) for folder, path in told], [(self.work, self.work)])
        self.assertFalse(self.page.notice.get_visible())

    def test_a_folder_inside_a_grant_is_asked_about_with_a_line_saying_so(self):
        self.granted(self.work)
        inside = self.place('work', 'inside')
        pump_until(lambda: len(self.page.rows) == 1, timeout=WAIT)
        self.choose(self.page.granting, inside)
        question = self.page.granting.question
        self.assertEqual(question.get_body(), f'{inside}\n\n{agent_folders.grant_words(True, "trusted")}\n\n'
                                              f'{agent_folders.inside_words(self.work)}')
        self.assertIn(f'It lies inside {self.work}', question.get_body())
        question.emit('response', 'grant')
        pump_until(lambda: len(self.page.rows) == 2, timeout=WAIT)
        self.assertEqual(self.listed(), [(self.work, 'ask'), (inside, 'trusted')])

    def test_a_link_is_granted_as_the_folder_it_was_shown_to_be(self):
        link = os.path.join(self.root, 'link')
        os.symlink(self.work, link)
        self.choose(self.page.granting, link)
        self.assertTrue(self.page.granting.question.get_body().startswith(f'{self.work}\n\n'))
        # Re-pointed while the question is open: what is granted is the folder shown.
        os.remove(link)
        os.symlink(self.other, link)
        self.page.granting.question.emit('response', 'grant')
        pump_until(lambda: len(self.page.rows) == 1 and not self.page.granting.busy, timeout=WAIT)
        self.assertEqual(self.listed(), [(self.work, 'trusted')])
        # A link to a folder granted already is used as it is: that folder is told.
        os.remove(link)
        os.symlink(self.work, link)
        told = self.choose(self.page.granting, link)
        self.assertIsNone(self.page.granting.question)
        self.assertEqual([(folder['path'], path) for folder, path in told], [(self.work, self.work)])

    def test_where_writing_files_asks_a_folder_is_granted_at_ask_and_one_granted_before_keeps_its_level(self):
        self.granted(self.other, 'trusted')
        self.engine.set_setting({'key': WRITE_ASKING, 'value': 'once_per_run'})
        pump_until(lambda: self.page.new_trust == 'ask' and len(self.page.rows) == 1, timeout=WAIT)
        self.choose(self.page.granting, self.work)
        question = self.page.granting.question
        self.assertIn(agent_folders.granted_at_words('ask'), question.get_body())
        question.emit('response', 'grant')
        pump_until(lambda: len(self.page.rows) == 2, timeout=WAIT)
        self.assertEqual(self.listed(), [(self.other, 'trusted'), (self.work, 'ask')])
        # Made to ask while the question is open: the engine resolves the setting itself, and the level is the stricter.
        self.engine.set_setting({'key': WRITE_ASKING, 'value': 'never'})
        pump_until(lambda: self.page.new_trust == 'trusted', timeout=WAIT)
        later = self.place('later')
        self.choose(self.page.granting, later)
        self.engine.set_setting({'key': WRITE_ASKING, 'value': 'always'})
        self.page.granting.question.emit('response', 'grant')
        pump_until(lambda: len(self.page.rows) == 3, timeout=WAIT)
        self.assertEqual(dict(self.listed())[later], 'ask')

    def test_the_home_folder_needs_the_second_question_in_the_engine_s_words(self):
        self.enterContext(patch.dict(os.environ, {'HOME': self.home}))
        self.choose(self.page.granting, self.home)
        # Never at the setting's level, in either question (WP-410).
        self.assertIn(agent_folders.granted_at_words('ask'), self.page.granting.question.get_body())
        self.page.granting.question.emit('response', 'grant')
        pump_until(lambda: self.page.granting.question is not None
                   and self.page.granting.question.get_heading() == 'Grant Your Whole Home Folder?', timeout=WAIT)
        words = (f'{self.home} holds your whole home folder, so an agent could reach every file of yours. Confirm it '
                 'to grant it all the same.')
        self.assertEqual(self.page.granting.question.get_body(), f'{words}\n\n{agent_folders.granted_at_words("ask")}')
        self.assertEqual(self.listed(), [])
        self.page.granting.question.emit('response', 'cancel')
        pump_until(lambda: self.page.granting.question is None and self.context.services.idle, timeout=WAIT)
        self.assertEqual(self.listed(), [])
        self.choose(self.page.granting, self.home)
        self.page.granting.question.emit('response', 'grant')
        pump_until(lambda: self.page.granting.question is not None
                   and self.page.granting.question.get_heading() == 'Grant Your Whole Home Folder?', timeout=WAIT)
        self.page.granting.question.emit('response', 'grant')
        pump_until(lambda: len(self.page.rows) == 1, timeout=WAIT)
        self.assertEqual(self.listed(), [(self.home, 'ask')])

    def test_a_newline_or_a_tab_in_a_path_is_shown_as_its_mark(self):
        newline = self.place('new\nline')
        shown = os.path.join(self.root, 'new⟨U+000A⟩line')
        self.choose(self.page.granting, newline)
        self.assertTrue(self.page.granting.question.get_body().startswith(f'{shown}\n\n'))
        self.page.granting.question.emit('response', 'grant')
        pump_until(lambda: len(self.page.rows) == 1, timeout=WAIT)
        folder, = self.engine.list_folders()['folders']
        self.assertEqual(self.page.rows[folder['id']].get_title(), shown)
        editor = self.editor(folder)
        self.assertEqual(editor.path_row.get_subtitle(), shown)
        editor.remove_button.emit('clicked')
        pump_until(lambda: editor.question is not None, timeout=WAIT)
        self.assertEqual(editor.question.get_heading(), f'Remove {shown}?')
        editor.question.emit('response', 'cancel')
        pump_until(lambda: editor.question is None, timeout=WAIT)
        # The home folder named with a tab: its question, in the engine's words, shows the mark.
        home = self.place('ho\tme')
        self.store.environ = {'HOME': home}
        self.choose(self.page.granting, home)
        self.page.granting.question.emit('response', 'grant')
        pump_until(lambda: self.page.granting.question is not None
                   and self.page.granting.question.get_heading() == 'Grant Your Whole Home Folder?', timeout=WAIT)
        self.assertTrue(self.page.granting.question.get_body().startswith(
            os.path.join(self.root, 'ho⟨U+0009⟩me') + ' holds your whole home folder'))
        self.page.granting.question.emit('response', 'cancel')
        pump_until(lambda: not self.page.granting.busy, timeout=WAIT)
        # A refusal whose sentence holds a newline (faked here) is shown as one line.
        refusal = FolderRefusedError('No.\nNot this one.', {'reason': 'root'})
        with patch.object(self.engine, 'add_folder', side_effect=refusal):
            self.choose(self.page.granting, self.other)
            self.page.granting.question.emit('response', 'grant')
            pump_until(lambda: self.page.notice.get_text() == 'No.⟨U+000A⟩Not this one.', timeout=WAIT)

    def test_a_refused_folder_is_said_in_the_engine_s_words(self):
        inside = os.path.join(self.data, 'inside')
        os.makedirs(inside)
        for path, words in (('/', 'The whole file system cannot be granted; choose a folder inside it.'),
                            (inside, f'{os.path.realpath(inside)} holds Tureen’s own data or settings, which '
                                     'cannot be granted to an agent.')):
            with self.subTest(path=path):
                self.choose(self.page.granting, path)
                self.page.granting.question.emit('response', 'grant')
                pump_until(lambda: self.page.notice.get_visible() and self.page.notice.get_text() == words,
                           timeout=WAIT)
                self.assertEqual(self.listed(), [])

    def test_a_path_with_a_direction_mark_is_shown_with_the_mark(self):
        marked = self.place('a‮cba')
        folder = self.granted(marked)
        self.page.refresh()
        pump_until(lambda: folder['id'] in self.page.rows, timeout=WAIT)
        shown = self.page.rows[folder['id']].get_title()
        self.assertEqual(shown, os.path.join(self.root, 'a⟨U+202E⟩cba'))
        editor = self.editor(folder)
        self.assertEqual(editor.path_row.get_subtitle(), shown)
        self.assertNotIn('‮', ''.join(labels(editor.page)))


class EditorTests(FoldersPageCase):
    def test_the_trust_level_is_changed_and_said_in_words(self):
        folder = self.granted(self.work)
        self.page.refresh()
        editor = self.editor(folder)
        self.assertEqual(editor.trust.get_subtitle(), 'The agent asks once in each run before it first changes files '
                                                      'here.')
        # Raised to Write Without Asking only after a question; cancelled, the level stored is shown.
        editor.trust.set_selected(2)
        pump_until(lambda: editor.question is not None and editor.trust.get_selected() == 1
                   and not editor.trust.get_sensitive(), timeout=WAIT)
        self.assertEqual((editor.question.get_heading(), editor.question.get_body()),
                         ('Write Without Asking?', f'The agent will then change files in {self.work} without asking, '
                                                   'in every run.'))
        self.assertEqual(editor.question.get_default_response(), 'cancel')
        editor.question.emit('response', 'cancel')
        pump_until(lambda: editor.question is None and editor.trust.get_sensitive()
                   and editor.trust.get_selected() == 1, timeout=WAIT)
        self.assertEqual(self.stored(folder['id'])['trust'], 'ask')
        editor.trust.set_selected(2)
        pump_until(lambda: editor.question is not None, timeout=WAIT)
        editor.question.emit('response', 'raise')
        pump_until(lambda: self.stored(folder['id'])['trust'] == 'trusted' and editor.trust.get_selected() == 2
                   and editor.trust.get_subtitle() == 'The agent changes files here without asking.', timeout=WAIT)
        # Lowered at once.
        editor.trust.set_selected(0)
        pump_until(lambda: self.stored(folder['id'])['trust'] == 'read_only'
                   and editor.trust.get_subtitle() == 'The agent may read files here but never change them.',
                   timeout=WAIT)
        self.assertIsNone(editor.question)
        pump_until(lambda: self.page.rows[folder['id']].get_subtitle() == 'Read Only', timeout=WAIT)

    def test_the_network_is_turned_on_after_its_warning_and_off_at_once(self):
        folder = self.granted(self.work)
        self.page.refresh()
        editor = self.editor(folder)
        self.assertEqual(editor.network.get_subtitle(), 'Off: commands in this folder cannot reach the network.')
        editor.network.set_active(True)
        # While asked, the switch shows what is stored, off, and cannot be changed.
        pump_until(lambda: editor.question is not None and not editor.network.get_active()
                   and not editor.network.get_sensitive(), timeout=WAIT)
        self.assertEqual(editor.question.get_heading(), 'Turn the Network On?')
        self.assertEqual(editor.question.get_body(), agent_folders.network_words(folder))
        # Its last sentence is the engine's.
        self.assertTrue(editor.question.get_body().endswith('\n' + contain.local_services()))
        editor.question.emit('response', 'cancel')
        pump_until(lambda: editor.question is None and not editor.network.get_active()
                   and editor.network.get_sensitive(), timeout=WAIT)
        self.assertFalse(self.stored(folder['id'])['network'])
        editor.network.set_active(True)
        pump_until(lambda: editor.question is not None, timeout=WAIT)
        # Refused by the engine, it stays off.
        refusal = FolderRefusedError('Not now.', {'reason': 'unfit'})
        with patch.object(self.engine, 'update_folder', side_effect=refusal):
            editor.question.emit('response', 'on')
            pump_until(lambda: editor.notice.get_text() == 'Not now.' and not editor.busy, timeout=WAIT)
        self.assertFalse(editor.network.get_active())
        editor.network.set_active(True)
        pump_until(lambda: editor.question is not None, timeout=WAIT)
        editor.question.emit('response', 'on')
        pump_until(lambda: self.stored(folder['id'])['network'] and editor.network.get_active()
                   and editor.network.get_subtitle() == agent_folders.network_words(folder), timeout=WAIT)
        pump_until(lambda: 'Network on' in self.page.rows[folder['id']].get_subtitle(), timeout=WAIT)
        editor.network.set_active(False)
        pump_until(lambda: not self.stored(folder['id'])['network'] and not editor.busy, timeout=WAIT)
        self.assertIsNone(editor.question)

    def test_the_network_question_says_what_the_landlock_rules_hold_and_follows_the_ports(self):
        """WP-192: with commands contained on a kernel of ABI 8, the engine's sentence names the ports and the
        abstract sockets; the page reads the folders again when `agent.network_ports` changes, and shows the new one."""
        self.engine.containment = contain.Check(contain.CONTAINED, landlock=8)
        folder = self.granted(self.work, network=True)
        self.page.refresh()
        editor = self.editor(folder)
        sentence = self.stored(folder['id'])['networkSentence']
        self.assertIn('on TCP ports 22, 53, 80, 443 only, and cannot reach this computer’s abstract sockets',
                      sentence)
        pump_until(lambda: editor.network.get_subtitle().endswith('\n' + sentence), timeout=WAIT)
        self.engine.set_setting({'key': NETWORK_PORTS, 'value': [443]})
        pump_until(lambda: 'on TCP port 443 only' in editor.network.get_subtitle(), timeout=WAIT)
        self.assertEqual(editor.network.get_subtitle(), agent_folders.network_words(self.stored(folder['id'])))
        found = self.engine.list_folders()['containment']['network']
        self.assertEqual(found, {'scoped': True, 'ports': [443], 'why': None})
        # Turned off and on again, the question's last sentence is the engine's, as sent.
        editor.network.set_active(False)
        pump_until(lambda: not self.stored(folder['id'])['network'] and not editor.busy, timeout=WAIT)
        editor.network.set_active(True)
        pump_until(lambda: editor.question is not None, timeout=WAIT)
        self.assertTrue(editor.question.get_body().endswith('\n' + self.stored(folder['id'])['networkSentence']))
        editor.question.emit('response', 'cancel')
        pump_until(lambda: editor.question is None and editor.network.get_sensitive(), timeout=WAIT)
        # A kernel with no network rules: today's sentence.
        self.engine.containment = contain.Check(contain.CONTAINED, landlock=3)
        self.assertEqual(self.stored(folder['id'])['networkSentence'], contain.local_services())

    def test_commands_are_let_read_secret_files_after_a_question_and_stopped_at_once(self):
        """WP-191: the switch is off as a folder is granted; turning it on asks first (Cancel the default), the
        switch showing what is stored and insensitive meanwhile; turning it off acts at once."""
        folder = self.granted(self.work)
        self.page.refresh()
        editor = self.editor(folder)
        off = ('Off: files that may hold secrets, such as .env and key files, are hidden from commands in this '
               'folder. The file tools ask before reading them.')
        self.assertEqual((editor.secrets.get_title(), editor.secrets.get_active(), editor.secrets.get_subtitle()),
                         ('Let Commands Read Secret Files', False, off))
        editor.secrets.set_active(True)
        pump_until(lambda: editor.question is not None and not editor.secrets.get_active()
                   and not editor.secrets.get_sensitive(), timeout=WAIT)
        self.assertEqual(editor.question.get_heading(), 'Let Commands Read Secret Files?')
        self.assertEqual(editor.question.get_body(), 'Commands in this folder will then read files that may hold '
                                                     'secrets, such as .env and key files, and what they print goes '
                                                     'to the model.')
        self.assertEqual(editor.question.get_default_response(), 'cancel')
        editor.question.emit('response', 'cancel')
        pump_until(lambda: editor.question is None and not editor.secrets.get_active()
                   and editor.secrets.get_sensitive(), timeout=WAIT)
        self.assertFalse(self.stored(folder['id'])['showSecrets'])
        editor.secrets.set_active(True)
        pump_until(lambda: editor.question is not None, timeout=WAIT)
        editor.question.emit('response', 'show')
        pump_until(lambda: self.stored(folder['id'])['showSecrets'] and editor.secrets.get_active()
                   and editor.secrets.get_sensitive() and not editor.busy, timeout=WAIT)
        self.assertEqual(editor.secrets.get_subtitle(), 'On: commands in this folder can read files that may hold '
                                                        'secrets, such as .env and key files.')
        editor.secrets.set_active(False)
        pump_until(lambda: not self.stored(folder['id'])['showSecrets'] and not editor.busy
                   and editor.secrets.get_subtitle() == off, timeout=WAIT)
        self.assertIsNone(editor.question)
        # With the folder's network on, the question says they can be sent out.
        self.engine.update_folder({'id': folder['id'], 'network': True})
        pump_until(lambda: editor.folder['network'], timeout=WAIT)
        editor.secrets.set_active(True)
        pump_until(lambda: editor.question is not None, timeout=WAIT)
        self.assertTrue(editor.question.get_body().endswith(' With the network on, they can also send them out.'))
        self.assertEqual(editor.question.get_body(), agent_folders.secrets_words(editor.folder))
        editor.question.emit('response', 'cancel')
        pump_until(lambda: editor.question is None and not editor.secrets.get_active(), timeout=WAIT)
        self.assertFalse(self.stored(folder['id'])['showSecrets'])

    def test_the_project_instructions_choice_writes_and_reads_back(self):
        """WP-264: Ask as a folder is granted; a choice is written through `folders/update` with no question, and one
        a run keeps is shown as the daemon says the folder changed."""
        folder = self.granted(self.work)
        self.page.refresh()
        editor = self.editor(folder)
        row = editor.instructions
        model = row.get_model()
        self.assertEqual((row.get_title(), row.get_subtitle(), row.get_selected()),
                         ('Project Instructions', 'Whether an agent’s run in this folder reads its AGENTS.md file.',
                          0))
        self.assertEqual([model.get_string(index) for index in range(model.get_n_items())],
                         ['Ask', 'Read', 'Do Not Read'])
        self.assertEqual(self.stored(folder['id'])['instructions'], 'ask')
        row.set_selected(1)
        pump_until(lambda: self.stored(folder['id'])['instructions'] == 'yes' and not editor.busy
                   and editor.folder['instructions'] == 'yes', timeout=WAIT)
        self.assertIsNone(editor.question)
        row.set_selected(2)
        pump_until(lambda: self.stored(folder['id'])['instructions'] == 'no' and not editor.busy
                   and editor.folder['instructions'] == 'no', timeout=WAIT)
        # A run keeps an answer: read again, and shown.
        self.written(self.store.keep_instructions, int(folder['id']), 'yes')
        pump_until(lambda: editor.folder['instructions'] == 'yes' and row.get_selected() == 1, timeout=WAIT)
        self.assertEqual(self.stored(folder['id'])['instructions'], 'yes')

    def test_the_skills_choice_writes_and_reads_back(self):
        """WP-302: as the project instructions' choice, beside it and apart from it."""
        folder = self.granted(self.work)
        self.page.refresh()
        editor = self.editor(folder)
        row = editor.skills
        model = row.get_model()
        self.assertEqual((row.get_title(), row.get_subtitle(), row.get_selected()),
                         ('Skills', 'Whether an agent’s run in this folder is offered the project’s skills.', 0))
        self.assertEqual([model.get_string(index) for index in range(model.get_n_items())],
                         ['Ask', 'Read', 'Do Not Read'])
        self.assertEqual(self.stored(folder['id'])['skills'], 'ask')
        for index, value in ((1, 'yes'), (2, 'no')):
            row.set_selected(index)
            pump_until(lambda value=value: self.stored(folder['id'])['skills'] == value and not editor.busy
                       and editor.folder['skills'] == value, timeout=WAIT)
            self.assertIsNone(editor.question)
        # A run keeps an answer: read again, and shown.
        self.written(self.store.keep_skills, int(folder['id']), 'yes')
        pump_until(lambda: editor.folder['skills'] == 'yes' and row.get_selected() == 1, timeout=WAIT)
        self.assertEqual((self.stored(folder['id'])['skills'], self.stored(folder['id'])['instructions']), ('yes', 'ask'))
        self.assertEqual(editor.instructions.get_selected(), 0)

    def test_what_the_folder_keeps_of_skills_is_named_by_state_and_cleared(self):
        """WP-305: kept by a tab's Skills panel; read again on the notice as the page's other rows are."""
        folder = self.granted(self.work)
        other = self.granted(self.other)
        self.page.refresh()
        editor = self.editor(folder)
        row, clear = editor.kept_skills, editor.clear_skills
        nothing = 'Nothing chosen. A choice is kept for a folder under Skills in a tab’s side pane.'
        self.assertEqual((row.get_title(), row.get_subtitle(), row.get_use_markup(), clear.get_label(),
                          clear.get_sensitive()), ('Skills Chosen for This Folder', nothing, False, 'Clear', False))
        for kept, said in (({'b': 'off', 'c': 'always', 'a': 'off'}, 'Off: b, a. Always loaded: c.'),
                           ({'c': 'always'}, 'Always loaded: c.'), ({'b\u3164': 'off'}, 'Off: b⟨U+3164⟩.'),
                           ({f's{number}': 'off' for number in range(12)},
                            'Off: s0, s1, s2, s3, s4, s5, s6, s7 and 4 more.')):
            with self.subTest(kept=len(kept), said=said):
                self.engine.update_folder({'id': folder['id'], 'skillChoices': kept})
                pump_until(lambda said=said: row.get_subtitle() == said and clear.get_sensitive(), timeout=WAIT)
        self.engine.update_folder({'id': other['id'], 'skillChoices': {'c': 'off'}})
        clear.emit('clicked')
        pump_until(lambda: self.stored(folder['id'])['skillChoices'] == {} and not editor.busy
                   and row.get_subtitle() == nothing, timeout=WAIT)
        self.assertIsNone(editor.question)
        self.assertFalse(clear.get_sensitive())
        self.assertEqual(self.stored(other['id'])['skillChoices'], {'c': 'off'})

    def save(self, editor, name, value, secret=False):
        editor.name_row.set_text(name)
        editor.secret_switch.set_active(secret)
        (editor.secret_row if secret else editor.value_row).set_text(value)
        editor.save_variable.emit('activated')

    def test_a_variable_is_added_changed_and_removed(self):
        folder = self.granted(self.work)
        self.page.refresh()
        editor = self.editor(folder)
        self.save(editor, 'LANG', 'C.UTF-8')
        pump_until(lambda: self.stored(folder['id'])['environment'] == {'LANG': 'C.UTF-8'}
                   and 'LANG' in editor.variable_rows, timeout=WAIT)
        self.assertEqual(editor.variable_rows['LANG'][0].get_subtitle(), 'C.UTF-8')
        editor.variable_rows['LANG'][1].emit('clicked')
        self.assertEqual((editor.name_row.get_text(), editor.value_row.get_text()), ('LANG', 'C.UTF-8'))
        editor.value_row.set_text('en_GB.UTF-8')
        editor.save_variable.emit('activated')
        pump_until(lambda: self.stored(folder['id'])['environment'] == {'LANG': 'en_GB.UTF-8'}
                   and editor.variable_rows['LANG'][0].get_subtitle() == 'en_GB.UTF-8', timeout=WAIT)
        # A name the engine refuses is said in its words, and nothing is kept.
        self.save(editor, 'PATH2-X', 'x')
        pump_until(lambda: editor.notice.get_visible(), timeout=WAIT)
        self.assertIn('PATH2-X', editor.notice.get_text())
        self.assertEqual(self.stored(folder['id'])['environment'], {'LANG': 'en_GB.UTF-8'})
        editor.variable_rows['LANG'][2].emit('clicked')
        pump_until(lambda: self.stored(folder['id'])['environment'] == {} and not editor.variable_rows, timeout=WAIT)

    def test_a_secret_variable_is_saved_and_never_shown_again_and_can_be_replaced(self):
        folder = self.granted(self.work)
        self.page.refresh()
        editor = self.editor(folder)
        self.assertFalse(editor.secret_row.get_visible())
        self.save(editor, 'TOKEN', 'hunter22', secret=True)
        pump_until(lambda: self.stored(folder['id'])['environment'] == {'TOKEN': {'secret': True}}
                   and 'TOKEN' in editor.variable_rows, timeout=WAIT)
        self.assertEqual(self.keys.folder_secrets, {(folder['id'], 'TOKEN'): 'hunter22'})
        self.assertEqual(editor.variable_rows['TOKEN'][0].get_subtitle(), 'Secret: kept in the keyring')
        self.assertNotIn('hunter22', '\n'.join(labels(editor.page)))
        # Changing it reads nothing back: the form is empty, and saving it empty keeps the one kept.
        editor.variable_rows['TOKEN'][1].emit('clicked')
        self.assertEqual((editor.name_row.get_text(), editor.secret_switch.get_active(),
                          editor.secret_row.get_text(), editor.value_row.get_text()), ('TOKEN', True, '', ''))
        self.assertNotIn('hunter22', '\n'.join(labels(editor.page)))
        editor.secret_row.set_text('swordfish')
        editor.save_variable.emit('activated')
        pump_until(lambda: self.keys.folder_secrets == {(folder['id'], 'TOKEN'): 'swordfish'} and not editor.busy,
                   timeout=WAIT)
        self.assertEqual(self.stored(folder['id'])['environment'], {'TOKEN': {'secret': True}})
        self.assertNotIn('swordfish', '\n'.join(labels(editor.page)))
        editor.variable_rows['TOKEN'][2].emit('clicked')
        pump_until(lambda: self.stored(folder['id'])['environment'] == {} and self.keys.folder_secrets == {},
                   timeout=WAIT)

    def test_a_suggested_bind_back_is_confirmed_once_and_can_be_taken_back(self):
        cargo = self.place('home', '.cargo', 'bin')
        with open(os.path.join(self.work, 'Cargo.toml'), 'w', encoding='utf-8') as stream:
            stream.write('[package]\n')
        folder = self.granted(self.work)
        self.page.refresh()
        editor = self.editor(folder)
        pump_until(lambda: cargo in editor.suggested_rows, timeout=WAIT)
        self.assertEqual(editor.suggested_rows[cargo][0].get_subtitle(),
                         f'Suggested for this folder’s tools. Bind Back shows {cargo}, read-only, to every command in '
                         'this folder.')
        self.assertEqual(editor.bound_rows, {})
        editor.suggested_rows[cargo][1].emit('clicked')
        pump_until(lambda: self.stored(folder['id'])['binds'] == [cargo] and cargo in editor.bound_rows
                   and not editor.suggested_rows, timeout=WAIT)
        self.assertEqual(editor.bound_rows[cargo][0].get_subtitle(), 'Bound back, read-only')
        editor.bound_rows[cargo][1].emit('clicked')
        pump_until(lambda: self.stored(folder['id'])['binds'] == [] and cargo in editor.suggested_rows, timeout=WAIT)

    def test_look_again_records_the_repositories_and_clears_what_held_the_git_tool(self):
        folder = self.granted(self.work)
        self.assertEqual(folder['repositories'], [])
        os.makedirs(os.path.join(self.work, '.git'))
        self.written(self.store.hold_git, int(folder['id']), ['A new repository was found in the folder.'])
        self.page.refresh()
        editor = self.editor(folder)
        pump_until(lambda: [row.get_subtitle() for row in editor.held_rows]
                   == ['A new repository was found in the folder.'], timeout=WAIT)
        self.assertEqual(editor.repository_rows, [])
        self.assertEqual(editor.repositories_empty.get_text(),
                         'The folder held no repository when it was last looked at.')
        pump_until(lambda: 'looked at again' in self.page.rows[folder['id']].get_subtitle(), timeout=WAIT)
        # Something is held: asked first, the finding repeated; Cancel changes nothing.
        editor.look_again.emit('clicked')
        pump_until(lambda: editor.question is not None, timeout=WAIT)
        self.assertEqual((editor.question.get_heading(), editor.question.get_default_response()),
                         ('Look Again?', 'cancel'))
        self.assertEqual(editor.question.get_body(),
                         'A new repository was found in the folder.\n\nLooking again takes the repositories in this '
                         'folder as they are now as the ones the git tool works in.')
        editor.question.emit('response', 'cancel')
        pump_until(lambda: editor.question is None and not editor.busy, timeout=WAIT)
        self.assertEqual(self.stored(folder['id'])['gitHeld'], ['A new repository was found in the folder.'])
        editor.look_again.emit('clicked')
        pump_until(lambda: editor.question is not None, timeout=WAIT)
        editor.question.emit('response', 'look')
        pump_until(lambda: self.stored(folder['id'])['repositories'] == [os.path.join(self.work, '.git')]
                   and [row.get_title() for row in editor.repository_rows] == [os.path.join(self.work, '.git')]
                   and not editor.held_rows, timeout=WAIT)
        self.assertEqual(self.stored(folder['id'])['gitHeld'], [])
        # Nothing held: at once.
        editor.look_again.emit('clicked')
        self.assertIsNone(editor.question)
        pump_until(lambda: not editor.busy, timeout=WAIT)

    def test_look_again_is_asked_where_a_repository_has_remotes_and_lists_them(self):
        folder = self.granted(self.work)
        dot = os.path.join(self.work, '.git')
        os.makedirs(dot)
        # The control: a repository with no remotes is looked at again at once.
        self.written(self.store.set_repositories, int(folder['id']), [dot], {dot: {'keys': [], 'shown': [],
                                                                                   'config': None}})
        self.page.refresh()
        editor = self.editor(folder)
        pump_until(lambda: self.stored(folder['id'])['remotes'] == [], timeout=WAIT)
        editor.look_again.emit('clicked')
        self.assertIsNone(editor.question)
        pump_until(lambda: not editor.busy, timeout=WAIT)
        shown = [['origin', 'https://…@example.invalid/x‮.git'], ['backup', os.path.join(self.work, 'b.git')]]
        self.written(self.store.set_repositories, int(folder['id']), [dot],
                     {dot: {'keys': [['remote.origin.url', 'h']], 'shown': shown, 'config': None}})
        self.page.refresh()
        listed = [{'repository': dot, 'remotes': [{'name': name, 'address': address} for name, address in shown],
                   'unread': False}]
        self.assertEqual(self.stored(folder['id'])['remotes'], listed)
        editor = self.page.editor
        pump_until(lambda: editor.folder.get('remotes') == listed, timeout=WAIT)
        editor.look_again.emit('clicked')
        pump_until(lambda: editor.question is not None, timeout=WAIT)
        self.assertEqual(editor.question.get_body(),
                         f'The remotes of {dot}:\n'
                         '  origin  https://…@example.invalid/x⟨U+202E⟩.git\n'
                         f'  backup  {self.work}/b.git\n\n'
                         'Looking again takes the repositories in this folder as they are now as the ones the git '
                         'tool works in.\nIt also takes the remotes listed here, as they are now, as the ones fetch, '
                         'pull and push may use.')
        editor.question.emit('response', 'cancel')
        pump_until(lambda: editor.question is None and not editor.busy, timeout=WAIT)

    def test_a_repository_only_not_looked_at_again_is_not_asked_about_and_one_with_remotes_is(self):
        folder = self.granted(self.work)
        dot = os.path.join(self.work, '.git')
        os.makedirs(dot)
        with open(os.path.join(dot, 'config'), 'w', encoding='utf-8') as stream:
            stream.write('[core]\n')
        # Its configuration changed since the last look, and git gives no answer: `notLooked`, nothing to list.
        self.written(self.store.set_repositories, int(folder['id']), [dot],
                     {dot: {'keys': [], 'shown': [], 'config': 'as it was'}})
        with patch.object(git_tool, '_remote_record', return_value=None):
            self.page.refresh()
            editor = self.editor(folder)
            alone = [{'repository': dot, 'remotes': [], 'unread': False, 'notLooked': True}]
            pump_until(lambda: editor.folder.get('remotes') == alone, timeout=WAIT)
            editor.look_again.emit('clicked')
            self.assertIsNone(editor.question)
            pump_until(lambda: not editor.busy, timeout=WAIT)
            # With recorded remotes it is asked about, and they are listed as recorded.
            shown = [['origin', 'https://example.invalid/x.git']]
            self.written(self.store.set_repositories, int(folder['id']), [dot],
                         {dot: {'keys': [['remote.origin.url', 'h']], 'shown': shown, 'config': 'as it was'}})
            self.page.refresh()
            editor = self.page.editor
            pump_until(lambda: editor.folder.get('remotes') == [
                {'repository': dot, 'remotes': [{'name': 'origin', 'address': 'https://example.invalid/x.git'}],
                 'unread': False, 'notLooked': True}], timeout=WAIT)
            editor.look_again.emit('clicked')
            pump_until(lambda: editor.question is not None, timeout=WAIT)
            self.assertTrue(editor.question.get_body().startswith(
                f'The remotes of {dot}:\n  origin  https://example.invalid/x.git\n\n'), editor.question.get_body())
            editor.question.emit('response', 'cancel')
            pump_until(lambda: editor.question is None and not editor.busy, timeout=WAIT)

    def test_a_folder_that_holds_tureen_s_own_says_no_command_runs_there_while_writable(self):
        share = self.place('home', '.local', 'share')
        self.place('home', '.local', 'share', 'tureen')
        folder = self.granted(share)
        self.page.refresh()
        editor = self.editor(folder)
        self.assertTrue(editor.own_row.get_visible())
        # It says what the policy does there (step 9, WP-233): a read asks every time, and nothing is "hidden".
        reads = 'The agent’s file tools ask every time before reading Tureen’s own data and settings inside it'
        self.assertIn('the sandbox runs no command in it', editor.own_row.get_subtitle())
        self.assertIn(reads, editor.own_row.get_subtitle())
        self.assertNotIn('hidden', editor.own_row.get_subtitle())
        editor.trust.set_selected(0)
        pump_until(lambda: self.stored(folder['id'])['trust'] == 'read_only'
                   and 'runs no command' not in editor.own_row.get_subtitle(), timeout=WAIT)
        self.assertIn(reads, editor.own_row.get_subtitle())
        other = self.granted(self.other)
        editor.page.get_ancestor(Adw.PreferencesDialog).pop_subpage()
        pump_until(lambda: self.page.editor is None and other['id'] in self.page.rows, timeout=WAIT)
        self.assertFalse(self.editor(other).own_row.get_visible())

    def test_a_grant_that_holds_tureen_s_own_has_a_line_that_commands_do_not_run_in_it(self):
        share = self.place('home', '.local', 'share')
        self.place('home', '.local', 'share', 'tureen')
        self.choose(self.page.granting, share)
        self.page.granting.question.emit('response', 'grant')
        words = agent_folders.holds_own_words(share)
        pump_until(lambda: self.page.warning.get_visible() and self.page.warning.get_text() == words, timeout=WAIT)
        self.assertEqual(words, f'The sandbox runs no command in {share} while it is not read only, because it holds '
                                'Tureen’s own folders.')
        self.choose(self.page.granting, self.work)
        self.assertFalse(self.page.warning.get_visible())

    def test_remove_asks_first(self):
        folder = self.granted(self.work)
        self.page.refresh()
        editor = self.editor(folder)
        editor.remove_button.emit('clicked')
        pump_until(lambda: editor.question is not None, timeout=WAIT)
        self.assertEqual(editor.question.get_heading(), f'Remove {self.work}?')
        self.assertEqual(editor.question.get_body(),
                         'The agent can no longer work in it, and its variables are removed with it. Its files stay '
                         'as they are.\n\nA run working in this folder goes on; what it then does there is asked '
                         'about every time.')
        editor.question.emit('response', 'cancel')
        pump_until(lambda: editor.question is None, timeout=WAIT)
        self.assertEqual(self.listed(), [(self.work, 'ask')])
        editor.remove_button.emit('clicked')
        pump_until(lambda: editor.question is not None, timeout=WAIT)
        editor.question.emit('response', 'remove')
        pump_until(lambda: self.listed() == [] and self.page.editor is None and not self.page.rows, timeout=WAIT)
        self.assertFalse(self.page.notice.get_visible())

    def test_an_editor_whose_folder_is_forgotten_elsewhere_closes_with_a_line(self):
        folder = self.granted(self.work)
        editor = self.editor(folder)
        self.engine.remove_folder({'id': folder['id']})  # as another window or client would
        pump_until(lambda: editor.closed and self.page.editor is None and not self.page.rows
                   and self.page.notice.get_text() == f'{self.work} is no longer granted.', timeout=WAIT)


class PageRowsTests(FoldersPageCase):
    def stored_setting(self, key):
        return {row['profile']: row['value'] for row in self.storage.db.settings.rows(key)}

    def test_each_setting_of_the_page_writes_what_its_reader_reads(self):
        rows = self.dialog.setting_rows
        # The Tools page's: the limits have a page of their own, and so has the switch of memory (WP-375).
        self.assertEqual([key for key in rows if key.startswith('agent.') and key not in (*LIMIT_KEYS, 'agent.memory')],
                         [CONTAIN, HIDE_HOME, NETWORK_PORTS, COMMAND_SECONDS, COMMAND_SECONDS_MAX, SECRET_PATTERNS])
        # Turned off only after a question, Cancel its default; cancelled, the row shows the value stored.
        for key, heading in ((CONTAIN, 'Stop Containing Commands?'), (HIDE_HOME, 'Show Your Home Folder to Commands?')):
            with self.subTest(key=key):
                row = rows[key]
                self.assertTrue(row.row.get_active())
                row.row.set_active(False)
                pump_until(lambda: row.question is not None and row.row.get_active()
                           and not row.row.get_sensitive(), timeout=WAIT)
                self.assertEqual((row.question.get_heading(), row.question.get_default_response()),
                                 (heading, 'cancel'))
                row.question.emit('response', 'cancel')
                pump_until(lambda: row.question is None and row.row.get_active() and row.row.get_sensitive(),
                           timeout=WAIT)
                self.assertEqual(self.stored_setting(key), {})
                row.row.set_active(False)
                pump_until(lambda: row.question is not None, timeout=WAIT)
                row.question.emit('response', 'change')
                pump_until(lambda: self.stored_setting(key) == {'': False} and not row.row.get_active(),
                           timeout=WAIT)
                # Turned on again at once.
                row.row.set_active(True)
                pump_until(lambda: self.stored_setting(key) == {'': True}, timeout=WAIT)
                self.assertIsNone(row.question)
        for key, value in ((COMMAND_SECONDS, 30), (COMMAND_SECONDS_MAX, 600)):
            with self.subTest(key=key):
                rows[key].row.set_value(value)
                pump_until(lambda: self.stored_setting(key) == {'': value}, timeout=WAIT)
        guarded = rows[SECRET_PATTERNS].row
        self.assertIn('so clearing the field removes only yours', guarded.get_tooltip_text())
        self.assertIn('a pattern cannot hold a comma', guarded.get_tooltip_text())
        self.assertIn('the lower of the two holds', rows[COMMAND_SECONDS_MAX].row.get_subtitle())
        guarded.set_text('*.secret, private/*, *.secret')
        guarded.emit('apply')
        pump_until(lambda: self.stored_setting(SECRET_PATTERNS) == {'': ['*.secret', 'private/*']}
                   and guarded.get_text() == '*.secret, private/*', timeout=WAIT)
        # The ports (WP-192): typed with commas, written deduplicated and sorted, as the shell tool reads them.
        ports = rows[NETWORK_PORTS]
        pump_until(lambda: ports.loaded and ports.row.get_text() == '22, 53, 80, 443', timeout=WAIT)
        self.assertIn('Empty, it may connect to any port, so every service on this computer can be reached',
                      ports.row.get_tooltip_text())
        ports.row.set_text('8443, 22, 443, 22')
        ports.row.emit('apply')
        pump_until(lambda: self.stored_setting(NETWORK_PORTS) == {'': [22, 443, 8443]}
                   and ports.row.get_text() == '22, 443, 8443', timeout=WAIT)
        for typed in ('22, http', '70000', '0', ', '.join(str(port) for port in range(1, 66))):
            with self.subTest(typed=typed):
                ports.row.set_text(typed)
                ports.row.emit('apply')
                pump_until(lambda: ports.error is not None, timeout=WAIT)
                self.assertIn('at most 64 whole numbers from 1 to 65535', ports.error)
                self.assertEqual(self.stored_setting(NETWORK_PORTS), {'': [22, 443, 8443]})
        ports.row.set_text('')
        ports.row.emit('apply')
        pump_until(lambda: self.stored_setting(NETWORK_PORTS) == {'': []} and ports.error is None, timeout=WAIT)
        self.assertEqual(contain.allowed_ports(self.engine.get_settings({'keys': [NETWORK_PORTS]})['values']
                                               [NETWORK_PORTS]['value']), ())

    def test_the_command_rules_of_the_window_s_profile_are_listed_and_removed(self):
        rules = next(row for row in self.dialog.column_rows if isinstance(row, CommandRulesList))
        made = self.written(self.storage.db.rules.add, 'command', prefix=['make', 'check'])
        never = self.written(self.storage.db.rules.add, 'command', 'deny', prefix=['rm', 'a b\nc'])
        self.written(self.storage.db.rules.add, 'command', profile='mcp', prefix=['ls'])
        self.written(self.storage.db.rules.add, 'site', tool='fetch_url', site='example.org')
        rules.refresh()
        pump_until(lambda: [row.get_title() for row in rules.rows.values()]
                   == ['make check', "rm 'a b⟨U+000A⟩c'"], timeout=WAIT)
        self.assertEqual([row.get_subtitle().split('\n')[0] for row in rules.rows.values()],
                         ['Allow: runs without asking', 'Never: refused without asking'])
        self.assertTrue(all(row.has_css_class('monospace') for row in rules.rows.values()))
        rules.buttons[str(made)].emit('clicked')
        pump_until(lambda: list(rules.rows) == [str(never)] and self.storage.db.rules.get(made) is None,
                   timeout=WAIT)
        self.assertEqual(sorted(rule['kind'] for rule in self.storage.db.rules.rules()), ['command', 'command', 'site'])

    def test_where_commands_run_is_said_in_each_mode(self):
        self.assertEqual((self.mode.row.get_title(), self.mode.row.get_subtitle()),
                         ('Not Known Yet', 'Tureen has not yet found out whether it can contain commands here.'))
        switched_off = contain.decide(False, system=Outside())
        apparmor = contain._ask(contain.APPARMOR, 'Commands cannot be contained because AppArmor does not allow '
                                '/usr/bin/bwrap to create user namespaces.')
        flatpak = contain.check(system=Outside(flatpak=True))
        for check, title, words in (
                (contain.Check(contain.CONTAINED), 'Contained', contain.contained_sentence(True)),
                (switched_off, 'Ask by Rule', 'Commands are not contained, because containing them is switched off. '
                                              'Each command asks before it runs, by your rules. '
                                              + contain.readable()),
                (apparmor, 'Ask by Rule', apparmor.sentence),
                (flatpak, 'No Shell', 'Tureen runs as a Flatpak, where it cannot start its own sandbox for commands, '
                                      'so the agent has no shell tool there. The file tools still work.')):
            with self.subTest(mode=check.mode, cause=check.cause):
                self.engine.containment = check
                self.mode.refresh()
                pump_until(lambda: (self.mode.row.get_title(), self.mode.row.get_subtitle()) == (title, words),
                           timeout=WAIT)
        self.assertIn('Until then, each command asks before it runs, by your rules.', apparmor.sentence)
        # The engine's sentence follows the home folder shown to commands; the row reads it again when that changes.
        self.engine.containment = contain.Check(contain.CONTAINED)
        self.mode.refresh()
        pump_until(lambda: self.mode.row.get_subtitle() == contain.contained_sentence(True), timeout=WAIT)
        self.engine.set_setting({'key': HIDE_HOME, 'value': False})
        pump_until(lambda: self.mode.row.get_subtitle() == contain.contained_sentence(False), timeout=WAIT)
        self.assertIn('can read the rest of your home folder', self.mode.row.get_subtitle())

    def test_a_mode_that_cannot_be_read_is_not_known_never_the_last_one(self):
        self.engine.containment = contain.Check(contain.CONTAINED)
        self.mode.refresh()
        pump_until(lambda: self.mode.row.get_title() == 'Contained', timeout=WAIT)
        with patch.object(self.engine, 'list_folders', side_effect=RuntimeError('The daemon has gone.')):
            self.mode.refresh()
            pump_until(lambda: (self.mode.row.get_title(), self.mode.row.get_subtitle())
                       == ('Not Known', 'The daemon has gone.'), timeout=WAIT)
        self.assertIsNone(self.mode.containment)

    def test_switching_containment_off_reads_the_mode_again_until_it_changes(self):
        self.engine.containment = contain.Check(contain.CONTAINED)
        self.mode.refresh()
        pump_until(lambda: self.mode.row.get_title() == 'Contained' and not self.mode._reading
                   and (self.mode.containment or {}).get('cause') is None, timeout=WAIT)
        row = self.dialog.setting_rows[CONTAIN]
        row.row.set_active(False)
        pump_until(lambda: row.question is not None, timeout=WAIT)
        row.question.emit('response', 'change')
        pump_until(lambda: self.mode._follow != 0, timeout=WAIT)
        # The daemon decides it again; here the test does, as the daemon would.
        self.engine.containment = contain.decide(False, system=Outside())
        pump_until(lambda: self.mode.row.get_title() == 'Ask by Rule' and self.mode._follow == 0, timeout=WAIT)


if __name__ == '__main__':
    unittest.main()
