"""A Mermaid block drawn wherever Markdown is (step 20, WP-396). The block alone in a window, over a scripted engine: a reply that
streams, a faulty diagram, the change of style, a window closed while a drawing is on its way, the buttons and the files
saved, what is kept. Then the done test, with the real renderer: the six taught types in a chat, an agent, Quick Ask and the
plan's window. Needs a display, and for the last JavaScriptCore."""
from gettext import gettext as _
import os
import shutil
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from gi.repository import Adw, Gdk, Gio, GLib, Gtk

import test_ui
from src import diagram_block as db
from src.diagram_block import DiagramBlock
from src.diagrams import raster, settings
from src.engine import own
from src.engine import records as rec
from src.engine.artifacts import read_whole
from src.engine.errors import EngineError
from src.export import diagram_file_name
from src.markdown_view import MarkdownView
from src.widgets import feedback
from src.widgets import timeline as tl
from src.widgets.diagram_window import DiagramWindow
from test_chat_view import ToolCase, answer, calls, done, find, piece
from test_plan_window import PlanWindowCase, write
from test_quick_ask import QuickCase
from test_ui import pump_until

WAIT = 15
# The real renderer, its process started, on a slow machine.
DRAWN = 40
FIXTURES = Path(__file__).parent / 'fixtures' / 'diagrams'
SIX = {name: (FIXTURES / f'{name}.mmd').read_text(encoding='utf-8').rstrip('\n')
       for name in ('flowchart', 'sequence', 'class', 'state', 'er', 'agentflow')}
FLOW = 'flowchart TD\n  A --> B'


def fenced(source, language='mermaid'):
    return f'```{language}\n{source}\n```'


def blocks(widget):
    return find(widget, DiagramBlock)


def pictured(block):
    """Whether the block shows its picture, and nothing of the source."""
    return (block.picture.get_mapped() and block.picture.texture is not None and not block.picture.waiting.get_visible()
            and not block.code.get_mapped() and block.bar.get_mapped())


def settled_heights(widget):
    """The heights of the blocks under `widget`, or None until each has the one it asks for at its width."""
    found = blocks(widget)
    heights = [block.get_height() for block in found]
    return heights if found and all(block.get_width() and block.measure(Gtk.Orientation.VERTICAL, block.get_width())[0] == high
                                    for block, high in zip(found, heights)) else None


def as_code(block, note=None):
    """Whether the block shows its source as a code block, with its own button, and `note` below it."""
    return (block.code.get_mapped() and block.code._toolbar.get_mapped() and not block.picture.get_mapped()
            and not block.bar.get_mapped() and (block.note.get_text() if block.note.get_mapped() else None) == note)


class Engine:
    """An engine that draws: a box of `size` in the scheme's colour, or what `replies` holds for a source; each asking is
    kept, and waits for `gate`."""

    def __init__(self, size=(200, 100)):
        self.size = size
        self.replies = {}
        self.calls = []
        self.gate = threading.Event()
        self.gate.set()

    def draw_diagram(self, params):
        self.calls.append((params['source'], params['scheme']))
        if not self.gate.wait(WAIT * 2):
            raise RuntimeError('the answer was never let go')
        reply = self.replies.get(params['source'])
        if isinstance(reply, Exception):
            raise reply
        if reply is not None:
            return reply
        width, height = self.size
        colour = {'light': '#ff0000', 'dark': '#0000ff'}[params['scheme']]
        return {'type': 'flowchart-v2', 'width': width, 'height': height, 'text': 'A goes to B',
                'svg': f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="100%">'
                       f'<rect width="{width}" height="{height}" fill="{colour}"/></svg>'}


def pixel(texture):
    """The first pixel of a texture, as red, green, blue and alpha."""
    data = texture.save_to_png_bytes().get_data()
    import cairo
    import io
    surface = cairo.ImageSurface.create_from_png(io.BytesIO(data))
    blue, green, red, alpha = bytes(surface.get_data())[:4]
    return red, green, blue, alpha


