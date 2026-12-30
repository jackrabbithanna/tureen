"""The Changes panel of an agent tab's side pane (step 22, WP-414), from a real window over a real engine, the host's chat
scripted (no model is called), in a folder the test made (`test_os_steps`): a file written by a run at work with its diff in
place and the count under the button, read only while the panel is seen; the newest run, the session, and a run that changed
nothing; a file put back in the changes' window; a long answer's file asked for once; what commands changed; a session removed;
the window and the panel open at once, with one read between them; and the panel's least width. A recipe's run is in
`test_recipe_view`. Needs a display."""
from gettext import gettext as _
import os
import threading
import time
import unittest
from unittest.mock import patch

from gi.repository import Gdk, Gtk

from src.engine import changes as engine_changes
from src.engine import records as rec
from src.widgets import changes_reading
from src.widgets.changes_panel import DIFF_MOST
from src.window_state import PANE_LEAST
from test_agent_view import AgentCase
from test_changes_window import Shown, edit, write
from test_chat_view import answer
from test_os_steps import FolderCase
from test_ui import pump_until

WAIT = 15


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class ChangesPanelTests(Shown, FolderCase):
    def held(self, reply):
        """A reply held until the test lets it go, by the event returned with it."""
        go = threading.Event()
        self.addCleanup(go.set)

        def held(**kwargs):
            if not go.wait(WAIT * 4):
                raise RuntimeError('the run was never let go')
            return reply(**kwargs)
        return held, go

    def panel(self, tab):
        """The panel, shown by its button."""
        self.click(tab.side.buttons['changes'])
        pump_until(tab.changes_panel.get_mapped, timeout=WAIT)
        return tab.changes_panel

    def count(self, tab):
        return tab.side.counts['changes'].get_text()

    def listed(self, panel):
        """The files as the panel has them, from the top."""
        found, row = [], panel.files.get_first_child()
        while row is not None:
            found.append((row.words.name.get_text(), row.words.state.get_text(), row.words.counts.get_text()))
            row = row.get_next_sibling()
        return found

    def until_listed(self, panel, files):
        pump_until(lambda: panel.reading.still() and self.listed(panel) == files, timeout=WAIT)

    def entry(self, panel, name):
        return panel.entries[os.path.join(self.work, name)]

    def asked(self, tab):
        """What `changes/diff` is asked from now on."""
        asked, real = [], tab.engine.current.diff_changes

        def told(params):
            asked.append(dict(params))
            return real(params)
        self.stack.enter_context(patch.object(tab.engine.current, 'diff_changes', told))
        return asked

    def test_a_file_a_run_at_work_writes_appears_with_its_diff_in_place_and_is_read_only_while_seen(self):
        window, _first = self.window()
        second, go_on = self.held(write('b.txt', 'bee\n'))
        last, end = self.held(answer('Done.'))
        tab = self.start(window, edit('notes.txt', 'two', 'TWO'), second, last)
        self.status(tab, 'running')
        # The count comes from the run's own steps, with the pane closed: nothing is asked for it.
        pump_until(lambda: self.count(tab) == '1', timeout=WAIT)
        self.assertEqual(tab.rows.changes_reading.reads + tab.rows.run_changes.reads, 0)
        self.assertFalse(tab.side.shown)
        panel = self.panel(tab)
        self.until_listed(panel, [('notes.txt', _('Changed'), '+1 −1')])
        self.assertEqual(panel.totals.get_text(), '1 file changed, 1 line added, 1 removed')
        row = self.entry(panel, 'notes.txt')
        row.set_expanded(True)
        self.assertEqual(row.diff.text()[2:], ['@@ -1,3 +1,3 @@', ' one', '-two', '+TWO', ' three'])
        pump_until(lambda: len(row.diff.drawn()) == 7 and row.scrolled.get_height() > 80, timeout=WAIT)
        go_on.set()
        self.until_listed(panel, [('notes.txt', _('Changed'), '+1 −1'), ('b.txt', _('Made'), '+1 −0')])
        self.assertEqual(self.count(tab), '2')
        self.assertIsNone(tab.rows.changes_window)
        self.assertTrue(self.entry(panel, 'notes.txt') is row and row.get_expanded())
        # Out of sight it reads nothing, and as it comes back it reads again.
        window.toggle_side_pane()
        pump_until(lambda: not panel.get_mapped(), timeout=WAIT)
        reads = tab.rows.changes_reading.reads
        end.set()
        self.ended(tab)
        pump_until(lambda: self.lines(tab.timeline) != [], timeout=WAIT)
        self.assertEqual((self.count(tab), tab.rows.changes_reading.reads), ('2', reads))
        self.panel(tab)
        pump_until(lambda: panel.reading.reads == reads + 1 and panel.reading.still(), timeout=WAIT)

    def test_the_newest_run_or_the_session_and_a_run_that_changed_nothing_is_named_and_offers_the_session(self):
        window, _first = self.window()
        tab = self.opened(window.new_agent_tab())
        panel = self.panel(tab)
        self.assertEqual(panel.totals.get_text(), _('This session has no changes of files.'))
        self.assertFalse(panel.open_button.get_sensitive())
        self.close_agent(tab)
        window.pane_state.open = False
        tab = self.start(window, edit('notes.txt', 'two', 'TWO'), answer('Done.'))
        self.ended(tab)
        self.again(tab, write('b.txt', 'bee\n'), answer('Done.'))
        second = self.ended(tab)['id']
        panel = self.panel(tab)
        self.until_listed(panel, [('b.txt', _('Made'), '+1 −0')])
        self.click(panel.open_button)
        shown = self.shown(tab.rows)
        self.assertEqual((shown.run_id, shown.whole), (second, False))
        self.click(panel.all)
        self.until_listed(panel, [('notes.txt', _('Changed'), '+1 −1'), ('b.txt', _('Made'), '+1 −0')])
        self.click(panel.open_button)
        pump_until(lambda: shown.whole and self.still(shown) and len(shown.rows_shown()) == 2, timeout=WAIT)
        self.click(panel.one)
        self.until_listed(panel, [('b.txt', _('Made'), '+1 −0')])
        # The panel follows to the next run, which changes nothing.
        self.again(tab, answer('Nothing to do.'))
        third = self.ended(tab)['id']
        self.until_listed(panel, [])
        pump_until(panel.offer.get_mapped, timeout=WAIT)
        self.assertEqual(self.count(tab), '')
        self.assertEqual(panel.totals.get_text().split('\n'), [
            _('The run “{0}”, started {1}.').format('Again.', panel.reading.started[third]),
            _('This run has no changes of files.')])
        self.click(panel.offer)
        pump_until(lambda: panel.reading.still() and len(self.listed(panel)) == 2 and not panel.offer.get_visible(), timeout=WAIT)

    def test_a_file_put_back_in_the_window_leaves_the_panel(self):
        window, _first = self.window()
        tab = self.start(window, edit('notes.txt', 'two', 'TWO'), write('a.txt', 'a\n'), answer('Done.'))
        self.ended(tab)
        panel = self.panel(tab)
        self.until_listed(panel, [('notes.txt', _('Changed'), '+1 −1'), ('a.txt', _('Made'), '+1 −0')])
        pump_until(lambda: self.count(tab) == '2', timeout=WAIT)
        self.click(panel.open_button)
        shown = self.shown(tab.rows)
        self.pick(shown, 1)
        pump_until(shown.revert.get_sensitive, timeout=WAIT)
        shown.revert.emit('clicked')
        dialog = self.question()
        dialog.emit('response', 'revert')
        self.until_listed(panel, [('notes.txt', _('Changed'), '+1 −1')])
        self.until_files(shown, [('notes.txt', _('Changed'), '+1 −1', '')])
        pump_until(lambda: self.count(tab) == '1', timeout=WAIT)

    def test_a_file_left_out_of_a_long_answer_is_asked_for_once_for_the_window_and_the_panel(self):
        window, _first = self.window()
        with patch.object(engine_changes, 'ANSWER_BYTES', 150):
            tab = self.start(window, edit('notes.txt', 'two', 'TWO'), write('a.txt', 'a\n' * 20), write('z.txt', 'zed\n'),
                             answer('Done.'))
            self.ended(tab)
            panel = self.panel(tab)
            pump_until(lambda: panel.reading.still() and len(panel.entries) == 3, timeout=WAIT)
            self.click(panel.open_button)
            shown = self.shown(tab.rows)
            panel.reading.put_back()  # both have one answer from here on
            pump_until(lambda: panel.reading.still() and panel.compared is shown.compared, timeout=WAIT)
            left = [entry['path'] for entry in panel.answer['files'] if entry.get('notCompared') == 'answer'][-1]
            asked = self.asked(tab)
            row = panel.entries[left]
            row.set_expanded(True)
            self.assertEqual(row.nothing.get_text(), _('Reading…'))
            self.pick(shown, [entry['path'] for entry in shown.answer['files']].index(left))
            pump_until(lambda: row.diff.text() and shown.diff.text() == row.diff.text(), timeout=WAIT)
            self.assertFalse(row.nothing.get_visible())
            self.assertEqual([params.get('path') for params in asked], [left])

    def test_what_commands_changed_is_named_under_the_files(self):
        window, _first = self.window()
        tab = self.start(window, edit('notes.txt', 'two', 'TWO'), answer('Done.'))
        self.ended(tab)
        real = self.runtime.engine.diff_changes
        outside = {'paths': [os.path.join(self.work, 'x.txt')], 'more': 2}
        with patch.object(tab.engine.current, 'diff_changes', lambda params: {**real(params), 'outside': outside}):
            panel = self.panel(tab)
            pump_until(lambda: panel.outside_shown() == [
                _('Changed by a command, by git or by something else'), 'x.txt', '2 more',
                _('Tureen cannot tell who changed these files.')], timeout=WAIT)
            self.assertEqual(panel.totals.get_text(), '1 file changed, 1 line added, 1 removed, 3 more by commands or git')
            # The count under the button has them too, once the run's line is read.
            tab.rows.run_changes.again()
            pump_until(lambda: self.count(tab) == '4', timeout=WAIT)

    def test_a_session_removed_empties_the_panel_and_closes_the_window(self):
        window, _first = self.window()
        tab = self.start(window, edit('notes.txt', 'two', 'TWO'), answer('Done.'))
        self.ended(tab)
        panel = self.panel(tab)
        self.until_listed(panel, [('notes.txt', _('Changed'), '+1 −1')])
        self.click(panel.open_button)
        shown = self.shown(tab.rows)
        self.runtime.engine.delete_session({'contextId': tab.strategy.chat_id})
        pump_until(lambda: shown.closed and panel.totals.get_text() == _('Conversation no longer exists.'), timeout=WAIT)
        self.assertEqual(self.listed(panel), [])
        self.assertFalse(panel.open_button.get_sensitive())

    def test_the_window_and_the_panel_open_at_once_have_one_read_between_them_and_one_a_second(self):
        window, _first = self.window()
        self.write('.env', 'TOKEN=abc\n')
        tab = self.start(window, edit('notes.txt', 'two', 'TWO'), edit('.env', 'abc', 'xyz'), write('a.txt', 'a\n'),
                         write('b.txt', 'b\n'), write('c.txt', 'c\n'), write('d.txt', 'd\n'), answer('Done.'))
        self.reach(tab, rec.AUTH_REQUIRED)
        panel = self.panel(tab)
        self.until_listed(panel, [('notes.txt', _('Changed'), '+1 −1')])
        self.click(panel.open_button)
        shown = self.shown(tab.rows)
        reading, lines = tab.rows.changes_reading, tab.rows.run_changes
        self.assertEqual(reading.views, [panel, shown])
        asked, before, at = self.asked(tab), reading.reads + lines.reads, []
        read = reading.read
        self.stack.enter_context(patch.object(reading, 'read', lambda view=None: (at.append((time.monotonic(), view)), read(view))))
        FolderCase.press(self, AgentCase.question(self, tab).large, 'Allow Once')
        self.ended(tab)
        pump_until(lambda: self.still(shown) and len(panel.entries) == 6 and len(shown.rows_shown()) == 6
                   and self.lines(tab.timeline) != [], timeout=WAIT)
        self.assertIs(panel.compared, shown.compared)
        # Each read asked once, for both; the others are the line's under the run.
        self.assertEqual(len(asked), reading.reads + lines.reads - before)
        self.assertTrue(at and all(view is None for _time, view in at))
        self.assertTrue(all(later - earlier > changes_reading.EVERY - 0.1
                            for (earlier, _one), (later, _other) in zip(at, at[1:])), at)

    def test_the_panel_is_as_narrow_as_the_pane_may_be_and_a_long_diff_scrolls_by_itself(self):
        name = 'a_very_long_name_without_a_break_' * 4 + '.txt'
        window, _first = self.window()
        tab = self.start(window, write(name, 'x' * 300 + '\n'), write('long.txt', 'line\n' * 5000), answer('Done.'))
        self.ended(tab)
        panel = self.panel(tab)
        pump_until(lambda: len(panel.entries) == 2, timeout=WAIT)
        for each in (name, 'long.txt'):
            self.entry(panel, each).set_expanded(True)
        pump_until(self.entry(panel, name).scrolled.get_mapped, timeout=WAIT)
        long = self.entry(panel, 'long.txt')
        pump_until(lambda: long.scrolled.get_height() == DIFF_MOST, timeout=WAIT)
        self.assertLess(len(long.diff.drawn()), 1000)
        self.assertLessEqual(tab.side.pane.measure(Gtk.Orientation.HORIZONTAL, -1)[0], PANE_LEAST)


if __name__ == '__main__':
    unittest.main()
