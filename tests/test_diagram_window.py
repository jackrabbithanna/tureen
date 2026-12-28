"""A diagram at full size (step 20, WP-397): opened from its block, zoomed by the buttons, the wheel and the keys, moved by
dragging and by the keyboard, always drawn at the zoom shown and never more of it than the bound; the pane beside it, saving,
closing, the change of style, and what cannot be drawn. Over a scripted engine; then a flowchart of 1,000 nodes with the real
renderer, which needs JavaScriptCore. Needs a display."""
from gettext import gettext as _
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from src import diagram_block as db
from src.diagrams import raster
from src.engine.errors import EngineError
from src.widgets import diagram_window as dw
from src.widgets import feedback
from src.widgets.diagram_window import DiagramWindow
from test_chat_view import ToolCase
from test_diagram_block import DRAWN, FIXTURES, FLOW, WAIT, BlockCase, fenced, pixel, threads
from test_ui import pump_until


def windows():
    return [each for each in Gtk.Window.list_toplevels() if isinstance(each, DiagramWindow) and not each.closed]


def shortcuts(widget):
    """The shortcuts of a widget, GTK's own among them: {trigger: shortcut}."""
    controllers = widget.observe_controllers()
    found = [each for each in (controllers.get_item(n) for n in range(controllers.get_n_items()))
             if isinstance(each, Gtk.ShortcutController)]
    return {trigger: each.get_item(n) for each in found for n in range(each.get_n_items())
            for trigger in each.get_item(n).get_trigger().to_string().split('|')}


def press(window, key):
    """A key pressed with the focus on the diagram: the first of its widgets that has a shortcut for it, from the inside out."""
    pump_until(lambda: window.get_focus() is window.view, timeout=WAIT)
    for widget in (window.view, window.scrolled, window):
        shortcut = shortcuts(widget).get(key)
        if shortcut is not None:
            return shortcut.get_action().activate(0, widget, shortcut.get_arguments())
    raise AssertionError(f'No shortcut for {key}')


def at_its_zoom(view):
    """Whether all that is seen was drawn at the zoom shown, no pixel of it stretched, and within the bound."""
    if not view.ready:
        return False
    part, texture = view.sharp
    wide, high = (min(own * view.zoom, page) for own, page in zip(view.size, (view.get_width(), view.get_height())))
    fine = view.get_scale_factor()
    return (part.scale == view.zoom * fine and (texture.get_width(), texture.get_height()) == (part.wide, part.high)
            and part.wide >= int(wide * fine) and part.high >= int(high * fine)
            and part.wide * part.high <= (1.5 * view.get_width() * fine + 2) * (1.5 * view.get_height() * fine + 2))


class FullSize:
    """What the cases below share: a window waited for, and its reading."""

    def shown(self, window, zoom=None, timeout=WAIT):
        """The window once it shows its diagram as drawn for its zoom, and `zoom` where one is given."""
        pump_until(lambda: window.get_mapped() and not window.waiting.get_visible() and at_its_zoom(window.view)
                   and window.view.whole is not None and (zoom is None or abs(window.view.zoom - zoom) < 1e-9)
                   and window.percent.get_text() == _('{0}%').format(self.percent(window.view.zoom)), timeout=timeout)
        return window

    @staticmethod
    def percent(zoom):
        return f'{zoom * 100:.0f}' if zoom >= 0.0995 else f'{zoom * 100:.1f}'

    def place(self, window):
        return window.view.hadjustment.get_value(), window.view.vadjustment.get_value()

    def corner(self, window):
        return tuple(each.get_upper() - each.get_page_size() for each in (window.view.hadjustment, window.view.vadjustment))


class WindowCase(FullSize, BlockCase):
    def block(self, source=FLOW, width=700):
        parent, view = self.window(fenced(source), width)
        return parent, self.drawn(view)[0]

    def opened(self, source=FLOW, parent=None, title=''):
        """The window of `source`, given to it and to no block."""
        parent = parent or self.window()[0]
        window = DiagramWindow(parent, source, title)
        self.addCleanup(window.destroy)
        window.present()
        return window


