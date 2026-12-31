"""The chat tab, and the tab of single responses, on the engine: each control clicked on screen in a real
window, over a real engine with the hosts' chat and generate replaced, and both what is drawn and what the engine
holds asserted. The turn itself is tested in test_chat_run.py and the single response in test_generate_run.py.
Needs a display."""
from gettext import gettext as _
import base64
import copy
import dataclasses
import json
import os
import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import PropertyMock, patch

from gi.repository import Adw, Gdk, GLib, Gtk

import image_kit
import test_openai
import test_ui
from engine_kind import until
from pdf_kit import TWO_PAGES, encoded, locked, pdf
from provider_fixture import LIMITED, READING, limited_host, provider_patch
from src import chat_run, pdf_text, run_words, sent_files
from src.context import estimate_tokens
from src.drafts import read_draft
from src.bubbles import AiBubble
from src.engine import events as ev
from src.engine import records as rec
from src.engine import reader as rd
from src.engine.reader import SessionReader
from src.knowledge import DEFAULT_RAG
from src.model_manager import ModelDetailsView
from src.providers import PROVIDERS, Capabilities, OllamaProvider, ProviderError, RequestCancelled
from src.providers.openai_platform import OpenAIProvider
from src.records import WireOptions
from src.runtime import Runtime
from src import window as window_module
from src.widgets import chat_view
from src.widgets import timeline as tl
from src.widgets.chat_view import ChatEndingRow, ChatReplyRow, ChatTab, ChatUserRow, SearchQuestionRow
from src.widgets.options_panel import OptionsPanel
from src.widgets.source_views import SourcesView
from src.window import TureenWindow
from test_ui import pump_until
import store_reads
from test_chat_run import REPLAYED
from src.engine.feed import LOST
from src.engine.connection import ConnectionClosed
from test_timeline import Log, shown
from tool_kit import Keep, KitTool, Roled, asks, kit_tools
from src.tools import NETWORK, Risk
from src.tools.executor import Executor
from urllib.parse import urlsplit

WAIT = 15
# A 1x1 PNG, as an attachment is held.
GIF = base64.b64encode(Gdk.MemoryTexture.new(1, 1, Gdk.MemoryFormat.R8G8B8A8, GLib.Bytes.new(bytes([255, 0, 0, 255])),
                                             4).save_to_png_bytes().get_data()).decode('ascii')
# Another image, as a second attachment.
OTHER = base64.b64encode(Gdk.MemoryTexture.new(1, 1, Gdk.MemoryFormat.R8G8B8A8, GLib.Bytes.new(bytes([0, 0, 255, 255])),
                                             4).save_to_png_bytes().get_data()).decode('ascii')
WEATHER = {'type': 'function', 'function': {
    'name': 'get_weather', 'description': 'The weather in a city.',
    'parameters': {'type': 'object', 'properties': {'city': {'type': 'string'}}, 'required': ['city']}}}
KNOWLEDGE = dict(DEFAULT_RAG, enabled=True, config_id='config', host='http://127.0.0.1:9', model='embed',
                 collection_ids=['source'])
FOUND = dict(query='Weather today?', host='http://127.0.0.1:9', model='embed', metric='cosine',
             config=dict(model='embed', preset='plain', dimensions=8, digest='0123456789abcdef'),
             hits=[dict(title='Reference', text='A shared passage.', id='passage', pages=[], score=0.9)])
CANCELLED = 'Tool result not provided: tool round cancelled by user.'
STOP_ICON, SEND_ICON = 'media-playback-stop-symbolic', 'system-search-symbolic'
# A process that dies while its turn's sources are searched: the turn, its prompt and an image, is left working.
CRASH_SEARCH = """
import json, sys, threading, time
sys.path[:0] = [sys.argv[1], sys.argv[1] + '/tests']
from unittest.mock import patch
from provider_fixture import provider_patch
from src.chat_run import send_params
from src.records import ModelTarget, RequestSettings, ViewState
from src.runtime import Runtime
from src.drafts import attach

provider_patch('chat', side_effect=lambda **kwargs: iter(())).start()
import runner_home
runner_home.skills_of_a_child()
runtime = Runtime(sys.argv[2]).start()
patch.object(runtime.context.services.catalog, 'models', return_value=[('one', None)]).start()
patch.object(runtime.context.services.catalog, 'details', return_value=None).start()
searching = threading.Event()

def retrieve(options, query, cancel):
    searching.set()
    threading.Event().wait(60)
patch.object(runtime.context.knowledge, 'retrieve', side_effect=retrieve).start()
host = runtime.context.storage.get_all_hosts()[0]
attached = attach(runtime.engine, [sys.argv[4]])
settings = RequestSettings(target=ModelTarget(host['id'], None, 'one'), view=ViewState(knowledge=json.loads(sys.argv[3])))
task = runtime.engine.send(send_params(settings, 'Searched as it died', attached))
print(task['id'], flush=True)
searching.wait(30)
time.sleep(0.5)  # the search's call is written before it is made
print('waiting', flush=True)
threading.Event().wait(60)
"""


def piece(content='', thinking='', **extra):
    return dict(message={'content': content, 'thinking': thinking}, done=False, **extra)


def done(**counts):
    return dict(message={'content': ''}, done=True, done_reason='stop', **counts)


def answer(text='An answer', thinking=''):
    """A host that thinks, if asked to, and answers with its figures."""
    def chat(**kwargs):
        if thinking:
            yield piece(thinking=thinking)
        yield piece(text)
        yield done(prompt_eval_count=7, eval_count=3, eval_duration=1_000_000_000)
    return chat


def calls(*made):
    """A host that answers with a round of calls."""
    def chat(**kwargs):
        yield dict(message={'content': '', 'tool_calls': list(made)}, done=False)
        yield done(eval_count=2)
    return chat


def call(city='Leeds', id=None):
    made = {'function': {'name': 'get_weather', 'arguments': {'city': city}}}
    if id:
        made['id'] = id
    return made


def silent(entered):
    """A host that says nothing, tells `entered`, and waits to be stopped."""
    def chat(**kwargs):
        entered.set()
        until(kwargs['cancellable'].is_cancelled, message='The turn was never stopped')
        raise RequestCancelled()
        yield  # a generator
    return chat


def stalled(entered, said='Half an'):
    """A host that says `said`, tells `entered`, and waits to be stopped."""
    def chat(**kwargs):
        yield piece(said)
        entered.set()
        until(kwargs['cancellable'].is_cancelled, message='The turn was never stopped')
        raise RequestCancelled()
    return chat


def find(widget, kind):
    found = [widget] if isinstance(widget, kind) else []
    child = widget.get_first_child()
    while child:
        found += find(child, kind)
        child = child.get_next_sibling()
    return found


def texts(widget):
    return [label.get_text() for label in find(widget, Gtk.Label) if label.get_visible()]


