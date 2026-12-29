"""The side pane (`side_pane.SidePane`) and the window that widens for it (WP-412), with panels of the tests' own.

How the window's growth is seen: a window not shown has the default size it was asked for, and says it is maximized as GTK
has it, whatever the display; so the figures are read there. The layout, which needs a size, is read in a small window of
the pane's own, held to its width by a size request: Broadway holds a default size to its screen's. One shown main window
is read for what holds on any display: what it saves, and what it asks for back."""
from pathlib import Path
from types import SimpleNamespace
import unittest
import uuid
from unittest.mock import patch

from gi.repository import Adw, Gdk, Gio, Gtk

from src import window_state
from src.main import TureenApplication
from src.widgets.side_pane import STEP, STRIP_WIDTH, PaneState, SidePane
from src.window import TureenWindow
from src.window_state import NARROW, PANE_LEAST, RUN_LEAST
from test_agent_view import WAIT, AgentCase
from test_ui import pump_until

ROOT = Path(__file__).resolve().parents[1]
ICON = 'tureen-bottom-panel-symbolic'


def add_panels(side):
    """Two panels, each with an entry to hold the focus."""
    entries = {}
    for name, title in (('first', 'First'), ('second', 'Second')):
        entries[name] = Gtk.Entry(valign=Gtk.Align.START)
        side.add_panel(name, title, ICON, entries[name])
    return entries