class OpenTests(WindowCase):
    def test_open_shows_the_diagram_at_fit_and_open_again_presents_the_same_window(self):
        self.engine.size = (3000, 1500)
        self.engine.replies['titled'] = {**self.engine.draw_diagram({'source': 'titled', 'scheme': 'light'}), 'title': 'Post'}
        parent, block = self.block('titled')
        self.click(block.open)
        window, = windows()
        self.shown(window)
        self.assertEqual((window.get_title(), window.get_transient_for(), window.get_modal()), ('Post', parent, False))
        view = window.view
        self.assertAlmostEqual(view.zoom, min(view.get_width() / 3000, view.get_height() / 1500))
        self.assertEqual((view.sharp.part.x, view.sharp.part.y), (0, 0))
        self.assertEqual(pixel(view.sharp.texture), (255, 0, 0, 255))
        self.assertIs(window.get_focus(), view)
        self.click(block.open)
        self.assertEqual(windows(), [window])

    def test_a_block_made_anew_finds_the_window_and_another_source_has_its_own(self):
        parent, view = self.window(fenced(FLOW) + '\n\n' + fenced(FLOW + 'C'))
        first, second = self.drawn(view, 2)
        self.click(first.open)
        window, = windows()
        self.click(second.open)
        self.assertEqual(len(windows()), 2)
        view.update('')
        view.update(fenced(FLOW))
        again, = self.drawn(view)
        self.assertIsNot(again, first)
        self.click(again.open)
        self.assertEqual((len(windows()), window.opener), (2, again.open))

    def test_its_title_is_the_diagram_s_or_the_one_given_or_the_type(self):
        self.engine.replies['titled'] = {**self.engine.draw_diagram({'source': 'titled', 'scheme': 'light'}), 'title': 'Post'}
        for source, given, title in (('titled', 'Given', 'Post'), (FLOW, 'Given', 'Given'),
                                     (FLOW, '', _('Diagram ({0})').format('flowchart'))):
            window = self.shown(self.opened(source, title=given))
            self.assertEqual(window.get_title(), title)
            window.close()

    def test_a_small_diagram_is_its_own_size_at_fit_and_in_the_middle(self):
        view = self.shown(self.opened(), 1.0).view
        across, down = view._begins()
        self.assertLessEqual(abs(across - (view.get_width() - 200) / 2), 1)
        self.assertLessEqual(abs(down - (view.get_height() - 100) / 2), 1)
        self.assertEqual((view.sharp.part.wide, view.sharp.part.high), (200, 100))


