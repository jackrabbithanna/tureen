"""The changes' window (step 17, WP-377) and the line under a run that changed files, from a real window over a real engine,
the host's chat scripted (no model is called), in folders and a repository the test made (`test_os_steps`): the line and its
absence, and the line of a run whose shell changed a file alone; the window for a run and for the session; an older run's
changes put back from it with a later run's left; one file's; a file changed since asked about; each reason a file is not
compared, in words, and one left out of an answer asked for by its path; what commands changed, in its three forms; the window
open while a run works; a putting back told by another connection; each file and each changed place reached by the keyboard;
the Activity window's page; and how a long diff is drawn, kept in its place and read out. Needs a display."""
from gettext import gettext as _
import os
import unittest
from unittest.mock import patch

from gi.repository import Gdk, Gtk

from src import change_words
from src.agent.request import send_params as agent_params
from src.engine import changes as engine_changes
from src.engine import records as rec
from src.widgets import changes_window, json_view
from src.widgets import timeline as tl
import test_os_steps
from test_agent_view import AgentCase, made
from test_chat_view import answer, calls, script
from test_os_git import GIT
from test_os_steps import BY_RULE, LIVE, NOTES, FolderCase
from test_ui import pump_until

WAIT = 15
DISPLAY = Gdk.Display.get_default()


def write(path, content):
    return calls(made('write', path=path, content=content))


def edit(path, old, new):
    return calls(made('edit', path=path, old_text=old, new_text=new))


class Shown:
    """What the tests of a view's changes read."""

    def line(self, timeline, task_id, words):
        """The widget of a run's line, once it says `words`."""
        row_id = f'changes:run:{task_id}'

        def found():
            return next((row for row in timeline.store if row.id == row_id), None)
        pump_until(lambda: found() is not None and found().fields['words'] == words, timeout=WAIT)
        timeline.show_row(row_id)
        pump_until(lambda: timeline.row_widget(row_id) is not None, timeout=WAIT)
        widget = timeline.row_widget(row_id)
        pump_until(lambda: widget.words.get_text() == words, timeout=WAIT)
        return widget

    def lines(self, timeline):
        return [row.id for row in timeline.store if row.kind == tl.CHANGES]

    def shown(self, rows):
        """The changes' window, once it has read and drawn."""
        pump_until(lambda: rows.changes_window is not None and rows.changes_window.answer is not None
                   and self.still(rows.changes_window), timeout=WAIT)
        window = rows.changes_window
        self.addCleanup(window.close)
        return window

    @staticmethod
    def still(window):
        return window.reading.still()

    def files(self, window):
        return [(row.name.get_text(), row.state.get_text(), row.counts.get_text(), row.since.get_text())
                for row in window.rows_shown()]

    def until_files(self, window, files):
        pump_until(lambda: self.still(window) and self.files(window) == files, timeout=WAIT)

    def pick(self, window, index):
        window.files.select_row(window.files.get_row_at_index(index))