def pressed(side):
    return [name for name, button in side.buttons.items() if button.get_active()]


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class SidePaneTests(unittest.TestCase):
    """The pane by itself, in a window of the width asked for."""

    def shown(self, width=1300, direction=Gtk.TextDirection.LTR):
        self.entry = Gtk.Entry(valign=Gtk.Align.START, hexpand=True)
        self.content = Gtk.Box()
        self.content.append(self.entry)
        # As the application sets it at its start, for every widget made after.
        Gtk.Widget.set_default_direction(direction)
        self.addCleanup(Gtk.Widget.set_default_direction, Gtk.TextDirection.LTR)
        side = SidePane(self.content)
        self.entries = add_panels(side)
        self.clamp = Adw.Clamp(child=side)
        self.resize(width)
        self.window = Gtk.Window(child=self.clamp)
        self.addCleanup(self.window.destroy)
        self.window.present()
        self.laid(side, width - STRIP_WIDTH, None)
        return side

    def resize(self, width):
        """The pane given `width`, neither more nor less, whatever the window has."""
        self.clamp.set_maximum_size(width)
        self.clamp.set_tightening_threshold(width)
        self.clamp.set_size_request(width, 300)

    def laid(self, side, content, pane):
        """Waited for: the widths of the content and of the pane, None for a pane that is not there."""
        def found():
            return self.content.get_width(), side.pane.get_width() if side.pane.get_mapped() else None
        try:
            pump_until(lambda: found() == (content, pane), timeout=WAIT)
        except AssertionError:
            self.fail(f'{found()} is not {(content, pane)}, in {side.get_width()}')

    def left(self, widget, side):
        found, bounds = widget.compute_bounds(side)
        self.assertTrue(found)
        return round(bounds.get_x())

    def test_a_button_opens_its_panel_swaps_and_closes(self):
        side = self.shown()
        side.buttons['second'].emit('clicked')
        self.laid(side, 1300 - STRIP_WIDTH - 680, 680)
        self.assertEqual((pressed(side), side.stack.get_visible_child_name()), (['second'], 'second'))
        side.buttons['first'].emit('clicked')
        self.assertEqual((pressed(side), side.stack.get_visible_child_name(), side.shown), (['first'], 'first', True))
        self.laid(side, 1300 - STRIP_WIDTH - 680, 680)
        side.buttons['first'].emit('clicked')
        self.assertEqual((pressed(side), side.shown), ([], False))
        self.laid(side, 1300 - STRIP_WIDTH, None)
        side.toggle()
        self.assertEqual(pressed(side), ['first'])

    def test_a_closed_pane_says_whether_it_would_stand_beside_the_content_and_whether_it_was_closed_here(self):
        side = self.shown()
        state = PaneState()
        state.share(side)
        beside = STRIP_WIDTH + 680 + RUN_LEAST
        self.assertEqual([side.fits('second', width) for width in (beside - 1, beside)], [False, True])
        side.add_panel('wide', 'Wide', ICON, Gtk.Box(width_request=700))
        self.assertFalse(side.fits('wide', beside))
        side.show_panel('second')
        state.open = False  # as another tab's button has it
        self.assertFalse(side.dismissed)
        side.show_panel('second')
        side.buttons['second'].emit('clicked')
        self.assertTrue(side.dismissed)

    def test_a_count_stands_under_its_button(self):
        side = self.shown()
        self.assertFalse(side.counts['first'].get_visible())
        side.set_count('first', '2/5')
        self.assertEqual((side.counts['first'].get_text(), side.counts['first'].get_visible()), ('2/5', True))
        side.set_count('first', '')
        self.assertFalse(side.counts['first'].get_visible())

    def test_the_focus_goes_to_the_button_where_it_was_in_the_pane_and_stays_elsewhere(self):
        side = self.shown()
        side.show_panel('second')
        pump_until(self.entries['second'].get_mapped, timeout=WAIT)
        self.entries['second'].grab_focus()
        side.toggle()
        self.assertIs(self.window.get_focus(), side.buttons['second'])
        side.toggle()
        self.entry.grab_focus()
        held = self.window.get_focus()
        side.toggle()
        self.assertIs(self.window.get_focus(), held)

    def test_the_pane_lies_over_a_run_too_narrow_and_stands_beside_it_again(self):
        fits = STRIP_WIDTH + 680 + RUN_LEAST
        side = self.shown(fits)
        side.toggle()
        self.laid(side, RUN_LEAST, 680)
        self.assertFalse(side.over)
        self.resize(fits - 1)
        self.laid(side, 680 + RUN_LEAST - 1, 680)
        self.assertTrue(side.over)
        self.assertEqual(self.left(side.pane, side), RUN_LEAST - 1)
        # The least width asked of the window is not the pane's.
        self.assertLess(side.measured(Gtk.Orientation.HORIZONTAL, -1)[0], RUN_LEAST)
        self.resize(400)
        self.laid(side, 400 - STRIP_WIDTH, 400 - STRIP_WIDTH)
        self.resize(fits)
        self.laid(side, RUN_LEAST, 680)
        self.assertFalse(side.over)

    def drag(self, side, *steps):
        """The handle dragged through `steps`, each how far the pointer is from where the drag before left it. The
        handle has moved with the edge by the next, and the figure a drag gives is from the handle."""
        side.drag.emit('drag-begin', 3, 10)
        for step in steps:
            width = side._width
            side.drag.emit('drag-update', step, 0)
            pump_until(lambda: side.pane.get_width() == side._width, timeout=WAIT)
            side.moves.append(side._width - width)
        side.drag.emit('drag-end', 0, 0)

    def test_the_handle_moves_the_edge_and_the_width_is_told_as_the_drag_ends(self):
        for direction, sign in ((Gtk.TextDirection.LTR, 1), (Gtk.TextDirection.RTL, -1)):
            with self.subTest(direction=direction):
                side = self.shown(1300, direction)
                side.moves = []
                state = PaneState()
                state.share(side)
                side.toggle()
                self.laid(side, 1300 - STRIP_WIDTH - 680, 680)
                self.drag(side, 40 * sign, 60 * sign)
                self.assertEqual((side.moves, state.width), ([-40, -60], 580))
                self.laid(side, 1300 - STRIP_WIDTH - 580, 580)
                # No narrower than its least, and beside the run no wider than leaves the run its own.
                self.drag(side, 700 * sign)
                self.assertEqual(state.width, PANE_LEAST)
                self.drag(side, -900 * sign)
                self.assertEqual((state.width, side.over), (1300 - STRIP_WIDTH - RUN_LEAST, False))

    def test_the_handle_moves_by_the_arrow_keys_the_way_they_point_and_the_width_is_told(self):
        for direction, wider, narrower in ((Gtk.TextDirection.LTR, Gdk.KEY_Left, Gdk.KEY_Right),
                                           (Gtk.TextDirection.RTL, Gdk.KEY_Right, Gdk.KEY_Left)):
            with self.subTest(direction=direction):
                side = self.shown(1300, direction)
                state = PaneState()
                state.share(side)
                side.toggle()
                self.laid(side, 1300 - STRIP_WIDTH - 680, 680)
                self.assertTrue(side.handle.grab_focus())
                self.assertIs(self.window.get_focus(), side.handle)
                self.assertEqual(side.handle.get_accessible_role(), Gtk.AccessibleRole.SEPARATOR)
                for key, wide in ((wider, 680 + STEP), (wider, 680 + 2 * STEP), (narrower, 680 + STEP)):
                    self.assertTrue(side.keys.emit('key-pressed', key, 0, 0))
                    self.assertEqual(state.width, wide)
                self.laid(side, 1300 - STRIP_WIDTH - 680 - STEP, 680 + STEP)
                self.assertFalse(side.keys.emit('key-pressed', Gdk.KEY_Up, 0, 0))
                for _time in range(40):
                    side.keys.emit('key-pressed', narrower, 0, 0)
                self.assertEqual(state.width, PANE_LEAST)

    def test_a_pane_over_the_run_is_never_narrower_than_its_panel_needs(self):
        side = self.shown(500)
        side.add_panel('wide', 'Wide', ICON, Gtk.Box(width_request=340))
        side.show_panel('wide')
        self.laid(side, 500 - STRIP_WIDTH, 500 - STRIP_WIDTH)
        self.resize(360)
        least = 340 + side.handle.get_width()
        self.laid(side, 360 - STRIP_WIDTH, least)
        self.assertGreater(least, 360 - STRIP_WIDTH)
        self.assertEqual(self.left(side.strip, side), 360 - STRIP_WIDTH)
        self.assertEqual(self.left(side.pane, side), 360 - STRIP_WIDTH - least)

    def test_tab_reaches_each_button_which_says_whether_it_is_pressed(self):
        side = self.shown()
        side.show_panel('second')
        self.entry.grab_focus()
        met = []
        for _time in range(8):
            self.window.child_focus(Gtk.DirectionType.TAB_FORWARD)
            met.append(self.window.get_focus())
        for name, button in side.buttons.items():
            self.assertIn(button, met)
            self.assertTrue(Gtk.test_accessible_has_state(button, Gtk.AccessibleState.PRESSED))
        self.assertEqual(pressed(side), ['second'])

    def test_the_pane_and_its_strip_are_at_the_left_in_a_right_to_left_language(self):
        side = self.shown(direction=Gtk.TextDirection.RTL)
        side.toggle()
        self.laid(side, 1300 - STRIP_WIDTH - 680, 680)
        self.assertEqual([self.left(part, side) for part in (side.strip, side.pane, self.content)],
                         [0, STRIP_WIDTH, STRIP_WIDTH + 680])
        self.assertEqual(self.left(side.handle, side), STRIP_WIDTH + 680 - side.handle.get_width())