class ZoomTests(WindowCase):
    def test_by_the_buttons_and_the_keys_and_within_the_bounds(self):
        self.engine.size = (3000, 1500)
        window = self.shown(self.opened())
        view, fit = window.view, window.view.fit
        self.assertEqual((view.least, view.most), (0.1, 8.0))
        ways = {'in': (lambda: self.click(window.zoom_in), lambda: press(window, 'plus'), lambda: press(window, 'equal')),
                'out': (lambda: self.click(window.zoom_out), lambda: press(window, 'minus')),
                'fit': (lambda: self.click(window.fit), lambda: press(window, '0')),
                'own': (lambda: self.click(window.own_size), lambda: press(window, '1'))}
        for way in ways['own']:
            way()
            self.shown(window, 1.0)
            for zoom, act in ((1.25, ways['in'][0]), (1.5625, ways['in'][1]), (1.953125, ways['in'][2]),
                              (1.5625, ways['out'][0]), (1.25, ways['out'][1])):
                act()
                self.shown(window, zoom)
            for act in ways['fit']:
                act()
                self.shown(window, fit)
                press(window, '1')
                self.shown(window, 1.0)
        # Past the diagram's own size, a step stops at it.
        view.zoom_to(0.9)
        self.click(window.zoom_in)
        self.shown(window, 1.0)
        for _count in range(12):
            press(window, 'plus')
        self.shown(window, 8.0)
        self.assertFalse(window.zoom_in.get_sensitive())
        for _count in range(24):
            press(window, 'minus')
        self.shown(window, 0.1)
        self.assertFalse(window.zoom_out.get_sensitive())

    def test_by_the_wheel_with_control_about_the_pointer_and_without_it_not_at_all(self):
        self.engine.size = (3000, 1500)
        window = self.shown(self.opened())
        press(window, '1')
        view = self.shown(window, 1.0).view
        view.hadjustment.set_value(800)
        view.vadjustment.set_value(300)
        view._pointed(100, 50)
        self.assertFalse(view.wheel.emit('scroll', 0, -1))
        self.assertEqual(view.zoom, 1.0)
        held = patch.object(Gtk.EventControllerScroll, 'get_current_event_state', lambda _wheel: Gdk.ModifierType.CONTROL_MASK)
        with held:
            self.assertTrue(view.wheel.emit('scroll', 0, -1))
        self.shown(window, 1.25)
        self.assertEqual(self.place(window), (900 * 1.25 - 100, 350 * 1.25 - 50))  # what is under the pointer stays there
        with held:
            view.wheel.emit('scroll', 0, 1)
        self.shown(window, 1.0)
        self.assertEqual(self.place(window), (800, 300))

    def test_the_picture_at_hand_stands_scaled_until_the_new_one_is_there(self):
        # A key's scrolling is animated: a part asked for on its way would hold more above than one asked for at the end.
        settings = Gtk.Settings.get_default()
        self.addCleanup(settings.set_property, 'gtk-enable-animations', settings.get_property('gtk-enable-animations'))
        settings.set_property('gtk-enable-animations', False)
        self.engine.size = (3000, 1500)
        window = self.shown(self.opened())
        view, before = window.view, window.view.sharp
        asked = []
        with patch.object(view, '_draw', asked.append):
            press(window, '1')
            press(window, 'End')
            pump_until(lambda: len(asked) == 1, timeout=WAIT)  # one at a time
            self.assertEqual((view.sharp, view.whole, view.ready), (before, before, False))
            view.drawn(asked[0], before.texture)
            pump_until(lambda: len(asked) == 2, timeout=WAIT)  # and then what is wanted by now
            self.assertGreater(asked[1].y, asked[0].y)
        window.drawer.draw(asked[1])
        self.shown(window, 1.0)
        # Moved within the margin nothing is drawn, and before it runs out the next part is.
        part = view.sharp.part
        view.vadjustment.set_value(view.vadjustment.get_value() - 5)
        self.assertEqual((view.sharp.part, view._asked), (part, None))
        view.vadjustment.set_value(view.vadjustment.get_value() - view.get_height() * 0.2)
        self.assertIsNotNone(view._asked)
        self.assertTrue(part.holds(view._part(0)))
        self.shown(window, 1.0)

    def test_fit_follows_the_window_and_a_zoom_chosen_does_not(self):
        self.engine.size = (3000, 1500)
        view = self.shown(self.opened()).view
        with patch.object(view, 'get_width', return_value=600), patch.object(view, 'get_height', return_value=600):
            view.do_size_allocate(600, 600, -1)
            self.assertAlmostEqual(view.zoom, 0.2)
            view.zoom_to(0.5)
        view.queue_allocate()
        pump_until(lambda: at_its_zoom(view), timeout=WAIT)
        self.assertEqual(view.zoom, 0.5)