def threads():
    return [each for each in threading.enumerate() if each.name.startswith('TureenDiagram')]


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class BlockCase(unittest.TestCase):
    def setUp(self):
        self.engine = Engine()
        self.addCleanup(setattr, db, '_drawings', None)
        db.tell(self.engine)
        self.addCleanup(self.ended)
        self.manager = Adw.StyleManager.get_default()
        self.addCleanup(self.manager.set_color_scheme, Adw.ColorScheme.DEFAULT)
        self.manager.set_color_scheme(Adw.ColorScheme.FORCE_LIGHT)

    def ended(self):
        """Every answer let go, and no thread left."""
        self.engine.gate.set()
        pump_until(lambda: not threads(), timeout=WAIT)

    def window(self, text='', width=700, **update):
        """A window with a view of `text`."""
        view = MarkdownView()
        window = Adw.Window(default_width=width, default_height=600)
        window.toast_overlay = Adw.ToastOverlay(child=Gtk.ScrolledWindow(child=view))
        window.set_content(window.toast_overlay)
        self.addCleanup(window.destroy)
        if text:
            view.update(text, **update)
        window.present()
        pump_until(view.get_mapped, timeout=WAIT)
        return window, view

    def drawn(self, view, count=1):
        pump_until(lambda: len(blocks(view)) == count and all(pictured(block) for block in blocks(view)), timeout=WAIT)
        return blocks(view)

    def click(self, button):
        pump_until(lambda: button.get_mapped() and button.get_sensitive(), timeout=WAIT)
        button.emit('clicked')

    def dark(self):
        self.manager.set_color_scheme(Adw.ColorScheme.FORCE_DARK)
        pump_until(self.manager.get_dark, timeout=WAIT)


class StreamTests(BlockCase):
    def test_a_streaming_block_is_code_until_its_fence_closes(self):
        text = 'Before.\n\n' + fenced(FLOW) + '\n\nAfter.'
        _window, view = self.window()
        closes = text.index('\n```\n') + 4
        for end in range(1, closes - 3):  # as far as the end of the source
            view.update(text[:end], streaming=True)
        block, = blocks(view)
        pump_until(lambda: as_code(block), timeout=WAIT)
        self.assertEqual((self.engine.calls, threads()), ([], []))
        self.assertEqual(block.code._raw_code, FLOW)
        self.engine.gate.clear()
        view.update(text[:closes], streaming=True)
        pump_until(lambda: self.engine.calls == [(FLOW, 'light')], timeout=WAIT)
        self.assertTrue(as_code(block))  # nothing else stands in between
        self.engine.gate.set()
        self.assertEqual(self.drawn(view), [block])
        for end in range(closes, len(text) + 1):
            view.update(text[:end], streaming=True)
        view.update(text)
        self.assertEqual(self.drawn(view), [block])
        self.assertEqual(self.engine.calls, [(FLOW, 'light')])

    def test_a_reply_that_ends_with_its_fence_open_is_drawn_as_it_stands(self):
        text = '~~~ Mermaid\n' + FLOW
        _window, view = self.window(text, streaming=True)
        pump_until(lambda: as_code(blocks(view)[0]), timeout=WAIT)
        self.assertEqual(self.engine.calls, [])
        view.update(text)
        self.drawn(view)
        self.assertEqual(self.engine.calls, [(FLOW, 'light')])

    def test_with_no_engine_told_the_block_is_code(self):
        db._drawings = None
        _window, view = self.window(fenced(FLOW))
        pump_until(lambda: as_code(blocks(view)[0]), timeout=WAIT)
        self.assertEqual(threads(), [])

    def test_an_engine_that_does_not_answer_leaves_code(self):
        self.engine.replies[FLOW] = EngineError('gone')
        _window, view = self.window(fenced(FLOW))
        pump_until(lambda: self.engine.calls and db.drawings().idle, timeout=WAIT)
        pump_until(lambda: as_code(blocks(view)[0]), timeout=WAIT)


