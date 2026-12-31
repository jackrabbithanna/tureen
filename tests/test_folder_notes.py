"""The Memory panel of an agent tab's side pane (step 22, WP-427): the switch Memory, and under it the notes of the folders chosen
under the task (step 18, WP-382; `widgets.folder_notes`), in their groups, read, corrected and forgotten as on Preferences' Memory page, whose rows it has (`test_memory_page`);
with memory off, while a run is under way, and when it is read again; and what the next run is then sent. What a run reads of
its further folders is `test_memory_folders`'. The host's chat is scripted, every folder is the test's own. Needs a
display."""
import os
import unittest
from unittest.mock import patch

from gi.repository import Gdk, Gtk

from src.engine import records as rec
from src.notes_store import AGENT, PERSON
from src.settings_registry import MEMORY
from src.widgets import note_rows, notes_read, timeline as tl
from src.widgets.folder_notes import FIRST
from src.widgets.memory_page import MemoryNotes
from src.widgets.note_rows import NoteDialog
from src.window_state import PANE_LEAST
from test_agent_view import made
from test_chat_view import WAIT, answer, calls
from test_memory import place
from test_skills_page import SkillsCase
from test_ui import pump_until

NONE = 'No notes yet. An agent asks before it saves one.'
LATER = 'A run is under way, with the notes it began with. A change here reaches the next run.'
OFF_AGENT = ('Memory is off for this agent: these notes are not sent to it. Turn it on with the switch Memory '
             'above.')
OFF_EVERY = ('Memory is off for every agent: these notes are sent to none. Turn it on with the switch at the top of the Memory '
             'page of Preferences.')


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class SectionCase(SkillsCase):
    def setUp(self):
        super().setUp()
        self.asked: list = []
        self.enterContext(patch.object(note_rows.Adw.AlertDialog, 'present',
                                       lambda dialog, parent=None: self.asked.append(dialog)))

    def tab(self, window=None):
        """A new tab, the pane open at its notes."""
        tab = super().tab(window)
        self.show_panel(tab, 'memory')
        return tab

    @property
    def notes(self):
        return self.storage.db.notes

    def grant(self, *paths):
        for path in paths:
            os.makedirs(path, exist_ok=True)
            self.runtime.engine.add_folder({'path': path, 'trust': 'ask'})

    def note(self, words, folder=None, author=PERSON, at=None, project=None):
        return str(self.notes.add(words, place(folder, project), author, at=at)['id'])

    def noted(self):
        """The two folders granted and each with a note, and one for everywhere."""
        self.grant(self.work, self.other)
        self.note('Of the work.', self.work)
        self.note('Of the other.', self.other)
        self.note('For all.')

    def choose(self, tab, working, *further):
        picker = tab.folders
        pump_until(lambda: picker.loaded and working in picker._choices, timeout=WAIT)
        picker.working_choice.set_selected(picker._choices.index(working))
        for path in further:
            picker.add_further(path)
        pump_until(lambda: tab._folder == working and tab._allowed == list(further), timeout=WAIT)

    @staticmethod
    def drawn(tab):
        """Each group: its heading, whether it is open, and its notes' words."""
        return [(group['title'], group['heading'].get_expanded(),
                 [parts['words'].get_text() for parts in group['rows'].values()]) for group in tab.folder_notes.groups.values()]

    def shows(self, tab, *groups):
        pump_until(lambda: self.drawn(tab) == list(groups), timeout=WAIT)

    def parts(self, tab, words):
        return next(parts for group in tab.folder_notes.groups.values() for parts in group['rows'].values()
                    if parts['words'].get_text() == words)

    def edited(self, tab, button) -> NoteDialog:
        section = tab.folder_notes
        section.dialog = None
        button.emit('clicked')
        pump_until(lambda: isinstance(section.dialog, NoteDialog) and section.dialog.get_mapped(), timeout=WAIT)
        return section.dialog

    def saved(self, dialog, words):
        dialog.field.get_buffer().set_text(words)
        self.assertTrue(dialog.save.get_sensitive())
        dialog.save.emit('clicked')
        pump_until(lambda: not dialog.get_mapped(), timeout=WAIT)

    @staticmethod
    def answer(dialog, choice):
        dialog.emit('response', choice)
        dialog.force_close()

    def counted(self, tab) -> list:
        """The section's reads from now on, one entry each."""
        section, reads = tab.folder_notes, []
        real = section._read

        def read():
            reads.append(1)
            return real()
        section._read = read
        return reads