@unittest.skipUnless(DISPLAY, 'GTK tests require a display')
class ChangesWindowTests(Shown, FolderCase):
    def two_runs(self, window):
        """A tab whose first run changed notes.txt and made a.txt, and whose second made b.txt; and the runs' ids."""
        tab = self.start(window, edit('notes.txt', 'two', 'TWO'), write('a.txt', 'a\nb\n'), answer('Done.'))
        first = self.ended(tab)['id']
        self.again(tab, write('b.txt', 'bee\n'), answer('Done.'))
        second = self.ended(tab)['id']
        return tab, first, second

    def open(self, tab, task_id, words):
        self.click(self.line(tab.timeline, task_id, words).show_button)
        return self.shown(tab.rows)

    def press(self, *args):
        if len(args) == 1:
            pump_until(args[0].get_sensitive, timeout=WAIT)
            args[0].emit('clicked')
            return
        super().press(*args)

    def test_a_run_that_changed_files_has_a_line_and_one_that_changed_nothing_none(self):
        window, _first = self.window()
        tab = self.start(window, answer('Nothing to do.'))
        quiet = self.ended(tab)['id']
        self.again(tab, edit('notes.txt', 'two', 'TWO\nmore'), write('a.txt', 'a\n'), answer('Done.'))
        busy = self.ended(tab)['id']
        self.line(tab.timeline, busy, '2 files changed, 3 lines added, 1 removed')
        self.assertEqual(self.lines(tab.timeline), [f'changes:run:{busy}'])
        self.assertNotIn(quiet, tab.rows.run_changes.answers)
        # The line is the run's last row, and stays before a later run's rows.
        self.again(tab, answer('Nothing more.'))
        self.ended(tab)
        rows = [(row.kind, row.task_id) for row in tab.timeline.store]
        at = rows.index((tl.CHANGES, busy))
        self.assertEqual(rows[at - 1][1], busy)
        self.assertNotIn(busy, [task_id for _kind, task_id in rows[at + 1:]])
        # The side pane's Changes button counts the newest run's files, and that one changed none.
        self.assertFalse(tab.side.counts['changes'].get_visible())

    def test_the_window_shows_a_run_s_files_or_the_session_s_and_is_raised_at_another_run(self):
        window, _first = self.window()
        tab, first, second = self.two_runs(window)
        shown = self.open(tab, first, '2 files changed, 3 lines added, 1 removed')
        self.assertEqual(self.files(shown), [('notes.txt', _('Changed'), '+1 −1', ''), ('a.txt', _('Made'), '+2 −0', '')])
        self.assertEqual(shown.totals.get_text(), '2 files changed, 3 lines added, 1 removed')
        self.assertEqual(shown.choice.listed[1][0], first)
        self.assertEqual([run_id for run_id, _words in shown.choice.listed], [second, first])
        self.assertIn('Tidy the notes.', shown.choice.listed[1][1])
        self.assertIn(shown.reading.started[first], shown.choice.listed[1][1])
        self.assertEqual(shown.name.get_text(), 'notes.txt')
        lines = shown.diff.text()
        self.assertEqual(lines[2:], ['@@ -1,3 +1,3 @@', ' one', '-two', '+TWO', ' three'])
        pump_until(lambda: len(shown.diff.drawn()) == len(lines), timeout=WAIT)
        self.assertEqual(shown.diff.drawn()[4:6], [
            ('-two', 'diff-removed', _('Removed: {line}').format(line='two')),
            ('+TWO', 'diff-added', _('Added: {line}').format(line='TWO'))])
        # Another run's line raises the same window at that run.
        again = self.open(tab, second, '1 file changed, 1 line added')
        self.assertIs(again, shown)
        self.until_files(shown, [('b.txt', _('Made'), '+1 −0', '')])
        shown.choice.set_selected(1)
        pump_until(lambda: self.still(shown) and len(shown.rows_shown()) == 2, timeout=WAIT)
        shown.all.set_active(True)
        pump_until(lambda: self.still(shown) and len(shown.rows_shown()) == 3, timeout=WAIT)
        self.assertFalse(shown.choice.get_sensitive())
        self.assertEqual(shown.totals.get_text(), '3 files changed, 4 lines added, 1 removed')
        self.assertIn(change_words.revert_words(), shown.says.get_text())
        # It closes with its view.
        tab.rows.close_windows()
        self.assertTrue(shown.closed)
        self.assertIsNone(tab.rows.changes_window)

    def test_an_older_run_s_changes_are_put_back_with_the_newest_s_left(self):
        window, _first = self.window()
        tab, first, second = self.two_runs(window)
        shown = self.open(tab, first, '2 files changed, 3 lines added, 1 removed')
        pump_until(shown.revert_all.get_sensitive, timeout=WAIT)
        self.press(shown.revert_all)
        dialog = self.question()
        self.assertEqual(dialog.get_heading(), _('Revert All Changes of This Run?'))
        body = self.sentences(dialog)
        self.assertEqual(body[0], _('The run “{0}”, started {1}.').format('Tidy the notes.', shown.reading.started[first]))
        self.assertEqual(body[-1], change_words.revert_words())
        self.assertEqual(self.read('notes.txt'), 'one\nTWO\nthree\n')
        dialog.emit('response', 'revert')
        self.until_files(shown, [])
        self.assertEqual((self.read('notes.txt'), self.read('a.txt'), self.read('b.txt')), (NOTES, None, 'bee\n'))
        self.assertEqual(shown.totals.get_text(), _('This run has no changes of files.'))
        # The line under the run follows, and the newest run's stays.
        pump_until(lambda: self.lines(tab.timeline) == [f'changes:run:{second}'], timeout=WAIT)
        self.assertFalse(any(change['reverted'] for change in self.changes(second)))

    def test_one_file_is_put_back_and_leaves_the_list(self):
        window, _first = self.window()
        tab, first, _second = self.two_runs(window)
        shown = self.open(tab, first, '2 files changed, 3 lines added, 1 removed')
        self.pick(shown, 1)
        self.press(shown.revert)
        dialog = self.question()
        self.assertEqual(dialog.get_heading(), _('Revert This File?'))
        self.assertIn(_('{0} is removed: this run made it.').format(os.path.join(self.work, 'a.txt')),
                      self.sentences(dialog))
        dialog.emit('response', 'cancel')
        self.press(shown.revert)
        self.question(2).emit('response', 'revert')
        self.until_files(shown, [('notes.txt', _('Changed'), '+1 −1', '')])
        self.assertEqual((self.read('a.txt'), self.read('notes.txt')), (None, 'one\nTWO\nthree\n'))
        self.line(tab.timeline, first, '1 file changed, 1 line added, 1 removed')

    def test_a_file_a_later_run_changed_is_changed_since_and_asked_about_and_the_session_puts_all_back(self):
        window, _first = self.window()
        tab = self.start(window, *self.edits(('two', 'TWO')))
        first = self.ended(tab)['id']
        self.again(tab, *self.edits(('three', 'THREE')))
        self.ended(tab)
        shown = self.open(tab, first, '1 file changed, 1 line added, 1 removed')
        self.assertEqual(self.files(shown), [('notes.txt', _('Changed'), '+1 −1', _('Changed since'))])
        self.press(shown.revert_all)
        self.question().emit('response', 'revert')
        asked = self.question(2)
        self.assertEqual(asked.get_heading(), _('Files Changed Since'))
        self.assertEqual(self.read('notes.txt'), 'one\nTWO\nTHREE\n')  # the later run's change is not lost unasked
        asked.emit('response', 'cancel')
        pump_until(lambda: not tab.rows.reverting.busy and shown.outcome.get_visible(), timeout=WAIT)
        shown.all.set_active(True)
        self.until_files(shown, [('notes.txt', _('Changed'), '+2 −2', '')])
        self.press(shown.revert_all)
        dialog = self.question(3)
        self.assertEqual(dialog.get_heading(), _('Revert All Changes of This Session?'))
        dialog.emit('response', 'revert')
        self.until_files(shown, [])
        self.assertEqual(self.read('notes.txt'), NOTES)
        pump_until(lambda: self.lines(tab.timeline) == [], timeout=WAIT)

    def test_each_reason_a_file_is_not_shown_is_said_and_one_left_out_is_asked_for_by_its_path(self):
        self.write('.env', 'TOKEN=abc\n')
        window, _first = self.window()
        with patch.object(engine_changes, 'ANSWER_BYTES', 150):
            tab = self.start(window, edit('notes.txt', 'two', 'TWO'), write('a.txt', 'a\n' * 20), write('z.txt', 'zed\n'),
                             answer('Done.'))
            task_id = self.ended(tab)['id']
            tab.rows.open_changes(task_id)
            shown = self.shown(tab.rows)
            left = [index for index, entry in enumerate(shown.answer['files']) if entry.get('notCompared') == 'answer']
            self.assertTrue(left)
            self.pick(shown, left[-1])
            pump_until(lambda: shown.diff.text()[-1:] == ['+zed'], timeout=WAIT)
        self.assertFalse(shown.nothing.get_visible())
        # Each other reason, as the engine gives it.
        real = self.runtime.engine.diff_changes
        for reason, words in (('binary', 'Not shown: not a text file'), ('large', 'Not shown: larger than 1 MiB'),
                              ('slow', 'Not shown: it took too long to compare'),
                              ('lost', 'Not shown: what it held is no longer kept'),
                              ('guarded', 'Not shown: the file may hold secrets')):
            def told(params, reason=reason):
                found = real(params)
                for entry in found['files']:
                    entry.pop('diff', None)
                    entry['notCompared'] = reason
                return found
            with self.subTest(reason=reason), patch.object(shown.reading.engine.current, 'diff_changes', told):
                shown.reading.put_back()
                pump_until(lambda: self.still(shown) and shown.nothing.get_text() == _(words), timeout=WAIT)
                self.assertFalse(shown.scrolled.get_visible())
                self.assertEqual(shown.diff.text(), [])

    def test_the_window_follows_a_run_at_work_with_revert_off_and_keeps_the_file_chosen(self):
        window, _first = self.window()
        self.write('.env', 'TOKEN=abc\n')
        tab = self.start(window, edit('notes.txt', 'two', 'TWO'), edit('.env', 'abc', 'xyz'), write('a.txt', 'a\n'),
                         answer('Done.'))
        # The run waits for an answer about the second file: its first change is there to see, and no line yet.
        self.reach(tab, rec.AUTH_REQUIRED)
        pump_until(lambda: tab.side.counts['changes'].get_text() == '1', timeout=WAIT)
        self.assertEqual(self.lines(tab.timeline), [])
        # Its button in the side pane (WP-414) opens the panel, and that the window.
        self.click(tab.side.buttons['changes'])
        pump_until(tab.changes_panel.open_button.get_sensitive, timeout=WAIT)
        self.click(tab.changes_panel.open_button)
        shown = self.shown(tab.rows)
        self.until_files(shown, [('notes.txt', _('Changed'), '+1 −1', '')])
        for button in (shown.revert, shown.revert_all):
            self.assertFalse(button.get_sensitive())
            self.assertEqual(button.get_tooltip_text(), LIVE)
        FolderCase.press(self, AgentCase.question(self, tab).large, 'Allow Once')
        self.ended(tab)
        pump_until(lambda: self.still(shown) and len(shown.rows_shown()) == 3, timeout=WAIT)
        self.assertEqual(shown.files.get_selected_row().name.get_text(), 'notes.txt')
        pump_until(shown.revert_all.get_sensitive, timeout=WAIT)
        pump_until(lambda: tab.side.counts['changes'].get_text() == '3', timeout=WAIT)
        # The file that may hold secrets shows its name and no line of it.
        names = [row.name.get_text() for row in shown.rows_shown()]
        self.pick(shown, names.index('.env'))
        self.assertEqual(shown.nothing.get_text(), _('Not shown: the file may hold secrets'))
        self.assertEqual(shown.diff.text(), [])

    def test_what_is_put_back_elsewhere_is_seen_here(self):
        window, _first = self.window()
        tab, first, _second = self.two_runs(window)
        shown = self.open(tab, first, '2 files changed, 3 lines added, 1 removed')
        # As another window's or the terminal's call is: this view is told by the notice alone.
        self.runtime.engine.inner.revert_changes({'runId': first, 'path': os.path.join(self.work, 'a.txt')})
        self.until_files(shown, [('notes.txt', _('Changed'), '+1 −1', '')])
        self.line(tab.timeline, first, '1 file changed, 1 line added, 1 removed')
        pump_until(lambda: [change['reverted'] for change in tab.rows.reverting.of_run(first)] == [False, True], timeout=WAIT)

    def test_the_keyboard_reaches_each_file_and_each_changed_place(self):
        self.write('long.txt', ''.join(f'line {number}\n' for number in range(200)))
        window, _first = self.window()
        tab = self.start(window, edit('long.txt', 'line 10\n', 'LINE 10\n'), edit('long.txt', 'line 100\n', 'LINE 100\n'),
                         edit('long.txt', 'line 190\n', 'LINE 190\n'), write('a.txt', 'a\n'), answer('Done.'))
        shown = self.open(tab, self.ended(tab)['id'], '2 files changed, 4 lines added, 3 removed')
        rows = shown.rows_shown()
        self.assertTrue(all(row.get_focusable() and row.get_selectable() for row in rows))
        rows[0].grab_focus()
        self.assertIs(shown.files.get_focus_child(), rows[0])
        shown.files.emit('move-cursor', Gtk.MovementStep.DISPLAY_LINES, 1, False, False)
        pump_until(lambda: shown.name.get_text() == 'a.txt', timeout=WAIT)
        shown.files.emit('move-cursor', Gtk.MovementStep.DISPLAY_LINES, -1, False, False)
        pump_until(lambda: shown.name.get_text() == 'long.txt', timeout=WAIT)
        self.assertEqual(len(shown.diff.hunks), 3)
        self.assertFalse(shown.previous.get_sensitive())
        for number in (1, 2, 3):
            self.press(shown.next)
            self.assertEqual(shown.place.get_text(), _('Change {n} of {count}').format(n=number, count=3))
            self.assertEqual(shown.diff.marked, shown.diff.hunks[number - 1])
        self.assertFalse(shown.next.get_sensitive())
        # The keys do as the buttons do.
        keys = {shortcut.get_trigger().to_string(): shortcut.get_action() for controller in shown.observe_controllers()
                if isinstance(controller, Gtk.ShortcutController)
                for shortcut in controller if isinstance(shortcut.get_action(), Gtk.CallbackAction)}
        keys[Gtk.ShortcutTrigger.parse_string(changes_window.PREVIOUS_KEYS).to_string()].activate(
            Gtk.ShortcutActionFlags.EXCLUSIVE, shown, None)
        self.assertEqual(shown.place.get_text(), _('Change {n} of {count}').format(n=2, count=3))


