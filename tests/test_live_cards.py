"""The reply `generate_text` reads, seen in its call's card as it comes (WP-371): in an agent's timeline and in a chat's,
from a real window over a real engine, the hosts scripted. What is kept of it is tested in test_live_reply.py. Needs a
display."""
from gettext import gettext as _
import threading
import time
import unittest
from unittest.mock import patch

from gi.repository import Gdk

from src.engine import records as rec
from src.providers import RequestCancelled
from src.tools import executor
from src.widgets import timeline as tl
from test_agent_view import AgentCase, made
from test_chat_view import ToolCase, answer, calls, done, piece, script, texts
from test_ui import pump_until

WAIT = 15


class Writer:
    """A host's reply given a piece at a time, as the test lets each go (`give`)."""

    def __init__(self, *chunks):
        self.chunks, self.gate = chunks, threading.Semaphore(0)

    def give(self, count=1):
        self.gate.release(count)

    def __call__(self, **kwargs):
        for chunk in (*self.chunks, done(prompt_eval_count=1, eval_count=1)):
            until = time.monotonic() + WAIT
            while not self.gate.acquire(timeout=0.02):
                if kwargs['cancellable'].is_cancelled():
                    raise RequestCancelled()
                if time.monotonic() > until:
                    raise AssertionError('The writer was never let go on')
            yield chunk


class LiveCase:
    """Two views' common ground: the writers by their prompt, and what a call's card shows of its reply."""

    def setUp(self):
        super().setUp()
        for name in ('OUTPUT_SECONDS', 'PROGRESS_SECONDS'):  # each piece told, whatever the pace
            self.stack.enter_context(patch.object(executor, name, 0.0))

    def host(self, writers, *replies):
        """A host that gives each of `writers` for its prompt, and `replies` in order to the run's own requests."""
        run = script(*replies)
        return lambda **kwargs: writers.get(kwargs['messages'][-1]['content'], run)(**kwargs)

    def asked(self, *prompts):
        host = self.storage.get_all_hosts()[0]['name']
        return calls(*(made('generate_text', model={'host': host, 'name': 'test'}, prompt=prompt) for prompt in prompts))

    def of(self, tab, prompt):
        """The card of the call that asks `prompt`, looked up now and brought into view; None until it is drawn."""
        row = next((row for row in tab.timeline.store
                    if row.kind == tl.TOOL and prompt in (row.fields.get('arguments') or '')), None)
        if row is None:
            return None
        if tab.timeline.row_widget(row.id) is None:
            tab.timeline.show_row(row.id)
        return tab.timeline.row_widget(row.id)

    def live(self, tab, prompt):
        """What the call's card shows of its reply: (its line, its text or None); None for nothing."""
        card = self.of(tab, prompt)
        if card is None or card.reply is None or not card.reply.get_visible():
            return None
        text = card.output.get_buffer().get_property('text') \
            if card.output_window is not None and card.output_window.get_visible() else None
        return card.reply_title.get_text(), text

    def comes(self, tab, prompt, text):
        pump_until(lambda: self.live(tab, prompt) == (_('Output so far'), text), timeout=WAIT)

    def thinks(self, tab, prompt):
        def shown():
            found = self.live(tab, prompt)
            return found is not None and found[1] is None and found[0].startswith(_('Thinking...') + ' · ') \
                and found[0].endswith('s')
        pump_until(shown, timeout=WAIT)

    def grows(self, tab, writer):
        """The one call of `Write.` watched from its reasoning to its result."""
        writer.give()
        self.thinks(tab, 'Write.')
        writer.give()
        self.comes(tab, 'Write.', '<b>One</b> ')
        writer.give()
        self.comes(tab, 'Write.', '<b>One</b> two ')
        card = self.of(tab, 'Write.')
        self.assertTrue(card.output.get_monospace() and not card.output.get_editable())
        self.assertNotIn('ponderosa', ' '.join(texts(card)))
        # In its card and in no row of its own.
        self.assertEqual([row for row in tab.timeline.store if row.kind == tl.NOTE], [])
        writer.give(2)
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        pump_until(lambda: self.of(tab, 'Write.') is not None and self.of(tab, 'Write.').state.get_text() == _('Done')
                   and self.live(tab, 'Write.') is None, timeout=WAIT)

    WRITTEN = (piece(thinking='ponderosa'), piece('<b>One</b> '), piece('two '), piece('three'))


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class AgentCardTests(LiveCase, AgentCase):
    def test_a_reply_is_seen_growing_in_its_call_s_card_and_gives_way_to_the_result(self):
        window, _first = self.window()
        tab, writer = self.conductor(window), Writer(*self.WRITTEN)
        self.chat.side_effect = self.host({'Write.': writer}, self.asked('Write.'), answer('Asked.'))
        self.begin(tab, 'Ask a writer.')
        self.grows(tab, writer)
        self.assertIn('<b>One</b> two three', ' '.join(texts(self.of(tab, 'Write.').result)))

    def test_two_at_once_are_each_in_their_own_card_and_a_stopped_one_keeps_its_last_part(self):
        window, _first = self.window()
        tab = self.conductor(window)
        red, blue, grey = (Writer(piece(f'{word} one '), piece(f'{word} two ')) for word in ('red', 'blue', 'grey'))
        grey.chunks = (piece(thinking='ponderosa'),)
        self.chat.side_effect = self.host({'Red.': red, 'Blue.': blue, 'Grey.': grey},
                                          self.asked('Red.', 'Blue.', 'Grey.'), answer('Asked.'))
        self.begin(tab, 'Ask three writers.')
        for writer in (red, blue, grey):
            writer.give()
        self.comes(tab, 'Red.', 'red one ')
        self.comes(tab, 'Blue.', 'blue one ')
        self.thinks(tab, 'Grey.')
        blue.give()
        self.comes(tab, 'Blue.', 'blue one blue two ')
        self.comes(tab, 'Red.', 'red one ')
        self.click(tab.stop_button)
        self.reach(tab, rec.CANCELED)
        self.settled(tab)

        def kept(tab):
            for prompt, text in (('Red.', 'red one '), ('Blue.', 'blue one blue two ')):
                pump_until(lambda: self.of(tab, prompt) is not None
                           and self.of(tab, prompt).state.get_text() == _('Cancelled'), timeout=WAIT)
                self.comes(tab, prompt, text)
            # One that had only reasoned has nothing to keep.
            pump_until(lambda: self.of(tab, 'Grey.') is not None and self.live(tab, 'Grey.') is None, timeout=WAIT)
        kept(tab)
        session = tab.strategy.chat_id
        self.close_agent(tab)
        again = self.reopen(window, session)
        self.settled(again)
        kept(again)


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class ChatCardTests(LiveCase, ToolCase):
    def test_a_reply_is_seen_growing_in_its_call_s_card_and_gives_way_to_the_result(self):
        _window, tab = self.window()
        writer = Writer(*self.WRITTEN)
        self.switch(tab, 'generate_text')
        self.chat.side_effect = self.host({'Write.': writer}, self.asked('Write.'), answer('Asked.'))
        self.send(tab, 'Ask a writer.')
        self.grows(tab, writer)
        card = self.of(tab, 'Write.')
        self.assertTrue(card.expander.get_visible() and not card.expander.get_expanded())
        card.expander.set_expanded(True)
        self.assertIn('<b>One</b> two three', ' '.join(texts(card.result)))


if __name__ == '__main__':
    unittest.main()