class GroupTests(SectionCase):
    def test_the_groups_follow_the_folders_chosen_and_everywhere_is_last_and_closed(self):
        inside, deep, beside = (os.path.join(self.work, name) for name in ('inside', 'deep', 'beside'))
        self.noted()
        self.grant(deep)
        os.makedirs(inside)
        os.makedirs(beside)
        self.note('Of deep.', deep)
        tab = self.tab()
        everywhere = ('Everywhere', False, ['For all.'])
        self.shows(tab, everywhere)  # no folder chosen: a note of a folder is not here
        self.assertFalse(tab.folder_notes.groups[None]['body'].get_visible())
        self.choose(tab, self.work)
        work = (self.work, True, ['Of the work.'])
        self.shows(tab, work, everywhere)
        self.choose(tab, self.work, self.other, deep)
        self.shows(tab, work, (self.other, True, ['Of the other.']), (deep, True, ['Of deep.']), everywhere)
        # Two folders under one grant are one group, where the first of them stands; the working folder's own adds none.
        tab.folders.set_values(self.other, [beside, inside])
        tab.folders.emit('changed')
        self.shows(tab, (self.other, True, ['Of the other.']), work, everywhere)
        tab.folders.set_values(inside, [beside])
        tab.folders.emit('changed')
        self.shows(tab, work, everywhere)

    def test_a_group_opens_and_folds_and_stays_so_and_one_with_no_note_says_so(self):
        self.grant(self.work)
        tab = self.tab()
        self.choose(tab, self.work)
        self.shows(tab, (self.work, True, []), ('Everywhere', False, []))
        group = tab.folder_notes.groups[self.work]
        said = [child.get_text() for child in group['body'] if isinstance(child, Gtk.Label)]
        self.assertEqual((said, group['forget_all'].get_visible()), ([NONE], False))
        group['heading'].emit('activate')  # as a press or the space bar does
        tab.folder_notes.groups[None]['heading'].emit('activate')
        pump_until(lambda: not group['heading'].get_expanded() and not group['body'].get_visible()
                   and tab.folder_notes.groups[None]['body'].get_visible(), timeout=WAIT)
        self.note('For all.')
        self.shows(tab, (self.work, False, []), ('Everywhere', True, ['For all.']))

    def test_the_five_newest_then_show_all(self):
        self.grant(self.work)
        for number in range(FIRST + 2):
            self.note(f'Note {number}.', self.work, at=1000.0 + number)
        tab = self.tab()
        self.choose(tab, self.work)
        newest = [f'Note {number}.' for number in reversed(range(FIRST + 2))]
        self.shows(tab, (self.work, True, newest[:5]), ('Everywhere', False, []))
        group = tab.folder_notes.groups[self.work]
        counted = group['heading'].get_label_widget().get_last_child()
        self.assertEqual((counted.get_text(), group['show_all'].get_label()), ('7 notes', 'Show All'))
        group['show_all'].emit('clicked')
        self.shows(tab, (self.work, True, newest), ('Everywhere', False, []))
        self.assertNotIn('show_all', tab.folder_notes.groups[self.work])
        # The keyboard is at the first of those that were not shown.
        self.assertIs(tab.get_root().get_focus(), self.parts(tab, newest[5])['edit'])
        self.note('Newer.', self.work)
        self.shows(tab, (self.work, True, ['Newer.', *newest]), ('Everywhere', False, []))

    def test_a_chosen_folder_no_longer_granted_says_its_notes_are_sent_to_none(self):
        self.noted()
        tab = self.tab()
        self.choose(tab, self.work, self.other)
        self.shows(tab, (self.work, True, ['Of the work.']), (self.other, True, ['Of the other.']), ('Everywhere', False, ['For all.']))
        folder = next(each for each in self.runtime.engine.list_folders()['folders'] if each['path'] == self.other)
        self.runtime.engine.remove_folder({'id': folder['id']})
        pump_until(lambda: not tab.folder_notes.groups[self.other]['granted'], timeout=WAIT)
        said = [child.get_text() for child in tab.folder_notes.groups[self.other]['body'] if isinstance(child, Gtk.Label)]
        self.assertEqual(said, ['This folder is no longer granted. Its notes are kept and are sent to no agent.'])

    def test_a_recipe_s_tab_has_no_such_panel(self):
        recipe = self.runtime.engine.put_recipe({'document': {'format': 1, 'name': 'Sum', 'prompt': 'Sum it.'}})['recipe']
        window, _first = self.window()
        window._open_history_item(self.listed_recipe(window, recipe['id']))
        pump_until(lambda: any(getattr(tab, 'recipe', None) for tab in window.tabs()), timeout=WAIT)
        tab = next(tab for tab in window.tabs() if getattr(tab, 'recipe', None))
        self.agents.append(tab)
        self.assertIsNone(tab.folder_notes)
        self.assertEqual(list(tab.side.buttons), ['changes'])

    def test_the_panel_is_as_narrow_as_the_pane_may_be_and_the_keyboard_goes_in_the_order_drawn(self):
        long = os.path.join(self.work, 'a-folder-with-a-name-longer-than-the-narrow-width-' + 'x' * 100)
        self.grant(long)
        self.note('w' * 300, long, AGENT)
        for number in range(FIRST):
            self.note(f'Note {number}.', long)
        tab = self.tab()
        pump_until(lambda: tab.folders.loaded, timeout=WAIT)
        tab.folders.add_further(long)
        pump_until(lambda: long in tab.folder_notes.groups, timeout=WAIT)
        tab.folder_notes.tell(False, False)  # its lines shown too
        self.assertLessEqual(tab.side.pane.measure(Gtk.Orientation.HORIZONTAL, -1).minimum, PANE_LEAST)
        tab.side.pane_width = PANE_LEAST
        pump_until(lambda: tab.side.pane.get_width() == PANE_LEAST, timeout=WAIT)
        section, group = tab.folder_notes, tab.folder_notes.groups[long]
        # The path, on several lines, is whole over its notes, and how many there are under it.
        named = group['heading'].get_label_widget()
        pump_until(lambda: named.get_first_child().get_layout().get_line_count() > 1 and group['body'].get_height() > 0
                   and group['heading'].get_height() >= named.get_height() > 0, timeout=WAIT)
        self.assertFalse(named.get_first_child().get_layout().is_ellipsized())
        first = next(iter(group['rows'].values()))
        pump_until(lambda: group['show_all'].get_height() > 0 and section.add.get_height() > 0, timeout=WAIT)  # laid out
        section.add.grab_focus()
        reached = [section.add]
        while group['show_all'] not in reached and len(reached) < 40:
            tab.get_root().child_focus(Gtk.DirectionType.TAB_FORWARD)
            reached.append(tab.get_root().get_focus())
        wanted = [section.add, section.open_memory, group['heading'], group['forget_all'], first['words'], first['edit'],
                  first['forget'], group['show_all']]
        self.assertEqual([widget for widget in reached if widget in wanted], wanted)