class ViewCase(unittest.TestCase):
    """A window over a real engine, the hosts' model lists and chat replaced. A new chat has no tool on, but where
    `STARTED` says it starts as the application's does, with the web on (WP-379)."""
    STARTED = False

    def setUp(self):
        test_ui.UITests.setUp(self)
        asks(self.storage.db.settings)
        start = OptionsPanel.start_tools
        self.stack.enter_context(patch.object(OptionsPanel, 'start_tools',
                                              lambda panel: start(panel) if self.STARTED else None))
        # The model thinks, takes tools and reads images.
        self.stack.enter_context(provider_patch('show_model', return_value={
            'capabilities': ['completion', 'thinking', 'tools', 'vision']}))
        self.chat = self.stack.enter_context(provider_patch('chat', side_effect=answer()))
        self.addCleanup(self.close)

    def tearDown(self):
        pass  # `close`, after every cleanup the test added

    def close(self):
        for tab in self.tabs:
            if isinstance(tab, ChatTab) and not tab.closing and not tab._shutting_down:
                tab.stop()
        engine = self.runtime.engine
        pump_until(lambda: engine.idle or all(t['status']['state'] in rec.TERMINAL + rec.WAITING
                                               for t in engine.list_tasks({'pageSize': 100})['tasks']), timeout=WAIT)
        for tab in self.tabs:
            if isinstance(tab, ChatTab) and not tab.closing and not tab._shutting_down:
                tab.close_session(lambda: None)
        test_ui.UITests.tearDown(self)

    # Helpers.

    def window(self):
        window = TureenWindow(context=self.runtime.window_context())
        self.windows.append(window)
        window.present()
        tab = window.tab_view.get_nth_page(0).get_child()
        self.tabs.append(tab)
        test_ui.wait_for_model(tab)
        return window, tab

    def tools_title(self, tab):
        """What the switcher says of the composer's Tools page."""
        return tab.editor.pages.get_page(tab.editor.page_scrollers['tools']).get_title()

    def click(self, button):
        """A control as the person meets it: on screen and sensitive, one in a menu once the menu is opened, then clicked."""
        popover = button.get_ancestor(Gtk.Popover)
        if popover is not None and isinstance(popover.get_parent(), Gtk.MenuButton) and not popover.get_visible():
            pump_until(popover.get_parent().get_mapped, timeout=WAIT)
            popover.get_parent().popup()
        began = time.monotonic()

        def met():
            if button.get_mapped() and button.get_sensitive():
                return True
            # A row of the timeline that is drawn and not on the screen (CI's display lays the window out, and a question
            # under a long chat was below what it shows, 2026-12-31): scrolled to, as the person would, once it has not
            # come into view by itself.
            if not button.get_mapped() and time.monotonic() - began > 2:
                held = button.get_ancestor(tl.RowWidget)
                if held is not None and held.row is not None and held.timeline is not None and not held.get_mapped():
                    held.timeline.show_row(held.row.id)
            return False
        try:
            pump_until(met, timeout=WAIT)
        except AssertionError:
            chain, widget = [], button
            while widget is not None:
                chain.append((type(widget).__name__, widget.get_visible(), widget.get_sensitive(), widget.get_mapped()))
                widget = widget.get_parent()
            print('CLICK', button, chain[:8])
            raise
        button.emit('clicked')

    def type(self, tab, prompt):
        tab.chat_input.entry.restore_draft(prompt)
        tab.draft.changed()

    def send(self, tab, prompt):
        self.type(tab, prompt)
        self.click(tab.chat_input.send_button)

    def settled(self, tab):
        """The tab idle, its last run ended or waiting, and every write made."""
        # The engine is idle before the run's last events have reached the tab, which come by a thread of their
        # own: the tab has them once it no longer reads its newest run as working.
        pump_until(lambda: tab.sending is None and tab.request is None and not tab.answers.answering
                   and self.runtime.engine.idle and (tab.closing or tab.state not in (rd.NEW, rd.WORKING))
                   and store_reads.settled(self.storage)
                   and not self.storage.pending_callbacks and self.context.services.idle, timeout=WAIT)

    def task(self, tab):
        return self.runtime.engine.get_task({'id': tab.task_id})

    def tasks(self, tab):
        return self.runtime.engine.list_tasks({'contextId': tab.session_id, 'pageSize': 100})['tasks']

    def reach(self, tab, *states):
        pump_until(lambda: tab.task_id is not None and self.task(tab)['status']['state'] in states, timeout=WAIT)
        return self.task(tab)

    def shown(self, tab, kind=None):
        return [row_id for row_id, row_kind in tab.timeline.rows() if kind is None or row_kind == kind]

    def drawn(self, tab, kind):
        rows = self.shown(tab, kind)
        pump_until(lambda: all(tab.timeline.row_widget(row_id) is not None for row_id in rows), timeout=WAIT)
        return [tab.timeline.row_widget(row_id) for row_id in rows]

    def bubbles(self, tab):
        return [row.bubble for row in self.drawn(tab, tl.ASSISTANT)]

    def reply(self, tab, text):
        """The last reply, once it says `text` and its end is drawn."""
        pump_until(lambda: self.bubbles(tab) and self.bubbles(tab)[-1].full_text == text
                   and self.drawn(tab, tl.ASSISTANT)[-1]._ended, timeout=WAIT)
        return self.bubbles(tab)[-1]

    def reopen(self, window, session):
        tab = window.open_chat_tab(store_reads.conversation_page(self.storage, session))
        self.tabs.append(tab)
        pump_until(lambda: not tab.loading, timeout=WAIT)
        test_ui.wait_for_model(tab)
        return tab

    def close_tab(self, tab):
        """Close a tab as its close button does: the window waits for the tab, then takes its page away."""
        window = tab.get_root()
        section = window.section_of(tab) if window is not None else None
        if section is not None:
            # As its close button does: the page is asked to close.
            section.tab_view.close_page(section.tab_view.get_page(tab))
            pump_until(lambda: tab._disposed and window.section_of(tab) is None, timeout=WAIT)
            return
        closed = []
        tab.close_session(lambda: closed.append(True))
        pump_until(lambda: bool(closed), timeout=WAIT)

    def stored(self, session):
        """A session's runs as the run store keeps them, each a reader's tree."""
        runs, _before = self.runtime.engine.run_store.read_session(session)
        return [reader.tree() for reader in SessionReader.fold(runs)]

    def given(self):
        """What the host was sent last."""
        return self.chat.call_args.kwargs['messages']

    def tools(self, tab, definitions=(WEATHER,)):
        tab.options_panel.tools_text = json.dumps(list(definitions))
        tab.options_panel.tools_check.set_active(True)

    def knowledge(self, tab):
        tab.knowledge_control.load(copy.deepcopy(KNOWLEDGE))

    def enter(self, tab):
        """Enter in the composer: what is left when the button is off."""
        tab.chat_input.entry.emit('activate')

    def blocked_search(self):
        """A search that waits to be stopped: (entered, the patch)."""
        entered = threading.Event()

        def retrieve(options, query, cancel):
            entered.set()
            until(cancel.is_cancelled, message='The search was never stopped')
            raise RequestCancelled()
        return entered, patch.object(self.context.knowledge, 'retrieve', side_effect=retrieve)

    def given_back(self, tab, prompt, images):
        pump_until(lambda: tab.chat_input.entry.read_draft() == prompt and tab.chat_input.get_images() == images,
                   timeout=WAIT)

    def hold_writes(self):
        """Hold the storage writer behind a write of its own: (release)."""
        release = threading.Event()
        self.addCleanup(release.set)
        self.storage.submit(release.wait, WAIT)
        return release

    def pump(self, seconds):
        end = time.monotonic() + seconds
        pump_until(lambda: time.monotonic() > end, timeout=seconds + 5)

    def failing_write(self):
        """A write that fails once, as on a full disk: to submit."""
        tries = []

        def failing():
            tries.append(1)
            if len(tries) == 1:
                raise OSError('The disk is full (a test)')
        return failing

    def keep_open(self, window, quit=True, idle=True, then=None):
        """A save fails as the application quits (`quit`: the quit is asked here, after the failure; else it was
        asked before, and `then` lets it go on), and Keep Open is chosen; then the disk has room again."""
        writer, presented = self.storage.writer, []
        with patch('src.window.Adw.AlertDialog.present', lambda dialog, parent: presented.append(dialog)):
            writer.submit(self.failing_write())
            pump_until(lambda: writer.error is not None, timeout=WAIT)
            # The window hears of it by the engine's notice, in its own time: a quit that goes on before it has
            # is another case, which ends with nothing said unless something of the window's own is unwritten.
            pump_until(lambda: window._store_error is not None, timeout=WAIT)
            if quit:
                window.request_shutdown()
            elif then is not None:
                then()
            pump_until(lambda: any(d.get_heading() == 'Changes could not be saved' for d in presented), timeout=WAIT)
        dialog = next(d for d in presented if d.get_heading() == 'Changes could not be saved')
        dialog.emit('response', 'keep')  # its Keep Open
        self.assertFalse(window._shutting_down)
        writer.retry()
        pump_until(lambda: writer.idle and writer.error is None and (not idle or self.runtime.engine.idle),
                   timeout=WAIT)

    @staticmethod
    def _items(tree):
        for stretch in tree['children']:
            yield from stretch['children']


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class ChatViewTests(ViewCase):
    # Compose and send.

    def test_a_turn_is_sent_drawn_from_its_events_and_kept_in_the_run_store_only(self):
        window, tab = self.window()
        self.chat.side_effect = answer('Bright enough', thinking='Lanterns...')
        tab.chat_input.load_thinking_val(True)
        tab.options_panel.system_prompt_entry.set_text('Be brief.')
        draft_id = tab.draft.id
        self.send(tab, 'How bright?')
        self.settled(tab)
        bubble = self.reply(tab, 'Bright enough')
        # Drawn: the question, the reasoning, the reply under its host and model, and its figures.
        user, = self.drawn(tab, tl.USER)
        self.assertIsInstance(user, ChatUserRow)
        self.assertIsInstance(self.drawn(tab, tl.ASSISTANT)[0], ChatReplyRow)
        self.assertEqual(user.label.get_text(), 'How bright?')
        reasoning, = self.drawn(tab, tl.REASONING)
        self.assertEqual(reasoning.label.get_text(), 'Lanterns...')
        host = self.storage.get_all_hosts()[0]
        pump_until(lambda: bubble.header.get_label() == f"{host['name']} (test)", timeout=WAIT)
        self.assertEqual(bubble._stats_label.get_text(),
                         'Prompt: 7 tokens | Generated: 3 tokens | Generation: 1.00s | Tokens/s: 3.00 | Finish: stop')
        self.assertFalse(tab.empty.get_visible())
        # Held: one run, its record what the panel said, the draft consumed, the composer empty.
        task, = self.tasks(tab)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        tree, = self.stored(tab.session_id)
        record = tree['fields']['request']
        self.assertEqual((record['kind'], record['system'], record['thinking'], record['target']['model']),
                         ('chat', 'Be brief.', True, 'test'))
        self.assertEqual(self.given(), [{'role': 'system', 'content': 'Be brief.'},
                                        {'role': 'user', 'content': 'How bright?'}])
        self.assertIsNone(store_reads.get_draft(self.storage, draft_id))
        self.assertEqual(tab.chat_input.entry.read_draft(), '')
        # The session is the sidebar's chat, titled by its first prompt; the old tables are gone (version 47).
        self.assertEqual(tab.strategy.chat_id, tab.session_id)
        self.assertEqual(tab.title, 'How bright?')
        pump_until(lambda: tab.session_id in window.sections['chats'].history.chat_rows, timeout=WAIT)
        with self.storage.db.connections.connection() as conn:
            self.assertIsNone(conn.execute("SELECT 1 FROM sqlite_master WHERE name='chats'").fetchone())
        # A second turn is sent after the first, as the chat sent it.
        self.chat.side_effect = answer('Twenty miles')
        self.send(tab, 'How far?')
        self.settled(tab)
        self.reply(tab, 'Twenty miles')
        self.assertEqual([m['content'] for m in self.given()], ['Be brief.', 'How bright?', 'Bright enough', 'How far?'])
        self.assertEqual(len(self.drawn(tab, tl.USER)), 2)

    def test_an_image_over_the_bound_is_refused_where_one_that_cannot_be_read_is_and_never_decoded(self):
        _window, tab = self.window()
        composer = tab.chat_input
        huge, small = os.path.join(self.temp.name, 'huge.png'), os.path.join(self.temp.name, 'small.png')
        Path(huge).write_bytes(image_kit.HUGE)
        Path(small).write_bytes(base64.b64decode(GIF))
        said = []
        with patch.object(composer, '_toast', side_effect=said.append), image_kit.watched_decoding() as seen:
            # Attached by hand, pasted or opened: the toast of the decoder's error, and the small one attached.
            composer.import_images([huge, small])
            pump_until(lambda: not composer.pending_imports and said, timeout=WAIT)
            self.assertEqual(composer.restored_images, [GIF])
            self.assertEqual(len(said), 1)
            self.assertIn('too large', said[0])
            # Restored from a draft: the notice of an image that cannot be restored.
            composer.restore_images([base64.b64encode(image_kit.HUGE).decode('ascii')])
            self.assertTrue(composer.capability_notice.get_visible())
            self.assertEqual(composer.capability_notice.get_text(),
                             _('Could not restore an image. Remove it before sending.'))
            # A file chosen and held by its path: no preview, and the send's read raises the decoder's error.
            composer.restore_images([])
            composer.selected_image_paths = [huge]
            composer.update_image_preview()
            self.assertIsNone(composer.image_preview_box.get_first_child())
            with self.assertRaises(GLib.Error):
                composer.get_images()
            composer.selected_image_paths = []
            composer.update_image_preview()
        self.assertFalse(image_kit.reached(seen))
        self.assertIn(base64.b64decode(GIF), seen)

    def test_an_image_goes_as_an_artifact_and_is_drawn_from_it(self):
        _window, tab = self.window()
        tab.chat_input.restore_images([GIF])
        self.send(tab, 'What is this?')
        self.settled(tab)
        self.reply(tab, 'An answer')
        self.assertEqual(self.given()[-1], {'role': 'user', 'content': 'What is this?', 'images': [GIF]})
        tree, = self.stored(tab.session_id)
        message = next(item for item in self._items(tree) if item['kind'] == 'message'
                       and item['fields'].get('role') == 'user')
        artifact, = message['fields']['artifacts']
        self.assertEqual(store_reads.read_artifact(self.storage, artifact), base64.b64decode(GIF))
        user, = self.drawn(tab, tl.USER)
        picture, = find(user, Gtk.Picture)
        pump_until(lambda: picture.get_paintable() is not None, timeout=WAIT)
        self.assertIsNone(picture.get_alternative_text())  # no internal id read out, as before
        self.assertEqual(tab.chat_input.get_images(), [])

    def test_each_option_of_the_panel_is_sent(self):
        _window, tab = self.window()
        panel = tab.options_panel
        panel.temperature_entry.set_text('0.25')
        panel.num_ctx_entry.set_text('4096')
        panel.seed_entry.set_text('7')
        panel.logprobs_check.set_active(True)
        panel.top_logprobs_entry.set_text('2')
        panel.stats_check.set_active(False)
        self.send(tab, 'Options')
        self.settled(tab)
        bubble = self.reply(tab, 'An answer')
        sent = self.chat.call_args.kwargs
        self.assertEqual({key: sent['options'][key] for key in ('temperature', 'num_ctx', 'seed')},
                         {'temperature': 0.25, 'num_ctx': 4096, 'seed': 7})
        self.assertEqual((sent['logprobs'], sent['top_logprobs']), (True, 2))
        self.assertFalse(hasattr(bubble, '_stats_label'))  # statistics hidden, as the panel said
        record = self.stored(tab.session_id)[0]['fields']['request']
        self.assertEqual(record['options']['seed'], 7)
        self.assertFalse(record['editor']['showStats'])

    def test_the_checks_that_ask_no_host_refuse_in_today_s_words_and_keep_the_draft(self):
        with provider_patch('show_model', return_value={'capabilities': ['completion']}):
            _window, tab = self.window()
            tab.chat_input.restore_images([GIF])
            self.type(tab, 'keep me')
            self.enter(tab)  # the button is off for an image the model cannot read: Enter is what is left
            self.assertEqual(tab.notice.get_text(), 'Remove draft images or select a vision model to send.')
            self.assertTrue(tab.notice.get_visible())
        tab.chat_input.restore_images([])
        tab.options_panel.temperature_entry.set_text('nan')
        self.enter(tab)
        self.assertEqual(tab.notice.get_text(), 'Enter a valid number.')
        tab.options_panel.close_dialogs()
        # The target is checked before the panel is read, as before: a model this window is unloading.
        unloading = self.context.directory.unloading_key(tab.options_panel.get_selected_host(), 'test')
        self.context.directory.unloading.add(unloading)
        try:
            self.enter(tab)
            self.assertEqual(tab.notice.get_text(), 'Wait for this model to finish unloading before sending.')
        finally:
            self.context.directory.unloading.discard(unloading)
        tab.options_panel.temperature_entry.set_text('')
        self.knowledge(tab)
        tab.knowledge_control.options['collection_ids'] = []
        self.enter(tab)
        self.assertEqual(tab.notice.get_text(), 'Choose an embedding configuration and at least one source.')
        # Nothing was sent or stored, and the draft is as it was.
        self.assertIsNone(tab.sending)
        self.assertEqual(self.runtime.engine.list_tasks({'pageSize': 10})['tasks'], [])
        self.assertEqual(tab.chat_input.entry.read_draft(), 'keep me')
        tab.draft.flush()
        pump_until(lambda: store_reads.settled(self.storage))
        self.assertEqual(store_reads.get_draft(self.storage, tab.draft.id)['text'], 'keep me')
        self.assertEqual(self.chat.call_count, 0)

    def test_a_check_the_run_fails_gives_the_turn_back_and_leaves_no_bubble(self):
        _window, tab = self.window()
        self.send(tab, 'First')
        self.settled(tab)
        session = tab.session_id
        # The model is unloading when the run looks: it fails the run before its host is asked.
        key = next(iter(self.context.services.models.reserved), None)
        self.assertIsNone(key)
        tab.chat_input.restore_images([GIF])
        with patch('src.chat_run.check_target', side_effect=ValueError('Select an available model before sending.')):
            self.send(tab, 'Given back')
            self.reach(tab, rec.FAILED)
            pump_until(lambda: tab.chat_input.entry.read_draft() == 'Given back' and tab.chat_input.get_images(),
                       timeout=WAIT)
        self.settled(tab)
        self.assertEqual(tab.chat_input.get_images(), [GIF])
        # What the run said is the tab's notice, shown as a refusal of the tab's own is, the composer back on.
        self.assertEqual(tab.notice.get_text(), 'Select an available model before sending.')
        self.assertTrue(tab.notice.get_visible())
        self.assertTrue(tab.chat_input.entry.get_sensitive() and tab.chat_input.send_button.get_sensitive())
        self.assertEqual(tab.chat_input.send_button.get_icon_name(), SEND_ICON)
        self.assertEqual(self.task(tab)['status']['state'], rec.FAILED)
        self.assertEqual(self.chat.call_count, 1)  # the host was never asked for it
        # The failed turn is drawn nowhere and sent to no later turn.
        self.assertEqual([row.label.get_text() for row in self.drawn(tab, tl.USER)], ['First'])
        self.assertEqual(len(self.shown(tab, tl.ASSISTANT)), 1)
        self.assertEqual(len(self.shown(tab)), 2)
        self.click(tab.chat_input.send_button)
        self.settled(tab)
        self.assertEqual([m['content'] for m in self.given()], ['First', 'An answer', 'Given back'])
        self.assertEqual(len(self.tasks(tab)), 3)
        self.assertEqual(tab.session_id, session)

    def test_a_turn_refused_by_the_engine_keeps_the_draft_and_says_why(self):
        _window, tab = self.window()
        self.type(tab, 'Refuse me')
        with patch.object(chat_run.ChatKind, 'refuse', return_value='Not this.'):
            self.click(tab.chat_input.send_button)
            pump_until(lambda: tab.sending is None and tab.notice.get_text() == 'Not this.', timeout=WAIT)
        self.settled(tab)
        self.assertEqual(self.task(tab)['status']['state'], rec.REJECTED)
        self.assertEqual(tab.chat_input.entry.read_draft(), 'Refuse me')
        self.assertEqual(self.shown(tab), [])
        self.assertEqual(self.chat.call_count, 0)
        # What was written is the session's draft now.
        tab.draft.flush()
        pump_until(lambda: store_reads.settled(self.storage))
        self.assertEqual(store_reads.get_draft(self.storage, tab.session_id)['text'], 'Refuse me')

    def test_one_send_at_a_time_and_no_control_left_on_while_it_is_prepared(self):
        _window, tab = self.window()
        entered = threading.Event()
        release = threading.Event()
        real = chat_view.attach

        def attach(*args):
            entered.set()
            release.wait(WAIT)
            return real(*args)
        tab.chat_input.restore_images([GIF])
        with patch.object(chat_view, 'attach', side_effect=attach):
            self.send(tab, 'Once')
            self.enter(tab)  # Enter, while it is prepared
            self.assertTrue(entered.wait(WAIT))
            pump_until(lambda: tab.sending is not None)
            # While it is prepared: the entry, options and sources are off, Stop is on.
            self.assertFalse(tab.chat_input.entry.get_sensitive())
            self.assertFalse(tab.options_panel.settings_content.get_sensitive() or tab.options_panel.tools_box.get_sensitive())
            self.assertFalse(tab.knowledge_control.get_sensitive())
            self.assertTrue(tab.chat_input.send_button.get_sensitive())
            self.assertEqual(tab.chat_input.send_button.get_icon_name(), 'media-playback-stop-symbolic')
            release.set()
            self.settled(tab)
        self.assertEqual(len(self.tasks(tab)), 1)
        self.assertEqual(self.chat.call_count, 1)

    def test_stop_pressed_as_a_first_turn_is_sent_stops_it_once_the_engine_has_it(self):
        window, tab = self.window()
        entered, release, asked = threading.Event(), threading.Event(), threading.Event()
        self.addCleanup(release.set)
        self.chat.side_effect = silent(asked)
        real = self.runtime.engine.send

        def send(params):
            entered.set()
            release.wait(WAIT)
            return real(params)
        with patch.object(self.runtime.engine, 'send', side_effect=send):
            self.send(tab, 'Stopped at once')
            # From the instant of sending: Stop is there, and another Send is refused.
            self.assertEqual(tab.chat_input.send_button.get_icon_name(), STOP_ICON)
            self.assertTrue(entered.wait(WAIT))
            self.enter(tab)
            self.click(tab.chat_input.send_button)  # Stop, while the engine takes the run
            self.assertFalse(tab.chat_input.send_button.get_sensitive())
            release.set()
            pump_until(lambda: tab.sending is None, timeout=WAIT)
            task, = self.tasks(tab)
            self.assertEqual(tab.task_id, task['id'])
            self.reach(tab, rec.CANCELED)
        self.settled(tab)
        self.assertEqual(len(self.tasks(tab)), 1)
        self.assertEqual(tab.chat_input.send_button.get_icon_name(), SEND_ICON)

    def test_a_reply_stopped_before_it_says_anything_is_drawn_as_a_stopped_reply(self):
        window, tab = self.window()
        host = self.storage.get_all_hosts()[0]
        asked = threading.Event()
        self.chat.side_effect = silent(asked)
        self.send(tab, 'Say nothing')
        self.assertTrue(asked.wait(WAIT))
        self.click(tab.chat_input.send_button)
        self.reach(tab, rec.CANCELED)
        self.settled(tab)

        def drawn(tab):
            pump_until(lambda: self.shown(tab, tl.ENDING), timeout=WAIT)
            row, = self.drawn(tab, tl.ENDING)
            self.assertIsInstance(row, ChatEndingRow)
            pump_until(lambda: row.bubble is not None, timeout=WAIT)
            bubble = row.bubble
            self.assertEqual(bubble.header.get_label(), f"{host['name']} (test)")
            self.assertTrue(bubble.api_expander.get_visible())
            self.assertIn('Stopped', texts(bubble))
            self.assertTrue(any(text.startswith('Elapsed: ') for text in texts(bubble)))
            self.assertFalse(row.title.get_visible())
            self.assertEqual(self.shown(tab, tl.ASSISTANT), [])
        drawn(tab)
        session = tab.session_id
        self.close_tab(tab)
        drawn(self.reopen(window, session))

    def test_a_stop_while_the_send_is_prepared_sends_nothing(self):
        _window, tab = self.window()
        release = threading.Event()
        real = chat_view.attach
        tab.chat_input.restore_images([GIF])
        with patch.object(chat_view, 'attach', side_effect=lambda *args: release.wait(WAIT) and real(*args)):
            self.send(tab, 'Never')
            pump_until(lambda: tab.sending is not None)
            self.click(tab.chat_input.send_button)
            release.set()
            pump_until(lambda: tab.sending is None, timeout=WAIT)
        self.settled(tab)
        self.assertEqual(self.runtime.engine.list_tasks({'pageSize': 10})['tasks'], [])
        self.assertEqual(tab.chat_input.entry.read_draft(), 'Never')

    # A draft's writes that fail, and images that change while a send waits.

    def failing_draft_store(self, freed):
        """The run store's draft write fails, as on a full disk, until `freed` is set."""
        runs = self.runtime.engine.run_store
        real = runs.save_named_draft

        def failing(*args):
            if not freed.is_set():
                raise sqlite3.OperationalError('disk I/O error (a test)')
            return real(*args)
        return patch.object(runs, 'save_named_draft', failing)

    def save_error(self, presented):
        pump_until(lambda: any(d.get_heading() == 'Changes could not be saved' for d in presented), timeout=WAIT)
        return next(d for d in presented if d.get_heading() == 'Changes could not be saved')

    def test_a_draft_save_that_fails_holds_the_quit_until_retry_stores_it(self):
        window, tab = self.window()
        presented, freed = [], threading.Event()
        with self.failing_draft_store(freed), patch('src.window.Adw.AlertDialog.present',
                                               lambda dialog, parent: presented.append(dialog)), \
                patch.object(self.context, 'shutdown'):
            self.type(tab, 'Kept through a failure')
            tab.draft.flush()
            dialog = self.save_error(presented)
            self.assertTrue(tab.draft.failing)
            window._save_error_dialog = None  # the dialog is answered below, after the quit is asked
            window.request_shutdown()
            pump_until(lambda: len([d for d in presented if d.get_heading() == 'Changes could not be saved']) == 2,
                       timeout=WAIT)  # the quit says it again
            self.pump(0.3)
            self.assertFalse(window._allow_close)  # held, not quit
            freed.set()
            dialog.emit('response', 'retry')
            pump_until(lambda: window._allow_close, timeout=WAIT)
        self.assertEqual(store_reads.get_draft(self.storage, tab.draft.id)['text'], 'Kept through a failure')

    def test_edits_made_while_the_writer_holds_an_error_are_stored_after_retry(self):
        window, tab = self.window()
        writer, presented = self.storage.writer, []
        with patch('src.window.Adw.AlertDialog.present', lambda dialog, parent: presented.append(dialog)):
            writer.submit(self.failing_write())
            pump_until(lambda: writer.error is not None, timeout=WAIT)
            self.type(tab, 'Typed while the disk was full')
            tab.draft.flush()
            # The window was told of the draft, which is told after the draft fails: a Retry of the dialog the
            # writer's own error brought, answered before that, would make no write of the draft.
            pump_until(lambda: tab.draft.failing and tab.draft in window._failed_drafts, timeout=WAIT)
            self.save_error(presented).emit('response', 'retry')
            pump_until(lambda: not tab.draft.failing and store_reads.settled(self.storage), timeout=WAIT)
        self.assertEqual(store_reads.get_draft(self.storage, tab.draft.id)['text'], 'Typed while the disk was full')

    def test_a_history_call_that_fails_is_said_runs_nothing_after_and_is_made_on_retry(self):
        window, tab = self.window()
        self.send(tab, 'Named')
        self.settled(tab)
        session, presented, done = tab.session_id, [], []
        engine = self.runtime.engine
        tries = []
        real = engine.update_session

        def failing(params):
            tries.append(1)
            if len(tries) == 1:
                raise OSError('The disk is full (a test)')
            return real(params)
        with patch.object(engine, 'update_session', failing), \
                patch('src.window.Adw.AlertDialog.present', lambda dialog, parent: presented.append(dialog)):
            window._in_worker(lambda: engine.update_session({'contextId': session, 'title': 'Later'}),
                              lambda: done.append(1))
            dialog = self.save_error(presented)
            self.pump(0.3)
            self.assertEqual(done, [])  # not after a failure
            dialog.emit('response', 'retry')
            pump_until(lambda: done == [1], timeout=WAIT)
        self.assertEqual(store_reads.get_chat(self.storage, session)['title'], 'Later')

    def test_an_image_added_while_a_send_waits_is_kept_in_the_session_s_draft(self):
        _window, tab = self.window()
        gate, entered = threading.Event(), threading.Event()
        self.addCleanup(gate.set)
        engine = self.runtime.engine
        real = engine.send

        def held(params):
            entered.set()
            gate.wait(WAIT)
            return real(params)
        tab.chat_input.restore_images([GIF])
        self.type(tab, 'With two images')
        tab.draft.flush()
        pump_until(lambda: store_reads.settled(self.storage), timeout=WAIT)
        with patch.object(engine, 'send', held):
            self.click(tab.chat_input.send_button)
            self.assertTrue(entered.wait(WAIT))
            tab.chat_input.restore_images([GIF, OTHER])  # pasted while the send waits
            tab.draft.changed()
            tab.draft.flush()
            pump_until(lambda: tab.draft.idle, timeout=WAIT)
            gate.set()
            self.settled(tab)
        self.assertFalse(tab.draft.failing)
        kept = store_reads.get_draft(self.storage, tab.session_id)
        self.assertEqual((kept['text'], kept['images']), ('With two images', [GIF, OTHER]))

    def test_a_draft_discarded_from_the_sidebar_while_its_send_waits_leaves_no_failure(self):
        window, tab = self.window()
        gate, entered = threading.Event(), threading.Event()
        self.addCleanup(gate.set)
        engine = self.runtime.engine
        real = engine.send

        def held(params):
            entered.set()
            gate.wait(WAIT)
            return real(params)
        tab.chat_input.restore_images([GIF])
        self.type(tab, 'Discarded while sent')
        tab.draft.flush()
        pump_until(lambda: store_reads.settled(self.storage), timeout=WAIT)
        draft_id = tab.draft.id
        with patch.object(engine, 'send', held):
            self.click(tab.chat_input.send_button)
            self.assertTrue(entered.wait(WAIT))
            tab.chat_input.restore_images([GIF, OTHER])
            tab.draft.changed()
            window.discard_draft(draft_id)
            gate.set()
            self.settled(tab)
        self.assertFalse(tab.draft.failing)
        kept = store_reads.get_draft(self.storage, tab.session_id)
        self.assertTrue(kept is None or len(kept['images']) == 2)

    def test_the_sidebar_discards_an_open_tab_s_draft_after_what_the_tab_saves(self):
        window, tab = self.window()
        self.type(tab, 'To be discarded')
        tab.draft.flush()
        window.discard_draft(tab.draft.id)
        pump_until(lambda: tab.draft.idle and store_reads.settled(self.storage), timeout=WAIT)
        self.assertIsNone(store_reads.get_draft(self.storage, tab.draft.id))

    # Streaming and endings.

    def test_a_reply_streams_and_a_stop_keeps_its_text_and_figures(self):
        window, tab = self.window()
        entered = threading.Event()
        self.chat.side_effect = stalled(entered, 'Half a')
        self.send(tab, 'Stop me')
        self.assertTrue(entered.wait(WAIT))
        pump_until(lambda: self.bubbles(tab) and self.bubbles(tab)[-1].full_text == 'Half a', timeout=WAIT)
        self.assertEqual(tab.chat_input.send_button.get_icon_name(), 'media-playback-stop-symbolic')
        self.assertIs(tab.request, tab.task_id)
        key = next(iter(self.context.services.models.active))
        self.assertEqual(key[-1], 'test')  # the model is busy while it answers
        self.click(tab.chat_input.send_button)
        self.reach(tab, rec.CANCELED)
        bubble = self.reply(tab, 'Half a')
        self.assertIn('Stopped', texts(bubble))
        self.assertTrue(any(text.startswith('Elapsed: ') for text in texts(bubble)))
        self.settled(tab)
        self.assertEqual(self.context.services.models.active, {})
        self.assertEqual(tab.chat_input.send_button.get_icon_name(), SEND_ICON)
        # Opened again, the stopped reply is drawn as it was left.
        session = tab.session_id
        self.close_tab(tab)
        tab = self.reopen(window, session)
        bubble = self.reply(tab, 'Half a')
        self.assertIn('Stopped', texts(bubble))
        self.assertTrue(any(text.startswith('Elapsed: ') for text in texts(bubble)))
        # The next turn is sent after what was said.
        self.chat.side_effect = answer()
        self.send(tab, 'Again')
        self.settled(tab)
        self.assertEqual([m['content'] for m in self.given()], ['Stop me', 'Half a', 'Again'])

    def test_a_failure_shows_its_error_and_partial_text(self):
        _window, tab = self.window()

        def broken(**kwargs):
            yield piece('Part of')
            raise ProviderError('The model stopped answering.')
        self.chat.side_effect = broken
        self.send(tab, 'Break')
        self.settled(tab)
        bubble = self.reply(tab, 'Part of')
        self.assertIn('Failed: The model stopped answering.', texts(bubble))
        self.assertEqual(self.task(tab)['status']['state'], rec.FAILED)
        # Its ending is the reply's, not a second card.
        self.assertEqual(self.shown(tab, tl.ENDING), [])

    def test_a_reply_cut_off_as_it_reasoned_shows_its_failure_in_words(self):
        # WP-241: failed at once, in words, and not asked again.
        _window, tab = self.window()
        self.chat.side_effect = cut_reasoning
        self.send(tab, 'Make it executable')
        self.settled(tab)
        words = chat_run.cut_reasoning_words(None, True)
        pump_until(lambda: f'Failed: {words}' in texts(tab.timeline), timeout=WAIT)
        self.assertEqual(self.task(tab)['status']['state'], rec.FAILED)
        self.assertEqual(self.chat.call_count, 1)

    def test_validation_the_context_estimate_and_omitted_images_are_noted(self):
        _window, tab = self.window()
        tab.chat_input.restore_images([GIF])
        self.send(tab, 'With a picture')
        self.settled(tab)
        self.reply(tab, 'An answer')
        # The context estimate, as the turn was sent: its prompt, with no history yet.
        tab.editor.show_page('context')
        pump_until(lambda: 'tokens' in tab.editor.context_label.get_text(), timeout=WAIT)
        self.assertEqual(tab.editor.context_label.get_text().split('\n')[:3],
                         ['Estimated text tokens: 4 (UTF-8 bytes ÷ 4)',
                          'History: 0; prompt: 4; system: 0; tools/schema: 0; sources: 0', 'Output allowance: 0'])
        # Now a model that reads no images: earlier ones are left out, and the reply says so.
        # The host now says the model reads no images: the composer is told, and the run asks the host again.
        self.stack.enter_context(provider_patch('show_model', return_value={'capabilities': ['completion']}))
        self.context.services.catalog.invalidate()
        tab.chat_input.set_model_details({'capabilities': ['completion']})
        self.assertIs(tab.chat_input.image_support, False)
        self.chat.side_effect = lambda **kwargs: iter([piece('{"story": 1}'), done(eval_count=1)])
        tab.options_panel.schema_text = json.dumps({'type': 'object', 'properties': {'story': {'type': 'string'}},
                                                    'required': ['story']})
        tab.options_panel.output_dropdown.set_selected(2)
        self.send(tab, 'Text only')
        self.settled(tab)
        bubble = self.reply(tab, '{"story": 1}')
        self.assertIn('Earlier images were omitted from the text-only request.', texts(bubble))
        self.assertNotIn('images', self.given()[0])
        end = self.stored(tab.session_id)[-1]
        ours = [item['fields']['metadata'][ev.TUREEN] for item in self._items(end)
                if item['kind'] == 'message' and item['fields'].get('role') == 'assistant'][-1]
        self.assertTrue(ours['historyImagesOmitted'])
        self.assertEqual(ours['validation']['status'], 'schema_mismatch')
        self.assertTrue(bubble.json_view.status_label.get_text().startswith('JSON does not match the schema'))

    def test_a_large_estimate_is_said_by_the_message_and_opens_nothing(self):
        _window, tab = self.window()
        tab.options_panel.num_ctx_entry.set_text('16')
        self.send(tab, 'A prompt long enough to fill a context of sixteen tokens and more, many times over. ' * 4)
        self.settled(tab)
        self.reply(tab, 'An answer')
        pump_until(tab.editor.offer_label.get_mapped, timeout=WAIT)
        self.assertIn('of this context', tab.editor.offer_label.get_text())
        self.assertTrue(tab.editor.folded)
        self.type(tab, 'Another')
        pump_until(lambda: 'Estimated' not in tab.editor.offer_label.get_text(), timeout=WAIT)

    def meter(self, tab, *says, never=()):
        """The composer's estimate, once it holds each of `says` and none of `never`."""
        def text():
            return tab.editor.context_label.get_text()
        try:
            pump_until(lambda: all(words in text() for words in says) and not any(words in text() for words in never),
                       timeout=WAIT)
        except AssertionError:
            raise AssertionError(f'{says} {never}: {text()}') from None

    def test_the_draft_s_estimate_goes_by_the_context_size_the_person_gave_the_model(self):
        host = self.storage.get_all_hosts()[0]
        _window, tab = self.window()
        tab.editor.show_page('context')
        self.type(tab, 'word ' * 1000)
        self.meter(tab, 'server default', never=('Explicit context',))
        # Its own page wrote it: read again by this tab, on a worker, and the estimate made again.
        self.runtime.engine.set_model_settings({'hostId': host['id'], 'model': 'test', 'contextSize': 1300})
        self.context.directory.model_settings_changed(host['id'], 'test')
        self.meter(tab, 'Context size you gave this model: 1300', 'of this context', never=('server default',))
        # A chat's own Context size wins, as on the wire.
        tab.options_panel.num_ctx_entry.set_text('4000')
        self.type(tab, 'word ' * 1001)
        self.meter(tab, 'Explicit context: 4000', never=('of this context',))
        tab.options_panel.num_ctx_entry.set_text('')
        self.type(tab, 'word ' * 1000)
        self.meter(tab, 'Context size you gave this model: 1300')
        # Never past the most the model takes, once its host has said it.
        tab.chat_input.set_model_details({'capabilities': ['completion'], 'context_length': 1100})
        self.meter(tab, 'Context the host reports: 1100', never=('you gave',))
        self.runtime.engine.set_model_settings({'hostId': host['id'], 'model': 'test', 'contextSize': None})
        self.context.directory.model_settings_changed(host['id'], 'test')
        self.meter(tab, 'server default', never=('Explicit context', 'the host reports'))

    def test_the_estimate_goes_by_the_smallest_context_among_the_model_s_fallbacks(self):
        details = {'test': {'capabilities': ['completion', 'tools'], 'context_length': 90000},
                   'two': {'capabilities': ['completion', 'tools'], 'context_length': 50000},
                   'three': {'capabilities': ['completion'], 'context_length': 1300}}
        self.stack.enter_context(provider_patch('list_models', return_value=list(details)))
        self.stack.enter_context(provider_patch('show_model', side_effect=lambda host, name, **kwargs: details[name]))
        self.stack.enter_context(patch.object(OllamaProvider, 'capabilities', dataclasses.replace(
            OllamaProvider.capabilities, context_size=False, running_models=False, fallback_models=3)))
        self.context.directory.load()
        host = self.storage.get_all_hosts()[0]
        self.runtime.engine.set_model_settings({'hostId': host['id'], 'model': 'test', 'fallbacks': ['two', 'three']})
        _window, tab = self.window()
        tab.editor.show_page('context')
        self.type(tab, 'word ' * 1000)
        self.meter(tab, 'Context the host reports: 1300', 'of this context')
        # A request with tools is sent without the one that takes none.
        for tools, limit in ((None, 1300), ([{'type': 'function'}], 50000)):
            _latest, size = tab._measured('word', WireOptions(tools=tools), (), None)
            self.assertEqual(size['capacity'], limit)
        # A fallback's own size, given on its page, counts as the model's own does.
        self.runtime.engine.set_model_settings({'hostId': host['id'], 'model': 'two', 'contextSize': 1100})
        self.context.directory.model_settings_changed(host['id'], 'two')
        self.type(tab, 'word ' * 1001)
        self.meter(tab, 'Context size you gave this model: 1100')
        self.runtime.engine.set_model_settings({'hostId': host['id'], 'model': 'test', 'fallbacks': []})
        self.context.directory.model_settings_changed(host['id'], 'test')
        self.meter(tab, 'Context the host reports: 90000', never=('of this context',))

    def test_on_a_host_that_reports_nothing_the_size_is_read_as_the_tab_opens_and_not_sent(self):
        self.stack.enter_context(provider_patch('list_models', return_value=['test', 'two']))
        self.stack.enter_context(patch.object(OllamaProvider, 'capabilities', dataclasses.replace(
            OllamaProvider.capabilities, context_size=False, running_models=False)))
        host = self.storage.get_all_hosts()[0]
        self.runtime.engine.set_model_settings({'hostId': host['id'], 'model': 'test', 'contextSize': 1300})
        _window, tab = self.window()
        tab.editor.show_page('context')
        self.type(tab, 'word ' * 1000)
        self.meter(tab, 'Context size you gave this model: 1300', 'of this context', never=('server default',))
        self.send(tab, 'word ' * 1000)
        self.settled(tab)
        self.reply(tab, 'An answer')
        self.assertNotIn('num_ctx', self.chat.call_args.kwargs['options'])
        # Another model has none: the size goes with the one it was given to, with nothing typed since.
        tab.editor.show_page('context')  # folded away as the message was sent
        self.type(tab, 'word ' * 1000)
        self.meter(tab, 'Context size you gave this model: 1300')
        tab.chat_input.model_dropdown.set_selected(1)
        self.meter(tab, 'Assumed context: 128000', never=('you gave', 'of this context'))

    def test_the_meter_goes_by_the_host_s_context_or_the_one_assumed_and_follows_the_setting(self):
        self.stack.enter_context(patch.object(OllamaProvider, 'capabilities', dataclasses.replace(
            OllamaProvider.capabilities, context_size=False, running_models=False)))
        settings = self.runtime.engine
        _window, tab = self.window()
        tab.editor.show_page('context')
        self.type(tab, 'word ' * 1000)
        assumed = 'Assumed context: {0}. The host does not say; give this model its Context Size in Manage Models.'
        self.meter(tab, assumed.format(128000), never=('server default', 'of this context'))
        # Changed anywhere, it is read again by this tab, and the estimate made again.
        settings.set_setting({'key': 'agent.assumed_context', 'value': 1500})
        self.meter(tab, assumed.format(1500), 'reach 80% of this context.')
        # As the turn was sent: the reply's end says the same.
        self.send(tab, 'word ' * 1000)
        self.settled(tab)
        self.reply(tab, 'An answer')
        self.assertEqual(tab._estimate_source, 0)  # no estimate of the emptied composer is to come over it
        self.meter(tab, 'prompt: 1250', assumed.format(1500), 'reach 80% of this context.')
        # The host says: its figure, and the warning by it, in the draft and at the reply's end alike.
        details = {'capabilities': ['completion'], 'context_length': 2000}
        self.stack.enter_context(provider_patch('show_model', return_value=details))
        self.context.services.catalog.invalidate()
        tab.chat_input.set_model_details(details)
        tab.editor.show_page('context')  # folded away as the message was sent
        self.type(tab, 'word ' * 1000)
        self.meter(tab, 'Context the host reports: 2000', 'reach 80% of this context.', never=('Assumed',))
        self.send(tab, 'word ' * 1000)
        self.settled(tab)
        self.reply(tab, 'An answer')
        self.meter(tab, 'prompt: 1250', 'Context the host reports: 2000', 'reach 80% of this context.')
        self.assertNotIn('num_ctx', self.chat.call_args.kwargs['options'])
        # Another share to warn from (WP-326) is followed as the size assumed is, and said in the draft.
        settings.set_setting({'key': 'agent.near_full_share', 'value': 60})
        tab.editor.show_page('context')  # folded away as the message was sent
        self.type(tab, 'word ' * 1000)
        self.meter(tab, 'reach 60% of this context.')
        # Nothing is assumed while the host is still asked.
        tab.chat_input.set_model_details(None, loading=True)
        self.meter(tab, 'server default', never=('Assumed', 'the host reports'))

    REFUSED = "This model's maximum context length is 8192 tokens. However, you requested 9000 tokens"

    def refused_turn(self):
        """A turn sent to a server that says nothing of its models' context, which refused it as too long: the window,
        the tab and the failed reply's row, its notice drawn."""
        self.stack.enter_context(patch.object(OllamaProvider, 'capabilities', dataclasses.replace(
            OllamaProvider.capabilities, context_size=False, running_models=False)))

        def refusing(**kwargs):
            raise ProviderError(self.REFUSED, 400, 'status')
            yield
        window, tab = self.window()
        self.chat.side_effect = refusing
        self.send(tab, 'Hi')
        self.reach(tab, rec.FAILED)
        self.settled(tab)
        return window, tab, self.refused_row(tab)

    def refused_row(self, tab):
        def drawn():
            rows = [tab.timeline.row_widget(row_id) for row_id in self.shown(tab, tl.ASSISTANT)]
            return bool(rows) and rows[-1] is not None and rows[-1].refused is not None \
                and rows[-1].refused.get_visible()
        pump_until(drawn, timeout=WAIT)
        return tab.timeline.row_widget(self.shown(tab, tl.ASSISTANT)[-1])

    def test_a_turn_refused_as_too_long_leads_to_the_model_s_size_and_run_again_goes_by_it(self):
        window, tab, row = self.refused_turn()
        host = self.storage.get_all_hosts()[0]
        engine = self.runtime.engine
        lines = ['The server refused this request as too long for the model’s context.',
                 'Tureen went by a context of 128000 tokens, which is assumed: the host does not say.']
        # The host's words once, in the reply's own failure; under it what happened, the size gone by and the button.
        self.assertEqual([words for words in texts(row) if self.REFUSED in words], [_('Failed') + ': ' + self.REFUSED])
        said = [label.get_text() for label in find(row.refused, Gtk.Label)]
        self.assertEqual(said[:2], lines)
        self.assertNotIn(self.REFUSED, said)
        self.click(row.refused.get_first_child().button)
        pump_until(lambda: isinstance(window.get_visible_dialog(), ModelDetailsView), timeout=WAIT)
        view = window.get_visible_dialog()
        pump_until(lambda: view.context_size.row.get_mapped() and view.context_size.row.get_text() == '8192',
                   timeout=WAIT)
        stored = {'hostId': host['id'], 'model': 'test'}
        self.assertIsNone(engine.get_model_settings(stored)['contextSize'])
        view.context_size.row.emit('apply')
        pump_until(lambda: engine.get_model_settings(stored)['contextSize'] == 8192, timeout=WAIT)
        manager, = window.model_managers
        view.close()
        manager.close()
        pump_until(lambda: window.get_visible_dialog() is None and self.context.services.idle, timeout=WAIT)
        self.assertEqual(self.chat.call_count, 1)  # nothing is sent again by itself
        # Opened again, the notice is there from the log.
        session = tab.session_id
        self.close_tab(tab)
        tab = self.reopen(window, session)
        row = self.refused_row(tab)
        self.assertEqual([label.get_text() for label in find(row.refused, Gtk.Label)][:2], lines)
        self.chat.side_effect = answer('Hello.')
        self.click(row.bubble.run_again_button)
        self.settled(tab)
        self.reply(tab, 'Hello.')
        self.assertEqual(self.chat.call_count, 2)
        end = next(node['fields']['metadata'][ev.TUREEN] for node in self._items(self.stored(session)[-1])
                   if node['kind'] == rd.MESSAGE and node['fields']['role'] == 'assistant')
        self.assertEqual((end['contextEstimate']['explicit_context'], end['contextEstimate']['context_source']),
                         (8192, 'person'))
        answered = tab.timeline.row_widget(self.shown(tab, tl.ASSISTANT)[-1])
        self.assertFalse(answered.refused is not None and answered.refused.get_visible())

    def test_the_notice_s_button_with_the_server_off_says_the_model_could_not_be_read(self):
        window, _tab, row = self.refused_turn()

        def off(*args, **kwargs):
            raise ProviderError('Connection refused', None, 'connection')
        self.context.services.catalog.invalidate()
        self.stack.enter_context(provider_patch('list_models', side_effect=off))
        self.stack.enter_context(provider_patch('show_model', side_effect=off))
        self.click(row.refused.get_first_child().button)

        # Both what the manager says of a host that does not answer, as it does without the notice: that its models could
        # not be listed, and that this model's details could not be read. The details are closed, nothing is typed.
        headings = set()

        def told():
            dialog = window.get_visible_dialog()
            if isinstance(dialog, Adw.AlertDialog):
                headings.add(dialog.get_heading())
                dialog.force_close()
            return headings == {_('Connection Error'), _('Failed to fetch details')}
        pump_until(told, timeout=WAIT)
        manager, = window.model_managers
        pump_until(lambda: window.get_visible_dialog() is manager, timeout=WAIT)
        self.assertIsNone(self.runtime.engine.get_model_settings(
            {'hostId': self.storage.get_all_hosts()[0]['id'], 'model': 'test'})['contextSize'])
        pump_until(lambda: self.context.services.idle, timeout=WAIT)
        manager.force_close()

    def test_token_probabilities_are_drawn_live_and_on_reopen(self):
        window, tab = self.window()
        tab.options_panel.logprobs_check.set_active(True)
        entered, release = threading.Event(), threading.Event()

        def chat(**kwargs):
            yield piece('Hi', logprobs=[{'token': 'Hi', 'logprob': -0.1, 'top_logprobs': []}])
            entered.set()
            release.wait(WAIT)
            yield piece(' there', logprobs=[{'token': ' there', 'logprob': -0.2, 'top_logprobs': []}])
            yield done(eval_count=2)
        self.chat.side_effect = chat
        self.send(tab, 'Probabilities')
        self.assertTrue(entered.wait(WAIT))
        # The tab joins its run after the first piece passed: that text is replayed whole, its probabilities
        # come with the reply's end.
        pump_until(lambda: self.bubbles(tab) and self.bubbles(tab)[-1].full_text == 'Hi', timeout=WAIT)
        release.set()
        self.settled(tab)
        self.reply(tab, 'Hi there')
        live = self.drawn(tab, tl.ASSISTANT)[-1]
        self.assertEqual(live._probabilities, 2)
        drawn = live.bubble.active_logprobs_label.get_buffer()
        self.assertEqual(drawn.get_text(drawn.get_start_iter(), drawn.get_end_iter(), False).count('Token:'), 2)
        self.assertLess(drawn.get_text(drawn.get_start_iter(), drawn.get_end_iter(), False).index("'Hi'"),
                        drawn.get_text(drawn.get_start_iter(), drawn.get_end_iter(), False).index("' there'"))
        session = tab.session_id
        self.close_tab(tab)
        again = self.reopen(window, session)
        self.reply(again, 'Hi there')
        self.assertEqual(self.drawn(again, tl.ASSISTANT)[-1]._probabilities, 2)

    # Knowledge.

    def test_the_search_is_shown_while_it_runs_and_its_sources_after(self):
        window, tab = self.window()
        self.knowledge(tab)
        entered, release = threading.Event(), threading.Event()

        def retrieve(options, query, cancel):
            entered.set()
            release.wait(WAIT)
            return copy.deepcopy(FOUND)
        with patch.object(self.context.knowledge, 'retrieve', side_effect=retrieve), \
                patch.object(self.context.knowledge, 'hit_images', return_value=[]):
            self.send(tab, 'Weather today?')
            self.assertTrue(entered.wait(WAIT))
            pump_until(lambda: tab._searching, timeout=WAIT)
            self.assertEqual(tab.editor.retrieving_label.get_text(), 'Retrieving sources…')
            pump_until(tab.editor.retrieving_label.get_mapped, timeout=WAIT)
            self.assertTrue(tab.editor.folded)
            self.assertFalse(tab.knowledge_control.get_sensitive())
            self.assertFalse(tab.chat_input.entry.get_sensitive())
            self.assertEqual(tab.chat_input.send_button.get_icon_name(), 'media-playback-stop-symbolic')
            release.set()
            self.settled(tab)
        bubble = self.reply(tab, 'An answer')
        sources, = find(bubble, SourcesView)
        self.assertEqual(sources.get_label(), 'Sources used (1)')
        self.assertFalse(tab.editor.retrieving_label.get_visible())
        self.assertTrue(tab.knowledge_control.get_sensitive())
        self.assertNotEqual(tab.knowledge_control.notice.get_text(), 'Retrieving sources…')
        self.assertIn('A shared passage.', self.given()[-1]['content'])
        self.assertEqual(self.shown(tab, tl.TOOL), [])
        # Opened again, the turn shows its sources.
        session = tab.session_id
        self.close_tab(tab)
        again = self.reopen(window, session)
        sources, = find(self.reply(again, 'An answer'), SourcesView)
        self.assertEqual(sources.get_label(), 'Sources used (1)')

    def search_failed(self, tab, prompt):
        self.knowledge(tab)
        self.send(tab, prompt)
        self.reach(tab, rec.INPUT_REQUIRED)
        pump_until(lambda: self.shown(tab, tl.INTERRUPT), timeout=WAIT)  # the view reads it after the store has it
        card, = self.drawn(tab, tl.INTERRUPT)  # an answered question is drawn no longer, as the dialog closed
        self.assertIsInstance(card, SearchQuestionRow)
        pump_until(lambda: [b.get_label() for b in card.buttons] ==
                   ['Adjust Sources', 'Retry', 'Send Without Knowledge', 'Keep Draft'], timeout=WAIT)
        self.assertEqual(card.title.get_text(), 'Could Not Retrieve Sources')
        self.assertEqual(card.message.get_text(), 'index is missing')
        return card

    def choose(self, card, label):
        self.click(next(button for button in card.buttons if button.get_label() == label))

    def test_a_failed_search_asks_and_each_of_its_four_choices_does_what_the_dialog_did(self):
        _window, tab = self.window()
        found = []

        def retrieve(options, query, cancel):
            result = found.pop(0)
            if isinstance(result, Exception):
                raise result
            return result
        with patch.object(self.context.knowledge, 'retrieve', side_effect=retrieve), \
                patch.object(self.context.knowledge, 'hit_images', return_value=[]):
            # Retry: searched again, and sent with its sources.
            found[:] = [ValueError('index is missing'), copy.deepcopy(FOUND)]
            self.choose(self.search_failed(tab, 'Weather today?'), 'Retry')
            self.settled(tab)
            bubble = self.reply(tab, 'An answer')
            self.assertEqual(len(find(bubble, SourcesView)), 1)
            self.assertEqual(self.task(tab)['status']['state'], rec.COMPLETED)
            # Send Without Knowledge: sent as written.
            found[:] = [ValueError('index is missing')]
            self.choose(self.search_failed(tab, 'And now'), 'Send Without Knowledge')
            self.settled(tab)
            self.assertEqual(self.given()[-1], {'role': 'user', 'content': 'And now'})
            # Keep Draft: the turn comes back, and is drawn nowhere.
            found[:] = [ValueError('index is missing')]
            self.choose(self.search_failed(tab, 'Keep this'), 'Keep Draft')
            pump_until(lambda: tab.chat_input.entry.read_draft() == 'Keep this', timeout=WAIT)
            self.settled(tab)
            self.assertEqual(self.task(tab)['status']['state'], rec.CANCELED)
            self.assertEqual([row.label.get_text() for row in self.drawn(tab, tl.USER)], ['Weather today?', 'And now'])
            self.assertEqual(self.shown(tab, tl.INTERRUPT), [])
            self.assertEqual(tab.notice.get_text(), '')
            # Adjust Sources: kept as Keep Draft, and the sources are opened.
            found[:] = [ValueError('index is missing')]
            tab.chat_input.entry.restore_draft('')
            self.choose(self.search_failed(tab, 'Adjust'), 'Adjust Sources')
            pump_until(lambda: tab.knowledge_control.dialog is not None, timeout=WAIT)
            pump_until(lambda: tab.chat_input.entry.read_draft() == 'Adjust', timeout=WAIT)
            self.settled(tab)
            tab.knowledge_control.close_dialog()
        self.assertEqual(self.task(tab)['status']['state'], rec.CANCELED)
        self.assertEqual(self.chat.call_count, 2)
        self.chat.side_effect = answer('Last')
        tab.knowledge_control.load({})
        self.send(tab, 'Last one')
        self.settled(tab)
        self.assertNotIn('Keep this', json.dumps(self.given()))
        self.assertNotIn('Adjust', json.dumps(self.given()))

    def test_one_answer_at_a_time_from_the_card(self):
        _window, tab = self.window()
        with patch.object(self.context.knowledge, 'retrieve', side_effect=[ValueError('index is missing'),
                                                                          copy.deepcopy(FOUND)]), \
                patch.object(self.context.knowledge, 'hit_images', return_value=[]):
            card = self.search_failed(tab, 'Twice')
            retry = next(button for button in card.buttons if button.get_label() == 'Retry')
            self.click(retry)
            retry.emit('clicked')  # the second click finds an answer in flight
            self.settled(tab)
        self.assertEqual(self.task(tab)['status']['state'], rec.COMPLETED)
        self.assertEqual(self.chat.call_count, 1)

    def test_a_stop_during_the_search_gives_the_turn_back(self):
        _window, tab = self.window()
        self.knowledge(tab)
        entered = threading.Event()

        def retrieve(options, query, cancel):
            entered.set()
            until(cancel.is_cancelled, message='The search was never stopped')
            raise RequestCancelled()
        with patch.object(self.context.knowledge, 'retrieve', side_effect=retrieve):
            self.send(tab, 'Searched and stopped')
            self.assertTrue(entered.wait(WAIT))
            pump_until(lambda: tab._searching, timeout=WAIT)
            self.click(tab.chat_input.send_button)
            pump_until(lambda: tab.chat_input.entry.read_draft() == 'Searched and stopped', timeout=WAIT)
            self.settled(tab)
        self.assertEqual(self.shown(tab), [])
        self.assertTrue(tab.empty.get_visible())
        self.assertEqual(self.chat.call_count, 0)
        self.assertEqual(tab.notice.get_text(), '')

    def test_a_turn_closed_during_its_search_comes_back_once_when_the_chat_is_opened_again(self):
        # Closed while its sources were searched: the turn is stopped before its host is asked, and its prompt
        # and image come back to the composer when the chat is opened again, as the draft they were did before.
        window, tab = self.window()
        self.send(tab, 'Seed')
        self.settled(tab)
        self.knowledge(tab)
        tab.chat_input.restore_images([GIF])
        entered, searching = self.blocked_search()
        with searching:
            self.send(tab, 'Closed while searched')
            self.assertTrue(entered.wait(WAIT))
            pump_until(lambda: tab._searching, timeout=WAIT)
            session = tab.session_id
            self.close_tab(tab)
            until(lambda: self.runtime.engine.idle, timeout=WAIT)
        self.assertEqual(self.chat.call_count, 1)  # the host was never asked the closed turn
        again = self.reopen(window, session)
        self.given_back(again, 'Closed while searched', [GIF])
        self.settled(again)
        self.assertEqual(again.notice.get_text(), '')
        self.assertEqual([row.label.get_text() for row in self.drawn(again, tl.USER)], ['Seed'])
        # Given back once: what is written after it is kept, and it is not given again.
        self.type(again, 'Rewritten')
        self.close_tab(again)
        third = self.reopen(window, session)
        pump_until(lambda: third._draft_read, timeout=WAIT)
        self.settled(third)
        self.assertEqual((third.chat_input.entry.read_draft(), third.chat_input.get_images()), ('Rewritten', [GIF]))
        # Discarded, nor then.
        self.click(third.discard_button)
        self.settled(third)
        self.close_tab(third)
        fourth = self.reopen(window, session)
        pump_until(lambda: fourth._draft_read, timeout=WAIT)
        self.settled(fourth)
        self.assertEqual((fourth.chat_input.entry.read_draft(), fourth.chat_input.get_images()), ('', []))

    def test_a_new_chat_quit_during_its_search_gives_its_turn_back_after_a_restart(self):
        window, tab = self.window()
        self.knowledge(tab)
        tab.chat_input.restore_images([GIF])
        entered, searching = self.blocked_search()
        with searching:
            self.send(tab, 'Quit while searched')
            self.assertTrue(entered.wait(WAIT))
            pump_until(lambda: tab._searching, timeout=WAIT)
            session = tab.session_id
            window.request_shutdown()
            pump_until(lambda: window._allow_close, timeout=WAIT)
        self.tabs.remove(tab)  # closed with its window
        self.runtime.stop()
        self.runtime = Runtime(self.temp.name).start()
        self.context, self.storage = self.runtime.context, self.runtime.context.storage
        self.assertEqual(self.chat.call_count, 0)
        window, _new = self.window()
        again = self.reopen(window, session)
        self.given_back(again, 'Quit while searched', [GIF])
        self.settled(again)
        self.assertEqual(self.shown(again), [])
        self.close_tab(again)
        third = self.reopen(window, session)
        pump_until(lambda: third._draft_read, timeout=WAIT)
        self.settled(third)
        self.assertEqual(third.chat_input.entry.read_draft(), 'Quit while searched')  # once, not twice

    def test_a_turn_searched_when_the_application_died_comes_back_when_the_chat_is_opened(self):
        from test_chat_run import crashed
        folder = tempfile.TemporaryDirectory(prefix='tureen-chat-')
        self.addCleanup(folder.cleanup)
        task_id = crashed(folder.name, CRASH_SEARCH, json.dumps(KNOWLEDGE), GIF)
        self.assertIsNotNone(task_id)
        runtime = Runtime(folder.name).start()
        self.addCleanup(runtime.stop)
        self.assertEqual(runtime.engine.get_task({'id': task_id})['status']['state'], rec.FAILED)
        session = runtime.engine.get_task({'id': task_id})['contextId']
        window, _tab = self.window()
        tab = ChatTab(runtime.context, runtime.engine, saved=store_reads.conversation_page(runtime.context.storage, session))
        window.tab_view.append(tab)
        self.addCleanup(tab.draft.close, discard=True)
        self.given_back(tab, 'Searched as it died', [GIF])
        self.assertEqual(self.shown(tab), [])
        self.assertEqual(tab.notice.get_text(), '')
        closed = []
        tab.close_session(lambda: closed.append(True))
        pump_until(lambda: bool(closed), timeout=WAIT)

    # The tool playground.

    def result(self, tab, index, text):
        """Type a result for a call, in its editor, and save it."""
        pump_until(lambda: self.shown(tab, tl.ASSISTANT), timeout=WAIT)  # the task may wait before the view has read it
        reply = self.drawn(tab, tl.ASSISTANT)[-1]
        pump_until(lambda: reply.round_view is not None and reply.round_view.buttons[index].get_sensitive(),
                   timeout=WAIT)
        self.click(reply.round_view.buttons[index])
        editor = reply.round_view.dialog
        editor.editor.get_buffer().set_text(text)
        self.click(editor.apply_button)
        pump_until(lambda: reply.round_view.dialog is None, timeout=WAIT)

    def round_view(self, tab):
        """The playground of the last reply that made calls."""
        def found():
            return next((reply.round_view for reply in reversed(self.drawn(tab, tl.ASSISTANT))
                         if reply.round_view is not None), None)
        pump_until(lambda: found() is not None, timeout=WAIT)
        return found()

    def test_a_round_saved_one_result_at_a_time_survives_a_restart_and_is_continued(self):
        window, tab = self.window()
        self.tools(tab)
        self.chat.side_effect = calls(call('Leeds'), call('York'))
        self.send(tab, 'Weather?')
        self.reach(tab, rec.INPUT_REQUIRED)
        self.settled(tab)
        view = self.round_view(tab)
        pump_until(lambda: view.status.get_text() == 'Awaiting manual tool results', timeout=WAIT)
        self.assertEqual([texts(frame)[0] for frame in find(view, Gtk.Frame)],
                         ['Tool 1: get_weather', 'Tool 2: get_weather'])
        # A new turn waits for the round: the entry and the button are off, as before.
        self.assertFalse(tab.chat_input.entry.get_sensitive())
        self.assertFalse(tab.chat_input.send_button.get_sensitive())
        self.assertEqual(tab.chat_input.send_button.get_icon_name(), SEND_ICON)
        self.result(tab, 0, 'Rain')
        self.assertFalse(view.continue_button.get_sensitive())
        pump_until(lambda: store_reads.settled(self.storage))
        self.assertEqual(store_reads.get_draft(self.storage, tab.session_id)['settings']['tool_results']['results'],
                         {tab._round_of(tab.timeline.session.runs[tab.task_id],
                                        self._uid(tab))['ids'][0]: 'Rain'})
        session, task_id = tab.session_id, tab.task_id
        # The application quits and starts again.
        window.request_shutdown()
        pump_until(lambda: window._allow_close, timeout=WAIT)
        self.tabs.remove(tab)  # closed with its window
        self.runtime.stop()
        self.runtime = Runtime(self.temp.name).start()
        self.context, self.storage = self.runtime.context, self.runtime.context.storage
        self.assertEqual(self.runtime.engine.get_task({'id': task_id})['status']['state'], rec.INPUT_REQUIRED)
        window, _new = self.window()
        again = self.reopen(window, session)
        view = self.round_view(again)
        pump_until(lambda: view.displays[0].get_text() == 'Saved mock result: Rain' and again.waiting, timeout=WAIT)
        self.assertEqual(view.displays[1].get_text(), '')
        self.result(again, 1, 'Sun')
        self.chat.side_effect = answer('Rain in Leeds, sun in York')
        self.click(self.round_view(again).continue_button)
        self.settled(again)
        self.reply(again, 'Rain in Leeds, sun in York')
        self.assertEqual([(m['role'], m['content']) for m in self.given()[-2:]], [('tool', 'Rain'), ('tool', 'Sun')])
        pump_until(lambda: self.round_view(again).status.get_text() == 'Tool results submitted', timeout=WAIT)
        self.assertNotIn('tool_results', (store_reads.get_draft(self.storage, session) or {'settings': {}})['settings'])
        self.assertEqual(self.runtime.engine.get_task({'id': task_id})['status']['state'], rec.COMPLETED)
        self.assertTrue(again.chat_input.entry.get_sensitive())

    def _uid(self, tab):
        return self.shown(tab, tl.ASSISTANT)[-1].rpartition('message:')[2]

    def test_an_empty_result_is_saved_and_sent_and_a_failed_send_leaves_the_round_to_continue(self):
        _window, tab = self.window()
        self.tools(tab)
        self.chat.side_effect = calls(call('Leeds'))
        self.send(tab, 'Weather?')
        self.reach(tab, rec.INPUT_REQUIRED)
        self.settled(tab)
        self.result(tab, 0, '')
        view = self.round_view(tab)
        pump_until(lambda: view.displays[0].get_text() == 'Saved mock result: (empty)', timeout=WAIT)
        pump_until(lambda: store_reads.settled(self.storage))
        self.assertEqual(list(store_reads.get_draft(self.storage, tab.session_id)['settings']['tool_results']['results'].values()),
                         [''])
        # The results cannot be stored: nothing is sent, the round still waits, and Continue is there again.
        with patch.object(self.runtime.engine, 'send', side_effect=OSError('disk full')):
            self.click(view.continue_button)
            pump_until(lambda: tab.notice.get_text() == 'disk full', timeout=WAIT)
        self.settled(tab)
        self.assertEqual(self.task(tab)['status']['state'], rec.INPUT_REQUIRED)
        self.assertEqual(self.chat.call_count, 1)
        self.chat.side_effect = answer('Dry, then.')
        self.click(view.continue_button)
        self.settled(tab)
        self.reply(tab, 'Dry, then.')
        self.assertEqual([(m['role'], m['content']) for m in self.given() if m['role'] == 'tool'], [('tool', '')])
        self.assertEqual(self.chat.call_count, 2)  # sent once

    def test_a_round_cancelled_with_one_of_two_saved_sends_what_was_saved(self):
        _window, tab = self.window()
        self.tools(tab)
        self.chat.side_effect = calls(call('Leeds'), call('York'))
        self.send(tab, 'Weather?')
        self.reach(tab, rec.INPUT_REQUIRED)
        self.result(tab, 0, 'Rain')
        self.click(self.round_view(tab).cancel_button)
        self.reach(tab, rec.CANCELED)
        self.settled(tab)
        view = self.round_view(tab)
        pump_until(lambda: view.status.get_text() == 'Tool round cancelled', timeout=WAIT)
        self.assertEqual(self.chat.call_count, 1)  # the model is asked nothing
        # The next turn is sent after the round as it was left: the saved result, and today's words for the other.
        self.chat.side_effect = answer('Fine')
        self.send(tab, 'Next')
        self.settled(tab)
        self.assertEqual([(m['role'], m['content']) for m in self.given() if m['role'] == 'tool'],
                         [('tool', 'Rain'), ('tool', CANCELLED)])

    def test_an_invalid_round_is_shown_as_today_and_cannot_be_continued(self):
        _window, tab = self.window()
        self.tools(tab)
        self.chat.side_effect = calls({'function': {'name': 'unknown', 'arguments': 'not json'}})
        self.send(tab, 'Broken call')
        self.settled(tab)
        view = self.round_view(tab)
        pump_until(lambda: view.status.get_text() == 'Malformed tool calls cannot be continued', timeout=WAIT)
        self.assertFalse(view.actions.get_visible())
        self.assertEqual(self.task(tab)['status']['state'], rec.COMPLETED)
        self.assertTrue(tab.chat_input.entry.get_sensitive())

    def test_a_round_is_continued_by_its_run_s_model_whatever_the_panel_holds(self):
        # A run keeps its settings: Continue sends the results to the model the round's run was sent to, and
        # says so; the panel's choice is the next turn's.
        _window, tab = self.window()
        self.tools(tab)
        self.chat.side_effect = calls(call('Leeds'))
        self.send(tab, 'Weather?')
        self.reach(tab, rec.INPUT_REQUIRED)
        self.settled(tab)
        self.result(tab, 0, 'Rain')
        view = self.round_view(tab)
        pump_until(lambda: view.continue_button.get_sensitive(), timeout=WAIT)
        self.assertTrue(view.answerer.get_visible())
        self.assertEqual(view.answerer.get_text(), 'Continue sends the results to test.')
        tab.chat_input.set_models([])  # no model in the panel: Continue is not its to give
        pump_until(lambda: not tab.chat_input.get_selected_model(), timeout=WAIT)
        tab.timeline.relabel()
        self.assertTrue(view.continue_button.get_sensitive())
        self.chat.side_effect = answer('Rain, then.')
        self.click(view.continue_button)
        self.settled(tab)
        self.reply(tab, 'Rain, then.')
        self.assertEqual(self.chat.call_args.kwargs['model'], 'test')
        self.assertFalse(view.answerer.get_visible())

    def test_while_a_round_waits_send_is_off_and_its_results_go_when_it_ends(self):
        window, tab = self.window()
        self.tools(tab)
        self.chat.side_effect = calls(call('Leeds'), call('York'))
        self.send(tab, 'Weather?')
        self.reach(tab, rec.INPUT_REQUIRED)
        self.settled(tab)
        view = self.round_view(tab)
        pump_until(lambda: view.cancel_button.get_sensitive(), timeout=WAIT)
        # No Stop while it waits, as before: the button and the entry are off, and Enter sends nothing.
        self.assertFalse(tab.chat_input.send_button.get_sensitive())
        self.assertEqual(tab.chat_input.send_button.get_icon_name(), SEND_ICON)
        self.assertFalse(tab.chat_input.entry.get_sensitive())
        self.enter(tab)
        self.assertEqual(len(self.tasks(tab)), 1)
        # A result typed is kept with the run and the call it answers; cancelled, the round takes it, and the
        # draft forgets it.
        self.result(tab, 0, 'Rain')
        pump_until(lambda: store_reads.settled(self.storage))
        kept = store_reads.get_draft(self.storage, tab.session_id)['settings']['tool_results']
        self.assertEqual(kept['task'], tab.task_id)
        self.click(view.cancel_button)
        self.reach(tab, rec.CANCELED)
        self.settled(tab)
        pump_until(lambda: view.status.get_text() == 'Tool round cancelled', timeout=WAIT)
        self.assertEqual(tab.tool_results, {})
        self.assertNotIn('tool_results', (store_reads.get_draft(self.storage, tab.session_id) or {'settings': {}})['settings'])
        self.assertTrue(tab.chat_input.entry.get_sensitive())
        # A round that ended while its tab was closed: the results typed for it are dropped on reopen, never
        # given to another round.
        self.chat.side_effect = calls(call('Hull'))
        self.send(tab, 'And Hull?')
        self.reach(tab, rec.INPUT_REQUIRED)
        self.result(tab, 0, 'Fog')
        session, task_id = tab.session_id, tab.task_id
        self.close_tab(tab)
        self.runtime.engine.cancel_task({'id': task_id})
        until(lambda: self.runtime.engine.get_task({'id': task_id})['status']['state'] == rec.CANCELED, timeout=WAIT)
        again = self.reopen(window, session)
        self.settled(again)
        pump_until(lambda: again._draft_read and again.tool_results == {}, timeout=WAIT)
        self.assertNotIn('tool_results', (store_reads.get_draft(self.storage, session) or {'settings': {}})['settings'])

    def test_a_stale_answer_is_refused_and_the_round_left_to_answer(self):
        _window, tab = self.window()
        self.tools(tab)
        self.chat.side_effect = calls(call('Leeds'))
        self.send(tab, 'Weather?')
        self.reach(tab, rec.INPUT_REQUIRED)
        self.settled(tab)
        self.result(tab, 0, 'Rain')
        view = self.round_view(tab)
        pump_until(lambda: view.continue_button.get_sensitive(), timeout=WAIT)
        # The run moves on since the view drew it (another client answered a step of it, say).
        tab.answers.generations[tab.task_id] -= 1
        self.click(view.continue_button)
        pump_until(lambda: tab.notice.get_text() == 'This tool round has already been submitted.', timeout=WAIT)
        self.settled(tab)
        self.assertEqual(self.task(tab)['status']['state'], rec.INPUT_REQUIRED)
        self.assertEqual(self.chat.call_count, 1)
        # Read again as the run is: the round can be continued.
        self.chat.side_effect = answer('Rain, then.')
        pump_until(lambda: view.continue_button.get_sensitive(), timeout=WAIT)
        self.click(view.continue_button)
        self.settled(tab)
        self.reply(tab, 'Rain, then.')

    # Opening a session.

    def seed(self, count, session=None):
        """`count` turns stored through the engine, as another tab would have sent them; the session."""
        engine = self.runtime.engine
        host = self.storage.get_all_hosts()[0]
        from src.records import ModelTarget, RequestSettings
        settings = RequestSettings(ModelTarget(host['id'], host['hostname'], 'test'))
        for index in range(count):
            self.chat.side_effect = answer(f'Answer {index}')
            task = engine.send(chat_run.send_params(settings, f'Prompt {index}', (), session))
            until(lambda: engine.get_task({'id': task['id']})['status']['state'] in rec.TERMINAL, timeout=WAIT)
            session = task['contextId']
        return session

    def test_a_long_chat_opens_at_its_end_and_pages_earlier_turns_in_keeping_the_place(self):
        window, _tab = self.window()
        session = self.seed(60)
        # Opened at a search hit in the first turns: shown once its page is in.
        hit = self.stored(session)[2]
        uid = next(item['id'] for item in self._items(hit) if item['kind'] == 'message'
                   and item['fields'].get('role') == 'user').rpartition('message:')[2]
        tab = window.open_chat_tab(store_reads.conversation_page(self.storage, session, uid))
        self.tabs.append(tab)
        tab.show_message(uid)
        pump_until(lambda: not tab.loading, timeout=WAIT)
        # Every page came in; the newest turn was the first drawn.
        self.assertTrue(tab.timeline.complete)
        self.assertEqual(len(self.shown(tab, tl.USER)), 60)
        self.assertEqual(tab.timeline.stats['pieces'][0]['runs'], 30)
        row = self.shown(tab, tl.USER)[2]
        pump_until(lambda: tab.timeline.row_widget(row) is not None and tab.timeline.row_widget(row).get_mapped(),
                   timeout=WAIT)
        self.assertEqual(tab.timeline.row_widget(row).label.get_text(), 'Prompt 2')
        self.assertFalse(tab.timeline.following)

        def focused():
            widget, focus = tab.timeline.row_widget(row), window.get_focus()
            return widget is not None and focus is not None and (focus is widget or widget.is_ancestor(focus)
                                                                 or focus.is_ancestor(widget))
        pump_until(focused, timeout=WAIT)  # the hit takes the focus, as it did
        # Opened again with no hit: at the end, kept there while the earlier pages come in.
        self.close_tab(tab)
        again = self.reopen(window, session)
        last = self.shown(again, tl.ASSISTANT)[-1]
        pump_until(lambda: again.timeline.row_widget(last) is not None and again.timeline.row_widget(last).get_mapped(),
                   timeout=WAIT)
        self.assertTrue(again.timeline.following)

    def test_a_reply_s_expanders_stay_as_they_were_left_and_lend_nothing_to_another(self):
        window, _tab = self.window()
        tab = self.reopen(window, self.seed(40))
        self.settled(tab)
        replies = self.shown(tab, tl.ASSISTANT)
        last = replies[-1]
        pump_until(lambda: tab.timeline.row_widget(last) is not None
                   and tab.timeline.row_widget(last).get_mapped(), timeout=WAIT)
        widget = tab.timeline.row_widget(last)
        stats, = [expander for expander in find(widget.bubble, Gtk.Expander)
                  if expander.get_label() == 'Response Statistics']
        widget.bubble.api_expander.set_expanded(True)  # opened, as a click opens it
        stats.set_expanded(True)

        def opened(row_id):
            bubble = tab.timeline.row_widget(row_id).bubble
            return (bubble.api_expander.get_expanded(),
                    [e.get_expanded() for e in find(bubble, Gtk.Expander) if e.get_label() == 'Response Statistics'])
        # Scrolled away to the first turns: the widgets there, some of them the ones the last turns had, show
        # their own rows' expanders, closed.
        tab.timeline.show_row(replies[0])
        pump_until(lambda: tab.timeline.row_widget(replies[0]) is not None
                   and tab.timeline.row_widget(replies[0]).get_mapped(), timeout=WAIT)
        shown = [row_id for row_id in replies if tab.timeline.row_widget(row_id) is not None
                 and tab.timeline.row_widget(row_id).get_mapped()]
        self.assertNotIn(last, shown)
        for row_id in shown:
            self.assertEqual(opened(row_id), (False, [False]), row_id)
        # And back: the last reply's are open as they were left.
        tab.timeline.go_to_end()
        pump_until(lambda: tab.timeline.row_widget(last) is not None
                   and tab.timeline.row_widget(last).get_mapped(), timeout=WAIT)
        self.assertEqual(opened(last), (True, [True]))
        self.assertEqual(opened(replies[-2]), (False, [False]))

    def test_three_hundred_turns_open_without_drawing_everything(self):
        window, _tab = self.window()
        session = self.seed(300)
        started = time.perf_counter()
        tab = self.reopen(window, session)
        pump_until(lambda: 'first_rows' in tab.timeline.stats, timeout=WAIT)
        first_paint = tab.timeline.stats['first_rows'] - tab.timeline.stats['opened']
        built = sum(tab.timeline.stats['built'].values())
        shown = len(self.shown(tab))
        print(f'\n300 turns: open to first rows {first_paint * 1000:.0f} ms, tab made to loaded '
              f'{(time.perf_counter() - started) * 1000:.0f} ms, rows in the model {shown}, row widgets built {built}')
        self.assertEqual(shown, 600)  # every turn is in the model, its rows drawn only near the view
        self.assertLess(built, shown / 2)

    # Session lifecycle.

    def test_reopening_restores_the_panel_and_rejoins_a_working_run_drawing_its_text_once(self):
        window, tab = self.window()
        tab.options_panel.system_prompt_entry.set_text('Be brief.')
        tab.options_panel.temperature_entry.set_text('0.5')
        self.send(tab, 'Seed')
        self.settled(tab)
        session = tab.session_id
        entered = threading.Event()
        release = threading.Event()

        def chat(**kwargs):
            yield piece('Before')
            entered.set()
            release.wait(WAIT)
            yield piece(' after')
            yield done(eval_count=2)
        self.chat.side_effect = chat
        self.send(tab, 'Working')
        self.assertTrue(entered.wait(WAIT))
        pump_until(lambda: self.bubbles(tab) and self.bubbles(tab)[-1].full_text == 'Before', timeout=WAIT)
        # A second tab on the same session (as the window would after a close): it rejoins the working run.
        from src.widgets.chat_view import ChatTab as Tab
        again = Tab(self.context, self.runtime.engine, saved=store_reads.conversation_page(self.storage, session))
        self.tabs.append(again)
        window.tab_view.set_selected_page(window.tab_view.append(again))
        pump_until(lambda: not again.loading and again.task_id == tab.task_id, timeout=WAIT)
        pump_until(lambda: self.bubbles(again) and self.bubbles(again)[-1].full_text == 'Before', timeout=WAIT)
        self.assertEqual(again.chat_input.send_button.get_icon_name(), 'media-playback-stop-symbolic')
        release.set()
        self.reply(again, 'Before after')
        self.reply(tab, 'Before after')
        self.settled(again)
        self.assertEqual(self.bubbles(again)[-1].full_text, 'Before after')  # drawn once
        # The panel is the last turn's.
        self.assertEqual(again.options_panel.system_prompt_entry.get_text(), 'Be brief.')
        self.assertEqual(again.options_panel.temperature_entry.get_text(), '0.5')
        self.assertEqual(again.title, 'Seed')

    def test_reopening_shows_the_panel_the_last_turn_was_sent_with_whole(self):
        # As a chat's stored options came back: the temperature, the schema as written, statistics off,
        # probabilities on, the output mode, keep-alive, and sources chosen though switched off.
        window, tab = self.window()
        panel = tab.options_panel
        panel.temperature_entry.set_text('0.2')
        panel.logprobs_check.set_active(True)
        panel.top_logprobs_entry.set_text('3')
        panel.stats_check.set_active(False)
        written = '{\n    "type": "object"\n}'
        panel.schema_text = written
        panel.output_dropdown.set_selected(panel.output_modes.index('schema'))
        panel.keep_alive_dropdown.set_selected(panel.keep_alive_values.index(300))
        chosen = dict(KNOWLEDGE, enabled=False)
        tab.knowledge_control.load(copy.deepcopy(chosen))
        self.chat.side_effect = lambda **kwargs: iter([piece('{}'), done(eval_count=1)])
        self.send(tab, 'Remember the panel')
        self.settled(tab)
        session = tab.session_id
        self.close_tab(tab)
        pump_until(lambda: store_reads.settled(self.storage))
        self.assertIsNone(store_reads.get_draft(self.storage, session))  # what comes back is the turn's, not a draft's
        again = self.reopen(window, session)
        self.settled(again)
        panel = again.options_panel
        pump_until(lambda: panel.temperature_entry.get_text() == '0.2', timeout=WAIT)
        self.assertEqual(panel.schema_text, written)
        self.assertFalse(panel.stats_check.get_active())
        self.assertTrue(panel.logprobs_check.get_active())
        self.assertEqual(panel.top_logprobs_entry.get_text(), '3')
        self.assertEqual(panel.output_modes[panel.output_dropdown.get_selected()], 'schema')
        self.assertEqual(panel.keep_alive_values[panel.keep_alive_dropdown.get_selected()], 300)
        self.assertEqual(again.knowledge_control.options, chosen)

    def replaced_twice(self, tab):
        """A turn asked in a tab, then asked again twice in its place (the first time failing), by requests that
        name its messages, as quick ask's Retry and Run Again do: (the session, its three runs, oldest first)."""
        self.chat.side_effect = answer('First answer')
        self.send(tab, 'Which way?')
        self.settled(tab)
        self.reply(tab, 'First answer')
        session = tab.session_id
        self.close_tab(tab)
        engine = self.runtime.engine
        first, = self.stored(session)
        settings = chat_run.settings_from_record(first['fields']['request'])

        def failing(**kwargs):
            raise ProviderError('The host did not answer.')
            yield  # a generator

        def again(tree, side_effect):
            self.chat.side_effect = side_effect
            task = engine.send(chat_run.send_params(settings, 'Which way?', (), session,
                                                    supersedes=chat_run.turn_of(tree)[2]))
            pump_until(lambda: engine.get_task({'id': task['id']})['status']['state'] in rec.TERMINAL, timeout=WAIT)
            return task['id']
        second = again(first, failing)
        self.assertEqual(engine.get_task({'id': second})['status']['state'], rec.FAILED)
        third = again(self.stored(session)[1], answer('Third answer'))
        pump_until(lambda: store_reads.settled(self.storage), timeout=WAIT)
        return session, [first['fields']['taskId'], second, third]

    def earlier_shown(self, tab, runs):
        """The tab draws the last of `runs` alone, its line says "2 earlier versions", and the line opens the two
        before it, newest first, each under when it was asked, with nothing that sends: the dialog, then closed."""
        first, second, third = runs
        pump_until(lambda: tab.timeline.complete and {row.task_id for row in tab.timeline.shown} == {third},
                   timeout=WAIT)
        self.assertEqual(len(self.shown(tab, tl.USER)), 1)
        self.assertEqual({row.task_id for row in tab.timeline.store}, set(runs))  # hidden, not taken away
        reply, = self.drawn(tab, tl.ASSISTANT)
        self.assertEqual(reply.bubble.full_text, 'Third answer')
        pump_until(lambda: getattr(reply, 'earlier_button', None) is not None
                   and reply.earlier_button.get_visible(), timeout=WAIT)
        self.assertEqual(reply.earlier_button.get_label(), '2 earlier versions')
        self.click(reply.earlier_button)
        pump_until(lambda: tab.earlier_dialog is not None and tab.earlier_dialog.dialog.get_mapped(), timeout=WAIT)
        dialog = tab.earlier_dialog
        self.assertEqual([task_id for task_id, _box in dialog.versions], [second, first])
        engine = self.runtime.engine
        times = {task_id: 'Asked at ' + run_words.when(engine.get_run({'taskId': task_id})['created_at'])
                 for task_id in (first, second)}
        pump_until(lambda: {task_id: label.get_text() for task_id, label in dialog.headings.items()} == times,
                   timeout=WAIT)
        (_s, failed), (_f, answered) = dialog.versions
        self.assertIn('Which way?', texts(failed))
        self.assertIn('Failed: The host did not answer.', texts(failed))
        self.assertIn('Which way?', texts(answered))
        self.assertEqual([bubble.full_text for bubble in find(answered, AiBubble)], ['First answer'])
        # Read only: Close, and each reply's Copy Answer, which copies to the clipboard; no entry, nothing that sends.
        content = dialog.dialog.get_child()
        self.assertEqual({button.get_label() for button in find(content, Gtk.Button)} - {None},
                         {'Close', 'Copy Answer'})
        self.assertEqual([entry for entry in find(content, Gtk.Editable) if entry.get_editable()], [])
        self.assertEqual([view for view in find(content, Gtk.TextView) if view.get_editable()], [])
        self.click(dialog.close_button)
        pump_until(lambda: tab.earlier_dialog is None, timeout=WAIT)

    def test_a_turn_replaced_twice_is_drawn_once_with_a_line_that_opens_the_two_before_it(self):
        window, tab = self.window()
        session, runs = self.replaced_twice(tab)
        opened = self.reopen(window, session)
        self.settled(opened)
        self.earlier_shown(opened, runs)
        self.close_tab(opened)
        # Opened again: the same.
        again = self.reopen(window, session)
        self.settled(again)
        self.earlier_shown(again, runs)
        # What a model is sent next is the turn that stands, as before; a later turn has no line.
        self.chat.side_effect = answer('Later answer')
        self.send(again, 'And then?')
        self.settled(again)
        self.reply(again, 'Later answer')
        self.assertEqual([(m['role'], m['content']) for m in self.given()],
                         [('user', 'Which way?'), ('assistant', 'Third answer'), ('user', 'And then?')])
        first_reply, later = self.drawn(again, tl.ASSISTANT)
        self.assertTrue(first_reply.earlier_button.get_visible())
        self.assertFalse(getattr(later, 'earlier_button', None) is not None and later.earlier_button.get_visible())

    def test_rows_are_judged_by_what_was_read_once_per_change_of_a_run_not_once_per_row(self):
        # On a small machine a chat of hundreds of turns redraws often: no row walks the session's runs.
        window, tab = self.window()
        session, runs = self.replaced_twice(tab)
        opened = self.reopen(window, session)
        self.settled(opened)
        pump_until(lambda: opened.timeline.complete
                   and {row.task_id for row in opened.timeline.shown} == {runs[2]}, timeout=WAIT)
        reply, = self.drawn(opened, tl.ASSISTANT)
        pump_until(lambda: getattr(reply, 'earlier_button', None) is not None and reply.earlier_button.get_visible(),
                   timeout=WAIT)
        real, asked, changes = SessionReader.replaced, [], []

        def counted(session_reader):
            asked.append(1)
            return real(session_reader)
        opened.timeline.connect('run-changed', lambda _timeline, task_id: changes.append(task_id))
        with patch.object(SessionReader, 'replaced', counted):
            # Every row asked again whether it is shown, and every row on screen drawn again: nothing read.
            updates = reply.updates
            opened.timeline.refilter()
            opened.timeline.relabel()
            self.assertGreater(reply.updates, updates)
            self.assertEqual(reply.earlier_button.get_label(), '2 earlier versions')
            self.assertEqual({row.task_id for row in opened.timeline.shown}, {runs[2]})
            self.assertEqual(asked, [])
            # A later turn: the map is read once for each change of a run the timeline tells, at most.
            self.chat.side_effect = answer('Later answer')
            self.send(opened, 'And then?')
            self.settled(opened)
            self.reply(opened, 'Later answer')
        self.assertGreater(len(changes), 0)
        self.assertLessEqual(len(asked), len(changes))
        self.assertEqual(len(self.shown(opened, tl.USER)), 2)

    def test_a_run_that_begins_in_place_of_a_turn_shown_hides_it_live(self):
        # What Run Again will send (WP-226), followed in the open tab: once it begins, the turn it replaces goes.
        window, tab = self.window()
        session, runs = self.replaced_twice(tab)
        opened = self.reopen(window, session)
        self.settled(opened)
        pump_until(lambda: opened.timeline.complete
                   and {row.task_id for row in opened.timeline.shown} == {runs[2]}, timeout=WAIT)
        engine = self.runtime.engine
        third = self.stored(session)[2]
        self.chat.side_effect = answer('Fourth answer')
        task = engine.send(chat_run.send_params(chat_run.settings_from_record(third['fields']['request']),
                                                'Which way?', (), session, supersedes=chat_run.turn_of(third)[2]))
        opened.timeline.follow(task['id'])
        pump_until(lambda: {row.task_id for row in opened.timeline.shown} == {task['id']}, timeout=WAIT)
        self.settled(opened)
        reply = self.reply(opened, 'Fourth answer')
        self.assertEqual(len(self.shown(opened, tl.USER)), 1)
        widget, = self.drawn(opened, tl.ASSISTANT)
        pump_until(lambda: getattr(widget, 'earlier_button', None) is not None and widget.earlier_button.get_visible()
                   and widget.earlier_button.get_label() == '3 earlier versions', timeout=WAIT)
        self.assertEqual(reply.full_text, 'Fourth answer')

    def test_a_draft_wins_over_the_last_turn_on_reopen(self):
        window, tab = self.window()
        self.send(tab, 'Seed')
        self.settled(tab)
        session = tab.session_id
        tab.options_panel.system_prompt_entry.set_text('Draft system')
        self.type(tab, 'Unsent')
        self.close_tab(tab)
        pump_until(lambda: store_reads.settled(self.storage))
        self.assertEqual(store_reads.get_draft(self.storage, session)['text'], 'Unsent')
        again = self.reopen(window, session)
        pump_until(lambda: again.chat_input.entry.read_draft() == 'Unsent', timeout=WAIT)
        self.assertEqual(again.options_panel.system_prompt_entry.get_text(), 'Draft system')
        again.knowledge_control.query.set_text('Kept query')
        again.chat_input.restore_images([GIF])
        self.click(again.discard_button)
        self.settled(again)
        self.assertIsNone(store_reads.get_draft(self.storage, session))
        # Discard Draft empties the text and the images; the sources' query stays, as before.
        self.assertEqual((again.chat_input.entry.read_draft(), again.chat_input.get_images()), ('', []))
        self.assertEqual(again.knowledge_control.query.get_text(), 'Kept query')

    def test_closing_a_tab_stops_a_working_run_and_leaves_a_waiting_one_waiting(self):
        window, tab = self.window()
        entered = threading.Event()
        self.chat.side_effect = stalled(entered, 'Closed')
        self.send(tab, 'Close me')
        self.assertTrue(entered.wait(WAIT))
        pump_until(lambda: tab.request is not None and tab.task_id is not None, timeout=WAIT)
        task_id = tab.task_id
        self.close_tab(tab)
        until(lambda: self.runtime.engine.get_task({'id': task_id})['status']['state'] == rec.CANCELED, timeout=WAIT)
        tree = self.stored(tab.session_id)[-1]
        self.assertEqual([item['fields']['text'] for item in self._items(tree) if item['kind'] == 'message'
                          and item['fields'].get('role') == 'assistant'], ['Closed'])
        # A waiting round stays waiting.
        _window, other = window, window.new_chat_tab()
        self.tabs.append(other)
        test_ui.wait_for_model(other)
        self.tools(other)
        self.chat.side_effect = calls(call('Leeds'))
        self.send(other, 'Weather?')
        self.reach(other, rec.INPUT_REQUIRED)
        waiting = other.task_id
        self.close_tab(other)
        self.settled(other)
        self.assertEqual(self.runtime.engine.get_task({'id': waiting})['status']['state'], rec.INPUT_REQUIRED)

    def test_a_tab_closed_before_it_has_read_that_its_run_waits_leaves_it_waiting(self):
        _window, tab = self.window()
        self.tools(tab)
        self.chat.side_effect = calls(call('Leeds'))
        self.send(tab, 'Weather?')
        self.reach(tab, rec.INPUT_REQUIRED)
        self.settled(tab)
        waiting = tab.task_id
        tab.state = rd.WORKING  # as the tab had it an instant before: the engine is ahead of what it has read
        self.close_tab(tab)
        self.settled(tab)
        self.assertEqual(self.runtime.engine.get_task({'id': waiting})['status']['state'], rec.INPUT_REQUIRED)

    def test_closing_a_tab_waits_for_writes_and_image_imports(self):
        window, tab = self.window()
        self.send(tab, 'Seed')
        self.settled(tab)
        session = tab.session_id
        release = self.hold_writes()  # an earlier write still being made
        self.type(tab, 'Typed as it closed')
        tab.chat_input.pending_imports += 1  # an image still being read
        seen = []  # the draft as stored when the page is taken away
        section = window.section_of(tab)
        section.tab_view.connect('notify::n-pages', lambda *args: seen.append(store_reads.get_draft(self.storage, session)))
        window.close_tab(tab)  # as its close button does
        self.pump(0.5)
        self.assertIsNotNone(window.section_of(tab), 'the held write holds the close')
        self.assertFalse(tab._disposed)
        release.set()
        pump_until(lambda: store_reads.settled(self.storage) and not self.storage.pending_callbacks, timeout=WAIT)
        self.pump(0.3)
        self.assertIsNotNone(window.section_of(tab), 'an image import still holds the close')
        tab.chat_input.pending_imports -= 1
        tab.chat_input.emit('attachments-ready')
        pump_until(lambda: tab._disposed and window.section_of(tab) is None, timeout=WAIT)
        # The draft was saved before the close was reported.
        self.assertEqual(seen[0]['text'], 'Typed as it closed')

    def test_quitting_while_a_run_works_closes_at_once_and_keeps_what_it_said(self):
        window, tab = self.window()
        entered = threading.Event()
        self.chat.side_effect = stalled(entered, 'Until quit')
        self.send(tab, 'Quit')
        self.assertTrue(entered.wait(WAIT))
        pump_until(lambda: tab.request is not None and tab.task_id is not None, timeout=WAIT)
        task_id, session = tab.task_id, tab.session_id
        started = time.monotonic()
        with patch.object(self.context, 'shutdown'):  # the store stays open to be read here
            window.request_shutdown()
            pump_until(lambda: window._allow_close, timeout=WAIT)
        self.assertLess(time.monotonic() - started, 10)
        self.assertEqual(self.storage.db.runs.get_run(task_id)['state'], rec.CANCELED)
        tree = self.stored(session)[-1]
        self.assertEqual([item['fields']['text'] for item in self._items(tree) if item['kind'] == 'message'],
                         ['Quit', 'Until quit'])

    def test_a_turn_working_when_the_application_died_reads_as_failed_with_its_text(self):
        from test_chat_run import crashed
        folder = tempfile.TemporaryDirectory(prefix='tureen-chat-')
        self.addCleanup(folder.cleanup)
        task_id = crashed(folder.name)
        runtime = Runtime(folder.name).start()
        self.addCleanup(runtime.stop)
        session = runtime.engine.get_task({'id': task_id})['contextId']
        window, _tab = self.window()
        tab = ChatTab(runtime.context, runtime.engine, saved=store_reads.conversation_page(runtime.context.storage, session))
        window.tab_view.append(tab)
        self.addCleanup(tab.draft.close, discard=True)
        pump_until(lambda: not tab.loading and tab.state == 'failed', timeout=WAIT)
        reply, = self.drawn(tab, tl.ASSISTANT)
        pump_until(lambda: reply._ended, timeout=WAIT)
        self.assertEqual(reply.bubble.full_text, 'Half a reply')
        self.assertTrue(any(text.startswith('Failed') for text in texts(reply.bubble)))
        self.assertEqual(tab.chat_input.send_button.get_icon_name(), 'system-search-symbolic')
        closed = []
        tab.close_session(lambda: closed.append(True))
        pump_until(lambda: bool(closed), timeout=WAIT)

    def test_delete_and_clear_history_remove_the_session_and_close_its_tab(self):
        window, tab = self.window()
        self.send(tab, 'Delete me')
        self.settled(tab)
        session = tab.session_id
        pump_until(lambda: session in window.sections['chats'].history.chat_rows, timeout=WAIT)
        self.sidebar_delete(window, session).emit('response', 'delete')  # its Delete button
        pump_until(lambda: store_reads.get_chat(self.storage, session) is None and tab.closing, timeout=WAIT)
        self.assertEqual(self.runtime.engine.list_tasks({'contextId': session, 'pageSize': 10})['tasks'], [])
        other = window.new_chat_tab()
        self.tabs.append(other)
        test_ui.wait_for_model(other)
        self.send(other, 'Clear me')
        self.settled(other)
        kept = other.session_id
        presented = []
        with patch('src.window.Adw.AlertDialog.present', lambda dialog, parent: presented.append(dialog)):
            window.activate_action('win.clear_history', None)  # the menu's Clear History
        dialog, = presented
        dialog.emit('response', 'delete')
        pump_until(lambda: store_reads.get_chat(self.storage, kept) is None and other.closing, timeout=WAIT)
        fresh, = window.tabs()  # a new chat, as Clear History leaves
        self.tabs.append(fresh)
        self.assertIsNone(fresh.session_id)

    def test_a_chat_deleted_while_its_turn_works_is_stopped_and_gone(self):
        window, tab = self.window()
        entered = threading.Event()
        self.chat.side_effect = stalled(entered, 'Deleted')
        self.send(tab, 'Delete me while answering')
        self.assertTrue(entered.wait(WAIT))
        pump_until(lambda: tab.request is not None and tab.session_id is not None, timeout=WAIT)
        session = tab.session_id
        pump_until(lambda: session in window.sections['chats'].history.chat_rows, timeout=WAIT)
        self.sidebar_delete(window, session).emit('response', 'delete')
        pump_until(lambda: tab._disposed and store_reads.get_chat(self.storage, session) is None, timeout=WAIT)
        until(lambda: self.runtime.engine.idle, timeout=WAIT)
        self.assertEqual(self.runtime.engine.list_tasks({'contextId': session, 'pageSize': 10})['tasks'], [])

    def sidebar_delete(self, window, session):
        """The chat row's Delete Chat, from its menu: the dialog it asks with."""
        presented = []
        with patch('src.window.Adw.AlertDialog.present', lambda dialog, parent: presented.append(dialog)):
            window.activate_action('win.history_delete', GLib.Variant('s', session))
        dialog, = presented
        return dialog

    def details(self, tab, row_id):
        """The request details a reply shows."""
        return tab._labels(next(row for row in tab.timeline.store if row.id == row_id))['details']

    def test_a_reply_keeps_the_host_name_and_address_it_was_sent_to(self):
        # The name recorded with a reply outlives a rename and a removal of its host, as before.
        window, tab = self.window()
        host = self.storage.get_all_hosts()[0]
        self.send(tab, 'First')
        self.settled(tab)
        reply = self.shown(tab, tl.ASSISTANT)[0]
        pump_until(lambda: self.bubbles(tab)[0].header.get_label() == f"{host['name']} (test)", timeout=WAIT)
        sent = self.details(tab, reply)
        self.assertIn(host['hostname'], json.dumps(sent))
        self.storage.update_host(host['id'], 'Renamed', 'http://127.0.0.1:9', True)
        window.on_hosts_changed()  # what the host manager calls when a host is saved
        pump_until(lambda: store_reads.settled(self.storage))
        tab.timeline.relabel()
        self.assertEqual(self.bubbles(tab)[0].header.get_label(), f"{host['name']} (test)")
        self.assertEqual(self.details(tab, reply), sent)
        session = tab.session_id
        self.close_tab(tab)
        again = self.reopen(window, session)
        self.settled(again)
        pump_until(lambda: self.bubbles(again) and self.bubbles(again)[0].header.get_label() == f"{host['name']} (test)",
                   timeout=WAIT)
        self.storage.delete_host(host['id'])
        window.on_hosts_changed()
        pump_until(lambda: again.options_panel.get_selected_host() is None, timeout=WAIT)
        again.timeline.relabel()
        self.assertEqual(self.bubbles(again)[0].header.get_label(), f"{host['name']} (test)")
        self.assertEqual(self.details(again, reply), sent)
        self.type(again, 'No host')
        self.enter(again)
        self.assertEqual(again.notice.get_text(), 'No host configured.')
        self.assertEqual(len(self.tasks(again)), 1)

    def test_a_reserved_model_refuses_in_today_s_words(self):
        _window, tab = self.window()
        host = tab.options_panel.get_selected_host()
        # A model this window's model manager is unloading.
        unloading = self.context.directory.unloading_key(host, 'test')
        self.context.directory.unloading.add(unloading)
        try:
            self.type(tab, 'Busy')
            self.click(tab.chat_input.send_button)
            self.assertEqual(tab.notice.get_text(), 'Wait for this model to finish unloading before sending.')
        finally:
            self.context.directory.unloading.discard(unloading)
        self.assertEqual(self.runtime.engine.list_tasks({'pageSize': 10})['tasks'], [])

    # Round 3: what the window does, through its controls.

    def test_a_prompt_sent_while_its_draft_is_still_being_saved_does_not_come_back_as_the_draft(self):
        window, tab = self.window()
        self.send(tab, 'Seed')
        self.settled(tab)
        session = tab.session_id
        release = self.hold_writes()  # the draft's save waits behind it
        self.type(tab, 'Sent at once')
        self.enter(tab)
        pump_until(lambda: tab.sending is not None, timeout=WAIT)
        self.pump(0.5)
        release.set()
        self.settled(tab)
        self.reply(tab, 'An answer')
        self.assertEqual(tab.chat_input.entry.read_draft(), '')
        self.assertIsNone(store_reads.get_draft(self.storage, session))
        self.close_tab(tab)
        again = self.reopen(window, session)
        self.settled(again)
        self.assertEqual(again.chat_input.entry.read_draft(), '')
        self.assertEqual([row.label.get_text() for row in self.drawn(again, tl.USER)], ['Seed', 'Sent at once'])

    def test_a_turn_given_back_to_a_draft_that_already_holds_it_is_shown_once(self):
        window, tab = self.window()
        self.send(tab, 'First')
        self.settled(tab)
        session = tab.session_id
        tab.chat_input.restore_images([GIF])
        with patch('src.chat_run.check_target', side_effect=ValueError('Select an available model before sending.')):
            self.send(tab, 'Never asked')
            self.reach(tab, rec.FAILED)
            self.given_back(tab, 'Never asked', [GIF])
        self.settled(tab)
        self.close_tab(tab)
        # The draft holds the prompt and its image, but not that they were given back (as a save that landed
        # late left it).
        draft = store_reads.get_draft(self.storage, session)
        draft['settings'].pop('given_back')
        store_reads.save_draft(self.storage, draft)
        pump_until(lambda: store_reads.settled(self.storage), timeout=WAIT)
        again = self.reopen(window, session)
        self.settled(again)
        pump_until(lambda: again._given_back is not None, timeout=WAIT)
        self.assertEqual((again.chat_input.entry.read_draft(), again.chat_input.get_images()), ('Never asked', [GIF]))

    def test_a_turn_whose_prompt_only_begins_what_is_typed_is_given_back_all_the_same(self):
        window, tab = self.window()
        self.send(tab, 'First')
        self.settled(tab)
        session = tab.session_id
        with patch('src.chat_run.check_target', side_effect=ValueError('Select an available model before sending.')):
            self.send(tab, 'Why?')
            self.reach(tab, rec.FAILED)
            pump_until(lambda: tab.chat_input.entry.read_draft() == 'Why?', timeout=WAIT)
        self.settled(tab)
        self.close_tab(tab)
        # What the composer held is the person's own text, which happens to begin with the prompt.
        draft = store_reads.get_draft(self.storage, session)
        draft['settings'].pop('given_back')
        draft['text'] = 'Why? Because it is'
        store_reads.save_draft(self.storage, draft)
        pump_until(lambda: store_reads.settled(self.storage), timeout=WAIT)
        again = self.reopen(window, session)
        self.settled(again)
        pump_until(lambda: again._given_back is not None, timeout=WAIT)
        self.assertEqual(again.chat_input.entry.read_draft(), 'Why?\n\nWhy? Because it is')

    def ended_rows(self, tab):
        return [(kind, row_id.partition(':')[0]) for row_id, kind in tab.timeline.rows()]

    def test_cancel_tool_round_shows_only_the_round_s_status_live_and_on_reopen(self):
        window, tab = self.window()
        self.tools(tab)
        self.chat.side_effect = calls(call('Leeds'))
        self.send(tab, 'Weather?')
        self.reach(tab, rec.INPUT_REQUIRED)
        self.settled(tab)
        self.click(self.round_view(tab).cancel_button)
        self.reach(tab, rec.CANCELED)
        self.settled(tab)
        view = self.round_view(tab)
        pump_until(lambda: view.status.get_text() == 'Tool round cancelled', timeout=WAIT)
        self.assertEqual([kind for _id, kind in tab.timeline.rows()], [tl.USER, tl.ASSISTANT])
        session = tab.session_id
        self.close_tab(tab)
        again = self.reopen(window, session)
        self.settled(again)
        pump_until(lambda: self.round_view(again).status.get_text() == 'Tool round cancelled', timeout=WAIT)
        self.assertEqual([kind for _id, kind in again.timeline.rows()], [tl.USER, tl.ASSISTANT])

    def test_a_continuation_stopped_before_its_host_is_asked_shows_no_stopped_row(self):
        window, tab = self.window()
        self.tools(tab)
        self.chat.side_effect = calls(call('Leeds'))
        self.send(tab, 'Weather?')
        self.reach(tab, rec.INPUT_REQUIRED)
        self.settled(tab)
        self.result(tab, 0, 'Rain')
        entered = threading.Event()

        def checking(app, target, wire, attached, cancel, documents=False, access=None, **_more):
            entered.set()
            until(cancel.is_cancelled, timeout=WAIT, message='The continuation was never stopped')
            raise RequestCancelled()
        with patch('src.chat_run.check_target', side_effect=checking):
            self.click(self.round_view(tab).continue_button)
            self.assertTrue(entered.wait(WAIT))
            pump_until(lambda: tab.chat_input.send_button.get_icon_name() == STOP_ICON, timeout=WAIT)
            self.click(tab.chat_input.send_button)  # Stop
            self.reach(tab, rec.FAILED, rec.CANCELED)
        self.settled(tab)
        self.assertEqual(self.chat.call_count, 1)
        self.assertEqual([kind for _id, kind in tab.timeline.rows()], [tl.USER, tl.ASSISTANT])
        session = tab.session_id
        self.close_tab(tab)
        again = self.reopen(window, session)
        self.settled(again)
        self.round_view(again)
        self.assertEqual([kind for _id, kind in again.timeline.rows()], [tl.USER, tl.ASSISTANT])

    def test_keep_open_after_a_failed_save_leaves_the_chat_working(self):
        window, tab = self.window()
        self.send(tab, 'Before')
        self.settled(tab)
        self.keep_open(window)
        self.send(tab, 'After')
        self.settled(tab)
        self.reply(tab, 'An answer')
        self.assertEqual(self.task(tab)['status']['state'], rec.COMPLETED)
        entered = threading.Event()
        self.chat.side_effect = stalled(entered, 'Stop me')
        self.send(tab, 'Long')
        self.assertTrue(entered.wait(WAIT))
        pump_until(lambda: tab.chat_input.send_button.get_icon_name() == STOP_ICON, timeout=WAIT)
        self.click(tab.chat_input.send_button)
        self.reach(tab, rec.CANCELED)
        self.settled(tab)
        self.assertEqual(self.reply(tab, 'Stop me').full_text, 'Stop me')
        self.assertEqual(len(self.tasks(tab)), 3)

    def test_a_turn_sent_as_the_quit_starts_is_followed_after_keep_open(self):
        window, tab = self.window()
        self.send(tab, 'Before')
        self.settled(tab)
        entered, go = threading.Event(), threading.Event()
        self.addCleanup(go.set)
        real = self.runtime.engine.send

        checked = threading.Event()

        def send(params):
            entered.set()
            go.wait(WAIT)
            task = real(params)
            # The tab hears of the run once it works: stopped then, before its host is asked.
            checked.wait(WAIT)
            return task

        def checking(app, target, wire, attached, cancel, documents=False, access=None, **_more):  # until it is stopped
            checked.set()
            until(cancel.is_cancelled, timeout=WAIT, message='The turn was never stopped')
            raise RequestCancelled()
        with patch.object(self.runtime.engine, 'send', side_effect=send), \
                patch('src.chat_run.check_target', side_effect=checking):
            self.send(tab, 'In flight')
            self.assertTrue(entered.wait(WAIT))
            tab.chat_input.pending_imports += 1  # an image still read holds the quit while the send lands
            window.request_shutdown()
            go.set()
            pump_until(lambda: tab.sending is None and tab.task_id is not None
                       and self.task(tab)['status']['state'] in rec.TERMINAL and store_reads.settled(self.storage),
                       timeout=WAIT)
        def read():  # the image is read: nothing but the failed save holds the quit now
            tab.chat_input.pending_imports -= 1
            tab.chat_input.emit('attachments-ready')
        self.keep_open(window, quit=False, then=read)
        # The turn the engine took during the quit, stopped as the tab quit before its host was asked, is
        # followed to its end: it comes back to the composer, and Send is there again.
        self.given_back(tab, 'In flight', [])
        self.settled(tab)
        self.assertEqual(self.task(tab)['status']['state'], rec.CANCELED)
        self.assertEqual(tab.state, 'cancelled')
        self.assertEqual([row.label.get_text() for row in self.drawn(tab, tl.USER)], ['Before'])
        self.assertEqual(tab.chat_input.send_button.get_icon_name(), SEND_ICON)
        self.assertTrue(tab.chat_input.send_button.get_sensitive())
        self.assertIsNone(tab.request)
        self.send(tab, 'After')
        self.settled(tab)
        self.assertEqual(self.task(tab)['status']['state'], rec.COMPLETED)
        self.assertEqual(self.given()[-1], {'role': 'user', 'content': 'After'})

    def test_a_result_saved_after_its_row_was_let_go_reaches_its_round_and_a_close_closes_the_editor(self):
        window, tab = self.window()
        self.tools(tab)
        self.chat.side_effect = calls(call('Leeds'), call('York'))
        self.send(tab, 'Weather?')
        self.reach(tab, rec.INPUT_REQUIRED)
        self.settled(tab)
        reply = self.drawn(tab, tl.ASSISTANT)[-1]
        view = self.round_view(tab)
        self.click(view.buttons[0])
        editor = view.dialog
        editor.editor.get_buffer().set_text('Rain')
        # As the list does when the row scrolls out of sight: the widget lets go of it.
        row, slot = reply.row, reply.get_parent()
        tab.timeline._bound.pop(row)
        reply.unbind()
        self.click(editor.apply_button)
        pump_until(lambda: store_reads.settled(self.storage) and list(tab.tool_results.values()) == ['Rain'], timeout=WAIT)
        reply.bind(row)  # and in sight again
        tab.timeline._bound[row] = slot
        self.assertEqual(list(store_reads.get_draft(self.storage, tab.session_id)['settings']['tool_results']['results'].values()),
                         ['Rain'])
        # Closed with an editor open while its row's widget is let go of: the editor closes with the tab.
        tab.timeline.relabel()
        view = self.round_view(tab)
        pump_until(lambda: view.buttons[1].get_sensitive(), timeout=WAIT)
        self.click(view.buttons[1])
        editor = view.dialog
        pump_until(lambda: editor.get_mapped(), timeout=WAIT)
        tab.timeline._bound.pop(row)
        reply.unbind()
        self.assertNotIn(reply, tab.timeline.widgets())
        self.close_tab(tab)
        pump_until(lambda: not editor.get_mapped() and view.dialog is None, timeout=WAIT)
        self.assertIsNone(tab._result_editor)

    def test_a_draft_whose_session_is_gone_opens_as_a_new_chat(self):
        window, tab = self.window()
        self.send(tab, 'Seed')
        self.settled(tab)
        session = tab.session_id
        self.type(tab, 'Next, later')
        self.close_tab(tab)
        pump_until(lambda: store_reads.settled(self.storage), timeout=WAIT)
        draft = store_reads.get_draft(self.storage, session)
        self.assertEqual(draft['chat_id'], session)
        # On the sidebar's own route a session's draft goes with the session: nothing is left to open.
        self.sidebar_delete(window, session).emit('response', 'delete')
        pump_until(lambda: store_reads.get_chat(self.storage, session) is None and store_reads.settled(self.storage), timeout=WAIT)
        self.assertIsNone(store_reads.get_draft(self.storage, session))
        pump_until(lambda: session not in window.draft_rows and session not in window.chat_rows, timeout=WAIT)
        # A draft that names a session no longer there (read before it went) opens as a new chat, as before.
        with patch.object(window_module, 'read_draft', return_value=draft):
            window._open_history_item(type('Item', (), {'draft_id': session, 'chat_id': session})())
            pump_until(lambda: any(t.draft.id == session for t in window.tabs()), timeout=WAIT)
        opened = next(t for t in window.tabs() if t.draft.id == session)
        self.tabs.append(opened)
        test_ui.wait_for_model(opened)
        self.assertEqual((opened.session_id, opened.strategy.chat_id, opened.draft.chat_id), (None, None, None))
        self.assertEqual(opened.chat_input.entry.read_draft(), 'Next, later')
        self.type(opened, 'Next, now')
        opened.draft.flush()
        pump_until(lambda: store_reads.settled(self.storage), timeout=WAIT)
        saved = store_reads.get_draft(self.storage, session)
        self.assertEqual((saved['text'], saved['chat_id']), ('Next, now', None))
        self.click(opened.chat_input.send_button)
        self.settled(opened)
        self.assertNotIn(opened.session_id, (None, session))
        self.assertEqual([m['content'] for m in self.given()], ['Next, now'])
        self.assertEqual([row.label.get_text() for row in self.drawn(opened, tl.USER)], ['Next, now'])

    def test_no_model_or_image_support_still_loading_refuses_and_sends_nothing(self):
        _window, tab = self.window()
        self.type(tab, 'Keep me')
        tab.chat_input.set_models([])  # the host lists no model
        pump_until(lambda: not tab.chat_input.get_selected_model(), timeout=WAIT)
        self.enter(tab)
        self.assertEqual(tab.notice.get_text(), 'Select an available model before sending.')
        self.assertIsNone(tab.sending)
        self.assertEqual(self.runtime.engine.list_tasks({'pageSize': 10})['tasks'], [])
        self.assertEqual(self.chat.call_count, 0)
        self.assertEqual(tab.chat_input.entry.read_draft(), 'Keep me')

    def test_images_while_image_support_is_checked_are_refused(self):
        # As before: while the model's image support is checked, Send is off and Enter does nothing.
        _window, tab = self.window()
        tab.chat_input.restore_images([GIF])
        self.type(tab, 'Keep me')
        tab.chat_input.set_model_details(None, loading=True)
        try:
            self.assertFalse(tab.chat_input.send_button.get_sensitive())
            self.enter(tab)
            self.pump(0.3)
            self.assertEqual(tab.notice.get_text(), '')
        finally:
            tab.chat_input.set_model_details({'capabilities': ['completion', 'thinking', 'tools', 'vision']})
        self.assertIsNone(tab.sending)
        self.assertEqual(self.runtime.engine.list_tasks({'pageSize': 10})['tasks'], [])
        self.assertEqual((tab.chat_input.entry.read_draft(), tab.chat_input.get_images()), ('Keep me', [GIF]))

    def test_a_second_send_while_a_reply_streams_is_refused_and_keeps_what_is_typed(self):
        _window, tab = self.window()
        entered = threading.Event()
        self.chat.side_effect = stalled(entered, 'Streaming')
        self.send(tab, 'First')
        self.assertTrue(entered.wait(WAIT))
        pump_until(lambda: tab.request is not None and tab.task_id is not None, timeout=WAIT)
        tab.chat_input.entry.set_sensitive(True)  # even were the entry on: Enter refuses
        self.type(tab, 'Second')
        self.enter(tab)
        self.pump(0.3)
        self.assertEqual(len(self.tasks(tab)), 1)
        self.assertEqual(tab.chat_input.entry.read_draft(), 'Second')
        self.click(tab.chat_input.send_button)  # Stop
        self.reach(tab, rec.CANCELED)
        self.settled(tab)
        self.assertEqual(tab.chat_input.entry.read_draft(), 'Second')
        tab.draft.flush()
        pump_until(lambda: store_reads.settled(self.storage), timeout=WAIT)
        self.assertEqual(store_reads.get_draft(self.storage, tab.session_id)['text'], 'Second')
        self.assertEqual(self.chat.call_count, 1)

    def test_a_host_failure_after_the_results_are_sent_is_drawn_failed_with_the_result_kept_once(self):
        window, tab = self.window()
        self.tools(tab)
        self.chat.side_effect = calls(call('Leeds'))
        self.send(tab, 'Weather?')
        self.reach(tab, rec.INPUT_REQUIRED)
        self.settled(tab)
        self.result(tab, 0, 'Rain')

        def broken(**kwargs):
            yield piece('Half')
            raise ProviderError('The model stopped answering.')
        self.chat.side_effect = broken
        self.click(self.round_view(tab).continue_button)
        self.reach(tab, rec.FAILED)
        self.settled(tab)
        bubble = self.reply(tab, 'Half')
        self.assertIn('Failed: The model stopped answering.', texts(bubble))
        self.assertEqual([(m['role'], m['content']) for m in self.given() if m['role'] == 'tool'], [('tool', 'Rain')])
        pump_until(lambda: self.round_view(tab).status.get_text() == 'Tool results submitted', timeout=WAIT)
        self.assertEqual(self.round_view(tab).displays[0].get_text(), 'Saved mock result: Rain')
        self.assertNotIn('tool_results', (store_reads.get_draft(self.storage, tab.session_id) or {'settings': {}})['settings'])
        # The next turn is sent after the result once.
        self.chat.side_effect = answer('Fine')
        self.send(tab, 'Next')
        self.settled(tab)
        self.assertEqual([(m['role'], m['content']) for m in self.given() if m['role'] == 'tool'], [('tool', 'Rain')])

    def test_a_second_round_is_drawn_as_a_round_of_its_own(self):
        _window, tab = self.window()
        self.tools(tab)
        self.chat.side_effect = calls(call('Leeds'))
        self.send(tab, 'Weather?')
        self.reach(tab, rec.INPUT_REQUIRED)
        self.settled(tab)
        self.result(tab, 0, 'Rain')
        first = self.round_view(tab)
        self.chat.side_effect = calls(call('York'))
        self.click(first.continue_button)
        pump_until(lambda: len([r for r in self.drawn(tab, tl.ASSISTANT) if r.round_view is not None]) == 2,
                   timeout=WAIT)
        self.reach(tab, rec.INPUT_REQUIRED)
        self.settled(tab)
        views = [r.round_view for r in self.drawn(tab, tl.ASSISTANT) if r.round_view is not None]
        self.assertIsNot(views[0], views[1])
        pump_until(lambda: views[0].status.get_text() == 'Tool results submitted'
                   and views[1].status.get_text() == 'Awaiting manual tool results', timeout=WAIT)
        self.assertEqual([texts(frame)[0] for frame in find(views[1], Gtk.Frame)], ['Tool 1: get_weather'])
        self.result(tab, 0, 'Sun')
        self.chat.side_effect = answer('Rain, then sun.')
        self.click(views[1].continue_button)
        self.settled(tab)
        self.reply(tab, 'Rain, then sun.')
        self.assertEqual([(m['role'], m['content']) for m in self.given() if m['role'] == 'tool'],
                         [('tool', 'Rain'), ('tool', 'Sun')])

    def test_closing_while_continue_s_write_or_send_is_pending(self):
        window, tab = self.window()
        self.tools(tab)
        self.chat.side_effect = calls(call('Leeds'))
        self.send(tab, 'Weather?')
        self.reach(tab, rec.INPUT_REQUIRED)
        self.settled(tab)
        self.result(tab, 0, 'Rain')
        session, task_id = tab.session_id, tab.task_id
        # Continue, and the tab closed, while the results wait for storage: the close waits for them; they are
        # kept, and the run they set working is stopped, as a closed tab's turn is.
        asked = threading.Event()
        self.chat.side_effect = silent(asked)
        release = self.hold_writes()
        self.click(self.round_view(tab).continue_button)
        pump_until(lambda: tab.answers.answering, timeout=WAIT)
        window.close_tab(tab)
        self.pump(0.5)
        self.assertIsNotNone(window.section_of(tab), 'the results being sent hold the close')
        release.set()
        pump_until(lambda: tab._disposed and window.section_of(tab) is None, timeout=WAIT)
        until(lambda: self.runtime.engine.get_task({'id': task_id})['status']['state'] in rec.TERMINAL, timeout=WAIT)
        self.assertEqual(self.runtime.engine.get_task({'id': task_id})['status']['state'], rec.CANCELED)
        tree = self.stored(session)[-1]
        self.assertEqual([item['fields'].get('result') for item in self._items(tree) if item['kind'] == 'tool_call'
                          and item['fields'].get('origin') != ev.ENGINE], ['Rain'])
        self.assertNotIn('tool_results', (store_reads.get_draft(self.storage, session) or {'settings': {}})['settings'])
        # A result saved with its write held: the close waits for the write, and the result is kept.
        other = window.new_chat_tab()
        self.tabs.append(other)
        test_ui.wait_for_model(other)
        self.tools(other)
        self.chat.side_effect = calls(call('York'))
        self.send(other, 'Weather there?')
        self.reach(other, rec.INPUT_REQUIRED)
        self.settled(other)
        held = self.hold_writes()
        self.result(other, 0, 'Sun')
        window.close_tab(other)
        self.pump(0.3)
        self.assertIsNotNone(window.section_of(other))
        held.set()
        pump_until(lambda: other._disposed and window.section_of(other) is None, timeout=WAIT)
        results = store_reads.get_draft(self.storage, other.session_id)['settings']['tool_results']['results']
        self.assertEqual(list(results.values()), ['Sun'])
        self.assertEqual(self.runtime.engine.get_task({'id': other.task_id})['status']['state'], rec.INPUT_REQUIRED)

    def test_tool_definitions_survive_closing_an_unsent_tab_and_come_back_from_drafts(self):
        window, tab = self.window()
        self.tools(tab)
        self.type(tab, 'Unsent with tools')
        draft_id = tab.draft.id
        self.close_tab(tab)
        pump_until(lambda: draft_id in window.draft_rows, timeout=WAIT)
        window.activate_action('win.draft_open', GLib.Variant('s', draft_id))  # the drafts list's row
        pump_until(lambda: any(t.draft.id == draft_id for t in window.tabs()), timeout=WAIT)
        opened = next(t for t in window.tabs() if t.draft.id == draft_id)
        self.tabs.append(opened)
        test_ui.wait_for_model(opened)
        self.assertEqual(json.loads(opened.options_panel.tools_text), [WEATHER])
        self.assertTrue(opened.options_panel.tools_check.get_active())
        self.assertEqual(opened.chat_input.entry.read_draft(), 'Unsent with tools')

    def test_sources_stay_on_after_send_without_knowledge_and_a_restored_continuation_keeps_its_sources(self):
        window, tab = self.window()
        with patch.object(self.context.knowledge, 'retrieve', side_effect=ValueError('index is missing')), \
                patch.object(self.context.knowledge, 'hit_images', return_value=[]):
            self.choose(self.search_failed(tab, 'Without'), 'Send Without Knowledge')
            self.settled(tab)
        self.assertEqual(self.given()[-1], {'role': 'user', 'content': 'Without'})
        self.assertTrue(tab.knowledge_control.toggle.get_active())
        self.assertTrue(tab.knowledge_control.options['enabled'])
        # A round after a search, continued after the tab was opened again: its reply keeps the sources.
        self.tools(tab)
        self.chat.side_effect = calls(call('Leeds'))
        with patch.object(self.context.knowledge, 'retrieve', side_effect=lambda *a: copy.deepcopy(FOUND)), \
                patch.object(self.context.knowledge, 'hit_images', return_value=[]):
            self.send(tab, 'Weather today?')
            self.reach(tab, rec.INPUT_REQUIRED)
            self.settled(tab)
        self.result(tab, 0, 'Rain')
        session = tab.session_id
        self.close_tab(tab)
        again = self.reopen(window, session)
        self.settled(again)
        self.chat.side_effect = answer('Rain, it says.')
        with patch.object(self.context.knowledge, 'retrieve') as retrieve:
            self.click(self.round_view(again).continue_button)
            self.settled(again)
            retrieve.assert_not_called()
        bubble = self.reply(again, 'Rain, it says.')
        sources, = find(bubble, SourcesView)
        self.assertEqual(sources.get_label(), 'Sources used (1)')

    def test_a_limited_host_s_options_through_a_chat_tab(self):
        with patch.dict(PROVIDERS, LIMITED):
            _window, tab = self.window()
            limited = limited_host(self.storage)
            pump_until(lambda: self.context.directory.host(limited['id']) is not None)  # by the store's notice
            tab.options_panel.update_hosts()
            index = next(i for i, h in enumerate(tab.options_panel.host_list) if h['id'] == limited['id'])
            tab.options_panel.host_dropdown.set_selected(index)
            test_ui.wait_for_model(tab)
            panel = tab.options_panel
            panel.num_ctx_entry.set_text('4096')
            panel.temperature_entry.set_text('0.2')
            panel.top_p_entry.set_text('0.9')
            panel.logprobs_check.set_active(True)
            panel.schema_text = json.dumps({'type': 'object'})
            panel.output_dropdown.set_selected(2)
            self.tools(tab)
            self.send(tab, 'Limited')
            self.settled(tab)
            # What the host lacks is left out as the panel is read, as before (its fields are off and say why);
            # what it takes is sent, and nothing is refused.
            self.assertEqual(tab.notice.get_text(), '')
            self.assertFalse(panel.num_ctx_entry.get_parent().get_sensitive())
            self.assertFalse(panel.logprobs_check.get_sensitive() or panel.output_dropdown.get_sensitive())
            sent = {key: value for key, value in self.chat.call_args.kwargs.items()
                    if key not in ('messages', 'cancellable', 'host')}
            self.assertEqual(sent, dict(model='test', tools=[WEATHER], options={'temperature': 0.2, 'top_p': 0.9},
                                        thinking=None, logprobs=False, top_logprobs=None, format=None,
                                        keep_alive=None))
            self.assertEqual(self.chat.call_args.kwargs['host'].url, 'http://localhost:11434')
            self.storage.delete_host(limited['id'])


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class DocumentViewTests(ViewCase):
    """A PDF in a chat's composer (WP-253): shown as a chip with its name and pages, sent as a document where the host's
    type and the model read one, and as its text to any other (WP-321), which its chip says. The host of
    `ReadingProvider` reads one for a model whose details say `documents`."""
    AS_TEXT = 'This PDF has no text that can be read: it may be a scan. The model test reads PDFs as text only.'

    def setUp(self):
        super().setUp()
        self.stack.enter_context(patch.dict(PROVIDERS, READING))
        self.stack.enter_context(provider_patch('show_model', return_value={
            'capabilities': ['completion', 'thinking', 'tools', 'vision', 'documents']}))

    def select(self, tab, host):
        pump_until(lambda: self.context.directory.host(host['id']) is not None, timeout=WAIT)
        tab.options_panel.update_hosts()
        index = next(i for i, h in enumerate(tab.options_panel.host_list) if h['id'] == host['id'])
        tab.options_panel.host_dropdown.set_selected(index)
        test_ui.wait_for_model(tab)

    def file(self, name, data):
        path = os.path.join(self.temp.name, name)
        Path(path).write_bytes(data)
        return path

    def test_a_pdf_is_sent_whole_where_the_model_reads_one_and_as_its_text_elsewhere(self):
        _window, tab = self.window()
        composer = tab.chat_input
        local = self.storage.get_all_hosts()[0]
        notes, locked_one = self.file('notes.pdf', TWO_PAGES), self.file('locked.pdf', locked())
        said = []
        with patch.object(composer, '_toast', side_effect=said.append):
            # On a host whose type reads none: taken too, its chip saying what is sent.
            self.assertFalse(composer.document_support)
            self.assertEqual(composer.attach_button.get_tooltip_text(), 'Attach an Image or a PDF')
            composer.import_images([notes])
            pump_until(lambda: composer.document_tokens(), timeout=WAIT)
            self.assertEqual((said, composer.restored_images), ([], [encoded()]))
            self.assertTrue({'notes.pdf', '2 pages', 'Sent as text'} <= set(texts(composer.image_preview_box)))
            composer.restore_images([])
            # On one that reads them: taken, a locked one refused in words, the one taken drawn as a chip.
            reading = self.storage.save_host('Reading', 'http://localhost:11434', provider='reading')
            self.select(tab, reading)
            pump_until(lambda: composer.document_support, timeout=WAIT)
            self.assertEqual(composer.attach_button.get_tooltip_text(), 'Attach an Image or a PDF')
            said.clear()
            composer.import_images([notes, locked_one])
            pump_until(lambda: not composer.pending_imports and said, timeout=WAIT)
        self.assertEqual(said, ['“locked.pdf” has a password. Attach a copy without one.'])
        self.assertEqual(composer.restored_images, [encoded()])
        self.assertEqual(composer.document_pages(), {encoded(): 2})
        self.assertEqual(composer.image_label.get_text(), '1 file selected')
        self.assertTrue({'notes.pdf', '2 pages'} <= set(texts(composer.image_preview_box)))
        self.assertNotIn('Sent as text', texts(composer.image_preview_box))
        self.assertFalse(composer.has_draft_images())
        self.send(tab, 'What colour is the heron?')
        self.settled(tab)
        self.reply(tab, 'An answer')
        self.assertEqual(self.given(), [{'role': 'user', 'content': 'What colour is the heron?',
                                         'documents': [{'data': encoded(), 'pages': 2}]}])
        user, = self.drawn(tab, tl.USER)
        pump_until(lambda: 'PDF' in texts(user), timeout=WAIT)
        # Back on a host that reads none: the next turn goes with the earlier PDF's text, and nothing is said of it.
        self.select(tab, local)
        pump_until(lambda: not composer.document_support, timeout=WAIT)
        self.send(tab, 'Which page spoke of the kettle?')
        self.settled(tab)
        bubble = self.reply(tab, 'An answer')
        self.assertFalse(any('documents' in message for message in self.given()))
        first = self.given()[0]['content']
        self.assertTrue(first.startswith('[The text of the attached PDF, 2 pages.'), first)
        self.assertTrue(first.endswith('[End of the attached PDF]\n\nWhat colour is the heron?'), first)
        pump_until(lambda: 'An answer' in texts(bubble), timeout=WAIT)
        self.assertNotIn('Earlier PDFs were left out: this model does not read documents.', texts(bubble))

    def test_a_chip_says_it_is_read_then_the_pages_with_no_text_and_follows_the_model(self):
        _window, tab = self.window()
        composer = tab.chat_input
        release, real = threading.Event(), pdf_text.extract_document
        self.addCleanup(release.set)

        def held(*args):
            release.wait(WAIT)
            return real(*args)
        partly = self.file('partly.pdf', pdf('The heron is grey.', '', 'More.', '', ''))

        def chip():
            return texts(composer.image_preview_box)
        with patch.object(pdf_text, 'extract_document', held):
            composer.import_images([partly])
            pump_until(lambda: 'Reading…' in chip(), timeout=WAIT)
            self.type(tab, 'Look')
            pump_until(composer.send_button.get_sensitive, timeout=WAIT)  # a send does not wait for it
            release.set()
            pump_until(lambda: 'Pages 2, 4-5 have no text' in chip(), timeout=WAIT)
        self.assertIn('Sent as text', chip())
        self.assertNotIn('Reading…', chip())
        tips = [found.get_tooltip_text() for found in find(composer.image_preview_box, Gtk.Box) if found.has_css_class('card')]
        self.assertEqual(tips, ['partly.pdf\nThis model does not read PDFs: the text alone is sent. Tables, columns and '
                                'figures may be lost, and a scan cannot be read.'])
        self.select(tab, self.storage.save_host('Reading', 'http://localhost:11434', provider='reading'))
        pump_until(lambda: composer.document_support and 'Sent as text' not in chip(), timeout=WAIT)
        self.assertIn('5 pages', chip())

    def test_a_scan_is_taken_off_as_it_is_attached_and_one_held_as_the_model_changes_stops_the_send(self):
        _window, tab = self.window()
        composer = tab.chat_input
        scan = self.file('scan.pdf', pdf('', ''))
        said = []
        with patch.object(composer, '_toast', side_effect=said.append):
            composer.import_images([scan])
            pump_until(lambda: said and not composer.restored_images, timeout=WAIT)
            self.assertEqual(said, [self.AS_TEXT])
            self.select(tab, self.storage.save_host('Reading', 'http://localhost:11434', provider='reading'))
            pump_until(lambda: composer.document_support, timeout=WAIT)
            self.attached(composer, scan)
            self.type(tab, 'Look')
            pump_until(composer.send_button.get_sensitive, timeout=WAIT)
            composer.set_model_details({'capabilities': ['completion', 'tools', 'vision']})
            pump_until(lambda: composer.capability_notice.get_text() == self.AS_TEXT or not composer.restored_images,
                       timeout=WAIT)
        self.assertEqual((said, len(composer.restored_images)), ([self.AS_TEXT], 1))
        self.assertIn('No text to send', texts(composer.image_preview_box))
        self.assertFalse(composer.send_button.get_sensitive())
        composer.restore_images([])
        pump_until(composer.send_button.get_sensitive, timeout=WAIT)

    def reading_tab(self):
        """A window's tab on a host of the reading type, its model reading PDFs: (window, tab)."""
        window, tab = self.window()
        reading = self.storage.save_host('Reading', 'http://localhost:11434', provider='reading')
        self.select(tab, reading)
        pump_until(lambda: tab.chat_input.document_support, timeout=WAIT)
        return window, tab

    def attached(self, composer, *paths):
        composer.import_images(list(paths))
        pump_until(lambda: not composer.pending_imports and composer.restored_images, timeout=WAIT)

    def test_a_restored_pdf_is_counted_off_the_main_loop_and_let_go_when_it_goes(self):
        _window, tab = self.window()
        composer = tab.chat_input
        on_main, real = [], sent_files.pdf_pages

        def counted(data):
            on_main.append(threading.current_thread() is threading.main_thread())
            return real(data)
        with patch.object(sent_files, 'pdf_pages', side_effect=counted):
            for let_go in (lambda: composer._remove_restored(0), lambda: composer.on_clear_image_clicked(None),
                           lambda: composer.restore_images([GIF]), lambda: tab.editor.clear_draft()):
                composer.restore_images([encoded()])
                pump_until(lambda: composer.document_pages() == {encoded(): 2}, timeout=WAIT)
                let_go()
                self.assertEqual(composer.documents, {})
        self.assertEqual(set(on_main), {False})

    def test_a_draft_restored_with_a_pdf_takes_the_pages_the_daemon_counted(self):
        _window, tab = self.reading_tab()
        composer = tab.chat_input
        self.attached(composer, self.file('notes.pdf', TWO_PAGES))
        self.type(tab, 'Draft words')
        tab.draft.changed()
        tab.draft.flush()
        pump_until(lambda: tab.draft.id is not None and store_reads.settled(self.storage)
                   and (read_draft(self.runtime.engine, tab.draft.id) or {}).get('text') == 'Draft words',
                   timeout=WAIT)
        found = read_draft(self.runtime.engine, tab.draft.id)
        self.assertEqual((found['images'], found['pages']), ([encoded()], {encoded(): 2}))
        composer.restore_images([])
        with patch.object(sent_files, 'pdf_pages', side_effect=AssertionError('counted again')):
            tab.restore_draft(found)
            self.assertEqual(composer.document_pages(), {encoded(): 2})

    def test_a_file_s_name_in_a_toast_is_plain_text(self):
        window, tab = self.reading_tab()
        toasts = []
        with patch.object(window.toast_overlay, 'add_toast', side_effect=toasts.append):
            tab.chat_input.import_images([self.file('a&b<c>.pdf', locked())])
            pump_until(lambda: toasts and not tab.chat_input.pending_imports, timeout=WAIT)
        self.assertEqual((toasts[0].get_title(), toasts[0].get_use_markup()),
                         ('“a&b<c>.pdf” has a password. Attach a copy without one.', False))

    def test_a_history_holding_only_a_pdf_says_nothing_of_images(self):
        _window, tab = self.reading_tab()
        composer = tab.chat_input
        self.attached(composer, self.file('notes.pdf', TWO_PAGES))
        self.send(tab, 'What colour is the heron?')
        self.settled(tab)
        self.reply(tab, 'An answer')
        self.assertEqual(composer.documents, {})  # sent: let go
        self.assertFalse(tab._history_images or composer.has_history_images)
        composer.restore_images([GIF])
        self.send(tab, 'And this?')
        self.settled(tab)
        self.reply(tab, 'An answer')
        pump_until(lambda: tab._history_images and composer.has_history_images, timeout=WAIT)

    def test_the_meter_counts_a_pdf_by_its_pages_or_by_the_text_that_is_sent(self):
        _window, tab = self.window()
        composer = tab.chat_input
        tab.editor.show_page('context')  # the meter is measured while it is shown
        self.type(tab, 'Look')
        release, real = threading.Event(), pdf_text.extract_document
        self.addCleanup(release.set)

        def held(*args):
            release.wait(WAIT)
            return real(*args)
        with patch.object(pdf_text, 'extract_document', held):
            composer.restore_images([encoded()])
            # 800 tokens a page until the text is known, and then the text's own.
            pump_until(lambda: 'prompt: 1601;' in tab.editor.context_label.get_text(), timeout=WAIT)
            release.set()
            pump_until(lambda: composer.document_tokens(), timeout=WAIT)
        counted = estimate_tokens(pdf_text.block(pdf_text.take_out(TWO_PAGES, 'test')))
        self.assertEqual(composer.document_tokens(), {encoded(): counted})
        pump_until(lambda: f'prompt: {counted + 1};' in tab.editor.context_label.get_text(), timeout=WAIT)
        composer.restore_images([])
        reading = self.storage.save_host('Reading', 'http://localhost:11434', provider='reading')
        self.select(tab, reading)
        pump_until(lambda: composer.document_support, timeout=WAIT)
        self.attached(composer, self.file('notes.pdf', TWO_PAGES))
        pump_until(lambda: 'prompt: 201;' in tab.editor.context_label.get_text(), timeout=WAIT)

    def test_the_chooser_s_title_and_filters_follow_the_model(self):
        _window, tab = self.window()
        composer = tab.chat_input
        made = []

        class Dialog:
            def __init__(self):
                made.append(self)

            def set_title(self, title):
                self.title = title

            def set_filters(self, filters):
                self.filters = [filters.get_item(n).get_name() for n in range(filters.get_n_items())]

            def open_multiple(self, *args):
                pass
        reading = self.storage.save_host('Reading', 'http://localhost:11434', provider='reading')
        with patch.object(Gtk, 'FileDialog', Dialog):
            pump_until(lambda: composer.attach_button.get_sensitive(), timeout=WAIT)
            composer.on_attach_clicked(composer.attach_button)
            self.select(tab, reading)
            pump_until(lambda: composer.document_support, timeout=WAIT)
            composer.on_attach_clicked(composer.attach_button)
            composer.set_model_details({'capabilities': ['completion', 'tools', 'documents']})
            pump_until(lambda: composer.image_support is False and composer.attach_button.get_sensitive(),
                       timeout=WAIT)
            composer.on_attach_clicked(composer.attach_button)
        self.assertEqual([(dialog.title, dialog.filters) for dialog in made],
                         [('Select Images or PDFs', ['Images and PDFs', 'Images', 'PDFs']),
                          ('Select Images or PDFs', ['Images and PDFs', 'Images', 'PDFs']),
                          ('Select PDFs', ['PDFs'])])