@unittest.skipUnless(DISPLAY and GIT, 'needs a display and git')
class OutsideShownTests(Shown, FolderCase):
    """What commands changed: named in a repository, said not to be followed elsewhere, said not to be known where the
    repository was not read. The repository is `test_os_steps.UncommittedTests`'."""

    def setUp(self):
        super().setUp()
        self.runtime.engine.containment = BY_RULE

    def test_what_commands_changed_is_said_in_its_three_forms(self):
        window, _first = self.window()
        tab = self.start(window, edit('notes.txt', 'two', 'TWO'), answer('Done.'))
        task_id = self.ended(tab)['id']
        tab.rows.open_changes(task_id)
        shown = self.shown(tab.rows)
        self.assertFalse(shown.outside.get_visible())
        real = self.runtime.engine.diff_changes
        made_by = _('Changed by a command, by git or by something else')
        for outside, whole, said, total in (
                ({'paths': [os.path.join(self.work, 'x.txt')], 'more': 2, 'words': 'by'}, False,
                 [made_by, 'x.txt', '2 more', _('Tureen cannot tell who changed these files.')],
                 '1 file changed, 1 line added, 1 removed, 3 more by commands or git'),
                ({'followed': False}, False, [_('Commands ran in this run. What they changed is not followed.')],
                 '1 file changed, 1 line added, 1 removed'),
                ({'unread': True}, True, [_('The git repository could not be read, or not in time: what commands or git '
                                            'changed there is not known.')], '1 file changed, 1 line added, 1 removed')):
            with self.subTest(outside=outside), patch.object(
                    shown.reading.engine.current, 'diff_changes', lambda params, outside=outside: {**real(params), 'outside': outside}):
                shown.reading.put_back()
                pump_until(lambda: self.still(shown) and shown.outside_shown() == said, timeout=WAIT)
                self.assertEqual(shown.totals.get_text(), total)


