"""Other sessions in the window where their work meets this one's (step 23, WP-440, `widgets.other_sessions`), from a real
window over a real engine, the host's chat scripted (no model is called), in folders the test made (`test_os_steps`): the
step of a `write` that was refused since the file is not what its agent last saw, in each of its forms, with the other
session's title as it is now and Show; a file commands changed that another session changed too, in the Changes panel and
window; and the line under the task while other sessions have an unfinished run in the same folder, as their runs begin and end. Needs a
display."""
from gettext import gettext as _
import os
import threading
import unittest
from unittest.mock import patch

from gi.repository import Gdk, Gtk

from src import run_words
from src.agent.request import send_params as agent_params
from src.engine import events as ev
from src.engine import records as rec
from src.tools import os_write, types
from src.widgets import other_sessions
from src.widgets.tool_view import file_result
from test_changes_window import Shown, edit, write
from test_agent_view import made
from test_chat_view import answer, calls, script
from test_os_steps import FolderCase, texts
from test_ui import pump_until

WAIT = 15
TITLE = 'Tidy <b>&amp; "all"'


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class OtherSessionsTests(Shown, FolderCase):
    def setUp(self):
        super().setUp()
        self.opens = []
        opening = patch.object(other_sessions, 'open_session', self.opens.append)
        opening.start()
        self.addCleanup(opening.stop)

    def held(self, reply):
        """A reply held until the test lets it go, by the event returned with it."""
        go = threading.Event()
        self.addCleanup(go.set)

        def held(**kwargs):
            if not go.wait(WAIT * 4):
                raise RuntimeError('the run was never let go')
            return reply(**kwargs)
        return held, go

    def folder(self, name):
        """A folder beside the working one, or inside it or over it, granted."""
        path = os.path.normpath(os.path.join(self.work, name))
        os.makedirs(path, exist_ok=True)
        if path not in [each['path'] for each in self.storage.db.folders.folders()]:
            self.storage.db.folders.add(path, trust='trusted')
        return path

    def other(self, folder, title, *replies):
        """A command's run in another session, at work in `folder`: its session, and what lets it end."""
        last, go = self.held(answer('Done.'))
        before = self.chat.call_count
        self.chat.side_effect = script(*replies, last)
        host = self.storage.get_all_hosts()[0]
        task = self.runtime.engine.inner.send(agent_params('Work.', rec.target(host['id'], 'test'), folder=folder), 'cli')
        self.titled(task['contextId'], title)
        # The script is this run's own once it is held at its last reply.
        pump_until(lambda: self.chat.call_count == before + len(replies) + 1 and self.state(task) == rec.WORKING, timeout=WAIT)

        def end():
            go.set()
            pump_until(lambda: self.state(task) in rec.TERMINAL, timeout=WAIT)
            self.assertEqual(self.state(task), rec.COMPLETED)
        return task['contextId'], end

    def state(self, task):
        return self.runtime.engine.get_task({'id': task['id']})['status']['state']

    def titled(self, session, title):
        self.runtime.engine.update_session({'contextId': session, 'title': title})

    def says(self, line, words, buttons=()):
        """That the tab's line says `words` with those buttons; '' for no line."""
        pump_until(lambda: line.still() and line.get_visible() == bool(words) and (not words or (
            line.label.get_text() == words and line.label.get_mapped()
            and [button for button in (line.show_button, line.all_button) if button.get_visible()] == list(buttons))),
            timeout=WAIT)

    def tab(self, window, folder=None):
        """A new agent's tab in the working folder, nothing run."""
        tab = self.opened(window.new_agent_tab())
        self.choose(tab, folder or self.work)
        return tab

    def choose(self, tab, folder):
        """The folder chosen through the stood-in dialog, granted already."""
        tab.folders.granting.chooser = lambda _widget, chosen: chosen(folder)
        tab.folders.granting.choose()
        pump_until(lambda: tab._folder == folder, timeout=WAIT)

    # The step.

    def test_a_write_over_a_file_another_session_changed_names_it_as_it_is_called_now(self):
        window, _first = self.window()
        late, go = self.held(write('notes.txt', 'mine\n'))
        tab = self.start(window, calls(made('read', path='notes.txt')), late)
        pump_until(lambda: self.chat.call_count == 2, timeout=WAIT)
        session, end = self.other(self.work, 'Before', edit('notes.txt', 'two', 'TWO'))
        pump_until(lambda: self.read('notes.txt') == 'one\nTWO\nthree\n', timeout=WAIT)
        end()
        self.titled(session, TITLE)
        self.chat.side_effect = answer('Stopped.')
        go.set()
        self.ended(tab)
        self.assertEqual(self.read('notes.txt'), 'one\nTWO\nthree\n')
        step = self.step(tab, 'write')
        words = _('“{session}” changed the file since this agent read it. Nothing was written.')
        line = self.line_of(tab, step, words.format(session=TITLE))
        self.assertFalse(line.label.get_use_markup())
        self.click(line.show_button)
        self.assertEqual(self.opens, [session])
        # The words the model read stand as they were.
        self.assertTrue(any(os_write.STALE_WORDS[os_write.SESSION].format(path=os.path.join(self.work, 'notes.txt')) in text
                            for text in texts(step)), texts(step))
        # Read again from the store, after the other session was deleted, the step names none.
        own = tab.strategy.chat_id
        self.runtime.engine.delete_session({'contextId': session})
        self.close_agent(tab)
        tab = self.reopen(window, own)
        line = self.line_of(tab, self.step(tab, 'write'),
                            _('Another session changed the file since this agent read it. Nothing was written.'))
        self.assertFalse(line.show_button.get_visible())

    def line_of(self, tab, step, words):
        """The line under a step, its result opened, once it says `words`."""
        for expander in self.kinds(step, Gtk.Expander):
            expander.set_expanded(True)

        def found():
            return next((line for line in self.kinds(step, other_sessions.SessionLine)
                         if line.get_mapped() and line.get_text() == words), None)
        pump_until(lambda: found() is not None and self.context.services.idle, timeout=WAIT)
        return found()

    @staticmethod
    def kinds(widget, kind):
        found, left = [], [widget]
        while left:
            at = left.pop()
            if isinstance(at, kind):
                found.append(at)
            child = at.get_first_child()
            while child is not None:
                left.append(child)
                child = child.get_next_sibling()
        return found

    def test_each_reason_a_file_is_not_what_was_seen_has_its_words_and_the_title_is_read_each_time_it_is_shown(self):
        self.assertEqual((run_words.STALE, run_words.STALE_WHY), (types.STALE, (
            os_write.AGENT, os_write.SESSION, os_write.CHANGED, os_write.DELETED, os_write.MADE)))
        titles, asked = {'one': 'One'}, []

        class Engine:
            @staticmethod
            def get_session(params):
                asked.append(params['contextId'])
                title = titles.get(params['contextId'])
                return {'title': title} if title is not None else None
        names = other_sessions.SessionNames(Engine, lambda work, then: then(work(), None))
        holder = Gtk.Window(default_width=360, default_height=200)
        self.addCleanup(holder.destroy)
        holder.present()

        def drawn(why, **more):
            stale = {'path': '/w/a.txt', 'why': why, **more}
            box = file_result({'name': 'write', 'ending': 'error', 'result': 'Refused.',
                               'metadata': {ev.TUREEN: {'facts': {'stale': stale}}}}, None, None, names=names)
            holder.set_child(box)
            line = box.get_first_child()
            self.assertIsInstance(line, other_sessions.SessionLine)
            pump_until(line.label.get_mapped, timeout=WAIT)
            return line
        nothing = ' Nothing was written.'
        for why, more, words in (
                ('agent', {}, 'Another agent of this run changed the file since this agent read it.'),
                ('session', {'contextId': 'one'}, '“One” changed the file since this agent read it.'),
                ('session', {'contextId': 'gone'}, 'Another session changed the file since this agent read it.'),
                ('changed', {}, 'The file changed since this agent read it, and Tureen does not know who changed it.'),
                ('deleted', {}, 'The file was deleted since this agent read it.'),
                ('made', {'contextId': 'one'}, '“One” made a file here since this agent looked.'),
                ('made', {'contextId': 'gone'}, 'Another session made a file here since this agent looked.'),
                ('made', {}, 'A file was made here since this agent looked.')):
            with self.subTest(why=why, more=more):
                line = drawn(why, **more)
                self.assertEqual(line.get_text(), words + nothing)
                self.assertEqual(line.show_button.get_visible(), more.get('contextId') == 'one')
        # A title changed since is the new one the next time the line comes into view.
        line = drawn('session', contextId='one')
        titles['one'] = 'W' * 300
        before = len(asked)
        box = line.get_parent()
        holder.set_child(None)
        holder.set_child(box)
        pump_until(lambda: len(asked) == before + 1 and 'WWW' in line.get_text() and line.show_button.get_mapped(), timeout=WAIT)
        self.within(holder, line.show_button)
        # Any other result has no such line.
        box = file_result({'name': 'write', 'ending': 'error', 'result': 'Refused.'}, None, None, names=names)
        self.assertEqual(self.kinds(box, other_sessions.SessionLine), [])

    def within(self, holder, *buttons):
        """That each button is drawn whole in a window 360 pixels wide."""
        def drawn(button):
            found, bounds = button.compute_bounds(holder)
            return (button.get_mapped() and found and bounds.get_width() > 0 and bounds.get_x() >= 0
                    and bounds.get_x() + bounds.get_width() <= holder.get_width())
        pump_until(lambda: holder.get_width() == 360 and all(drawn(button) for button in buttons), timeout=WAIT)

    def test_the_line_of_several_with_long_titles_fits_a_narrow_window(self):
        class Engine:
            @staticmethod
            def folder_workers(params):
                return {'folder': params['folder'], 'sessions': [
                    {'contextId': name, 'title': name * 120, 'folder': params['folder'], 'state': rec.WORKING}
                    for name in 'AB']}
        holder = Gtk.Window(default_width=360, default_height=400)
        self.addCleanup(holder.destroy)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        line = other_sessions.FolderWorkers(Engine, lambda work, then: then(work(), None), box)
        box.append(line)
        holder.set_child(box)
        line.tell('/w', None)
        self.assertEqual(line.reads, 0)
        holder.present()
        self.within(holder, line.show_button, line.all_button)
        self.assertEqual(line.reads, 1)
        line.all_button.popup()
        self.within(holder, *[button for button in self.kinds(line.list, Gtk.Button)])
        line.popover.popdown()

    def test_an_answer_out_of_time_is_not_drawn_a_failure_is_asked_again_and_a_burst_reads_once_more(self):
        held = []  # each read under way, let go by the test

        class Engine:
            @staticmethod
            def folder_workers(_params):
                raise AssertionError('the reads are held')
        holder = Gtk.Window(default_width=360, default_height=400)
        self.addCleanup(holder.destroy)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        line = other_sessions.FolderWorkers(Engine, lambda _work, then: held.append(then), box)
        box.append(line)
        holder.set_child(box)
        holder.present()
        pump_until(box.get_mapped, timeout=WAIT)

        def found(folder, *sessions):
            return {'folder': folder, 'sessions': [{'contextId': name, 'title': name, 'folder': folder, 'state': state}
                                                   for name, state in sessions]}
        one, two = ('One', rec.WORKING), ('Two', rec.WORKING)
        said = '“One” has an unfinished run in this folder.'
        # The folder is changed as the first is read: its answer is not drawn, the second's is.
        line.tell('/a', None)
        line.tell('/b', None)
        self.assertEqual((line.reads, len(held)), (1, 1))
        held.pop()(found('/a', two), None)
        self.assertEqual((line.sessions, line.get_visible(), line.reads), ([], False, 2))
        held.pop()(found('/b', one), None)
        self.assertEqual((line.label.get_text(), line.get_visible()), (said, True))
        # However often runs move during a read, one more is made after it.
        for _time in range(5):
            line.moved()
        self.assertEqual((line.reads, len(held)), (3, 1))
        held.pop()(found('/b', one, two), None)
        self.assertEqual((line.reads, len(held)), (4, 1))
        # A state alone that changed leaves the list as it is.
        rows = line.list.get_first_child(), line.list.get_last_child()
        self.assertIsNot(rows[0], rows[1])
        held.pop()(found('/b', ('One', rec.INPUT_REQUIRED), two), None)
        self.assertEqual((line.list.get_first_child(), line.list.get_last_child()), rows)
        self.assertEqual((line.reads, held), (4, []))
        # A read that failed leaves the line, and is not made again until a run moves.
        line.moved()
        held.pop()(None, RuntimeError('lost'))
        self.assertEqual((line.reads, held, len(line.sessions), line.get_visible()), (5, [], 2, True))
        line.moved()
        self.assertEqual(line.reads, 6)
        held.pop()(found('/b', one), None)
        self.assertEqual(line.label.get_text(), said)
        # Closed with its tab, nothing is drawn or read.
        line.moved()
        line.close()
        held.pop()(found('/b', one), None)
        line.moved()
        self.assertEqual((line.sessions, line.get_visible(), line.reads, held), ([], False, 7, []))

    # What commands changed.

    def test_the_same_answer_read_again_leaves_the_lines_as_they_are_and_reads_no_title(self):
        window, _first = self.window()
        tab = self.start(window, edit('notes.txt', 'two', 'TWO'), answer('Done.'))
        self.ended(tab)
        own = tab.strategy.chat_id
        outside = {'paths': [os.path.join(self.work, 'x.txt')], 'more': 0, 'words': 'by'}
        real = self.runtime.engine.diff_changes

        def told(params):
            return {**real(params), 'outside': {**outside, 'changedBy': [
                {'path': outside['paths'][0], 'contextId': own, 'runId': 'r'}]}}
        with patch.object(tab.engine.current, 'diff_changes', told):
            self.click(tab.side.buttons['changes'])
            panel = tab.changes_panel
            pump_until(lambda: panel.reading.still() and len(panel.outside_shown()) == 3 and next(iter(self.kinds(
                panel.outside, other_sessions.SessionLine))).show_button.get_mapped(), timeout=WAIT)

            def lines():
                return self.kinds(panel.outside, Gtk.Widget)
            before, titles = lines(), tab.rows.names.reads
            for _time in range(2):
                reads = panel.reading.reads
                panel.reading.put_back()
                pump_until(lambda: panel.reading.reads > reads and panel.reading.still()
                           and self.context.services.idle, timeout=WAIT)
            self.assertEqual((lines(), tab.rows.names.reads), (before, titles))
            # A file more is drawn.
            outside['more'] = 1
            panel.reading.put_back()
            pump_until(lambda: panel.reading.still() and len(panel.outside_shown()) == 5, timeout=WAIT)

    def test_a_file_another_session_changed_too_names_it_in_the_panel_and_the_window_and_one_line_says_the_rest(self):
        window, _first = self.window()
        tab = self.start(window, edit('notes.txt', 'two', 'TWO'), answer('Done.'))
        run = self.ended(tab)['id']
        session, end = self.other(self.work, TITLE)
        end()
        paths = [os.path.join(self.work, name) for name in ('x.txt', 'y.txt', 'z.txt')]
        named = [{'path': paths[0], 'contextId': session, 'runId': 'r'}, {'path': paths[1], 'contextId': 'gone', 'runId': 'r'}]
        outside = {'paths': paths, 'more': 0, 'words': 'by', 'changedBy': named}
        real = self.runtime.engine.diff_changes
        heading = _('Changed by a command, by git or by something else')
        said = [heading, 'x.txt', _('Also changed by “{session}”').format(session=TITLE), 'y.txt',
                _('Also changed by another session'), 'z.txt',
                _('Where no session is named, Tureen cannot tell who changed the file.')]
        with patch.object(tab.engine.current, 'diff_changes', lambda params: {**real(params), 'outside': outside}):
            self.click(tab.side.buttons['changes'])
            panel = tab.changes_panel
            pump_until(lambda: panel.outside_shown() == said, timeout=WAIT)
            lines = self.kinds(panel.outside, other_sessions.SessionLine)
            self.assertEqual(sorted(line.show_button.get_visible() for line in lines), [False, True])
            self.click(next(line.show_button for line in lines if line.show_button.get_visible()))
            tab.rows.open_changes(run)
            shown = self.shown(tab.rows)
            pump_until(lambda: self.still(shown) and shown.outside_shown() == said, timeout=WAIT)
            self.click(next(line.show_button for line in self.kinds(shown.outside, other_sessions.SessionLine)
                            if line.show_button.get_visible()))
            self.assertEqual(self.opens, [session, session])
            # Where each has a session, nothing is said of the rest.
            outside['paths'] = paths[:1]
            shown.reading.put_back()
            pump_until(lambda: self.still(shown) and shown.outside_shown() == said[:3], timeout=WAIT)

    # The line in the tab.

    def test_the_line_comes_as_another_session_s_run_begins_and_goes_as_it_ends_and_stops_nothing(self):
        window, _first = self.window()
        tab = self.tab(window)
        line = tab.workers
        self.says(line, '')
        tab.chat_input.entry.restore_draft('Tidy.')
        tab.draft.changed()
        pump_until(tab.run_button.get_sensitive, timeout=WAIT)
        session, end = self.other(self.work, TITLE)
        self.says(line, _('“{session}” has an unfinished run in this folder.').format(session=TITLE), [line.show_button])
        self.assertFalse(line.label.get_use_markup())
        self.assertTrue(tab.run_button.get_sensitive())
        self.assertLessEqual(line.measure(Gtk.Orientation.HORIZONTAL, -1).minimum, 300)
        self.click(line.show_button)
        self.assertEqual(self.opens, [session])
        # Its title changed is told as it is now.
        self.titled(session, 'Renamed')
        self.says(line, _('“{session}” has an unfinished run in this folder.').format(session='Renamed'), [line.show_button])
        # Folded with the lower part, and there again with it.
        self.click(tab.fold_button)
        self.says(line, '')
        self.click(tab.fold_button)
        self.says(line, _('“{session}” has an unfinished run in this folder.').format(session='Renamed'), [line.show_button])
        end()
        self.says(line, '')

    def test_a_folder_inside_another_is_told_both_ways_and_the_line_follows_the_folder_chosen(self):
        inner, beside = self.folder('inner'), self.folder('../beside')
        window, _first = self.window()
        tab = self.tab(window)
        line = tab.workers
        _session, end_inner = self.other(inner, 'Inside')
        inside = _('“{session}” has an unfinished run in a folder inside this one.').format(session='Inside')
        self.says(line, inside, [line.show_button])
        self.choose(tab, beside)
        self.says(line, '')
        self.choose(tab, inner)
        self.says(line, _('“{session}” has an unfinished run in this folder.').format(session='Inside'), [line.show_button])
        end_inner()
        _session, end = self.other(self.work, 'Around')
        self.says(line, _('“{session}” has an unfinished run in a folder that holds this one.').format(session='Around'),
                  [line.show_button])
        end()
        self.says(line, '')

    def test_two_others_are_counted_and_listed_each_with_its_own_show(self):
        inner = self.folder('inner')
        window, _first = self.window()
        tab = self.tab(window)
        line = tab.workers
        nested, end_nested = self.other(inner, 'Inside')
        first, end_first = self.other(self.work, 'First')
        self.says(line, '2 other sessions have unfinished runs in this folder, in one inside it or in one that holds it: “First” and '
                  '1 more.', [line.show_button, line.all_button])
        listed = [row for row in self.kinds(line.list, Gtk.Label) if row.get_parent().get_parent() is line.list]
        self.assertEqual(sorted(label.get_text() for label in listed), sorted([
            _('“{session}” has an unfinished run in this folder.').format(session='First'),
            _('“{session}” has an unfinished run in a folder inside this one.').format(session='Inside')]))
        self.click(line.show_button)
        self.click(line.list.get_last_child().get_last_child())
        self.assertEqual(self.opens, [first, nested])
        end_nested()
        self.says(line, _('“{session}” has an unfinished run in this folder.').format(session='First'), [line.show_button])
        second, end_second = self.other(self.work, 'Second')
        self.says(line, '2 other sessions have unfinished runs in this folder: “First” and 1 more.', [line.show_button, line.all_button])
        end_first()
        end_second()
        self.says(line, '')

    def test_a_tab_with_no_folder_asks_nothing_one_out_of_view_waits_and_a_session_s_own_run_is_not_another(self):
        window, _first = self.window()
        bare = self.opened(window.new_agent_tab())
        tab = self.tab(window)
        pump_until(lambda: not bare.get_mapped() and tab.workers.still(), timeout=WAIT)
        reads = tab.workers.reads
        self.assertGreaterEqual(reads, 1)
        # Its own run, held at work, is never told, from the message sent on.
        last, go = self.held(answer('Done.'))
        told = []
        drawing = tab.workers._draw
        tab.workers._draw = lambda sessions, folder: (told.extend(sessions), drawing(sessions, folder))
        self.begin(tab, 'Tidy.', last)
        self.status(tab, 'running')
        pump_until(lambda: tab.workers._key == (self.work, tab.strategy.chat_id) and tab.workers.still()
                   and tab.workers.reads > reads, timeout=WAIT)
        # Out of view it does not ask, and as it comes back it does, once.
        section = window.section_of(tab)
        section.tab_view.set_selected_page(section.tab_view.get_page(bare))
        pump_until(lambda: bare.get_mapped() and not tab.get_mapped() and tab.workers.still(), timeout=WAIT)
        reads = tab.workers.reads
        go.set()
        pump_until(lambda: self.runtime.engine.get_task({'id': tab._newest().task_id})['status']['state'] in rec.TERMINAL
                   and tab.workers._stale, timeout=WAIT)
        self.assertEqual((tab.workers.reads, bare.workers.reads), (reads, 0))
        section.tab_view.set_selected_page(section.tab_view.get_page(tab))
        pump_until(lambda: tab.workers.reads > reads and tab.workers.still(), timeout=WAIT)
        self.settled(tab)
        self.assertEqual(told, [])

    def test_a_recipe_s_tab_that_works_in_a_folder_has_the_line_too(self):
        window, _first = self.window()
        host = self.storage.get_all_hosts()[0]
        self.runtime.engine.put_recipe({'document': {
            'format': 1, 'name': 'Tidy', 'preset': 'agent', 'prompt': 'Tidy.',
            'roles': {'orchestrator': {'hostId': host['id'], 'model': 'test'}}}})
        def item():
            return next((each for each in window.recipes.items.values() if each.get_title() == 'Tidy'), None)
        pump_until(lambda: item() is not None and window.recipes.section.get_sidebar() is not None, timeout=WAIT)
        before = set(window.tabs())
        window._open_history_item(item())
        pump_until(lambda: len(set(window.tabs()) - before) == 1, timeout=WAIT)
        tab, = set(window.tabs()) - before
        self.agents.append(tab)
        pump_until(lambda: tab.folders.loaded and tab.folders.get_mapped() and self.context.services.idle, timeout=WAIT)
        self.assertEqual(tab.workers.reads, 0)
        self.choose(tab, self.work)
        _session, end = self.other(self.work, 'First')
        self.says(tab.workers, _('“{session}” has an unfinished run in this folder.').format(session='First'),
                  [tab.workers.show_button])
        end()
        self.says(tab.workers, '')


if __name__ == '__main__':
    unittest.main()
