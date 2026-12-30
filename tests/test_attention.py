"""What waits and what works, in the window's header (step 23, WP-435, `widgets.attention`), from a real window over a real
engine, the host's chat scripted (no model is called): the button's numbers, its dot and its words, in a wide window and a
narrow one, and the width the header needs with it; the list, wherever its sessions are, a command's and an outside client's
among them, and what its buttons open; and how it follows the runs. Needs a display."""
from functools import partial
from gettext import gettext as _
import threading
import time
import unittest
from unittest.mock import patch

from gi.repository import Adw, Gdk, Gtk

import test_activity_window
from src import session_states
from src.agent.request import send_params as agent_params
from src.engine import names
from src.engine import records as rec
from src.providers import ProviderError
from src.widgets import attention as attention_module
from src.widgets import other_sessions
from src.widgets.attention import LIST_WIDTH, attention_words, nothing_words
from test_agent_view import AgentCase
from test_chat_view import find, script
from test_session_state_views import Held
from test_ui import pump_until

WAIT = 15
WAITING, PAUSED, WORKING, QUEUED, FAILED, FINISHED = names.SESSION_STATES
MARKUP = '<b>&amp; “all”</b>'
HORIZONTAL = Gtk.Orientation.HORIZONTAL


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class AttentionTests(Held, AgentCase):
    # A command's run and an outside client's that wait for the window, as the Activity window's tests make them.
    command_client = test_activity_window.ActivityTests.command_client
    waiting_command = test_activity_window.ActivityTests.waiting_command
    mcp_client = test_activity_window.ActivityTests.mcp_client
    waiting_session = test_activity_window.ActivityTests.waiting_session
    question = test_activity_window.ActivityTests.question

    def setUp(self):
        super().setUp()
        self.host = self.storage.get_all_hosts()[0]
        self.addCleanup(self.forget_rows)

    # Helpers.

    def put(self, **fields):
        return self.runtime.engine.put_project(fields)['project']['id']

    def told(self):
        """The engine says that sessions changed, after rows were written behind it."""
        self.runtime.engine._sessions_changed(['none'])

    def ended(self, *sessions):
        """The runs of those sessions are stopped, written as they stand; the engine says that sessions changed."""
        with self.storage.db._get_conn() as conn:
            for session in sessions:
                conn.execute('UPDATE runs SET state=?, finished_at=? WHERE session_id=?', (rec.CANCELED, time.time(), session))
            conn.commit()
        self.told()

    def forget_rows(self):
        """The runs written as they stand (`row`) are no tasks of the engine's, which the end of a test asks it for."""
        with self.storage.db._get_conn() as conn:
            conn.execute("DELETE FROM run_events WHERE stretch_id IN (SELECT id FROM runs WHERE request='{}')")
            conn.execute("DELETE FROM runs WHERE request='{}'")
            conn.commit()

    def titled(self, session, title):
        self.runtime.engine.update_session({'contextId': session, 'title': title})

    def shown(self, size=None):
        """A window and the button in its header; what the list opens is opened in it, as the application does."""
        self.context.directory.load()
        window, _tab = self.window()
        if size is not None:
            self.resize(window, size)
        opening = patch.object(other_sessions, 'open_session', window.open_session)
        opening.start()
        self.addCleanup(opening.stop)
        self.addCleanup(self.close_activity, window)
        return window, window.attention

    def resize(self, window, width):
        """The window `width` wide, whatever its frame takes: X11 gives it less than it asks by that."""
        height = window.get_size_request().height
        window.set_size_request(width, height)
        window.set_default_size(width, 700)
        pump_until(lambda: window.get_width() > 0 and window.get_height() > 0, timeout=WAIT)
        until = time.monotonic() + 1
        pump_until(lambda: window.get_width() == width or time.monotonic() > until, timeout=WAIT)
        if window.get_width() < width:
            asked = 2 * width - window.get_width()
            window.set_size_request(asked, height)
            window.set_default_size(asked, 700)
        pump_until(lambda: window.get_width() == width, timeout=WAIT)

    def close_activity(self, window):
        if window.activity is not None:
            window.activity.close()
            pump_until(lambda: self.context.services.idle, timeout=WAIT)

    @staticmethod
    def parts(attention):
        """The list as it is drawn: each heading in view with the sessions under it."""
        found, child = [], attention.list.get_first_child()
        rows = {row: session for session, row in attention.rows.items()}
        while child is not None:
            if child in attention.headings and child.get_visible():
                found.append((child.get_text(), []))
            elif child in rows:
                found[-1][1].append(rows[child])
            child = child.get_next_sibling()
        return found

    def listed(self, attention):
        """The list open, by its button, as the person opens it: its rows are drawn then."""
        if not attention.popover.get_visible():
            self.click(attention.inner)
        pump_until(attention.popover.get_mapped, timeout=WAIT)

    def folded(self, attention):
        attention.popover.popdown()
        pump_until(lambda: not attention.popover.get_visible(), timeout=WAIT)

    def quiet(self, window, attention):
        """Every notice told so far has come, and nothing of the link's or the button's is still to be read."""
        marker = f'marker {time.monotonic()}'
        self.runtime.engine._sessions_changed([marker])
        pump_until(lambda: marker in window.link._sessions, timeout=WAIT)
        pump_until(lambda: not window.link._reload_source and attention.still() and self.context.services.idle, timeout=WAIT)

    def lists(self, attention, *parts):
        self.listed(attention)
        pump_until(lambda: self.parts(attention) == [(heading, list(sessions)) for heading, sessions in parts], timeout=WAIT)

    def says(self, attention, words, face, dot=False):
        """That the button says `words` and has `face`: the numbers in view beside their symbols, '' for a symbol alone."""
        def seen():
            return [count.number.get_text() for count in (attention.waiting, attention.working) if count.get_visible()]
        pump_until(lambda: attention.button.get_tooltip_text() == words and seen() == face, timeout=WAIT)
        self.assertEqual(attention.words, words)
        self.assertTrue(Gtk.test_accessible_has_property(attention.inner, Gtk.AccessibleProperty.DESCRIPTION))
        first = attention.waiting if attention.waiting.get_visible() else attention.working
        self.assertEqual([count.dot.get_visible() for count in (attention.waiting, attention.working) if count.get_visible()],
                         [dot, *[False] * (len(face) - 1)])
        self.assertIs(first.dot.get_visible(), dot)

    def opens(self, attention, session):
        """Open of the session's row pressed: the list closes."""
        self.click(attention.rows[session].open_button)
        pump_until(lambda: not attention.popover.get_visible(), timeout=WAIT)

    # Wherever the session is.

    def test_an_agent_that_waits_is_said_while_images_is_in_view_and_open_leads_to_it(self):
        window, attention = self.shown()
        window.section_stack.set_visible_child_name('images')
        self.says(attention, nothing_words(), [''])
        self.chat.side_effect = script(*test_activity_window.FETCH)
        task = self.runtime.engine.send(agent_params('Fetch it.', rec.target(self.host['id'], 'test'), tools=('kit_network',)))
        session = task['contextId']
        self.says(attention, '1 session waits for you.', ['1'])
        self.assertTrue(attention.button.get_mapped())
        self.assertEqual(window.section_stack.get_visible_child_name(), 'images')
        self.lists(attention, (_('Waiting for You'), [session]))
        self.assertEqual(attention.rows[session].project.get_text(), _('No Project'))
        self.assertTrue(Gtk.test_accessible_has_property(attention.rows[session].open_button, Gtk.AccessibleProperty.LABEL))
        # Nothing is answered from the list: its buttons open, and there is nothing to write in.
        self.assertEqual([button.get_label() for button in find(attention.popover, Gtk.Button)], [_('Open'), _('Show Activity')])
        self.assertEqual(find(attention.popover, Gtk.Editable), [])
        self.opens(attention, session)
        pump_until(lambda: window.session_in_view() == session, timeout=WAIT)
        self.assertEqual(window.section_stack.get_visible_child_name(), 'agents')
        self.agents.append(window.visible_section().tab_view.get_selected_page().get_child())
        self.runtime.engine.cancel_task({'id': task['id']})
        self.says(attention, nothing_words(), [''])

    def test_the_project_used_longest_ago_an_archived_one_and_none_are_named(self):
        projects = [self.put(name=f'Project {number}') for number in range(6)]
        for at, project in enumerate(projects):
            self.row(WAITING if at == 0 else FINISHED, 'agent', project=project, updated=1e9 + at)
        self.runtime.engine.put_project({'id': projects[1], 'archived': True})
        archived, alone = self.row(WAITING, project=projects[1]), self.row(WAITING)
        _window, attention = self.shown()
        self.listed(attention)
        pump_until(lambda: len(attention.rows) == 3, timeout=WAIT)
        self.assertEqual([row.project.get_text() for row in attention.rows.values()],
                         ['Project 0', 'Project 1 (archived)', _('No Project')])
        self.assertEqual(list(attention.rows)[1:], [archived, alone])
        # A project renamed or brought back is named so with nothing else moved.
        self.runtime.engine.put_project({'id': projects[1], 'archived': False, 'name': 'Heron'})
        pump_until(lambda: attention.rows[archived].project.get_text() == 'Heron', timeout=WAIT)

    def test_a_command_s_run_that_waits_leads_to_its_card_in_the_activity_window(self):
        task = self.waiting_command(self.command_client())
        window, attention = self.shown()
        self.says(attention, '1 session waits for you.', ['1'])
        self.lists(attention, (_('Waiting for You'), [task['contextId']]))
        self.opens(attention, task['contextId'])
        self.card(window, task['contextId'])

    def test_an_outside_client_s_call_that_waits_leads_to_its_card_in_the_activity_window(self):
        client = self.mcp_client('Editor')
        client.request('tools/call', {'name': 'kit_network', 'arguments': {'url': 'https://example.org/'}})
        session = self.waiting_session()
        window, attention = self.shown()
        self.lists(attention, (_('Waiting for You'), [session]))
        self.assertEqual(attention.rows[session].title.get_text(), 'MCP: Editor')
        self.opens(attention, session)
        self.card(window, session)

    def card(self, window, session):
        """The Activity window is open at the session, with its question's card."""
        pump_until(lambda: window.activity is not None and window.activity.page is not None
                   and window.activity.page.session_id == session and window.activity.page.timeline.complete, timeout=WAIT)
        large = self.question(window.activity.page).large
        pump_until(lambda: _('Allow Once') in [button.get_label() for button in large.buttons] and large.get_mapped(), timeout=WAIT)

    # What failed.

    def test_a_run_that_fails_has_a_dot_and_words_until_its_tab_was_shown(self):
        window, attention = self.shown()
        self.says(attention, nothing_words(), [''])

        def failing(**kwargs):
            raise ProviderError('The model stopped answering.')
            yield
        self.chat.side_effect = failing
        session = self.runtime.engine.send(self.chat_params())['contextId']
        self.says(attention, nothing_words() + ' 1 run failed and is not read yet.', [''], dot=True)
        self.lists(attention, (_('Failed, Not Read Yet'), [session]))
        self.opens(attention, session)
        pump_until(lambda: window.session_in_view() == session, timeout=WAIT)
        self.tabs.append(window.tab_view.get_selected_page().get_child())
        self.says(attention, nothing_words(), [''])
        self.lists(attention)

    def test_the_words_of_each_count(self):
        self.assertEqual(attention_words(1, 0, 0), '1 session waits for you.')
        self.assertEqual(attention_words(0, 1, 0), '1 session is working or queued.')
        self.assertEqual(attention_words(2, 3, 0), '2 sessions wait for you, 3 are working or queued.')
        self.assertEqual(attention_words(1, 1, 2), '1 session waits for you, 1 is working or queued. 2 runs failed and are not read yet.')
        self.assertEqual(attention_words(0, 0, 9), nothing_words() + ' 9 runs failed and are not read yet.')

    # The parts, and the counts as they come and go.

    def test_working_and_queued_are_listed_in_their_order_and_a_paused_one_is_in_nothing(self):
        paused = self.row(PAUSED)
        _window, attention = self.shown()
        self.says(attention, nothing_words(), [''])
        self.listed(attention)
        self.assertEqual(attention.nothing.get_text(), nothing_words())
        self.assertTrue(attention.nothing.get_visible())
        # Written in another order than they are listed in.
        queued = [self.row(QUEUED) for _at in range(2)]
        working, waits, failed = self.row(WORKING), self.row(WAITING), self.row(FAILED)
        self.told()
        self.lists(attention, (_('Waiting for You'), [waits]), (_('Failed, Not Read Yet'), [failed]),
                   (_('Working'), [working, *queued]))
        self.assertNotIn(paused, attention.rows)
        self.assertFalse(attention.nothing.get_visible() or attention.more.get_visible())
        self.assertEqual([session for session, row in attention.rows.items() if row.queued.get_visible()], queued)
        self.says(attention, '1 session waits for you, 3 are working or queued. 1 run failed and is not read yet.', ['1', '3'], dot=True)

    def test_each_count_comes_and_goes_in_a_wide_window_and_a_narrow_one_has_the_one_that_waits(self):
        window, attention = self.shown(size=900)
        self.assertFalse(attention.narrow)
        switcher, = find(window.header, Adw.ViewSwitcher)

        def titles():
            """Where the titles are, once the header is laid out with the button as it is."""
            pump_until(lambda: attention.button.get_width() == attention.button.measure(HORIZONTAL, -1).natural, timeout=WAIT)
            found, bounds = switcher.compute_bounds(window.header)
            self.assertTrue(found)
            return bounds.get_x(), bounds.get_width()
        self.says(attention, nothing_words(), [''])
        before = titles()
        works = [self.row(WORKING) for _at in range(3)]
        self.told()
        self.says(attention, '3 sessions are working or queued.', ['3'])
        self.assertFalse(attention.waiting.get_visible())
        self.assertEqual(titles(), before)
        waits = [self.row(WAITING) for _at in range(2)]
        self.told()
        self.says(attention, '2 sessions wait for you, 3 are working or queued.', ['2', '3'])
        self.assertEqual(titles(), before)  # they stay where they are as the counts come and go
        self.resize(window, 400)
        pump_until(lambda: attention.narrow, timeout=WAIT)
        self.says(attention, '2 sessions wait for you, 3 are working or queued.', ['2'])
        self.ended(*waits)
        self.says(attention, '3 sessions are working or queued.', [''])
        self.assertFalse(attention.working.get_visible())
        self.resize(window, 900)
        pump_until(lambda: not attention.narrow, timeout=WAIT)
        self.says(attention, '3 sessions are working or queued.', ['3'])
        self.ended(*works)
        self.says(attention, nothing_words(), [''])
        self.assertEqual(titles(), before)

    def test_the_header_fits_the_narrowest_window_with_three_buttons_and_a_number_of_two_digits(self):
        settings = Gtk.Settings.get_default()
        settings.set_property('gtk-decoration-layout', ':minimize,maximize,close')
        self.addCleanup(settings.reset_property, 'gtk-decoration-layout')
        for _at in range(12):
            self.row(WAITING)
        for _at in range(2):
            self.row(WORKING)
        window, attention = self.shown(size=360)
        pump_until(lambda: attention.narrow, timeout=WAIT)
        self.says(attention, '12 sessions wait for you, 2 are working or queued.', ['12'])
        # The three are there, or the figure says nothing.
        controls = [button for each in find(window.header, Gtk.WindowControls) for button in find(each, Gtk.Button)]
        self.assertEqual(len(controls), 3)
        self.assertLessEqual(window.header.measure(HORIZONTAL, -1).minimum, 360)
        pump_until(lambda: window.toast_overlay.get_width() == 360, timeout=WAIT)  # what holds the header, not past the window's edge
        self.assertLessEqual(attention.popover.measure(HORIZONTAL, -1).natural, 360)

    # The list itself.

    def test_more_than_the_engine_gives_is_said_with_how_many(self):
        waits = [self.row(WAITING) for _at in range(2)]
        for state in (FAILED, FAILED, FAILED, WORKING, WORKING, QUEUED):
            self.row(state)
        real = session_states.attention
        for most, words in ((1, '7 more are not listed here.'), (2, '6 more are not listed here.'),
                            (6, '2 more are not listed here.'), (7, '1 more is not listed here.'), (8, '')):
            with self.subTest(most=most), patch.object(session_states, 'attention', partial(real, most=most)):
                _window, attention = self.shown()
                # The button says them all, with its dot where the list has none that failed.
                self.says(attention, '2 sessions wait for you, 3 are working or queued. 3 runs failed and are not read yet.',
                          ['2', '3'], dot=True)
                self.listed(attention)
                pump_until(lambda: len(attention.rows) == most and attention.more.get_text() == words, timeout=WAIT)
                self.assertEqual(attention.more.get_visible(), bool(words))
                below = attention.more.get_next_sibling()
                while below is not None:  # it is under every row
                    self.assertNotIn(below, attention.rows.values())
                    below = below.get_next_sibling()
                self.assertEqual(list(attention.rows)[:2], waits[:most])

    def test_the_rows_are_drawn_as_the_list_opens_and_while_it_is_open_alone(self):
        first = self.row(WAITING)
        window, attention = self.shown()
        self.says(attention, '1 session waits for you.', ['1'])
        self.assertEqual(attention.rows, {})
        self.lists(attention, (_('Waiting for You'), [first]))
        second = self.row(WAITING)
        self.told()
        self.lists(attention, (_('Waiting for You'), [first, second]))
        self.folded(attention)
        third = self.row(WAITING)
        self.told()
        self.says(attention, '3 sessions wait for you.', ['3'])
        self.assertEqual(list(attention.rows), [first, second])
        self.click(attention.inner)
        self.assertEqual(list(attention.rows), [first, second, third])  # at once, before it shows

    def test_a_project_deleted_leaves_its_session_s_row_with_no_project(self):
        project = self.put(name='Heron')
        session = self.row(FAILED, project=project)
        _window, attention = self.shown()
        self.lists(attention, (_('Failed, Not Read Yet'), [session]))
        self.assertEqual(attention.rows[session].project.get_text(), 'Heron')
        self.runtime.engine.delete_project({'id': project})
        pump_until(lambda: attention.rows[session].project.get_text() == _('No Project'), timeout=WAIT)

    def test_open_for_a_session_deleted_meanwhile_says_so_and_its_row_goes_at_the_next_read(self):
        session, other = self.row(FAILED), self.row(FAILED)
        window, attention = self.shown()
        self.lists(attention, (_('Failed, Not Read Yet'), [session, other]))
        with self.storage.db._get_conn() as conn:  # deleted, and its notice not come yet
            conn.execute('DELETE FROM runs WHERE session_id=?', (session,))
            conn.execute('DELETE FROM sessions WHERE id=?', (session,))
            conn.commit()
        with patch.object(window, 'say') as said:
            self.opens(attention, session)
            pump_until(lambda: said.called, timeout=WAIT)
        said.assert_called_once_with(_('This session does not exist'))
        self.told()
        self.lists(attention, (_('Failed, Not Read Yet'), [other]))

    def test_names_and_titles_are_plain_text(self):
        session = self.row(WAITING, project=self.put(name=MARKUP))
        self.titled(session, MARKUP)
        _window, attention = self.shown()
        self.listed(attention)
        pump_until(lambda: session in attention.rows, timeout=WAIT)
        row = attention.rows[session]
        for label in (row.project, row.title):
            self.assertEqual((label.get_text(), label.get_use_markup()), (MARKUP, False))
        self.assertEqual(row.title.get_tooltip_text(), MARKUP)

    def test_a_new_window_shows_the_same(self):
        sessions = [self.row(state) for state in (WAITING, FAILED, WORKING, QUEUED)]
        words = '1 session waits for you, 2 are working or queued. 1 run failed and is not read yet.'
        for _at in range(2):
            window, attention = self.shown()
            self.says(attention, words, ['1', '2'], dot=True)
            self.lists(attention, (_('Waiting for You'), sessions[:1]), (_('Failed, Not Read Yet'), sessions[1:2]),
                       (_('Working'), sessions[2:]))
            window.link.close()

    def test_show_activity_opens_the_activity_window(self):
        window, attention = self.shown()
        self.click(attention.activity_button)
        pump_until(lambda: window.activity is not None and window.activity.get_mapped() and not attention.popover.get_visible(),
                   timeout=WAIT)
        self.assertIsNone(window.activity.page)

    def test_the_list_keeps_the_keyboard_s_focus_as_runs_move_and_gives_it_back_as_it_closes(self):
        first, second = self.row(WORKING), self.row(WORKING)
        window, attention = self.shown()
        self.says(attention, '2 sessions are working or queued.', ['2'])
        attention.button.grab_focus()
        self.assertIs(window.get_focus(), attention.inner)
        attention.button.popup()
        # The first Open has it as the list opens.
        pump_until(lambda: attention.popover.get_mapped() and window.get_focus() is attention.rows[first].open_button, timeout=WAIT)
        self.assertLessEqual(attention.scrolled.get_width(), LIST_WIDTH)
        attention.rows[second].open_button.grab_focus()
        kept = attention.rows[second].open_button
        with self.storage.db._get_conn() as conn:
            conn.execute('UPDATE runs SET state=? WHERE session_id=?', (rec.INPUT_REQUIRED, second))
            conn.commit()
        self.told()
        self.lists(attention, (_('Waiting for You'), [second]), (_('Working'), [first]))
        self.assertIs(attention.rows[second].open_button, kept)
        self.assertIs(window.get_focus(), kept)
        self.ended(second)
        self.lists(attention, (_('Working'), [first]))
        pump_until(lambda: window.get_focus() is attention.rows[first].open_button, timeout=WAIT)
        self.ended(first)
        pump_until(lambda: window.get_focus() is attention.activity_button, timeout=WAIT)
        for _at in range(2):  # and an empty list opens with it there
            attention.popover.popdown()
            pump_until(lambda: not attention.popover.get_visible() and window.get_focus() is attention.inner, timeout=WAIT)
            attention.button.popup()
            pump_until(lambda: window.get_focus() is attention.activity_button, timeout=WAIT)

    # When it reads.

    def test_runs_that_move_during_a_read_are_read_once_after_it(self):
        window, attention = self.shown()
        self.quiet(window, attention)
        reads = attention.reads
        for _at in range(5):
            attention.moved()
        self.assertEqual(attention.reads, reads + 1)
        pump_until(attention.still, timeout=WAIT)
        self.assertEqual(attention.reads, reads + 2)

    def test_a_burst_of_notices_makes_one_read(self):
        window, attention = self.shown()
        self.quiet(window, attention)
        reads = attention.reads
        for _at in range(20):  # as the engine's notices come to the main loop
            window.link._noticed(['none'])
        self.assertEqual(attention.reads, reads)
        pump_until(lambda: not window.link._reload_source, timeout=WAIT)
        self.assertEqual(attention.reads, reads + 1)
        pump_until(attention.still, timeout=WAIT)
        self.assertEqual(attention.reads, reads + 1)

    def test_an_answer_that_comes_after_the_window_closed_changes_nothing(self):
        window, attention = self.shown()
        self.quiet(window, attention)
        self.row(WAITING)
        entered, go = threading.Event(), threading.Event()
        self.addCleanup(go.set)
        real = self.context.engine.sessions_attention

        def held():
            entered.set()
            go.wait(WAIT)
            return real()
        with patch.object(self.context.engine, 'sessions_attention', held):
            attention.moved()
            self.assertTrue(entered.wait(WAIT))
            before, reads = attention.found, attention.reads
            attention.moved()  # one more is due after it, and is not made
            attention.close()
            go.set()
            pump_until(attention.still, timeout=WAIT)
        self.assertIs(attention.found, before)
        self.assertEqual((attention.words, attention.reads, attention.rows), (nothing_words(), reads, {}))

    def test_a_read_that_fails_is_asked_again_by_itself_once_and_as_the_list_opens(self):
        self.row(WAITING)
        real, fails = self.context.engine.sessions_attention, [1]

        def asked():
            if fails:
                fails.pop()
                raise TimeoutError('no answer (a test)')
            return real()
        with patch.object(self.context.engine, 'sessions_attention', asked), \
                patch.object(attention_module, 'RETRY_SECONDS', 1):
            _window, attention = self.shown()
            self.says(attention, '1 session waits for you.', ['1'])  # the first read failed: asked again with nothing moved
            self.assertFalse(attention.failed or attention._retry)
            fails += [1] * 1000
            attention.moved()
            pump_until(lambda: attention.failed and attention._retried and attention.still(), timeout=WAIT)
            self.assertEqual(attention._retry, 0)  # it failed too, and is left at that
            self.assertEqual(attention.words, '1 session waits for you.')
            self.row(WAITING)
            fails.clear()
            self.listed(attention)
            self.says(attention, '2 sessions wait for you.', ['2'])
            pump_until(lambda: len(attention.rows) == 2, timeout=WAIT)
        with patch.object(self.context.engine, 'sessions_attention', side_effect=TimeoutError('no answer (a test)')):
            for ends in (attention.hold, attention.close):  # a quit, and the window's end: no timer outlives either
                attention.release()
                pump_until(lambda: attention._retry and attention.still(), timeout=WAIT)
                ends()
                self.assertEqual(attention._retry, 0)

    # In the window.

    def test_the_button_stands_before_the_menu_with_projects_and_with_knowledge_in_view(self):
        window, attention = self.shown()
        menu, = [button for button in find(window.header, Gtk.MenuButton) if button.get_primary()]
        for section in ('projects', 'knowledge'):
            with self.subTest(section=section):
                window.section_stack.set_visible_child_name(section)
                pump_until(lambda: attention.button.get_mapped() and menu.get_mapped() and attention.get_width() > 0, timeout=WAIT)
                self.assertEqual(window.section_stack.get_visible_child_name(), section)
                self.assertTrue(attention.button.is_sensitive())
                (_found, ours), (_found, its) = attention.compute_bounds(window.header), menu.compute_bounds(window.header)
                self.assertLessEqual(ours.get_x() + ours.get_width(), its.get_x())

    def test_an_agent_that_comes_to_wait_during_a_quit_is_said_after_keep_open(self):
        window, attention = self.shown()
        self.says(attention, nothing_words(), [''])
        self.listed(attention)
        waits = []

        def quits():
            window.request_shutdown()
            pump_until(lambda: window._shutting_down, timeout=WAIT)
            self.assertFalse(attention.button.is_sensitive())
            pump_until(lambda: not attention.popover.get_visible(), timeout=WAIT)
            # Written as it stands: the engine's own writer has failed.
            waits.append(self.row(WAITING))
            heard = []
            self.runtime.engine.listen_sessions(heard.append)
            self.told()
            pump_until(lambda: heard, timeout=WAIT)
        self.keep_open(window, quit=False, then=quits)
        self.says(attention, '1 session waits for you.', ['1'])
        self.assertTrue(attention.button.is_sensitive())
        self.lists(attention, (_('Waiting for You'), waits))
        pump_until(lambda: waits[0] in window.sections['chats'].history.chat_rows, timeout=WAIT)


if __name__ == '__main__':
    unittest.main()