@unittest.skipUnless(DISPLAY and GIT, 'needs a display and git')
class ShellLineTests(Shown, test_os_steps.UncommittedTests):
    """A run in a repository whose shell alone changed a file has a line of it."""

    test_a_run_in_a_repository_with_uncommitted_changes_is_warned_once_and_a_clean_one_not = None  # its own module's

    def test_a_run_whose_command_alone_changed_a_file_has_a_line_and_names_it(self):
        self.runtime.engine.containment = BY_RULE
        window, _first = self.window()
        tab = self.start(window, calls(made('shell', command='echo x > made.txt')), answer('Done.'))
        self.reach(tab, rec.AUTH_REQUIRED, *rec.TERMINAL)
        if self.reach(tab, rec.AUTH_REQUIRED, *rec.TERMINAL)['status']['state'] == rec.AUTH_REQUIRED:
            FolderCase.press(self, AgentCase.question(self, tab).large, 'Allow Once')
        task_id = self.ended(tab)['id']
        self.click(self.line(tab.timeline, task_id, '1 file changed by commands or git').show_button)
        shown = self.shown(tab.rows)
        self.assertEqual(shown.outside_shown(), [
            _('Changed by a command, by git or by something else'), 'made.txt',
            _('Tureen cannot tell who changed these files.')])
        self.assertEqual([run_id for run_id, _words in shown.choice.listed], [task_id])
        self.assertFalse(shown.revert_all.get_sensitive())


