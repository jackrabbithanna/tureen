"""The comparison tab as a person sees it: Stop All while a run is checked, searched, answered or taken up again;
each column drawn once though its follower joins again; what the tab refuses before anything is stored; a run
stopped column by column; Run Again of a run another client started."""
import base64
import threading
import unittest
from unittest.mock import patch

from gi.repository import Gdk, GLib, Gtk

import test_ui
import walkthroughs as walks
from engine_kind import until
from provider_fixture import provider_patch
from src.comparison import send_params
from src.engine import events as ev
from src.engine import records as rec
from src.engine.reader import SessionReader
from src.knowledge import DEFAULT_RAG
from src.providers import ProviderError, RequestCancelled
from src.records import RequestSettings, WireOptions
from src.widgets.comparison_view import ComparisonTab
from test_ui import pump_until
import store_reads
import window_modes
from src import chat_run
from test_chat_run import REPLAYED

# A 1x1 PNG, as an attachment is held.
PNG = base64.b64encode(Gdk.MemoryTexture.new(1, 1, Gdk.MemoryFormat.R8G8B8A8, GLib.Bytes.new(bytes([255, 0, 0, 255])),
                                             4).save_to_png_bytes().get_data()).decode('ascii')
KNOWLEDGE = dict(DEFAULT_RAG, enabled=True, config_id='config', host='http://127.0.0.1:9', model='embed',
                 collection_ids=['source'])


def ending(bubble):
    """How a column says it ended, below its answer: the label that says it stopped or failed."""
    found, child = [], bubble.bubble_box.get_first_child()
    while child is not None:
        if isinstance(child, Gtk.Label) and child.get_text().startswith(('Stopped', 'Failed')):
            found.append(child.get_text())
        child = child.get_next_sibling()
    return found


def until_stopped(kwargs, before=()):
    """A chat that yields `before` and then waits to be stopped."""
    yield from before
    until(kwargs['cancellable'].is_cancelled, message='The column was never stopped')
    raise RequestCancelled()