class FaultTests(BlockCase):
    def test_a_faulty_diagram_is_code_with_what_is_wrong_below_it(self):
        self.engine.replies = {
            'syntax': {'error': {'reason': 'syntax', 'message': 'Expected a name', 'line': 3, 'column': 7}},
            'hinted': {'error': {'reason': 'syntax', 'message': 'Expected a name', 'line': 2, 'hint': 'Write #59;'}},
            'no line': {'error': {'reason': 'syntax', 'message': 'Nothing here'}}}
        said = {'syntax': _('Line {0}: {1}').format(3, 'Expected a name'),
                'hinted': _('Line {0}: {1}').format(2, 'Expected a name') + '\nWrite #59;', 'no line': 'Nothing here',
                'unsupported': _('Tureen cannot draw this type of diagram.'),
                'limit': _('This diagram is too large to draw.'), 'timeout': _('This diagram took too long to draw.'),
                'failed': _('This diagram could not be drawn.'),
                'unavailable': _('Diagrams cannot be drawn on this installation.')}
        for reason in own.DIAGRAM_REASONS[1:]:
            self.engine.replies[reason] = {'error': {'reason': reason, 'message': 'for a model'}}
        self.assertEqual(set(said) - {'hinted', 'no line'}, set(own.DIAGRAM_REASONS))
        _window, view = self.window('\n\n'.join(fenced(source) for source in said))
        pump_until(lambda: [as_code(block, said[block.source]) for block in blocks(view)] == [True] * len(said),
                   timeout=WAIT)
        self.assertEqual([block.source for block in blocks(view) if block.note.has_css_class('dim-label')], ['unavailable'])
        # Made again, each says at once what was wrong, and nothing is asked anew.
        asked = len(self.engine.calls)
        again = MarkdownView('\n\n'.join(fenced(source) for source in said))
        self.assertEqual([block.note.get_text() for block in blocks(again)], list(said.values()))
        view.append(again)
        pump_until(lambda: all(as_code(block, said[block.source]) for block in blocks(again)), timeout=WAIT)
        self.assertEqual(len(self.engine.calls), asked)

    def test_no_librsvg_is_said_as_no_diagrams_here(self):
        with patch.object(raster, 'pixels', side_effect=raster.Unavailable('no Rsvg')):
            _window, view = self.window(fenced(FLOW))
            pump_until(lambda: as_code(blocks(view)[0], _('Diagrams cannot be drawn on this installation.')), timeout=WAIT)