@unittest.skipUnless(DISPLAY, 'GTK tests require a display')
class ActivityChangesTests(Shown, test_os_steps.ActivityStepTests):
    test_a_command_s_run_shows_the_same_steps = None  # its own module's

    def test_the_activity_window_s_page_has_the_line_and_its_window_puts_back(self):
        self.chat.side_effect = script(edit('notes.txt', 'two', 'TWO'), answer('Done.'))
        session = self.command(agent_params('Tidy the notes.', rec.target(self.host['id'], 'test'), folder=self.work))
        window, _first = self.window()
        page = self.page(self.activity(window), session)
        task_id = page.timeline.session.ordered()[-1].task_id
        self.click(self.line(page.timeline, task_id, '1 file changed, 1 line added, 1 removed').show_button)
        shown = self.shown(page.rows)
        self.assertEqual(self.files(shown), [('notes.txt', _('Changed'), '+1 −1', '')])
        pump_until(shown.revert.get_sensitive, timeout=WAIT)
        shown.revert.emit('clicked')
        pump_until(lambda: len(self.presented) == 1, timeout=WAIT)
        self.presented[0].emit('response', 'revert')
        self.until_files(shown, [])
        with open(os.path.join(self.work, 'notes.txt'), encoding='utf-8') as stream:
            self.assertEqual(stream.read(), NOTES)
        pump_until(lambda: self.lines(page.timeline) == [], timeout=WAIT)
        page.close()
        self.assertTrue(shown.closed)