class PaneTests(WindowCase):
    def words_of(self, view):
        buffer = view.get_buffer()
        return buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), True)

    def test_the_source_and_the_text_form_beside_it_each_copied(self):
        window = self.shown(self.opened())
        self.assertFalse(window.source_view.get_mapped())
        press(window, 'F9')
        pump_until(lambda: window.source_view.get_mapped() and window.text_view.get_mapped(), timeout=WAIT)
        self.assertEqual((self.words_of(window.source_view), self.words_of(window.text_view)), (FLOW, 'A goes to B'))
        self.assertEqual(window.text_view.get_wrap_mode(), Gtk.WrapMode.NONE)
        self.assertFalse(window.no_words.get_visible())
        with patch.object(dw, 'copy_text') as copied:
            self.click(window.copy_source)
            self.click(window.copy_words)
        self.assertEqual([call.args for call in copied.call_args_list],
                         [(window.copy_source, FLOW), (window.copy_words, 'A goes to B')])
        window.beside.set_active(False)
        pump_until(lambda: not window.split.get_show_sidebar(), timeout=WAIT)

    def test_a_type_with_no_text_form_is_said_so_in_a_line(self):
        reply = self.engine.draw_diagram({'source': FLOW, 'scheme': 'light'})
        del reply['text']
        self.engine.replies[FLOW] = reply
        window = self.shown(self.opened())
        window.beside.set_active(True)
        pump_until(lambda: window.no_words.get_mapped() and window.source_view.get_mapped(), timeout=WAIT)
        self.assertEqual(window.no_words.get_text(), _('This diagram has no text form.'))
        self.assertFalse(window.words.get_visible())


class SaveTests(WindowCase):
    def test_save_as_from_the_window(self):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, True)
        window, said = self.shown(self.opened(title='Post')), []
        with patch.object(Gtk.FileDialog, 'save', lambda dialog, parent, _cancel, chosen: chosen(dialog, None)), \
                patch.object(Gtk.FileDialog, 'save_finish',
                             lambda dialog, _result: Gio.File.new_for_path(str(Path(folder) / dialog.get_initial_name()))), \
                patch.object(feedback, 'toast', lambda widget, words: said.append((widget, words))):
            window.save_as.activate_action('diagram.save', GLib.Variant('s', 'svg'))
            pump_until(lambda: bool(said), timeout=WAIT)
        self.assertEqual(said, [(window, _('Diagram saved'))])
        from src.diagrams import files
        self.assertEqual((Path(folder) / 'Post.svg').read_bytes(),
                         files.made(self.engine.draw_diagram({'source': FLOW, 'scheme': 'light'}), files.SVG).data)


class ClosingTests(WindowCase):
    def test_escape_closes_it_and_the_focus_is_at_the_block_s_button_again(self):
        parent, block = self.block()
        self.click(block.open)
        window, = windows()
        self.shown(window)
        parent.set_focus(None)
        press(window, 'Escape')
        pump_until(lambda: window.closed and not window.get_mapped(), timeout=WAIT)
        self.assertIs(parent.get_focus(), block.open)
        self.assertEqual((window.view.sharp, window.view.whole), (None, None))
        self.click(block.open)  # and it can be opened again
        self.assertEqual(len(windows()), 1)

    def test_it_closes_with_the_window_it_was_opened_from(self):
        parent, block = self.block()
        self.click(block.open)
        window, = windows()
        self.shown(window)
        parent.close()
        pump_until(lambda: window.closed and not window.get_mapped(), timeout=WAIT)

    def test_closed_while_the_engine_or_a_part_is_on_its_way(self):
        parent, _view = self.window()
        make, parts = raster.part, []

        def part(*args):
            parts.append(args)
            self.engine.gate.wait(WAIT * 2)
            return make(*args)
        for held in ('engine', 'part'):
            with self.subTest(held=held), patch.object(raster, 'part', part):
                if held == 'engine':
                    self.engine.gate.clear()
                window = self.opened(parent=parent)
                if held == 'engine':
                    pump_until(lambda: bool(self.engine.calls), timeout=WAIT)
                else:
                    self.shown(window)
                    self.engine.gate.clear()
                    parts.clear()
                    press(window, 'plus')
                    pump_until(lambda: bool(parts), timeout=WAIT)
                begun = threads()
                self.assertTrue(begun)
                window.close()
                pump_until(lambda: not window.get_mapped(), timeout=WAIT)
                self.assertTrue(any(each.is_alive() for each in begun))  # it is held still
                with patch.object(dw.DiagramView, 'show') as shown, patch.object(dw.DiagramView, 'drawn') as drawn, \
                        patch.object(DiagramWindow, '_arrange') as arranged:
                    self.engine.gate.set()
                    pump_until(lambda: db.drawings().idle and not any(each.is_alive() for each in begun), timeout=WAIT)
                    self.assertFalse(shown.called or drawn.called or arranged.called)
                self.assertEqual((window.view.sharp, window.drawer._result), (None, {}))
                self.engine.calls.clear()


