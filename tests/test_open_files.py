"""Open with (WP-205, WP-206): files handed to the application's `Open`, as the desktop's Open With and `tureen %U`
hand them over, each read through Gio and decided by its content (`open_files`). An image attaches to a new chat as
attaching it there by hand would; a document (a PDF, or UTF-8 text) is asked about in one question: Attach puts a
text file's text into a new chat's composer as `tureen chat --file` does, Import opens the library's Add Files with
it in it. Nothing is sent; what is not opened is said in one toast, each file by its name. The files are ones the
test made under a temporary folder; the hosts and the embedding model are scripted. The window tests need a
display."""
from gettext import gettext as _
import base64
import tempfile
import threading
import unittest
import uuid
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from gi.repository import Adw, Gdk, Gio, GLib

import image_kit
import store_reads
from provider_fixture import provider_patch
from src import image_files, knowledge, open_files, sent_files, session_links
from src.engine import wire
from src.main import TureenApplication
from src.runtime import Runtime
from src.window import TureenWindow
from test_ui import pump_until, wait_for_model

WAIT = 15
# Tiny images of the four types, as bytes: a 1×1 baseline JPEG with no tables of its own, a 1×1 GIF and a 1×1
# lossless WebP. The PNGs are made by GTK (`png`).
JPEG = base64.b64decode('/9j/4AAQSkZJRgABAQEASABIAAD/2wBDAP//////////////////////////////////////////////////////'
                        '////////////////////////////////wgALCAABAAEBAREA/8QAFBABAAAAAAAAAAAAAAAAAAAAAP/aAAgBAQABPxA=')
GIF = bytes.fromhex('47494638396101000100800000000000ffffff21f90401000000002c00000000010001000002024401003b')
WEBP = base64.b64decode('UklGRhoAAABXRUJQVlA4TA0AAAAvAAAAEAcQERGIiP4HAA==')


def pdf(words='Hello'):
    """A one-page PDF that says `words`, its cross-reference table counted here."""
    stream = f'BT /F1 12 Tf 72 720 Td ({words}) Tj ET'.encode('ascii')
    objects = [b'<< /Type /Catalog /Pages 2 0 R >>', b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
               b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R '
               b'/Resources << /Font << /F1 5 0 R >> >> >>',
               b'<< /Length %d >>\nstream\n' % len(stream) + stream + b'\nendstream',
               b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>']
    data, offsets = b'%PDF-1.4\n', []
    for number, body in enumerate(objects, 1):
        offsets.append(len(data))
        data += b'%d 0 obj\n' % number + body + b'\nendobj\n'
    table = len(data)
    data += b'xref\n0 %d\n0000000000 65535 f \n' % (len(objects) + 1)
    data += b''.join(b'%010d 00000 n \n' % offset for offset in offsets)
    return data + b'trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n' % (len(objects) + 1, table)


PDF = pdf()
TEXT = 'Plain words, and a café.\n'.encode('utf-8')
MARKDOWN = b'# Notes\n\n- one\n- two\n'
# Text no longer: a NUL byte, and bytes that are not UTF-8.
BINARY = b'Looks like words\x00\x01\x02 then not'
LATIN = 'caf\xe9 au lait'.encode('latin-1')


def png(red=255):
    """A 2×2 PNG, its colour set by `red`, made by GTK."""
    pixels = GLib.Bytes.new(bytes([red, 0, 0, 255] * 4))
    return Gdk.MemoryTexture.new(2, 2, Gdk.MemoryFormat.R8G8B8A8, pixels, 8).save_to_png_bytes().get_data()


def encoded(data):
    return base64.b64encode(data).decode('ascii')


def decodes(data):
    """Whether GTK here can show `data` as an image, as the chat's attaching reads it."""
    try:
        Gdk.Texture.new_from_bytes(GLib.Bytes.new(data))
        return True
    except GLib.Error:
        return False


class Files:
    """Files under a temporary folder, each made by the test."""

    def __init__(self, case):
        self.folder = tempfile.TemporaryDirectory()
        case.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name)

    def __call__(self, name, data=b''):
        path = self.path / name
        if data is None:
            path.mkdir()
        else:
            path.write_bytes(data)
        return Gio.File.new_for_path(str(path))

    def missing(self, name):
        return Gio.File.new_for_path(str(self.path / name))