@unittest.skipUnless(Gdk.Display.get_default(), 'Window tests require a display')
class WindowPaneTests(AgentCase):
    """The main window, which widens for the pane of an agent's tab."""

    def setUp(self):
        super().setUp()
        self.settings = window_state.window_settings()

    def window(self):
        window = TureenWindow(context=self.runtime.window_context())
        self.windows.append(window)
        self.tabs.append(window.tab_view.get_nth_page(0).get_child())
        return window

    def agent(self, window):
        tab = self.opened(window.new_agent_tab())
        add_panels(tab.side)
        return tab

    def widths(self, window):
        """What the window asks for, and what is saved."""
        return window.get_default_size()[0], self.settings.get_int('window-width')

    def key(self, window):
        window.lookup_action('toggle_side_pane').activate(None)

    def sidebar(self, window):
        views = {(view.get_min_sidebar_width(), view.get_max_sidebar_width())
                 for view in (section.split_view for section in window.sections.values())}
        self.assertEqual(len(views), 1)
        return views.pop()

    def test_an_agent_s_tab_has_its_strip_and_the_key_does_nothing_where_the_tab_has_no_pane(self):
        window = self.window()
        tab = self.opened(window.new_agent_tab())
        self.assertEqual((tab.side.strip.get_visible(), list(tab.side.buttons)),
                         (True, ['plan', 'changes', 'memory', 'tools', 'skills', 'agents', 'models', 'asking', 'limits',
                                 'instructions']))
        window.section_stack.set_visible_child_name('chats')
        self.key(window)
        self.assertEqual((tab.side.open, self.widths(window)), (False, (900, 900)))
        window.section_stack.set_visible_child_name('agents')
        self.key(window)
        self.assertEqual((pressed(tab.side), self.widths(window)), (['plan'], (1580, 900)))

    def test_the_key_and_its_line_in_the_shortcuts_window(self):
        app = TureenApplication('0.0.0')
        app.set_application_id('io.github.jackrabbithanna.Tureen.Test' + uuid.uuid4().hex)
        app.set_flags(Gio.ApplicationFlags.NON_UNIQUE)
        app.register(None)
        shift_f9 = Gtk.accelerator_parse('<Shift>F9')
        self.assertEqual([name for name in (f'win.{action}' for action in self.window().list_actions())
                          if shift_f9 in map(Gtk.accelerator_parse, app.get_accels_for_action(name))],
                         ['win.toggle_side_pane'])
        shortcuts = Gtk.Builder.new_from_file(str(ROOT / 'src/shortcuts-dialog.ui'))
        self.assertEqual([item.get_title() for item in shortcuts.get_objects() if isinstance(item, Adw.ShortcutsItem)
                          and item.get_action_name() == 'win.toggle_side_pane'], ['Toggle Side Pane'])

    def test_opened_and_closed_ten_times_the_window_the_sidebar_and_the_saved_width_are_as_they_were(self):
        window = self.window()
        tab = self.agent(window)
        for _time in range(10):
            self.key(window)
            self.assertEqual((self.widths(window), self.sidebar(window)), ((1580, 900), (225, 225)))
            other = 'second' if tab.side.chosen == 'first' else 'first'
            tab.side.buttons[other].emit('clicked')
            self.assertEqual((pressed(tab.side), self.widths(window)), ([other], (1580, 900)))
            tab.side.buttons[other].emit('clicked')
            self.assertEqual((self.widths(window), self.sidebar(window)), ((900, 900), (220, 300)))

    def test_what_is_given_back_after_a_drag_and_after_a_resize_by_hand(self):
        window = self.window()
        tab = self.agent(window)
        self.key(window)
        tab.side.pane_width = 700  # as a drag's end has it
        self.assertEqual((self.widths(window), self.settings.get_int('side-pane-width')), ((1580, 900), 700))
        self.key(window)
        self.assertEqual(self.widths(window), (900, 900))
        self.key(window)
        self.assertEqual(self.widths(window), (1600, 900))
        window.set_default_size(1800, 800)
        self.assertEqual(self.widths(window), (1800, 1100))
        self.key(window)
        self.assertEqual(self.widths(window), (1100, 1100))

    def test_a_second_start_from_the_width_saved_widens_as_an_agent_s_tab_is_shown(self):
        window = self.window()
        window.set_default_size(1100, 800)
        self.agent(window)
        self.key(window)
        self.assertEqual(self.widths(window), (1780, 1100))
        window = self.window()
        self.assertEqual(self.widths(window), (1100, 1100))
        tab = self.agent(window)
        self.assertEqual((tab.side.shown, self.widths(window)), (True, (1780, 1100)))

    def test_a_maximized_window_is_asked_for_nothing_and_gives_back_once_restored(self):
        window = self.window()
        tab = self.agent(window)
        window.maximize()
        self.key(window)
        self.assertEqual((tab.side.shown, self.widths(window)), (True, (900, 900)))
        pump_until(lambda: not window._was_free, timeout=WAIT)
        window.unmaximize()
        pump_until(lambda: window._was_free, timeout=WAIT)  # read, in its idle
        self.assertEqual(self.widths(window), (900, 900))
        self.key(window)
        self.key(window)
        self.assertEqual(self.widths(window), (1580, 900))
        window.maximize()
        self.key(window)
        self.assertEqual(self.widths(window), (1580, 900))
        window.unmaximize()
        pump_until(lambda: self.widths(window) == (900, 900), timeout=WAIT)

    def test_opened_then_maximized_or_maximized_then_opened_the_sidebars_are_held_alike(self):
        for first in ('opened', 'maximized'):
            with self.subTest(first=first):
                window = self.window()
                self.agent(window)
                with patch.object(window, 'get_width', return_value=2195):  # as the desktop gives a maximized one
                    if first == 'opened':
                        self.key(window)
                        self.assertEqual(self.sidebar(window), (225, 225))
                    window.maximize()
                    if first == 'maximized':
                        self.key(window)
                    pump_until(lambda: self.sidebar(window) == (300, 300), timeout=WAIT)
                    window.unmaximize()
                    pump_until(lambda: self.sidebar(window) == (225, 225), timeout=WAIT)
                self.key(window)
                pump_until(lambda: self.widths(window) == (900, 900), timeout=WAIT)

    def test_a_window_started_maximized_holds_its_sidebars_once_it_has_a_width(self):
        window = self.window()
        self.agent(window)
        with patch.object(window, '_free', return_value=False):  # no display of the tests maximizes a window it shows
            self.key(window)
            self.assertEqual((window.get_width(), self.sidebar(window)), (0, (220, 300)))
            window.present()
            pump_until(lambda: window.get_width() > 0 and self.sidebar(window) == (min(300, window.get_width() / 4),) * 2,
                       timeout=WAIT)

    def test_a_window_closed_with_the_pane_open_writes_nothing_more(self):
        window = self.window()
        self.agent(window)
        self.key(window)
        self.assertEqual(self.widths(window), (1580, 900))
        window.destroy()  # and still held here, as by the test
        self.settings.set_int('window-width', 1234)
        self.settings.set_boolean('side-pane-shown', False)
        self.settings.set_boolean('side-pane-shown', True)
        window.set_default_size(1500, 800)
        self.assertEqual((window.get_default_size()[0], self.settings.get_int('window-width')), (1500, 1234))

    def test_the_last_tab_closed_with_its_pane_open_gives_the_width_back(self):
        window = self.window()
        one, two = self.agent(window), self.agent(window)
        self.key(window)
        window.close_tab(two)
        pump_until(lambda: window.sections['agents'].tabs() == [one], timeout=WAIT)
        self.assertEqual(self.widths(window), (1580, 900))
        window.close_tab(one)
        pump_until(lambda: not window.sections['agents'].tabs(), timeout=WAIT)
        self.assertEqual((self.widths(window), self.sidebar(window)), ((900, 900), (220, 300)))
        # The pane stays open for the next tab, for which the window widens again.
        self.agent(window)
        self.assertEqual(self.widths(window), (1580, 900))

    def test_the_states_of_the_desktop_in_which_the_width_is_not_the_window_s(self):
        """Tiled and in full screen: no display of the tests has them, so the surface is stood in for."""
        window = self.window()
        states = Gdk.ToplevelState
        for state, free in ((states.FOCUSED, True), (states.FOCUSED | states.TILED | states.LEFT_TILED, False),
                            (states.RIGHT_TILED, False), (states.FULLSCREEN, False), (states.MAXIMIZED, False)):
            with self.subTest(state=state), patch.object(window, 'get_surface', return_value=SimpleNamespace(get_state=lambda: state)):
                self.assertEqual(window._free(), free)

    def test_a_window_at_800_sp_is_not_widened(self):
        window = self.window()
        self.assertEqual(window.narrow.get_condition().to_string(), f'max-width: {NARROW}sp')
        tab = self.agent(window)
        for width, asked in ((NARROW, NARROW), (NARROW + 1, NARROW + 681)):
            window.set_default_size(width, 800)
            self.key(window)
            self.assertEqual((tab.side.shown, self.widths(window)), (True, (asked, width)))
            self.key(window)
            self.assertEqual(self.widths(window), (width, width))

    def test_another_section_and_back_leave_the_width(self):
        window = self.window()
        self.agent(window)
        self.key(window)
        for section in ('chats', 'knowledge', 'agents'):
            window.section_stack.set_visible_child_name(section)
            self.assertEqual(self.widths(window), (1580, 900))
        self.key(window)
        self.assertEqual(self.widths(window), (900, 900))

    def test_two_tabs_have_one_pane_open_and_one_width_and_each_its_own_panel(self):
        window = self.window()
        one = self.agent(window)
        one.side.show_panel('second')
        two = self.agent(window)
        self.assertEqual((pressed(one.side), pressed(two.side), self.widths(window)), (['second'], ['plan'], (1580, 900)))
        two.side.pane_width = 640
        self.assertEqual(one.side.pane_width, 640)
        self.key(window)
        self.assertEqual((one.side.shown, two.side.shown, self.widths(window)), (False, False, (900, 900)))
        window.select_tab(one)
        self.key(window)
        self.assertEqual((pressed(one.side), pressed(two.side), self.widths(window)), (['second'], ['plan'], (1540, 900)))

    def test_a_window_shown_saves_its_width_without_the_pane_and_asks_for_it_back(self):
        window = self.window()
        tab = self.agent(window)
        window.present()
        pump_until(lambda: window.get_mapped() and tab.side.strip.get_mapped(), timeout=WAIT)
        for _time in range(2):
            width, saved = self.widths(window)
            self.assertEqual(width, saved)
            asked = []
            ask = window.set_default_size
            with patch.object(window, '_widest', return_value=3000), \
                    patch.object(window, 'set_default_size', side_effect=lambda *size: (asked.append(size[0]), ask(*size))):
                self.key(window)
                pump_until(lambda: not window._reading_width and tab.side.pane.get_mapped(), timeout=WAIT)
                self.assertEqual((asked, self.settings.get_int('window-width')), ([width + 680], width))
                self.key(window)
                self.assertEqual((asked, self.settings.get_int('window-width')), ([width + 680, width], width))
                pump_until(lambda: not window._reading_width and not tab.side.pane.get_mapped(), timeout=WAIT)


if __name__ == '__main__':
    unittest.main()
