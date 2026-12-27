"""Count Exactly in a chat's context estimate (WP-349): shown where the host's type counts and a model is chosen; the count
in the estimate's place until the draft is changed, and why there is none; nothing counted unasked. A real window over a
real engine, the host's chat and count scripted. Needs a display."""
from dataclasses import replace
import threading
import time
import unittest
from unittest.mock import patch

from gi.repository import Gdk

from src.providers import LOCAL_SERVER, OllamaProvider, ProviderError
from provider_fixture import provider_patch
from test_chat_view import GIF, WAIT, ViewCase
from test_ui import pump_until

SAID = 'Counted by the host: 4321 tokens'


def pump(seconds):
    until = time.monotonic() + seconds
    pump_until(lambda: time.monotonic() > until, timeout=seconds + WAIT)


class CountCase(ViewCase):
    counts = True

    def setUp(self):
        super().setUp()
        self.stack.enter_context(patch.object(OllamaProvider, 'capabilities', replace(LOCAL_SERVER, exact_count=self.counts)))
        self.count = self.stack.enter_context(provider_patch('count', return_value=4321))

    def words(self, tab):
        return tab.editor.context_label.get_text()

    def says(self, tab, words):
        pump_until(lambda: words in self.words(tab), timeout=WAIT)

    def open(self, prompt='How long is it?'):
        window, tab = self.window()
        self.type(tab, prompt)
        tab.editor.show_page('context')
        self.says(tab, 'Estimated text')
        return window, tab


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class CountTests(CountCase):
    def test_the_count_stands_until_the_draft_is_changed(self):
        _window, tab = self.open()
        button = tab.editor.count_button
        self.assertIn('Nothing is answered', button.get_tooltip_text())
        self.click(button)
        self.says(tab, SAID)
        self.assertNotIn('Estimated', self.words(tab))
        self.assertEqual(self.count.call_args.kwargs['messages'][-1], {'role': 'user', 'content': 'How long is it?'})
        self.assertEqual((self.count.call_count, self.chat.call_count), (1, 0))
        self.type(tab, 'How long is it now?')
        self.says(tab, 'Estimated text')
        self.assertNotIn(SAID, self.words(tab))
        # With a chat behind it: the turns so far go along, and a sent draft has no count left.
        self.click(button)
        self.says(tab, SAID)
        self.click(tab.chat_input.send_button)
        self.settled(tab)
        self.assertNotIn(SAID, self.words(tab))
        tab.editor.show_page('context')  # folded away as the message was sent
        self.type(tab, 'And then?')
        self.click(button)
        self.says(tab, SAID)
        self.assertEqual([each['role'] for each in self.count.call_args.kwargs['messages']], ['user', 'assistant', 'user'])

    def test_a_picture_goes_along_and_an_edit_is_counted_in_its_message_s_place(self):
        _window, tab = self.window()
        self.send(tab, 'First')
        self.settled(tab)
        tab.editor.show_page('context')
        tab.chat_input.restore_images([GIF])
        self.type(tab, 'What is it?')
        self.click(tab.editor.count_button)
        self.count_of(tab, 1)
        self.assertEqual(self.count.call_args.kwargs['messages'][-1],
                         {'role': 'user', 'content': 'What is it?', 'images': [GIF]})
        tab.edit_message(tab.task_id)
        pump_until(lambda: tab.chat_input.entry.read_draft() == 'First', timeout=WAIT)
        self.says(tab, 'Estimated text')
        self.click(tab.editor.count_button)
        self.count_of(tab, 2)
        self.assertEqual(self.count.call_args.kwargs['messages'], [{'role': 'user', 'content': 'First'}])
        self.assertEqual(len(self.tasks(tab)), 1)

    def count_of(self, tab, times):
        pump_until(lambda: self.count.call_count == times and SAID in self.words(tab), timeout=WAIT)

    def test_a_failure_is_said_with_the_host_s_words(self):
        _window, tab = self.open()
        self.count.side_effect = ProviderError('Unknown parameter: x.')
        self.click(tab.editor.count_button)
        self.says(tab, 'The request could not be counted: Unknown parameter: x.')
        self.assertIn('Estimated text', self.words(tab))
        self.count.side_effect = None
        self.click(tab.editor.count_button)
        self.says(tab, SAID)

    def test_the_answer_of_a_draft_changed_meanwhile_is_dropped(self):
        _window, tab = self.open()
        going = threading.Event()
        self.addCleanup(going.set)

        def slow(**_kwargs):
            going.wait(WAIT)
            return 4321
        self.count.side_effect = slow
        self.click(tab.editor.count_button)
        self.says(tab, 'Counting…')
        self.assertFalse(tab.editor.count_button.get_sensitive())
        pump_until(lambda: self.count.call_count == 1, timeout=WAIT)
        self.type(tab, 'Another question.')
        self.says(tab, 'Estimated text')
        going.set()
        pump_until(lambda: tab.editor.count_button.get_sensitive(), timeout=WAIT)
        self.assertNotIn(SAID, self.words(tab))

    def test_nothing_is_counted_unasked(self):
        _window, tab = self.open()
        for text in ('One', 'One two', 'One two three'):
            self.type(tab, text)
            pump(0.6)
        tab.editor.fold()
        tab.editor.show_page('context')
        pump(0.6)
        self.assertEqual(self.count.call_count, 0)
        self.type(tab, '')
        pump_until(lambda: not tab.editor.count_button.get_sensitive(), timeout=WAIT)


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class NoCountTests(CountCase):
    """A host whose type counts nothing: today's composer."""
    counts = False

    def test_there_is_no_button(self):
        _window, tab = self.open()
        self.assertFalse(tab.editor.count_button.get_visible())
        tab.count_exactly()
        self.settled(tab)
        self.assertEqual(self.count.call_count, 0)


if __name__ == '__main__':
    unittest.main()
