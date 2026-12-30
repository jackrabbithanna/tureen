"""The notes agents keep, in the window (step 17, WP-375): the Memory page of Preferences, on which the person reads, writes,
corrects, moves and forgets them; what a run's head says it read and shows, in the agent's tab and in the Activity window;
and Forget beside the step that saved one. The calls themselves are `test_memory_calls`'. The host's chat is scripted, every
folder is the test's own. Needs a display."""
import os
import shutil
import unittest
from unittest.mock import patch

from gi.repository import Gdk, Gtk, Pango

import test_activity_window
from src.engine import records as rec
from src.notes_store import AGENT, CHARACTERS, EVERYWHERE, PERSON, in_folder
from src.settings_registry import MEMORY
from src.widgets import note_rows, timeline as tl
from src.widgets.memory_page import MemoryNotes
from src.widgets.note_rows import NoteDialog
from test_agent_view import AgentCase, made
from test_chat_view import WAIT, answer, calls
from test_memory import place
from test_preferences import PageCase
from test_skills_page import SkillsCase
from test_ui import pump_until, shown_row

RECORD = 'Sessions that already read it keep it in their record.'


def response(dialog, choice):
    dialog.emit('response', choice)
    dialog.force_close()


class PageTests(PageCase):
    def make_views(self):
        self.folders = {}
        self.storage.db.folders.environ = {'HOME': os.path.join(self.temp.name, 'person')}
        for name in ('beside', 'work'):
            path = os.path.realpath(os.path.join(self.temp.name, '..', f'{os.path.basename(self.temp.name)}-{name}'))
            os.mkdir(path)
            self.addCleanup(os.rmdir, path)
            self.folders[name] = self.storage.db.folders.add(path, home_confirmed=True)
        self.work, self.beside = self.folders['work']['path'], self.folders['beside']['path']
        self.notes = self.storage.db.notes
        self.asked: list = []
        self.stack = self.enterContext(patch.object(note_rows.Adw.AlertDialog, 'present',
                                                    lambda dialog, parent=None: self.asked.append(dialog)))
        super().make_views()

    @property
    def page(self) -> MemoryNotes:
        return next(row for row in self.dialog.column_rows if isinstance(row, MemoryNotes))

    def drawn(self) -> list:
        """Each group: its heading, and its notes' words."""
        return [(group['title'], [parts['words'].get_text() for parts in group['rows'].values()])
                for group in self.page.groups.values()]

    def shows(self, *groups):
        pump_until(lambda: self.page.loaded and self.drawn() == list(groups), timeout=WAIT)

    def parts(self, words) -> dict:
        return next(parts for group in self.page.groups.values() for parts in group['rows'].values()
                    if parts['words'].get_text() == words)

    def edited(self, press) -> NoteDialog:
        self.page.dialog = None
        press()
        pump_until(lambda: isinstance(self.page.dialog, NoteDialog) and self.page.dialog.get_mapped(), timeout=WAIT)
        return self.page.dialog

    @staticmethod
    def places(dialog) -> list:
        model = dialog.place.get_model()
        return [model.get_string(index) for index in range(model.get_n_items())]

    def saved(self, dialog):
        """Save pressed, and the dialog gone."""
        self.assertTrue(dialog.save.get_sensitive())
        dialog.save.emit('clicked')
        pump_until(lambda: not dialog.get_mapped(), timeout=WAIT)

    def test_the_page_has_the_switch_that_says_where_notes_go_and_with_no_note_says_so(self):
        row = self.row(MEMORY).row
        self.assertEqual((row.get_title(), row.get_active()), ('Memory', True))
        self.assertEqual(row.get_subtitle(), 'Agents are sent the notes kept from earlier sessions and may save new ones, which '
                         'asks you each time. Notes go to whichever model an agent runs on, a hosted company’s among them.')
        self.dialog.set_visible_page_name('memory')
        self.assertTrue(self.page.row.is_ancestor(self.dialog.get_visible_page()))
        self.assertTrue(row.is_ancestor(self.dialog.get_visible_page()))
        self.shows()
        self.assertEqual((self.page.empty.get_visible(), self.page.empty.get_text(), self.page.forget_all.get_visible()),
                         (True, 'No notes yet. An agent asks before it saves one.', False))
        row.set_active(False)
        pump_until(lambda: self.stored(MEMORY) == {'': False}, timeout=WAIT)

    def test_a_note_added_corrected_moved_and_forgotten(self):
        self.shows()
        dialog = self.edited(lambda: self.page.add.emit('clicked'))
        self.assertEqual((dialog.get_title(), self.places(dialog), dialog.save.get_sensitive()),
                         ('Add Note', ['Everywhere', *sorted((self.work, self.beside))], False))
        dialog.field.get_buffer().set_text(' <b>Sizes</b>\nin cm. ')
        self.assertEqual(dialog.count.get_text(), '19 of 500 characters used')
        self.saved(dialog)
        self.shows(('Everywhere', ['<b>Sizes</b> in cm.']))
        parts = self.parts('<b>Sizes</b> in cm.')
        self.assertTrue(parts['origin'].get_text().startswith('By you · '))
        self.assertFalse({'open', 'deleted'} & set(parts))  # the person's is of no session
        dialog = self.edited(lambda: parts['edit'].emit('clicked'))
        self.assertEqual((dialog.get_title(), dialog.words(), dialog.belongs(), dialog.save.get_sensitive()),
                         ('Edit Note', '<b>Sizes</b> in cm.', None, False))
        dialog.field.get_buffer().set_text('Sizes in mm.')
        dialog.place.set_selected(dialog.places.index(self.work))
        self.saved(dialog)
        self.shows((self.work, ['Sizes in mm.']))
        self.parts('Sizes in mm.')['forget'].emit('clicked')
        asked = self.asked.pop()
        self.assertEqual((asked.get_heading(), asked.get_body(), asked.get_default_response()),
                         ('Forget this note?', f'Sizes in mm.\n\n{RECORD}', 'cancel'))
        response(asked, 'cancel')
        self.settle()
        self.assertEqual(len(self.notes.every()), 1)
        self.parts('Sizes in mm.')['forget'].emit('clicked')
        response(self.asked.pop(), 'forget')
        self.shows()
        self.assertEqual(self.notes.every(), [])

    def test_a_long_path_is_cut_at_its_front_and_its_folder_is_the_one_saved(self):
        def under(widget, kind):
            child = widget.get_first_child()
            while child is not None:
                if isinstance(child, kind):
                    yield child
                yield from under(child, kind)
                child = child.get_next_sibling()

        def closed(dialog):
            """The label of the folder chosen, in the row itself."""
            popover = next(under(dialog.place, Gtk.Popover))
            return next((label for label in under(dialog.place, Gtk.Label) if not label.is_ancestor(popover)
                         and label.get_text() == dialog.place.get_selected_item().get_string()), None)

        def opened(dialog):
            """The open list: each row's label, and whether it has the tick."""
            popover = next(under(dialog.place, Gtk.Popover))
            return [(label, label.get_next_sibling().get_opacity() == 1) for label in under(popover, Gtk.Label)
                    if label.get_mapped() and isinstance(label.get_next_sibling(), Gtk.Image)]

        def cut(label):
            return label.get_ellipsize() == Pango.EllipsizeMode.START and label.get_layout().is_ellipsized()
        top = os.path.realpath(f'{self.temp.name}-long')
        self.addCleanup(shutil.rmtree, top)
        long = os.path.join(top, *(['a-folder-with-a-long-name'] * 6), 'last')
        os.makedirs(long)
        self.storage.db.folders.add(long, home_confirmed=True)
        self.shows()
        dialog = self.edited(lambda: self.page.add.emit('clicked'))
        self.assertEqual((dialog.get_content_width(), closed(dialog).get_text(), cut(closed(dialog))),
                         (600, 'Everywhere', False))
        dialog.place.activate()
        pump_until(lambda: len(opened(dialog)) == 4, timeout=WAIT)
        places = self.places(dialog)
        self.assertEqual(places, ['Everywhere', *sorted((self.work, self.beside, long))])
        self.assertEqual([(label.get_text(), tick) for label, tick in opened(dialog)],
                         [(place, place == 'Everywhere') for place in places])
        pump_until(lambda: cut(opened(dialog)[places.index(long)][0]), timeout=WAIT)
        self.assertFalse(cut(opened(dialog)[0][0]))
        dialog.place.set_selected(places.index(long))
        pump_until(lambda: [tick for _label, tick in opened(dialog)] == [place == long for place in places], timeout=WAIT)
        pump_until(lambda: closed(dialog) is not None and cut(closed(dialog)), timeout=WAIT)
        next(under(dialog.place, Gtk.Popover)).popdown()
        dialog.field.get_buffer().set_text('Of the long one.')
        self.saved(dialog)
        self.shows((long, ['Of the long one.']))
        self.assertEqual([note['folder'] for note in self.notes.every()], [long])
        dialog = self.edited(lambda: self.parts('Of the long one.')['edit'].emit('clicked'))
        pump_until(lambda: closed(dialog) is not None and cut(closed(dialog)), timeout=WAIT)
        self.assertEqual((dialog.get_content_width(), dialog.belongs(), closed(dialog).get_text()), (600, long, long))
        dialog.place.set_selected(places.index(self.work))
        self.saved(dialog)
        self.shows((self.work, ['Of the long one.']))
        self.assertEqual([note['folder'] for note in self.notes.every()], [self.work])

    def test_words_that_may_not_be_are_not_saved_and_stay_as_typed(self):
        self.shows()
        dialog = self.edited(lambda: self.page.add.emit('clicked'))
        dialog.field.get_buffer().set_text('x' * (CHARACTERS + 1))
        self.assertEqual((dialog.save.get_sensitive(), dialog.count.get_text(), dialog.count.has_css_class('error')),
                         (False, '501 of 500 characters used', True))
        dialog.field.get_buffer().set_text('a\u202eb')
        dialog.save.emit('clicked')
        pump_until(lambda: dialog.error.get_visible(), timeout=WAIT)
        self.assertEqual((dialog.error.get_text(), dialog.words()),
                         ('The note holds a hidden character, U+202E. Remove it.', 'a\u202eb'))
        self.assertEqual(self.notes.every(), [])
        self.assertEqual(note_rows.CHARACTERS, CHARACTERS)
        dialog.force_close()

    def test_a_note_changed_meanwhile_is_not_overwritten_and_one_forgotten_is_said(self):
        note = self.notes.add('One.', EVERYWHERE, PERSON)['id']
        self.shows(('Everywhere', ['One.']))
        dialog = self.edited(lambda: self.parts('One.')['edit'].emit('clicked'))
        dialog.field.get_buffer().set_text('Mine.')
        self.notes.change(note, EVERYWHERE, 'One.', 'An agent’s.', AGENT)
        self.shows(('Everywhere', ['An agent’s.']))  # and the page is right with nothing pressed
        dialog.save.emit('clicked')
        pump_until(lambda: dialog.error.get_visible(), timeout=WAIT)
        self.assertEqual(dialog.error.get_text(),
                         'This note was changed meanwhile, and nothing was saved. It now reads: An agent’s.')
        self.assertEqual((dialog.words(), self.notes.get(note)['words']), ('Mine.', 'An agent’s.'))
        pump_until(lambda: dialog.save.get_sensitive(), timeout=WAIT)
        self.saved(dialog)  # once it was seen as it is
        self.shows(('Everywhere', ['Mine.']))
        dialog = self.edited(lambda: self.parts('Mine.')['edit'].emit('clicked'))
        dialog.field.get_buffer().set_text('Late.')
        self.notes.forget(note, 'Mine.')
        dialog.save.emit('clicked')
        pump_until(lambda: dialog.error.get_text() == 'This note was forgotten meanwhile.', timeout=WAIT)
        self.assertFalse(dialog.save.get_sensitive())
        dialog.force_close()
        self.assertEqual(self.notes.every(), [])

    def test_forget_all_asks_with_the_count_and_leaves_what_came_since(self):
        for words, folder in (('Here.', self.work), ('Here too.', self.work), ('Beside.', self.beside), ('For all.', None)):
            self.notes.add(words, place(folder), PERSON)
        everywhere = ('Everywhere', ['For all.'])
        self.shows((self.beside, ['Beside.']), (self.work, ['Here too.', 'Here.']), everywhere)
        self.page.groups[self.work]['forget_all'].emit('clicked')
        asked = self.asked.pop()
        self.assertEqual((asked.get_heading(), asked.get_body()), (
            f'Forget all 2 notes for {self.work}?', 'Sessions that already read them keep them in their record.'))
        self.notes.add('Since.', in_folder(self.work), AGENT)
        self.shows((self.beside, ['Beside.']), (self.work, ['Since.', 'Here too.', 'Here.']), everywhere)
        response(asked, 'forget')
        self.shows((self.beside, ['Beside.']), (self.work, ['Since.']), everywhere)
        self.page.groups[None]['forget_all'].emit('clicked')
        asked = self.asked.pop()
        self.assertEqual((asked.get_heading(), asked.get_body()), ('Forget the 1 note for every folder?', RECORD))
        response(asked, 'cancel')
        self.page.forget_all.emit('clicked')
        asked = self.asked.pop()
        self.assertEqual(asked.get_heading(), 'Forget all 3 notes there are?')
        response(asked, 'forget')
        self.shows()
        self.assertEqual(self.notes.every(), [])

    def test_the_search_narrows_and_says_when_nothing_holds_the_words(self):
        for words, folder in (('Tests run with make.', self.work), ('Make tea first.', None), ('Run nothing.', None)):
            self.notes.add(words, place(folder), PERSON)
        self.shows((self.work, ['Tests run with make.']), ('Everywhere', ['Run nothing.', 'Make tea first.']))
        self.page.search.set_text('MAKE')
        self.shows((self.work, ['Tests run with make.']), ('Everywhere', ['Make tea first.']))
        self.page.search.set_text('make run')
        self.shows((self.work, ['Tests run with make.']))
        self.page.search.set_text('nothing such')
        self.shows()
        self.assertEqual((self.page.empty.get_visible(), self.page.empty.get_text()),
                         (True, 'No note holds every word of your search.'))
        # What Forget All is of, whatever the search leaves out: it asks with the whole count.
        self.page.forget_all.emit('clicked')
        self.assertEqual(self.asked.pop().get_heading(), 'Forget all 3 notes there are?')

    def test_a_folder_no_longer_granted_says_so_and_its_note_can_be_moved(self):
        self.notes.add('Of beside.', in_folder(self.beside), PERSON)
        self.shows((self.beside, ['Of beside.']))
        self.assertTrue(self.page.groups[self.beside]['granted'])
        self.context.engine.remove_folder({'id': str(self.folders['beside']['id'])})
        pump_until(lambda: not self.page.groups[self.beside]['granted'], timeout=WAIT)

        def texts(widget):
            child = widget.get_first_child()
            while child is not None:
                if isinstance(child, Gtk.Label):
                    yield child.get_text()
                yield from texts(child)
                child = child.get_next_sibling()
        self.assertIn('This folder is no longer granted. Its notes are kept and are sent to no agent.', list(texts(self.page.row)))
        self.assertTrue(self.page.groups[self.beside]['forget_all'].get_visible())
        dialog = self.edited(lambda: self.parts('Of beside.')['edit'].emit('clicked'))
        self.assertEqual((self.places(dialog), dialog.belongs()), (['Everywhere', self.work, self.beside], self.beside))
        dialog.place.set_selected(0)
        self.saved(dialog)
        self.shows(('Everywhere', ['Of beside.']))

    def test_the_page_closed_is_told_nothing_more(self):
        self.shows()
        page, before = self.page, len(self.context.directory._listeners['notes'])
        self.dialog.force_close()
        pump_until(lambda: page.closed, timeout=WAIT)
        self.assertEqual(len(self.context.directory._listeners['notes']), before - 1)


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class RunTests(SkillsCase):
    """A run of an agent's tab that is sent notes and saves one."""

    def setUp(self):
        super().setUp()
        self.asked: list = []
        self.enterContext(patch.object(note_rows.Adw.AlertDialog, 'present',
                                       lambda dialog, parent=None: self.asked.append(dialog)))

    @property
    def notes(self):
        return self.storage.db.notes

    def head(self, timeline):
        """The run's row that says it was sent notes, by its id."""
        def found():
            return next((row for row in timeline.store if row.kind == tl.NOTE and row.fields.get('name', '').endswith(':notes')),
                        None)
        pump_until(lambda: found() is not None, timeout=WAIT)
        return found().id

    def pressed(self, rows):
        """The notes shown by pressing the head."""
        timeline, row = rows.timeline, self.head(rows.timeline)
        pump_until(lambda: shown_row(timeline, row) is not None and shown_row(timeline, row).notes.get_visible(), timeout=WAIT)
        widget = shown_row(timeline, row)
        said = widget.notes.get_label(), widget.title.get_visible(), widget.content.get_visible()
        self.assertEqual(said[1:], (False, False))
        rows.notes_dialog = None
        widget.notes.emit('clicked')
        pump_until(lambda: rows.notes_dialog is not None and rows.notes_dialog.get_mapped(), timeout=WAIT)
        return said[0], rows.notes_dialog

    def test_the_head_counts_the_notes_and_shows_them_as_the_run_read_them(self):
        self.notes.add('Sizes in cm.', EVERYWHERE, PERSON)
        gone = self.notes.add('<i>Gone</i> soon.', EVERYWHERE, PERSON)['id']
        window, _first = self.window()
        tab = self.tab(window)
        self.no_files(tab)
        self.ran(tab, 'Begin.')
        self.notes.forget(gone, '<i>Gone</i> soon.')
        said, dialog = self.pressed(tab.rows)
        self.assertEqual((said, dialog.get_title()), ('Read 2 notes', 'Read 2 notes'))
        shown = [label.get_text() for label in dialog.text]
        self.assertEqual(shown[0], 'As this run read them. A note forgotten since is still in this session’s record.')
        self.assertEqual([shown[1], shown[2], shown[4]], ['For every folder', '<i>Gone</i> soon.', 'Sizes in cm.'])
        self.assertFalse(any(label.get_use_markup() for label in dialog.text))
        dialog.open.emit('clicked')  # the click opens the page and closes the dialog
        pump_until(lambda: window.preferences is not None and window.preferences.get_visible_page_name() == 'memory', timeout=WAIT)
        pump_until(lambda: not dialog.get_mapped(), timeout=WAIT)
        page = next(row for row in window.preferences.column_rows if isinstance(row, MemoryNotes))
        pump_until(lambda: page.loaded and [list(group['rows']) for group in page.groups.values()] != [], timeout=WAIT)
        # A note corrected there is what the session's next run is sent.
        note, = self.notes.every()
        self.runtime.engine.change_note({'id': str(note['id']), 'before': 'Sizes in cm.', 'words': 'Sizes in mm.'})
        pump_until(lambda: any(parts['words'].get_text() == 'Sizes in mm.' for group in page.groups.values()
                               for parts in group['rows'].values()), timeout=WAIT)
        window.preferences.force_close()
        pump_until(lambda: window.preferences is None, timeout=WAIT)
        self.assertIn('Sizes in mm.', self.ran(tab, 'Go on.'))

    def saving(self, words='Sizes in cm.'):
        """A tab whose run saved a note, allowed by the person; the tab and its step's row id."""
        window, _first = self.window()
        tab = self.tab(window)
        self.no_files(tab)
        self.begin(tab, 'Note it.', calls(made('remember', note=words)), answer('Noted.'))
        self.press(self.question(tab).large, 'Allow Once')
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        pump_until(lambda: any(row.kind == tl.TOOL and row.fields.get('name') == 'remember' for row in tab.timeline.store),
                   timeout=WAIT)
        return tab, next(row.id for row in tab.timeline.store if row.kind == tl.TOOL and row.fields.get('name') == 'remember')

    def step(self, tab, row, wanted):
        """The step once `wanted(widget)` holds."""
        def widget():
            return shown_row(tab.timeline, row)
        pump_until(lambda: widget() is not None and wanted(widget()), timeout=WAIT)
        return widget()

    def test_a_step_that_saved_a_note_forgets_it_and_says_so(self):
        tab, row = self.saving()
        self.assertEqual([note['words'] for note in self.notes.every()], ['Sizes in cm.'])
        widget = self.step(tab, row, lambda step: step.forget_button.get_visible())
        widget.forget_button.emit('clicked')
        asked = self.asked.pop()
        self.assertEqual((asked.get_heading(), asked.get_body()), ('Forget this note?', f'Sizes in cm.\n\n{RECORD}'))
        response(asked, 'cancel')
        self.assertEqual(len(self.notes.every()), 1)
        widget = self.step(tab, row, lambda step: step.forget_button.get_visible())
        widget.forget_button.emit('clicked')
        response(self.asked.pop(), 'forget')
        self.step(tab, row, lambda step: step.state.get_text() == 'Forgotten' and not step.forget_button.get_visible())
        self.assertEqual(self.notes.every(), [])

    def test_a_note_changed_since_is_said_and_not_forgotten(self):
        tab, row = self.saving()
        self.step(tab, row, lambda step: step.forget_button.get_visible())
        note, = self.notes.every()
        self.step(tab, row, lambda step: step.forget_button.get_visible()).forget_button.emit('clicked')
        self.notes.change(note['id'], EVERYWHERE, 'Sizes in cm.', 'Sizes in mm.', PERSON)
        response(self.asked.pop(), 'forget')  # asked with the words it had
        self.step(tab, row, lambda step: step.state.get_text() == 'Changed since' and not step.forget_button.get_visible())
        self.assertEqual([each['words'] for each in self.notes.every()], ['Sizes in mm.'])
        # Reading as it was saved again, it is offered again.
        self.notes.change(note['id'], EVERYWHERE, 'Sizes in mm.', 'Sizes in cm.', PERSON)
        self.step(tab, row, lambda step: step.forget_button.get_visible())

    def test_open_session_opens_the_session_the_note_was_saved_in(self):
        tab, _row = self.saving()
        session = tab.strategy.chat_id
        dialog = tab.get_root().show_memory()
        page = next(row for row in dialog.column_rows if isinstance(row, MemoryNotes))
        pump_until(lambda: page.loaded and page.groups, timeout=WAIT)
        parts, = page.groups[None]['rows'].values()
        self.assertTrue(parts['origin'].get_text().startswith('By an agent · '))
        opened = []

        class App:
            def activate_action(self, name, value):
                opened.append((name, value.unpack()))
        with patch.object(note_rows.Gio.Application, 'get_default', lambda: App()):
            parts['open'].emit('clicked')
        self.assertEqual(opened, [('open-session', session)])  # the action `test_app_actions` opens a session by
        pump_until(lambda: page.closed, timeout=WAIT)
        self.close_agent(tab)
        self.runtime.engine.delete_session({'contextId': session})
        window = self.window()[0]
        dialog = window.show_memory()
        page = next(row for row in dialog.column_rows if isinstance(row, MemoryNotes))
        pump_until(lambda: page.loaded and page.groups, timeout=WAIT)
        parts, = page.groups[None]['rows'].values()
        self.assertEqual((parts['deleted'].get_text(), 'open' in parts), ('Its session was deleted', False))
        dialog.force_close()


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class InTheActivityTests(AgentCase):
    """A command's run, on the Activity window's page; the helpers are `test_activity_window`'s."""
    theirs = test_activity_window.ActivityTests  # never a name of the module's: its tests would run here too
    close_activity, command, agent_session = theirs.close_activity, theirs.command, theirs.agent_session
    activity, listed, row, page = theirs.activity, theirs.listed, theirs.row, theirs.page
    head = RunTests.head

    def setUp(self):
        super().setUp()
        self.host = self.storage.get_all_hosts()[0]
        self.opened_windows: list = []
        self.addCleanup(self.close_activity)

    def test_the_activity_window_shows_them_and_opens_the_page(self):
        self.storage.db.notes.add('Sizes in cm.', EVERYWHERE, PERSON)
        session = self.agent_session()
        window, _tab = self.window()
        activity = self.activity(window)
        page = self.page(activity, session)
        said, dialog = RunTests.pressed(self, page.rows)
        self.assertEqual(said, 'Read 1 note')
        self.assertIn('Sizes in cm.', [label.get_text() for label in dialog.text])
        dialog.open.emit('clicked')
        pump_until(lambda: window.preferences is not None and window.preferences.get_visible_page_name() == 'memory', timeout=WAIT)
        pump_until(lambda: not dialog.get_mapped(), timeout=WAIT)
        window.preferences.force_close()


if __name__ == '__main__':
    unittest.main()