class ChangeTests(SectionCase):
    def test_a_note_added_belongs_to_the_working_folder_s_grant_and_with_none_to_everywhere(self):
        inside = os.path.join(self.work, 'inside')
        self.grant(self.work, self.other)
        os.makedirs(inside)
        tab = self.tab()
        self.shows(tab, ('Everywhere', False, []))
        dialog = self.edited(tab, tab.folder_notes.add)
        self.assertIsNone(dialog.belongs())
        dialog.force_close()
        tab.folders.set_values(inside, [])
        tab.folders.emit('changed')
        self.shows(tab, (self.work, True, []), ('Everywhere', False, []))
        dialog = self.edited(tab, tab.folder_notes.add)
        self.assertEqual((dialog.belongs(), dialog.places), (self.work, [None, *sorted((self.work, self.other))]))
        self.saved(dialog, 'Use make.')
        self.shows(tab, (self.work, True, ['Use make.']), ('Everywhere', False, []))
        self.assertTrue(self.parts(tab, 'Use make.')['origin'].get_text().startswith('By you · '))

    def test_a_correction_is_what_preferences_shows_and_the_next_run_is_sent(self):
        self.noted()
        window, _first = self.window()
        tab = self.tab(window)
        self.choose(tab, self.other, self.work)
        self.no_files(tab)
        work, everywhere = (self.work, True, ['Of the work.']), ('Everywhere', False, ['For all.'])
        self.shows(tab, (self.other, True, ['Of the other.']), work, everywhere)
        self.saved(self.edited(tab, self.parts(tab, 'Of the work.')['edit']), 'Of the work, corrected.')
        self.shows(tab, (self.other, True, ['Of the other.']), (self.work, True, ['Of the work, corrected.']), everywhere)
        self.assertEqual(tab.folder_notes.open_memory.get_action_name(), notes_read.OPEN_MEMORY)
        window.activate_action(tab.folder_notes.open_memory.get_action_name(), None)
        pump_until(lambda: window.preferences is not None and window.preferences.get_visible_page_name() == 'memory', timeout=WAIT)
        page = next(row for row in window.preferences.column_rows if isinstance(row, MemoryNotes))
        pump_until(lambda: page.loaded and self.work in page.groups, timeout=WAIT)
        self.assertEqual([parts['words'].get_text() for parts in page.groups[self.work]['rows'].values()],
                         ['Of the work, corrected.'])
        window.preferences.force_close()
        pump_until(lambda: window.preferences is None, timeout=WAIT)
        sent = self.ran(tab, 'Begin.')
        self.assertIn(f'For the folder {self.work}:', sent)
        self.assertIn('Of the work, corrected.', sent)
        # The folder taken away, its notes are neither on the page nor in the session's next run.
        self.show_folders(tab)
        pump_until(lambda: self.work in tab.folders.removers and not tab.folders.read_only, timeout=WAIT)
        tab.folders.removers[self.work].emit('clicked')
        self.shows(tab, (self.other, True, ['Of the other.']), everywhere)
        self.assertNotIn('Of the work', self.ran(tab, 'Go on.'))
        # What the first was sent is shown at its head, the further folder's under its path.
        heads = [row for row in tab.timeline.store if row.kind == tl.NOTE and row.fields.get('name', '').endswith(':notes')]
        dialog = notes_read.NotesRead(heads[0].fields)
        shown = [label.get_text() for label in dialog.text]
        self.assertEqual([words for words in shown if words.startswith('For ') and words != 'For all.'], [
            f'For this folder: {self.other}', f'For the further folder: {self.work}', 'For every folder'])

    def test_a_note_changed_meanwhile_is_neither_overwritten_nor_forgotten(self):
        self.grant(self.work)
        note = int(self.note('One.', self.work))
        self.note('Two.', self.work)
        tab = self.tab()
        self.choose(tab, self.work)
        everywhere = ('Everywhere', False, [])
        self.shows(tab, (self.work, True, ['Two.', 'One.']), everywhere)
        dialog = self.edited(tab, self.parts(tab, 'One.')['edit'])
        self.parts(tab, 'One.')['forget'].emit('clicked')
        one = self.asked.pop()
        self.assertEqual(one.get_heading(), 'Forget this note?')
        tab.folder_notes.groups[self.work]['forget_all'].emit('clicked')
        every = self.asked.pop()
        self.assertEqual(every.get_heading(), f'Forget all 2 notes for {self.work}?')
        self.notes.change(note, place(self.work), 'One.', 'An agent’s.', AGENT)
        self.shows(tab, (self.work, True, ['An agent’s.', 'Two.']), everywhere)
        dialog.field.get_buffer().set_text('Mine.')
        dialog.save.emit('clicked')
        pump_until(lambda: dialog.error.get_visible(), timeout=WAIT)
        self.assertEqual(dialog.error.get_text(),
                         'This note was changed meanwhile, and nothing was saved. It now reads: An agent’s.')
        dialog.force_close()
        self.answer(one, 'forget')
        self.answer(every, 'forget')
        self.shows(tab, (self.work, True, ['An agent’s.']), everywhere)
        self.assertEqual([each['words'] for each in self.notes.every()], ['An agent’s.'])
        self.parts(tab, 'An agent’s.')['forget'].emit('clicked')
        self.answer(self.asked.pop(), 'forget')
        self.shows(tab, (self.work, True, []), everywhere)

    def test_open_session_opens_the_session_the_note_was_saved_in(self):
        window, _first = self.window()
        tab = self.tab(window)
        self.no_files(tab)
        self.begin(tab, 'Note it.', calls(made('remember', note='Sizes in cm.')), answer('Noted.'))
        self.press(self.question(tab).large, 'Allow Once')
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        self.shows(tab, ('Everywhere', False, ['Sizes in cm.']))
        opened = []

        class App:
            def activate_action(self, name, value):
                opened.append((name, value.unpack()))
        with patch.object(note_rows.Gio.Application, 'get_default', lambda: App()):
            self.parts(tab, 'Sizes in cm.')['open'].emit('clicked')
        self.assertEqual(opened, [('open-session', tab.strategy.chat_id)])