@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class GenerateViewTests(ViewCase):
    def single(self, window):
        tab = window.new_tab()
        self.tabs.append(tab)
        test_ui.wait_for_model(tab)
        return tab

    def sessions(self):
        return self.storage.sessions_of('generate')

    def test_a_single_response_is_drawn_and_kept_nowhere_once_its_tab_closes(self):
        window, _chat = self.window()
        tab = self.single(window)
        self.assertFalse(tab.knowledge_control.get_visible())
        self.assertFalse(tab.options_panel.tools_box.get_visible())
        generate = self.stack.enter_context(provider_patch('generate', side_effect=lambda **kwargs: iter([
            {'response': 'Re: ' + kwargs['prompt'], 'thinking': '', 'done': False},
            {'response': '', 'done': True, 'done_reason': 'stop', 'eval_count': 1}])))
        self.send(tab, 'First')
        self.settled(tab)
        self.reply(tab, 'Re: First')
        self.assertEqual(generate.call_args.kwargs['prompt'], 'First')
        session = tab.session_id
        self.assertEqual(self.sessions(), [session])
        self.assertEqual(self.task(tab)['status']['state'], rec.COMPLETED)
        # A second prompt is sent alone, with no history; the tab is in no list.
        self.send(tab, 'Second')
        self.settled(tab)
        self.reply(tab, 'Re: Second')
        self.assertEqual([bubble.full_text for bubble in self.bubbles(tab)], ['Re: First', 'Re: Second'])
        self.assertEqual(generate.call_args.kwargs['prompt'], 'Second')
        self.assertNotIn('messages', generate.call_args.kwargs)
        self.assertNotIn(session, window.sections['chats'].history.chat_rows)
        self.assertEqual(store_reads.sidebar_snapshot(self.storage, 'First')['groups'].get('chat', []), [])
        self.assertIsNone(tab.strategy.chat_id)
        # Closed: the session is deleted.
        closed = []
        tab.close_session(lambda: closed.append(True))
        pump_until(lambda: bool(closed), timeout=WAIT)
        self.assertEqual(self.sessions(), [])
        self.assertIsNone(self.storage.db.runs.get_session(session))

    def test_statistics_as_the_panel_says_no_history_images_and_its_draft_in_the_run_store(self):
        window, _chat = self.window()
        tab = self.single(window)
        self.stack.enter_context(provider_patch('generate', side_effect=lambda **kwargs: iter([
            {'response': 'One', 'done': False},
            {'response': '', 'done': True, 'done_reason': 'stop', 'eval_count': 1, 'eval_duration': 10**9}])))
        tab.options_panel.stats_check.set_active(False)
        tab.chat_input.restore_images([GIF])
        self.send(tab, 'With a picture')
        self.settled(tab)
        bubble = self.reply(tab, 'One')
        self.assertFalse(hasattr(bubble, '_stats_label'))  # statistics hidden, as the panel said
        self.assertFalse(any(text.startswith('Elapsed: ') for text in texts(bubble)))
        # Each response is alone: an earlier one's image is no history, so nothing waits for or warns of it.
        self.assertFalse(tab._history_images or tab.chat_input.has_history_images)
        tab.chat_input.capabilities_loading = True
        try:
            self.type(tab, 'Text only')
            self.enter(tab)
            pump_until(lambda: tab.sending is None, timeout=WAIT)
            # Nothing is sent while the support is checked, and nothing warns of the earlier image.
            self.assertEqual(tab.notice.get_text(), '')
            self.assertEqual(len(self.tasks(tab)), 1)
        finally:
            tab.chat_input.capabilities_loading = False
        self.enter(tab)
        self.settled(tab)
        self.assertEqual(tab.notice.get_text(), '')
        self.assertEqual(len(self.tasks(tab)), 2)
        # A draft is kept as every draft is, under the tab's own id, and listed with the drafts as before.
        self.type(tab, 'Unsent')
        tab.draft.flush()
        pump_until(lambda: store_reads.settled(self.storage))
        self.assertEqual(store_reads.draft_with_files(self.storage.db.runs, tab.draft.id)['text'], 'Unsent')
        listed = store_reads.sidebar_snapshot(self.storage, '')['groups']['drafts']
        self.assertIn((tab.draft.id, 'generate'), [(draft['id'], draft['mode']) for draft in listed])
        self.click(tab.discard_button)
        self.settled(tab)
        self.assertIsNone(store_reads.get_draft(self.storage, tab.draft.id))

    def test_a_response_cut_off_as_it_reasoned_shows_its_failure_in_words(self):
        # WP-241: the cap the tab named, in the words.
        window, _chat = self.window()
        tab = self.single(window)
        generate = self.stack.enter_context(provider_patch('generate', side_effect=lambda **kwargs: iter([
            {'response': '', 'thinking': REPLAYED, 'done': False},
            {'response': '', 'done': True, 'done_reason': 'length', 'eval_count': 300}])))
        tab.options_panel.num_predict_entry.set_text('300')
        self.send(tab, 'Make it executable')
        self.settled(tab)
        self.assertEqual(generate.call_args.kwargs['options'], {'num_predict': 300})
        words = chat_run.cut_reasoning_words(300, True)
        pump_until(lambda: f'Failed: {words}' in texts(tab.timeline), timeout=WAIT)
        self.assertEqual(self.task(tab)['status']['state'], rec.FAILED)
        self.assertEqual(generate.call_count, 1)

    def test_a_host_without_single_responses_refuses_in_today_s_words(self):
        with patch.dict(PROVIDERS, LIMITED):
            window, _chat = self.window()
            limited = limited_host(self.storage)
            tab = self.single(window)
            pump_until(lambda: any(h['id'] == limited['id'] for h in tab.options_panel.host_list), timeout=WAIT)
            index = next(i for i, h in enumerate(tab.options_panel.host_list) if h['id'] == limited['id'])
            tab.options_panel.host_dropdown.set_selected(index)  # as chosen in the host dropdown
            test_ui.wait_for_model(tab)
            self.assertEqual(tab.chat_input.capability_notice.get_text(),
                             'This server does not offer single responses. Open a chat to use it.')
            self.assertFalse(tab.chat_input.send_button.get_sensitive())
            self.type(tab, 'Refused')
            self.enter(tab)  # Enter: the tab refuses, and says why
            self.assertEqual(tab.notice.get_text(), 'This server does not offer single responses. Open a chat to use it.')
            self.close_tab(tab)
            self.storage.delete_host(limited['id'])
        self.assertEqual(self.sessions(), [])

    def test_quitting_deletes_the_session_and_a_crash_left_one_is_deleted_at_the_next_start(self):
        window, _chat = self.window()
        tab = self.single(window)
        self.stack.enter_context(provider_patch('generate', side_effect=lambda **kwargs: iter([
            {'response': 'One', 'done': False}, {'response': '', 'done': True, 'eval_count': 1}])))
        self.send(tab, 'Kept a moment')
        self.settled(tab)
        with patch.object(self.context, 'shutdown'):
            window.request_shutdown()
            pump_until(lambda: window._allow_close, timeout=WAIT)
        self.assertEqual(self.sessions(), [])
        # A session a crash left behind (its tab never closed) is deleted as the application starts, before
        # any window: not when a window is made (a tab may hold one then).
        self.runtime = Runtime(self.temp.name).start()
        self.context, self.storage = self.runtime.context, self.runtime.context.storage
        from src import generate_run
        from src.records import ModelTarget, RequestSettings
        host = self.storage.get_all_hosts()[0]
        task = self.runtime.engine.send(generate_run.send_params(
            RequestSettings(ModelTarget(host['id'], host['hostname'], 'test'), endpoint='generate'), 'Left'))
        until(lambda: self.runtime.engine.get_task({'id': task['id']})['status']['state'] in rec.TERMINAL,
              timeout=WAIT)
        self.assertEqual(self.sessions(), [task['contextId']])
        self.window()
        self.settled(self.tabs[-1])
        self.assertEqual(self.sessions(), [task['contextId']])
        self.runtime.delete_single_responses()  # as the start-up window does, once the runtime is open
        self.assertEqual(self.sessions(), [])
        # One working is left alone.
        gate, entered = threading.Event(), threading.Event()
        self.addCleanup(gate.set)

        def held(**kwargs):
            entered.set()
            gate.wait(WAIT)
            return iter([{'response': 'Late', 'done': False}, {'response': '', 'done': True}])
        with provider_patch('generate', side_effect=held):
            working = self.runtime.engine.send(generate_run.send_params(
                RequestSettings(ModelTarget(host['id'], host['hostname'], 'test'), endpoint='generate'), 'Working'))
            self.assertTrue(entered.wait(WAIT))
            self.runtime.delete_single_responses()
            self.assertEqual(self.sessions(), [working['contextId']])
            gate.set()
            until(lambda: self.runtime.engine.get_task({'id': working['id']})['status']['state'] in rec.TERMINAL,
                  timeout=WAIT)
        # The sessions cannot be read: said, and the start goes on.
        from src import runtime as runtime_module
        with patch.object(self.storage, 'sessions_of', side_effect=OSError('unreadable (a test)')), \
                self.assertLogs(runtime_module.log, 'ERROR') as said:
            self.runtime.delete_single_responses()
        self.assertIn('could not be read', said.output[0])
        self.assertEqual(self.sessions(), [working['contextId']])

    def test_keep_open_after_a_failed_save_leaves_single_responses_working(self):
        window, _chat = self.window()
        tab = self.single(window)
        self.stack.enter_context(provider_patch('generate', side_effect=lambda **kwargs: iter([
            {'response': 'Re: ' + kwargs['prompt'], 'done': False}, {'response': '', 'done': True}])))
        self.send(tab, 'Before')
        self.settled(tab)
        self.keep_open(window)
        self.send(tab, 'After')
        self.settled(tab)
        self.reply(tab, 'Re: After')
        self.assertEqual(self.task(tab)['status']['state'], rec.COMPLETED)
        self.assertEqual(tab.notice.get_text(), '')
        # The same session, and the earlier response still shown, as before.
        self.assertEqual(self.sessions(), [tab.session_id])
        self.assertEqual([bubble.full_text for bubble in self.bubbles(tab)], ['Re: Before', 'Re: After'])
        entered = threading.Event()

        def stalling(**kwargs):
            yield {'response': 'Stop me', 'done': False}
            entered.set()
            until(kwargs['cancellable'].is_cancelled, message='The response was never stopped')
            raise RequestCancelled()
        with provider_patch('generate', side_effect=stalling):
            self.send(tab, 'Long')
            self.assertTrue(entered.wait(WAIT))
            pump_until(lambda: tab.chat_input.send_button.get_icon_name() == STOP_ICON, timeout=WAIT)
            self.click(tab.chat_input.send_button)
            self.reach(tab, rec.CANCELED)
        self.settled(tab)
        self.reply(tab, 'Stop me')

    def test_keep_open_while_a_response_streams_leaves_it_to_stop_and_a_new_one_to_send(self):
        window, _chat = self.window()
        tab = self.single(window)
        self.stack.enter_context(provider_patch('generate', side_effect=lambda **kwargs: iter([
            {'response': 'Re: ' + kwargs['prompt'], 'done': False}, {'response': '', 'done': True}])))
        self.send(tab, 'Before')
        self.settled(tab)
        entered = threading.Event()

        def stalling(**kwargs):
            yield {'response': 'Streaming', 'done': False}
            entered.set()
            until(kwargs['cancellable'].is_cancelled, message='The response was never stopped')
            raise RequestCancelled()
        with provider_patch('generate', side_effect=stalling):
            self.send(tab, 'Long')
            self.assertTrue(entered.wait(WAIT))
            pump_until(lambda: tab.chat_input.send_button.get_icon_name() == STOP_ICON, timeout=WAIT)
            self.keep_open(window, idle=False)
            # The response still streams, and is the tab's to stop.
            pump_until(lambda: tab.chat_input.send_button.get_icon_name() == STOP_ICON
                       and tab.chat_input.send_button.get_sensitive(), timeout=WAIT)
            self.click(tab.chat_input.send_button)
            self.reach(tab, rec.CANCELED, rec.FAILED)
            self.settled(tab)
        pump_until(lambda: tab.chat_input.send_button.get_icon_name() == SEND_ICON, timeout=WAIT)
        self.assertIsNone(tab.request)
        self.send(tab, 'After')
        self.settled(tab)
        self.assertEqual(self.task(tab)['status']['state'], rec.COMPLETED)
        self.assertEqual([bubble.full_text for bubble in self.bubbles(tab)], ['Re: Before', 'Streaming', 'Re: After'])
        self.assertEqual(self.sessions(), [tab.session_id])

    def test_a_second_send_while_a_response_works_is_refused(self):
        window, _chat = self.window()
        tab = self.single(window)
        entered = threading.Event()

        def stalling(**kwargs):
            yield {'response': 'Working', 'done': False}
            entered.set()
            until(kwargs['cancellable'].is_cancelled, message='The response was never stopped')
            raise RequestCancelled()
        with provider_patch('generate', side_effect=stalling) as generate:
            self.send(tab, 'First')
            self.assertTrue(entered.wait(WAIT))
            pump_until(lambda: tab.request is not None and tab.task_id is not None, timeout=WAIT)
            tab.chat_input.entry.set_sensitive(True)  # even were the entry on: Enter refuses
            self.type(tab, 'Second')
            self.enter(tab)
            self.pump(0.3)
            self.assertEqual(len(self.tasks(tab)), 1)
            self.assertEqual(tab.chat_input.entry.read_draft(), 'Second')
            self.click(tab.chat_input.send_button)  # Stop
            self.reach(tab, rec.CANCELED)
            self.settled(tab)
        self.assertEqual(generate.call_count, 1)