class ReadTests(unittest.TestCase):
    """What a file is, read through Gio and decided by its first bytes, never its name."""

    def setUp(self):
        self.files = Files(self)

    def test_the_four_images_are_images_by_their_content_whatever_their_name(self):
        for name, data in [('a.png', b'\x89PNG\r\n\x1a\n' + bytes(32)), ('b.jpg', JPEG), ('c.gif', GIF),
                           ('d.webp', WEBP), ('e.txt', JPEG), ('f', GIF)]:
            with self.subTest(name=name):
                opened = open_files.read(self.files(name, data))
                self.assertEqual((opened.name, opened.kind, opened.data, opened.refused),
                                 (name, open_files.IMAGE, data, ''))

    def test_what_is_no_image_pdf_or_text_is_refused_by_name(self):
        for name, data in [('icon.bmp', b'BM' + bytes(60)), ('notes.txt', BINARY), ('menu.md', LATIN),
                           ('late.txt', b'a' * 5000 + b'\x00'), ('torn.txt', 'é'.encode('utf-8')[:1])]:
            with self.subTest(name=name):
                opened = open_files.read(self.files(name, data))
                self.assertEqual((opened.kind, opened.data), (None, b''))
                self.assertEqual(opened.refused, _('“{0}” is not a file Tureen opens.').format(name))

    def test_utf_8_text_is_text_whatever_its_name(self):
        # Plain text and Markdown are not told apart; other UTF-8 text, an empty file, and a character the first
        # bytes read cut in two, are text too.
        for name, data in [('a.txt', TEXT), ('b.md', MARKDOWN), ('c.py', b'print("source")\n'), ('d.png', TEXT),
                           ('logo.svg', b'<svg xmlns="http://www.w3.org/2000/svg"/>'), ('empty.txt', b''),
                           ('long.txt', 'é'.encode('utf-8') * 3000)]:
            with self.subTest(name=name):
                file = self.files(name, data)
                opened = open_files.read(file)
                self.assertEqual((opened.name, opened.kind, opened.data, opened.refused),
                                 (name, open_files.TEXT, data, ''))
                self.assertIs(opened.file, file)

    def test_a_pdf_is_a_pdf_by_its_first_bytes_and_its_bytes_are_not_held(self):
        for name in ('report.pdf', 'report.txt', 'report'):
            with self.subTest(name=name):
                file = self.files(name, PDF)
                opened = open_files.read(file)
                self.assertEqual((opened.kind, opened.data, opened.refused), (open_files.PDF, b'', ''))
                self.assertIs(opened.file, file)

    def test_what_each_content_is_decided_as(self):
        for data, kind in [(PDF, open_files.PDF), (JPEG, open_files.IMAGE), (GIF, open_files.IMAGE),
                           (WEBP, open_files.IMAGE), (TEXT, open_files.TEXT), (MARKDOWN, open_files.TEXT),
                           (BINARY, None), (LATIN, None), (b'BM' + bytes(60), None)]:
            with self.subTest(data=data[:12]):
                self.assertEqual(open_files.kind_of(data), kind)
        # The first bytes alone: a character cut at their end is no fault.
        self.assertEqual(open_files.kind_of('é'.encode('utf-8')[:1], whole=False), open_files.TEXT)
        self.assertIsNone(open_files.kind_of('é'.encode('utf-8')[:1]))

    def test_a_document_over_its_limit_is_refused(self):
        # A text file may hold what `--file` takes (the wire's line); a PDF what the library's import takes.
        self.assertEqual((open_files.most_of(open_files.TEXT), open_files.most_of(open_files.PDF)),
                         (wire.LINE_LIMIT, knowledge.MAX_FILE))
        with patch.object(wire, 'LINE_LIMIT', 4096), patch.object(knowledge, 'MAX_FILE', 4096):
            found = [open_files.read(self.files(name, data)) for name, data in [
                ('big.txt', b'a' * 4097), ('exact.txt', b'a' * 4096),
                ('big.pdf', PDF + b' ' * (4097 - len(PDF))), ('exact.pdf', PDF + b' ' * (4096 - len(PDF)))]]
        self.assertEqual([entry.refused for entry in found],
                         [_('“{0}” is larger than {1}.').format('big.txt', sent_files.size_words(4096)), '',
                          _('“{0}” is larger than {1}.').format('big.pdf', sent_files.size_words(4096)), ''])
        self.assertEqual([entry.kind for entry in found], [None, open_files.TEXT, None, open_files.PDF])

    def test_an_address_of_the_web_is_refused_and_never_fetched(self):
        for uri in ('https://example.invalid/picture.png', 'HTTP://example.invalid/picture.png',
                    'ftp://example.invalid/picture.png'):
            with self.subTest(uri=uri):
                opened = open_files.read(Gio.File.new_for_uri(uri))
                # Not "could not be read", which is what a fetch that failed would say.
                self.assertEqual((opened.kind, opened.refused),
                                 (None, _('“{0}” is not a file Tureen opens.').format('picture.png')))

    def test_a_folder_a_missing_file_and_one_too_large_are_refused(self):
        with patch.object(sent_files, 'IMAGE_BYTES', 4096):
            big = self.files('big.png', b'\x89PNG\r\n\x1a\n' + bytes(4096))
            exact = self.files('exact.png', b'\x89PNG\r\n\x1a\n' + bytes(4088))
            found = [open_files.read(file) for file in (self.files('pictures', None), self.files.missing('gone.png'),
                                                        big, exact)]
        self.assertEqual([entry.refused for entry in found],
                         [_('“{0}” is a folder.').format('pictures'), _('“{0}” could not be read.').format('gone.png'),
                          _('“{0}” is larger than {1}.').format('big.png', sent_files.size_words(4096)), ''])
        self.assertEqual(len(found[3].data), 4096)

    def test_an_image_its_decoding_refuses_could_not_be_read(self):
        def refuse(raw):
            raise GLib.Error('damaged')
        opened = open_files.read(self.files('torn.png', png()), decode=refuse)
        self.assertEqual((opened.kind, opened.refused), (None, _('“{0}” could not be read.').format('torn.png')))

    def test_an_image_over_the_bound_could_not_be_read_and_is_never_decoded(self):
        # The window's decoding (`image_files.texture`), as Open With hands it in.
        with image_kit.watched_decoding() as seen:
            opened = open_files.read(self.files('huge.png', image_kit.HUGE), decode=image_files.texture)
            small = open_files.read(self.files('small.png', png()), decode=image_files.texture)
        self.assertEqual((opened.kind, opened.refused), (None, _('“{0}” could not be read.').format('huge.png')))
        self.assertEqual((small.kind, small.refused), (open_files.IMAGE, ''))
        self.assertFalse(image_kit.reached(seen))
        self.assertIn(bytes(png()), seen)

    def test_the_refusals_are_one_line_a_file(self):
        found = open_files.read_all([self.files('a.png', png()), self.files('b.txt', BINARY), self.files('c', None)])
        self.assertEqual(open_files.refusals(found), '\n'.join([_('“{0}” is not a file Tureen opens.').format('b.txt'),
                                                                 _('“{0}” is a folder.').format('c')]))
        self.assertEqual(open_files.refusals(found[:1]), '')

    def test_the_command_and_open_with_put_a_text_file_in_a_prompt_in_one_way(self):
        self.assertEqual(sent_files.named_text('notes.md', '# Notes'), 'notes.md:\n# Notes')
        root = Path(__file__).resolve().parents[1] / 'src'
        for path in (root / 'cli' / 'chat.py', root / 'window.py'):
            with self.subTest(path=path.name):
                self.assertIn('named_text(', path.read_text())
        self.assertNotIn(":\\n{text}", (root / 'cli' / 'chat.py').read_text())

    def test_one_limit_for_every_image_the_chat_attaches(self):
        self.assertEqual(sent_files.IMAGE_BYTES, 50 * 1024 * 1024)
        root = Path(__file__).resolve().parents[1] / 'src'
        for path in (root / 'widgets' / 'chat_input.py', root / 'open_files.py'):
            with self.subTest(path=path.name):
                self.assertNotIn('1024 * 1024 +', path.read_text())
                self.assertIn('sent_files.IMAGE_BYTES', path.read_text())


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class OpenTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # GIF and WebP are decoded by gdk-pixbuf's loaders, which the build's sandbox cannot start (glycin runs
        # each in a sandbox of its own): there, a texture stands in for the loader, and only for those bytes.
        cls.stand_ins = {data for data in (JPEG, GIF, WEBP) if not decodes(data)}

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.runtime = Runtime(self.temp.name).start()
        self.context = self.runtime.context
        self.storage = self.context.storage
        self.engine = self.runtime.engine
        self.stack = ExitStack()
        for name, value in [('list_models', ['test']), ('list_decision_models', []), ('list_image_models', [])]:
            self.stack.enter_context(provider_patch(name, return_value=value))
        self.capabilities = ['completion', 'vision']
        self.stack.enter_context(provider_patch('show_model', side_effect=lambda *args, **kwargs:
                                                {'capabilities': list(self.capabilities)}))
        if self.stand_ins:
            original = Gdk.Texture.new_from_bytes
            def new_from_bytes(raw):
                if raw.get_data() in self.stand_ins:
                    return Gdk.MemoryTexture.new(1, 1, Gdk.MemoryFormat.R8G8B8A8, GLib.Bytes.new(bytes(4)), 4)
                return original(raw)
            self.stack.enter_context(patch.object(Gdk.Texture, 'new_from_bytes', side_effect=new_from_bytes))
        self.app = TureenApplication('0.0.0')
        # Its own name, so that the test never reaches a running Tureen.
        self.app.set_application_id('io.github.jackrabbithanna.Tureen.Test' + uuid.uuid4().hex)
        self.app.set_flags(self.app.get_flags() | Gio.ApplicationFlags.NON_UNIQUE)
        self.app.register(None)
        self.said: list = []
        say = TureenWindow.say
        self.stack.enter_context(patch.object(TureenWindow, 'say', autospec=True,
                                              side_effect=lambda window, words: (self.said.append(words),
                                                                                 say(window, words))))
        self.files = Files(self)
        self.addCleanup(self.close)

    def close(self):
        window = self.app.main_window()
        tabs = window.tabs() if window else []
        for tab in tabs:
            tab.draft.close(discard=True)
            tab.chat_input.cancel_fetches()
        pump_until(lambda: self.context.services.idle and all(getattr(t, 'request', None) is None for t in tabs),
                   timeout=WAIT)
        pump_until(lambda: store_reads.settled(self.storage) and not self.storage.pending_callbacks, timeout=WAIT)
        self.runtime.stop()
        for window in self.app.get_windows():
            window.destroy()
        self.stack.close()
        self.temp.cleanup()

    def make_window(self):
        window = TureenWindow(application=self.app, context=self.runtime.window_context())
        window.present()
        pump_until(lambda: self.context.services.idle, timeout=WAIT)
        return window

    def open(self, *files):
        """The files as the desktop hands them over: `Open`, which GApplication gives `do_open`."""
        self.app.open(list(files), '')

    def sending(self):
        """The engine's `send`, watched: opening a file never calls it."""
        return patch.object(self.engine, 'send', wraps=self.engine.send)

    @staticmethod
    def selected(window):
        section = window.visible_section()
        page = section.tab_view.get_selected_page() if section else None
        return page.get_child() if page else None

    def attached(self, window, before, count):
        """The one new chat that holds `count` images, read and shown; it is the tab selected."""
        def found():
            new = [tab for tab in window.tabs() if tab not in before]
            return (len(new) == 1 and not new[0].chat_input.pending_imports
                    and len(new[0].chat_input.restored_images) == count and self.selected(window) is new[0])
        pump_until(found, timeout=WAIT)
        tab, = [tab for tab in window.tabs() if tab not in before]
        self.assertEqual(tab.mode, 'chat')
        return tab

    def assert_draft_holds(self, tab, images):
        pump_until(lambda: (store_reads.get_draft(self.storage, tab.draft.id) or {}).get('images') == images,
                   timeout=WAIT)

    def assert_nothing_sent(self, send):
        pump_until(lambda: self.context.services.idle, timeout=WAIT)
        send.assert_not_called()
        self.assertEqual(self.engine.list_tasks({'pageSize': 100})['tasks'], [])
        for tab in self.app.main_window().tabs():
            self.assertIsNone(tab.request)

    # In a window already open.

    def test_one_image_opens_a_new_chat_with_it_attached_and_sends_nothing(self):
        window = self.make_window()
        before = window.tabs()
        image = png()
        with self.sending() as send, patch.object(window, 'present', wraps=window.present) as present:
            self.open(self.files('photo.png', image))
            tab = self.attached(window, before, 1)
            present.assert_called_once()
            self.assertEqual(tab.chat_input.restored_images, [encoded(image)])
            self.assertTrue(tab.chat_input.image_preview_scrolled.get_visible())
            self.assert_draft_holds(tab, [encoded(image)])
            self.assertEqual(tab.chat_input.entry.read_draft(), '')
            self.assert_nothing_sent(send)
        self.assertEqual(len(window.tabs()), len(before) + 1)
        self.assertEqual(self.said, [])
        self.assertEqual(window.get_dialogs().get_n_items(), 0)

    def test_three_images_in_one_open_attach_to_one_new_chat(self):
        window = self.make_window()
        before = window.tabs()
        images = [png(10), JPEG, png(200)]
        with self.sending() as send:
            self.open(*(self.files(name, data) for name, data in zip(('one.png', 'two.jpg', 'three.png'), images)))
            tab = self.attached(window, before, 3)
            self.assertEqual(tab.chat_input.restored_images, [encoded(data) for data in images])
            self.assert_draft_holds(tab, [encoded(data) for data in images])
            self.assert_nothing_sent(send)
        self.assertEqual(len(window.tabs()), len(before) + 1)
        self.assertEqual(self.said, [])

    def test_each_of_the_four_types_attaches(self):
        window = self.make_window()
        for name, data in [('a.png', png()), ('b.jpeg', JPEG), ('c.gif', GIF), ('d.webp', WEBP)]:
            with self.subTest(name=name):
                before = window.tabs()
                self.open(self.files(name, data))
                tab = self.attached(window, before, 1)
                self.assertEqual(tab.chat_input.restored_images, [encoded(data)])
        self.assertEqual(self.said, [])

    def test_names_that_lie_are_read_past_and_the_good_file_still_attaches(self):
        # Bytes in a `.png` that are no image, PDF or text are refused. A PNG named `.txt` attaches: its content is one.
        window = self.make_window()
        before = window.tabs()
        image = png()
        with self.sending() as send:
            self.open(self.files('holiday.png', BINARY),
                      self.files('scan.txt', image))
            tab = self.attached(window, before, 1)
            self.assertEqual(tab.chat_input.restored_images, [encoded(image)])
            pump_until(lambda: bool(self.said), timeout=WAIT)
            self.assert_nothing_sent(send)
        self.assertEqual(self.said, [_('“{0}” is not a file Tureen opens.').format('holiday.png')])
        self.assertEqual(len(window.tabs()), len(before) + 1)

    def test_one_too_large_opens_nothing_and_says_so(self):
        window = self.make_window()
        before = window.tabs()
        with patch.object(sent_files, 'IMAGE_BYTES', 4096), \
                patch.object(window, 'present', wraps=window.present) as present:
            self.open(self.files('huge.png', b'\x89PNG\r\n\x1a\n' + bytes(4096)))
            pump_until(lambda: bool(self.said), timeout=WAIT)
            present.assert_called_once()
        self.assertEqual(self.said, [_('“{0}” is larger than {1}.').format('huge.png', sent_files.size_words(4096))])
        self.assertEqual(window.tabs(), before)

    def test_a_folder_and_a_file_that_does_not_exist_open_nothing_in_one_toast(self):
        window = self.make_window()
        before = window.tabs()
        with patch.object(window, 'present', wraps=window.present) as present:
            self.open(self.files('Pictures', None), self.files.missing('gone.png'),
                      self.files('torn.png', b'\x89PNG\r\n\x1a\n' + b'no chunks follow'))
            pump_until(lambda: bool(self.said), timeout=WAIT)
            present.assert_called_once()
        self.assertEqual(self.said, ['\n'.join([_('“{0}” is a folder.').format('Pictures'),
                                                _('“{0}” could not be read.').format('gone.png'),
                                                _('“{0}” could not be read.').format('torn.png')])])
        self.assertEqual(window.tabs(), before)

    def test_an_image_over_the_bound_opens_nothing_and_could_not_be_read(self):
        window = self.make_window()
        before = window.tabs()
        with image_kit.watched_decoding() as seen:
            self.open(self.files('huge.png', image_kit.HUGE))
            pump_until(lambda: bool(self.said), timeout=WAIT)
        self.assertEqual(self.said, [_('“{0}” could not be read.').format('huge.png')])
        self.assertEqual(window.tabs(), before)
        self.assertFalse(image_kit.reached(seen))

    def test_a_link_and_a_file_together_open_the_session_and_a_new_chat(self):
        from src.chat_run import send_params
        from src.engine import records as rec
        from src.records import ModelTarget, RequestSettings
        host = self.storage.get_all_hosts()[0]
        with provider_patch('chat', return_value=iter([{'message': {'content': 'Stored answer'}, 'done': True}])):
            task = self.engine.send(send_params(RequestSettings(ModelTarget(host['id'], None, 'test')), 'Stored'))
            pump_until(lambda: self.engine.get_task({'id': task['id']})['status']['state'] in rec.TERMINAL,
                       timeout=WAIT)
        session = task['contextId']
        window = self.make_window()
        before = window.tabs()
        runs = self.engine.list_tasks({'pageSize': 100})['tasks']
        image = png()
        with self.sending() as send:
            self.open(Gio.File.new_for_uri(session_links.link(session)), self.files('photo.png', image))
            pump_until(lambda: any(getattr(tab.strategy, 'chat_id', None) == session for tab in window.tabs())
                       and any(tab.chat_input.restored_images for tab in window.tabs()), timeout=WAIT)
            pump_until(lambda: self.context.services.idle, timeout=WAIT)
            send.assert_not_called()
        opened = [tab for tab in window.tabs() if getattr(tab.strategy, 'chat_id', None) == session]
        chats = [tab for tab in window.tabs() if tab.chat_input.restored_images]
        self.assertEqual(len(opened), 1)
        self.assertEqual(len(chats), 1)
        self.assertIsNone(chats[0].strategy.chat_id)
        self.assertEqual(chats[0].chat_input.restored_images, [encoded(image)])
        self.assertEqual(len(window.tabs()), len(before) + 2)
        self.assertEqual(self.engine.list_tasks({'pageSize': 100})['tasks'], runs)
        self.assertEqual(self.said, [])

    def test_a_model_that_takes_no_images_is_what_attaching_by_hand_does(self):
        # The new chat's model is not known yet as the images arrive: they attach, as an image pasted then does, and
        # once the model is known to take none the chat says so and will not send. Into a chat whose model is
        # known, Open is refused as a paste is, in the chat's words.
        self.capabilities = ['completion']
        window = self.make_window()
        before = window.tabs()
        image = png()
        with self.sending() as send:
            self.open(self.files('photo.png', image))
            tab = self.attached(window, before, 1)
            wait_for_model(tab)
            composer = tab.chat_input
            pump_until(lambda: composer.image_support is False and composer.capability_notice.get_visible(),
                       timeout=WAIT)
            self.assertIn(_('This model does not support images.'), composer.capability_notice.get_text())
            self.assertEqual(composer.attach_button.get_tooltip_text(), _('Attach a PDF'))
            composer.entry.restore_draft('What is in this picture?')
            tab._changed()
            self.assertFalse(composer.send_button.get_sensitive())
            tab.send()
            told = []
            with patch('src.widgets.feedback.toast', side_effect=lambda widget, words: told.append(words)):
                window.open_files([self.files('more.png', png(9))], chat=tab)
                pump_until(lambda: bool(told), timeout=WAIT)
            self.assertEqual(told, [_('This model does not support images.')])
            self.assertEqual(composer.restored_images, [encoded(image)])
            self.assert_nothing_sent(send)
        self.assertEqual(self.said, [])

    # Documents (WP-206).

    def dialogs(self, window):
        found = window.get_dialogs()
        return [found.get_item(n) for n in range(found.get_n_items())]

    def asked(self, window):
        """The one question about the documents opened, once it is shown."""
        pump_until(lambda: [type(dialog) for dialog in self.dialogs(window)] == [Adw.AlertDialog], timeout=WAIT)
        question, = self.dialogs(window)
        self.assertEqual((question.get_default_response(), question.get_close_response()), ('cancel', 'cancel'))
        return question

    @staticmethod
    def offered(question):
        return [response for response in ('attach', 'import', 'cancel') if question.has_response(response)]

    @staticmethod
    def answer(question, response):
        """`response` chosen, as its button does: the question says it and is gone."""
        question.emit('response', response)
        question.force_close()

    def drafts(self):
        with self.engine.run_store._get_conn() as conn:
            return conn.execute('SELECT count(*) FROM drafts').fetchone()[0]

    def holding(self, window, before, text):
        """The one new chat whose composer holds `text`, selected, its draft stored with it."""
        def found():
            new = [tab for tab in window.tabs() if tab not in before]
            return len(new) == 1 and new[0].chat_input.entry.read_draft() == text and self.selected(window) is new[0]
        pump_until(found, timeout=WAIT)
        tab, = [tab for tab in window.tabs() if tab not in before]
        self.assertEqual(tab.mode, 'chat')
        pump_until(lambda: (store_reads.get_draft(self.storage, tab.draft.id) or {}).get('text') == text,
                   timeout=WAIT)
        return tab

    def test_a_text_file_and_a_markdown_file_each_ask_and_attach_puts_the_text_in_a_new_chat(self):
        window = self.make_window()
        for name, data in [('notes.txt', TEXT), ('notes.md', MARKDOWN)]:
            with self.subTest(name=name), self.sending() as send:
                before = window.tabs()
                self.open(self.files(name, data))
                question = self.asked(window)
                self.assertEqual(self.offered(question), ['attach', 'import', 'cancel'])
                self.assertEqual(question.get_heading(), _('Open “{0}”?').format(name))
                self.assertEqual(window.tabs(), before)  # nothing opens until it is answered
                self.answer(question, 'attach')
                tab = self.holding(window, before, sent_files.named_text(name, data.decode('utf-8')))
                self.assertEqual(tab.chat_input.restored_images, [])
                self.assert_nothing_sent(send)
                pump_until(lambda: not self.dialogs(window), timeout=WAIT)
        self.assertEqual(self.said, [])

    def test_a_pdf_is_offered_only_import_and_cancel_whatever_its_name(self):
        window = self.make_window()
        for name in ('report.pdf', 'report.txt'):
            with self.subTest(name=name):
                before = window.tabs()
                self.open(self.files(name, PDF))
                question = self.asked(window)
                self.assertEqual(self.offered(question), ['import', 'cancel'])
                self.assertIn(_('A PDF can only be imported into a collection.'), question.get_body())
                question.close()
                pump_until(lambda: not self.dialogs(window), timeout=WAIT)
                self.assertEqual(window.tabs(), before)
        self.assertEqual(self.said, [])

    def test_cancel_does_nothing(self):
        window = self.make_window()
        pump_until(lambda: store_reads.settled(self.storage), timeout=WAIT)
        before, drafts = window.tabs(), self.drafts()
        with self.sending() as send:
            self.open(self.files('notes.txt', TEXT))
            question = self.asked(window)
            question.close()  # Cancel, the close response
            pump_until(lambda: not self.dialogs(window) and self.context.services.idle
                       and store_reads.settled(self.storage), timeout=WAIT)
            self.assert_nothing_sent(send)
        self.assertEqual(window.tabs(), before)
        self.assertEqual(self.drafts(), drafts)
        self.assertEqual(self.said, [])

    def test_a_text_file_binary_inside_is_refused(self):
        window = self.make_window()
        before = window.tabs()
        self.open(self.files('notes.txt', BINARY), self.files('menu.md', LATIN))
        pump_until(lambda: bool(self.said), timeout=WAIT)
        self.assertEqual(self.said, ['\n'.join([_('“{0}” is not a file Tureen opens.').format('notes.txt'),
                                                _('“{0}” is not a file Tureen opens.').format('menu.md')])])
        self.assertEqual(self.dialogs(window), [])
        self.assertEqual(window.tabs(), before)

    def test_one_over_its_limit_is_refused_and_asks_nothing(self):
        window = self.make_window()
        before = window.tabs()
        with patch.object(wire, 'LINE_LIMIT', 4096), patch.object(knowledge, 'MAX_FILE', 4096):
            self.open(self.files('long.txt', b'a' * 5000), self.files('long.pdf', PDF + b' ' * 5000))
            pump_until(lambda: bool(self.said), timeout=WAIT)
        self.assertEqual(self.said, ['\n'.join([
            _('“{0}” is larger than {1}.').format('long.txt', sent_files.size_words(4096)),
            _('“{0}” is larger than {1}.').format('long.pdf', sent_files.size_words(4096))])])
        self.assertEqual(self.dialogs(window), [])
        self.assertEqual(window.tabs(), before)

    def test_several_documents_one_question_and_attach_leaves_the_pdf_out_saying_so(self):
        window = self.make_window()
        before = window.tabs()
        with self.sending() as send:
            self.open(self.files('a.txt', TEXT), self.files('report.pdf', PDF), self.files('b.md', MARKDOWN))
            question = self.asked(window)
            self.assertEqual(self.offered(question), ['attach', 'import', 'cancel'])
            self.assertEqual(question.get_heading(), _('Open Documents?'))
            self.assertIn(_('{0} documents: {1}').format(3, 'a.txt, report.pdf, b.md'), question.get_body())
            self.assertIn(_('A PDF can only be imported into a collection.'), question.get_body())
            self.answer(question, 'attach')
            self.holding(window, before, sent_files.named_text('a.txt', TEXT.decode('utf-8')) + '\n\n'
                         + sent_files.named_text('b.md', MARKDOWN.decode('utf-8')))
            pump_until(lambda: bool(self.said), timeout=WAIT)
            self.assert_nothing_sent(send)
        self.assertEqual(self.said, [_('“{0}” is a PDF, which can only be imported; it was not attached.').format(
            'report.pdf')])
        self.assertEqual(len(self.dialogs(window)), 0)

    def test_an_image_and_a_text_file_go_to_one_new_chat(self):
        window = self.make_window()
        before = window.tabs()
        image = png()
        with self.sending() as send:
            self.open(self.files('photo.png', image), self.files('notes.txt', TEXT))
            tab = self.attached(window, before, 1)
            question = self.asked(window)
            self.answer(question, 'attach')
            self.assertIs(self.holding(window, before, sent_files.named_text('notes.txt', TEXT.decode('utf-8'))), tab)
            self.assertEqual(tab.chat_input.restored_images, [encoded(image)])
            self.assert_draft_holds(tab, [encoded(image)])
            self.assert_nothing_sent(send)
        self.assertEqual(len(window.tabs()), len(before) + 1)
        self.assertEqual(self.said, [])

    def import_dialog(self, window, files):
        """Import chosen: the library's Add Files, over the window, with `files` in it and nothing started."""
        from src.widgets.knowledge_import import FileImportDialog
        question = self.asked(window)
        self.answer(question, 'import')
        pump_until(lambda: [type(dialog) for dialog in self.dialogs(window)] == [FileImportDialog], timeout=WAIT)
        dialog, = self.dialogs(window)
        self.addCleanup(lambda: dialog.closed or dialog.close())
        self.assertEqual([file.get_basename() for file in dialog.given], files)
        self.assertEqual([row.get_text() for row in self.children(dialog.rows)], files)
        self.assertEqual(dialog.items, [])
        return dialog

    @staticmethod
    def children(box):
        child, found = box.get_first_child(), []
        while child is not None:
            found.append(child)
            child = child.get_next_sibling()
        return found

    def library(self, window):
        """A collection the import may go to, written to the store and known to the window; nothing is embedded
        until a document is added, and then by a scripted model."""
        from test_collections import collection
        from test_knowledge import TAG
        collection(self.storage.db, 'Files', knowledge.new_config(TAG['name'], TAG['digest']))
        window.context.directory.load()
        pump_until(lambda: window.context.directory.collection('Files') is not None, timeout=WAIT)

    def test_import_opens_add_files_with_the_text_file_and_it_is_added_to_the_collection_chosen(self):
        window = self.make_window()
        self.library(window)
        before = window.tabs()
        self.stack.enter_context(provider_patch('embed', side_effect=lambda host, model, inputs, **kw:
            {'embeddings': [[1., 0.] for _ in ([inputs] if isinstance(inputs, str) else inputs)]}))
        with self.sending() as send, patch.object(self.engine, 'extract_document',
                                                  wraps=self.engine.extract_document) as extract:
            self.open(self.files('guide.md', MARKDOWN))
            dialog = self.import_dialog(window, ['guide.md'])
            dialog.choose.emit('clicked')  # Import, with no collection chosen: it says so and starts nothing
            self.assertTrue(dialog.error.get_visible())
            self.assertEqual(dialog.items, [])
            extract.assert_not_called()
            dialog.destination.refresh('Files')
            dialog.choose.emit('clicked')
            pump_until(lambda: dialog.items and dialog.items[0]['status'] == 'ready', timeout=WAIT)
            self.assertEqual(extract.call_args.args[0]['filename'], 'guide.md')
            dialog.save()
            pump_until(lambda: dialog.items[0]['status'] == 'saved', timeout=WAIT)
            self.assert_nothing_sent(send)
        self.assertEqual(len(self.storage.db.knowledge.collection_documents('Files')), 1)
        self.assertEqual(window.tabs(), before)

    def test_import_of_a_pdf_is_extracted_in_add_files_for_review(self):
        window = self.make_window()
        self.library(window)
        with patch.object(self.engine, 'extract_document', wraps=self.engine.extract_document) as extract:
            self.open(self.files('report.pdf', PDF))
            dialog = self.import_dialog(window, ['report.pdf'])
            dialog.destination.refresh('Files')
            dialog.choose.emit('clicked')
            pump_until(lambda: extract.called, timeout=WAIT)
            self.assertEqual(extract.call_args.args[0]['filename'], 'report.pdf')
            pump_until(lambda: dialog.items[0]['status'] == 'ready', timeout=WAIT)
        buffer = dialog.editor.get_buffer()
        self.assertIn('Hello', buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), False))

    # From a cold start: no window yet.

    def opening(self):
        """Stands in for attaching to the daemon, which the start-up window does on its thread."""
        started = threading.Event()

        def open_context():
            started.set()
            return self.runtime.window_context()
        return patch.object(self.app, 'open_context', open_context), started

    def test_with_no_window_the_window_starts_with_one_chat_holding_the_image(self):
        image = png()
        opening, started = self.opening()
        with opening, self.sending() as send:
            self.open(self.files('photo.png', image), self.files('notes.png', BINARY))
            pump_until(lambda: self.app.main_window() is not None, timeout=WAIT)
            window = self.app.main_window()
            pump_until(lambda: [len(tab.chat_input.restored_images) for tab in window.tabs()] == [1]
                       and not window.tabs()[0].chat_input.pending_imports and bool(self.said), timeout=WAIT)
            tab, = window.tabs()
            self.assertIs(self.selected(window), tab)
            self.assertEqual(tab.chat_input.restored_images, [encoded(image)])
            self.assert_draft_holds(tab, [encoded(image)])
            self.assert_nothing_sent(send)
        self.assertEqual([tab.mode for tab in window.tabs()], ['chat'])
        self.assertEqual(self.said, [_('“{0}” is not a file Tureen opens.').format('notes.png')])
        self.assertEqual(self.app._pending, [])

    def test_with_no_window_and_nothing_to_attach_the_window_starts_and_says_why(self):
        opening, started = self.opening()
        with opening:
            self.open(self.files('notes.txt', BINARY))
            pump_until(lambda: self.app.main_window() is not None and bool(self.said), timeout=WAIT)
        window = self.app.main_window()
        self.assertEqual([tab.mode for tab in window.tabs()], ['chat'])
        self.assertEqual(window.tabs()[0].chat_input.restored_images, [])
        self.assertEqual(self.said, [_('“{0}” is not a file Tureen opens.').format('notes.txt')])

    def test_with_no_window_the_window_starts_and_then_asks(self):
        opening, started = self.opening()
        with opening, self.sending() as send:
            self.open(self.files('notes.md', MARKDOWN))
            pump_until(lambda: self.app.main_window() is not None, timeout=WAIT)
            window = self.app.main_window()
            question = self.asked(window)
            self.answer(question, 'attach')
            text = sent_files.named_text('notes.md', MARKDOWN.decode('utf-8'))
            pump_until(lambda: [tab.chat_input.entry.read_draft() for tab in window.tabs()] == [text], timeout=WAIT)
            tab, = window.tabs()
            pump_until(lambda: (store_reads.get_draft(self.storage, tab.draft.id) or {}).get('text') == text,
                       timeout=WAIT)
            self.assert_nothing_sent(send)
        self.assertEqual(self.said, [])
        self.assertEqual(self.app._pending, [])

    def test_opening_files_adds_no_action_to_the_application(self):
        self.assertNotIn('open-files', self.app.list_actions())
        self.assertFalse([name for name in self.app.list_actions() if 'file' in name or 'attach' in name])


if __name__ == '__main__':
    unittest.main()