class PanelTests(SectionCase):
    def test_the_third_panel_has_the_switch_over_the_notes_used_with_the_lower_half_folded(self):
        self.noted()
        tab = SkillsCase.tab(self)
        tab.fold()
        button = tab.side.buttons['memory']
        self.click(button)
        self.shows(tab, ('Everywhere', False, ['For all.']))
        self.assertEqual((tab.folded, list(tab.side.buttons)[:4]), (True, ['plan', 'changes', 'memory', 'tools']))
        self.assertEqual((button.get_tooltip_text(), tab.side.counts['memory'].get_visible()), ('Memory', False))
        section = tab.folder_notes
        section.tell(False, False)  # its line shown too
        parts = (tab.memory_switch, section.add, section.off, section.list)
        pump_until(lambda: all(part.get_mapped() and part.get_height() > 0 for part in parts), timeout=WAIT)
        self.assertTrue(section.open_memory.get_mapped())
        tops = [part.compute_bounds(tab.memory_panel)[1].get_y() for part in parts]
        self.assertEqual(tops, sorted(set(tops)))
        # Nothing of it is left in its old places.
        for part in parts:
            self.assertFalse(part.is_ancestor(tab.tools_panel) or part.is_ancestor(tab.folders))
        self.assertIs(tab.folders.workspace_box.get_prev_sibling(), tab.folders.reach)

    def test_the_panel_is_not_to_be_used_while_the_tab_is_read(self):
        tab = self.tab()
        self.shows(tab, ('Everywhere', False, []))
        for loading in (True, False):
            tab.loading = loading
            tab._changed()
            self.assertEqual((tab.memory_switch.is_sensitive(), tab.folder_notes.add.is_sensitive()), (not loading, not loading))