def fetch(url='https://example.org/', name='kit_network'):
    """A call of one of the kit's tools, as a host makes it."""
    return {'function': {'name': name, 'arguments': {'url': url}}}


def look(key='a'):
    return {'function': {'name': 'kit_read', 'arguments': {'key': key}}}


def script(*replies):
    """A host that answers each turn's asking with the next of `replies` (each a host as `answer` makes one), the
    last again and again."""
    left = list(replies)

    def chat(**kwargs):
        return (left.pop(0) if len(left) > 1 else left[0])(**kwargs)
    return chat


def reasoning_alone(**kwargs):
    """A host that thinks and says nothing."""
    yield piece(thinking='Thinking it over.')
    yield done(eval_count=4)


def cut_reasoning(**kwargs):
    """A host that thinks until its length cuts it off, its calls written as text in its reasoning (WP-241)."""
    yield piece(thinking=REPLAYED)
    yield dict(done(eval_count=4096), done_reason='length')


class ToolCase(ViewCase):
    """A chat whose model may call Tureen's tools: the kit's, registered beside the product's before the window is
    made, as tools/list then gives them."""

    def setUp(self):
        self.kit = {tool.name: tool for tool in [*kit_tools(), Resolving()]}
        super().setUp()
        self.runtime.context.tools.register('kit', self.kit.values())
        self.context.directory.apply_tools(self.runtime.engine.list_tools())

    def switch(self, tab, *names):
        for name in names:
            tab.options_panel._tool_switches[name].set_active(True)

    def turn(self, tab, prompt, *replies, names=('kit_network',)):
        """Send `prompt` with Tureen's `names` switched on; the host gives `replies` in order."""
        self.switch(tab, *names)
        self.chat.side_effect = script(*replies)
        self.send(tab, prompt)

    def cards(self, tab, name=None):
        return [card for card in self.drawn(tab, tl.TOOL) if name is None or card.row.fields.get('name') == name]

    def card(self, tab, name, count=1):
        """The cards of calls of `name`, once there are `count`; the first when `count` is 1."""
        pump_until(lambda: len(self.cards(tab, name)) >= count, timeout=WAIT)
        found = self.cards(tab, name)
        return found[0] if count == 1 else found

    def button(self, card, label):
        pump_until(lambda: label in [button.get_label() for button in card.buttons], timeout=WAIT)
        return next(button for button in card.buttons if button.get_label() == label)

    def labels(self, card):
        return [button.get_label() for button in card.buttons]

    def waiting(self, tab):
        """The run waits for approval and its cards may be answered."""
        task = self.reach(tab, rec.AUTH_REQUIRED, rec.INPUT_REQUIRED)
        pump_until(lambda: tab.answers.may_answer(tab.task_id) and tab.task_id in tab.answers.generations,
                   timeout=WAIT)
        return task

    def state(self, card, word):
        pump_until(lambda: card.state.get_text() == word, timeout=WAIT)

    def answers(self, tab):
        """What each resume of the tab's newest run answered: {interrupt id: payload}, a stretch each."""
        tree = self.stored(tab.session_id)[-1]
        return [{entry['interruptId']: entry.get('payload') for entry in stretch['fields'].get('resume') or ()}
                for stretch in tree['children'] if stretch['fields'].get('resume')]

    def interrupts(self, tab):
        """The questions the newest run asks now, in order: id and option ids."""
        tree = self.stored(tab.session_id)[-1]
        return [(item['fields']['interruptId'], [option['optionId'] for option in item['fields']['options'] or ()])
                for item in tree['children'][-1]['children'] if item['kind'] == rd.INTERRUPT]

    def notes(self, tab):
        """The notes shown under the rows of the turn, by row: {row id: words}."""
        found = {}
        for kind in (tl.ASSISTANT, tl.TOOL, tl.INTERRUPT):
            for widget in self.drawn(tab, kind):
                if widget.note is not None and widget.note.get_visible():
                    found[widget.row.id] = widget.note.get_text()
        return found

    def lose(self, tab, task_id):
        """The connection to the run lost, as the client says of a socket gone: its follower cut off."""
        follower = tab.timeline._followers[task_id]
        follower._closed({'requestId': follower.subscription, 'reason': LOST})
        pump_until(lambda: not tab.timeline.followed(task_id), timeout=WAIT)

    def gone(self, card):
        """No live buttons: none shown, or none pressable."""
        pump_until(lambda: not card.actions.get_visible() or not any(b.get_sensitive() for b in card.buttons),
                   timeout=WAIT)
        self.assertFalse(card.spinner.get_visible())