class DrawnTests(BlockCase):
    def test_the_change_of_style_draws_again_and_the_old_picture_stands_until_then(self):
        _window, view = self.window(fenced(FLOW))
        block, = self.drawn(view)
        light = block.picture.texture
        self.assertEqual(pixel(light), (255, 0, 0, 255))
        self.engine.gate.clear()
        self.dark()
        pump_until(lambda: self.engine.calls == [(FLOW, 'light'), (FLOW, 'dark')], timeout=WAIT)
        self.assertTrue(pictured(block))
        self.assertIs(block.picture.texture, light)
        self.engine.gate.set()
        pump_until(lambda: block.picture.texture is not light, timeout=WAIT)
        self.assertEqual(pixel(block.picture.texture), (0, 0, 255, 255))
        # Light again: kept, so not asked for.
        self.manager.set_color_scheme(Adw.ColorScheme.FORCE_LIGHT)
        pump_until(lambda: block.picture.texture is light, timeout=WAIT)
        self.assertEqual(len(self.engine.calls), 2)

    def test_a_window_closed_while_a_drawing_is_on_its_way(self):
        self.engine.gate.clear()
        window, view = self.window('\n\n'.join(fenced(f'{FLOW}{n}') for n in range(6)))
        pump_until(lambda: bool(self.engine.calls), timeout=WAIT)
        waiting = blocks(view)
        begun = threads()
        self.assertTrue(begun)
        window.close()
        pump_until(lambda: not view.get_mapped(), timeout=WAIT)
        with patch.object(DiagramBlock, '_answer', side_effect=AssertionError('told of its answer')) as told:
            self.engine.gate.set()
            pump_until(lambda: db.drawings().idle and not any(each.is_alive() for each in begun), timeout=WAIT)
            told.assert_not_called()
        self.assertEqual(threads(), [])
        self.assertEqual([block.picture.texture for block in waiting], [None] * 6)
        self.assertLess(len(self.engine.calls), 6)  # those not begun were not asked for

    def test_twenty_diagrams_are_drawn_and_the_main_loop_never_waits(self):
        text = '\n\n'.join(f'Number {n}.\n\n' + fenced(f'{FLOW}{n}') for n in range(20))
        self.engine.gate.clear()
        _window, view = self.window(text)
        pump_until(lambda: bool(self.engine.calls), timeout=WAIT)
        turns, longest, last = [], [0.0], [time.monotonic()]

        def turn():
            now = time.monotonic()
            longest[0], last[0] = max(longest[0], now - last[0]), now
            turns.append(now)
            return len(turns) < 30
        GLib.timeout_add(10, turn)
        pump_until(lambda: len(turns) == 30, timeout=WAIT)  # while the engine holds every answer
        self.assertFalse(any(pictured(block) for block in blocks(view)))
        self.assertLess(longest[0], 2.0)
        self.engine.gate.set()
        self.drawn(view, 20)
        self.assertEqual(sorted(self.engine.calls), sorted((f'{FLOW}{n}', 'light') for n in range(20)))
        # Made again, as a row bound again: each has its height and its picture at once, and nothing is asked.
        pump_until(lambda: settled_heights(view) is not None, timeout=WAIT)
        heights = settled_heights(view)
        self.assertGreater(min(heights), 100)
        again = MarkdownView(text)
        view.append(again)
        self.assertEqual([pictured(block) for block in blocks(again)], [True] * 20)
        self.assertEqual([block.measure(Gtk.Orientation.VERTICAL, view.get_width())[1] for block in blocks(again)], heights)
        view.remove(again)
        self.assertEqual([block.picture.texture for block in blocks(again)], [None] * 20)  # a view gone holds none
        # The pictures no longer kept: the size all the same, with the source in the picture's place until it is there.
        db.drawings()._pictures.clear()
        self.engine.gate.clear()
        view.append(again)
        self.assertTrue(all(block.picture.get_visible() and block.picture.waiting.get_visible()
                            and not block.code.get_visible() for block in blocks(again)))
        self.assertEqual([block.measure(Gtk.Orientation.VERTICAL, view.get_width())[1] for block in blocks(again)], heights)
        self.engine.gate.set()
        pump_until(lambda: all(pictured(block) for block in blocks(again)), timeout=WAIT)
        pump_until(lambda: settled_heights(again) == heights, timeout=WAIT)

    def test_a_wide_diagram_is_shrunk_in_its_shape_and_a_small_one_is_its_own_size(self):
        self.engine.size = (3000, 1500)
        _window, view = self.window(fenced(FLOW))
        block, = self.drawn(view)
        pump_until(lambda: block.picture.get_width() == view.get_width(), timeout=WAIT)
        self.assertLess(view.get_width(), 3000)
        self.assertLessEqual(abs(block.picture.get_height() - view.get_width() / 2), 1)
        self.engine.size = (90, 40)
        view.update(fenced(FLOW + 'C'))
        pump_until(lambda: pictured(blocks(view)[0]) and blocks(view)[0].picture.get_width() == 90, timeout=WAIT)
        self.assertEqual(blocks(view)[0].picture.get_height(), 40)

    def test_what_is_kept_is_bounded(self):
        self.engine.size = (100, 100)
        each = 4 * 100 * 100 + 4 * len('A goes to B')
        with patch.object(db, 'KEPT_BYTES', 3 * each), patch.object(db, 'PLACES', 5):
            _window, view = self.window('\n\n'.join(fenced(f'{FLOW}{n}') for n in range(8)))
            self.drawn(view, 8)
            kept = db.drawings()
            self.assertEqual((len(kept._pictures), kept._bytes, len(kept._places)), (3, 3 * each, 5))

    def test_a_screen_reader_is_told_the_title_or_the_type_and_the_text_form(self):
        self.assertEqual(db.label_of({'type': 'sequence', 'title': 'A parcel sent'}), 'A parcel sent')
        self.assertEqual([db.label_of({'type': kind}) for kind in ('flowchart-v2', 'classDiagram', 'er')],
                         [_('Diagram ({0})').format(word) for word in ('flowchart', 'class', 'er')])
        with patch.object(db.DiagramPicture, 'update_property') as told:
            _window, view = self.window(fenced(FLOW))
            self.drawn(view)
        told.assert_called_once_with([Gtk.AccessibleProperty.LABEL, Gtk.AccessibleProperty.DESCRIPTION],
                                     [_('Diagram ({0})').format('flowchart'), 'A goes to B'])
        self.assertEqual(blocks(view)[0].picture.get_accessible_role(), Gtk.AccessibleRole.IMG)

    def test_another_language_s_block_and_a_markdown_preview_are_as_they_were(self):
        self.engine.gate.clear()
        _window, view = self.window(fenced('x = 1', 'python') + '\n\n' + fenced('~~~mermaid\n' + FLOW + '\n~~~', 'markdown'))
        code, source = (child for child in find(view, Gtk.Box) if child.has_css_class('code-block')
                        and child.get_parent() is view)
        self.assertEqual((code._lang, code._raw_code, code._preview), ('python', 'x = 1', None))
        self.assertEqual([button.get_label() for button in find(code, Gtk.Button)], [_('Copy Code')])
        self.assertEqual(self.engine.calls, [])  # a preview not shown asks for nothing
        toggle, = find(source, Gtk.ToggleButton)[:1]
        toggle.set_active(True)
        self.engine.gate.set()
        self.drawn(source._preview)