class LineTests(SectionCase):
    def lines(self, tab):
        section = tab.folder_notes
        return [label.get_text() for label in (section.off, section.later) if label.get_visible()]

    def test_with_memory_off_the_notes_are_listed_under_a_line_and_none_is_sent(self):
        self.noted()
        tab = self.tab()
        self.choose(tab, self.work)
        self.no_files(tab)
        self.shows(tab, (self.work, True, ['Of the work.']), ('Everywhere', False, ['For all.']))
        self.assertEqual(self.lines(tab), [])
        tab.memory_switch.set_active(False)
        pump_until(lambda: self.lines(tab) == [OFF_AGENT], timeout=WAIT)
        self.saved(self.edited(tab, self.parts(tab, 'Of the work.')['edit']), 'Corrected.')
        self.shows(tab, (self.work, True, ['Corrected.']), ('Everywhere', False, ['For all.']))
        self.assertNotIn('Corrected.', self.ran(tab, 'Begin.'))
        tab.memory_switch.set_active(True)
        self.runtime.engine.set_setting({'key': MEMORY, 'value': False})
        pump_until(lambda: self.lines(tab) == [OFF_EVERY], timeout=WAIT)
        self.assertNotIn('Corrected.', self.ran(tab, 'Go on.'))
        self.runtime.engine.set_setting({'key': MEMORY, 'value': True})
        pump_until(lambda: self.lines(tab) == [], timeout=WAIT)

    def test_while_a_run_is_under_way_the_folders_are_locked_and_a_note_is_changed_for_the_next(self):
        self.noted()
        tab = self.tab()
        self.choose(tab, self.work)
        self.no_files(tab)
        waiting = self.kit['kit_wait']
        self.begin(tab, 'Wait for it.', calls(made('kit_wait')), answer('Done.'), tools=('kit_wait',))
        self.assertTrue(waiting.reached.wait(WAIT))
        self.status(tab, 'running')
        pump_until(lambda: self.lines(tab) == [LATER] and tab.folders.read_only, timeout=WAIT)
        self.assertFalse(tab.folders.working_choice.get_sensitive())
        self.saved(self.edited(tab, self.parts(tab, 'Of the work.')['edit']), 'Changed meanwhile.')
        self.shows(tab, (self.work, True, ['Changed meanwhile.']), ('Everywhere', False, ['For all.']))
        waiting.release()
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        self.assertNotIn('Changed meanwhile.', str(self.chat.call_args_list))
        pump_until(lambda: self.lines(tab) == [], timeout=WAIT)
        self.assertIn('Changed meanwhile.', self.ran(tab, 'Go on.'))


