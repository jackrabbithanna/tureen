from contextlib import ExitStack
import os
import shutil
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from gi.repository import Gdk, GLib, Gtk
from src.providers import ProviderError, RequestCancelled
from src.records import ViewState, WireOptions
from provider_fixture import LIMITED, limited_host, provider_patch
from src.providers.registry import PROVIDERS
from src.bubbles import format_statistics
from src.runtime import Runtime
from src.widgets.chat_view import ChatTab, GenerateTab
from src.widgets.chat_input import ChatInput
from src.window import TureenWindow
from test_transport import Server
import store_reads
import window_modes


# Where the loop is never idle, how long what is waited for must hold, the loop running, to be taken as holding; and
# how long the loop runs between two looks at it.
HELD, TURN = 1.0, 0.05


def pump_until(predicate, timeout=4):
    deadline = time.monotonic() + timeout
    context = GLib.MainContext.default()
    held = None
    while time.monotonic() < deadline:
        turn = time.monotonic()
        while context.pending() and time.monotonic() - turn < TURN:
            context.iteration(False)
        # A worker hands its result to the main loop before it counts as done, so a predicate that sees the work
        # done may be read before the result is taken: it holds only once nothing is left for the loop to run.
        if predicate():
            if not context.pending():
                return
            # A spinner asks for a frame after every frame, and a machine that draws them slowly never leaves the loop
            # idle (the ARM build machine, 2026-12-11: a run shown as going, and the wait for just that timed out).
            # What has held through `HELD` seconds of the loop running holds: a result handed over is long taken.
            if held is None:
                held = time.monotonic()
            elif time.monotonic() - held >= HELD:
                return
        else:
            held = None
        time.sleep(0.005)
    raise AssertionError('Timed out waiting for GTK/background work')


def shown_row(timeline, row_id):
    """The widget showing a row of a timeline now, the row brought into view; None until the list has bound one. To
    be asked each time and never kept over a wait: the list binds widgets only to the rows near what is on screen, and
    may bind another to the row meanwhile. `pump_until(lambda: shown_row(timeline, row_id) is not None)`."""
    found = timeline.row_widget(row_id)
    if found is None or not found.get_mapped():
        timeline.show_row(row_id)
        return None
    return found


# Broadway, which local runs use, gives a window its new width too late for these tests; CI's X11 runs them.
not_on_broadway = unittest.skipIf(os.environ.get('GDK_BACKEND') == 'broadway', 'Broadway is too slow to resize')