class ButtonTests(BlockCase):
    def test_show_source_and_back_and_copy_source(self):
        window, view = self.window(fenced(FLOW))
        block, = self.drawn(view)
        self.click(block.show_source)
        pump_until(lambda: block.code.get_mapped() and not block.picture.get_mapped(), timeout=WAIT)
        self.assertFalse(block.code._toolbar.get_visible())
        self.assertEqual(block.code._raw_code, FLOW)
        self.assertTrue(block.bar.get_mapped())
        self.click(block.show_source)
        pump_until(lambda: pictured(block), timeout=WAIT)
        self.click(block.copy_source)
        clipboard, read = block.get_clipboard(), []
        pump_until(lambda: clipboard.get_content() is not None, timeout=WAIT)
        clipboard.read_text_async(None, lambda found, result: read.append(found.read_text_finish(result)))
        pump_until(lambda: bool(read), timeout=WAIT)
        self.assertEqual(read, [FLOW])

    def choose(self, block, words):
        """Save As… opened, and `words` chosen of its menu."""
        pump_until(block.save_as.get_mapped, timeout=WAIT)
        block.save_as.popup()

        def item():
            return next((each for each in self.widgets(block.save_as.get_popover()) if type(each).__gtype__.name ==
                         'GtkModelButton' and each.get_property('text') == words and each.get_mapped()), None)
        pump_until(lambda: item() is not None, timeout=WAIT)
        item().emit('clicked')

    def widgets(self, widget):
        return find(widget, Gtk.Widget)

    def test_save_as_writes_each_of_the_three_kinds(self):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, True)
        self.dark()
        self.engine.replies['titled'] = {**self.engine.draw_diagram({'source': 'titled', 'scheme': 'light'}), 'title': 'A/B'}
        self.engine.calls.clear()
        window, view = self.window(fenced('titled'))
        block, = self.drawn(view)
        offered, said, place = [], [], [folder]

        def save(dialog, parent, cancel, chosen):
            offered.append((dialog.get_title(), dialog.get_initial_name(), parent))
            chosen(dialog, None)
        with patch.object(Gtk.FileDialog, 'save', save), patch.object(
                Gtk.FileDialog, 'save_finish',
                lambda dialog, _result: Gio.File.new_for_path(os.path.join(place[0], dialog.get_initial_name()))), \
                patch.object(feedback, 'toast', lambda widget, words: said.append((widget, words))):
            for count, words in enumerate((_('SVG Image'), _('PNG Image'), _('Mermaid Text')), 1):
                self.choose(block, words)
                pump_until(lambda: len(said) == count, timeout=WAIT)
            self.assertEqual(offered, [(_('Save Diagram'), f'A_B.{kind}', window) for kind in ('svg', 'png', 'mmd')])
            self.assertEqual(said, [(window, _('Diagram saved'))] * 3)
            self.assertEqual(self.engine.calls, [('titled', 'dark'), ('titled', 'light'), ('titled', 'light')])
            files = {kind: (Path(folder) / f'A_B.{kind}').read_bytes() for kind in ('svg', 'png', 'mmd')}
            # An SVG that stands alone: its own size, and the light window's colour behind it.
            background = settings.COLOURS[settings.LIGHT]['background']
            self.assertIn(b' width="200" height="100" ', files['svg'])
            self.assertIn(f'<rect x="0" y="0" width="200" height="100" fill="{background}"/>'.encode(), files['svg'])
            self.assertEqual(files['mmd'], b'titled')
            self.assertEqual(files['png'][:8], b'\x89PNG\r\n\x1a\n')
            self.assertEqual([int.from_bytes(files['png'][at:at + 4], 'big') for at in (16, 20)], [400, 200])
            # A place that cannot be written, and an engine that has gone, are said in words.
            place[0] = os.path.join(folder, 'none such')
            self.choose(block, _('Mermaid Text'))
            pump_until(lambda: len(said) == 4, timeout=WAIT)
            place[0] = folder
            self.engine.replies['titled'] = EngineError('The engine is gone')
            self.choose(block, _('SVG Image'))
            pump_until(lambda: len(said) == 5, timeout=WAIT)
        words = _('The diagram could not be saved: {0}')
        self.assertTrue(said[3][1].startswith(words.split('{')[0]))
        self.assertEqual(said[4][1], words.format('The engine is gone'))
        self.assertEqual(diagram_file_name('', 'svg'), 'diagram.svg')