class Resolving(KitTool):
    """A `network` call by a host name, as `fetch_url`'s: asked about by its name, then, once allowed, the name is
    found to be on this computer, which is asked about again (its confirmed risk is always-ask)."""
    name, title, risk_class, kind = 'kit_resolve', 'Resolve', NETWORK, None
    description = 'Visit a page by a name that resolves.'
    input_schema = {'type': 'object', 'properties': {'url': {'type': 'string'}}, 'required': ['url'],
                    'additionalProperties': False}

    def risk(self, args, ctx):
        return Risk(NETWORK, site=urlsplit(args['url']).hostname)

    def confirm(self, args, ctx, risk):
        return Risk(NETWORK, always_ask=True, site=urlsplit(args['url']).hostname)


class Toolless(OllamaProvider):
    """A host whose models cannot call tools."""
    kind = 'toolless'
    capabilities = Capabilities()


ALLOW = [_('Allow Once'), _('Allow for This Run'), _('Always Allow'), _('No'), _('Never Allow')]


class ToolSwitchTests(ToolCase):
    """The switches of Tureen's tools in the options panel, with no database behind the window."""

    def titles(self, tab):
        return [row.get_title() for row in tab.options_panel._tool_switches.values()]

    def test_each_tool_has_a_switch_off_by_default_and_the_names_switched_on_are_sent(self):
        window, tab = self.window()
        panel = tab.options_panel
        listed = self.runtime.engine.list_tools()['tools']
        self.assertEqual(self.titles(tab), [tool['title'] for tool in listed])
        self.assertIn('Look', self.titles(tab))
        self.assertFalse(any(row.get_active() for row in panel._tool_switches.values()))
        self.assertTrue(panel.tureen_tools_heading.get_visible() and panel.tureen_tools_list.get_visible())
        self.assertEqual(panel._tool_switches['kit_read'].get_tooltip_text(), 'Read a value by its key.')
        self.assertFalse(panel._tool_switches['kit_read'].get_use_markup())
        self.assertEqual(panel.tools_check.get_label(), _('Use Manual Tools'))
        total = len(listed) + 1  # with Manual Tools
        self.assertEqual(self.tools_title(tab), f'Tools: 0/{total}')
        self.switch(tab, 'kit_network')
        self.assertEqual(self.tools_title(tab), f'Tools: 1/{total}')
        self.switch(tab, 'kit_read')
        self.tools(tab)
        self.assertEqual(self.tools_title(tab), f'Tools: 3/{total}')
        # The estimate counts their definitions.
        seen = []
        tab.editor.estimate = lambda prompt, wire: seen.append(wire)
        tab.editor.show_page('context')
        tab.editor.update_context()
        self.assertIn('"kit_read"', seen[-1].tools)
        self.assertIn('Read a value by its key.', seen[-1].tools)
        self.assertIn('get_weather', seen[-1].tools)
        panel.tools_check.set_active(False)
        self.chat.side_effect = answer('Fine.')
        self.send(tab, 'With tools')
        self.settled(tab)
        record = self.stored(tab.session_id)[-1]['fields']['request']
        # In the list's order, whatever order they were switched on in.
        self.assertEqual(record['toolNames'], ['kit_read', 'kit_network'])
        self.assertEqual(chat_run.tool_names_of(record), tab.options_panel.tool_names())

    def test_the_draft_keeps_the_switches_and_a_name_not_registered_is_dropped(self):
        window, tab = self.window()
        self.switch(tab, 'kit_read')
        self.type(tab, 'Unsent with a tool')
        self.assertEqual(tab.read_draft()['settings']['panel']['tool_names'], ['kit_read'])
        draft_id = tab.draft.id
        self.close_tab(tab)
        pump_until(lambda: draft_id in window.draft_rows, timeout=WAIT)
        window.activate_action('win.draft_open', GLib.Variant('s', draft_id))
        pump_until(lambda: any(t.draft.id == draft_id for t in window.tabs()), timeout=WAIT)
        opened = next(t for t in window.tabs() if t.draft.id == draft_id)
        self.tabs.append(opened)
        test_ui.wait_for_model(opened)
        self.assertEqual(opened.options_panel.tool_names(), ['kit_read'])
        self.assertTrue(opened.options_panel._tool_switches['kit_read'].get_active())
        # A draft naming a tool no longer registered: the name is dropped, silently, and never sent.
        draft = opened.read_draft()
        draft['settings']['panel']['tool_names'] = ['gone', 'kit_network']
        opened.draft.restoring = True
        opened.editor.restore_draft(draft)
        opened.draft.restoring = False
        self.assertEqual(opened.options_panel.tool_names(), ['kit_network'])
        self.chat.side_effect = answer('Fine.')
        self.click(opened.chat_input.send_button)
        self.settled(opened)
        self.assertEqual(self.stored(opened.session_id)[-1]['fields']['request']['toolNames'], ['kit_network'])
        self.assertEqual(opened.error, '')

    def test_a_reopened_session_shows_what_its_last_turn_had_switched_on(self):
        window, tab = self.window()
        self.turn(tab, 'Look', answer('Seen.'), names=('kit_read', 'kit_network'))
        self.settled(tab)
        session = tab.session_id
        self.close_tab(tab)
        pump_until(lambda: store_reads.settled(self.storage))
        again = self.reopen(window, session)
        self.settled(again)
        pump_until(lambda: again.options_panel.tool_names() == ['kit_read', 'kit_network'], timeout=WAIT)
        self.assertFalse(again.options_panel._tool_switches['kit_site'].get_active())
        # A turn sent without them: reopened, none is on.
        for row in again.options_panel._tool_switches.values():
            row.set_active(False)
        self.chat.side_effect = answer('Plain.')
        self.send(again, 'No tools')
        self.settled(again)
        self.assertNotIn('toolNames', self.stored(session)[-1]['fields']['request'])
        self.close_tab(again)
        third = self.reopen(window, session)
        self.settled(third)
        self.assertEqual(third.options_panel.tool_names(), [])

    def test_a_host_that_cannot_call_tools_greys_the_list_and_none_is_sent(self):
        self.stack.enter_context(patch.dict(PROVIDERS, {'toolless': Toolless}))
        host = self.storage.save_host('Toolless', 'http://localhost:11434', provider='toolless')
        window, tab = self.window()
        panel = tab.options_panel
        pump_until(lambda: any(h['id'] == host['id'] for h in panel.host_list), timeout=WAIT)
        self.assertTrue(panel.tureen_tools_list.get_sensitive())
        panel.host_dropdown.set_selected(next(i for i, h in enumerate(panel.host_list) if h['id'] == host['id']))
        test_ui.wait_for_model(tab)
        pump_until(lambda: not panel.tureen_tools_list.get_sensitive(), timeout=WAIT)
        self.assertFalse(panel.tools_check.get_sensitive())
        self.switch(tab, 'kit_read')  # as a draft written for another model would have it
        self.assertEqual(panel.tool_names(), [])
        self.assertEqual(self.tools_title(tab).split('/')[0], 'Tools: 0')
        self.chat.side_effect = answer('Plain.')
        self.send(tab, 'No tools here')
        self.settled(tab)
        session = tab.session_id
        self.assertNotIn('toolNames', self.stored(session)[-1]['fields']['request'])
        # Held, not sent: the switch comes back on with the session, greyed while its host cannot call tools.
        self.close_tab(tab)
        again = self.reopen(window, session)
        self.settled(again)
        pump_until(lambda: again.options_panel._tool_switches['kit_read'].get_active(), timeout=WAIT)
        self.assertEqual(again.options_panel.tool_names(), [])
        self.assertFalse(again.options_panel.tureen_tools_list.get_sensitive())

    def test_a_list_not_read_when_the_tab_opens_comes_when_it_is_and_drops_what_it_lacks(self):
        directory = self.context.directory
        with patch.object(self.runtime.engine, 'list_tools', side_effect=OSError('not yet')), \
                patch.object(directory, 'reload_tools') as reload:
            window, tab = self.window()
        reload.assert_called()
        panel = tab.options_panel
        self.assertFalse(panel.tureen_tools_list.get_visible())
        panel.set_tool_names(['kit_read', 'gone'])  # a draft's, or a turn's, before the list is read
        self.assertEqual(panel._tool_names, ['kit_read', 'gone'])
        directory.reload_tools()
        pump_until(lambda: panel.tureen_tools_list.get_visible(), timeout=WAIT)
        self.assertEqual(panel.tool_names(), ['kit_read'])
        self.assertTrue(panel._tool_switches['kit_read'].get_active())
        self.assertEqual(self.tools_title(tab).split('/')[0], 'Tools: 1')
        self.assertFalse(tab.draft.dirty, 'the list coming is no edit')

    def test_the_switches_stay_usable_in_a_narrow_window(self):
        window, tab = self.window()
        window.set_default_size(360, 800)
        rows = list(tab.options_panel._tool_switches.values())
        pump_until(lambda: all(row.get_mapped() for row in rows[:3]) and window.get_width() <= 400, timeout=WAIT)
        for row in rows[:3]:
            found, box = row.compute_bounds(window)
            self.assertTrue(found)
            self.assertLessEqual(box.get_x() + box.get_width(), window.get_width() + 1)
        self.switch(tab, 'kit_read')
        self.assertEqual(tab.options_panel.tool_names(), ['kit_read'])


