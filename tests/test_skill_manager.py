"""The Skill Manager (step 13, WP-306): the list by place with its switches, what is said of what could not be read, the
further folders' row, one skill's page with its scripts' switch, Open Folder and Remove. A real window over a real engine;
every skill is under a temporary home folder. The two functions that reach the desktop, the one that moves to the trash
and the one that opens a folder, are the test's own in every test here. Needs a display."""
from gettext import gettext as _
import os
import shutil
from types import SimpleNamespace
from unittest.mock import patch

from gi.repository import GLib, Gtk

from skill_kit import built_in
from src.engine.errors import EngineError
from src.settings_registry import SKILL_FOLDERS
from src.skills import places, trash
from src.widgets import skill_manager
from test_agent_view import WAIT
from test_skills_page import SkillsCase
from test_ui import pump_until

SCRIPT = {'scripts/say.sh': '#!/bin/sh\n'}
# The real one, which `ManagerCase` puts a stand-in for.
OPEN_FOLDER = skill_manager.open_folder
NO_SCRIPTS = 'It has scripts, and they may not run.'


class ManagerCase(SkillsCase):
    def setUp(self):
        super().setUp()
        self.library = self.storage.db.skills.library
        self.trashed, self.opened_folders = [], []
        self.bin = os.path.join(self.home, 'bin')
        os.mkdir(self.bin)
        self.stack.enter_context(built_in())
        self.stack.enter_context(patch.object(places, 'SYSTEM', os.path.join(self.home, 'etc', 'codex', 'skills')))
        self.stack.enter_context(patch.object(trash, 'to_trash', self.put_away))
        self.stack.enter_context(patch.object(skill_manager, 'open_folder', self.open_folder))

    def put_away(self, entry):
        self.trashed.append(entry)
        os.rename(entry, os.path.join(self.bin, os.path.basename(entry)))

    def open_folder(self, window, path, failed):
        self.opened_folders.append((window, path))
        self.failed = failed

    def scripted(self, parent, name):
        folder = self.skill(parent, name)
        for path, text in SCRIPT.items():
            (folder / path).parent.mkdir(exist_ok=True)
            (folder / path).write_text(text)
        return folder

    def manager(self, window=None):
        """The dialog, its first read drawn."""
        self.shown = window or self.window()[0]
        self.shown.present()
        manager = self.shown.show_skill_manager()
        self.toasted = []
        said = manager.toasts.add_toast
        manager.toasts.add_toast = lambda toast: (self.toasted.append(toast.get_title()), said(toast))
        self.ready(manager)
        return manager

    @staticmethod
    def ready(manager):
        pump_until(lambda: not manager.reading and (manager.found is not None or manager.failed.get_visible()),
                   timeout=WAIT)

    @staticmethod
    def groups(manager):
        found = []
        for group, listed in manager._drawn:
            found.append((group.get_first_child().get_text(), [
                (row.name.get_text(), row.switch.get_active(), row.marks.get_text(), row.switch.get_sensitive())
                for row in listed]))
        return found

    @staticmethod
    def row(manager, name, place='library'):
        return next(row for key, row in manager.rows.items() if key[0] == place and row.skill['name'] == name)

    def page(self, manager, name, place='library'):
        page = manager.open_skill(self.row(manager, name, place).skill)
        pump_until(lambda: page.view.skill is not None and not page.busy, timeout=WAIT)
        return page

    def on(self, name, place='library'):
        return self.engine_skill(name, place)['on']

    def engine_skill(self, name, place='library'):
        return self.runtime.engine.get_skill({'place': place, 'name': name})

    def answer(self, manager, response, heading):
        """Answer the question that stands, whose heading is as given."""
        pump_until(lambda: manager.question is not None, timeout=WAIT)
        question = manager.question
        self.assertEqual(question.get_heading(), heading)
        self.assertEqual((question.get_default_response(), question.get_close_response()), ('cancel', 'cancel'))
        question.set_close_response(response)
        question.close()
        pump_until(lambda: manager.question is not question, timeout=WAIT)
        return question