class RasterTests(unittest.TestCase):
    SVG = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 40 20" width="100%"><rect width="4" height="4"/></svg>'

    def test_a_png_is_twice_the_size_on_the_colour_given(self):
        import cairo
        import io
        surface = cairo.ImageSurface.create_from_png(io.BytesIO(raster.png(self.SVG, 40, 20, '#fafafb')))
        self.assertEqual((surface.get_width(), surface.get_height()), (80, 40))
        data = bytes(surface.get_data())
        self.assertEqual((data[:3], data[-4:-1]), (b'\0\0\0', bytes((0xfb, 0xfa, 0xfa))))

    def test_a_large_diagram_is_drawn_at_a_smaller_scale(self):
        self.assertEqual(raster.fitted(100, 50, 2, 1_000_000), 2)
        scale = raster.fitted(4000, 1000, 2, 1_000_000)
        self.assertAlmostEqual(4000 * 1000 * scale ** 2, 1_000_000)
        self.assertEqual(raster.fitted(100_000, 10, 2, 32_000_000), raster.LONGEST_SIDE / 100_000)
        self.assertEqual(raster.pixels(self.SVG, 40, 20, 1, 200).get_width(), 20)


# The done test, with the real renderer.

REPLY = '\n\n'.join(f'The {name}:\n\n{fenced(source)}' for name, source in SIX.items())


def six_drawn(widget):
    """Whether the six are pictures under `widget`; one with a fault is said at once."""
    found = blocks(widget)
    faults = [(block.source, block.fault.words) for block in found if block.fault is not None]
    if faults:
        raise AssertionError(f'Not drawn: {faults}')
    return [block.source for block in found] == list(SIX.values()) and all(pictured(block) for block in found)