class RoleQuestionTests(ToolCase):
    """A call whose role has no model asks which in the chat, on the approval card's large form with its picker;
    with no database behind the window."""

    def setUp(self):
        super().setUp()
        self.roled = Roled()
        self.runtime.context.tools.register('roles', [self.roled])
        self.context.directory.apply_tools(self.runtime.engine.list_tools())

    def test_the_model_chosen_is_used_for_the_run_and_said_once_answered(self):
        window, tab = self.window()
        host = self.storage.get_all_hosts()[0]
        self.turn(tab, 'Write it', calls({'function': {'name': 'kit_roled', 'arguments': {}}}), answer('Written.'),
                  names=('kit_roled',))
        self.waiting(tab)
        pump_until(lambda: self.shown(tab, tl.INTERRUPT), timeout=WAIT)
        row, = self.drawn(tab, tl.INTERRUPT)
        asked = row.large
        pump_until(lambda: asked is not None and asked.role_picker is not None, timeout=WAIT)
        self.assertFalse(row.card.get_visible())
        self.assertEqual((asked.kind.get_text(), asked.title.get_text()), (_('Model needed'), 'Roled'))
        self.assertEqual(asked.facts.get_text(), _('Role: {0}').format('writer'))
        picker = asked.role_picker
        pump_until(lambda: host['name'] in [picker.hosts.get_model().get_string(i)
                                            for i in range(picker.hosts.get_model().get_n_items())], timeout=WAIT)
        picker.hosts.set_selected(1)
        pump_until(lambda: picker.models.get_model().get_n_items() == 2, timeout=WAIT)
        picker.models.set_selected(1)
        self.click(asked.use_button)
        self.reach(tab, rec.COMPLETED)
        self.reply(tab, 'Written.')
        self.assertEqual(self.roled.models, [(host['id'], 'test')])
        self.assertEqual(list(self.answers(tab)[0].values()), [{'hostId': host['id'], 'model': 'test',
                                                                 'remember': 'run'}])


    def test_for_this_session_keeps_the_model_in_the_session_s_settings(self):
        window, tab = self.window()
        host = self.storage.get_all_hosts()[0]
        self.turn(tab, 'Write it', calls({'function': {'name': 'kit_roled', 'arguments': {}}}), answer('Written.'),
                  names=('kit_roled',))
        self.waiting(tab)
        pump_until(lambda: self.shown(tab, tl.INTERRUPT), timeout=WAIT)
        row, = self.drawn(tab, tl.INTERRUPT)
        asked = row.large
        pump_until(lambda: asked is not None and asked.role_picker is not None, timeout=WAIT)
        picker = asked.role_picker
        pump_until(lambda: picker.hosts.get_model().get_n_items() > 1, timeout=WAIT)
        picker.hosts.set_selected(1)
        pump_until(lambda: picker.models.get_model().get_n_items() == 2, timeout=WAIT)
        picker.models.set_selected(1)
        pump_until(lambda: asked.for_session.get_mapped() and asked.for_session.get_sensitive(), timeout=WAIT)
        asked.for_session.activate()
        self.click(asked.use_button)
        self.reach(tab, rec.COMPLETED)
        self.reply(tab, 'Written.')
        self.assertEqual(list(self.answers(tab)[0].values()), [{'hostId': host['id'], 'model': 'test',
                                                                 'remember': 'session'}])
        self.assertEqual(self.runtime.engine.get_session({'contextId': tab.session_id})['settings']['roles'],
                         {'writer': {'hostId': host['id'], 'model': 'test'}})


class ToolCardTests(ToolCase):
    """A call of Tureen's tools in the chat: one line, its approval's buttons on it, every way it ends; with no
    database behind the window."""

    def test_allow_once_runs_the_call_and_the_card_says_done(self):
        window, tab = self.window()
        self.turn(tab, 'Fetch it', calls(fetch()), answer('Fetched.'))
        self.waiting(tab)
        card = self.card(tab, 'kit_network')
        self.assertEqual((card.name.get_text(), card.state.get_text()), ('Fetch', _('Waiting for approval')))
        self.assertEqual(card.question.get_text(), _('Allow {0} to run?').format('Fetch'))
        (interrupt_id, options), = self.interrupts(tab)
        self.assertEqual(self.labels(card), ALLOW)
        self.assertEqual(len(options), len(ALLOW))
        self.assertEqual([b.has_css_class('destructive-action') for b in card.buttons], [False] * 3 + [True] * 2)
        self.assertFalse(any(b.has_css_class('suggested-action') or b.has_focus() for b in card.buttons))
        # What it would do, in view while it asks.
        self.assertEqual((card.arguments.get_text(), card.arguments.get_visible()), ('url: https://example.org/', True))
        self.assertEqual(self.shown(tab, tl.INTERRUPT), [], 'the approval is on the card, not drawn twice')
        self.assertEqual(tab.chat_input.send_button.get_icon_name(), STOP_ICON, 'Send is Stop while it waits')
        self.click(self.button(card, _('Allow Once')))
        self.reach(tab, rec.COMPLETED)
        self.reply(tab, 'Fetched.')
        self.assertEqual(self.answers(tab), [{interrupt_id: {'optionId': 'allow_once'}}])
        self.state(card, _('Done'))
        self.gone(card)
        self.assertEqual(self.kit['kit_network'].calls, [{'url': 'https://example.org/'}])
        self.assertFalse(card.arguments.get_visible())
        # Its arguments and result open, as the model wrote and read them.
        card.expander.set_expanded(True)
        shown = texts(card.result)
        self.assertEqual(shown[:2], [_('Arguments'), '{\n  "url": "https://example.org/"\n}'])
        self.assertTrue(any('kit_network' in text for text in shown))
        self.assertEqual(len(self.cards(tab)), 1)
        # The reply that only made the call has no bubble of its own: the card is it.
        self.assertEqual(len(self.shown(tab, tl.ASSISTANT)), 1)

    def test_what_was_put_in_for_a_handle_stands_on_the_card_and_opens_the_stored_text(self):
        self.runtime.context.tools.register('keep', [Keep()])
        self.context.directory.apply_tools(self.runtime.engine.list_tools())
        window, tab = self.window()
        keep = {'function': {'name': 'kit_store', 'arguments': {'kind': 'text', 'text': 'https://example.org/'}}}
        self.turn(tab, 'Fetch it', calls(keep), calls(fetch('{{text#1}}')), answer('Fetched.'),
                  names=('kit_store', 'kit_network'))
        self.waiting(tab)
        card = self.card(tab, 'kit_network')
        said = [_('Puts in {0} ({1})').format('text#1', '20 characters')]
        pump_until(lambda: card.put_in.get_mapped() and card.put_in.texts() == said, timeout=WAIT)
        self.assertIs(card.put_in.get_next_sibling(), card.arguments)
        # One that is gone opens nothing, and says so in the log alone.
        with patch.object(chat_view, 'read_image', side_effect=KeyError('gone')), \
                self.assertLogs('src.widgets.tool_view', 'WARNING') as logged:
            self.click(card.put_in.lines[0])
            pump_until(lambda: logged.records, timeout=WAIT)
        self.assertIsNone(tab.stored_dialog)
        self.click(self.button(card, _('Allow Once')))
        self.reach(tab, rec.COMPLETED)
        self.reply(tab, 'Fetched.')
        self.state(card, _('Done'))
        self.assertEqual(card.put_in.texts(), said)  # of its result now
        self.click(card.put_in.lines[0])
        pump_until(lambda: tab.stored_dialog is not None and tab.stored_dialog.loaded, timeout=WAIT)
        self.assertEqual(tab.stored_dialog.text, 'https://example.org/')
        tab.stored_dialog.force_close()

    def test_the_card_may_be_answered_before_the_generation_is_read_and_the_answer_is_held(self):
        # The chat answers through the shared code (WP-222), as the Agents tab and the Activity window do: its card
        # may be pressed once the run waits, and an answer given before the run's generation is read is sent then.
        window, tab = self.window()
        call = tab.answers.call

        def slow(work, then=None):  # the run's generation comes back a while after it is asked for
            call(work, None if then is None else lambda result, error: GLib.timeout_add(
                1000, lambda *_: then(result, error) and False))
        tab.answers.call = slow
        self.turn(tab, 'Fetch it', calls(fetch()), answer('Fetched.'))
        self.reach(tab, rec.AUTH_REQUIRED)
        card = self.card(tab, 'kit_network')
        pump_until(lambda: card.buttons and all(button.get_sensitive() for button in card.buttons), timeout=WAIT)
        self.assertNotIn(tab.task_id, tab.answers.generations)  # still being read
        self.click(self.button(card, _('Allow Once')))
        self.reach(tab, rec.COMPLETED)
        self.reply(tab, 'Fetched.')
        self.state(card, _('Done'))
        self.assertEqual(len(self.kit['kit_network'].calls), 1)
        self.assertEqual(tab.error, '')

    def test_allow_for_this_run_lets_its_next_call_run_unasked(self):
        window, tab = self.window()
        self.turn(tab, 'Fetch twice', calls(fetch()), calls(fetch('https://example.org/2')), answer('Both.'))
        self.waiting(tab)
        self.click(self.button(self.card(tab, 'kit_network'), _('Allow for This Run')))
        self.reach(tab, rec.COMPLETED)
        (interrupt_id, _options), = [(key, None) for key in self.answers(tab)[0]]
        self.assertEqual(self.answers(tab), [{interrupt_id: {'optionId': 'allow_run'}}])
        first, second = self.card(tab, 'kit_network', 2)
        self.state(first, _('Done'))
        self.state(second, _('Done'))
        self.assertEqual(len(self.kit['kit_network'].calls), 2)
        self.assertEqual(self.storage.db.rules.rules(), [])

    def test_always_allow_writes_a_rule_and_no_refuses_the_call(self):
        window, tab = self.window()
        self.turn(tab, 'Fetch it', calls(fetch()), answer('Fetched.'))
        self.waiting(tab)
        self.click(self.button(self.card(tab, 'kit_network'), _('Always Allow')))
        self.reach(tab, rec.COMPLETED)
        self.assertEqual(list(self.answers(tab)[0].values()), [{'optionId': 'allow_always'}])
        self.state(self.card(tab, 'kit_network'), _('Done'))
        rule, = self.storage.db.rules.rules()
        self.assertEqual((rule['tool'], rule['effect']), ('kit_network', 'allow'))
        self.storage.db.rules.remove(rule['id'])
        # No: the call is refused, and the model reads that.
        self.chat.side_effect = script(calls(fetch('https://example.org/no')), answer('As you wish.'))
        self.send(tab, 'Fetch another')
        self.waiting(tab)
        card = self.card(tab, 'kit_network', 2)[-1]
        pump_until(lambda: card.buttons, timeout=WAIT)
        self.click(self.button(card, _('No')))
        self.reach(tab, rec.COMPLETED)
        self.assertEqual(list(self.answers(tab)[0].values()), [{'optionId': 'reject_once'}])
        self.state(card, _('Refused'))
        self.gone(card)
        self.assertEqual(len(self.kit['kit_network'].calls), 1)
        self.assertEqual(self.given()[-1]['role'], 'tool')
        self.assertEqual(self.storage.db.rules.rules(), [])

    def test_stop_while_a_call_waits_ends_the_turn_and_the_card_says_cancelled(self):
        window, tab = self.window()
        self.turn(tab, 'Fetch it', calls(fetch()), answer('Never.'))
        self.waiting(tab)
        card = self.card(tab, 'kit_network')
        self.click(tab.chat_input.send_button)  # Stop
        self.reach(tab, rec.CANCELED)
        self.settled(tab)
        self.state(card, _('Cancelled'))
        self.gone(card)
        self.assertEqual(self.kit['kit_network'].calls, [])
        # The stop abandoned the question (the engine's own resume, cancelled), which is answering nothing.
        self.assertEqual([list(answered.values()) for answered in self.answers(tab)], [[None]])

    def test_two_approvals_in_one_reply_are_answered_together_and_a_choice_can_be_changed(self):
        window, tab = self.window()
        self.turn(tab, 'Fetch both', calls(fetch('https://example.org/a'), fetch('https://example.org/b')),
                  answer('Both seen.'))
        task = self.waiting(tab)
        first, second = self.card(tab, 'kit_network', 2)
        self.assertEqual((self.labels(first), self.labels(second)), (ALLOW, ALLOW))
        asked = self.interrupts(tab)
        self.assertEqual(len(asked), 2)
        buttons = list(first.buttons)
        self.click(self.button(first, _('Allow Once')))
        # Kept for the second: the choice marked and said, every button where it was and pressable, nothing sent.
        pump_until(lambda: first.chosen.get_visible() and all(b.get_sensitive() for b in first.buttons), timeout=WAIT)
        self.assertEqual(first.chosen.get_text(),
                         _('Chosen: {0}. Sent once every question here is answered.').format(_('Allow Once')))
        self.assertEqual(first.buttons, buttons)
        self.assertTrue(first.actions.get_visible())
        self.assertEqual([b.has_css_class('timeline-chosen') for b in first.buttons], [True] + [False] * 4)
        self.assertEqual(first.state.get_text(), _('Waiting for approval'))
        self.assertEqual(self.answers(tab), [])
        self.assertEqual(self.task(tab)['generation'], task['generation'])
        # Changed: the later choice is the one kept.
        self.click(self.button(first, _('No')))
        pump_until(lambda: first.buttons[3].has_css_class('timeline-chosen')
                   and all(b.get_sensitive() for b in first.buttons), timeout=WAIT)
        self.assertEqual(first.chosen.get_text(),
                         _('Chosen: {0}. Sent once every question here is answered.').format(_('No')))
        self.assertFalse(first.buttons[0].has_css_class('timeline-chosen'))
        self.assertEqual(self.answers(tab), [])
        self.assertTrue(all(button.get_sensitive() for button in second.buttons))
        self.click(self.button(second, _('Allow Once')))
        self.reach(tab, rec.COMPLETED)
        self.assertEqual(self.answers(tab), [{asked[0][0]: {'optionId': 'reject_once'},
                                              asked[1][0]: {'optionId': 'allow_once'}}])
        self.state(first, _('Refused'))
        self.state(second, _('Done'))
        self.assertEqual(self.kit['kit_network'].calls, [{'url': 'https://example.org/b'}])
        self.assertFalse(first.chosen.get_visible())

    def test_an_always_ask_call_offers_once_or_no_and_says_the_address_is_local(self):
        window, tab = self.window()
        self.turn(tab, 'Visit it', calls(fetch('http://127.0.0.1:8080/', 'kit_site')), answer('Visited.'),
                  names=('kit_site',))
        self.waiting(tab)
        card = self.card(tab, 'kit_site')
        self.assertEqual(card.question.get_text(), _('Allow {0} to reach {1}? This address is on this computer or '
                                                     'your local network.').format('Visit', '127.0.0.1'))
        self.assertEqual(self.labels(card), [_('Allow Once'), _('No')])
        self.click(self.button(card, _('Allow Once')))
        self.reach(tab, rec.COMPLETED)
        self.assertEqual(list(self.answers(tab)[0].values()), [{'optionId': 'allow_once'}])
        self.state(card, _('Done'))

    def limited(self, tab, prompt):
        self.storage.db.settings.set('limits.max_tool_calls', 1)
        self.turn(tab, prompt, calls(look('a'), look('b')), answer('Both.'), names=('kit_read',))
        self.waiting(tab)
        pump_until(lambda: self.shown(tab, tl.INTERRUPT), timeout=WAIT)
        question, = self.drawn(tab, tl.INTERRUPT)
        self.assertEqual(question.title.get_text(), _('Limit reached'))
        self.assertEqual([button.get_label() for button in question.buttons], [_('Allow More'), _('Finish Here')])
        return question

    def test_the_limit_question_is_its_own_line_and_allow_more_runs_the_rest(self):
        window, tab = self.window()
        question = self.limited(tab, 'Look twice')
        self.assertIn('1', question.message.get_text())
        first, second = self.card(tab, 'kit_read', 2)
        self.state(first, _('Done'))
        self.assertEqual(second.buttons, [])
        self.click(question.buttons[0])
        self.reach(tab, rec.COMPLETED)
        self.assertEqual(list(self.answers(tab)[0].values()), [{'optionId': 'limit_raise'}])
        self.state(second, _('Done'))
        pump_until(lambda: question.answered.get_text() == _('Answered: {0}').format(_('Allow More')), timeout=WAIT)
        self.assertFalse(question.actions.get_visible())
        self.assertEqual(len(self.kit['kit_read'].calls), 2)

    def test_finish_here_leaves_the_rest_not_run_and_the_turn_says_so(self):
        window, tab = self.window()
        question = self.limited(tab, 'Look twice')
        self.click(question.buttons[1])
        self.reach(tab, rec.COMPLETED)
        self.assertEqual(list(self.answers(tab)[0].values()), [{'optionId': 'limit_finish'}])
        first, second = self.card(tab, 'kit_read', 2)
        self.state(second, _('Not run'))
        pump_until(lambda: question.answered.get_text() == _('Answered: {0}').format(_('Finish Here')), timeout=WAIT)
        # The turn's note would only say again the title of the question right above where it would stand.
        self.assertEqual(self.notes(tab), {})
        self.assertEqual(len(self.kit['kit_read'].calls), 1)

    def test_a_mixed_round_draws_each_call_once(self):
        window, tab = self.window()
        self.tools(tab)
        self.turn(tab, 'Look and weather', calls(look(), call('Leeds')), answer('Both.'), names=('kit_read',))
        self.reach(tab, rec.INPUT_REQUIRED)
        self.settled(tab)
        card = self.card(tab, 'kit_read')
        self.state(card, _('Done'))
        self.assertEqual([c.row.fields['name'] for c in self.cards(tab)], ['kit_read'])
        reply = self.drawn(tab, tl.ASSISTANT)[-1]
        pump_until(lambda: reply.round_view is not None, timeout=WAIT)
        self.assertEqual([made['function']['name'] for made in reply.said()['round']['calls']], ['get_weather'])
        self.assertTrue(tab._round_waits)
        self.assertEqual(tab.chat_input.send_button.get_icon_name(), SEND_ICON, 'a round waits, as before')
        self.assertEqual(self.shown(tab, tl.INTERRUPT), [])

    def test_the_round_limit_note_stands_after_the_turn_s_last_row(self):
        window, tab = self.window()
        self.storage.db.settings.set('limits.chat_tool_rounds', 1)
        self.turn(tab, 'Look again and again', calls(look('a')), calls(look('b')), answer('Never.'),
                  names=('kit_read',))
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        first, second = self.card(tab, 'kit_read', 2)
        self.state(first, _('Done'))
        self.state(second, _('Not run'))
        # Under the card it explains, the turn's last row; the replies of calls alone have no bubble.
        pump_until(lambda: self.notes(tab) == {second.row.id: chat_run.round_limit_note(1)}, timeout=WAIT)
        self.assertEqual(self.shown(tab, tl.ASSISTANT), [])
        self.assertEqual(tab.timeline.rows()[-1][0], second.row.id)

    def test_an_empty_reply_of_reasoning_alone_asked_again_is_hidden(self):
        window, tab = self.window()
        self.turn(tab, 'Think', reasoning_alone, answer('Said at last.'), names=('kit_read',))
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        self.reply(tab, 'Said at last.')
        replies = [row_id for row_id, kind in tab.timeline.rows() if kind == tl.ASSISTANT]
        stored = [item for stretch in self.stored(tab.session_id)[-1]['children'] for item in stretch['children']
                  if item['kind'] == rd.MESSAGE and item['fields']['role'] == 'assistant']
        self.assertEqual(len(stored), 2)
        self.assertEqual(len(replies), 1)
        self.assertEqual(self.chat.call_count, 2)

    def test_a_call_that_fails_says_failed(self):
        window, tab = self.window()
        self.turn(tab, 'Fail', calls({'function': {'name': 'kit_raise', 'arguments': {}}}), answer('It failed.'),
                  names=('kit_raise',))
        self.reach(tab, rec.COMPLETED)
        card = self.card(tab, 'kit_raise')
        self.state(card, _('Failed'))
        card.expander.set_expanded(True)
        self.assertTrue(any('failed on purpose' in text for text in texts(card.result)))

    def test_an_answer_another_client_gave_first_shows_what_stands(self):
        window, tab = self.window()
        self.turn(tab, 'Fetch it', calls(fetch()), answer('Fetched.'))
        task = self.waiting(tab)
        card = self.card(tab, 'kit_network')
        # The run moved on since the tab read it: the answer is refused, read again, and can be given.
        stale = tab.answers.generations[task['id']]
        tab.answers.generations[task['id']] = int(stale) - 1
        self.click(self.button(card, _('No')))
        pump_until(lambda: tab.error == _('This question has already been answered.'), timeout=WAIT)
        pump_until(lambda: tab.answers.generations.get(task['id']) == int(stale), timeout=WAIT)
        self.assertEqual(self.task(tab)['status']['state'], rec.AUTH_REQUIRED)
        pump_until(lambda: all(button.get_sensitive() for button in card.buttons), timeout=WAIT)
        # Another client answers first: the card shows what follows, with no buttons.
        (interrupt_id, _options), = self.interrupts(tab)
        self.runtime.engine.send(chat_run.search_answer_params(task['id'], interrupt_id, 'allow_once', stale))
        self.reach(tab, rec.COMPLETED)
        self.state(card, _('Done'))
        self.gone(card)
        self.assertEqual(self.answers(tab), [{interrupt_id: {'optionId': 'allow_once'}}])

    def test_a_question_nobody_answered_ends_the_turn_and_says_so(self):
        window, tab = self.window()
        self.turn(tab, 'Fetch it', calls(fetch()), answer('Never.'))
        task = self.waiting(tab)
        card = self.card(tab, 'kit_network')
        (interrupt_id, _options), = self.interrupts(tab)
        # As an expired question is: walked away from.
        self.runtime.engine.send(rec.send_params(rec.resume_message('away', task['id'], [
            ev.resume_entry(interrupt_id, ev.CANCELLED)]), if_generation_match=int(task['generation'])))
        self.reach(tab, rec.COMPLETED)
        self.state(card, _('Not answered'))
        self.gone(card)
        pump_until(lambda: self.notes(tab) == {card.row.id: _('Stopped: a question about a tool call was not answered.')},
                   timeout=WAIT)

    def test_the_daemon_gone_leaves_no_live_buttons_and_attached_again_they_answer(self):
        window, tab = self.window()
        self.turn(tab, 'Fetch it', calls(fetch()), answer('Fetched.'))
        task = self.waiting(tab)
        card = self.card(tab, 'kit_network')
        self.lose(tab, task['id'])
        self.gone(card)
        self.assertEqual(card.state.get_text(), _('Waiting for approval'))
        # Meanwhile the run may have moved on: attached again, its generation is read again before a press.
        tab.answers.generations[task['id']] = int(task['generation']) - 1
        tab.rejoin()
        pump_until(lambda: tab.timeline.followed(task['id'])
                   and tab.answers.generations.get(task['id']) == int(task['generation']), timeout=WAIT)
        self.click(self.button(card, _('Allow Once')))
        self.reach(tab, rec.COMPLETED)
        self.state(card, _('Done'))
        self.assertEqual(tab.error, '')

    def test_quitting_or_closing_leaves_no_live_buttons_and_reopened_the_card_has_them(self):
        window, tab = self.window()
        self.turn(tab, 'Fetch it', calls(fetch()), answer('Fetched.'))
        task = self.waiting(tab)
        card = self.card(tab, 'kit_network')
        tab.prepare_shutdown()
        self.gone(card)
        tab.cancel_shutdown()
        pump_until(lambda: all(button.get_sensitive() for button in card.buttons), timeout=WAIT)
        session = tab.session_id
        self.close_tab(tab)
        self.assertEqual(self.runtime.engine.get_task({'id': task['id']})['status']['state'], rec.AUTH_REQUIRED)
        again = self.reopen(window, session)
        card = self.card(again, 'kit_network')
        self.assertEqual(self.labels(card), ALLOW)
        self.click(self.button(card, _('Allow Once')))
        self.reach(again, rec.COMPLETED)
        self.state(card, _('Done'))
        self.assertEqual(self.kit['kit_network'].calls, [{'url': 'https://example.org/'}])

    def test_a_call_running_shows_a_spinner_and_a_stop_ends_it(self):
        window, tab = self.window()
        self.turn(tab, 'Wait', calls({'function': {'name': 'kit_wait', 'arguments': {}}}), answer('Waited.'),
                  names=('kit_wait',))
        self.assertTrue(self.kit['kit_wait'].reached.wait(WAIT))
        card = self.card(tab, 'kit_wait')
        pump_until(lambda: card.spinner.get_visible() and card.state.get_text() == _('Running'), timeout=WAIT)
        self.click(tab.chat_input.send_button)  # Stop
        self.reach(tab, rec.CANCELED)
        self.settled(tab)
        pump_until(lambda: card.state.get_text() in (_('Cancelled'), _('Stopped')), timeout=WAIT)
        self.gone(card)

    def test_the_card_shows_the_whole_address_asked_for_and_cuts_a_huge_argument_harmlessly(self):
        window, tab = self.window()
        address = 'https://example.org/a/b?q=1&r=two'
        huge = 'https://example.org/' + 'x' * 5000 + '\u202e\x1b[31m'
        self.turn(tab, 'Fetch them', calls(fetch(address), fetch(huge)), answer('Fetched.'))
        self.waiting(tab)
        first, second = self.card(tab, 'kit_network', 2)
        self.assertEqual(first.arguments.get_text(), 'url: ' + address)
        self.assertFalse(first.whole.get_visible())
        shown = second.arguments.get_text()
        self.assertLessEqual(len(shown), tl.ARGUMENTS_CHARS + 1)
        self.assertTrue(shown.endswith('…'))
        self.assertTrue(second.whole.get_visible())
        whole = second.whole.get_child().get_text()
        self.assertIn('x' * 5000, whole)
        self.assertNotIn('\u202e', whole)
        self.assertNotIn('\x1b', whole)
        self.assertIn('\ufffd', whole)
        self.assertFalse(second.arguments.get_use_markup())

    def test_a_question_asked_again_on_the_same_card_once_allowed_has_its_own_words_and_answers(self):
        window, tab = self.window()
        self.turn(tab, 'Resolve it', calls(fetch('https://printer.example/', 'kit_resolve')), answer('Resolved.'),
                  names=('kit_resolve',))
        self.waiting(tab)
        card = self.card(tab, 'kit_resolve')
        self.assertEqual(card.question.get_text(), _('Allow {0} to reach {1}?').format('Resolve', 'printer.example'))
        self.click(self.button(card, _('Allow Once')))
        # Allowed, the name proves local: asked again at once, on the same card, with its own words and two buttons.
        local = _('Allow {0} to reach {1}? This address is on this computer or your local network.').format(
            'Resolve', 'printer.example')
        pump_until(lambda: card.question.get_text() == local and self.labels(card) == [_('Allow Once'), _('No')]
                   and all(button.get_sensitive() for button in card.buttons), timeout=WAIT)
        self.click(self.button(card, _('Allow Once')))
        self.reach(tab, rec.COMPLETED)
        self.state(card, _('Done'))
        self.assertEqual(self.kit['kit_resolve'].calls, [{'url': 'https://printer.example/'}])
        self.assertEqual(len(self.answers(tab)), 2)
        self.assertEqual(tab.error, '')

    def test_an_answer_that_fails_leaves_the_buttons_to_press_again(self):
        window, tab = self.window()
        self.turn(tab, 'Fetch it', calls(fetch()), answer('Fetched.'))
        self.waiting(tab)
        card = self.card(tab, 'kit_network')
        real, tries = self.runtime.engine.send, []

        def send(params):
            tries.append(params)
            if len(tries) == 1:
                raise TimeoutError('The engine did not answer in time (a test)')
            return real(params)
        with patch.object(self.runtime.engine, 'send', side_effect=send):
            self.click(self.button(card, _('Allow Once')))
            pump_until(lambda: tab.error == 'The engine did not answer in time (a test)', timeout=WAIT)
            # The choice is let go; the buttons are live again, to be pressed again.
            pump_until(lambda: all(button.get_sensitive() for button in card.buttons), timeout=WAIT)
            self.assertFalse(card.chosen.get_visible())
            self.assertEqual(self.task(tab)['status']['state'], rec.AUTH_REQUIRED)
            self.click(self.button(card, _('Allow Once')))
            self.reach(tab, rec.COMPLETED)
        self.state(card, _('Done'))
        self.assertEqual(len(tries), 2)
        self.assertEqual(tab.error, '')

    def test_never_allow_and_always_allow_this_site_write_their_rules(self):
        window, tab = self.window()
        self.turn(tab, 'Visit it', calls(fetch('https://example.org/', 'kit_site')), answer('Visited.'),
                  names=('kit_site', 'kit_network'))
        self.waiting(tab)
        card = self.card(tab, 'kit_site')
        self.click(self.button(card, _('Always Allow This Site')))
        self.reach(tab, rec.COMPLETED)
        self.assertEqual(list(self.answers(tab)[0].values()), [{'optionId': 'allow_site'}])
        self.state(card, _('Done'))
        rule, = self.storage.db.rules.rules()
        self.assertEqual(rule['effect'], 'allow')
        self.assertIn('example.org', json.dumps(rule))
        self.chat.side_effect = script(calls(fetch()), answer('As you wish.'))
        self.send(tab, 'Fetch it')
        self.waiting(tab)
        never = self.card(tab, 'kit_network')
        self.click(self.button(never, _('Never Allow')))
        self.reach(tab, rec.COMPLETED)
        self.assertEqual(list(self.answers(tab)[0].values()), [{'optionId': 'reject_always'}])
        self.state(never, _('Refused'))
        denied = [each for each in self.storage.db.rules.rules() if each['effect'] == 'deny']
        self.assertEqual([each['tool'] for each in denied], ['kit_network'])
        self.assertEqual(self.kit['kit_network'].calls, [])

    def test_a_call_running_when_the_connection_is_lost_runs_on_once_attached_and_the_next_is_asked(self):
        window, tab = self.window()
        self.turn(tab, 'Wait, then fetch', calls({'function': {'name': 'kit_wait', 'arguments': {}}}, fetch()),
                  answer('Both.'), names=('kit_wait', 'kit_network'))
        self.assertTrue(self.kit['kit_wait'].reached.wait(WAIT))
        slow = self.card(tab, 'kit_wait')
        pump_until(lambda: slow.spinner.get_visible(), timeout=WAIT)
        task_id = tab.task_id
        self.lose(tab, task_id)
        pump_until(lambda: slow.state.get_text() == _('Interrupted') and not slow.spinner.get_visible(), timeout=WAIT)
        tab.rejoin()
        # Followed again: what it left open is no longer cut off.
        pump_until(lambda: slow.state.get_text() == _('Running') and slow.spinner.get_visible(), timeout=WAIT)
        self.kit['kit_wait'].release()
        self.waiting(tab)
        asked = self.card(tab, 'kit_network')
        pump_until(lambda: asked.question.get_text() == _('Allow {0} to run?').format('Fetch')
                   and all(button.get_sensitive() for button in asked.buttons), timeout=WAIT)
        self.state(slow, _('Done'))
        self.click(self.button(asked, _('Allow Once')))
        self.reach(tab, rec.COMPLETED)
        self.state(asked, _('Done'))
        self.assertEqual(self.kit['kit_network'].calls, [{'url': 'https://example.org/'}])

    def test_a_run_that_fails_with_a_call_open_leaves_no_spinner_and_no_buttons(self):
        window, tab = self.window()
        with patch.object(Executor, '_from_tool', side_effect=RuntimeError('The executor broke (a test)')):
            self.turn(tab, 'Wait', calls({'function': {'name': 'kit_wait', 'arguments': {}}}), answer('Never.'),
                      names=('kit_wait',))
            self.assertTrue(self.kit['kit_wait'].reached.wait(WAIT))
            card = self.card(tab, 'kit_wait')
            pump_until(lambda: card.spinner.get_visible(), timeout=WAIT)
            self.kit['kit_wait'].release()
            self.reach(tab, rec.FAILED)
        self.settled(tab)
        pump_until(lambda: not card.spinner.get_visible() and card.state.get_text() in (_('Failed'), _('Interrupted')),
                   timeout=WAIT)
        self.assertFalse(card.actions.get_visible())

    def test_the_connection_lost_and_the_tab_closed_while_a_call_runs_leaves_nothing_running_here(self):
        window, tab = self.window()
        self.turn(tab, 'Wait', calls({'function': {'name': 'kit_wait', 'arguments': {}}}), answer('Waited.'),
                  names=('kit_wait',))
        self.assertTrue(self.kit['kit_wait'].reached.wait(WAIT))
        card = self.card(tab, 'kit_wait')
        pump_until(lambda: card.spinner.get_visible(), timeout=WAIT)
        task_id = tab.task_id
        self.lose(tab, task_id)
        # Cut off, the tab no longer knows the run works: no spinner, no buttons, and nothing it would stop.
        pump_until(lambda: not card.spinner.get_visible() and card.state.get_text() == _('Interrupted'), timeout=WAIT)
        self.assertIsNone(tab.state)
        self.assertFalse(card.actions.get_visible())
        self.close_tab(tab)
        self.assertTrue(tab._disposed)
        self.assertFalse(card.spinner.get_visible())
        # The engine, still there, runs it on: what it ends with is the run's own.
        self.kit['kit_wait'].release()
        until(lambda: self.runtime.engine.get_task({'id': task_id})['status']['state'] == rec.COMPLETED, timeout=WAIT)

    def test_sending_while_the_tools_switched_on_are_not_read_says_so_and_sends_nothing(self):
        directory = self.context.directory
        window, tab = self.window()
        directory.tools = None
        tab.options_panel.set_tool_list(None)
        tab.options_panel.set_tool_names(['kit_read'])  # a draft's, waiting for the list
        with patch.object(directory, 'reload_tools') as reload:
            self.type(tab, 'With my tool')
            self.click(tab.chat_input.send_button)
            pump_until(lambda: tab.error == _("Tureen's tools could not be read. Try again."), timeout=WAIT)
        reload.assert_called_once_with()
        self.assertIsNone(tab.task_id)
        self.assertEqual(self.chat.call_count, 0)
        self.assertEqual(tab.chat_input.entry.read_draft(), 'With my tool')
        # Once read, it is sent with them.
        directory.reload_tools()
        pump_until(lambda: tab.options_panel.tool_names() == ['kit_read'], timeout=WAIT)
        self.chat.side_effect = answer('With it.')
        self.click(tab.chat_input.send_button)
        self.settled(tab)
        self.assertEqual(self.stored(tab.session_id)[-1]['fields']['request']['toolNames'], ['kit_read'])