class ListTests(ManagerCase):
    def test_every_skill_outside_a_project_by_place_and_found_by_a_word(self):
        self.skill(self.library, 'poems', 'Writes <b>verse</b> & rhyme.')
        self.skill(self.agents_place, 'sums')
        self.skill(self.agents_place, 'tureen-mine')
        self.skill(self.claude, 'sums')
        self.scripted(self.claude, 'lint')
        self.switched('agents', 'sums')
        self.switched('claude', 'sums')
        self.skill(os.path.join(self.work, '.agents', 'skills'), 'inside')
        self.granted('yes')
        manager = self.manager()
        found = self.groups(manager)
        self.assertEqual([heading for heading, _rows in found],
                         [_('Tureen’s library'), '~/.agents/skills', '~/.claude/skills', _('Built in')])
        self.assertEqual([[(name, on, usable) for name, on, _marks, usable in rows] for _heading, rows in found[:3]],
                         [[('poems', False, True)], [('sums', True, True), ('tureen-mine', False, False)],
                          [('lint', False, True), ('sums', True, True)]])
        self.assertIn('~/.agents/skills', found[2][1][1][2])  # hidden by, in words
        self.assertTrue(found[1][1][1][2])
        self.assertTrue(found[3][1])
        poems = self.row(manager, 'poems')
        self.assertEqual(poems.description.get_text(), 'Writes <b>verse</b> & rhyme.')
        manager.search.set_text('VERSE')
        pump_until(lambda: len(manager.rows) == 1, timeout=WAIT)
        self.assertEqual([name for name, *_more in self.groups(manager)[0][1]], ['poems'])
        manager.search.set_text('nothing of the kind')
        pump_until(lambda: manager.nothing.get_visible(), timeout=WAIT)
        self.assertEqual(manager.nothing.get_text(), _('No skill holds these words.'))
        manager.search.set_text('')
        pump_until(lambda: self.groups(manager) == found, timeout=WAIT)
        self.assertIs(self.row(manager, 'poems'), poems)
        poems.show_skill({**poems.skill, 'description': 'a\u200bb'})
        self.assertEqual(poems.description.get_text(), 'a⟨U+200B⟩b')

    def test_a_long_list_is_cut_and_the_field_finds_what_is_not_drawn(self):
        for name in ('a', 'b', 'c'):
            self.skill(self.library, name, 'One of three.')
        self.stack.enter_context(patch.object(skill_manager, 'MOST', 2))
        manager = self.manager()
        manager.filter('one of three')
        self.assertEqual((list(manager.rows), manager.more.get_text(), manager.more.get_visible()),
                         ([('library', '', os.path.join(self.library, name)) for name in ('a', 'b')],
                          _('{0} more. Find one by its name.').format(1), True))
        manager.filter('c')
        self.assertIn('c', [row.skill['name'] for row in manager.rows.values()])

    def test_a_switch_is_seen_by_an_open_tab_and_the_other_way(self):
        self.skill(self.library, 'poems')
        self.scripted(self.library, 'sums')
        window = self.window()[0]
        page = self.listed(self.tab(window))
        manager = self.manager(window)
        self.assertEqual([row.name for row in page.rows.values() if row.name == 'poems'], [])
        row = self.row(manager, 'poems')
        row.switch.grab_focus()
        row.switch.set_active(True)
        self.assertFalse(row.get_sensitive())
        pump_until(lambda: row.get_sensitive() and 'poems' in [row.name for row in page.rows.values()], timeout=WAIT)
        self.assertTrue(self.on('poems'))
        self.ready(manager)
        self.assertIs(self.row(manager, 'poems'), row)
        # Waited for: on X11 the focus comes back to the row a turn of the loop after it may be used again.
        pump_until(row.switch.is_focus, timeout=WAIT)
        self.assertEqual(self.toasted, [])
        self.row(manager, 'sums').switch.set_active(True)
        pump_until(lambda: self.toasted == [_(NO_SCRIPTS)], timeout=WAIT)
        self.runtime.engine.update_skill({'place': 'library', 'name': 'poems', 'on': False})
        pump_until(lambda: not row.switch.get_active()
                   and 'poems' not in [row.name for row in page.rows.values()], timeout=WAIT)

    def test_a_refused_switch_goes_back_and_the_engine_s_words_are_said(self):
        self.skill(self.library, 'poems')
        manager = self.manager()
        row = self.row(manager, 'poems')
        poems = os.path.join(self.library, 'poems', 'SKILL.md')
        with open(poems) as file:
            text = file.read()

        def refused(*_args):
            # Read while the row waits: `draw` passes it over, so only the read after the refusal can show this.
            with open(poems, 'w') as file:
                file.write(text.replace('What poems does.', 'Changed.'))
            raise EngineError('Not <b>today</b>.')
        with patch.object(type(self.context.engine), 'update_skill', side_effect=refused) as asked:
            row.switch.set_active(True)
            pump_until(lambda: self.toasted == ['Not <b>today</b>.'], timeout=WAIT)
            pump_until(lambda: row.description.get_text() == 'Changed.' and not manager.reading, timeout=WAIT)
            self.assertEqual(asked.call_count, 1)  # and none as the switch went back
        self.assertEqual((row.switch.get_active(), row.get_sensitive(), self.on('poems')), (False, True, False))

    def test_a_switch_that_switched_another_folder_of_the_name_says_so(self):
        os.rename(self.skill(self.library, 'sums'), os.path.join(self.library, 'two'))
        manager = self.manager()
        row = self.row(manager, 'sums')
        os.rename(self.skill(self.library, 'sums'), os.path.join(self.library, 'one'))  # by hand: nothing tells of it
        row.switch.set_active(True)
        pump_until(lambda: self.toasted == [_('Another folder named {0} is the one in use, and it was switched.').format(
            'sums')], timeout=WAIT)
        one = ('library', '', os.path.join(self.library, 'one'))
        pump_until(lambda: one in manager.rows and manager.rows[one].switch.get_active() and not manager.reading,
                   timeout=WAIT)
        self.assertFalse(row.switch.get_active())

    def test_a_row_activated_opens_one_page_however_often(self):
        for name in ('poems', 'sums'):
            self.skill(self.library, name)
        manager = self.manager()
        _group, listed = manager._drawn[0]
        for name in ('poems', 'poems', 'sums'):
            listed.emit('row-activated', self.row(manager, name))
        stack = manager.navigation.get_navigation_stack()
        self.assertEqual(stack.get_n_items(), 2)
        self.assertEqual(manager.page.skill['name'], 'poems')
        first = manager.page
        second = manager.open_skill(self.row(manager, 'sums').skill)
        self.assertEqual((stack.get_n_items(), first.closed), (2, True))
        pump_until(lambda: second.view.skill is not None, timeout=WAIT)
        manager.navigation.pop()
        pump_until(lambda: manager.page is None, timeout=WAIT)
        self.assertEqual(manager.navigation.get_visible_page().get_tag(), 'list')
        listed.emit('row-activated', self.row(manager, 'poems'))
        self.assertEqual(manager.page.skill['name'], 'poems')

    def test_refresh_a_refused_read_and_what_is_not_read(self):
        with patch.object(type(self.context.engine), 'list_skills', side_effect=EngineError('No list today.')):
            manager = self.manager()
            self.assertEqual((manager.failed_words.get_text(), manager.failed.get_visible()), ('No list today.', True))
        broken = os.path.join(self.library, 'broken')
        os.makedirs(broken)
        with open(os.path.join(broken, 'SKILL.md'), 'w') as made:
            made.write('no header')
        self.skill(self.library, 'poems')
        manager.try_again.emit('clicked')
        self.ready(manager)
        self.assertFalse(manager.failed.get_visible())
        faults = [(row.get_title(), row.get_subtitle()) for row in manager.fault_list]
        self.assertTrue(dict(faults)[broken])
        self.assertIn(('~/.agents/skills', _('This folder does not exist.')), faults)
        os.rename(os.path.join(self.library, 'poems'), os.path.join(self.bin, 'poems'))
        shutil.rmtree(broken)
        manager.refresh_action.activate(None)
        self.ready(manager)
        self.assertNotIn('library', [key[0] for key in manager.rows])
        self.assertNotIn(broken, [row.get_title() for row in manager.fault_list])

    def test_the_further_folders_row_writes_the_setting_and_the_list_is_read_again(self):
        mine = os.path.join(self.home, 'mine')
        self.skill(mine, 'poems')
        manager = self.manager()
        self.assertNotIn('folder', [key[0] for key in manager.rows])
        self.storage.db.settings.set(SKILL_FOLDERS, [mine])
        pump_until(lambda: ('folder', mine, os.path.join(mine, 'poems')) in manager.rows
                   and mine in manager.folders.row.get_text(), timeout=WAIT)
        manager.folders.row.set_text('')
        manager.folders.row.emit('apply')
        pump_until(lambda: 'folder' not in [key[0] for key in manager.rows], timeout=WAIT)
        found = self.runtime.engine.get_settings({'keys': [SKILL_FOLDERS]})['values'][SKILL_FOLDERS]
        self.assertEqual(list(found['value']), [])

    def test_add_s_four_entries_each_enabled(self):
        manager = self.manager()
        menu = manager.add_button.get_menu_model()
        entries = [(menu.get_item_attribute_value(at, 'label').get_string(),
                    menu.get_item_attribute_value(at, 'action').get_string()) for at in range(menu.get_n_items())]
        self.assertEqual(entries, [(_('From GitHub…'), 'skills.add-github'), (_('From a Zip…'), 'skills.add-zip'),
                                   (_('From a Folder…'), 'skills.add-folder'),
                                   (_('Search SkillsMP…'), 'skills.search-skillsmp')])
        self.assertEqual({name: action.get_enabled() for name, action in manager.adding.items()},
                         {'add-github': True, 'add-zip': True, 'add-folder': True, 'search-skillsmp': True})

    def test_one_dialog_opened_by_the_menu_or_a_tab_and_closed_with_the_window(self):
        window = self.window()[0]
        page = self.listed(self.tab(window))
        self.assertEqual(page.manager_row.get_action_name(), 'win.skill_manager')
        window.lookup_action('skill_manager').activate(None)
        manager = window.skill_manager
        self.ready(manager)
        self.skill(self.library, 'poems')  # put there by hand: nothing tells of it
        self.assertIs(window.show_skill_manager(), manager)
        pump_until(lambda: 'poems' in [row.skill['name'] for row in manager.rows.values()], timeout=WAIT)
        manager.close()
        pump_until(lambda: window.skill_manager is None and manager.requests.closed, timeout=WAIT)
        found = manager.found
        self.switched('library', 'poems')
        again = window.show_skill_manager()
        self.assertIsNot(again, manager)
        self.ready(again)
        self.assertIs(manager.found, found)
        page = self.page(again, 'poems')
        page.remove_button.emit('clicked')
        with patch.object(self.context.services, 'shutdown'):
            window.request_shutdown()
            pump_until(lambda: again.requests.closed and window._allow_close, timeout=WAIT)
        self.assertTrue(page.closed)
        self.assertEqual(self.trashed, [])