class Holder(Gtk.Window):
    """A window that takes the tabs Run Again opens."""

    def __init__(self):
        super().__init__(default_width=1000, default_height=800)
        self.added = []

    def _add_tab(self, tab):
        self.added.append(tab)
        return tab


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class ComparisonViewTests(unittest.TestCase):
    setUp = test_ui.UITests.setUp

    def tearDown(self):
        for tab in self.tabs:
            tab.stop()
        pump_until(lambda: all(tab.request is None for tab in self.tabs), timeout=8)
        test_ui.UITests.tearDown(self)

    def window(self, tab=None):
        window = Holder()
        self.windows.append(window)
        if tab is not None:
            window.set_child(tab)
            window.present()
        return window

    def comparison_tab(self):
        """A comparison tab on screen with two targets on the first host, `test` and `two`, ready to send."""
        self.stack.enter_context(provider_patch('list_models', return_value=['test', 'two']))
        self.context.services.catalog.invalidate()
        tab = ComparisonTab(self.context, self.runtime.engine)
        self.tabs.append(tab)
        self.window(tab)
        pump_until(lambda: all(p.input.get_selected_model() for p in tab.targets))
        tab.targets[1].input.select_model('two')
        pump_until(lambda: all(not p.input.capabilities_loading for p in tab.targets) and
                   tab.chat_input.send_button.get_sensitive())
        tab.chat_input.entry.restore_draft('compare this')
        return tab

    def reopen(self, session_id):
        tab = ComparisonTab(self.context, self.runtime.engine, saved=store_reads.conversation_page(self.storage, session_id))
        self.tabs.append(tab)
        self.window(tab)
        pump_until(lambda: not tab.loading and len(tab.results) == 2)
        return tab

    def assertStopAll(self, tab):
        """Stop All is on screen and can be clicked."""
        button = tab.chat_input.send_button
        pump_until(button.get_mapped)
        self.assertTrue(button.get_sensitive())
        self.assertEqual(button.get_tooltip_text(), 'Stop All')

    def click_stop_all(self, tab):
        self.assertStopAll(tab)
        tab.chat_input.send_button.emit('clicked')
        pump_until(lambda: tab.request is None and store_reads.settled(self.storage), timeout=8)

    def state(self, tab):
        runs = self.runtime.engine.read_session({'contextId': tab.strategy.chat_id})['runs']
        return runs[-1]['state']

    def runs_stored(self):
        return self.storage.db.runs.list_runs()[1]

    def test_the_panel_offers_no_tools_as_before(self):
        # A comparison's panel is a single response's: no tools; its sources are offered.
        tab = self.comparison_tab()
        self.assertFalse(tab.options_panel.tools_box.get_visible())
        self.assertFalse(tab.options_panel.tools_available)
        self.assertTrue(tab.knowledge_control.get_visible())

    def test_discard_draft_empties_the_text_and_images_and_keeps_the_sources_query(self):
        tab = self.comparison_tab()
        tab.knowledge_control.query.set_text('Kept query')
        tab.chat_input.restore_images([PNG])
        tab.draft.changed()
        pump_until(lambda: tab.editor.discard_button.get_mapped() and tab.editor.discard_button.get_sensitive())
        tab.editor.discard_button.emit('clicked')  # Discard Draft
        pump_until(lambda: store_reads.settled(self.storage))
        self.assertEqual((tab.chat_input.entry.read_draft(), tab.chat_input.get_images()), ('', []))
        self.assertEqual(tab.knowledge_control.query.get_text(), 'Kept query')
        self.assertIsNone(store_reads.get_draft(self.storage, tab.draft.id))

    # Stop All.

    def test_stop_all_while_the_tab_checks_sends_nothing_and_keeps_the_form(self):
        from src import comparison
        tab = self.comparison_tab()
        checking, release = threading.Event(), threading.Event()
        check = comparison.check_targets

        def slow(*args, **kwargs):
            checking.set()
            release.wait(4)
            return check(*args, **kwargs)
        with patch('src.widgets.comparison_view.check_targets', slow), provider_patch('chat') as api:
            tab.chat_input.send_button.emit('clicked')
            self.assertTrue(checking.wait(4))
            self.assertStopAll(tab)
            tab.chat_input.send_button.emit('clicked')
            release.set()
            pump_until(lambda: tab.request is None)
            self.assertFalse(api.called)
        self.assertEqual(self.runs_stored(), 0)
        self.assertEqual((tab.chat_input.entry.read_draft(), tab.notice.get_visible()), ('compare this', False))
        self.assertTrue(tab.chat_input.entry.get_mapped() and tab.chat_input.entry.get_sensitive())
        self.assertEqual(tab.chat_input.send_button.get_tooltip_text(), 'Send Message')
        pump_until(lambda: self.context.services.models.active == {})

    def test_stop_all_while_the_run_checks_its_targets_stops_it_before_any_is_asked(self):
        tab = self.comparison_tab()
        asked, entered = [], threading.Event()
        catalog = self.context.services.catalog

        def models(connection, cancellable=None, refresh=False):
            # The run's check: the tab's own asks through the engine's `models/list`, which this does not stand in for.
            asked.append(connection)
            entered.set()
            until(cancellable.is_cancelled, message='The check was never stopped')
            raise RequestCancelled()
        with patch.object(catalog, 'models', side_effect=models), provider_patch('chat') as api:
            tab.chat_input.send_button.emit('clicked')
            self.assertTrue(entered.wait(4))
            pump_until(lambda: tab.request is not None and tab.request.task_id is not None)
            self.click_stop_all(tab)
            self.assertFalse(api.called)
        self.assertEqual(self.state(tab), rec.CANCELED)
        pump_until(lambda: self.context.services.models.active == {})

    def test_stop_all_while_the_run_searches_its_sources_stops_it_before_any_is_asked(self):
        tab = self.comparison_tab()
        tab.knowledge_control.load(KNOWLEDGE)
        entered = threading.Event()

        def search(options, query, cancel):
            entered.set()
            until(cancel.is_cancelled, message='The search was never stopped')
            raise RequestCancelled()
        knowledge = self.context.knowledge
        with patch.object(knowledge, 'check_sources', return_value={}), \
                patch.object(knowledge, 'retrieve', side_effect=search), provider_patch('chat') as api:
            tab.chat_input.send_button.emit('clicked')
            self.assertTrue(entered.wait(4))
            pump_until(lambda: tab.request is not None and tab.request.task_id is not None)
            self.click_stop_all(tab)
            self.assertFalse(api.called)
        self.assertEqual(self.state(tab), rec.CANCELED)
        pump_until(lambda: self.context.services.models.active == {})

    def test_stop_all_while_the_columns_stream_keeps_their_text(self):
        tab = self.comparison_tab()
        with provider_patch('chat', side_effect=lambda **kwargs: until_stopped(kwargs, [dict(
                message={'content': 'Half'}, done=False)])):
            tab.chat_input.send_button.emit('clicked')
            pump_until(lambda: len(tab.results) == 2 and all(view[1].full_text == 'Half'
                                                             for view in tab.results.values()))
            # Only Stop All is left of the editor while the columns answer.
            self.assertFalse(tab.chat_input.entry.get_mapped() or tab.options_panel.get_mapped())
            self.click_stop_all(tab)
        self.assertEqual(self.state(tab), rec.CANCELED)
        self.assertEqual([view[1].full_text for view in tab.results.values()], ['Half', 'Half'])
        # Once it has ended, the editor is gone and Run Again is there.
        self.assertFalse(tab.chat_input.send_button.get_mapped())
        self.assertTrue(tab.again_button.get_visible())
        pump_until(lambda: self.context.services.models.active == {})

    def test_a_session_opened_while_its_run_works_can_be_stopped(self):
        first = self.comparison_tab()
        with provider_patch('chat', side_effect=lambda **kwargs: until_stopped(kwargs, [dict(
                message={'content': 'Half'}, done=False)])):
            first.chat_input.send_button.emit('clicked')
            pump_until(lambda: len(first.results) == 2 and all(view[1].full_text == 'Half'
                                                               for view in first.results.values()))
            second = self.reopen(first.strategy.chat_id)
            self.assertIsNotNone(second.request)
            self.click_stop_all(second)
            pump_until(lambda: first.request is None)
        self.assertEqual(self.state(second), rec.CANCELED)
        self.assertEqual([view[1].full_text for view in second.results.values()], ['Half', 'Half'])
        pump_until(lambda: self.context.services.models.active == {})

    # Drawing.

    def test_a_column_is_drawn_once_though_its_follower_joins_again(self):
        tab = ComparisonTab(self.context, self.runtime.engine)
        self.tabs.append(tab)
        walk = walks.comparison()
        a = walks.ident('a')
        reasoning, message = walks.ident('reasoning'), walks.ident('message')
        tab.session = SessionReader(walk.thread_id)
        reader, _changes = tab.session.add_run(walk.task_id)
        tab._positions[walk.task_id] = 0

        def feed(*pairs):
            for sequence, event in pairs:
                reader.feed(sequence, event)
            tab._draw(walk.task_id)

        def bubble():
            return tab.results[(walk.task_id, 0)][1]
        feed(*walk.events[:3], (4, ev.reasoning_start(reasoning, a)), (5, ev.reasoning_message_start(reasoning, a)),
             (None, ev.reasoning_message_content(reasoning, 'Hmm, ', a)))
        self.assertEqual(bubble().thinking_text, 'Hmm, ')
        # Joined again: what is open is cut back to where it began, drawn so, and then sent again whole.
        reader.rejoin()
        feed()
        self.assertEqual(bubble().thinking_text, '')
        feed((None, ev.reasoning_message_content(reasoning, 'Hmm, blue', a)))
        self.assertEqual(bubble().thinking_text, 'Hmm, blue')
        self.assertEqual(bubble().thinking_label.get_label(), 'Hmm, blue')
        feed((6, ev.reasoning_message_end(reasoning, a)), (7, ev.reasoning_end(reasoning, a)),
             (8, ev.text_message_start(message, subagent_run_id=a)), (None, ev.text_message_content(message, 'Blue', a)))
        self.assertEqual(bubble().full_text, 'Blue')
        reader.rejoin()
        feed()
        feed((None, ev.text_message_content(message, 'Blue bells', a)))
        self.assertEqual((bubble().full_text, bubble().thinking_text), ('Blue bells', 'Hmm, blue'))
        feed((None, ev.text_message_content(message, ' grow wild.', a)))
        self.assertEqual(bubble().full_text, 'Blue bells grow wild.')

    # What the tab refuses before anything is stored.

    def test_sources_refused_in_the_tab_are_a_notice_and_nothing_is_stored(self):
        tab = self.comparison_tab()
        options = dict(KNOWLEDGE, config_id='gone')
        tab.knowledge_control.load(options)
        with self.assertRaises(Exception) as refused:
            self.context.knowledge.check_sources(options, 'compare this')
        with provider_patch('chat') as api, patch.object(self.context.knowledge, 'retrieve') as search:
            tab.chat_input.send_button.emit('clicked')
            pump_until(lambda: tab.request is None and store_reads.settled(self.storage))
            self.assertFalse(api.called or search.called)
        self.assertEqual(tab.notice.get_text(), str(refused.exception))
        self.assertEqual(self.runs_stored(), 0)
        self.assertEqual(tab.chat_input.entry.read_draft(), 'compare this')
        self.assertTrue(tab.chat_input.entry.get_mapped() and tab.target_box.get_mapped())
        pump_until(lambda: self.context.services.models.active == {})

    # Stopped column by column.

    def test_a_run_stopped_column_by_column_is_drawn_stopped_and_one_with_a_failure_failed(self):
        for failing in (False, True):
            with self.subTest(failing=failing):
                tab = self.comparison_tab()

                def chat(**kwargs):
                    if failing and kwargs['model'] == 'two':
                        def broken():
                            yield dict(message={'content': 'Half'}, done=False)
                            raise ProviderError('The model stopped answering.')
                        return broken()
                    return until_stopped(kwargs, [dict(message={'content': 'Half'}, done=False)])
                with provider_patch('chat', side_effect=chat):
                    tab.chat_input.send_button.emit('clicked')
                    pump_until(lambda: len(tab.results) == 2 and all(
                        view[1].full_text == 'Half' for view in tab.results.values()))
                    first, second = tab.results.values()
                    pump_until(first[2].get_visible)
                    first[2].emit('clicked')
                    if not failing:
                        pump_until(lambda: not first[2].get_visible())
                        second[2].emit('clicked')
                    pump_until(lambda: tab.request is None and store_reads.settled(self.storage), timeout=8)
                ended = ['Stopped', 'Failed: The model stopped answering.'] if failing else ['Stopped', 'Stopped']
                self.assertEqual(self.state(tab), rec.FAILED if failing else rec.CANCELED)
                for drawn in (tab, self.reopen(tab.strategy.chat_id)):
                    self.assertEqual([ending(view[1]) for view in drawn.results.values()], [[said] for said in ended])
                    self.assertFalse(drawn.notice.get_visible())
                    self.assertTrue(drawn.again_button.get_visible())
                pump_until(lambda: self.context.services.models.active == {})

    def test_a_column_cut_off_as_it_reasoned_is_drawn_failed_in_words_and_the_other_answers(self):
        # WP-241: that column alone fails, in words; the run is answered by the other.
        tab = self.comparison_tab()

        def chat(**kwargs):
            if kwargs['model'] == 'two':
                return iter([dict(message={'content': '', 'thinking': REPLAYED}, done=False),
                             dict(message={'content': ''}, done=True, done_reason='length', eval_count=4096)])
            return iter([dict(message={'content': 'Blue.'}, done=False),
                         dict(message={'content': ''}, done=True, done_reason='stop')])
        failed = 'Failed: ' + chat_run.cut_reasoning_words(None, True)
        with provider_patch('chat', side_effect=chat):
            tab.chat_input.send_button.emit('clicked')
            pump_until(lambda: tab.request is None and store_reads.settled(self.storage) and len(tab.results) == 2
                       and [ending(view[1]) for view in tab.results.values()] == [[], [failed]], timeout=8)
        pump_until(lambda: self.state(tab) == rec.COMPLETED, timeout=8)
        pump_until(lambda: list(tab.results.values())[0][1].full_text == 'Blue.', timeout=8)
        drawn = self.reopen(tab.strategy.chat_id)
        pump_until(lambda: [ending(view[1]) for view in drawn.results.values()] == [[], [failed]], timeout=8)
        pump_until(lambda: self.context.services.models.active == {})

    def test_a_reopened_session_saves_no_draft_until_a_target_is_chosen(self):
        self.stack.enter_context(provider_patch('list_models', return_value=['test', 'two']))
        host = self.storage.get_all_hosts()[0]
        targets = [dict(host_id=host['id'], model=model) for model in ('test', 'two')]
        with provider_patch('chat', side_effect=lambda **kwargs: iter([dict(message={'content': 'answer'}, done=True)])):
            task = self.runtime.engine.send(send_params(RequestSettings(), targets, 'compare this'))
            until(lambda: self.runtime.engine.get_task({'id': task['id']})['status']['state'] in rec.TERMINAL)
        session = task['contextId']
        tab = self.reopen(session)
        # Its pickers settle on the first host's first model: no choice of the person's.
        pump_until(lambda: all(p.input.get_selected_model() and not p.input.capabilities_loading for p in tab.targets))
        tab.draft.flush()
        pump_until(lambda: store_reads.settled(self.storage))
        self.assertIsNone(store_reads.get_draft(self.storage, session))
        self.assertFalse(tab.draft.dirty)
        # A model the person picks is kept as the session's draft.
        tab.targets[1].input.select_model('two')
        pump_until(lambda: tab.draft.dirty)
        tab.draft.flush()
        pump_until(lambda: store_reads.settled(self.storage))
        self.assertEqual([target['model'] for target in store_reads.get_draft(self.storage, session)['targets']], ['test', 'two'])

    # Run Again.

    def test_run_again_of_a_run_another_client_started_saves_no_draft(self):
        self.stack.enter_context(provider_patch('list_models', return_value=['test', 'two']))
        host = self.storage.get_all_hosts()[0]
        targets = [dict(host_id=host['id'], model=model) for model in ('test', 'two')]
        settings = RequestSettings(wire=WireOptions(options={'temperature': 0.5}))
        with provider_patch('chat', side_effect=lambda **kwargs: iter([dict(message={'content': 'answer'}, done=True)])):
            # Started with no editor: as a tool's call starts it.
            task = self.runtime.engine.send(send_params(settings, targets, 'compare this'))
            until(lambda: self.runtime.engine.get_task({'id': task['id']})['status']['state'] in rec.TERMINAL)
        session = task['contextId']
        tab = self.reopen(session)
        holder = tab.get_root()
        def kept():
            tab.draft.flush()
            pump_until(lambda: store_reads.settled(self.storage))
            return {key: value for key, value in (store_reads.get_draft(self.storage, session) or {}).items() if key != 'updated_at'}
        saved = kept()
        before, revision, dirty = tab.options_panel.snapshot_draft(), tab.draft.revision, tab.draft.dirty
        tab.again_button.emit('clicked')
        # Loading the run's settings into the panel to read them is no edit of this session's draft.
        self.assertEqual((tab.draft.revision, tab.draft.dirty), (revision, dirty))
        self.assertEqual(tab.options_panel.snapshot_draft(), before)
        pump_until(lambda: holder.added)
        again, = holder.added
        self.tabs.append(again)
        self.assertEqual(again.chat_input.entry.read_draft(), 'compare this')
        self.assertEqual(again.options_panel.temperature_entry.get_text(), '0.5')
        # What the tab keeps of its editor is as it was: nothing of that run's.
        self.assertEqual(kept(), saved)
        self.assertNotIn('0.5', str(saved))