def replaces(count):
    """The question asked before `count` turns are replaced, in the chat's words."""
    return (f'This replaces {count} turns: this one and every turn after it. The turns replaced can still be read as '
            'earlier versions.')


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class ReplaceTurnTests(ToolCase):
    """Run Again and Edit in a chat (WP-226), each pressed on screen, mapped and sensitive: either replaces its turn
    and every turn after it, asked first on any turn but the last, and WP-225's line counts what it replaced."""

    def turns(self, tab, *prompts):
        """Send each of `prompts` in turn, each answered "Answer to <prompt>"."""
        for prompt in prompts:
            self.chat.side_effect = answer(f'Answer to {prompt}')
            self.send(tab, prompt)
            self.settled(tab)
            self.reply(tab, f'Answer to {prompt}')

    def row(self, tab, kind, index):
        """The widget of the `index`th row of `kind` shown, scrolled into view as the person would."""
        row_id = self.shown(tab, kind)[index]
        tab.timeline.show_row(row_id)
        pump_until(lambda: tab.timeline.row_widget(row_id) is not None
                   and tab.timeline.row_widget(row_id).get_mapped(), timeout=WAIT)
        return tab.timeline.row_widget(row_id)

    def run_again(self, tab, index):
        return self.row(tab, tl.ASSISTANT, index).bubble.run_again_button

    def edit(self, tab, index):
        return self.row(tab, tl.USER, index).edit_button

    def buttons(self, tab):
        """Every Run Again and Edit of the rows shown that are bound now."""
        users = [tab.timeline.row_widget(row_id) for row_id in self.shown(tab, tl.USER)]
        replies = [tab.timeline.row_widget(row_id) for row_id in self.shown(tab, tl.ASSISTANT)]
        return ([row.edit_button for row in users if row is not None]
                + [row.bubble.run_again_button for row in replies if row is not None and row.bubble is not None])

    def offered(self, tab, sensitive):
        """Every Run Again and Edit of the rows bound is shown, and each may be pressed (`sensitive`) or none may:
        read again at each turn of the loop, as the rows' widgets are bound. (Whether one is on screen depends on
        the window's size and where the view is scrolled; each pressed is found mapped by `click`.)"""
        def met():
            buttons = self.buttons(tab)
            return bool(buttons) and all(button.get_visible() and button.get_sensitive() == sensitive
                                         for button in buttons)
        pump_until(met, timeout=WAIT)

    def question(self, tab):
        pump_until(lambda: tab.replace_question is not None and tab.replace_question.get_mapped(), timeout=WAIT)
        return tab.replace_question

    def respond(self, tab, dialog, label):
        """Press the question's response `label`, as the person does."""
        pump_until(lambda: any(button.get_label() == label and button.get_mapped()
                               for button in find(dialog, Gtk.Button)), timeout=WAIT)
        self.click(next(button for button in find(dialog, Gtk.Button) if button.get_label() == label))
        pump_until(lambda: tab.replace_question is None and not dialog.get_mapped(), timeout=WAIT)

    def standing(self, tab):
        """What the tab draws: the questions shown and the replies' texts; None until each row is drawn."""
        users = [tab.timeline.row_widget(row_id) for row_id in self.shown(tab, tl.USER)]
        replies = [tab.timeline.row_widget(row_id) for row_id in self.shown(tab, tl.ASSISTANT)]
        if None in users + replies:
            return None
        return [row.label.get_text() for row in users], [row.bubble.full_text for row in replies]

    def stands(self, tab, users, replies):
        pump_until(lambda: tab.timeline.complete and self.standing(tab) == (users, replies), timeout=WAIT)

    def line(self, tab, words, kind=tl.ASSISTANT):
        """The line under the last row of `kind` shown (a reply; a question, where its turn has none) says `words`:
        the row's widget read again at each turn of the loop, as rows are bound."""
        def said():
            rows = self.shown(tab, kind)
            widget = tab.timeline.row_widget(rows[-1]) if rows else None
            button = getattr(widget, 'earlier_button', None)
            return button is not None and button.get_visible() and button.get_label() == words
        pump_until(said, timeout=WAIT)
        return tab.timeline.row_widget(self.shown(tab, kind)[-1]).earlier_button

    def stub(self, tab):
        """The last turn's ending, drawn as a reply that ended before it said anything, with its Run Again: the
        row's widget, scrolled into view."""
        pump_until(lambda: bool(self.shown(tab, tl.ENDING)), timeout=WAIT)
        row = self.row(tab, tl.ENDING, -1)
        pump_until(lambda: row.bubble is not None and row.bubble.run_again_button.get_visible(), timeout=WAIT)
        return row

    def stopped_in_search(self, tab, press):
        """`press()` sends a turn whose sources are searched; Stop is pressed during the search."""
        entered, searching = self.blocked_search()
        with searching:
            press()
            self.assertTrue(entered.wait(WAIT))
            pump_until(lambda: tab._searching, timeout=WAIT)
            self.click(tab.chat_input.send_button)  # Stop, before the host is asked
            self.settled(tab)

    def elsewhere(self, session, tree, prompt, side_effect, replace=True, knowledge=False):
        """A turn of the session sent to the engine as another client would, with the settings `tree`'s turn was
        asked with, in its place (`replace`) or after the last; its sources searched (`knowledge`): its task."""
        settings = chat_run.settings_from_record(tree['fields']['request'])
        if knowledge:
            settings = dataclasses.replace(settings, view=dataclasses.replace(settings.view,
                                                                              knowledge=copy.deepcopy(KNOWLEDGE)))
        self.chat.side_effect = side_effect
        return self.runtime.engine.send(chat_run.send_params(
            settings, prompt, (), session, supersedes=chat_run.turn_of(tree)[2] if replace else None))

    def held(self, tab, text, images):
        """The draft the composer holds is saved: `text` and `images`. Its saved form."""
        tab.draft.changed()
        tab.draft.flush()
        pump_until(lambda: store_reads.settled(self.storage)
                   and (store_reads.get_draft(self.storage, tab.session_id) or {}).get('text') == text, timeout=WAIT)
        saved = store_reads.get_draft(self.storage, tab.session_id)
        self.assertEqual(saved['images'], images)
        return saved

    def saved(self, session):
        pump_until(lambda: store_reads.settled(self.storage), timeout=WAIT)
        found = store_reads.get_draft(self.storage, session)
        return {key: found[key] for key in ('text', 'images', 'settings')}

    def test_run_again_on_the_last_reply_asks_its_question_again_and_one_turn_stands(self):
        window, tab = self.window()
        self.turns(tab, 'First', 'Second')
        session = tab.session_id
        self.type(tab, 'Unsent words')
        tab.chat_input.restore_images([OTHER])
        second = self.stored(session)[1]
        asked = self.chat.call_count
        self.chat.side_effect = answer('Second again')
        button = self.run_again(tab, 1)
        self.assertEqual(button.get_tooltip_text(), _('Run Again'))
        self.click(button)
        self.assertIsNone(tab.replace_question)  # the last turn: nothing is asked
        self.settled(tab)
        self.stands(tab, ['First', 'Second'], ['Answer to First', 'Second again'])
        self.line(tab, '1 earlier version')
        self.assertEqual(self.chat.call_count, asked + 1)
        self.assertEqual([(m['role'], m['content']) for m in self.given()],
                         [('user', 'First'), ('assistant', 'Answer to First'), ('user', 'Second')])
        runs = self.stored(session)
        self.assertEqual(len(runs), 3)
        self.assertEqual(rec.supersedes(runs[2]['fields']['request']), chat_run.turn_of(second)[2])
        # The composer as it was: Run Again sends nothing of it.
        self.assertEqual((tab.chat_input.entry.read_draft(), tab.chat_input.get_images()), ('Unsent words', [OTHER]))
        self.offered(tab, True)

    def test_run_again_on_an_earlier_reply_asks_first_and_replaces_it_and_every_turn_after_it(self):
        window, tab = self.window()
        self.turns(tab, 'First', 'Second', 'Third')
        session = tab.session_id
        asked, runs = self.chat.call_count, len(self.stored(session))
        self.click(self.run_again(tab, 0))
        dialog = self.question(tab)
        self.assertEqual((dialog.get_heading(), dialog.get_body()), (_('Replace Turns?'), replaces(3)))
        self.assertEqual(dialog.get_default_response(), 'cancel')
        self.assertEqual(dialog.get_close_response(), 'cancel')
        self.offered(tab, False)  # nothing else is pressed while it asks
        self.respond(tab, dialog, _('Cancel'))
        self.settled(tab)
        self.assertEqual((self.chat.call_count, len(self.stored(session))), (asked, runs))
        self.stands(tab, ['First', 'Second', 'Third'], ['Answer to First', 'Answer to Second', 'Answer to Third'])
        self.offered(tab, True)
        self.chat.side_effect = answer('First again')
        self.click(self.run_again(tab, 0))
        self.respond(tab, self.question(tab), _('Run Again'))
        self.settled(tab)
        self.stands(tab, ['First'], ['First again'])
        self.line(tab, '3 earlier versions')
        self.assertEqual(self.chat.call_count, asked + 1)
        self.assertEqual(self.given(), [{'role': 'user', 'content': 'First'}])

    def test_edit_fills_the_composer_and_send_replaces_its_turn_and_those_after_and_the_draft_comes_back(self):
        window, tab = self.window()
        self.turns(tab, 'First')
        tab.chat_input.restore_images([GIF])
        self.turns(tab, 'Second', 'Third', 'Fourth')
        session = tab.session_id
        self.type(tab, 'My draft')
        tab.chat_input.restore_images([OTHER])
        saved = self.held(tab, 'My draft', [OTHER])
        edit = self.edit(tab, 1)
        self.assertEqual(edit.get_tooltip_text(), _('Edit'))
        self.click(edit)
        # The message and its attachment in the composer, which says it is editing.
        self.given_back(tab, 'Second', [GIF])
        pump_until(lambda: tab.editing_bar.get_mapped() and tab.cancel_edit_button.get_sensitive(), timeout=WAIT)
        self.assertEqual(tab.editing_label.get_text(),
                         _('Editing a message. Send replaces its turn and every turn after it.'))
        self.assertFalse(tab.discard_button.get_sensitive())
        self.offered(tab, False)  # one edit at a time, and no Run Again meanwhile
        # What is typed into the edit is never the draft.
        self.type(tab, 'Second, edited')
        tab.draft.flush()
        self.assertEqual(self.saved(session), {key: saved[key] for key in ('text', 'images', 'settings')})
        asked = self.chat.call_count
        self.chat.side_effect = answer('Edited answer')
        self.click(tab.chat_input.send_button)
        dialog = self.question(tab)
        self.assertEqual(dialog.get_body(), replaces(3))
        self.respond(tab, dialog, _('Send Message'))  # it sends: the composer's own button's word
        self.settled(tab)
        self.stands(tab, ['First', 'Second, edited'], ['Answer to First', 'Edited answer'])
        self.line(tab, '3 earlier versions')
        self.assertEqual(self.chat.call_count, asked + 1)
        self.assertEqual(self.given(), [{'role': 'user', 'content': 'First'},
                                        {'role': 'assistant', 'content': 'Answer to First'},
                                        {'role': 'user', 'content': 'Second, edited', 'images': [GIF]}])
        # The draft held aside is back in the composer, as it is saved.
        self.given_back(tab, 'My draft', [OTHER])
        self.assertFalse(tab.editing_bar.get_visible())
        self.assertEqual(self.saved(session)['text'], 'My draft')
        self.offered(tab, True)
        # Closed and opened again: the same turns, the same line, the same draft.
        self.close_tab(tab)
        again = self.reopen(window, session)
        self.settled(again)
        self.stands(again, ['First', 'Second, edited'], ['Answer to First', 'Edited answer'])
        self.line(again, '3 earlier versions')
        self.given_back(again, 'My draft', [OTHER])

    def test_edit_cancelled_leaves_the_composer_and_the_draft_as_they_were_and_a_close_keeps_the_draft(self):
        window, tab = self.window()
        self.turns(tab, 'First', 'Second')
        session = tab.session_id
        self.type(tab, 'Kept words')
        tab.chat_input.restore_images([OTHER])
        saved = self.held(tab, 'Kept words', [OTHER])
        before = {key: saved[key] for key in ('text', 'images', 'settings')}
        asked, runs = self.chat.call_count, len(self.stored(session))
        self.click(self.edit(tab, 0))
        self.given_back(tab, 'First', [])
        self.type(tab, 'First, changed')
        self.click(tab.cancel_edit_button)
        self.given_back(tab, 'Kept words', [OTHER])
        self.assertFalse(tab.editing_bar.get_visible())
        tab.draft.flush()
        self.assertEqual(self.saved(session), before)
        self.assertEqual((self.chat.call_count, len(self.stored(session))), (asked, runs))
        self.offered(tab, True)
        # Closed while editing: the draft saved is the one held aside, not the edit.
        self.click(self.edit(tab, 1))
        self.given_back(tab, 'Second', [])
        self.type(tab, 'Second, changed')
        self.close_tab(tab)
        self.assertEqual(self.saved(session), before)
        again = self.reopen(window, session)
        self.given_back(again, 'Kept words', [OTHER])
        self.assertIsNone(again._edit)
        self.assertEqual((self.chat.call_count, len(self.stored(session))), (asked, runs))

    def test_neither_may_be_pressed_while_a_run_works_or_waits(self):
        window, tab = self.window()
        self.turns(tab, 'First')
        self.offered(tab, True)
        entered = threading.Event()
        self.chat.side_effect = stalled(entered, 'Half')
        self.send(tab, 'Working')
        self.assertTrue(entered.wait(WAIT))
        pump_until(lambda: tab.state == rd.WORKING, timeout=WAIT)
        self.offered(tab, False)
        first = self.stored(tab.session_id)[0]['fields']['taskId']
        asked = self.chat.call_count
        tab.run_again(first)  # as a press would, were it pressable: refused, as a send is
        tab.edit_message(first)
        self.assertIsNone(tab._edit)
        self.click(tab.chat_input.send_button)  # Stop
        self.settled(tab)
        self.assertEqual(self.chat.call_count, asked)
        self.offered(tab, True)
        # Waiting for an approval: neither, until it is answered.
        self.turn(tab, 'Fetch it', calls(fetch()), answer('Fetched.'))
        self.waiting(tab)
        self.offered(tab, False)
        self.click(self.button(self.card(tab, 'kit_network'), _('No')))
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        self.offered(tab, True)

    def recorder(self, *replies):
        """A host that answers with `replies` in turn (`script`), and what it was sent each time: the messages and
        the tools, as JSON."""
        seen = []
        host = script(*replies)

        def chat(**kwargs):
            seen.append(json.loads(json.dumps({'messages': kwargs.get('messages'), 'tools': kwargs.get('tools')})))
            return host(**kwargs)
        return seen, chat

    def test_run_again_of_a_turn_with_an_image_and_a_tool_gives_the_host_what_a_new_chat_would(self):
        window, tab = self.window()
        self.turns(tab, 'Hello')
        tab.chat_input.restore_images([GIF])
        self.switch(tab, 'kit_read')
        _first, self.chat.side_effect = self.recorder(calls(look()), answer('Seen.'))
        self.send(tab, 'Look')
        self.settled(tab)
        self.reply(tab, 'Seen.')
        # The composer's tools changed since: Run Again offers the turn's own, with its image.
        tab.options_panel._tool_switches['kit_read'].set_active(False)
        again, self.chat.side_effect = self.recorder(calls(look()), answer('Seen again.'))
        self.click(self.run_again(tab, -1))
        self.settled(tab)
        self.stands(tab, ['Hello', 'Look'], ['Answer to Hello', 'Seen again.'])
        self.line(tab, '1 earlier version')
        self.assertEqual(len(again), 2)  # asked, then asked again with its call's result
        self.assertEqual(again[0]['messages'][-1], {'role': 'user', 'content': 'Look', 'images': [GIF]})
        self.assertEqual([tool['function']['name'] for tool in again[0]['tools']], ['kit_read'])
        # A new chat with the same turns, the tool switched on: given the same, and nothing of the turn replaced.
        other = window.new_chat_tab()
        self.tabs.append(other)
        test_ui.wait_for_model(other)
        self.turns(other, 'Hello')
        other.chat_input.restore_images([GIF])
        self.switch(other, 'kit_read')
        fresh, self.chat.side_effect = self.recorder(calls(look()), answer('Seen again.'))
        self.send(other, 'Look')
        self.settled(other)
        self.reply(other, 'Seen again.')
        self.assertEqual(again, fresh)
        self.assertEqual(sum(message['content'] == 'Look' for message in again[1]['messages']), 1)
        self.assertNotIn('Seen.', json.dumps(again))

    # A turn that replaced others and ended before its host was asked, and what else may stand in the way.

    def untouched(self, tab, session, text, images):
        """The composer and the saved draft as they were: nothing given back to either."""
        self.given_back(tab, text, images)
        saved = self.saved(session)
        self.assertEqual((saved['text'], saved['images']), (text, images))
        self.assertIsNone(saved['settings'].get('given_back'))
        self.assertIsNone(tab._given_back)

    def test_a_run_again_ended_before_its_host_was_asked_stands_with_its_line_and_nothing_is_given_back(self):
        window, tab = self.window()
        self.turns(tab, 'First', 'Second', 'Third', 'Fourth')
        session = tab.session_id
        self.type(tab, 'My draft')
        self.held(tab, 'My draft', [])
        asked = self.chat.call_count
        self.knowledge(tab)  # the composer's sources, which the turn asked again searches

        def press():
            self.click(self.run_again(tab, 1))
            self.respond(tab, self.question(tab), _('Run Again'))
        self.stopped_in_search(tab, press)
        self.assertEqual(self.chat.call_count, asked)
        # Drawn: its question, how it ended, the line under its question, and Run Again and Edit on it.
        self.stands(tab, ['First', 'Second'], ['Answer to First'])
        self.assertIn(_('Stopped'), texts(self.stub(tab).bubble))
        self.line(tab, '3 earlier versions', tl.USER)
        line = self.row(tab, tl.USER, -1).earlier_button
        pump_until(line.get_mapped, timeout=WAIT)
        self.offered(tab, True)
        self.untouched(tab, session, 'My draft', [])
        self.click(line)
        pump_until(lambda: tab.earlier_dialog is not None and tab.earlier_dialog.dialog.get_mapped(), timeout=WAIT)
        self.assertEqual(len(tab.earlier_dialog.versions), 3)
        self.click(tab.earlier_dialog.close_button)
        pump_until(lambda: tab.earlier_dialog is None, timeout=WAIT)
        # Opened again: the same, and still nothing given back.
        self.close_tab(tab)
        again = self.reopen(window, session)
        pump_until(lambda: again._draft_read, timeout=WAIT)
        self.settled(again)
        self.stands(again, ['First', 'Second'], ['Answer to First'])
        self.line(again, '3 earlier versions', tl.USER)
        self.untouched(again, session, 'My draft', [])
        # Run Again on it asks it, in its place: the line counts it too.
        again.knowledge_control.load({})
        self.chat.side_effect = answer('Second again')
        self.click(self.stub(again).bubble.run_again_button)
        self.assertIsNone(again.replace_question)  # the last turn
        self.settled(again)
        self.stands(again, ['First', 'Second'], ['Answer to First', 'Second again'])
        self.line(again, '4 earlier versions')
        self.assertEqual(self.chat.call_count, asked + 1)
        self.untouched(again, session, 'My draft', [])

    def test_an_edit_ended_before_its_host_was_asked_stands_with_its_text_and_the_draft_comes_back(self):
        window, tab = self.window()
        self.turns(tab, 'First', 'Second', 'Third', 'Fourth')
        session = tab.session_id
        self.type(tab, 'My draft')
        tab.chat_input.restore_images([OTHER])
        self.held(tab, 'My draft', [OTHER])
        self.click(self.edit(tab, 1))
        self.given_back(tab, 'Second', [])
        self.type(tab, 'Second, edited')
        self.knowledge(tab)

        def press():
            self.click(tab.chat_input.send_button)
            self.respond(tab, self.question(tab), _('Send Message'))
        self.stopped_in_search(tab, press)
        self.stands(tab, ['First', 'Second, edited'], ['Answer to First'])
        self.stub(tab)
        self.line(tab, '3 earlier versions', tl.USER)
        # The edit was taken: the draft held aside is back, and nothing more.
        self.assertIsNone(tab._edit)
        self.untouched(tab, session, 'My draft', [OTHER])
        # Its Edit fetches the edited text; Cancel, the draft again.
        self.click(self.edit(tab, -1))
        self.given_back(tab, 'Second, edited', [])
        self.click(tab.cancel_edit_button)
        self.given_back(tab, 'My draft', [OTHER])
        self.close_tab(tab)
        again = self.reopen(window, session)
        pump_until(lambda: again._draft_read, timeout=WAIT)
        self.settled(again)
        self.stands(again, ['First', 'Second, edited'], ['Answer to First'])
        self.line(again, '3 earlier versions', tl.USER)
        self.untouched(again, session, 'My draft', [OTHER])

    def test_a_run_again_or_an_edit_the_engine_refuses_replaces_nothing_and_says_why(self):
        window, tab = self.window()
        self.turns(tab, 'First', 'Second')
        session = tab.session_id
        self.type(tab, 'My draft')
        self.held(tab, 'My draft', [])
        asked = self.chat.call_count
        with patch.object(chat_run.ChatKind, 'refuse', return_value='Not this.'):
            self.click(self.run_again(tab, 1))
            pump_until(lambda: tab.sending is None and tab.notice.get_text() == 'Not this.', timeout=WAIT)
            self.settled(tab)
            self.assertEqual(self.task(tab)['status']['state'], rec.REJECTED)
            self.assertEqual(tab.timeline.session.replaced(), {})
            self.stands(tab, ['First', 'Second'], ['Answer to First', 'Answer to Second'])
            self.offered(tab, True)
            self.untouched(tab, session, 'My draft', [])
            # An edit refused stays in the composer, to be changed or cancelled.
            self.click(self.edit(tab, 1))
            self.given_back(tab, 'Second', [])
            self.type(tab, 'Second, edited')
            tab.error = ''
            self.click(tab.chat_input.send_button)
            pump_until(lambda: tab.sending is None and tab.notice.get_text() == 'Not this.', timeout=WAIT)
            self.settled(tab)
        self.assertIsNotNone(tab._edit)
        self.assertEqual(tab.chat_input.entry.read_draft(), 'Second, edited')
        self.assertEqual(tab.timeline.session.replaced(), {})
        self.stands(tab, ['First', 'Second'], ['Answer to First', 'Answer to Second'])
        self.assertEqual(self.saved(session)['text'], 'My draft')
        self.click(tab.cancel_edit_button)
        self.given_back(tab, 'My draft', [])
        self.assertEqual(self.chat.call_count, asked)

    def test_neither_may_be_pressed_while_an_image_is_read_into_the_composer(self):
        window, tab = self.window()
        self.turns(tab, 'First')
        self.offered(tab, True)
        # An image whose file is read only once it is written: a pipe, written whatever the test finds, so that
        # the worker reading it is never left waiting.
        path = os.path.join(self.temp.name, 'image-pipe')
        os.mkfifo(path)
        written = []

        def write(data):
            if written:
                return
            written.append(True)
            deadline = time.monotonic() + WAIT
            while True:
                try:
                    fd = os.open(path, os.O_WRONLY | os.O_NONBLOCK)  # once the reader has it open
                    break
                except OSError:
                    if time.monotonic() > deadline:
                        return
                    self.pump(0.05)
            with os.fdopen(fd, 'wb') as pipe:
                pipe.write(data)
        self.addCleanup(write, b'')
        tab.chat_input.import_images([path])
        self.assertTrue(tab.chat_input.pending_imports)
        self.offered(tab, False)
        write(base64.b64decode(GIF))
        pump_until(lambda: not tab.chat_input.pending_imports, timeout=WAIT)
        self.assertEqual(tab.chat_input.get_images(), [GIF])
        self.offered(tab, True)

    def test_edit_puts_its_text_in_at_once_and_a_read_that_fails_for_the_connection_ends_it(self):
        window, tab = self.window()
        self.turns(tab, 'First')
        tab.chat_input.restore_images([GIF])
        self.turns(tab, 'Second')
        self.type(tab, 'My draft')
        self.held(tab, 'My draft', [])
        self.click(self.edit(tab, 1))
        # At the press: the message's text, before its attachment is read; what is typed then is kept.
        self.assertEqual(tab.chat_input.entry.read_draft(), 'Second')
        self.assertFalse(tab._edit.ready)
        self.type(tab, 'Typed at once')
        pump_until(lambda: tab._edit is not None and tab._edit.ready, timeout=WAIT)
        self.given_back(tab, 'Typed at once', [GIF])
        self.click(tab.cancel_edit_button)
        self.given_back(tab, 'My draft', [])
        # Its attachment not read for want of the connection: the edit ends, the draft back, and why is said.
        with patch.object(chat_view, 'read_image', side_effect=ConnectionClosed('The daemon went.')):
            self.click(self.edit(tab, 1))
            pump_until(lambda: tab._edit is None and tab.notice.get_text() == 'The daemon went.', timeout=WAIT)
        self.given_back(tab, 'My draft', [])
        self.offered(tab, True)

    def test_an_edit_of_a_turn_replaced_meanwhile_is_not_sent_and_stays_in_the_composer(self):
        window, tab = self.window()
        self.turns(tab, 'First', 'Second')
        session = tab.session_id
        self.type(tab, 'My draft')
        self.held(tab, 'My draft', [])
        self.click(self.edit(tab, 1))
        self.given_back(tab, 'Second', [])
        self.type(tab, 'Second, edited')
        # Another client replaces the turn edited; the tab follows the run, as it would one it was told of.
        task = self.elsewhere(session, self.stored(session)[1], 'Second elsewhere', answer('From elsewhere'))
        tab.timeline.follow(task['id'])
        self.settled(tab)
        self.stands(tab, ['First', 'Second elsewhere'], ['Answer to First', 'From elsewhere'])
        runs, asked = len(self.stored(session)), self.chat.call_count
        self.click(tab.chat_input.send_button)
        pump_until(lambda: tab.notice.get_text() == _(
            'The message being edited is no longer one of the chat’s current turns, so the edit cannot be sent. '
            'Cancel returns to the draft.'), timeout=WAIT)
        self.assertIsNone(tab.replace_question)
        self.settled(tab)
        self.assertEqual((len(self.stored(session)), self.chat.call_count), (runs, asked))
        self.assertIsNotNone(tab._edit)
        self.assertEqual(tab.chat_input.entry.read_draft(), 'Second, edited')
        self.click(tab.cancel_edit_button)
        self.given_back(tab, 'My draft', [])

    def test_a_run_again_whose_answer_was_lost_and_not_received_says_to_press_it_again(self):
        window, tab = self.window()
        self.turns(tab, 'First')
        self.type(tab, 'My draft')
        with patch.object(self.runtime.engine, 'send', side_effect=ConnectionClosed('The daemon went.')):
            self.click(self.run_again(tab, 0))
            pump_until(lambda: tab.notice.get_text() == _('It was not received. Press Run Again once more.'),
                       timeout=WAIT)
        self.assertEqual(tab.chat_input.entry.read_draft(), 'My draft')
        self.offered(tab, True)

    def test_a_lost_connection_turns_both_off_until_the_tab_rejoins(self):
        window, tab = self.window()
        self.turns(tab, 'First')
        self.offered(tab, True)
        with patch.object(type(self.runtime.engine), 'stopped', new_callable=PropertyMock, return_value=True), \
                patch.object(window.link, '_attach'):
            window.link._lost('lost')  # as the client says of a socket gone; attaching again is held
            self.offered(tab, False)
        window.link.lost = None
        tab.rejoin()  # attached again
        self.offered(tab, True)

    def test_discard_draft_from_the_sidebar_during_an_edit_empties_the_draft_held_aside(self):
        window, tab = self.window()
        self.turns(tab, 'First')
        session = tab.session_id
        self.type(tab, 'My draft')
        tab.chat_input.restore_images([OTHER])
        self.held(tab, 'My draft', [OTHER])
        self.click(self.edit(tab, 0))
        self.given_back(tab, 'First', [])
        window.discard_draft(tab.draft.id)

        def gone():
            pump_until(lambda: store_reads.settled(self.storage) and not self.storage.pending_callbacks, timeout=WAIT)
            found = store_reads.get_draft(self.storage, session) or {}
            self.assertEqual((found.get('text', ''), found.get('images', [])), ('', []))
        gone()
        # The edit stays; a save after it, and Cancel, bring nothing back.
        self.assertIsNotNone(tab._edit)
        self.assertEqual(tab.chat_input.entry.read_draft(), 'First')
        tab.draft.changed()
        tab.draft.flush()
        gone()
        self.click(tab.cancel_edit_button)
        self.given_back(tab, '', [])
        tab.draft.flush()
        gone()

    def test_a_turn_given_back_during_an_edit_goes_into_the_draft_held_aside(self):
        window, tab = self.window()
        self.turns(tab, 'First')
        session = tab.session_id
        self.type(tab, 'My draft')
        self.held(tab, 'My draft', [])
        self.click(self.edit(tab, 0))
        self.given_back(tab, 'First', [])
        self.type(tab, 'First, edited')
        # A turn of the session from elsewhere, followed here, stopped while its sources are searched: its host
        # never asked, it comes back to the draft.
        entered, searching = self.blocked_search()
        with searching:
            task = self.elsewhere(session, self.stored(session)[0], 'Elsewhere', answer(), replace=False,
                                  knowledge=True)
            tab.timeline.follow(task['id'])
            self.assertTrue(entered.wait(WAIT))
            pump_until(lambda: task['id'] in tab._live, timeout=WAIT)
            self.runtime.engine.cancel_task({'id': task['id']})
            self.settled(tab)
        pump_until(lambda: tab._given_back == task['id'], timeout=WAIT)
        self.assertEqual(tab.chat_input.entry.read_draft(), 'First, edited')  # the edit as it was
        self.assertEqual(self.saved(session)['text'], 'Elsewhere\n\nMy draft')
        self.click(tab.cancel_edit_button)
        self.given_back(tab, 'Elsewhere\n\nMy draft', [])

    def test_run_again_searches_with_the_turns_own_query_not_one_typed_for_the_draft(self):
        window, tab = self.window()
        self.knowledge(tab)
        queries = []

        def retrieve(options, query, cancel):
            queries.append(query)
            return copy.deepcopy(FOUND)
        with patch.object(self.context.knowledge, 'retrieve', side_effect=retrieve), \
                patch.object(self.context.knowledge, 'hit_images', return_value=[]):
            self.turns(tab, 'Weather today?')
            tab.knowledge_control.query.set_text('Typed for the draft')
            self.chat.side_effect = answer('Again')
            self.click(self.run_again(tab, 0))
            self.settled(tab)
            self.reply(tab, 'Again')
        self.assertEqual(queries, ['Weather today?', 'Weather today?'])
        self.assertNotIn('query', self.stored(tab.session_id)[-1]['fields']['request']['knowledge'])
        self.assertEqual(tab.knowledge_control.query.get_text(), 'Typed for the draft')

    def test_run_again_of_a_turn_with_images_and_a_model_without_vision_says_the_turn_has_them(self):
        window, tab = self.window()
        self.turns(tab, 'First')
        tab.chat_input.restore_images([GIF])
        self.turns(tab, 'Look')
        runs = len(self.stored(tab.session_id))
        tab.chat_input.set_model_details({'capabilities': ['completion', 'tools']})
        try:
            self.click(self.run_again(tab, -1))
            pump_until(lambda: tab.notice.get_text() ==
                       _('This turn has images: select a vision model to run it again.'), timeout=WAIT)
        finally:
            tab.chat_input.set_model_details({'capabilities': ['completion', 'thinking', 'tools', 'vision']})
        self.settled(tab)
        self.assertEqual(len(self.stored(tab.session_id)), runs)

    def test_neither_is_offered_outside_a_chat_s_own_timeline(self):
        window, tab = self.window()
        self.turns(tab, 'First')
        self.chat.side_effect = answer('Again')
        self.click(self.run_again(tab, 0))
        self.settled(tab)
        # The dialog of earlier versions: its replies' bubbles have no Run Again.
        self.click(self.line(tab, '1 earlier version'))
        pump_until(lambda: tab.earlier_dialog is not None and tab.earlier_dialog.dialog.get_mapped(), timeout=WAIT)
        bubbles = find(tab.earlier_dialog.dialog.get_child(), AiBubble)
        self.assertTrue(bubbles)
        self.assertFalse(any(bubble.run_again_button.get_visible() for bubble in bubbles))
        self.click(tab.earlier_dialog.close_button)
        # A tab of single responses: neither, on its question or its reply.
        self.stack.enter_context(provider_patch('generate', side_effect=lambda **kwargs: iter([
            {'response': 'Re: ' + kwargs['prompt'], 'thinking': '', 'done': False},
            {'response': '', 'done': True, 'done_reason': 'stop', 'eval_count': 1}])))
        single = window.new_tab()
        self.tabs.append(single)
        test_ui.wait_for_model(single)
        self.send(single, 'Once')
        self.settled(single)
        self.reply(single, 'Re: Once')
        users, replies = self.drawn(single, tl.USER), self.drawn(single, tl.ASSISTANT)
        self.assertTrue(users and replies)
        self.assertFalse(any(row.edit_button.get_visible() for row in users))
        self.assertFalse(any(row.bubble.run_again_button.get_visible() for row in replies))


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class DocumentTurnTests(ToolCase):
    """Run Again and Edit of a turn holding a PDF (WP-253): on a model that reads none, Run Again sends its text
    (WP-321); Edit brings the PDF back into the composer, its pages counted."""
    turns, row, run_again, edit = (ReplaceTurnTests.turns, ReplaceTurnTests.row, ReplaceTurnTests.run_again,
                                   ReplaceTurnTests.edit)
    READS = {'capabilities': ['completion', 'thinking', 'tools', 'vision', 'documents']}

    def setUp(self):
        super().setUp()
        self.stack.enter_context(patch.dict(PROVIDERS, READING))
        self.stack.enter_context(provider_patch('show_model', return_value=self.READS))

    def test_run_again_goes_on_a_model_that_reads_none_and_edit_brings_the_pdf_back(self):
        _window, tab = self.window()
        reading = self.storage.save_host('Reading', 'http://localhost:11434', provider='reading')
        DocumentViewTests.select(self, tab, reading)
        composer = tab.chat_input
        pump_until(lambda: composer.document_support, timeout=WAIT)
        composer.restore_images([encoded()])
        self.turns(tab, 'Look')
        runs = len(self.stored(tab.session_id))
        composer.set_model_details({'capabilities': ['completion', 'tools', 'vision']})
        try:
            pump_until(lambda: not composer.document_support, timeout=WAIT)
            self.click(self.run_again(tab, -1))
            pump_until(lambda: len(self.stored(tab.session_id)) == runs + 1, timeout=WAIT)
        finally:
            composer.set_model_details(self.READS)
        self.settled(tab)
        self.assertEqual(tab.notice.get_text(), '')
        self.click(self.edit(tab, 0))
        self.given_back(tab, 'Look', [encoded()])
        pump_until(lambda: composer.document_pages() == {encoded(): 2}, timeout=WAIT)


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class QuestionRowTests(unittest.TestCase):
    """A question of the executor's drawn on a line of its own: titled by what it asks."""

    def row(self, reason, message, tool_call_id=None):
        options = [ev.permission_option('allow_once', 'Allow Once', ev.ALLOW_ONCE),
                   ev.permission_option('reject_once', 'No', ev.REJECT_ONCE)]
        log = Log('q', 'q').start(ev.user_message('q-u', 'Ask'))
        log.finish(ev.interrupted([ev.interrupt('q-i', reason, message, tool_call_id, ev.approval_schema(options),
                                                options=options, metadata={'asker': 'executor'})]))
        timeline = tl.Timeline(row_widgets={tl.INTERRUPT: SearchQuestionRow},
                               labels=lambda row: {'ready': True, 'offered': True})
        timeline.apply(SessionReader('q').add_page([log.run(rec.AUTH_REQUIRED)], None))
        shown(self, timeline, width=600, height=400)
        row_id = next(row_id for row_id, kind in timeline.rows() if kind == tl.INTERRUPT)
        timeline.show_row(row_id)
        pump_until(lambda: timeline.row_widget(row_id) is not None, timeout=WAIT)
        return timeline.row_widget(row_id)

    def test_each_question_is_titled_by_what_it_asks_and_its_words_are_cleaned(self):
        limit = self.row(ev.LIMIT, 'This run has reached its limit of tool calls: 8. Allow 8 more?')
        self.assertEqual(limit.title.get_text(), _('Limit reached'))
        approval = self.row(ev.APPROVAL, 'Allow Spend to use \u202emodel\x07 on Cloud?', 'gone-call')
        self.assertEqual(approval.title.get_text(), _('Approval needed'))
        self.assertEqual(approval.message.get_text(), 'Allow Spend to use \ufffdmodel\ufffd on Cloud?')
        self.assertEqual([button.get_label() for button in approval.buttons], ['Allow Once', 'No'])
        self.assertFalse(any(button.has_css_class('suggested-action') for button in approval.buttons))