class StyleAndFaultTests(WindowCase):
    def test_the_change_of_style_draws_it_again_and_the_old_picture_stands_until_then(self):
        window = self.shown(self.opened())
        light = window.view.sharp
        self.engine.gate.clear()
        self.dark()
        pump_until(lambda: self.engine.calls[-1] == (FLOW, 'dark'), timeout=WAIT)
        self.assertIs(window.view.sharp, light)
        self.engine.gate.set()
        pump_until(lambda: window.view.sharp is not light and at_its_zoom(window.view)
                   and window.view.whole.part.of == window.view.of, timeout=WAIT)
        self.assertEqual([pixel(piece.texture) for piece in (window.view.sharp, window.view.whole)], [(0, 0, 255, 255)] * 2)

    def test_what_cannot_be_drawn_is_said_in_words_and_the_source_can_be_read(self):
        self.engine.replies = {
            'faulty': {'error': {'reason': 'syntax', 'message': 'Expected a name', 'line': 3, 'hint': 'Write #59;'}},
            'gone': EngineError('The engine is gone')}
        for source, words in (('faulty', _('Line {0}: {1}').format(3, 'Expected a name') + '\nWrite #59;'),
                              ('gone', _('This diagram could not be drawn.'))):
            with self.subTest(source=source):
                window = self.opened(source, title='Given')
                pump_until(lambda: window.fault.get_mapped() and window.fault.get_text() == words, timeout=WAIT)
                self.assertFalse(window.picture.get_visible())
                self.assertFalse(window.zoom_in.get_sensitive())
                self.assertEqual(window.get_title(), 'Given')
                window.beside.set_active(True)
                pump_until(window.source_view.get_mapped, timeout=WAIT)
                window.close()

    def test_no_librsvg_is_said_too(self):
        with patch.object(raster, 'part', side_effect=raster.Unavailable('no Rsvg')):
            window = self.opened()
            pump_until(window.fault.get_mapped, timeout=WAIT)
        self.assertEqual(window.fault.get_text(), _('Diagrams cannot be drawn on this installation.'))