# The tests run again with no database connection (`window_modes`): the window's calls over a socket, the store
# guarded. Those of history, drafts, artifacts and sessions; `test_window_modes` holds the tables to the tests.
class EngineTargetsTests(unittest.TestCase):
    """The window's answers to `check_targets`, from the engine's calls."""

    def test_a_connection_can_send_nothing_and_a_refusal_or_a_cancel_is_the_provider_s(self):
        from unittest.mock import Mock
        from gi.repository import Gio
        from src.comparison import EngineTargets
        from src.engine.errors import HostNotFoundError
        engine = Mock()
        engine.list_models.side_effect = HostNotFoundError('There is no such host.')
        targets = EngineTargets(engine)
        connection = targets.connection({'provider': 'ollama', 'hostname': 'http://127.0.0.1:9', 'id': 'h'})
        self.assertIsNone(connection.transport)
        with self.assertRaisesRegex(ProviderError, 'There is no such host.'):
            targets.models(connection)
        cancel = Gio.Cancellable()
        cancel.cancel()
        engine.reset_mock()
        for ask in (lambda: targets.models(connection, cancel), lambda: targets.details(connection, 'm', cancel)):
            with self.assertRaises(RequestCancelled):
                ask()
        self.assertEqual((engine.list_models.call_count, engine.get_model.call_count), (0, 0))


NO_DATABASE = {'ComparisonViewTests': (
    'test_discard_draft_empties_the_text_and_images_and_keeps_the_sources_query',
    'test_a_reopened_session_saves_no_draft_until_a_target_is_chosen')}
NO_DATABASE_EXCLUDED: dict = {}
window_modes.no_database(globals(), NO_DATABASE, NO_DATABASE_EXCLUDED)


if __name__ == '__main__':
    unittest.main()