class PageTests(ManagerCase):
    def test_scripts_are_asked_about_and_the_hash_shown_is_the_hash_sent(self):
        folder = self.scripted(self.library, 'sums')
        self.switched('library', 'sums')
        manager = self.manager()
        page = self.page(manager, 'sums')
        self.assertTrue(page.scripts.get_visible())
        heading = _('Let the scripts of {0} run?').format('sums')
        page.scripts.set_active(True)
        question = self.answer(manager, 'cancel', heading)
        self.assertEqual(question.get_response_label('go'), _('Let Them Run'))
        self.assertFalse(page.scripts.get_active())
        self.assertFalse(self.engine_skill('sums')['scriptsAllowed'])
        # Changed after it was shown: refused, read again, and said.
        shown = page.view.skill['hash']
        (folder / 'scripts' / 'say.sh').write_text('#!/bin/sh\necho other\n')
        page.scripts.set_active(True)
        self.answer(manager, 'go', heading)
        pump_until(lambda: page.words.get_visible() and page.view.skill['hash'] != shown, timeout=WAIT)
        self.assertEqual(page.words.get_text(),
                         _('Its files changed since this page was read. Look at it again, then decide.'))
        self.assertFalse(page.scripts.get_active())
        sent, real = [], self.context.engine.update_skill
        with patch.object(type(self.context.engine), 'update_skill',
                          lambda _engine, params, *more: (sent.append(params), real(params, *more))[1]):
            page.scripts.set_active(True)
            self.answer(manager, 'go', heading)
            pump_until(lambda: not page.busy and page.scripts.get_active(), timeout=WAIT)
            page.scripts.set_active(False)
            pump_until(lambda: len(sent) == 2 and not page.busy, timeout=WAIT)
        named = {'place': 'library', 'name': 'sums'}
        self.assertEqual(sent, [{**named, 'scripts': True, 'hash': page.view.skill['hash']}, {**named, 'scripts': False}])
        self.assertFalse(page.words.get_visible())
        self.assertFalse(self.engine_skill('sums')['scriptsAllowed'])

    def test_a_read_that_brings_other_files_says_so_and_closes_the_question(self):
        folder = self.scripted(self.library, 'sums')
        self.skill(self.library, 'poems')
        manager = self.manager()
        page = self.page(manager, 'sums')
        shown = page.view.skill['hash']
        manager.read()
        self.ready(manager)
        self.assertFalse(page.words.get_visible())
        page.scripts.set_active(True)
        pump_until(lambda: manager.question is not None, timeout=WAIT)
        (folder / 'scripts' / 'say.sh').write_text('#!/bin/ls\n')  # as long as before
        self.switched('library', 'poems')
        pump_until(lambda: page.view.skill['hash'] != shown and manager.question is None, timeout=WAIT)
        self.assertEqual((page.words.get_text(), page.words.get_visible()), (
            _('Its files changed since this page was read. Look at it again, then decide.'), True))
        self.assertFalse(page.scripts.get_active())
        self.assertFalse(self.engine_skill('sums')['scriptsAllowed'])

    def test_a_folder_that_could_not_be_opened_is_said_and_a_dismissal_is_not(self):
        answers, asked = [(Gtk.DialogError.DISMISSED, 'Dismissed'), (Gtk.DialogError.FAILED, 'No program.')], []

        class Launcher:
            def __init__(self, file):
                self.path = file.get_path()

            def launch(self, window, _cancellable, done):
                asked.append((window, self.path))
                done(self, None)

            def launch_finish(self, _result):
                code, words = answers.pop(0)
                raise GLib.Error.new_literal(Gtk.dialog_error_quark(), words, code)
        failed: list = []
        with patch.object(skill_manager, 'Gtk', SimpleNamespace(
                FileLauncher=Launcher, DialogError=Gtk.DialogError, dialog_error_quark=Gtk.dialog_error_quark)):
            for _time in range(2):
                OPEN_FOLDER(None, self.home, failed.append)
        self.assertEqual((asked, failed, answers), ([(None, self.home)] * 2, ['No program.'], []))

    def test_what_a_page_offers_of_each_place(self):
        self.skill(self.library, 'poems')
        self.scripted(self.agents_place, 'sums')
        self.skill(self.agents_place, 'tureen-mine')
        manager = self.manager()
        builtin = next(row.skill['name'] for key, row in manager.rows.items() if key[0] == 'builtin')
        for name, place, wanted in (('poems', 'library', (False, True, True)), ('sums', 'agents', (True, False, True)),
                                    ('tureen-mine', 'agents', (False, False, False)),
                                    (builtin, 'builtin', (False, False, True))):
            with self.subTest(name=name):
                page = self.page(manager, name, place)
                self.assertEqual((page.scripts.get_visible(), page.buttons.get_visible(), page.switch.get_sensitive()),
                                 wanted)
                manager.navigation.pop()
                pump_until(lambda: manager.page is None, timeout=WAIT)
                self.assertTrue(page.closed)
        page = self.page(manager, 'poems')
        page.switch.set_active(True)
        pump_until(lambda: self.on('poems') and not page.busy, timeout=WAIT)
        self.assertTrue(self.row(manager, 'poems').switch.get_active())
        page.open_button.emit('clicked')
        self.assertEqual(self.opened_folders, [(self.shown, os.path.join(self.library, 'poems'))])
        self.failed('No program opens folders.')
        self.assertEqual(self.toasted, ['No program opens folders.'])

    def test_a_second_folder_of_a_name_is_told_and_only_itself_is_removed(self):
        for name in ('one', 'two'):
            os.rename(self.skill(self.library, 'sums', name), os.path.join(self.library, name))
        manager = self.manager()
        second = manager.rows[('library', '', os.path.join(self.library, 'two'))]
        self.assertFalse(second.switch.get_sensitive())
        page = manager.open_skill(second.skill)
        pump_until(lambda: page.view.skill is not None, timeout=WAIT)
        self.assertTrue(page.second.get_visible())
        self.assertIn(os.path.join(self.library, 'two'), page.second.get_text())
        self.assertFalse(page.switch.get_sensitive())
        page.remove_button.emit('clicked')
        self.answer(manager, 'go', _('Move {0} to the trash?').format('sums'))
        pump_until(lambda: manager.page is None, timeout=WAIT)
        self.assertEqual(self.trashed, [os.path.join(os.path.realpath(self.library), 'two')])

    def test_a_link_removed_is_said_to_be_one(self):
        far = self.skill(os.path.join(self.home, 'far'), 'sums')
        os.makedirs(self.library, exist_ok=True)
        os.symlink(far, os.path.join(self.library, 'sums'))
        manager = self.manager()
        page = self.page(manager, 'sums')
        page.remove_button.emit('clicked')
        self.answer(manager, 'go', _('Move {0} to the trash?').format('sums'))
        pump_until(lambda: manager.page is None and 'library' not in [key[0] for key in manager.rows], timeout=WAIT)
        self.assertEqual(self.toasted,
                         [_('The link {0} was removed. The folder it led to is as it was.').format('sums')])
        self.assertEqual((self.trashed, (far / 'SKILL.md').exists()), ([], True))

    def test_remove_asks_then_the_folder_goes_and_the_page_is_left(self):
        self.skill(self.library, 'sums')
        self.switched('library', 'sums')
        manager = self.manager()
        page = self.page(manager, 'sums')
        page.remove_button.emit('clicked')
        heading = _('Move {0} to the trash?').format('sums')
        question = self.answer(manager, 'cancel', heading)
        self.assertIn(os.path.join(self.library, 'sums'), question.get_body())
        self.assertEqual((self.trashed, question.get_response_label('go')), ([], _('Move to Trash')))
        page.remove_button.emit('clicked')
        self.answer(manager, 'go', heading)
        pump_until(lambda: manager.page is None and 'library' not in [key[0] for key in manager.rows], timeout=WAIT)
        self.assertEqual(self.trashed, [os.path.join(os.path.realpath(self.library), 'sums')])
        self.assertEqual(self.storage.db.skills.rows(), [])
        self.assertEqual(self.toasted, [_('{0} was removed.').format('sums')])

    def test_where_the_trash_refuses_deleting_is_offered(self):
        folder = self.skill(self.library, 'sums')
        manager = self.manager()
        page = self.page(manager, 'sums')
        first = _('Move {0} to the trash?').format('sums')
        second = _('{0} could not be moved to the trash. Delete it for good?').format('sums')
        with patch.object(trash, 'to_trash', side_effect=trash.NoTrash('none here')):
            page.remove_button.emit('clicked')
            self.answer(manager, 'go', first)
            question = self.answer(manager, 'cancel', second)
            self.assertEqual(question.get_response_label('go'), _('Delete'))
            self.assertTrue(folder.exists())
            self.assertIs(manager.page, page)
            page.remove_button.emit('clicked')
            self.answer(manager, 'go', first)
            self.answer(manager, 'go', second)
            pump_until(lambda: manager.page is None, timeout=WAIT)
        self.assertFalse(folder.exists())

    def test_a_skill_gone_by_hand_leaves_its_page_with_nothing_to_switch(self):
        folder = self.skill(self.library, 'sums')
        self.switched('library', 'sums')
        manager = self.manager()
        page = self.page(manager, 'sums')
        shutil.rmtree(folder)
        manager.read()
        pump_until(lambda: page.gone and not page.switch.get_sensitive(), timeout=WAIT)
        page.remove_button.emit('clicked')
        self.answer(manager, 'go', _('Move {0} to the trash?').format('sums'))
        pump_until(lambda: manager.page is None, timeout=WAIT)
        self.assertEqual((self.trashed, self.storage.db.skills.rows()), ([], []))


del SkillsCase