class PartTests(unittest.TestCase):
    def test_a_part_is_the_same_pixels_as_that_part_of_the_whole(self):
        svg = (FIXTURES / 'flowchart.light.svg').read_text(encoding='utf-8')
        width, height = (float(each) for each in svg.split('viewBox="')[1].split('"')[0].split()[2:])
        for scale in (0.7, 1, 2.3):
            whole = raster.pixels(svg, width, height, scale, 16_000_000, '#fafafb')
            seen = set()
            for x, y, wide, high in ((0, 0, 60, 40), (whole.get_width() // 3, whole.get_height() // 3, 120, 90), (whole.get_width() - 50, whole.get_height() - 45, 50, 45)):
                part = raster.part(svg, width, height, scale, x, y, wide, high, '#fafafb')
                data, stride = bytes(whole.get_data()), whole.get_stride()
                same = b''.join(data[(y + row) * stride + 4 * x:(y + row) * stride + 4 * (x + wide)] for row in range(high))
                self.assertEqual((part.get_width(), part.get_height()), (wide, high))
                most = max(abs(one - other) for one, other in zip(bytes(part.get_data()), same))
                self.assertLessEqual(most, 4, (scale, x, y))  # of 255: an edge that falls between two pixels
                seen.update(same)
            self.assertGreater(len(seen), 8)  # not empty places alone


class LargeTests(FullSize, ToolCase):
    """A flowchart of 1,000 nodes, 153,039 by 651 pixels, by the real renderer through the daemon's socket."""

    def test_a_flowchart_of_1000_nodes_is_read_to_its_far_corner(self):
        source = 'flowchart TD\n' + '\n'.join(f'  n{(n - 1) // 3}[Step {(n - 1) // 3}] --> n{n}[Step {n}]'
                                              for n in range(1, 1000))
        self.addCleanup(setattr, db, '_drawings', None)
        db.tell(self.context.engine)
        # A key's scrolling is animated: the place read before the next key would be one still moving.
        settings = Gtk.Settings.get_default()
        self.addCleanup(settings.set_property, 'gtk-enable-animations', settings.get_property('gtk-enable-animations'))
        settings.set_property('gtk-enable-animations', False)
        parent = Adw.Window(default_width=300, default_height=300)
        self.addCleanup(parent.destroy)
        parent.present()
        window = DiagramWindow(parent, source)
        window.set_default_size(700, 500)
        self.addCleanup(window.destroy)
        parts = []
        make = raster.part

        def part(*args):
            made = make(*args)
            parts.append(made.get_width() * made.get_height())
            return made
        with patch.object(raster, 'part', part):
            window.present()
            view = self.shown(window, timeout=DRAWN).view
            self.assertGreater(view.size[0], 100_000)
            self.assertAlmostEqual(view.zoom, view.get_width() / view.size[0])
            # By the keyboard alone.
            press(window, '1')
            self.shown(window, 1.0, DRAWN)
            self.assertGreater(min(self.corner(window)), 0)
            for key in ('End', '<Shift>End'):
                press(window, key)
            pump_until(lambda: self.place(window) == self.corner(window), timeout=WAIT)
            self.shown(window, 1.0, DRAWN)
            corner = (view.sharp.part.x + view.sharp.part.wide, view.sharp.part.y + view.sharp.part.high)
            fine = view.get_scale_factor()
            self.assertEqual(corner, tuple(view._all(fine)[4:]))
            for key, across, down in (('Up', 0, -1), ('Left', -1, 0), ('Right', 1, 0), ('Down', 0, 1),
                                      ('Page_Up', 0, -1), ('<Shift>Page_Up', -1, 0), ('<Shift>Page_Down', 1, 0),
                                      ('Page_Down', 0, 1), ('Home', 0, -1), ('<Shift>Home', -1, 0)):
                before = self.place(window)
                press(window, key)
                try:
                    pump_until(lambda: [(now > was) - (now < was) for now, was in zip(self.place(window), before)]
                               == [across, down], timeout=WAIT)
                except AssertionError:
                    raise AssertionError(f'{key}: from {before} to {self.place(window)}, the corner '
                                         f'{self.corner(window)}') from None
            pump_until(lambda: self.place(window) == (0, 0), timeout=WAIT)
            self.shown(window, 1.0, DRAWN)
            # By dragging alone, a hand's breadth at a time and then as far as it goes.
            for far in (300, 200_000):
                view.drag.emit('drag-begin', 600, 400)
                view.drag.emit('drag-update', -far, -far)
                view.drag.emit('drag-end', -far, -far)
                self.assertEqual(self.place(window), tuple(min(far, each) for each in self.corner(window)))
                self.shown(window, 1.0, DRAWN)
            view.zoom_to(8)
            self.shown(window, 8.0, DRAWN)
            self.assertLessEqual(max(parts), 1.5 * view.get_width() * fine * 1.5 * view.get_height() * fine + 10_000)
            press(window, 'F9')
            pump_until(window.text_view.get_mapped, timeout=DRAWN)
        window.close()
        pump_until(lambda: db.drawings().idle, timeout=WAIT)


if __name__ == '__main__':
    unittest.main()