def opens_and_closes_with(window, block):
    """Open shows the block's diagram at full size over `window`, and closing that closes it."""
    block.open.emit('clicked')
    found = [each for each in Gtk.Window.list_toplevels() if isinstance(each, DiagramWindow) and not each.closed]
    if [(each.source, each.get_transient_for()) for each in found] != [(block.source, window)]:
        raise AssertionError(f'Opened: {found}')
    pump_until(lambda: found[0].get_mapped() and found[0].view.ready, timeout=DRAWN)
    window.close()
    pump_until(lambda: found[0].closed and not found[0].get_mapped(), timeout=WAIT)


class ChatTests(ToolCase):
    def test_the_six_types_are_drawn_in_a_chat_kept_and_exported(self):
        window, tab = self.window()
        gate = threading.Event()
        self.addCleanup(gate.set)
        cut = REPLY.index('sequenceDiagram') + 20

        def chat(**kwargs):
            yield piece(REPLY[:cut])
            gate.wait(WAIT * 2)
            yield piece(REPLY[cut:])
            yield done()
        self.chat.side_effect = chat
        self.send(tab, 'Draw them.')
        # The first is drawn while the reply still streams; the second, whose fence is open, is code.
        pump_until(lambda: self.bubbles(tab) and len(blocks(self.bubbles(tab)[-1])) == 2
                   and pictured(blocks(self.bubbles(tab)[-1])[0]), timeout=DRAWN)
        self.assertFalse(blocks(self.bubbles(tab)[-1])[1].whole)
        gate.set()
        bubble = self.reply(tab, REPLY)
        pump_until(lambda: six_drawn(bubble), timeout=DRAWN)
        self.settled(tab)
        self.click(bubble.copy_button)
        clipboard, read = bubble.get_clipboard(), []
        pump_until(lambda: clipboard.get_content() is not None, timeout=WAIT)
        clipboard.read_text_async(None, lambda found, result: read.append(found.read_text_finish(result)))
        pump_until(lambda: bool(read), timeout=WAIT)
        self.assertEqual(read, [REPLY])
        made = self.runtime.engine.export_session({'contextId': tab.session_id, 'format': 'markdown'})
        self.assertIn(REPLY, read_whole(self.runtime.engine, made['artifactId'])[0].decode('utf-8'))
        # Opened again, its rows are bound anew: the same heights, with nothing asked of the engine.
        pump_until(lambda: settled_heights(bubble) is not None, timeout=WAIT)
        heights, session = settled_heights(bubble), tab.session_id
        self.close_tab(tab)
        with patch.object(self.runtime.engine, 'draw_diagram', side_effect=AssertionError('asked again')) as asked:
            tab = self.reopen(window, session)
            pump_until(lambda: self.bubbles(tab) and six_drawn(self.bubbles(tab)[-1]), timeout=WAIT)
            asked.assert_not_called()
        pump_until(lambda: settled_heights(self.bubbles(tab)[-1]) == heights, timeout=WAIT)


class PlanAndAgentTests(PlanWindowCase):
    def test_the_six_types_are_drawn_in_an_agent_and_in_the_plan_s_window(self):
        window, _first = self.window()
        tab = self.tab(window)
        self.scripted(calls(write('# Six\n\n' + REPLY)), answer(REPLY))
        self.begin(tab, 'Plan it.')
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)

        def row():
            rows = self.rows(tab, tl.ASSISTANT)
            return test_ui.shown_row(tab.timeline, rows[-1].id) if rows else None
        pump_until(lambda: row() is not None and six_drawn(row()), timeout=DRAWN)
        plan = self.open_from_page(tab, 1)
        pump_until(lambda: six_drawn(plan.view), timeout=DRAWN)
        opens_and_closes_with(plan, blocks(plan.view)[0])


class QuickAskTests(QuickCase):
    def test_the_six_types_are_drawn_in_quick_ask(self):
        self.set_default_model()
        self.script.append(lambda _kwargs: iter([piece(REPLY), done()]))
        quick = self.opened()
        quick.present()
        exchange = self.answered(quick, 'Draw them.')
        pump_until(lambda: six_drawn(exchange.answer), timeout=DRAWN)
        opens_and_closes_with(quick, blocks(exchange.answer)[0])


if __name__ == '__main__':
    unittest.main()
