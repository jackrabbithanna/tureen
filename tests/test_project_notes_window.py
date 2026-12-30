"""A project's notes in the window (step 23, WP-438): their group in an agent's Memory panel, after the working folder's, as the tab
is moved and the project renamed, archived and deleted; their group on the Memory page of Preferences, with Forget All; Belongs To,
which offers the projects; the row that says what a run read; and what a move and a deletion say of them. A project's name is
plain text everywhere. The host's chat is scripted. Needs a display."""
from gettext import gettext as _
import os
import tempfile
import unittest
from unittest.mock import patch

from gi.repository import Adw, Gdk, Gtk

from src.settings_registry import MEMORY
from src.widgets import note_rows, notes_read, timeline as tl
from src.widgets.memory_page import MemoryNotes
from src.widgets.note_rows import NoteDialog, OfProject
from src.widgets.project_page import delete_words
from src.notes_store import PERSON
from test_chat_view import answer, find, script
from test_memory import place
from test_session_projects import KEEPS, MARKUP, NOT_SENT, SENT, WAIT, ProjectWindowCase
from test_ui import pump_until


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class ProjectNoteTests(ProjectWindowCase):
    def setUp(self):
        super().setUp()
        self.asked: list = []
        temp = tempfile.TemporaryDirectory(prefix='tureen-project-notes-')
        self.addCleanup(temp.cleanup)
        root = os.path.realpath(temp.name)
        self.storage.db.folders.environ = {'HOME': os.path.join(root, 'home')}
        self.work, self.further = (os.path.join(root, name) for name in ('work', 'further'))
        for path in (self.work, self.further):
            os.makedirs(path)
            self.engine.add_folder({'path': path, 'trust': 'ask'})

    # Helpers.

    def note(self, words, folder=None, project=None):
        return self.storage.db.notes.add(words, place(folder, project), PERSON)['id']

    def everything(self):
        return {row['words']: (row['folder'], row['project_id']) for row in self.storage.db.notes.every()}

    def panel(self, window, project=None):
        """A new agent's tab, in the project, the pane open at its notes."""
        if project is not None:
            window.new_in_project('agent', project)
        else:
            window.new_agent_tab()
        tab = self.taken(window, 'agent')
        self.show_panel(tab, 'memory')
        return tab

    @staticmethod
    def drawn(shown):
        """Each group of a list: its heading, and its notes' words."""
        return [(group['title'], [parts['words'].get_text() for parts in group['rows'].values()]) for group in shown.groups.values()]

    def shows(self, shown, *groups):
        try:
            pump_until(lambda: shown.loaded and self.drawn(shown) == list(groups), timeout=WAIT)
        except AssertionError:
            self.assertEqual(self.drawn(shown), list(groups))
            raise

    def plain(self, shown, title):
        """The group's heading is there in these very words, as plain text."""
        labels = [label for label in find(shown.row, Gtk.Label) if label.get_text() == title]
        self.assertTrue(labels)
        self.assertFalse([label for label in labels if label.get_use_markup()])

    def edited(self, shown, button) -> NoteDialog:
        shown.dialog = None
        button.emit('clicked')
        pump_until(lambda: isinstance(shown.dialog, NoteDialog) and shown.dialog.get_mapped(), timeout=WAIT)
        return shown.dialog

    @staticmethod
    def places(dialog):
        model = dialog.place.get_model()
        return [model.get_string(index) for index in range(model.get_n_items())]

    def saved(self, dialog):
        self.assertTrue(dialog.save.get_sensitive())
        dialog.save.emit('clicked')
        pump_until(lambda: not dialog.get_mapped(), timeout=WAIT)

    @staticmethod
    def parts(shown, words):
        return next(parts for group in shown.groups.values() for parts in group['rows'].values() if parts['words'].get_text() == words)

    def forgets_all(self, shown, project, chosen='forget'):
        """Forget All of the project's group pressed and answered: the question."""
        present = note_rows.Adw.AlertDialog.present

        def presented(dialog, parent=None):
            self.asked.append(dialog)
            present(dialog, parent)
        with patch.object(note_rows.Adw.AlertDialog, 'present', presented):
            shown.groups[OfProject(project)]['forget_all'].emit('clicked')
        question = self.asked.pop()
        pump_until(question.get_mapped, timeout=WAIT)
        self.assertFalse(question.get_heading_use_markup())
        question.set_close_response(chosen)
        question.force_close()
        return question.get_heading()

    # The panel.

    def test_the_panel_has_the_project_s_group_after_the_working_folder_s(self):
        project, other = self.put(MARKUP), self.put('Other')
        for words, folder, of in (('Of all.', None, None), ('Of the work.', self.work, None), ('Of the further.', self.further, None),
                                  ('Of it.', None, project), ('Of the other.', None, other)):
            self.note(words, folder, of)
        window, _tab = self.opens()
        tab = self.panel(window, project)
        own, everywhere = (f'Project: {MARKUP}', ['Of it.']), ('Everywhere', ['Of all.'])
        self.shows(tab.folder_notes, own, everywhere)
        self.plain(tab.folder_notes, f'Project: {MARKUP}')
        # Add Note begins with the project where no folder is chosen, and else with the working folder.
        dialog = self.edited(tab.folder_notes, tab.folder_notes.add)
        self.assertEqual((dialog.belongs(), sorted(self.places(dialog))), (OfProject(project), sorted(
            ['Everywhere', self.work, self.further, f'Project: {MARKUP}', 'Project: Other'])))
        dialog.field.get_buffer().set_text('Added.')
        self.saved(dialog)
        self.assertEqual(self.everything()['Added.'], (None, project))
        own = (f'Project: {MARKUP}', ['Added.', 'Of it.'])
        self.shows(tab.folder_notes, own, everywhere)
        tab.folders.set_values(self.work, [self.further])
        tab.folders.emit('changed')
        self.shows(tab.folder_notes, (self.work, ['Of the work.']), own, (self.further, ['Of the further.']), everywhere)
        dialog = self.edited(tab.folder_notes, tab.folder_notes.add)
        self.assertEqual(dialog.belongs(), self.work)
        dialog.force_close()
        self.assertEqual(self.forgets_all(tab.folder_notes, project), f'Forget all 2 notes for the project {MARKUP}?')
        self.shows(tab.folder_notes, (self.work, ['Of the work.']), (f'Project: {MARKUP}', []), (self.further, ['Of the further.']),
                   everywhere)
        self.assertEqual(sorted(self.everything()), ['Of all.', 'Of the further.', 'Of the other.', 'Of the work.'])

    def test_the_panel_follows_a_move_a_new_name_an_archiving_and_a_deletion(self):
        project = self.put('Heron')
        self.note('Of it.', project=project)
        window, _tab = self.opens()
        tab = self.panel(window)
        self.shows(tab.folder_notes, ('Everywhere', []))
        self.press(tab.project.button, _('Move to Project…'))
        self.choose(window, project)
        self.shows(tab.folder_notes, ('Project: Heron', ['Of it.']), ('Everywhere', []))
        self.engine.put_project({'id': project, 'name': MARKUP})
        self.shows(tab.folder_notes, (f'Project: {MARKUP}', ['Of it.']), ('Everywhere', []))
        self.engine.put_project({'id': project, 'archived': True})
        self.shows(tab.folder_notes, (f'Project: {MARKUP} (archived)', ['Of it.']), ('Everywhere', []))
        # An archived project's note stays where it is while its words are corrected, or is moved.
        dialog = self.edited(tab.folder_notes, self.parts(tab.folder_notes, 'Of it.')['edit'])
        self.assertEqual((dialog.belongs(), self.places(dialog)[-1]), (OfProject(project), f'Project: {MARKUP} (archived)'))
        dialog.field.get_buffer().set_text('Corrected.')
        self.saved(dialog)
        self.assertEqual(self.everything(), {'Corrected.': (None, project)})
        self.engine.delete_project({'id': project})
        self.shows(tab.folder_notes, ('Everywhere', []))
        self.assertEqual(self.everything(), {})

    def test_add_note_in_an_archived_project_says_that_it_takes_none(self):
        project = self.put(MARKUP)
        window, _tab = self.opens()
        tab = self.panel(window, project)
        self.shows(tab.folder_notes, (f'Project: {MARKUP}', []), ('Everywhere', []))
        dialog = self.edited(tab.folder_notes, tab.folder_notes.add)
        self.assertEqual((dialog.belongs(), dialog.closed_project.get_visible()), (OfProject(project), False))
        dialog.force_close()
        self.engine.put_project({'id': project, 'archived': True})
        self.shows(tab.folder_notes, (f'Project: {MARKUP} (archived)', []), ('Everywhere', []))
        dialog = self.edited(tab.folder_notes, tab.folder_notes.add)
        said = dialog.closed_project
        pump_until(said.get_mapped, timeout=WAIT)
        self.assertEqual((dialog.belongs(), said.get_visible(), said.get_text(), said.get_use_markup()),
                         (None, True, f'{MARKUP} is archived and takes no new note.', False))
        self.assertNotIn(OfProject(project), dialog.places)
        dialog.force_close()

    def test_what_a_run_was_sent_is_shown_under_the_project_s_name(self):
        project = self.put(MARKUP)
        self.note('Of it.', project=project)
        self.note('Of all.')
        window, _tab = self.opens()
        tab = self.panel(window, project)
        self.write(tab, 'Begin.')
        self.chat.side_effect = script(answer('Done.'))
        self.begins(tab)

        def heads():
            return [row for row in tab.timeline.store if row.kind == tl.NOTE and row.fields.get('name', '').endswith(':notes')]
        pump_until(lambda: bool(heads()), timeout=WAIT)
        labels = list(notes_read.NotesRead(heads()[0].fields).text)
        texts = [label.get_text() for label in labels]
        self.assertLess(texts.index(f'For the project {MARKUP}'), texts.index('For every folder'))
        self.assertFalse([label for label in labels if label.get_use_markup()])

    # The page of Preferences.

    def page(self, window):
        window.activate_action(notes_read.OPEN_MEMORY, None)
        pump_until(lambda: window.preferences is not None and window.preferences.get_visible_page_name() == 'memory', timeout=WAIT)
        return next(row for row in window.preferences.column_rows if isinstance(row, MemoryNotes))

    def test_the_page_has_every_project_with_notes_by_its_name(self):
        project, old, _bare = self.put(MARKUP), self.put('Old'), self.put('Bare')
        for words, folder, of in (('Of all.', None, None), ('Of the work.', self.work, None), ('Of it.', None, project),
                                  ('Of it too.', None, project), ('Of the old.', None, old)):
            self.note(words, folder, of)
        self.engine.put_project({'id': old, 'archived': True})
        window, _tab = self.opens()
        page = self.page(window)
        work, everywhere = (self.work, ['Of the work.']), ('Everywhere', ['Of all.'])
        archived = ('Project: Old (archived)', ['Of the old.'])
        self.shows(page, work, (f'Project: {MARKUP}', ['Of it too.', 'Of it.']), archived, everywhere)
        self.plain(page, f'Project: {MARKUP}')
        # A note for everywhere is moved into a project, one that is not archived; and one of a project out of it.
        dialog = self.edited(page, self.parts(page, 'Of all.')['edit'])
        self.assertEqual(sorted(self.places(dialog)), sorted(['Everywhere', self.work, self.further, f'Project: {MARKUP}', 'Project: Bare']))
        dialog.place.set_selected(dialog.places.index(OfProject(project)))
        self.saved(dialog)
        self.shows(page, work, (f'Project: {MARKUP}', ['Of it too.', 'Of it.', 'Of all.']), archived)
        dialog = self.edited(page, self.parts(page, 'Of it.')['edit'])
        dialog.place.set_selected(0)
        self.saved(dialog)
        self.assertEqual({words: self.everything()[words] for words in ('Of all.', 'Of it.')},
                         {'Of all.': (None, project), 'Of it.': (None, None)})
        self.engine.put_project({'id': project, 'name': 'Everywhere'})  # a name that reads as another group's
        self.shows(page, work, ('Project: Everywhere', ['Of it too.', 'Of all.']), archived, ('Everywhere', ['Of it.']))
        self.assertEqual(self.forgets_all(page, project, 'cancel'), 'Forget all 2 notes for the project Everywhere?')
        self.assertEqual(len(self.everything()), 5)
        self.forgets_all(page, project)
        self.shows(page, work, archived, ('Everywhere', ['Of it.']))
        self.engine.delete_project({'id': old})
        self.shows(page, work, ('Everywhere', ['Of it.']))

    def test_a_note_moved_meanwhile_is_shown_where_it_is_and_a_second_save_leaves_it_there(self):
        project = self.put(MARKUP)
        window, _tab = self.opens()
        page = self.page(window)
        titles = {None: 'Everywhere', 'project': f'Project: {MARKUP}'}
        for number, (was, now, archived) in enumerate((
                ((None, None), (None, project), False), ((None, project), (None, None), False),
                ((self.work, None), (None, project), False), ((None, None), (None, project), True))):
            with self.subTest(was=was, now=now, archived=archived):
                old, theirs, mine = f'Old {number}.', f'Theirs {number}.', f'Mine {number}.'
                note = self.note(old, *was)
                pump_until(lambda: any(old in words for _title, words in self.drawn(page)), timeout=WAIT)
                dialog = self.edited(page, self.parts(page, old)['edit'])
                dialog.field.get_buffer().set_text(mine)
                self.engine.change_note({'id': str(note), 'before': old, 'words': theirs, **(
                    {'folder': None} if now[1] is None else {'projectId': now[1]})})
                if archived:
                    self.engine.put_project({'id': project, 'archived': True})
                dialog.save.emit('clicked')
                pump_until(lambda: dialog.error.get_visible() and not dialog.busy, timeout=WAIT)
                title = titles['project' if now[1] else None] + (' (archived)' if archived else '')
                self.assertEqual(dialog.error.get_text(), 'This note was changed meanwhile, and nothing was saved. It now reads: '
                                                          f'{theirs}\nIt now belongs to {title}.')
                self.assertFalse(dialog.error.get_use_markup())
                self.assertEqual(self.places(dialog)[dialog.place.get_selected()], title)
                self.assertEqual(self.everything()[theirs], now)
                self.saved(dialog)
                self.assertEqual(self.everything()[mine], now)

    def test_a_place_chosen_after_the_refusal_is_the_one_saved(self):
        project = self.put('Heron')
        note = self.note('Old.')
        window, _tab = self.opens()
        page = self.page(window)
        self.shows(page, ('Everywhere', ['Old.']))
        dialog = self.edited(page, self.parts(page, 'Old.')['edit'])
        dialog.field.get_buffer().set_text('Mine.')
        self.engine.change_note({'id': str(note), 'before': 'Old.', 'words': 'Theirs.', 'projectId': project})
        dialog.save.emit('clicked')
        pump_until(lambda: dialog.error.get_visible() and not dialog.busy, timeout=WAIT)
        self.assertEqual(dialog.belongs(), OfProject(project))
        dialog.place.set_selected(0)
        self.saved(dialog)
        self.assertEqual(self.everything(), {'Mine.': (None, None)})

    # What is asked.

    def test_a_move_says_what_its_next_runs_are_sent(self):
        project = self.put('Heron')
        self.note('Of it.', project=project)
        window, _tab = self.opens()
        tab = self.panel(window)
        self.write(tab, 'Words')
        self.press(tab.project.button, _('Move to Project…'))
        self.choose(window, project)
        self.assertEqual(self.answer(window, 'move'), ('Move to Heron?', [KEEPS, SENT.format('Heron')]))
        self.shows(tab.folder_notes, ('Project: Heron', ['Of it.']), ('Everywhere', []))
        self.press(tab.project.button, _('Remove from Project'))
        self.assertEqual(self.answer(window, 'move'), ('Remove from Heron?', [KEEPS, NOT_SENT.format('Heron')]))
        self.says(tab, '')
        # With memory off in the tab nothing changes for its next runs, and nothing is asked.
        tab.memory_switch.set_active(False)
        self.press(tab.project.button, _('Move to Project…'))
        self.choose(window, project)
        self.toast(window, 'Moved to Heron')
        self.says(tab, 'Heron')
        # A session whose last run had none, its switch on again since: the tab's switch counts, unless the setting has it off.
        self.chat.side_effect = script(answer('Done.'))
        session = self.begins(tab)
        tab.memory_switch.set_active(True)
        self.press(tab.project.button, _('Remove from Project'))
        self.assertEqual(self.answer(window, 'move'), ('Remove from Heron?', [KEEPS, NOT_SENT.format('Heron')]))
        self.in_project(session, None)
        self.says(tab, '')
        self.engine.set_setting({'key': MEMORY, 'value': False})
        self.press(tab.project.button, _('Move to Project…'))
        self.choose(window, project)
        self.in_project(session, project)

    def test_delete_pressed_on_the_page_says_how_many_and_they_go(self):
        project = self.put('Heron')
        self.note('Of it.', project=project)
        self.note('Of it too.', project=project)
        self.note('Of all.')
        window, _tab = self.opens()
        window.open_project(project)
        view = window.projects_view
        pump_until(lambda: view.page.project_id == project and view.page.new_button.get_mapped(), timeout=WAIT)
        view.page.actions['delete'].activate(None)

        def question():
            return next((each for each in view.dialogs if isinstance(each, Adw.AlertDialog) and each.get_mapped()), None)
        pump_until(lambda: question() is not None, timeout=WAIT)
        asked = question()
        self.assertEqual(asked.get_heading(), 'Delete Project?')
        self.assertIn('Its 2 notes are deleted with it.', asked.get_body().split('\n'))
        self.assertEqual(len(self.everything()), 3)
        asked.set_close_response('delete')
        asked.force_close()
        pump_until(lambda: self.engine.get_project({'id': project}) is None, timeout=WAIT)
        self.assertEqual(self.everything(), {'Of all.': (None, None)})

    def test_the_deletion_says_how_many_notes_go(self):
        project = self.put('Heron')
        self.note('Of it.', project=project)
        said = delete_words(self.engine.get_project({'id': project}))
        self.assertEqual(said.split('\n')[1:], ['Its 1 note is deleted with it.'])
        self.note('Of it too.', project=project)
        self.assertIn('Its 2 notes are deleted with it.', delete_words(self.engine.get_project({'id': project})))
        self.assertNotIn('note', delete_words(self.engine.get_project({'id': self.put('Bare')})))


if __name__ == '__main__':
    unittest.main()
