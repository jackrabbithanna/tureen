"""Responsive response allocation and separate recent history groups."""
import json
import unittest
from unittest.mock import patch
from gi.repository import Gdk, Gtk
from src import chat_run
from src.comparison import send_params
from src.engine import records as rec
from src.records import ModelTarget, RequestSettings
from src.widgets import timeline as tl
from src.widgets.comparison_view import ComparisonTab
from provider_fixture import provider_patch
import test_ui
from test_ui import not_on_broadway, pump_until
import store_reads


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class ResponseLayoutTests(unittest.TestCase):
    tearDown = test_ui.UITests.tearDown
    make_window = test_ui.UITests.make_window

    def setUp(self):
        test_ui.UITests.setUp(self)
        # Keep width assertions independent of sidebar transition frames.
        settings = Gtk.Settings.get_default()
        animations = settings.get_property('gtk-enable-animations')
        self.addCleanup(settings.set_property, 'gtk-enable-animations', animations)
        settings.set_property('gtk-enable-animations', False)

    def compared(self, prompt, answers=('A short answer.', 'Another answer.')):
        """The session of a comparison run through the engine, its two targets answering `answers`."""
        host = self.storage.get_all_hosts()[0]
        said = dict(zip(('test', 'two'), answers))
        engine = self.runtime.engine
        with patch.object(self.context.services.catalog, 'models', return_value=[(name, None) for name in said]), \
                provider_patch('chat', side_effect=lambda host=None, **kwargs: iter(
                    [dict(message={'content': said[kwargs['model']]}, done=True)])):
            task = engine.send(send_params(RequestSettings(), [dict(host_id=host['id'], model=model) for model in said],
                                           prompt))
            pump_until(lambda: engine.get_task({'id': task['id']})['status']['state'] in rec.TERMINAL)
        pump_until(lambda: self.context.services.models.active == {})
        return task['contextId']

    def chatted(self, prompt, said='A short answer.'):
        """The session of a chat turn run through the engine, the model answering `said`."""
        host = self.storage.get_all_hosts()[0]
        engine = self.runtime.engine
        settings = RequestSettings(ModelTarget(host['id'], host['hostname'], 'test'))
        with provider_patch('chat', side_effect=lambda host=None, **kwargs: iter(
                [dict(message={'content': said}, done=True)])):
            task = engine.send(chat_run.send_params(settings, prompt))
            pump_until(lambda: engine.get_task({'id': task['id']})['status']['state'] in rec.TERMINAL)
        pump_until(lambda: self.context.services.models.active == {})
        return task['contextId']

    def drawn(self, window, session, kind):
        """The chat `session` opened in the window, and the widget of its last row of `kind`."""
        tab = window.open_chat_tab(store_reads.conversation_page(self.storage, session))
        self.tabs.append(tab)
        pump_until(lambda: not tab.loading)
        row = [row_id for row_id, found in tab.timeline.rows() if found == kind][-1]
        pump_until(lambda: tab.timeline.row_widget(row) is not None)
        return tab, tab.timeline.row_widget(row)

    def resize(self, window, width):
        window.set_default_size(width, 900)
        window.split_view.set_show_sidebar(False)
        window.present()
        pump_until(lambda: width - 20 <= window.get_width() <= width)
        # Crossing the sidebar breakpoint may reveal it during allocation.
        window.split_view.set_show_sidebar(False)

    @not_on_broadway
    def test_chat_code_and_api_details_use_available_width_and_resize(self):
        window, _first = self.make_window()
        code = 'result = combine(' + ', '.join('argument_' + str(i) for i in range(6)) + ')'
        tab, reply = self.drawn(window, self.chatted('Code?', '```python\n' + code + '\n```'), tl.ASSISTANT)
        bubble = reply.bubble
        self.resize(window, 520)
        pump_until(lambda: getattr(bubble.markdown_view.get_first_child(), '_raw_code', None) == code
                   and bubble.bubble_box.get_width() > 300)
        block = bubble.markdown_view.get_first_child()
        scrolled = block._code_scrolled
        narrow = bubble.bubble_box.get_width()
        pump_until(lambda: scrolled.get_hadjustment().get_upper() > scrolled.get_hadjustment().get_page_size())
        self.resize(window, 1100)
        pump_until(lambda: bubble.bubble_box.get_width() > narrow + 400)
        pump_until(lambda: scrolled.get_hadjustment().get_upper() <= scrolled.get_hadjustment().get_page_size() + 1)
        self.assertGreater(bubble.bubble_box.get_width(), bubble.get_width() - 60)
        width = bubble.bubble_box.get_width()
        bubble.append_thinking('Thinking about the response. ' * 100)
        bubble.thinking_expander.set_expanded(True)
        pump_until(lambda: bubble.thinking_label.get_mapped())
        self.assertAlmostEqual(bubble.bubble_box.get_width(), width, delta=2)
        details = dict(model='test', prompt='A long request ' * 80, host='https://' + 'host-' * 100 + '.test')
        bubble.set_api_details(details)
        bubble.api_expander.set_expanded(True)
        api = bubble.api_markdown_view.get_first_child()
        self.resize(window, 360)
        pump_until(lambda: api._code_scrolled.get_width() > 0 and bubble.bubble_box.get_width() < 360)
        adjustment = api._code_scrolled.get_hadjustment()
        pump_until(lambda: adjustment.get_upper() <= adjustment.get_page_size() + 1)
        self.assertEqual(json.loads(api._raw_code), details)
        self.assertEqual(block._raw_code, code)
        outer = tab.timeline.scrolled.get_hadjustment()
        self.assertLessEqual(outer.get_upper(), outer.get_page_size() + 1)

    @not_on_broadway
    def test_comparison_responses_fill_equal_columns_and_resize(self):
        window, first = self.make_window()
        code = 'result = combine(first_argument, second_argument)'
        session = self.compared('Compare layouts', ('```python\n' + code + '\n```', 'A short answer.'))
        tab = window._add_tab(ComparisonTab(self.context, self.runtime.engine,
                                            saved=store_reads.conversation_page(self.storage, session)))
        self.tabs.append(tab)
        pump_until(lambda: len(tab.results) == 2)
        self.resize(window, 900)
        bubbles = [value[1] for value in tab.results.values()]
        pump_until(lambda: tab._wide and all(b.bubble_box.get_width() > 300 for b in bubbles))
        widths = [b.bubble_box.get_width() for b in bubbles]
        self.assertAlmostEqual(*widths, delta=2)
        for box, bubble, stop in tab.results.values():
            self.assertGreater(bubble.bubble_box.get_width(), box.get_width() - 60)
        self.resize(window, 1250)
        pump_until(lambda: all(b.bubble_box.get_width() > previous + 140 for b, previous in zip(bubbles, widths)))
        scrolled = bubbles[0].markdown_view.get_first_child()._code_scrolled
        pump_until(lambda: scrolled.get_hadjustment().get_upper() <= scrolled.get_hadjustment().get_page_size() + 1)
        self.assertAlmostEqual(bubbles[0].bubble_box.get_width(), bubbles[1].bubble_box.get_width(), delta=2)
        self.resize(window, 360)
        pump_until(lambda: not tab._wide and tab.result_selector.get_visible())
        self.assertLess(bubbles[0].bubble_box.get_width(), 360)

    def test_long_user_messages_expand_when_window_grows(self):
        window, _first = self.make_window()
        _tab, bubble = self.drawn(window, self.chatted('Preserve the original text while resizing. ' * 40), tl.USER)
        self.resize(window, 520)
        pump_until(lambda: bubble.label.get_width() > 200)
        before = bubble.label.get_width()
        self.resize(window, 1000)
        pump_until(lambda: bubble.label.get_width() > before + 300)

    def test_recent_chats_and_comparisons_stay_separate_when_pinned_and_refreshed(self):
        window, first = self.make_window()
        pump_until(lambda: store_reads.settled(self.storage))
        db = self.storage.db
        made = {}
        for name, stamp in [('old-chat', 30), ('new-chat', 50), ('old-comparison', 20), ('new-comparison', 40)]:
            made[name] = self.chatted(name) if name.endswith('chat') else self.compared(name)
            with db._get_conn() as conn:
                conn.execute('UPDATE sessions SET updated_at=? WHERE id=?', (stamp, made[name]))
                conn.commit()
        window.load_history_sidebar()
        pump_until(lambda: all(id in window.chat_rows for id in made.values()))
        def ids(section):
            rows = [item for item in window.chat_rows.values() if item.get_section() == section]
            return [item.chat_id for item in sorted(rows, key=lambda item: item.get_section_index())]
        self.assertEqual(ids(window.recent_chats_section), [made['new-chat'], made['old-chat']])
        self.assertEqual(ids(window.recent_comparisons_section), [made['new-comparison'], made['old-comparison']])
        window.pin_chat(made['old-comparison'])
        pump_until(lambda: window.chat_rows[made['old-comparison']].get_section() == window.pinned_section)
        window.pin_chat(made['old-comparison'])
        pump_until(lambda: window.chat_rows[made['old-comparison']].get_section() == window.recent_comparisons_section)
        self.assertEqual(ids(window.recent_comparisons_section), [made['new-comparison'], made['old-comparison']])
        self.assertEqual(ids(window.recent_chats_section), [made['new-chat'], made['old-chat']])