def link_buttons(widget):
    """Every link inside a widget, in order: (its words, its address)."""
    found = []
    child = widget.get_first_child()
    while child is not None:
        if isinstance(child, Gtk.LinkButton) and child.get_visible():
            found.append((child.get_label(), child.get_uri()))
        else:
            found += link_buttons(child)
        child = child.get_next_sibling()
    return found


def labels_in(widget):
    """The text of every label inside a widget shown, in order."""
    found = []
    child = widget.get_first_child()
    while child is not None:
        if isinstance(child, Gtk.Label) and child.get_visible():
            found.append(child.get_text())
        found += labels_in(child)
        child = child.get_next_sibling()
    return found


SEARCH_SOURCES = [{'url': 'https://www.visitnorway.com/mountains/', 'title': 'Mountains in Norway'}]
SEARCH_SUGGESTIONS = [{'url': 'https://www.google.com/search?q=tallest+mountain', 'title': 'tallest mountain'}]


def searching(**kwargs):
    """A host that searched as it answered: the searches, sources, suggestions and count on its last chunk."""
    yield piece('Galdhøpiggen.')
    last = done(prompt_eval_count=7, eval_count=3, web_search_count=1)
    last['message'].update(searches=[{'query': 'tallest mountain', 'results': SEARCH_SOURCES}],
                           sources=SEARCH_SOURCES, suggestions=SEARCH_SUGGESTIONS)
    yield last


class HostSearchViewTests(ToolCase):
    """The chat's switch of the host's search (WP-254): shown only for a model whose host can search, off here to
    begin with (`ViewCase.STARTED`), asked about once where Web search by the host says so; what the host found shown with the reply as links,
    sources then Google's suggestions, and again when the chat is opened again."""

    def setUp(self):
        able = patch.object(OllamaProvider, 'capabilities',
                            dataclasses.replace(OllamaProvider.capabilities, web_search=True))
        able.start()
        self.addCleanup(able.stop)
        super().setUp()
        self.storage.db.settings.set('approval.host_search', 'always')  # the default asks nothing (WP-410)

    def test_the_switch_the_question_and_what_was_found_live_and_reopened(self):
        window, tab = self.window()
        panel = tab.options_panel
        pump_until(lambda: panel.web_search_list.get_visible(), timeout=WAIT)
        self.assertEqual(panel.web_search_row.get_title(), 'Let the host search the web')
        self.assertFalse(panel.web_search_row.get_active())
        self.assertNotIn('web_search', panel.tool_names())
        panel.web_search_row.set_active(True)
        self.assertEqual(panel.tool_names(), ['web_search'])
        self.chat.side_effect = searching
        self.send(tab, 'Tallest mountain in Norway?')
        # Asked once, before the host is: the permit's card, answered with its own button.
        self.waiting(tab)
        self.assertEqual(self.chat.call_count, 0)
        card = self.card(tab, 'web_search')
        self.click(self.button(card, _('Allow Once')))
        self.settled(tab)
        bubble = self.reply(tab, 'Galdhøpiggen.')
        self.assertEqual(self.chat.call_args.kwargs['tools'], [{'type': 'web_search', 'max_uses': 5, 'left': 100}])
        expected = [('Mountains in Norway', 'https://www.visitnorway.com/mountains/'),
                    ('tallest mountain', 'https://www.google.com/search?q=tallest+mountain')]
        pump_until(lambda: link_buttons(bubble.bubble_box) == expected, timeout=WAIT)
        words = labels_in(bubble.bubble_box)
        self.assertLess(words.index('Web sources'), words.index('Search suggestions from Google'))
        pump_until(lambda: hasattr(bubble, '_stats_label'), timeout=WAIT)
        self.assertIn('Web searches: 1', bubble._stats_label.get_text())
        # The search itself is a card of its own beside the permit's.
        self.card(tab, 'web_search', count=2)
        session = tab.session_id
        self.close_tab(tab)
        again = self.reopen(window, session)
        bubble = self.reply(again, 'Galdhøpiggen.')
        pump_until(lambda: link_buttons(bubble.bubble_box) == expected, timeout=WAIT)
        # The switch is as the turn was sent.
        pump_until(lambda: again.options_panel.web_search_row.get_active(), timeout=WAIT)

    def test_hidden_for_a_model_whose_host_cannot_search_and_never_sent(self):
        with patch.object(OllamaProvider, 'capabilities',
                          dataclasses.replace(OllamaProvider.capabilities, web_search=False)):
            _window, tab = self.window()
            panel = tab.options_panel
            pump_until(lambda: panel.capabilities.tools, timeout=WAIT)
            self.assertFalse(panel.web_search_list.get_visible())
            panel.web_search_row.set_active(True)
            self.assertNotIn('web_search', panel.tool_names())
            self.send(tab, 'Hi')
            self.settled(tab)
            self.reply(tab, 'An answer')
            self.assertFalse(self.chat.call_args.kwargs.get('tools'))


class StartedChatTests(ToolCase):
    """A new chat with the web on (WP-379): the host's search and Fetch Web Page, the start's and no edit; asked about once
    for the chat; what a model that takes no tools is sent; what a draft, a chat reopened and a switch by hand change."""
    STARTED = True
    BOTH = ['fetch_url', 'web_search']

    def setUp(self):
        able = patch.object(OllamaProvider, 'capabilities',
                            dataclasses.replace(OllamaProvider.capabilities, web_search=True))
        able.start()
        self.addCleanup(able.stop)
        super().setUp()
        self.storage.db.settings.set('approval.host_search', 'always')  # the default asks nothing (WP-410)

    def record(self, tab):
        return self.stored(tab.session_id)[-1]['fields']['request']

    def permit(self, tab):
        """The card of the newest turn's permit, settled."""
        pump_until(lambda: self.cards(tab, 'web_search') and self.cards(tab, 'web_search')[-1].row.fields.get('ending'),
                   timeout=WAIT)
        return self.cards(tab, 'web_search')[-1]

    def begun(self, tab, option):
        """The chat's first turn, its question answered with the button `option`."""
        self.chat.side_effect = answer('First.')
        self.send(tab, 'One')
        self.waiting(tab)
        self.click(self.button(self.card(tab, 'web_search'), option))
        self.settled(tab)

    def test_both_are_on_and_the_tab_is_no_draft_until_the_person_edits_it(self):
        window, tab = self.window()
        panel = tab.options_panel
        pump_until(lambda: panel.web_search_list.get_visible(), timeout=WAIT)
        self.assertTrue(panel.web_search_row.get_active() and panel._tool_switches['fetch_url'].get_active())
        self.assertEqual(panel.tool_names(), self.BOTH)
        self.assertEqual(self.tools_title(tab).split('/')[0], 'Tools: 2')
        self.assertEqual((tab.draft.revision, tab.draft.dirty), (0, False))
        # Written in, it is a draft and holds them; switched off there, they stay off in the draft reopened.
        panel.web_search_row.set_active(False)
        panel._tool_switches['fetch_url'].set_active(False)
        self.type(tab, 'Unsent')
        draft_id = tab.draft.id
        self.close_tab(tab)
        pump_until(lambda: draft_id in window.draft_rows, timeout=WAIT)
        window.activate_action('win.draft_open', GLib.Variant('s', draft_id))
        pump_until(lambda: any(t.draft.id == draft_id for t in window.tabs()), timeout=WAIT)
        opened = next(t for t in window.tabs() if t.draft.id == draft_id)
        self.tabs.append(opened)
        test_ui.wait_for_model(opened)
        self.assertEqual(opened.options_panel.tool_names(), [])
        self.assertFalse(opened.options_panel.web_search_row.get_active())

    def test_asked_at_the_first_message_and_not_at_the_second_which_says_so_and_again_once_switched(self):
        _window, tab = self.window()
        self.begun(tab, _('Allow Once'))
        self.assertEqual((self.record(tab)['toolNames'], 'askSearch' in self.record(tab)), (self.BOTH, False))
        self.assertIn({'type': 'web_search', 'max_uses': 5, 'left': 100}, self.chat.call_args.kwargs['tools'])
        self.chat.side_effect = answer('Second.')
        self.send(tab, 'Two')
        self.settled(tab)
        self.reply(tab, 'Second.')
        words = 'Allowed earlier in this chat, so it was not asked again.'
        card = self.permit(tab)
        pump_until(lambda: words in self.notes(tab).get(card.row.id, ''), timeout=WAIT)
        self.assertEqual(list(self.notes(tab).values()).count(words), 1)
        self.assertEqual(self.labels(card), [])
        # Off and on by hand: the next turn says so and asks; the one after it does not say so.
        row = tab.options_panel.web_search_row
        row.set_active(False)
        row.set_active(True)
        self.chat.side_effect = answer('Third.')
        self.send(tab, 'Three')
        self.waiting(tab)
        self.assertIs(self.record(tab)['askSearch'], True)
        self.assertEqual(tab.options_panel.search_switched, 0)
        self.click(self.button(self.cards(tab, 'web_search')[-1], _('No')))
        self.settled(tab)
        self.chat.side_effect = answer('Fourth.')
        self.send(tab, 'Four')
        self.settled(tab)
        self.assertNotIn('askSearch', self.record(tab))
        self.assertFalse([tool for tool in self.chat.call_args.kwargs['tools'] if tool['type'] == 'web_search'])
        card = self.permit(tab)
        pump_until(lambda: self.notes(tab).get(card.row.id, '').startswith('Not allowed earlier in this chat'), timeout=WAIT)

    def test_switched_by_hand_is_kept_with_the_draft(self):
        window, tab = self.window()
        row = tab.options_panel.web_search_row
        row.set_active(False)
        row.set_active(True)
        self.type(tab, 'Unsent')
        panel = tab.read_draft()['settings']['panel']
        self.assertEqual((panel['search_switched'], sorted(panel['tool_names'])), (True, self.BOTH))
        self.assertEqual(panel['started'], ['fetch_url'])
        tab.draft.restoring = True
        tab.editor.restore_draft(tab.read_draft())
        tab.draft.restoring = False
        self.assertEqual((tab.options_panel.search_switched, tab.options_panel.started), (1, {'fetch_url'}))

    def test_a_model_said_to_take_no_tools_is_sent_neither_and_one_switched_by_hand_is(self):
        self.stack.enter_context(provider_patch('show_model', return_value={'capabilities': ['completion']}))
        _window, tab = self.window()
        panel = tab.options_panel
        pump_until(lambda: panel.tool_support is False, timeout=WAIT)
        self.assertEqual((panel.tool_names(), panel.tools_notice.get_visible(), panel.tools_on()[0]), ([], False, 0))
        self.chat.side_effect = answer('Plain.')
        self.send(tab, 'Hi')
        self.settled(tab)
        self.reply(tab, 'Plain.')
        self.assertEqual(tab.error, '')
        self.assertNotIn('toolNames', self.record(tab))
        self.assertFalse(self.chat.call_args.kwargs.get('tools'))
        self.assertEqual(self.cards(tab), [])
        # The person's own choice is sent, as any tool switched on is.
        self.switch(tab, 'kit_read')
        self.chat.side_effect = answer('With one.')
        self.send(tab, 'Read')
        self.settled(tab)
        self.assertEqual(self.record(tab)['toolNames'], ['kit_read'])

    def test_a_host_that_cannot_search_is_sent_the_page_tool_alone_and_nothing_is_asked(self):
        with patch.object(OllamaProvider, 'capabilities',
                          dataclasses.replace(OllamaProvider.capabilities, web_search=False)):
            _window, tab = self.window()
            self.send(tab, 'Hi')
            self.settled(tab)
            self.reply(tab, 'An answer')
            self.assertEqual(self.record(tab)['toolNames'], ['fetch_url'])
            self.assertEqual([tool['function']['name'] for tool in self.chat.call_args.kwargs['tools']], ['fetch_url'])
            self.assertEqual(self.cards(tab), [])

    def test_a_chat_reopened_has_what_its_last_turn_had(self):
        window, tab = self.window()
        tab.options_panel.web_search_row.set_active(False)
        tab.options_panel._tool_switches['fetch_url'].set_active(False)
        self.chat.side_effect = answer('Plain.')
        self.send(tab, 'No tools')
        self.settled(tab)
        session = tab.session_id
        self.close_tab(tab)
        again = self.reopen(window, session)
        self.settled(again)
        self.assertEqual(again.options_panel.tool_names(), [])
        self.assertFalse(again.options_panel.web_search_row.get_active())


class OpenAIViewCase(ToolCase):
    """A window with an OpenAI host that answers on this machine with a reply as kept."""
    ABLE, UNABLE = 'gpt-5.4-nano', 'gpt-4.1-nano'

    def setUp(self):
        lines = json.loads((Path(__file__).parent / 'fixtures' / 'openai_search.json').read_text(encoding='utf-8'))
        fixture = test_openai.Server([line.encode() for line in lines['open']])
        self.addCleanup(fixture.close)
        self.server = fixture.server
        self.server.models = {'data': [{'id': name} for name in (self.ABLE, self.UNABLE)]}
        moved = patch.object(OpenAIProvider, 'fixed_url', fixture.host)
        moved.start()
        self.addCleanup(moved.stop)
        super().setUp()
        self.host = self.storage.save_host('OpenAI', fixture.host, provider='openai_official',
                                           api_key='sk-openai-test', session_only=True)

    def choose(self, tab, model):
        tab.chat_input.select_model(model)
        test_ui.wait_for_model(tab, model)

    def on_openai(self):
        """A window's tab on the OpenAI host, its models listed."""
        _window, tab = self.window()
        panel = tab.options_panel
        pump_until(lambda: self.host['id'] in [host['id'] for host in panel.host_list], timeout=WAIT)
        panel.host_dropdown.set_selected([host['id'] for host in panel.host_list].index(self.host['id']))
        pump_until(lambda: tab.chat_input.get_selected_model() in (self.ABLE, self.UNABLE), timeout=WAIT)
        return tab

    def requests(self):
        """The body of each request for a response, in order."""
        return [body for path, body, _key in self.server.received if path == '/v1/responses']


class OpenAIDocumentViewTests(OpenAIViewCase):
    """A PDF on an OpenAI host (WP-319): the composer takes it, and it goes with its turn and with the next."""

    def test_a_pdf_is_taken_and_sent_with_its_turn_and_the_next(self):
        tab = self.on_openai()
        self.choose(tab, self.ABLE)
        composer = tab.chat_input
        pump_until(lambda: composer.document_support, timeout=WAIT)
        path = os.path.join(self.temp.name, 'birds.pdf')
        Path(path).write_bytes(TWO_PAGES)
        composer.import_images([path])
        pump_until(lambda: composer.document_pages() == {encoded(): 2} and not composer.pending_imports, timeout=WAIT)
        self.assertTrue({'birds.pdf', '2 pages'} <= set(texts(composer.image_preview_box)))
        held = {'role': 'user', 'content': [
            {'type': 'input_file', 'filename': 'document.pdf', 'file_data': 'data:application/pdf;base64,' + encoded()},
            {'type': 'input_text', 'text': 'What colour is the heron?'}]}
        for count, prompt in enumerate(('What colour is the heron?', 'And the kettle?'), 1):
            self.send(tab, prompt)
            pump_until(lambda count=count: len(self.requests()) == count, timeout=WAIT)
            self.settled(tab)
        first, second = self.requests()
        self.assertEqual(first['input'], [held])
        self.assertEqual((second['input'][0], second['input'][-1]), (held, {'role': 'user', 'content': 'And the kettle?'}))
        # Nothing of the file's own name is in a request.
        self.assertNotIn('birds', json.dumps([first, second]))


class OpenAISearchViewTests(OpenAIViewCase):
    """The host's search on an OpenAI host (WP-318): the switch for a model that can and not for one that cannot, the
    model's own citations drawn as links in its text, which is as it wrote it, and the sources it cites listed under
    it."""

    def test_the_switch_the_question_the_links_and_the_sources(self):
        # The question is asked where a person set it so: the window's default allows the search unasked (WP-410).
        self.storage.db.settings.set('approval.host_search', 'always')
        tab = self.on_openai()
        panel = tab.options_panel
        self.choose(tab, self.UNABLE)
        pump_until(lambda: panel.capabilities.tools and not panel.web_search_list.get_visible(), timeout=WAIT)
        self.choose(tab, self.ABLE)
        pump_until(lambda: panel.web_search_list.get_visible(), timeout=WAIT)
        self.assertFalse(panel.web_search_row.get_active())
        panel.web_search_row.set_active(True)
        self.send(tab, 'Which are the latest?')
        self.waiting(tab)
        self.assertEqual(self.requests(), [])
        self.click(self.button(self.card(tab, 'web_search'), _('Allow Once')))
        self.settled(tab)
        text = ('- Python — 3.15.3 — Dec. 8, 2026 ([python.org](https://www.python.org/downloads/release/python-3153/'
                '?utm_source=openai))  \n- Ruby — 4.0.10 — 2026-11-18 ([ruby-lang.org](https://www.ruby-lang.org/en/'
                'downloads/releases/))  \n- PHP — 8.6.1 — 17 Dec 2026 ([php.net](https://www.php.net/downloads.php'
                '?source=Y))')
        bubble = self.reply(tab, text)
        sources = [('Python Release Python 3.15.3 | Python.org',
                    'https://www.python.org/downloads/release/python-3153/?utm_source=openai'),
                   ('Ruby Releases | Ruby', 'https://www.ruby-lang.org/en/downloads/releases/'),
                   ('PHP: Downloads', 'https://www.php.net/downloads.php?source=Y')]
        pump_until(lambda: link_buttons(bubble.bubble_box) == sources, timeout=WAIT)
        for _title, address in sources:
            self.assertIn(f"<a href='{address}'>", bubble.markdown_view.get_first_child().get_label())
        pump_until(lambda: hasattr(bubble, '_stats_label'), timeout=WAIT)
        self.assertIn('Web searches: 2', bubble._stats_label.get_text())
        self.card(tab, 'web_search', count=3)  # the permit's, and one for each search
        body, = self.requests()
        self.assertEqual((body['tools'], body['max_tool_calls']), ([{'type': 'web_search'}], 5))
        # Not offered to the model that cannot, though the switch was on.
        self.choose(tab, self.UNABLE)
        pump_until(lambda: not panel.web_search_list.get_visible(), timeout=WAIT)
        self.assertNotIn('web_search', panel.tool_names())


if __name__ == '__main__':
    unittest.main()
