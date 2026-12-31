"""The projects' groups in the sidebars (step 23, WP-434, `widgets.history_sidebar`), from a real window over a real engine, the
host scripted (no model is called): a heading folded and opened by the keyboard, its words and its +, in each section; what is
folded kept for the next window; Show more, in pages; Pinned and a search, which say a session's project; a session moved by this
window and by another client, one that comes to wait, and a project renamed and archived; a window with no project; and the heading
in a narrow window and in a language written from right to left. Needs a display."""
from gettext import gettext as _
import unittest
from unittest.mock import patch

from gi.repository import Gdk, GLib, Gtk

from src.engine import names
from src.widgets.workspace_section import KINDS
from src.window_state import FOLDS_KEY, window_settings
from test_chat_view import find
from test_session_projects import MARKUP, ProjectWindowCase
from test_ui import pump_until

WAIT = 15
WAITING, FINISHED = names.SESSION_WAITING, names.SESSION_FINISHED
LONG = 'A project of a rather long name, about the garden house by the lake'


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class SidebarGroupTests(ProjectWindowCase):
    def setUp(self):
        super().setUp()
        settings = window_settings()
        self.addCleanup(settings.reset, FOLDS_KEY)
        self.addCleanup(self.forget_rows)

    # Helpers.

    def add(self, title, project=None, kind='chat', state=FINISHED, updated=5.0, pinned=False):
        """A session found by its title, too."""
        session = self.row(state, kind, project, updated=updated, pinned=pinned)
        with self.storage.db._get_conn() as conn:
            conn.execute('UPDATE sessions SET title=? WHERE id=?', (title, session))
            conn.execute('INSERT INTO title_search(session_id,title) VALUES (?,?)', (session, title))
            conn.commit()
        return session

    def told(self):
        """The engine says that sessions changed, after rows were written behind it."""
        self.engine._sessions_changed(['none'])

    def drawn(self, history):
        """What the sidebar shows, a list for each section that has something: its title and the titles of its rows in sight."""
        found = []
        for section in history.sidebar.get_sections():
            rows = [item.get_title() for item in section.get_items() if item.get_visible()]
            if rows:
                found.append([section.get_title() or '', *rows])
        return found

    def shows(self, history, *wanted):
        try:
            pump_until(lambda: not history.pending and self.drawn(history) == list(wanted), timeout=WAIT)
        except AssertionError:
            self.assertEqual(self.drawn(history), list(wanted))
            raise

    def heading(self, history, project):
        """The project's heading and its row, once it is on screen."""
        pump_until(lambda: project in history.headings and not history.pending and history.headings[project].end.get_mapped(),
                   timeout=WAIT)
        heading = history.headings[project]
        return heading, heading.end.get_ancestor(Gtk.ListBoxRow)

    def press(self, item):
        """A row of a sidebar pressed."""
        item.get_section().get_sidebar().emit('activated', item.get_index())

    # The heading.

    def test_a_heading_is_folded_and_opened_by_the_keyboard_and_says_so(self):
        garden = self.put(MARKUP)
        waits, other = self.add('Waits', garden, state=WAITING, updated=9.0), self.add('Other', garden)
        window, _tab = self.opens()
        history = window.history
        self.shows(history, ['', MARKUP, 'Waits', 'Other'])
        heading, row = self.heading(history, garden)
        self.assertEqual((heading.item.get_icon_name(), heading.words.words, heading.count.get_visible()),
                         ('pan-down-symbolic', _('Not folded'), False))
        self.assertEqual(heading.item.get_tooltip(), GLib.markup_escape_text(MARKUP))
        title, = [label for label in find(row, Gtk.Label) if label.get_text() == MARKUP]
        self.assertFalse(title.get_use_markup())
        self.assertTrue(Gtk.test_accessible_has_property(row, Gtk.AccessibleProperty.DESCRIPTION))
        row.grab_focus()
        window.get_focus().activate()  # Enter
        self.shows(history, ['', MARKUP])
        heading, row = self.heading(history, garden)
        self.assertIs(window.get_focus(), row)
        self.assertEqual((heading.item.get_icon_name(), heading.words.words, heading.count.number.get_text(),
                          heading.count.get_tooltip_text()),
                         ('pan-end-symbolic', 'Folded, 1 session waits for you', '1', '1 session waits for you'))
        self.assertTrue(heading.count.get_mapped())
        self.assertEqual(history.sidebar.get_selected(), Gtk.INVALID_LIST_POSITION)
        self.assertEqual({waits, other}, set(history.chat_rows))  # their menus' actions find them still
        # What moves meanwhile is said on it, and the rows are as they are once it is opened.
        self.add('Second', garden, state=WAITING, updated=8.0)
        self.told()
        pump_until(lambda: heading.words.words == 'Folded, 2 sessions wait for you', timeout=WAIT)
        self.shows(history, ['', MARKUP])
        self.heading(history, garden)[1].get_parent().emit('toggle-cursor-row')  # Space
        self.shows(history, ['', MARKUP, 'Waits', 'Second', 'Other'])
        self.mark(window, waits, WAITING)
        pump_until(lambda: all(item.mark.get_mapped() or item.mark.state is None for item in history.chat_rows.values())
                   and all(item.actions_button.get_mapped() for item in history.chat_rows.values()), timeout=WAIT)
        self.assertFalse(heading.count.get_visible())
        # It has no menu of a session's.
        window._setup_sidebar_menu(history.sidebar, heading.item)
        self.assertEqual(window._sidebar_menu.get_n_items(), 0)

    def test_plus_makes_a_session_of_the_section_in_the_project(self):
        garden = self.put('Garden house')
        for kind in KINDS:
            self.add('First', garden, kind=kind.kinds[0])
        window, _tab = self.opens()
        for kind in KINDS:
            with self.subTest(section=kind.name):
                window.section_stack.set_visible_child_name(kind.name)
                heading, row = self.heading(window.sections[kind.name].history, garden)
                row.grab_focus()
                self.assertTrue(row.child_focus(Gtk.DirectionType.TAB_FORWARD))
                self.assertIs(window.get_focus(), heading.add)
                self.assertTrue(Gtk.test_accessible_has_property(heading.add, Gtk.AccessibleProperty.DESCRIPTION))
                window.get_focus().activate()
                tab = self.taken(window, kind.modes[0])
                self.says(tab, 'Garden house')
                self.assertEqual(tab.project.project_id, garden)

    def test_what_is_folded_is_so_in_the_next_window_for_its_section_alone(self):
        one, two = self.put('One'), self.put('Two')
        for kind in ('chat', 'agent'):
            self.add(f'In one, {kind}', one, kind=kind, updated=9.0)
            self.add(f'In two, {kind}', two, kind=kind)
        window, _tab = self.opens()
        self.shows(window.history, ['', 'One', 'In one, chat', 'Two', 'In two, chat'])
        self.press(self.heading(window.history, one)[0].item)
        self.shows(window.history, ['', 'One', 'Two', 'In two, chat'])
        self.assertEqual(window_settings().get_strv(FOLDS_KEY), [f'chats:{one}'])
        again, _tab = self.opens()
        self.shows(again.history, ['', 'One', 'Two', 'In two, chat'])
        self.assertEqual(self.heading(again.history, one)[0].words.words, _('Folded'))
        self.shows(again.sections['agents'].history, ['', 'One', 'In one, agent', 'Two', 'In two, agent'])
        self.press(self.heading(again.history, one)[0].item)
        self.shows(again.history, ['', 'One', 'In one, chat', 'Two', 'In two, chat'])
        self.assertEqual(window_settings().get_strv(FOLDS_KEY), [])

    def test_the_session_of_the_tab_in_view_is_chosen_only_while_its_group_is_open(self):
        garden = self.put('Garden house')
        session = self.add('Mine', garden)
        window, _tab = self.opens()
        history = window.history
        heading, _row = self.heading(history, garden)
        window.open_session(session)
        pump_until(lambda: window.session_in_view() == session, timeout=WAIT)
        self.tabs.append(window.tab_view.get_selected_page().get_child())
        pump_until(lambda: history.sidebar.get_selected_item() is history.chat_rows[session], timeout=WAIT)
        self.press(heading.item)
        self.shows(history, ['', 'Garden house'])
        self.assertIsNone(history.sidebar.get_selected_item())
        self.press(heading.item)
        self.shows(history, ['', 'Garden house', 'Mine'])
        self.assertIs(history.sidebar.get_selected_item(), history.chat_rows[session])

    # Its rows.

    def test_show_more_lists_a_group_in_pages_and_show_less_returns_to_five(self):
        garden = self.put('Garden house')
        titles = [f'Session {number}' for number in range(57)]
        for number, title in enumerate(titles):
            self.add(title, garden, updated=1000.0 - number)
        self.add('Loose')
        window, _tab = self.opens()
        history, loose = window.history, [_('Recent chats'), 'Loose']
        self.shows(history, ['', 'Garden house', *titles[:5], _('Show more')], loose)
        self.press(history.mores[garden])
        self.shows(history, ['', 'Garden house', *titles[:50], _('Show more')], loose)
        self.press(history.mores[garden])
        self.shows(history, ['', 'Garden house', *titles, _('Show less')], loose)
        heading, _row = self.heading(history, garden)
        self.press(heading.item)
        self.shows(history, ['', 'Garden house'], loose)
        # It stays so as it is read again, which reads no further page of it; opened, it has as many as before.
        with patch.object(self.engine, 'list_sessions', wraps=self.engine.list_sessions) as pages:
            self.add('Waits', garden, state=WAITING, updated=900.0)
            self.told()
            pump_until(lambda: heading.words.words == 'Folded, 1 session waits for you' and not history.pending, timeout=WAIT)
            self.assertEqual(self.drawn(history), [['', 'Garden house'], loose])
            self.assertEqual(pages.call_count, 0)
        self.press(heading.item)
        self.shows(history, ['', 'Garden house', *titles, 'Waits', _('Show less')], loose)
        self.press(history.mores[garden])
        self.shows(history, ['', 'Garden house', *titles[:5], _('Show more')], loose)

    def test_an_open_heading_counts_what_waits_out_of_its_rows(self):
        garden = self.put('Garden house')
        titles = [f'Session {number}' for number in range(7)]
        for number, title in enumerate(titles):
            self.add(title, garden, state=WAITING if number > 4 else FINISHED, updated=1000.0 - number)
        window, _tab = self.opens()
        history = window.history
        self.shows(history, ['', 'Garden house', *titles[:5], _('Show more')])
        heading, _row = self.heading(history, garden)
        pump_until(heading.count.get_mapped, timeout=WAIT)
        self.assertEqual((heading.words.words, heading.count.number.get_text(), heading.count.get_tooltip_text()),
                         ('Not folded, 2 sessions wait for you', '2', '2 sessions wait for you'))
        self.press(history.mores[garden])
        self.shows(history, ['', 'Garden house', *titles, _('Show less')])
        self.assertEqual((heading.words.words, heading.count.get_visible()), (_('Not folded'), False))

    def test_a_search_leaves_a_group_as_far_expanded_as_it_was(self):
        garden = self.put('Garden house')
        titles = [f'Session {number}' for number in range(7)]
        for number, title in enumerate(titles):
            self.add(title, garden, updated=1000.0 - number)
        window, _tab = self.opens()
        history = window.history
        self.shows(history, ['', 'Garden house', *titles[:5], _('Show more')])
        self.press(history.mores[garden])
        self.shows(history, ['', 'Garden house', *titles, _('Show less')])
        history.search.set_text('session 6')
        self.shows(history, [_('Recent chats'), 'Session 6'])
        history.search.set_text('')
        self.shows(history, ['', 'Garden house', *titles, _('Show less')])

    def test_a_read_that_changes_nothing_draws_no_row_again_and_nothing_dragged_over_a_heading_presses_it(self):
        garden = self.put('Garden house')
        for number in range(6):
            self.add(f'Session {number}', garden)
        self.add('Loose')
        window, _tab = self.opens()
        history = window.history
        heading, _row = self.heading(history, garden)
        with patch.object(history, '_say_project', wraps=history._say_project) as said:
            history.reload()
            pump_until(lambda: not history.pending, timeout=WAIT)
            history.projects_moved()
            self.assertEqual((said.call_count, history.pending), (0, False))
            self.engine.put_project({'id': garden, 'name': 'Renamed'})
            pump_until(lambda: heading.item.get_title() == 'Renamed' and not history.pending, timeout=WAIT)
            self.assertGreater(said.call_count, 0)
        self.assertEqual([item.get_drag_motion_activate() for item in (heading.item, history.mores[garden])], [False, False])

    # The keyboard's focus.

    def test_the_focus_goes_with_the_last_session_that_leaves_the_groups(self):
        garden = self.put('Garden house')
        session = self.add('Mine', garden, updated=8.0)
        self.add('Newer', updated=9.0)  # the row goes between two, neither of which is to have the focus
        self.add('Older', updated=7.0)
        window, _tab = self.opens()
        history = window.history
        self.shows(history, ['', 'Garden house', 'Mine'], [_('Recent chats'), 'Newer', 'Older'])
        item = history.chat_rows[session]
        pump_until(item.end.get_mapped, timeout=WAIT)
        item.end.get_ancestor(Gtk.ListBoxRow).grab_focus()
        self.engine.update_session({'contextId': session, 'projectId': None})
        self.shows(history, [_('Recent chats'), 'Newer', 'Mine', 'Older'])
        self.assertIsNone(history.projects.get_sidebar())
        pump_until(item.end.get_mapped, timeout=WAIT)  # in the new row: one that is gone may keep both it and the focus
        row = item.end.get_ancestor(Gtk.ListBoxRow)
        self.assertIs(row.get_root(), window)
        self.assertIs(window.get_focus(), row)

    def test_a_group_drawn_while_the_person_types_leaves_the_focus_where_it_is(self):
        garden = self.put('Garden house')
        self.add('Lantern one', garden, updated=9.0)
        window, tab = self.opens()
        history = window.history
        self.shows(history, ['', 'Garden house', 'Lantern one'])
        tab.chat_input.entry.grab_focus()
        typed = window.get_focus()
        self.assertTrue(typed is not None and typed.is_ancestor(tab.chat_input))
        self.add('Lantern two', garden, state=WAITING, updated=8.0)
        self.told()
        self.shows(history, ['', 'Garden house', 'Lantern one', 'Lantern two'])
        self.assertIs(window.get_focus(), typed)
        history.search.grab_focus()
        typed = window.get_focus()
        self.assertTrue(typed is not None and typed.is_ancestor(history.search))
        self.add('Lantern three', garden, state=WAITING, updated=7.0)
        self.told()
        self.shows(history, ['', 'Garden house', 'Lantern one', 'Lantern two', 'Lantern three'])
        self.assertIs(window.get_focus(), typed)
        history.search.set_text('lantern')
        found = [_('Recent chats'), 'Lantern one', 'Lantern two', 'Lantern three']
        self.shows(history, found)
        self.add('Lantern four', garden, state=WAITING, updated=6.0)
        self.told()
        self.shows(history, [*found, 'Lantern four'])
        self.assertIs(window.get_focus(), typed)

    def test_a_pinned_session_and_one_a_search_finds_say_their_project(self):
        garden, old = self.put(MARKUP), self.put('Old site')
        pinned = self.add('Lantern pinned', garden, pinned=True)
        folded = self.add('Lantern in a group', garden, updated=9.0)
        archived, loose = self.add('Lantern archived', old, updated=8.0), self.add('Lantern loose', updated=7.0)
        self.engine.save_draft({'draft': {'id': 'draft', 'mode': 'chat', 'text': 'Lantern draft', 'revision': 1, 'projectId': garden}})
        self.engine.put_project({'id': old, 'archived': True})
        window, _tab = self.opens()
        history = window.history
        drafts, pins = [_('Drafts'), 'Lantern draft'], [_('Pinned'), 'Lantern pinned']
        browsed = [drafts, pins, ['', MARKUP], [_('Recent chats'), 'Lantern loose']]
        self.press(self.heading(history, garden)[0].item)
        self.shows(history, *browsed)
        self.assertEqual(history.chat_rows[pinned].get_subtitle(), MARKUP)
        self.assertEqual(history.chat_rows[pinned].get_tooltip(), GLib.markup_escape_text(f'Lantern pinned\n{MARKUP}'))
        self.assertFalse(history.chat_rows[loose].get_subtitle() or history.draft_rows['draft'].get_subtitle())
        pump_until(history.chat_rows[pinned].end.get_mapped, timeout=WAIT)
        row = history.chat_rows[pinned].end.get_ancestor(Gtk.ListBoxRow)
        self.assertEqual([label.get_use_markup() for label in find(row, Gtk.Label) if label.get_text() == MARKUP], [False])
        history.search.set_text('lantern')
        self.shows(history, drafts, pins, [_('Recent chats'), 'Lantern in a group', 'Lantern archived', 'Lantern loose'])
        rows = history.chat_rows
        self.assertEqual([rows[each].get_subtitle() or None for each in (pinned, folded, archived, loose)],
                         [MARKUP, MARKUP, 'Old site (archived)', None])
        self.assertEqual(history.draft_rows['draft'].get_subtitle(), MARKUP)
        history.search.set_text('')
        self.shows(history, *browsed)

    def test_a_session_changes_groups_as_it_is_moved_here_and_by_another_client(self):
        one, two = self.put('One'), self.put('Two')
        moved, kept = self.add('Moved', updated=9.0), self.add('Kept', two)
        window, _tab = self.opens()
        history = window.history
        self.shows(history, ['', 'Two', 'Kept'], [_('Recent chats'), 'Moved'])
        self.act(window, 'history_move', moved)
        self.choose(window, one)
        self.shows(history, ['', 'One', 'Moved', 'Two', 'Kept'])
        self.engine.update_session({'contextId': moved, 'projectId': two})
        self.shows(history, ['', 'Two', 'Moved', 'Kept'])
        self.engine.update_session({'contextId': kept, 'projectId': None})
        self.shows(history, ['', 'Two', 'Moved'], [_('Recent chats'), 'Kept'])
        pump_until(lambda: all(item.actions_button.get_mapped() for item in history.chat_rows.values()), timeout=WAIT)
        self.engine.update_session({'contextId': moved, 'projectId': None})
        self.shows(history, [_('Recent chats'), 'Moved', 'Kept'])
        self.assertIsNone(history.projects.get_sidebar())

    def test_a_project_used_longest_ago_gets_a_group_as_a_session_of_it_comes_to_wait(self):
        projects = [self.put(f'P{number}') for number in range(6)]
        for number, project in enumerate(projects):
            self.add(f'In {number}', project, updated=10.0 + number)
        window, _tab = self.opens()
        five = [each for number in range(5, 0, -1) for each in (f'P{number}', f'In {number}')]
        self.shows(window.history, ['', *five])
        waits = self.add('Waits', projects[0], state=WAITING, updated=1.0)
        self.told()
        self.shows(window.history, ['', *five, 'P0', 'In 0', 'Waits'])
        self.mark(window, waits, WAITING)

    def test_a_project_renamed_has_its_new_name_and_one_archived_no_group(self):
        one = self.put('One')
        self.add('Mine', one)
        pinned = self.add('Pinned one', one, pinned=True)
        window, _tab = self.opens()
        history = window.history
        self.shows(history, [_('Pinned'), 'Pinned one'], ['', 'One', 'Mine'])
        self.engine.put_project({'id': one, 'name': 'Renamed'})
        self.shows(history, [_('Pinned'), 'Pinned one'], ['', 'Renamed', 'Mine'])
        pump_until(lambda: history.chat_rows[pinned].get_subtitle() == 'Renamed', timeout=WAIT)
        self.engine.put_project({'id': one, 'archived': True})
        self.shows(history, [_('Pinned'), 'Pinned one'])
        pump_until(lambda: history.chat_rows[pinned].get_subtitle() == 'Renamed (archived)', timeout=WAIT)
        self.engine.put_project({'id': one, 'archived': False})
        self.shows(history, [_('Pinned'), 'Pinned one'], ['', 'Renamed', 'Mine'])

    def test_with_no_project_the_sidebars_are_as_they_were(self):
        for kind in ('chat', 'comparison', 'agent'):
            self.add(f'A {kind}', kind=kind)
        window, _tab = self.opens()
        self.shows(window.history, [_('Recent chats'), 'A chat'], [_('Recent comparisons'), 'A comparison'])
        self.shows(window.sections['agents'].history, [_('Recent agent runs'), 'A agent'])
        self.assertEqual([section.get_title() for section in window.history.sidebar.get_sections()],
                         [_('Drafts'), _('Pinned'), _('Recent chats'), _('Recent comparisons'), _('Recent model conversations')])

    # Its shape.

    def test_a_long_name_fits_a_narrow_window_and_the_heading_is_mirrored_from_right_to_left(self):
        garden = self.put(LONG)
        self.add('Waits', garden, state=WAITING)
        for direction in (Gtk.TextDirection.LTR, Gtk.TextDirection.RTL):
            with self.subTest(direction=direction):
                Gtk.Widget.set_default_direction(direction)
                self.addCleanup(Gtk.Widget.set_default_direction, Gtk.TextDirection.LTR)
                window, _tab = self.opens()
                window.set_default_size(360, 700)
                split = window.sections['chats'].split_view
                pump_until(split.get_collapsed, timeout=WAIT)
                split.set_show_sidebar(True)
                heading, _row = self.heading(window.history, garden)
                if garden not in window.folds.folded('chats'):
                    self.press(heading.item)

                def places():
                    """Where the arrow, the name, the count and + begin and end in the row."""
                    row = heading.end.get_ancestor(Gtk.ListBoxRow)
                    if row is None or not (row.get_mapped() and heading.count.get_mapped() and heading.add.get_mapped()):
                        return None
                    arrow = next(each for each in find(row, Gtk.Image) if each.get_icon_name() == heading.item.get_icon_name())
                    name = next(each for each in find(row, Gtk.Label) if each.get_text() == LONG)
                    boxes = [each.compute_bounds(row)[1] for each in (arrow, name, heading.count, heading.add)]
                    made = [(box.get_x(), box.get_x() + box.get_width()) for box in boxes]
                    return (made, name.get_layout().is_ellipsized(), row.get_width()) if all(b > a for a, b in made) else None
                pump_until(lambda: places() is not None, timeout=WAIT)
                made, cut, width = places()
                self.assertTrue(cut)
                self.assertLessEqual(width, 360)
                ordered = made if direction == Gtk.TextDirection.LTR else made[::-1]
                self.assertTrue(all(before[1] <= after[0] for before, after in zip(ordered, ordered[1:])), made)
                self.assertTrue(ordered[0][0] >= 0 and ordered[-1][1] <= width, made)
                # + leaves the sidebar, which lies over the tabs here, for the tab it made.
                heading.add.emit('clicked')
                self.says(self.taken(window, 'chat'), LONG)
                self.assertFalse(split.get_show_sidebar())


if __name__ == '__main__':
    unittest.main()