class ReadTests(SectionCase):
    def test_it_is_read_at_a_notice_while_shown_and_once_as_it_is_shown_again(self):
        self.noted()
        tab = self.tab()
        self.shows(tab, ('Everywhere', False, ['For all.']))
        reads = self.counted(tab)
        self.note('One more.')
        self.shows(tab, ('Everywhere', False, ['One more.', 'For all.']))
        tab.fold()  # which hides nothing of the pane
        self.note('Folded.')
        self.shows(tab, ('Everywhere', False, ['Folded.', 'One more.', 'For all.']))
        button = tab.side.buttons['memory']
        for hide, show in ((lambda: self.show_panel(tab, 'tools'), lambda: self.click(button)),
                           (lambda: self.click(button), lambda: self.click(button))):  # the pane closed and opened at it
            hide()
            pump_until(lambda: not tab.folder_notes.row.get_mapped() and not tab.folder_notes._reading, timeout=WAIT)
            reads.clear()
            told = []
            stop = self.context.directory.connect('notes', lambda: told.append(1))
            before = self.drawn(tab)
            self.note(f'Unseen {len(before[0][2])}.')
            pump_until(lambda: told, timeout=WAIT)
            stop()
            self.assertEqual((reads, self.drawn(tab)), ([], before))
            show()
            pump_until(lambda: len(self.drawn(tab)[0][2]) == len(before[0][2]) + 1, timeout=WAIT)
            self.assertEqual(reads, [1])

    def test_a_tab_whose_pane_is_closed_reads_none_until_the_panel_is_opened(self):
        self.noted()
        tab = SkillsCase.tab(self)
        reads = self.counted(tab)
        tab.folders.set_values(self.work, [])
        tab.folders.emit('changed')
        pump_until(lambda: self.context.services.idle, timeout=WAIT)
        self.assertEqual((tab.side.shown, reads, tab.folder_notes.loaded), (False, [], False))
        self.click(tab.side.buttons['memory'])
        self.shows(tab, (self.work, True, ['Of the work.']), ('Everywhere', False, ['For all.']))

    def test_the_granted_folders_not_read_are_said_here_and_tried_again(self):
        self.noted()
        with patch.object(type(self.context.engine), 'list_folders', side_effect=ValueError('Away.')):
            tab = self.opened(self.window()[0].new_agent_tab())
            tab.fold()  # the folders under the task, which say it too, out of view
            self.show_panel(tab, 'memory')
            section = tab.folder_notes
            pump_until(lambda: tab.folders.failed and section.loaded and section.try_again.get_mapped(), timeout=WAIT)
            self.assertEqual((section.notice.get_mapped(), section.notice.get_text(), section.add.get_sensitive()),
                             (True, 'The granted folders could not be read.', False))
        section.try_again.emit('clicked')
        self.shows(tab, ('Everywhere', False, ['For all.']))
        pump_until(lambda: not section.try_again.get_visible(), timeout=WAIT)
        self.assertEqual((section.notice.get_visible(), section.add.get_sensitive()), (False, True))

    def test_a_read_that_fails_is_said_and_tried_again(self):
        self.noted()
        tab = self.tab()
        section = tab.folder_notes
        self.shows(tab, ('Everywhere', False, ['For all.']))
        real, section._read = section._read, lambda: (_ for _ in ()).throw(ValueError('The notes are <away>.'))
        self.note('One more.')
        pump_until(lambda: section.try_again.get_visible(), timeout=WAIT)
        self.assertEqual((section.notice.get_visible(), section.notice.get_text()), (True, 'The notes are <away>.'))
        section._read = real
        section.try_again.emit('clicked')
        self.shows(tab, ('Everywhere', False, ['One more.', 'For all.']))
        self.assertEqual((section.notice.get_visible(), section.try_again.get_visible()), (False, False))

    def test_a_tab_closed_is_told_nothing_more(self):
        before = len(self.context.directory._listeners['notes'])
        tab = self.tab()
        self.assertGreater(len(self.context.directory._listeners['notes']), before)
        self.close_agent(tab)
        self.assertTrue(tab.folder_notes.closed)
        self.assertEqual(len(self.context.directory._listeners['notes']), before)


if __name__ == '__main__':
    unittest.main()