@unittest.skipUnless(DISPLAY, 'GTK tests require a display')
class DiffListTests(unittest.TestCase):
    def test_a_long_diff_is_drawn_in_part_and_keeps_its_place_as_it_changes(self):
        diff = json_view.DiffList()
        window = Gtk.Window(child=Gtk.ScrolledWindow(child=diff), default_width=400, default_height=300)
        self.addCleanup(window.destroy)
        head = ['--- a', '+++ a', '@@ -1,2 +1,20000 @@']
        lines = [*head, *(f'+line {number}' for number in range(20000)), '@@ -9 +20010 @@', '-old\u202e', '+' + 'x' * 5000]
        diff.show_diff('\n'.join(lines))
        window.present()
        pump_until(lambda: diff.drawn(), timeout=WAIT)
        self.assertLess(len(diff.drawn()), 1000)
        self.assertEqual(diff.hunks, [2, 20003])
        diff.mark(diff.hunks[1])
        pump_until(lambda: any(text == lines[20003] for text, _style, _name in diff.drawn()), timeout=WAIT)
        pump_until(lambda: any('U+202E' in text for text, _style, _name in diff.drawn()), timeout=WAIT)
        pump_until(lambda: diff.get_parent().get_vadjustment().get_value() > 0, timeout=WAIT)
        value = diff.get_parent().get_vadjustment().get_value()
        # More at its end: the lines before are left alone, and the view where it was.
        diff.show_diff('\n'.join([*lines, '+more']))
        self.assertEqual(diff.text()[-1], '+more')
        pump_until(lambda: diff.drawn(), timeout=WAIT)
        self.assertGreater(diff.get_parent().get_vadjustment().get_value(), value / 2)
        self.assertEqual(json_view.shown_line('+' + 'x' * 5000), '+' + 'x' * 3999 + '… (1001 more characters)')


if __name__ == '__main__':
    unittest.main()