def wait_for_model(tab, model='test'):
    # Worker completion can precede delivery of model capabilities to GTK.
    pump_until(lambda: tab.chat_input.get_selected_model() == model
               and not tab.chat_input._models_loading
               and not tab.chat_input.capabilities_loading and tab.context.services.idle)


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK smoke tests require a display')
class UITests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.runtime = Runtime(self.temp.name).start()
        self.context = self.runtime.context
        self.storage = self.context.storage
        self.stack = ExitStack()
        self.stack.enter_context(provider_patch('list_models', return_value=['test']))
        self.stack.enter_context(provider_patch('show_model', return_value={'capabilities': ['thinking']}))
        self.tabs = []
        self.windows = []
        window_modes.connect(self)

    def tearDown(self):
        for tab in self.tabs:
            tab.draft.close(discard=True)
            tab.chat_input.cancel_fetches()
            if isinstance(tab, ChatTab):
                tab.stop()
            elif tab.request:
                tab.request.cancellable.cancel()
        pump_until(lambda: self.context.services.idle and all(t.request is None for t in self.tabs))
        for tab in self.tabs:
            if isinstance(tab, ChatTab) and not tab.closing:
                tab.close_session(lambda: None)  # its timeline stops following
        pump_until(lambda: store_reads.settled(self.storage))
        # A window's link reloads its lists a moment after a notice (`window_link.NOTICE_MS`), on the services: closed
        # before the engine and the services stop, as the window closes it as it quits, so no reload is left to run
        # in a later test against services shut down.
        for window in self.windows:
            link = getattr(window, 'link', None)
            if link is not None:
                link.close()
        self.runtime.stop()
        for window in self.windows:
            window.destroy()
        self.stack.close()
        self.temp.cleanup()

    def test_single_responses_are_blocked_where_the_host_lacks_them(self):
        def select(tab, host):
            index = next(i for i, h in enumerate(tab.options_panel.host_list) if h['id'] == host['id'])
            tab.options_panel.host_dropdown.set_selected(index)
            wait_for_model(tab)
        with patch.dict(PROVIDERS, LIMITED), provider_patch('generate') as generate:
            local = self.storage.get_all_hosts()[0]
            limited = self.known(limited_host(self.storage))
            single = GenerateTab(self.context, self.runtime.engine)
            chat = self.make_tab()
            self.tabs.append(single)
            wait_for_model(single)
            for tab in (single, chat):
                self.assertTrue(tab.chat_input.send_button.get_sensitive())
                select(tab, limited)
            notice = single.chat_input.capability_notice
            self.assertFalse(single.chat_input.send_button.get_sensitive())
            self.assertTrue(notice.get_visible())
            self.assertIn('single responses', notice.get_text())
            # Enter reaches the tab, which refuses and says why.
            single.chat_input.entry.set_text('hello')
            single.chat_input.entry.emit('activate')  # Enter
            self.assertIsNone(single.request)
            self.assertIn('single responses', single.notice.get_text())
            generate.assert_not_called()
            # A chat on the same host is unaffected.
            self.assertTrue(chat.chat_input.send_button.get_sensitive())
            self.assertNotIn('single responses', chat.chat_input.capability_notice.get_text())
            select(single, local)
            self.assertTrue(single.chat_input.send_button.get_sensitive())
            self.assertNotIn('single responses', notice.get_text())

    def picker(self):
        """A model picker of its own, which reaches hosts and models through the window's directory."""
        widget = ChatInput()
        widget.services, widget.directory = self.context.services, self.context.directory
        return widget

    def host_at(self, url):
        """The host at `url`, saved if it is not, as the directory gives it."""
        found = next((h for h in self.storage.get_all_hosts() if h['hostname'] == url), None)
        return self.known(found or self.storage.add_host(url, url, False))

    def known(self, host):
        """`host`, saved by the test straight to the store, once the window's directory has it from the store's
        notice, as the directory gives it."""
        pump_until(lambda: self.context.directory.host(host['id']) is not None)
        return self.context.directory.host(host['id'])

    def make_tab(self):
        tab = ChatTab(self.context, self.runtime.engine)
        self.tabs.append(tab)
        wait_for_model(tab)
        return tab

    def sent(self, tab, prompt):
        """Send `prompt` from the tab, and wait for its turn to end and be stored."""
        tab.chat_input.entry.set_text(prompt)
        tab.chat_input.entry.emit('activate')  # Enter
        pump_until(lambda: tab.sending is None and tab.request is None and self.runtime.engine.idle
                   and store_reads.settled(self.storage), timeout=10)

    def replies(self, tab):
        """The tab's replies as drawn: their bubbles."""
        from src.widgets import timeline as tl
        if tab.get_root() is None:  # rows are drawn only on screen
            window = Gtk.Window(child=tab, default_width=700, default_height=700)
            self.windows.append(window)
            window.present()
        rows = [row_id for row_id, kind in tab.timeline.rows() if kind == tl.ASSISTANT]
        pump_until(lambda: all(tab.timeline.row_widget(row_id) is not None for row_id in rows), timeout=10)
        return [tab.timeline.row_widget(row_id).bubble for row_id in rows]

    def ends(self, tab):
        """Each reply's end as the run store keeps it, in order."""
        from src.engine.reader import SessionReader
        runs, _before = self.runtime.engine.run_store.read_session(tab.session_id)
        ends = []
        for reader in SessionReader.fold(runs):
            for stretch in reader.tree()['children']:
                ends += [item['fields'] for item in stretch['children']
                         if item['kind'] == 'message' and item['fields'].get('role') == 'assistant']
        return ends

    def test_thinking_controls_and_saved_false(self):
        widget = self.picker()
        widget.load_thinking_val(False)
        self.assertIs(widget.get_thinking_value(), False)
        widget._set_thinking_options({'details': {'family': 'gptoss'}, 'capabilities': ['thinking']})
        self.assertEqual(widget._thinking_values, [None, 'low', 'medium', 'high'])
        widget._set_thinking_options({'capabilities': ['completion']})
        self.assertEqual(widget._thinking_values, [None])
        widget._set_thinking_options({'thinking_levels': ['low', 'medium', 'high']})
        self.assertEqual(widget._thinking_values, [None, 'low', 'medium', 'high'])
        widget._set_thinking_options(None)
        self.assertIn(False, widget._thinking_values)
        self.assertIsNone(widget.get_thinking_value())

    def test_clipboard_attachment_kind_prefers_text_over_incidental_bitmaps(self):
        from src.widgets.composer import clipboard_attachment_kind
        def remote(*mime_types):
            return Gdk.ContentFormats.new(list(mime_types)).union_deserialize_gtypes()
        self.assertEqual(clipboard_attachment_kind(remote('image/png')), 'image')
        self.assertEqual(clipboard_attachment_kind(remote('image/png', 'text/html')), 'image')
        self.assertIsNone(clipboard_attachment_kind(remote('image/png', 'text/plain;charset=utf-8')))
        self.assertIsNone(clipboard_attachment_kind(remote('text/plain;charset=utf-8')))
        self.assertEqual(clipboard_attachment_kind(remote('text/uri-list', 'text/plain;charset=utf-8')), 'files')

    def test_pasting_clipboard_image_attaches_it_and_text_still_pastes(self):
        import base64
        widget = self.picker()
        clipboard = widget.entry.view.get_clipboard()
        pixels = GLib.Bytes.new(bytes([255, 0, 0, 255] * 4))
        texture = Gdk.MemoryTexture.new(2, 2, Gdk.MemoryFormat.R8G8B8A8, pixels, 8)
        from gi.repository import GObject
        # A bare set() advertises the GdkMemoryTexture subtype, unlike other applications.
        clipboard.set_content(Gdk.ContentProvider.new_for_value(GObject.Value(Gdk.Texture, texture)))
        widget.entry.view.emit('paste-clipboard')
        pump_until(lambda: widget.restored_images and not widget.pending_imports)
        self.assertEqual(len(widget.restored_images), 1)
        self.assertTrue(base64.b64decode(widget.restored_images[0]).startswith(b'\x89PNG'))
        self.assertEqual(widget.entry.read_draft(), '')
        self.assertTrue(widget.image_preview_scrolled.get_visible())

        widget.image_support = False
        widget.entry.view.emit('paste-clipboard')
        pump_until(lambda: self.context.services.idle)
        for _ in range(20):
            GLib.MainContext.default().iteration(False)
        self.assertEqual(len(widget.restored_images), 1)

        clipboard.set('plain words')
        widget.entry.view.emit('paste-clipboard')
        pump_until(lambda: widget.entry.read_draft() == 'plain words')
        self.assertEqual(len(widget.restored_images), 1)

    def test_pasting_copied_files_attaches_images_and_falls_back_to_text(self):
        from gi.repository import Gio, GObject
        widget = self.picker()
        clipboard = widget.entry.view.get_clipboard()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        pixels = GLib.Bytes.new(bytes([0, 0, 255, 255] * 4))
        image = folder.name + '/shot.png'
        Gdk.MemoryTexture.new(2, 2, Gdk.MemoryFormat.R8G8B8A8, pixels, 8).save_to_png(image)
        def copy(path):
            files = Gdk.FileList.new_from_array([Gio.File.new_for_path(path)])
            value = GObject.Value(Gdk.FileList, files)
            clipboard.set_content(Gdk.ContentProvider.new_union([
                Gdk.ContentProvider.new_for_value(value),
                Gdk.ContentProvider.new_for_value(GObject.Value(str, path))]))
        copy(image)
        widget.entry.view.emit('paste-clipboard')
        pump_until(lambda: widget.restored_images and not widget.pending_imports)
        self.assertEqual(len(widget.restored_images), 1)
        self.assertEqual(widget.entry.read_draft(), '')

        notes = folder.name + '/notes.txt'
        open(notes, 'w').close()
        copy(notes)
        widget.entry.view.emit('paste-clipboard')
        pump_until(lambda: widget.entry.read_draft() == notes)
        self.assertEqual(len(widget.restored_images), 1)

    def test_a_copied_pdf_is_attached_only_by_a_chat_s_composer(self):
        """WP-253: any other composer pastes a PDF's path as text, as before; a chat's attaches it, on a model
        that sees no image too, whatever it reads (WP-321)."""
        from gi.repository import Gio, GObject
        from pdf_kit import TWO_PAGES, encoded
        widget = self.picker()
        clipboard = widget.entry.view.get_clipboard()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        notes = folder.name + '/notes.pdf'
        with open(notes, 'wb') as stream:
            stream.write(TWO_PAGES)
        files = Gdk.FileList.new_from_array([Gio.File.new_for_path(notes)])
        clipboard.set_content(Gdk.ContentProvider.new_union([
            Gdk.ContentProvider.new_for_value(GObject.Value(Gdk.FileList, files)),
            Gdk.ContentProvider.new_for_value(GObject.Value(str, notes))]))
        said = []
        with patch.object(widget, '_toast', side_effect=said.append):
            self.assertFalse(widget.takes_documents)
            widget.entry.view.emit('paste-clipboard')
            pump_until(lambda: widget.entry.read_draft() == notes)
            self.assertEqual((widget.restored_images, said), ([], []))
            # A chat's composer, on a model that sees no image and reads no PDF.
            widget.entry.clear_draft()
            widget.takes_documents, widget.image_support = True, False
            widget.entry.view.emit('paste-clipboard')
            pump_until(lambda: widget.restored_images and not widget.pending_imports)
        self.assertEqual((said, widget.restored_images, widget.entry.read_draft()), ([], [encoded(TWO_PAGES)], ''))

    def test_statistics_distinguish_missing_zero_and_speed(self):
        # A zero duration is reported, but gives no rate; a missing count is left out, a zero one is not.
        self.assertEqual(format_statistics({'eval_duration': 0}), 'Generation: 0.00s')
        # A zero written to a cache gives no line, where a zero cached does (WP-251).
        present = format_statistics({'prompt_eval_cached_count': 0, 'prompt_eval_cache_write_count': 0,
                                     'eval_count': 20, 'eval_duration': 2_000_000_000, 'done_reason': 'stop'})
        self.assertEqual(present, 'Cached: 0 tokens | Generated: 20 tokens | Generation: 2.00s | '
                                  'Tokens/s: 10.00 | Finish: stop')
        self.assertEqual(format_statistics({'prompt_eval_cache_write_count': 1}), 'Written to cache: 1 tokens')
        self.assertEqual(format_statistics({'prompt_eval_cache_write_count': -1}), '')
        # WP-350: what was written for an hour, under it, and nothing where nothing was.
        self.assertEqual(format_statistics({'prompt_eval_cache_write_count': 9, 'prompt_eval_cache_write_hour_count': 7}),
                         'Written to cache: 9 tokens | Of it for an hour: 7 tokens')
        self.assertEqual(format_statistics({'prompt_eval_cache_write_hour_count': 0}), '')
        # WP-245: another model than the one asked answered; said last, and never for what is no name.
        self.assertEqual(format_statistics({'eval_count': 4, 'done_reason': 'stop', 'answered_by': 'claude-opus-5'}),
                         'Generated: 4 tokens | Finish: stop | Answered by: claude-opus-5')
        for odd in ('', None, 5):
            self.assertEqual(format_statistics({'answered_by': odd}), '')

    def test_statistics_show_what_was_reported_and_local_timing_otherwise(self):
        full = dict(total_duration=5_000_000_000, load_duration=1_000_000_000, prompt_eval_count=12,
                    prompt_eval_cached_count=4, prompt_eval_cache_write_count=6, prompt_eval_duration=500_000_000,
                    eval_count=20, eval_duration=2_000_000_000, done_reason='stop')
        line = ('Total: 5.00s | Load: 1.00s | Prompt: 12 tokens | Cached: 4 tokens | Written to cache: 6 tokens | '
                'Prompt evaluation: 0.50s | Generated: 20 tokens | Generation: 2.00s | Tokens/s: 10.00 | Finish: stop')
        self.assertEqual(format_statistics(full), line)
        # The server's own durations are never mixed with the local clock.
        self.assertEqual(format_statistics(full, 9.0, 1.0), line)
        counts = dict(prompt_eval_count=7, eval_count=30, prompt_eval_cached_count=3, done_reason='stop')
        self.assertEqual(format_statistics(counts, 4.0, 1.0),
                         'Total (measured locally): 4.00s | Prompt: 7 tokens | Cached: 3 tokens | '
                         'Generated: 30 tokens | Tokens/s (measured locally): 10.00 | Finish: stop')
        # A message saved before the first-token time was recorded uses the whole request.
        self.assertIn('Tokens/s (measured locally): 7.50', format_statistics(counts, 4.0))
        self.assertEqual(format_statistics(counts),
                         'Prompt: 7 tokens | Cached: 3 tokens | Generated: 30 tokens | Finish: stop')
        self.assertEqual(format_statistics({}), '')
        self.assertEqual(format_statistics({}, 2.0, 0.5), 'Total (measured locally): 2.00s')
        for line in (format_statistics(counts, 4.0, 1.0), format_statistics(counts), format_statistics({'eval_count': None})):
            self.assertNotIn('Unavailable', line)

    def test_statistics_line_holds_the_local_total_only_without_server_durations(self):
        from src.bubbles import AiBubble
        def shown(metadata):
            bubble = AiBubble(model_name='test')
            bubble.show_response_metadata(metadata)
            texts, child = [], bubble.bubble_box.get_first_child()
            while child:
                if isinstance(child, Gtk.Label):
                    texts.append(child.get_text())
                child = child.get_next_sibling()
            return bubble, texts
        local, texts = shown(dict(metrics=dict(eval_count=10), elapsed_seconds=2.0, first_token_seconds=1.0))
        self.assertEqual(local._stats_label.get_text(),
                         'Total (measured locally): 2.00s | Generated: 10 tokens | Tokens/s (measured locally): 10.00')
        self.assertIn('network delay', local._stats_label.get_tooltip_text())
        self.assertNotIn('Elapsed: 2.0s', texts)
        server, texts = shown(dict(metrics=dict(eval_count=10, eval_duration=1_000_000_000), elapsed_seconds=2.0))
        self.assertEqual(server._stats_label.get_text(), 'Generated: 10 tokens | Generation: 1.00s | Tokens/s: 10.00')
        self.assertIsNone(server._stats_label.get_tooltip_text())
        self.assertIn('Elapsed: 2.0s', texts)
        # A stopped request has no metrics, and still says how long it ran.
        stopped, texts = shown(dict(status='stopped', elapsed_seconds=2.0))
        self.assertFalse(hasattr(stopped, '_stats_label'))
        self.assertIn('Elapsed: 2.0s', texts)

    def test_response_header_names_the_host_and_the_model(self):
        from src.bubbles import AiBubble
        host = self.storage.get_all_hosts()[0]
        self.storage.update_host(host['id'], 'Study box', host['hostname'], True)
        tab = self.make_tab()
        tab.update_hosts()
        wait_for_model(tab)
        with provider_patch('chat', side_effect=lambda **kw: iter([{'message': {'content': 'hi'}, 'done': True}])):
            self.sent(tab, 'first')
        pump_until(lambda: [b.header.get_label() for b in self.replies(tab)] == ['Study box (test)'], timeout=10)
        details = tab._details[tab.task_id][1]  # what the reply's request details show
        self.assertEqual((details['host_id'], details['host_name'], details['host']),
                         (host['id'], 'Study box', host['hostname']))
        from src.engine import events as ev
        ours = self.ends(tab)[-1]['metadata'][ev.TUREEN]
        self.assertGreaterEqual(ours['elapsedSeconds'], ours['firstTokenSeconds'])
        self.assertEqual(AiBubble(host_name='Nameless').title, '')

    def test_independent_tabs_complete_without_mixing(self):
        first, second = self.make_tab(), self.make_tab()
        def chat(**kwargs):
            yield {'message': {'content': kwargs['messages'][-1]['content']}, 'done': True,
                   'eval_count': 2, 'eval_duration': 1_000_000_000}
        with provider_patch('chat', side_effect=chat):
            for tab, prompt in ((first, 'one'), (second, 'two')):
                tab.chat_input.entry.set_text(prompt)
                tab.chat_input.entry.emit('activate')  # Enter
            pump_until(lambda: all(tab.sending is None and tab.request is None for tab in (first, second))
                       and self.runtime.engine.idle and store_reads.settled(self.storage), timeout=10)
        from src.engine import events as ev
        for tab, expected in ((first, 'one'), (second, 'two')):
            end = self.ends(tab)[-1]
            self.assertEqual(end['text'], expected)
            self.assertEqual(end['metadata'][ev.TUREEN]['metrics']['eval_count'], 2)
        self.assertNotEqual(first.session_id, second.session_id)

    def test_premature_end_is_saved_as_failed(self):
        tab = self.make_tab()
        with provider_patch('chat', return_value=iter([{'message': {'content': 'partial'}}])):
            self.sent(tab, 'test')
        from src.engine import events as ev
        end = self.ends(tab)[-1]
        self.assertEqual(end['text'], 'partial')
        self.assertEqual(end['metadata'][ev.TUREEN]['status'], 'failed')

    def test_invalid_options_and_attachments_preserve_prompt(self):
        tab = self.make_tab()
        tab.chat_input.entry.set_text('keep me')
        tab.options_panel.temperature_entry.set_text('nan')
        tab.chat_input.entry.emit('activate')  # Enter
        self.assertIsNone(tab.sending)
        self.assertEqual(tab.chat_input.entry.get_text(), 'keep me')
        tab.options_panel.temperature_entry.set_text('')
        tab.chat_input.selected_image_paths = ['/nonexistent/image.png']
        tab.chat_input.entry.emit('activate')  # Enter
        self.assertIsNone(tab.sending)
        self.assertEqual(tab.chat_input.entry.get_text(), 'keep me')
        self.assertEqual(self.runtime.engine.list_tasks({'pageSize': 5})['tasks'], [])

    def test_host_refresh_preserves_selected_host(self):
        tab = self.make_tab()
        selected = tab.options_panel.get_selected_host()
        self.storage.update_host(selected['id'], 'Renamed', 'http://127.0.0.1:1234', True)
        pump_until(lambda: self.context.directory.host(selected['id'])['name'] == 'Renamed')  # by the notice
        tab.update_hosts()
        self.assertEqual(tab.options_panel.get_selected_host()['name'], 'Renamed')
        self.assertEqual(tab.chat_input._host['hostname'], 'http://127.0.0.1:1234')

    def make_window(self):
        window = TureenWindow(context=self.runtime.window_context())
        self.windows.append(window)
        tab = window.tab_view.get_nth_page(0).get_child()
        self.tabs.append(tab)
        wait_for_model(tab)
        return window, tab

    def test_quit_cancels_stalled_request_and_drains_pending_save(self):
        from src.engine import events as ev
        from src.engine import records as rec
        from src.providers import RequestCancelled
        entered = threading.Event()
        def chat(**kwargs):
            yield {'message': {'content': 'partial'}, 'done': False}
            entered.set()
            while not kwargs['cancellable'].is_cancelled():
                time.sleep(0.01)
            raise RequestCancelled()
        window, tab = self.make_window()
        with provider_patch('chat', side_effect=chat):
            tab.chat_input.entry.set_text('persist before quit')
            tab.chat_input.entry.emit('activate')  # Enter
            self.assertTrue(entered.wait(5))
            pump_until(lambda: tab.request is not None)
            task_id = tab.task_id
            release = threading.Event()
            self.storage.submit(lambda: release.wait(3))
            # The store stays open to be read here. Shut down once, not waiting for the workers: `wait` is
            # False unless it is given.
            with patch.object(self.context, 'shutdown') as shutdown:
                self.assertTrue(window.on_close_request())
                pump_until(lambda: tab.request is None)
                self.assertFalse(window._allow_close)
                release.set()
                pump_until(lambda: window._allow_close, timeout=10)
                shutdown.assert_called_once_with()
        self.assertEqual(self.storage.db.runs.get_run(task_id)['state'], rec.CANCELED)
        end = self.ends(tab)[-1]
        self.assertEqual(end['text'], 'partial')
        self.assertEqual(end['metadata'][ev.TUREEN]['status'], 'stopped')

    def test_save_failure_keeps_window_open_until_retry(self):
        window, tab = self.make_window()
        blocked = True
        def save():
            if blocked:
                raise OSError('disk full')
        future = self.storage.submit(save)
        with self.assertRaises(OSError):
            future.result(2)
        window.request_shutdown()
        pump_until(lambda: window._save_error_dialog is not None)
        self.assertFalse(window._allow_close)
        blocked = False
        with patch.object(self.context.services, 'shutdown'):
            window._save_error_dialog.emit('response', 'retry')
            pump_until(lambda: window._allow_close)

    def test_quit_action_uses_window_shutdown_coordinator(self):
        from src.main import TureenApplication
        window, tab = self.make_window()
        app = TureenApplication('0.10.0')
        with patch.object(app, 'get_windows', return_value=[window]), patch.object(window, 'request_shutdown') as shutdown:
            app.lookup_action('quit').activate(None)
            shutdown.assert_called_once()
        self.assertEqual(app.version, '0.10.0')

    def test_stale_model_and_capability_results_are_ignored(self):
        widget = self.picker()
        gate = threading.Event()
        started = threading.Event()
        def models(host, **kwargs):
            if host.url == 'http://old':
                started.set()
                gate.wait(2)
                return ['old-model']
            return ['new-model']
        with provider_patch('list_models', side_effect=models):
            widget.fetch_models(self.host_at('http://old'))
            self.assertTrue(started.wait(1))
            widget.fetch_models(self.host_at('http://new'))
            pump_until(lambda: widget.get_selected_model() == 'new-model')
            gate.set()
            pump_until(lambda: self.context.services.idle)
            self.assertEqual(widget.get_selected_model(), 'new-model')
        gate.clear()
        started.clear()
        def details(host, model, **kwargs):
            if model == 'old-model':
                started.set()
                gate.wait(2)
                return {'capabilities': ['completion']}
            return {'capabilities': ['thinking']}
        with provider_patch('show_model', side_effect=details):
            widget.set_models(['old-model', 'new-model'])
            self.assertTrue(started.wait(1))
            widget.select_model('new-model')
            pump_until(lambda: 'max' in widget._thinking_values)
            gate.set()
            pump_until(lambda: self.context.services.idle)
            self.assertIn('max', widget._thinking_values)
        widget.cancel_fetches()

    def test_chat_model_picker_filters_by_capabilities_and_reuses_details(self):
        widget = self.picker()
        self.addCleanup(widget.cancel_fetches)
        responses = {
            'a-qwen3-embedding:0.6b': {'capabilities': ['embedding']},
            'b-custom-search-model': {'capabilities': ['embedding', 'vision']},
            'chat-embedding-helper': {'capabilities': ['completion', 'vision', 'tools']},
            'dual-purpose': {'capabilities': ['completion', 'embedding']},
            'legacy': {},
            'unavailable-details': None,
        }
        def details(host, model, **kwargs):
            if responses[model] is None:
                raise ProviderError('show is unavailable')
            return responses[model]
        with provider_patch('list_models', return_value=list(responses)), \
                provider_patch('show_model', side_effect=details) as show:
            widget.fetch_models(self.host_at('http://models'))
            pump_until(lambda: widget.get_selected_model() is not None
                       and not widget.capabilities_loading and self.context.services.idle)
            model = widget.model_dropdown.get_model()
            self.assertEqual([model.get_string(i) for i in range(model.get_n_items())],
                             list(responses)[2:])
            self.assertIs(widget.image_support, True)
            self.assertIs(widget.tool_support, True)
            widget.select_model('dual-purpose')
            pump_until(lambda: not widget.capabilities_loading)
            self.assertIs(widget.image_support, False)
            widget.select_model('unavailable-details')
            pump_until(lambda: not widget.capabilities_loading)
            self.assertIsNone(widget.image_support)
            self.assertTrue(widget.send_button.get_sensitive())
            self.assertEqual(show.call_count, 5)
            self.assertNotIn('legacy', [call.args[1] for call in show.call_args_list])

    def test_chat_model_refresh_preserves_selection_and_handles_embedding_only_host(self):
        widget = self.picker()
        self.addCleanup(widget.cancel_fetches)
        responses = {'vectors': {'capabilities': ['embedding']},
                     'chat-one': {'capabilities': ['completion']},
                     'chat-two': {'capabilities': ['completion']}}
        with provider_patch('list_models', side_effect=lambda *a, **kw: list(responses)), \
                provider_patch('show_model', side_effect=lambda h, m, **kw: responses[m]):
            widget.pending_model_selection = 'chat-two'
            widget.fetch_models(self.host_at('http://models'))
            pump_until(lambda: widget.get_selected_model() == 'chat-two' and self.context.services.idle)
            widget.fetch_models(self.host_at('http://models'))
            pump_until(lambda: widget.get_selected_model() == 'chat-two' and self.context.services.idle)
            # A saved embedding selection must not silently switch to another model.
            widget.pending_model_selection = 'vectors'
            widget.fetch_models(self.host_at('http://models'))
            pump_until(lambda: not widget._models_loading and not widget.capabilities_loading and self.context.services.idle)
            self.assertIsNone(widget.get_selected_model())
            self.assertFalse(widget.send_button.get_sensitive())
            widget.select_model('chat-one')
            # Refresh must invalidate cached capabilities even on the same host.
            responses['chat-one'] = {'capabilities': ['embedding']}
            del responses['chat-two']
            widget.fetch_models(self.host_at('http://models'), refresh=True)
            pump_until(lambda: not widget._models_loading and not widget.capabilities_loading and self.context.services.idle)
            # Unchecked entries remain available until their capabilities are known.
            widget.select_model('vectors')
            # Worker completion can precede delivery of its GTK callback.
            pump_until(lambda: self.context.services.idle and 'No chat models found' in widget.capability_notice.get_text())
            self.assertEqual(widget.model_dropdown.get_model().get_n_items(), 0)
            self.assertIsNone(widget.get_selected_model())
            self.assertFalse(widget.send_button.get_sensitive())
            self.assertFalse(widget.attach_button.get_sensitive())
            self.assertIn('No chat models found', widget.capability_notice.get_text())

    def test_chat_model_filter_ignores_cancelled_host_capabilities(self):
        widget = self.picker()
        self.addCleanup(widget.cancel_fetches)
        started, release = threading.Event(), threading.Event()
        def details(host, model, **kwargs):
            if host.url == 'http://old':
                started.set()
                release.wait(2)
                return {'capabilities': ['embedding']}
            return {'capabilities': ['completion', 'vision']}
        with provider_patch('list_models', return_value=['same-name', 'then-model']), \
                provider_patch('show_model', side_effect=details) as show:
            try:
                widget.fetch_models(self.host_at('http://old'))
                pump_until(started.is_set)
                widget.fetch_models(self.host_at('http://new'))
                pump_until(lambda: widget.get_selected_model() == 'same-name')
            finally:
                release.set()
            pump_until(lambda: self.context.services.idle)
            self.assertEqual(widget.get_selected_model(), 'same-name')
            self.assertIs(widget.image_support, True)
            self.assertEqual([(c.args[0].url, c.args[1]) for c in show.call_args_list],
                             [('http://old', 'same-name'), ('http://new', 'same-name')])

    def test_a_host_changed_but_listed_as_before_has_its_models_asked_again(self):
        window, tab = self.make_window()
        host = tab.options_panel.get_selected_host()
        self.context.directory.remember_model(host['id'], 'test', {'details': {}})
        with provider_patch('list_models', side_effect=ProviderError('401 Unauthorized')):
            tab.chat_input.fetch_models(host, refresh=True)
            pump_until(lambda: '401' in tab.chat_input._model_list_notice and not tab.chat_input._models_loading)
        self.assertIsNone(tab.chat_input.get_selected_model())
        # The right key pasted: the host is listed as it was, and its models are asked again.
        self.runtime.engine.update_host({'id': host['id'], 'name': host['name']})
        pump_until(lambda: tab.chat_input.get_selected_model() == 'test')
        # The copy from before is gone: none is held, or the one the host was asked for since.
        self.assertNotEqual(self.context.directory.model(host['id'], 'test'), {'details': {}})

    def test_tabs_asking_one_server_for_its_models_share_one_request_and_its_error(self):
        host = self.context.directory.hosts[0]
        release, calls = threading.Event(), []
        self.addCleanup(release.set)

        def dead(*args, **kwargs):
            calls.append(args)
            release.wait(10)
            raise ProviderError('The host did not answer.')
        pickers = [self.picker() for _n in range(10)]
        with provider_patch('list_models', side_effect=dead):
            for picker in pickers:
                picker.fetch_models(host, refresh=False)
            pump_until(lambda: calls)
            release.set()
            pump_until(lambda: all('did not answer' in p._model_list_notice and not p._models_loading
                                   for p in pickers))
            pump_until(lambda: self.context.services.idle)
        self.assertEqual(len(calls), 1)

    def test_a_fetch_given_up_before_it_begins_is_not_made(self):
        from gi.repository import Gio
        directory = self.context.directory
        host = directory.hosts[0]
        release, made = threading.Event(), []
        self.addCleanup(release.set)
        for _n in range(self.context.services.lookups.count):
            directory.submit_for(host, release.wait, 10)
        cancel = Gio.Cancellable()
        given_up = directory.shared(host, ('test', 1), lambda: made.append('given up'), cancel)
        cancel.cancel()
        with self.assertRaises(RequestCancelled):
            given_up.result(1)
        release.set()
        self.assertEqual(directory.shared(host, ('test', 2), lambda: made.append('asked') or 'asked').result(5),
                         'asked')
        pump_until(lambda: self.context.services.idle)
        self.assertEqual(made, ['asked'])

    def test_a_model_s_copy_is_asked_again_after_a_minute_or_on_refresh(self):
        from src import directory as directory_module
        from src.model_manager import ModelManagerDialog
        directory = self.context.directory
        host = directory.hosts[0]
        directory.remember_model(host['id'], 'test', {'details': {'x': 1}})
        self.assertEqual(directory.model(host['id'], 'test'), {'details': {'x': 1}})
        self.assertEqual(directory_module.MODEL_SECONDS, 60)
        with patch.object(directory_module, 'MODEL_SECONDS', 0):  # as a minute later
            self.assertIsNone(directory.model(host['id'], 'test'))
        self.assertEqual(directory.model(host['id'], 'test'), {'details': {'x': 1}})
        window, tab = self.make_window()
        directory.remember_model(host['id'], 'test', {'details': {'x': 1}})
        manager = ModelManagerDialog(self.context)
        manager.present(window)
        pump_until(lambda: self.context.services.idle)
        manager.on_refresh_clicked(None)
        self.assertIsNone(directory.model(host['id'], 'test'))
        manager.close()
        pump_until(lambda: manager.requests.closed and self.context.services.idle)

    def pull_dialog(self):
        from src.model_manager import PullModelDialog
        parent = Gtk.Window()
        parent.context, parent.engine, parent.directory = self.context, self.runtime.engine, self.context.directory
        self.windows.append(parent)
        parent.present()
        dialog = PullModelDialog(parent, self.context.directory.hosts[0])
        dialog.present(parent)
        return dialog

    def test_a_pull_dialog_shows_each_line_as_the_server_says_it(self):
        mib = 1024 * 1024
        lines = [{'status': 'pulling manifest'}, {'status': 'pulling abc', 'total': 2 * mib, 'completed': mib},
                 {'status': 'verifying sha256 digest'}, {'status': 'writing manifest'}, {'status': 'success'}]
        with provider_patch('pull', return_value=iter(lines)):
            dialog = self.pull_dialog()
            dialog.model_name_entry.set_text('test')
            dialog.on_pull_clicked(None)
            pump_until(lambda: dialog.job_id is not None and not dialog.pulling)
        buffer = dialog.status_textview.get_buffer()
        self.assertEqual(buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), False),
                         'pulling manifest\npulling abc (1.0 MB / 2.0 MB)\nverifying sha256 digest\n'
                         'writing manifest\nsuccess\n')
        self.assertEqual((dialog.status_label.get_text(), dialog.progress_bar.get_text(),
                          dialog.progress_bar.get_fraction()), ('success', 'Download complete', 1.0))
        dialog.close()

    def test_a_pull_dialog_closed_by_escape_cancels_its_download(self):
        started = threading.Event()

        def pull(*args, cancellable=None, **kwargs):
            yield {'status': 'pulling manifest'}
            started.set()
            while not cancellable.is_cancelled():
                time.sleep(0.02)
            raise RequestCancelled()
        listeners = len(self.context.directory._listeners['jobs'])
        with provider_patch('pull', side_effect=pull):
            dialog = self.pull_dialog()
            dialog.model_name_entry.set_text('test')
            dialog.on_pull_clicked(None)
            pump_until(lambda: dialog.job_id is not None and started.is_set())
            self.assertEqual(len(self.context.directory._listeners['jobs']), listeners + 1)
            dialog.close()  # what Escape does
            pump_until(lambda: self.runtime.engine.get_job({'id': dialog.job_id})['state'] == 'canceled')
        self.assertTrue(dialog.requests.closed)
        self.assertEqual(len(self.context.directory._listeners['jobs']), listeners)

    def test_a_pull_that_cannot_be_asked_says_so(self):
        dialog = self.pull_dialog()
        with patch.object(self.runtime.engine, 'pull_model', side_effect=OSError('The engine is gone.')):
            dialog.model_name_entry.set_text('test')
            dialog.on_pull_clicked(None)
            pump_until(lambda: not dialog.pulling)
        self.assertEqual(dialog.status_label.get_text(), 'Error occurred.')
        dialog.close()

    def test_generate_mode_and_model_pull_dialog_cancellation(self):
        fixture = Server('stream')
        self.addCleanup(fixture.close)
        host = self.storage.get_all_hosts()[0]
        self.storage.update_host(host['id'], host['name'], fixture.host, True)
        tab = GenerateTab(self.context, self.runtime.engine)
        self.tabs.append(tab)
        wait_for_model(tab)
        self.sent(tab, 'single turn')
        self.assertEqual(fixture.server.received[-1][0], '/api/generate')
        self.assertEqual(store_reads.sidebar_snapshot(self.storage)['groups'].get('chat', []), [])
        from src.model_manager import PullModelDialog
        parent = Gtk.Window()
        parent.context, parent.engine, parent.directory = self.context, self.runtime.engine, self.context.directory
        self.windows.append(parent)
        self.context.directory.load()  # the address the store was given straight, as its notice brings it
        dialog = PullModelDialog(parent, self.context.directory.host(host['id']))
        fixture.server.mode = 'headers'
        fixture.server.started.clear()
        dialog.model_name_entry.set_text('test')
        dialog.on_pull_clicked(None)
        self.assertTrue(fixture.server.started.wait(1))
        pump_until(lambda: dialog.job_id is not None)
        dialog.on_cancel_clicked(None)
        # The engine's job for the download ends cancelled, the request to the server with it.
        pump_until(lambda: self.runtime.engine.get_job({'id': dialog.job_id})['state'] == 'canceled')
        self.assertTrue(dialog.requests.closed)

    def test_structured_settings_validation_and_history_restore(self):
        import json
        from src.engine import events as ev
        window, tab = self.make_window()
        tab.advanced.set_expanded(True)
        panel = tab.options_panel
        panel.output_dropdown.set_selected(2)
        panel.schema_text = '{'
        tab.chat_input.entry.set_text('return count')
        tab.chat_input.entry.emit('activate')  # Enter
        self.assertIsNone(tab.sending)
        self.assertEqual(tab.chat_input.entry.get_text(), 'return count')
        if panel._schema_dialog is not None:
            panel._schema_dialog.close()
        panel.schema_text = json.dumps({'type': 'object', 'properties': {'count': {'type': 'integer'}}, 'required': ['count']})
        panel.keep_alive_dropdown.set_selected(1)
        def chat(**kwargs):
            self.assertEqual(kwargs['format']['type'], 'object')
            self.assertEqual(kwargs['keep_alive'], 0)
            yield {'message': {'content': '{"count":"two"}'}, 'done': True}
        with provider_patch('chat', side_effect=chat):
            self.sent(tab, 'return count')
        self.assertEqual(self.ends(tab)[-1]['metadata'][ev.TUREEN]['validation']['status'], 'schema_mismatch')
        session = tab.session_id
        closed = []
        tab.close_session(lambda: closed.append(True))
        pump_until(lambda: bool(closed))
        restored = window.open_chat_tab(store_reads.conversation_page(self.storage, session))
        self.tabs.append(restored)
        pump_until(lambda: not restored.loading and restored.options_panel.schema_text == panel.schema_text, timeout=10)
        self.assertEqual(restored.options_panel.get_request_settings()['keep_alive'], 0)
        from src.widgets import timeline as tl
        pump_until(lambda: any(kind == tl.ASSISTANT for _row, kind in restored.timeline.rows()), timeout=10)
        bubble, = self.replies(restored)
        pump_until(lambda: 'does not match' in bubble.json_view.status_label.get_text(), timeout=10)
        restored.options_panel.output_dropdown.set_selected(0)
        self.assertIsNotNone(bubble.json_view)

    def test_schema_import_apply_and_json_export(self):
        import json
        from pathlib import Path
        from gi.repository import Gio
        from src.widgets.json_view import SchemaEditor, JsonResponseView, buffer_text
        from gi.repository import Adw
        path = Path(self.temp.name) / 'schema.json'
        path.write_text('{"type":"object"}')
        applied = []
        parent = Adw.Window()
        self.windows.append(parent)
        parent.present()
        editor = SchemaEditor('', applied.append)
        editor.present(parent)
        dialog = unittest.mock.Mock()
        dialog.open.side_effect = lambda parent, cancel, callback: callback(dialog, None)
        dialog.open_finish.return_value = Gio.File.new_for_path(str(path))
        with patch('src.widgets.json_view.Gtk.FileDialog', return_value=dialog):
            editor.import_schema()
            pump_until(lambda: bool(buffer_text(editor.editor)))
        editor.apply_schema()
        self.assertEqual(json.loads(applied[0]), {'type': 'object'})
        invalid = SchemaEditor('{', applied.append)
        invalid.apply_schema()
        self.assertTrue(invalid.error_label.get_visible())
        self.assertEqual(len(applied), 1)
        view = JsonResponseView()
        raw = '{"value": 3}'
        view.update(raw)
        view.finish({'status': 'valid'})
        self.assertTrue(view.save_json.get_sensitive())
        self.assertEqual(view.raw, raw)
        export_path = Path(self.temp.name) / 'output.json'
        dialog.save.side_effect = lambda parent, cancel, callback: callback(dialog, None)
        dialog.save_finish.return_value = Gio.File.new_for_path(str(export_path))
        with patch('src.widgets.json_view.Gtk.FileDialog', return_value=dialog):
            view.export()
            pump_until(lambda: export_path.exists() and export_path.stat().st_size > 0)
        self.assertEqual(json.loads(export_path.read_text()), {'value': 3})
        view.update('{')
        view.finish({'status': 'incomplete'})
        self.assertFalse(view.save_json.get_sensitive())
        self.assertEqual(buffer_text(view.view), '{')

    def test_vision_controls_and_text_only_history_preserve_images(self):
        from pathlib import Path
        import base64
        from src.engine import events as ev
        # A valid 1x1 PNG is also round-tripped through the artifact store.
        texture = Gdk.MemoryTexture.new(1, 1, Gdk.MemoryFormat.R8G8B8A8, GLib.Bytes.new(bytes([255, 0, 0, 255])), 4)
        png = base64.b64encode(texture.save_to_png_bytes().get_data()).decode('ascii')
        path = Path(self.temp.name) / 'image.png'
        path.write_bytes(base64.b64decode(png))
        tab = self.make_tab()

        def model(*capabilities):
            # What the host says of the model, to the composer and to the run, which asks it again.
            self.stack.enter_context(provider_patch('show_model', return_value={'capabilities': list(capabilities)}))
            self.context.services.catalog.invalidate()
            tab.chat_input.set_model_details({'capabilities': list(capabilities)})
        model('vision')
        tab.chat_input.selected_image_paths = [str(path)]
        tab.chat_input.update_image_preview()
        pump_until(lambda: not tab.chat_input.pending_imports)
        requests = []
        def chat(**kwargs):
            requests.append(kwargs['messages'])
            yield {'message': {'content': 'a red pixel'}, 'done': True}
        with provider_patch('chat', side_effect=chat):
            self.sent(tab, 'describe this')
            self.assertIn('images', requests[0][0])
            model('completion')
            self.assertEqual(tab.chat_input.attach_button.get_tooltip_text(), 'Attach a PDF')  # and no image
            self.assertIn('only text history', tab.chat_input.capability_notice.get_text())
            self.sent(tab, 'continue without vision')
            self.assertTrue(all('images' not in msg for msg in requests[-1]))
            self.assertTrue(self.ends(tab)[-1]['metadata'][ev.TUREEN]['historyImagesOmitted'])
            tab.chat_input.selected_image_paths = [str(path)]
            tab.chat_input.update_image_preview()
            pump_until(lambda: not tab.chat_input.pending_imports)
            tab.chat_input.entry.set_text('keep draft')
            tab.chat_input.entry.emit('activate')  # Enter
            self.assertEqual(tab.chat_input.entry.get_text(), 'keep draft')
            self.assertEqual(len(requests), 2)
            model('vision')
            self.sent(tab, 'keep draft')
            self.assertIn('images', requests[-1][0])
        tab.chat_input.set_model_details(None)
        self.assertTrue(tab.chat_input.attach_button.get_sensitive())
        self.assertFalse(tab.chat_input.capability_notice.get_visible())

    def test_native_tabs_sidebar_actions_and_deferred_close(self):
        from src.engine import events as ev
        from src.providers import RequestCancelled
        window, first = self.make_window()
        second = window.new_chat_tab()
        self.tabs.append(second)
        wait_for_model(second)
        # A chat is listed once its first turn is sent.
        with provider_patch('chat', side_effect=lambda **kw: iter([{'message': {'content': 'hi'}, 'done': True}])):
            for tab in (first, second):
                self.sent(tab, 'listed')
        pump_until(lambda: first.strategy.chat_id in window.chat_rows and second.strategy.chat_id in window.chat_rows)
        page = window.tab_view.get_page(first)
        window.tab_view.reorder_page(page, 1)
        window.tab_view.set_selected_page(page)
        self.assertEqual(window.history_sidebar.get_selected_item().chat_id, first.strategy.chat_id)
        window.pin_chat(first.strategy.chat_id)
        pump_until(lambda: store_reads.settled(self.storage) and window.chat_rows[first.strategy.chat_id].is_pinned)
        self.assertEqual(window.chat_rows[first.strategy.chat_id].get_section(), window.pinned_section)
        self.assertIs(window.open_chat_tab(store_reads.conversation_page(self.storage, first.strategy.chat_id)), first)
        self.assertEqual(window.tab_view.get_n_pages(), 2)
        window.update_tab_title(first.strategy.chat_id, 'Renamed')
        self.assertEqual(page.get_title(), 'Renamed')
        entered = threading.Event()
        def chat(**kwargs):
            yield {'message': {'content': 'partial'}, 'done': False}
            entered.set()
            while not kwargs['cancellable'].is_cancelled():
                time.sleep(0.01)
            raise RequestCancelled()
        with provider_patch('chat', side_effect=chat):
            first.chat_input.entry.set_text('save before close')
            first.chat_input.entry.emit('activate')  # Enter
            self.assertTrue(entered.wait(5))
            pump_until(lambda: first.request is not None)
            self.assertTrue(page.get_loading())
            release = threading.Event()
            self.addCleanup(release.set)
            self.storage.submit(lambda: release.wait(10))
            first.chat_input.entry.set_text('typed while it closes')
            seen = []  # the draft as stored when the page is taken away
            window.tab_view.connect('notify::n-pages', lambda *args: seen.append(
                store_reads.get_draft(self.storage, first.draft.id)))
            window.tab_view.close_page(page)
            # While the earlier write is held, the page stays.
            held = time.monotonic() + 0.5
            pump_until(lambda: time.monotonic() > held, timeout=5)
            self.assertEqual(window.tab_view.get_n_pages(), 2)
            self.assertFalse(first._disposed)
            release.set()
            pump_until(lambda: window.tab_view.get_n_pages() == 1, timeout=10)
            pump_until(lambda: self.runtime.engine.idle, timeout=10)
        # The draft was saved before the close was reported.
        self.assertEqual(seen[0]['text'], 'typed while it closes')
        self.assertEqual(self.ends(first)[-1]['metadata'][ev.TUREEN]['status'], 'stopped')
        presented = []
        with patch('src.window.Adw.AlertDialog.present', lambda dialog, parent: presented.append(dialog)):
            window.activate_action('win.history_delete', GLib.Variant('s', first.strategy.chat_id))  # the row's Delete
        dialog, = presented
        dialog.emit('response', 'delete')
        pump_until(lambda: store_reads.get_chat(self.storage, first.strategy.chat_id) is None, timeout=10)
        pump_until(lambda: first.strategy.chat_id not in window.chat_rows, timeout=10)

    def test_running_models_refresh_unload_busy_and_close(self):
        from src.model_manager import ModelManagerDialog, running_model_subtitle
        from src.lanes import model_key
        unloading_models = self.context.services.models.reserved
        self.stack.enter_context(provider_patch('list_models', return_value=[]))
        calls = []
        def running(host, **kwargs):
            calls.append(host)
            return [{'name': 'test', 'size_vram': 0, 'context_length': 4096}]
        self.stack.enter_context(provider_patch('running', side_effect=running))
        # A run holding the model, as the registry counts it; the dialog asks nothing else.
        claim = self.context.services.models.claim(self.storage.get_all_hosts()[0], 'test')
        manager = ModelManagerDialog(self.context)
        manager.model_stack.set_visible_child_name('running')
        manager.present()
        pump_until(lambda: bool(manager._running_rows))
        row, host, model, button, _busy = manager._running_rows[0]
        self.assertFalse(button.get_sensitive())
        self.assertIn('Unavailable', running_model_subtitle({'size_vram': 0}))
        self.assertNotIn('VRAM: Unavailable', row.get_subtitle())
        claim.release()
        manager.update_unload_buttons()
        # Asked of the host again, through the engine, which no longer counts the model in use.
        pump_until(lambda: manager._running_rows and manager._running_rows[0][3].get_sensitive())
        row, host, model, button, _busy = manager._running_rows[0]
        self.assertTrue(button.get_sensitive())
        gate = threading.Event()
        def unload(*args, **kwargs):
            gate.wait(2)
            return {'done': True}
        with provider_patch('unload', side_effect=unload) as api:
            manager.on_unload_clicked(button, host, model)
            self.assertFalse(button.get_sensitive())
            pump_until(lambda: model_key(host, model) in unloading_models)  # the engine holds it while it unloads
            manager.on_unload_clicked(button, host, model)
            gate.set()
            pump_until(lambda: model_key(host, model) not in unloading_models and not manager._running_pending
                       and not manager._unloading)
            self.assertEqual(api.call_count, 1)
        self.assertGreaterEqual(len(calls), 2)
        manager.close()
        pump_until(lambda: manager._poll_id is None and self.context.services.idle)
        self.assertTrue(manager.requests.closed)

    def test_running_model_refresh_ignores_old_host_and_does_not_overlap(self):
        from src.model_manager import ModelManagerDialog
        self.stack.enter_context(provider_patch('list_models', return_value=[]))
        old_host = self.storage.get_all_hosts()[0]
        self.known(self.storage.add_host('Other', 'http://other:11434', False))
        gate, started = threading.Event(), threading.Event()
        calls = []
        def running(host, **kwargs):
            calls.append(host.url)
            if host.url == old_host['hostname']:
                started.set()
                gate.wait(3)
                return [{'name': 'old'}]
            return [{'name': 'new'}]
        with provider_patch('running', side_effect=running):
            manager = ModelManagerDialog(self.context)
            manager.model_stack.set_visible_child_name('running')
            manager.present()
            pump_until(started.is_set)
            manager.refresh_running()
            self.assertEqual(calls.count(old_host['hostname']), 1)
            manager.host_dropdown.set_selected(1)
            pump_until(lambda: manager._running_rows and manager._running_rows[0][2] == 'new')
            gate.set()
            pump_until(lambda: self.context.services.idle)
            self.assertEqual(manager._running_rows[0][2], 'new')
            manager.close()

    def test_a_host_another_client_changes_shows_in_the_window(self):
        from src.engine.calls import EngineService
        from src.engine.client import EngineClient
        from src.engine.connection import Connection, hello
        from src.engine.server import Server
        window, tab = self.make_window()
        host = tab.options_panel.get_selected_host()
        engine = getattr(self.runtime.engine, 'inner', self.runtime.engine)  # the engine itself, in either mode
        folder = tempfile.mkdtemp(prefix='tw')
        self.addCleanup(shutil.rmtree, folder, True)
        path = os.path.join(folder, 's')
        server = Server(path, EngineService(engine, f'unix:{path}', '0.0-test'), marks=lambda _sock: False).start()
        self.addCleanup(server.stop)
        other = EngineClient(Connection.open(path, hello('other', '0', 'window')))
        self.addCleanup(other.close)
        other.update_host({'id': host['id'], 'name': 'Renamed elsewhere'})
        pump_until(lambda: tab.options_panel.get_selected_host()['name'] == 'Renamed elsewhere')
        self.assertEqual(self.context.directory.host(host['id'])['name'], 'Renamed elsewhere')
        added = other.add_host({'name': 'Added elsewhere', 'url': 'http://elsewhere:11434', 'provider': 'ollama'})
        pump_until(lambda: [h['name'] for h in tab.options_panel.host_list][-1:] == ['Added elsewhere'])
        other.delete_host({'id': added['id']})
        pump_until(lambda: added['id'] not in [h['id'] for h in tab.options_panel.host_list])
        self.assertEqual(tab.options_panel.get_selected_host()['id'], host['id'])

    def test_manager_dialogs_attach_to_window_and_close_on_shutdown(self):
        from gi.repository import Adw
        from src.host_manager import HostManagerDialog
        from src.model_manager import ModelDetailsView, PullModelDialog
        self.stack.enter_context(provider_patch('list_models', return_value=[{'name': 'test', 'details': None}]))
        self.stack.enter_context(provider_patch('running', return_value=[]))
        window, tab = self.make_window()
        window.present()
        pump_until(window.get_mapped)
        window.on_manage_hosts()
        hosts = window.get_visible_dialog()
        self.assertIsInstance(hosts, HostManagerDialog)
        hosts.close()
        pump_until(lambda: hosts.requests.closed)
        models = window.on_manage_models()
        self.assertIsInstance(models, Adw.Dialog)
        pump_until(lambda: self.context.services.idle and window.get_visible_dialog() is models)
        models.on_pull_clicked(None)
        pull = window.get_visible_dialog()
        self.assertIsInstance(pull, PullModelDialog)
        self.assertIs(pull.owner, models)
        pull.on_cancel_clicked(None)
        pump_until(lambda: pull.requests.closed and window.get_visible_dialog() is models)
        models.on_model_info_clicked(None, {'name': 'test'})
        details = window.get_visible_dialog()
        self.assertIsInstance(details, ModelDetailsView)
        window.lookup_action('skill_manager').activate(None)
        skills = window.skill_manager
        self.assertIs(window.get_visible_dialog(), skills)
        with patch.object(self.context.services, 'shutdown'):
            window.request_shutdown()
            pump_until(lambda: models.requests.closed and details.requests.closed
                       and skills.requests.closed)
            self.assertNotIn(models, window.model_managers)
            self.assertIsNone(window.skill_manager)
            pump_until(lambda: window._allow_close)

    def test_adaptive_window_shortcuts_and_schema_layout(self):
        from gi.repository import Adw
        window, tab = self.make_window()
        window.set_default_size(400, 800)
        window.present()
        pump_until(lambda: window.get_mapped() and window.split_view.get_collapsed())
        self.assertLessEqual(window.get_width(), 400)
        window.lookup_action('toggle_sidebar').activate(None)
        self.assertTrue(window.split_view.get_show_sidebar())
        # A chat is listed once it has sent a turn.
        with provider_patch('chat', return_value=iter([{'message': {'content': 'Listed'}, 'done': True}])):
            self.sent(tab, 'List me')
        pump_until(lambda: tab.session_id in window.chat_rows)
        item = window.chat_rows[tab.session_id]
        pump_until(lambda: store_reads.settled(self.storage))
        window.on_history_activated(window.history_sidebar, item.get_index())
        self.assertFalse(window.split_view.get_show_sidebar())
        tab.advanced.set_expanded(True)
        tab.options_panel.open_settings()
        self.assertEqual(tab.options_panel._settings_dialog.get_title(), 'Chat Settings')
        tab.options_panel.output_dropdown.set_selected(2)
        tab.options_panel.keep_alive_dropdown.set_selected(5)
        tab.options_panel.keep_alive_entry.set_text('17')
        tab.options_panel.schema_text = '{"type":"object"}'
        self.assertEqual(tab.options_panel.get_request_settings()['keep_alive'], 17)
        pump_until(lambda: tab.options_panel._settings_dialog.get_mapped())
        tab.options_panel._settings_dialog.close()
        pump_until(lambda: tab.options_panel._settings_dialog is None)
        self.assertLessEqual(window.get_width(), 400)
        for scheme in (Adw.ColorScheme.FORCE_DARK, Adw.ColorScheme.FORCE_LIGHT):
            Adw.StyleManager.get_default().set_color_scheme(scheme)
        second = window.new_tab()
        self.tabs.append(second)
        window.lookup_action('previous_tab').activate(None)
        self.assertIs(window.tab_view.get_selected_page().get_child(), tab)
        window.lookup_action('next_tab').activate(None)
        self.assertIs(window.tab_view.get_selected_page().get_child(), second)
        window.lookup_action('close_tab').activate(None)
        pump_until(lambda: window.tab_view.get_n_pages() == 1)
        window.set_default_size(1000, 800)
        pump_until(lambda: not window.split_view.get_collapsed())
        self.assertTrue(window.split_view.get_show_sidebar())
        Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.DEFAULT)

    def test_keep_open_after_save_error_restarts_capability_fetches(self):
        window, tab = self.make_window()
        blocked = True
        def save():
            if blocked:
                raise OSError('disk full')
        with self.assertRaises(OSError):
            self.storage.submit(save).result(2)
        tab.chat_input.set_model_details(None, loading=True)
        window.request_shutdown()
        pump_until(lambda: window._save_error_dialog is not None)
        window._save_error_dialog.emit('response', 'keep')
        pump_until(lambda: tab.chat_input.get_selected_model() == 'test'
                   and not tab.chat_input.capabilities_loading and tab.context.services.idle)
        self.assertFalse(window._shutting_down)
        self.assertIs(tab.chat_input.image_support, False)
        blocked = False
        self.storage.writer.retry()
        pump_until(lambda: store_reads.settled(self.storage))

    def test_selecting_schema_opens_editor_and_empty_send_preserves_prompt(self):
        from src.widgets.json_view import buffer_text
        window, tab = self.make_window()
        window.present()
        tab.advanced.set_expanded(True)
        panel = tab.options_panel
        self.assertIsNone(panel._settings_dialog)
        pump_until(lambda: panel.output_dropdown.get_mapped())
        tab.chat_input.entry.set_text('Return JSON with count equal to 7.')
        response = iter([{'message': {'content': '{"count":7}'}, 'done': True}])
        with provider_patch('chat', return_value=response) as chat:
            panel.output_dropdown.set_selected(2)
            pump_until(lambda: panel._schema_dialog is not None)
            editor = panel._schema_dialog
            self.assertEqual(buffer_text(editor.editor), '')
            self.assertFalse(editor.error_label.get_visible())
            self.assertEqual(tab.timeline.rows(), [])
            chat.assert_not_called()
            editor.close()
            pump_until(lambda: panel._schema_dialog is None)
            tab.chat_input.entry.emit('activate')  # Enter
            pump_until(lambda: panel._schema_dialog is not None)
            editor = panel._schema_dialog
            self.assertIn('Paste or import', editor.error_label.get_text())
            self.assertNotIn('Expecting value', editor.error_label.get_text())
            self.assertIsNone(tab.sending)
            self.assertEqual(tab.chat_input.entry.get_text(), 'Return JSON with count equal to 7.')
            self.assertEqual(tab.timeline.rows(), [])
            chat.assert_not_called()
            editor.editor.get_buffer().set_text('{')
            editor.apply_schema()
            self.assertIs(panel._schema_dialog, editor)
            self.assertEqual(panel.schema_text, '')
            self.assertIn('Invalid schema JSON', editor.error_label.get_text())
            editor.editor.get_buffer().set_text('{"type":"object","properties":{"count":{"type":"integer"}},"required":["count"]}')
            editor.apply_schema()
            pump_until(lambda: panel._schema_dialog is None)
            self.sent(tab, 'Return JSON with count equal to 7.')
            self.assertEqual(chat.call_count, 1)
            self.assertEqual(chat.call_args.kwargs['format']['required'], ['count'])
            from src.engine import events as ev
            self.assertEqual(self.ends(tab)[-1]['metadata'][ev.TUREEN]['validation']['status'], 'valid')

    def test_restoring_schema_settings_does_not_open_editor(self):
        window, tab = self.make_window()
        window.present()
        tab.advanced.set_expanded(True)
        panel = tab.options_panel
        self.assertIsNone(panel._settings_dialog)
        pump_until(lambda: panel.output_dropdown.get_mapped())
        for text in ('{"type":"object"}', ''):
            panel.output_dropdown.set_selected(0)
            with patch.object(panel, 'edit_schema') as edit:
                panel.load_options(WireOptions(), ViewState(output_mode='schema', schema_text=text))
                pump_until(lambda: True)
                edit.assert_not_called()
            self.assertEqual(panel.schema_text, text)
            self.assertTrue(panel.schema_button.get_visible())
        panel.output_dropdown.set_selected(0)
        panel.schema_text = '{'
        panel.output_dropdown.set_selected(2)
        tab.chat_input.entry.set_text('Keep this prompt')
        tab.chat_input.entry.emit('activate')  # Enter
        pump_until(lambda: panel._schema_dialog is not None)
        self.assertIn('Invalid schema JSON', panel._schema_dialog.error_label.get_text())
        self.assertEqual(tab.timeline.rows(), [])
        self.assertEqual(tab.chat_input.entry.get_text(), 'Keep this prompt')
        panel._schema_dialog.close()
        pump_until(lambda: panel._schema_dialog is None)
