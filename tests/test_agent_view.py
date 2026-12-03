"""The Agents section and its tab (WP-103): an agent's run sent, followed, steered, paused and stopped from a real
window over a real engine, the host's chat scripted and the kit's tools registered, and what is drawn and what the
engine holds asserted. The loop itself is tested in test_agent_loop.py. Needs a display."""
from gettext import gettext as _
import base64
import json
import threading
import unittest
import uuid
from dataclasses import replace
from unittest.mock import patch

from gi.repository import Gdk, Gio, GLib, Gtk

import store_reads
import test_ui
import window_modes
from src.agent import presets
from src.agent.request import send_params
from src.drafts import read_draft
from src.engine import events as ev
from src.engine import records as rec
from src.engine import reader as rd
from src.main import TureenApplication
from src.providers import OllamaProvider, ProviderError
from src.runtime import Runtime
from src.tools import READ, ToolResult
from src.widgets import timeline as tl
from src.widgets.agent_view import AgentTab, decide_result
from src.widgets.decision_view import DecisionTab
from src.widgets.chat_view import ChatTab
from src.widgets.image_view import ImageTab
from test_chat_view import (ALLOW, GIF, ToolCase, answer, calls, find, reasoning_alone, script, silent,
                            texts)
from test_ui import pump_until
from tool_kit import KitTool, kit_tools

WAIT = 15
# What a stuck loop's closing says (`agent.stuck.note`), and the turn limit's setting.
REPEATED = 'Stopped: the same tool call gave the same result four times running.'
TURNS = 'limits.max_turns'


def made(name, **arguments):
    """A call of `name`, as a host makes it."""
    return {'function': {'name': name, 'arguments': arguments}}


class Decided(KitTool):
    """Answers a decision's questions as `decide` does: its structured result holds the answers."""
    name, title, risk_class = 'kit_decide', 'Decided', READ
    description = 'Answer questions about a state.'
    input_schema = {'type': 'object', 'properties': {'state': {'type': 'string'}, 'questions': {'type': 'object'}},
                    'required': ['state', 'questions']}

    def run(self, args, ctx, cancel):
        self.calls.append(args)
        return ToolResult(structured={'answers': {'ready': {'type': 'noul', 'answer': 0.9, 'confidence': 0.75}},
                                      'model': 'test'}, summary='test answered 1 question.', model='test')


class Drawn(KitTool):
    """Makes an image as `generate_image` does: stored as an artifact, its handle in the structured result."""
    name, title, risk_class = 'kit_image', 'Drawn', READ
    description = 'Make an image.'
    input_schema = {'type': 'object', 'properties': {'prompt': {'type': 'string'}}, 'required': ['prompt']}

    def run(self, args, ctx, cancel):
        self.calls.append(args)
        handle = ctx.store_artifact('image', data=base64.b64decode(GIF), media_type='image/png')
        return ToolResult(artifact=handle, structured={'images': [handle]}, summary=f'Made {handle}.')


class Found(KitTool):
    """Finds passages as `search_collection` does."""
    name, title, risk_class = 'kit_passages', 'Found', READ
    description = 'Search a collection.'
    input_schema = {'type': 'object', 'properties': {'query': {'type': 'string'}}, 'required': ['query']}

    def run(self, args, ctx, cancel):
        self.calls.append(args)
        return ToolResult(structured={'hits': [{'title': 'Reference', 'text': 'A shared passage.', 'score': 0.9,
                                                'pages': []}]}, summary='1 passage.')


def shapes():
    return [Decided(), Drawn(), Found()]


class AgentCase(ToolCase):
    """A window whose Conductor has the product's default: its own source's tools on, the kit's registered beside
    them (each a source of its own) and off until a test switches them on."""

    def setUp(self):
        self.agents = []
        super().setUp()
        self.shapes = {tool.name: tool for tool in shapes()}
        self.kit.update(self.shapes)
        self.runtime.context.tools.register('shapes', self.shapes.values())
        self.context.directory.apply_tools(self.runtime.engine.list_tools())
        self.addCleanup(self.close_agents)

    def close_agents(self):
        for tab in self.agents:
            if not tab.closing:
                tab.stop()
        engine = self.runtime.engine
        pump_until(lambda: all(t['status']['state'] in rec.TERMINAL + rec.WAITING
                               for t in engine.list_tasks({'pageSize': 100})['tasks']), timeout=WAIT)
        for tab in self.agents:
            if not tab.closing:
                tab.close_session(lambda: None)
        pump_until(lambda: all(tab._disposed for tab in self.agents) and self.context.services.idle, timeout=WAIT)

    # Helpers.

    def conductor(self, window):
        tab = window.new_conductor_tab()
        return self.opened(tab)

    def opened(self, tab):
        self.agents.append(tab)
        pump_until(lambda: tab.picker.input.get_selected_model() == 'test' and not tab.picker.input._models_loading
                   and not tab.picker.input.capabilities_loading and not tab.loading and not tab.tools_unread()
                   and self.context.services.idle, timeout=WAIT)
        return tab

    def use(self, tab, *names):
        """Switch Tureen's tools `names` on, beside those on already."""
        for name in names:
            switch = tab.switches.switches[name]
            pump_until(lambda: switch.get_sensitive() and tab.tools_list.get_sensitive(), timeout=WAIT)
            switch.set_active(True)

    def on(self, tab):
        return [name for name, row in tab.switches.switches.items() if row.get_active()]

    def offered(self):
        """The names of the tools the host was offered last."""
        return [call['function']['name'] for call in self.chat.call_args.kwargs.get('tools') or ()]

    def default(self):
        return [tool['name'] for tool in self.runtime.engine.list_tools({'preset': presets.CONDUCTOR})['tools']]

    def begin(self, tab, task, *replies, tools=()):
        self.use(tab, *tools)
        if replies:
            self.chat.side_effect = script(*replies)
        tab.chat_input.entry.restore_draft(task)
        tab.draft.changed()
        self.click(tab.run_button)

    def newest(self, tab):
        pump_until(lambda: tab._newest() is not None, timeout=WAIT)
        return tab._newest().task_id

    def reach(self, tab, *states):
        task_id = self.newest(tab)
        pump_until(lambda: self.runtime.engine.get_task({'id': task_id})['status']['state'] in states, timeout=WAIT)
        return self.runtime.engine.get_task({'id': task_id})

    def status(self, tab, *wanted):
        pump_until(lambda: tab._newest() is not None and tab._status(tab._newest()) in wanted, timeout=WAIT)

    def settled(self, tab):
        """The tab idle, its newest run ended or waiting and drawn so, and every write made."""
        pump_until(lambda: tab.sending is None and not tab._answering and self.runtime.engine.idle
                   and tab._newest() is not None and tab._status(tab._newest()) != 'running'
                   and store_reads.settled(self.storage) and self.context.services.idle, timeout=WAIT)

    def rows(self, tab, kind=None):
        return [row for row in tab.timeline.store if (kind is None or row.kind == kind) and not tab._hidden(row)]

    def widget(self, tab, row):
        tab.timeline.show_row(row.id)
        pump_until(lambda: tab.timeline.row_widget(row.id) is not None, timeout=WAIT)
        return tab.timeline.row_widget(row.id)

    def card(self, tab, name):
        pump_until(lambda: any(row.fields.get('name') == name for row in self.rows(tab, tl.TOOL)), timeout=WAIT)
        row = next(row for row in self.rows(tab, tl.TOOL) if row.fields.get('name') == name)
        return self.widget(tab, row)

    def dump(self, tab):
        """What the timeline shows, the same for a run followed live and the same run read back: each row shown,
        its kind, id and text, and what the tab's labels say of it, without their callables."""
        shown = []
        for row_id, kind in tab.timeline.rows():
            row = next(each for each in tab.timeline.store if each.id == row_id)
            said = tab._labels(row) or {}
            said = {key: (value[0] if key == 'open' else value) for key, value in said.items()
                    if key not in ('read', 'submit')}
            shown.append((kind, row_id, row.fields.get('text'), row.fields.get('state'), json.dumps(said,
                                                                                                    sort_keys=True)))
        return shown

    def reopen(self, window, session):
        window.open_session(session)
        pump_until(lambda: any(getattr(t.strategy, 'chat_id', None) == session and not t.closing
                               for t in window.tabs()), timeout=WAIT)
        tab = next(t for t in window.tabs() if getattr(t.strategy, 'chat_id', None) == session and not t.closing)
        self.opened(tab)
        pump_until(lambda: tab.timeline.complete, timeout=WAIT)
        return tab

    def close_agent(self, tab):
        window = tab.get_root()
        section = window.section_of(tab)
        section.tab_view.close_page(section.tab_view.get_page(tab))
        pump_until(lambda: tab._disposed and window.section_of(tab) is None, timeout=WAIT)

    def question(self, tab):
        pump_until(lambda: any(row.fields.get('state') == rd.OPEN for row in self.rows(tab, tl.INTERRUPT)),
                   timeout=WAIT)
        row = next(row for row in self.rows(tab, tl.INTERRUPT) if row.fields.get('state') == rd.OPEN)
        return self.widget(tab, row)

    def press(self, widget, label):
        pump_until(lambda: label in [button.get_label() for button in widget.buttons], timeout=WAIT)
        self.click(next(button for button in widget.buttons if button.get_label() == label))

    def note(self, widget, words):
        pump_until(lambda: widget.note is not None and widget.note.get_visible() and words in widget.note.get_text(),
                   timeout=WAIT)


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class AgentViewTests(AgentCase):
    def test_a_run_draws_each_turn_its_calls_and_each_kind_of_result(self):
        window, _first = self.window()
        tab = self.conductor(window)
        renderers = tab.timeline.renderers
        renderers.update(kit_decide=renderers['decide'], kit_image=renderers['generate_image'],
                         kit_passages=renderers['search_collection'])
        questions = {'ready': {'type': 'noul', 'criteria': 'Is it ready?'}}
        self.begin(tab, 'Look into it.',
                 calls(made('kit_read', key='a'), made('kit_decide', state='A plan.', questions=questions),
                       made('kit_image', prompt='A lantern.'), made('kit_passages', query='Lanterns')),
                 answer('All done.'), tools=('kit_read', 'kit_decide', 'kit_image', 'kit_passages'))
        self.assertEqual(self.reach(tab, rec.COMPLETED)['status']['state'], rec.COMPLETED)
        self.settled(tab)
        self.assertEqual(window.section_stack.get_visible_child_name(), 'agents')
        # The task as the user's, a heading for each turn, and the answer in the orchestrator's bubble.
        user = self.widget(tab, self.rows(tab, tl.USER)[0])
        self.assertEqual(user.label.get_text(), 'Look into it.')
        steps = [self.widget(tab, row) for row in self.rows(tab, tl.STEP)]
        pump_until(lambda: [step.name.get_text() for step in steps] == ['Turn 1', 'Turn 2'], timeout=WAIT)
        reply, = [self.widget(tab, row) for row in self.rows(tab, tl.ASSISTANT)]
        pump_until(lambda: reply.bubble.full_text == 'All done.', timeout=WAIT)
        # A card for each call, one level in: its title, its arguments folded away, and its result.
        read = self.card(tab, 'kit_read')
        self.assertEqual(read.name.get_text(), 'Look')
        self.assertFalse(read.arguments.get_expanded())
        self.assertGreater(read.get_margin_start(), 0)
        pump_until(lambda: any('kit_read ran' in text for text in texts(read.result)), timeout=WAIT)
        decided = self.card(tab, 'kit_decide')
        pump_until(lambda: [frame.answer.type for frame in find(decided.result, Gtk.Frame)
                            if hasattr(frame, 'answer')] == ['noul'], timeout=WAIT)
        self.assertIn('Yes', texts(decided.result))
        self.assertIn(_('Confidence: {0}').format(_('{0}%').format(75)), texts(decided.result))
        image = self.card(tab, 'kit_image')
        pump_until(lambda: any(picture.get_paintable() is not None for picture in find(image.result, Gtk.Picture)),
                   timeout=WAIT)
        passages = self.card(tab, 'kit_passages')
        pump_until(lambda: 'A shared passage.' in ''.join(texts(passages.result)), timeout=WAIT)
        self.assertIn('Reference', ''.join(texts(passages.result)))
        self.assertEqual([name for name in self.offered() if name.startswith('kit_')],
                         ['kit_read', 'kit_decide', 'kit_image', 'kit_passages'])

    def test_stop_ends_a_working_run(self):
        window, _first = self.window()
        tab = self.conductor(window)
        entered = threading.Event()
        self.begin(tab, 'Wait for it.', silent(entered))
        self.assertTrue(entered.wait(WAIT))
        self.status(tab, 'running')
        self.assertTrue(tab.stop_button.get_visible())
        self.click(tab.stop_button)
        self.reach(tab, rec.CANCELED)
        self.settled(tab)
        pump_until(lambda: tab.progress.get_text() == _('Stopped') and not tab.stop_button.get_visible(), timeout=WAIT)
        ending, = self.rows(tab, tl.ENDING)
        self.assertEqual(self.widget(tab, ending).title.get_text(), _('Stopped'))

    def hold(self, tab, task, *after):
        """A run whose first turn calls the kit's waiting tool, held there; the replies after it."""
        waiting = self.kit['kit_wait']
        self.begin(tab, task, calls(made('kit_wait')), *after, tools=('kit_wait',))
        self.assertTrue(waiting.reached.wait(WAIT))
        self.status(tab, 'running')
        return waiting

    def test_a_message_sent_while_it_works_is_drawn_and_reaches_the_next_request(self):
        window, _first = self.window()
        tab = self.conductor(window)
        waiting = self.hold(tab, 'Wait, then answer.', answer('Heard you.'))
        pump_until(lambda: tab.steer_box.get_visible(), timeout=WAIT)
        tab.steer_entry.set_text('Answer in French.')
        self.click(tab.steer_button)
        pump_until(lambda: tab.steer_entry.get_text() == '' and self.context.services.idle and not tab.error,
                   timeout=WAIT)
        waiting.release()
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        users = [self.widget(tab, row).label.get_text() for row in self.rows(tab, tl.USER)]
        self.assertEqual(users, ['Wait, then answer.', 'Answer in French.'])
        sent = self.chat.call_args.kwargs['messages']
        self.assertIn({'role': 'user', 'content': 'Answer in French.'},
                      [{'role': m['role'], 'content': m['content']} for m in sent])
        self.assertFalse(tab.steer_box.get_visible())

    def test_pause_then_continue(self):
        window, _first = self.window()
        tab = self.conductor(window)
        waiting = self.hold(tab, 'Wait, then answer.', answer('Carried on.'))
        self.click(tab.pause_button)
        pump_until(lambda: tab.progress.get_text() == _('Pausing after this turn…') and self.context.services.idle,
                   timeout=WAIT)
        waiting.release()
        self.reach(tab, *rec.WAITING)
        self.status(tab, 'paused')
        pump_until(lambda: tab.progress.get_text() == _('Paused'), timeout=WAIT)
        self.assertFalse(tab.pause_button.get_visible())
        paused = self.question(tab)
        self.assertEqual(paused.title.get_text(), _('Paused'))
        self.click(tab.continue_button)
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        reply = self.widget(tab, self.rows(tab, tl.ASSISTANT)[-1])
        pump_until(lambda: reply.bubble.full_text == 'Carried on.', timeout=WAIT)
        pump_until(lambda: paused.answered.get_text() == _('Answered: {0}').format(_('Continue')), timeout=WAIT)

    def test_a_reply_of_reasoning_alone_draws_no_bubble_and_its_turn_says_so(self):
        window, _first = self.window()
        tab = self.conductor(window)
        self.begin(tab, 'Think.', reasoning_alone, answer('Thought it through.'))
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        replies = [self.widget(tab, row) for row in self.rows(tab, tl.ASSISTANT)]
        self.assertEqual([reply.bubble.full_text for reply in replies], ['Thought it through.'])
        first = self.widget(tab, self.rows(tab, tl.STEP)[0])
        self.note(first, _('The reply held only reasoning, so the model was asked again.'))
        self.assertTrue(self.rows(tab, tl.REASONING))

    def test_a_closed_and_reopened_session_draws_the_same_rows(self):
        window, _first = self.window()
        tab = self.conductor(window)
        self.begin(tab, 'Read it.', calls(made('kit_read', key='a')), reasoning_alone, answer('Read.'),
                   tools=('kit_read',))
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        session, live = tab.strategy.chat_id, self.dump(tab)
        self.assertEqual([kind for kind, *_rest in live],
                         [tl.USER, tl.STEP, tl.TOOL, tl.STEP, tl.REASONING, tl.STEP, tl.ASSISTANT])
        self.close_agent(tab)
        again = self.reopen(window, session)
        self.assertIsInstance(again, AgentTab)
        self.settled(again)
        self.assertEqual(self.dump(again), live)

    def test_a_draft_survives_a_restart(self):
        window, _first = self.window()
        tab = self.conductor(window)
        tab.chat_input.entry.restore_draft('Not sent yet.')
        tab.draft.changed()
        self.use(tab, 'kit_read')
        draft_id = tab.draft.id
        tab.draft.flush()
        pump_until(lambda: store_reads.settled(self.storage) and tab.draft.idle, timeout=WAIT)
        with patch.object(self.context, 'shutdown'):
            window.request_shutdown()
            pump_until(lambda: window._allow_close, timeout=WAIT)
        self.agents.remove(tab)
        self.tabs.clear()
        self.runtime.stop()
        self.runtime = Runtime(self.temp.name).start()
        self.context, self.storage = self.runtime.context, self.runtime.context.storage
        self.runtime.context.tools.register('kit', kit_tools())
        self.runtime.context.tools.register('shapes', shapes())
        window, _first = self.window()
        pump_until(lambda: draft_id in window.sections['agents'].history.draft_rows, timeout=WAIT)
        window.activate_action('win.draft_open', GLib.Variant('s', draft_id))
        pump_until(lambda: any(t.draft.id == draft_id for t in window.tabs()), timeout=WAIT)
        opened = self.opened(next(t for t in window.tabs() if t.draft.id == draft_id))
        self.assertIsInstance(opened, AgentTab)
        self.assertEqual(window.section_stack.get_visible_child_name(), 'agents')
        # The switches as they were: drawn once the tools and the preset's default are read.
        pump_until(lambda: not opened.tools_unread() and 'kit_read' in opened.switches.switches
                   and opened.switches.switches['kit_read'].get_active(), timeout=WAIT)
        self.assertEqual(self.on(opened), [name for name in opened.switches.switches
                                           if name in self.default() or name == 'kit_read'])
        self.assertFalse(opened.switches.switches['kit_network'].get_active())
        self.assertIn('kit_read', opened.tool_names())
        self.assertEqual(opened.chat_input.entry.read_draft(), 'Not sent yet.')
        self.assertEqual(opened.picker.value()['model'], 'test')

    def test_a_tool_switched_off_is_not_offered_and_is_kept_with_the_session(self):
        window, _first = self.window()
        tab = self.conductor(window)
        self.use(tab, 'kit_read', 'kit_network', 'kit_site')
        tab.switches.switches['kit_read'].set_active(False)
        self.begin(tab, 'Without reading.', answer('Fine.'))
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        self.assertNotIn('kit_read', self.offered())
        self.assertIn('kit_network', self.offered())
        session = tab.strategy.chat_id
        pump_until(lambda: (self.runtime.engine.get_session({'contextId': session})['settings'].get('request') or {})
                   .get('tools') is not None, timeout=WAIT)
        request = self.runtime.engine.get_session({'contextId': session})['settings']['request']
        self.assertEqual((request['kind'], request['preset']), ('agent', 'conductor'))
        self.assertNotIn('kit_read', request['tools'])
        listed = [tool['name'] for tool in self.runtime.engine.list_tools({'contextId': session})['tools']]
        self.assertNotIn('kit_read', listed)
        # Switched off with the session open: written to it at once, and the next run goes without it.
        tab.switches.switches['kit_network'].set_active(False)
        pump_until(lambda: 'kit_network' not in self.runtime.engine.get_session({'contextId': session})['settings']
                   ['request']['tools'] and self.context.services.idle, timeout=WAIT)
        self.close_agent(tab)
        again = self.reopen(window, session)
        pump_until(lambda: not again.tools_unread() and not again.switches.switches['kit_read'].get_active()
                   and not again.switches.switches['kit_network'].get_active(), timeout=WAIT)
        self.assertTrue(again.switches.switches['kit_site'].get_active())
        self.begin(again, 'Again.', answer('Again.'))
        self.reach(again, rec.COMPLETED)
        self.settled(again)
        self.assertNotIn('kit_network', self.offered())
        self.assertIn('kit_site', self.offered())

    def test_the_presets_default_is_what_is_shown_listed_and_offered_and_stays_the_default(self):
        window, _first = self.window()
        tab = self.conductor(window)
        default = self.default()
        # The preset's own source only: the kit's tools are registered, and off.
        self.assertTrue(default)
        self.assertFalse([name for name in default if name.startswith('kit_')])
        self.assertIn('kit_read', tab.switches.switches)
        self.assertEqual(self.on(tab), [name for name in tab.switches.switches if name in default])
        self.assertFalse(tab.switches.switches['kit_read'].get_active())
        self.assertIsNone(tab.tool_names())
        pump_until(lambda: tab.tools_expander.get_label() == _('Tools: {on}/{total}').format(
            on=len(self.on(tab)), total=len(tab.switches.switches)), timeout=WAIT)
        self.begin(tab, 'With the default.', answer('Fine.'))
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        self.assertEqual(self.offered(), self.on(tab))
        self.assertNotIn('kit_read', self.offered())
        session = tab.strategy.chat_id
        # Nothing switched: the session names no tools, and its list is the preset's default.
        self.assertNotIn('tools', presets.requested(
            self.runtime.engine.get_session({'contextId': session})['settings']))
        listed = [tool['name'] for tool in self.runtime.engine.list_tools({'contextId': session})['tools']]
        self.assertEqual(listed, default)
        # Reopened, it is still the default, not a list of its own.
        self.close_agent(tab)
        again = self.reopen(window, session)
        self.assertIsNone(again.tool_names())
        self.assertEqual(self.on(again), self.on(tab))
        self.begin(again, 'Again.', answer('Again.'))
        self.reach(again, rec.COMPLETED)
        self.settled(again)
        self.assertNotIn('tools', presets.requested(
            self.runtime.engine.get_session({'contextId': session})['settings']))
        # Switched on, the kit's tool is the session's from then on, and offered.
        self.use(again, 'kit_read')
        pump_until(lambda: 'kit_read' in (presets.requested(self.runtime.engine.get_session(
            {'contextId': session})['settings']).get('tools') or ()) and self.context.services.idle, timeout=WAIT)
        self.assertIn('kit_read', [tool['name'] for tool in
                                   self.runtime.engine.list_tools({'contextId': session})['tools']])
        self.begin(again, 'Read.', answer('Read.'))
        self.reach(again, rec.COMPLETED)
        self.settled(again)
        self.assertEqual(self.offered(), self.on(again))
        self.assertIn('kit_read', self.offered())

    def test_a_call_that_asks_is_answered_from_its_row(self):
        window, _first = self.window()
        tab = self.conductor(window)
        self.begin(tab, 'Fetch it.', calls(made('kit_network', url='https://example.org/')), answer('Fetched.'),
                   tools=('kit_network',))
        self.reach(tab, *rec.WAITING)
        self.status(tab, 'waiting')
        asked = self.question(tab)
        pump_until(lambda: [button.get_label() for button in asked.buttons] == [*ALLOW, _('Stop')], timeout=WAIT)
        self.assertEqual(asked.title.get_text(), _('Approval needed'))
        card = self.card(tab, 'kit_network')
        pump_until(lambda: card.state.get_text() == _('Waiting for approval'), timeout=WAIT)
        self.press(asked, _('Allow Once'))
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        self.assertEqual(self.kit['kit_network'].calls, [{'url': 'https://example.org/'}])
        pump_until(lambda: asked.answered.get_text() == _('Answered: {0}').format(_('Allow Once')), timeout=WAIT)
        pump_until(lambda: card.state.get_text() == _('Done'), timeout=WAIT)

    def test_the_turn_limit_asks_and_finish_here_ends_with_its_note(self):
        self.storage.db.settings.set(TURNS, 1)
        window, _first = self.window()
        tab = self.conductor(window)
        self.begin(tab, 'Read it.', calls(made('kit_read', key='a')), tools=('kit_read',))
        self.reach(tab, *rec.WAITING)
        asked = self.question(tab)
        self.assertEqual(asked.title.get_text(), _('Limit reached'))
        pump_until(lambda: len(asked.buttons) == 3, timeout=WAIT)
        self.press(asked, asked.buttons[1].get_label())  # the limit's finish
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        self.assertEqual(self.kit['kit_read'].calls, [{'key': 'a'}])
        pump_until(lambda: asked.answered.get_text().startswith(_('Answered: {0}').format('')), timeout=WAIT)

    def test_a_stuck_run_ends_with_its_note(self):
        window, _first = self.window()
        tab = self.conductor(window)
        self.begin(tab, 'Loop.', calls(made('kit_read', key='a')), tools=('kit_read',))
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        last = self.widget(tab, self.rows(tab, tl.TOOL)[-1])
        self.note(last, REPEATED)
        self.assertEqual(len(self.rows(tab, tl.TOOL)), 4)

    def test_the_section_lists_the_session_and_pin_and_delete_work(self):
        window, _first = self.window()
        tab = self.conductor(window)
        self.begin(tab, 'Answer.', answer('Answered.'))
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        session = tab.strategy.chat_id
        history = window.sections['agents'].history
        pump_until(lambda: session in history.chat_rows and not history.pending, timeout=WAIT)
        item = history.chat_rows[session]
        self.assertEqual(item.get_section(), history.sections['agent'])
        self.assertNotIn(session, window.sections['chats'].history.chat_rows)
        window.activate_action('win.history_pin', GLib.Variant('s', session))
        pump_until(lambda: store_reads.settled(self.storage) and not history.pending
                   and history.chat_rows[session].get_section() == history.sections['pinned'], timeout=WAIT)
        presented = []
        with patch('src.window.Adw.AlertDialog.present', lambda dialog, parent: presented.append(dialog)):
            window.activate_action('win.history_delete', GLib.Variant('s', session))
        dialog, = presented
        dialog.emit('response', 'delete')
        pump_until(lambda: tab._disposed and self.runtime.engine.get_session({'contextId': session}) is None,
                   timeout=WAIT)
        pump_until(lambda: session not in history.chat_rows, timeout=WAIT)

    def test_the_shortcut_and_new_conductor_open_a_tab(self):
        window, _first = self.window()
        self.assertEqual(window.lookup_action('new_conductor').get_name(), 'new_conductor')
        window.activate_action('win.new_conductor', None)
        pump_until(lambda: len(window.sections['agents'].tabs()) == 1, timeout=WAIT)
        tab = self.opened(window.sections['agents'].tabs()[0])
        self.assertEqual((tab.mode, tab.title), ('agent', _('New Conductor')))
        self.assertEqual(window.section_stack.get_visible_child_name(), 'agents')
        # The application's shortcut for it, on an application of the test's own.
        app = TureenApplication('0.0.0')
        app.set_application_id('io.github.jackrabbithanna.Tureen.Test' + uuid.uuid4().hex)
        app.set_flags(Gio.ApplicationFlags.NON_UNIQUE)
        app.register(None)
        self.assertEqual([Gtk.accelerator_parse(accel) for accel in app.get_accels_for_action('win.new_conductor')],
                         [Gtk.accelerator_parse('<Control><Shift>c')])
        from src.main import NEW_TAB_ACTIONS
        self.assertIn('new_conductor', NEW_TAB_ACTIONS)

    def test_quitting_while_a_run_works_closes_at_once_and_stops_it(self):
        window, _first = self.window()
        tab = self.conductor(window)
        entered = threading.Event()
        self.begin(tab, 'Until quit.', silent(entered))
        self.assertTrue(entered.wait(WAIT))
        self.status(tab, 'running')
        task_id = tab._newest().task_id
        self.assertEqual(window.working_runs(), [task_id])
        with patch.object(self.context, 'shutdown'):
            window.request_shutdown()
            pump_until(lambda: window._allow_close, timeout=WAIT)
        self.assertEqual(self.storage.db.runs.get_run(task_id)['state'], rec.CANCELED)

    def test_closing_a_tab_stops_its_run(self):
        window, _first = self.window()
        tab = self.conductor(window)
        entered = threading.Event()
        self.begin(tab, 'Until closed.', silent(entered))
        self.assertTrue(entered.wait(WAIT))
        self.status(tab, 'running')
        task_id = tab._newest().task_id
        self.close_agent(tab)
        pump_until(lambda: self.runtime.engine.get_task({'id': task_id})['status']['state'] == rec.CANCELED,
                   timeout=WAIT)

    def test_a_step_opens_as_a_session_of_its_own(self):
        window, _first = self.window()
        tab = self.conductor(window)
        host = self.storage.get_all_hosts()[0]['id']
        ours = {'host': host, 'model': 'test'}
        label, opening = tab._opener('generate_text', {'prompt': 'Write a line.'}, ours)
        self.assertEqual(label, _('Open as Chat'))
        chat = opening()
        self.tabs.append(chat)
        self.assertIsInstance(chat, ChatTab)
        test_ui.wait_for_model(chat)
        self.assertEqual(chat.chat_input.entry.read_draft(), 'Write a line.')
        questions = {'ready': {'type': 'noul', 'criteria': 'Is it ready?'}}
        label, opening = tab._opener('decide', {'state': 'A plan.', 'questions': questions}, ours)
        decision = opening()
        self.assertIsInstance(decision, DecisionTab)
        pump_until(lambda: decision.state_text() == 'A plan.', timeout=WAIT)
        self.assertEqual(decision.form.value(), {'ready': {'type': 'noul', 'instructions': 'Is it ready?'}})
        label, opening = tab._opener('generate_image', {'prompt': 'A lantern.', 'aspect_ratio': '16:9'}, ours)
        image = opening()
        self.assertIsInstance(image, ImageTab)
        pump_until(lambda: image.prompt() == 'A lantern.', timeout=WAIT)
        self.assertIsNone(tab._opener('kit_read', {'key': 'a'}, ours))
        for opened in (decision, image):
            opened.draft.close(discard=True)
        # Nothing was sent: no session was made of any.
        self.assertEqual([t for t in self.runtime.engine.list_tasks({'pageSize': 10})['tasks']], [])


    # Refused before anything is stored, and refused by the engine.

    def refused(self, tab, words):
        """Run pressed, and refused with `words` before anything was stored: the task kept, no session made."""
        self.begin(tab, 'Keep this task.', answer('Never.'))
        pump_until(lambda: tab.notice.get_visible() and words in tab.notice.get_text() and tab.sending is None
                   and self.context.services.idle, timeout=WAIT)
        self.assertEqual(tab.chat_input.entry.read_draft(), 'Keep this task.')
        self.assertIsNone(tab.strategy.chat_id)
        self.assertEqual(self.runtime.engine.list_tasks({'pageSize': 10})['tasks'], [])
        self.assertEqual(self.runtime.engine.list_sessions({'kinds': ['agent']})['sessions'], [])
        self.chat.assert_not_called()

    def test_a_model_that_takes_no_tools_is_refused_with_a_notice(self):
        # A local server's model that says it takes no tools.
        self.stack.enter_context(patch.object(OllamaProvider, 'model_capabilities',
                                              lambda provider, details: replace(provider.capabilities, tools=False)))
        window, _first = self.window()
        tab = self.conductor(window)
        pump_until(lambda: tab.picker.capabilities() is not None and not tab.picker.capabilities().tools,
                   timeout=WAIT)
        self.refused(tab, _('Tool Calling'))

    def test_a_model_being_unloaded_is_refused_with_a_notice(self):
        window, _first = self.window()
        tab = self.conductor(window)
        unloading = self.context.directory.unloading_key(tab.picker.panel.get_selected_host(), 'test')
        self.context.directory.unloading.add(unloading)
        try:
            self.refused(tab, _('Wait for this model to finish unloading before sending.'))
        finally:
            self.context.directory.unloading.discard(unloading)

    def test_a_run_the_engine_rejects_keeps_the_task_and_its_draft(self):
        self.storage.db.settings.remove_allowed_model('agent')  # no model is allowed the window's agents
        window, _first = self.window()
        tab = self.conductor(window)
        self.begin(tab, 'Not allowed.', answer('Never.'))
        pump_until(lambda: tab.notice.get_visible() and tab.sending is None and tab.strategy.chat_id is not None
                   and store_reads.settled(self.storage) and tab.draft.idle and self.context.services.idle,
                   timeout=WAIT)
        self.chat.assert_not_called()
        self.assertEqual(tab.chat_input.entry.read_draft(), 'Not allowed.')
        session = tab.strategy.chat_id
        task, = self.runtime.engine.list_tasks({'contextId': session})['tasks']
        self.assertEqual(task['status']['state'], rec.REJECTED)
        said = ''.join(part.get('text', '') for part in task['status']['message']['parts'])
        self.assertEqual(tab.notice.get_text(), said)
        # Saved again, as the session's draft.
        pump_until(lambda: (read_draft(self.runtime.engine, session) or {}).get('text') == 'Not allowed.',
                   timeout=WAIT)

    # Stopping.

    def test_stop_pressed_while_the_run_is_sent_stops_it(self):
        window, _first = self.window()
        tab = self.conductor(window)
        engine = self.runtime.engine  # the window's calls reach it in process
        real, gate, entered, received = engine.send, threading.Event(), threading.Event(), threading.Event()

        def held(params):
            task = real(params)  # received; its answer comes once Stop is pressed
            received.set()
            gate.wait(WAIT)
            return task
        with patch.object(engine, 'send', held):
            self.begin(tab, 'Stop me as I start.', silent(entered))
            pump_until(lambda: received.is_set() and tab.sending is not None
                       and tab.progress.get_text() == _('Starting…'), timeout=WAIT)
            self.click(tab.stop_button)
            pump_until(lambda: not tab.stop_button.get_sensitive(), timeout=WAIT)
            gate.set()
            self.reach(tab, rec.CANCELED)
        self.settled(tab)
        pump_until(lambda: tab.progress.get_text() == _('Stopped'), timeout=WAIT)
        self.assertLessEqual(self.chat.call_count, 1)

    def asks(self, tab, *urls, after=()):
        """A run whose first turn calls the kit's network tool for each of `urls`, which asks an approval each."""
        self.begin(tab, 'Fetch.', calls(*[made('kit_network', url=url) for url in urls]), *after,
                   tools=('kit_network',))
        self.reach(tab, *rec.WAITING)
        self.status(tab, 'waiting')
        return self.question(tab)

    def test_stop_while_it_waits_ends_it(self):
        window, _first = self.window()
        tab = self.conductor(window)
        self.asks(tab, 'https://example.org/', after=(answer('Fetched.'),))
        self.click(tab.stop_button)
        self.reach(tab, rec.CANCELED)
        self.settled(tab)
        pump_until(lambda: tab.progress.get_text() == _('Stopped'), timeout=WAIT)
        self.assertEqual(self.kit['kit_network'].calls, [])

    def test_stop_on_a_question_row_ends_the_run(self):
        window, _first = self.window()
        tab = self.conductor(window)
        asked = self.asks(tab, 'https://example.org/', after=(answer('Fetched.'),))
        self.press(asked, _('Stop'))
        self.reach(tab, rec.CANCELED)
        self.settled(tab)
        pump_until(lambda: tab.progress.get_text() == _('Stopped') and not tab.stop_button.get_visible(),
                   timeout=WAIT)

    def test_stop_while_paused_ends_it(self):
        window, _first = self.window()
        tab = self.conductor(window)
        waiting = self.hold(tab, 'Wait.', answer('Never said.'))
        self.click(tab.pause_button)
        pump_until(lambda: tab._pausing and self.context.services.idle, timeout=WAIT)
        waiting.release()
        self.status(tab, 'paused')
        self.click(tab.stop_button)
        self.reach(tab, rec.CANCELED)
        self.settled(tab)
        pump_until(lambda: tab.progress.get_text() == _('Stopped'), timeout=WAIT)
        self.assertNotIn('Never said.', [self.widget(tab, row).bubble.full_text
                                         for row in self.rows(tab, tl.ASSISTANT)])

    # Answering.

    def test_two_questions_of_one_stretch_are_answered_as_one(self):
        window, _first = self.window()
        tab = self.conductor(window)
        self.asks(tab, 'https://example.org/a', 'https://example.org/b', after=(answer('Both.'),))
        pump_until(lambda: len([row for row in self.rows(tab, tl.INTERRUPT)
                                if row.fields.get('state') == rd.OPEN]) == 2, timeout=WAIT)
        first, second = [self.widget(tab, row) for row in self.rows(tab, tl.INTERRUPT)
                         if row.fields.get('state') == rd.OPEN]
        self.press(first, _('Allow Once'))
        pump_until(lambda: first.note is not None and first.note.get_visible() and self.context.services.idle,
                   timeout=WAIT)
        self.assertEqual(self.reach(tab, *rec.WAITING)['status']['state'] in rec.WAITING, True)
        self.press(second, _('Allow Once'))
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        tree = self.stored(tab.strategy.chat_id)[-1]
        resumes = [stretch['fields']['resume'] for stretch in tree['children'] if stretch['fields'].get('resume')]
        self.assertEqual(len(resumes), 1)
        self.assertEqual(len(resumes[0]), 2)
        self.assertEqual(sorted(call['url'] for call in self.kit['kit_network'].calls),
                         ['https://example.org/a', 'https://example.org/b'])

    def test_a_question_asked_again_at_once_is_answered_too(self):
        self.storage.db.settings.set(TURNS, 1)
        window, _first = self.window()
        tab = self.conductor(window)
        asked = self.asks(tab, 'https://example.org/', after=(answer('Done.'),))
        self.press(asked, _('Allow Once'))
        # The tool runs, and the run asks at once about the turn limit: that question is answered from here too.
        pump_until(lambda: any(row.fields.get('state') == rd.OPEN and row.fields.get('reason') == ev.LIMIT
                               for row in self.rows(tab, tl.INTERRUPT)), timeout=WAIT)
        limit = self.question(tab)
        self.assertEqual(limit.title.get_text(), _('Limit reached'))
        pump_until(lambda: len(limit.buttons) == 3 and all(button.get_sensitive() for button in limit.buttons),
                   timeout=WAIT)
        self.press(limit, limit.buttons[0].get_label())  # allowed more turns
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        reply = self.widget(tab, self.rows(tab, tl.ASSISTANT)[-1])
        pump_until(lambda: reply.bubble.full_text == 'Done.', timeout=WAIT)

    def test_an_answer_another_client_gave_first_is_said_and_the_next_question_answered(self):
        window, _first = self.window()
        tab = self.conductor(window)
        asked = self.asks(tab, 'https://example.org/a',
                          after=(calls(made('kit_network', url='https://example.org/b')), answer('Both.')))
        allow = next(button for button in asked.buttons if button.get_label() == _('Allow Once'))
        pump_until(lambda: allow.get_mapped() and allow.get_sensitive(), timeout=WAIT)
        engine, task_id = self.runtime.engine, tab._newest().task_id
        task = engine.get_task({'id': task_id, 'historyLength': 0})
        row = next(row for row in self.rows(tab, tl.INTERRUPT) if row.fields.get('state') == rd.OPEN)
        option = row.fields['options'][0]['optionId']
        # Another client answers, and the tab's button is pressed before the tab has heard of it.
        engine.send(rec.send_params(rec.resume_message(str(uuid.uuid4()), task_id, [
            ev.resume_entry(row.fields['interruptId'], payload={'optionId': option})]),
            if_generation_match=int(task['generation'])))
        allow.emit('clicked')
        pump_until(lambda: tab.notice.get_text() == _('This question has already been answered.'), timeout=WAIT)
        # The run asks again: its question is answered from here.
        pump_until(lambda: [r for r in self.rows(tab, tl.INTERRUPT) if r.fields.get('state') == rd.OPEN
                            and r.id != row.id], timeout=WAIT)
        again = self.question(tab)
        self.press(again, _('Allow Once'))
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        self.assertEqual([call['url'] for call in self.kit['kit_network'].calls],
                         ['https://example.org/a', 'https://example.org/b'])
        self.assertEqual(tab.notice.get_text(), '')

    # A run that fails.

    def test_a_run_whose_request_fails_twice_fails_and_its_turn_says_so(self):
        window, _first = self.window()
        tab = self.conductor(window)

        def failing(**kwargs):
            raise ProviderError('The host is down.')
            yield  # a generator
        self.begin(tab, 'Fail.', failing)
        self.reach(tab, rec.FAILED)
        self.settled(tab)
        pump_until(lambda: tab.progress.get_text() == _('Failed'), timeout=WAIT)
        steps = [self.widget(tab, row) for row in self.rows(tab, tl.STEP)]
        self.assertTrue(steps)
        self.note(steps[0], _('The request failed: {0}').format(''))
        self.assertFalse(self.rows(tab, tl.ASSISTANT))  # a failed reply is no blank bubble
        self.assertTrue(tab.run_button.get_sensitive() or not tab._ready())

    # Closing, reopening and quitting.

    def test_a_run_waiting_when_closed_is_answered_after_reopening(self):
        window, _first = self.window()
        tab = self.conductor(window)
        self.asks(tab, 'https://example.org/', after=(answer('Fetched.'),))
        session, task_id = tab.strategy.chat_id, tab._newest().task_id
        self.close_agent(tab)
        self.assertIn(self.runtime.engine.get_task({'id': task_id})['status']['state'], rec.WAITING)
        again = self.reopen(window, session)
        self.status(again, 'waiting')
        self.press(self.question(again), _('Allow Once'))
        self.reach(again, rec.COMPLETED)
        self.settled(again)
        self.assertEqual(self.kit['kit_network'].calls, [{'url': 'https://example.org/'}])

    def test_a_paused_run_closed_and_reopened_is_continued(self):
        window, _first = self.window()
        tab = self.conductor(window)
        waiting = self.hold(tab, 'Wait.', answer('Carried on.'))
        self.click(tab.pause_button)
        pump_until(lambda: tab._pausing and self.context.services.idle, timeout=WAIT)
        waiting.release()
        self.status(tab, 'paused')
        session = tab.strategy.chat_id
        self.close_agent(tab)
        again = self.reopen(window, session)
        self.status(again, 'paused')
        self.click(again.continue_button)
        self.reach(again, rec.COMPLETED)
        self.settled(again)
        reply = self.widget(again, self.rows(again, tl.ASSISTANT)[-1])
        pump_until(lambda: reply.bubble.full_text == 'Carried on.', timeout=WAIT)

    def test_keep_open_gives_a_working_run_back_to_its_tab(self):
        window, _first = self.window()
        tab = self.conductor(window)
        waiting = self.hold(tab, 'Wait.', answer('Kept.'))
        blocked = True

        def save():
            if blocked:
                raise OSError('disk full')
        with self.assertRaises(OSError):
            self.storage.submit(save).result(WAIT)
        window.request_shutdown()
        pump_until(lambda: window._save_error_dialog is not None, timeout=WAIT)
        self.assertIsNone(tab.request)  # the engine's while the application quits
        window._save_error_dialog.emit('response', 'keep')
        pump_until(lambda: not window._shutting_down and tab.request is not None, timeout=WAIT)
        pump_until(lambda: tab.stop_button.get_visible() and tab.pause_button.get_visible(), timeout=WAIT)
        blocked = False
        self.storage.writer.retry()
        pump_until(lambda: store_reads.settled(self.storage), timeout=WAIT)
        waiting.release()
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        pump_until(lambda: tab.progress.get_text() == _('Complete'), timeout=WAIT)

    def test_a_session_reopened_while_its_run_works_follows_it_to_its_end(self):
        window, _first = self.window()
        tab = self.conductor(window)
        self.begin(tab, 'First.', answer('First done.'))
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        session = tab.strategy.chat_id
        self.close_agent(tab)
        # A run of the session started elsewhere (another window, or the command line), held working.
        waiting = self.kit['kit_wait']
        self.chat.side_effect = script(calls(made('kit_wait')), answer('Second done.'))
        host = self.storage.get_all_hosts()[0]
        self.runtime.engine.send(send_params('Second.', rec.target(host['id'], 'test', host['name']),
                                             context_id=session, tools=['kit_wait'], preset=presets.CONDUCTOR))
        self.assertTrue(waiting.reached.wait(WAIT))
        again = self.reopen(window, session)
        self.status(again, 'running')
        pump_until(lambda: again.stop_button.get_visible() and again.progress.get_text() == _('Working…'),
                   timeout=WAIT)
        waiting.release()
        self.status(again, 'complete')
        self.settled(again)
        reply = self.widget(again, self.rows(again, tl.ASSISTANT)[-1])
        pump_until(lambda: reply.bubble.full_text == 'Second done.', timeout=WAIT)

    # Opening a step as a session of its own.

    def test_open_as_chat_on_a_real_card_opens_a_chat_holding_what_was_asked(self):
        window, _first = self.window()
        tab = self.conductor(window)
        host = self.storage.get_all_hosts()[0]
        self.begin(tab, 'Ask a writer.',
                   calls(made('generate_text', model={'host': host['name'], 'name': 'test'}, prompt='Write a line.')),
                   answer('A line.'), answer('Asked.'))
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        card = self.card(tab, 'generate_text')
        pump_until(lambda: card.row.fields.get('ending') == ev.ENDED_OK and card.open_button.get_visible()
                   and card.open_button.get_label() == _('Open as Chat'), timeout=WAIT)
        before = set(window.tabs())
        self.click(card.open_button)
        pump_until(lambda: len(set(window.tabs()) - before) == 1, timeout=WAIT)
        chat, = set(window.tabs()) - before
        self.tabs.append(chat)
        self.assertIsInstance(chat, ChatTab)
        test_ui.wait_for_model(chat)
        self.assertEqual(chat.chat_input.entry.read_draft(), 'Write a line.')
        self.assertEqual(chat.options_panel.get_selected_host()['id'], host['id'])
        self.assertEqual(chat.chat_input.get_selected_model(), 'test')
        self.assertIsNone(chat.session_id)
        self.assertEqual(window.section_stack.get_visible_child_name(), 'chats')

    def test_a_call_that_failed_has_no_open_button_and_bad_arguments_open_nothing(self):
        window, _first = self.window()
        tab = self.conductor(window)
        self.begin(tab, 'Ask nobody.',
                   calls(made('generate_text', model={'host': 'Nowhere', 'name': 'test'}, prompt='Write a line.')),
                   answer('It failed.'))
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        card = self.card(tab, 'generate_text')
        pump_until(lambda: card.row.fields.get('ending') not in (None, ev.ENDED_OK), timeout=WAIT)
        self.assertFalse(card.open_button.get_visible())
        # What a model asked that does not read is left out: a bool is no count, a list no setting.
        ours = {'host': self.storage.get_all_hosts()[0]['id'], 'model': 'test'}
        _label, opening = tab._opener('generate_image', {'prompt': 'A lantern.', 'count': True,
                                                         'options': {'seed': False, 'quality': 'high', 'n': [1]}},
                                      ours)
        captured = []
        with patch.object(tab, '_open_draft', lambda mode, values: captured.append((mode, values))):
            opening()
        (mode, values), = captured
        self.assertEqual((mode, values['settings']['options']), ('image', {'quality': 'high'}))
        self.assertIsNone(tab._opener('decide', {'state': 'A plan.', 'questions': ['not', 'questions']}, ours))


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class DecideResultTests(unittest.TestCase):
    """A `decide` call's result, drawn from its arguments and structured answers; its words where they do not read."""

    def test_answers_are_drawn_as_cards_and_what_does_not_read_as_words(self):
        fields = {'arguments': json.dumps({'state': 's', 'questions': {
            'ready': {'type': 'noul'}, 'pick': {'type': 'choice', 'options': [{'name': 'a'}, {'name': 'b'}]}}}),
            'result': 'test answered 2 questions.',
            'metadata': {ev.TUREEN: {'structured': {'answers': {
                'ready': {'type': 'noul', 'answer': 0.2}, 'pick': {'type': 'choice', 'answer': 'b',
                                                                   'probabilities': {'a': 0.1, 'b': 0.9}}}}}}}
        drawn = decide_result(fields)
        self.assertEqual([frame.answer.type for frame in find(drawn, Gtk.Frame) if hasattr(frame, 'answer')],
                         ['noul', 'choice'])
        broken = dict(fields, arguments='not json')
        self.assertIn('test answered 2 questions.', ''.join(label.get_text() for label in find(decide_result(broken),
                                                                                                 Gtk.Label)))


# The tests run again with no database connection (`window_modes`): the window's calls over a socket, the store
# guarded. Those of sessions, drafts and settings; `test_window_modes` holds the tables to the tests.
NO_DATABASE = {'AgentViewTests': (
    'test_a_closed_and_reopened_session_draws_the_same_rows',
    'test_a_tool_switched_off_is_not_offered_and_is_kept_with_the_session',
    'test_a_call_that_asks_is_answered_from_its_row',
    'test_the_section_lists_the_session_and_pin_and_delete_work')}
NO_DATABASE_EXCLUDED: dict = {}
window_modes.no_database(globals(), NO_DATABASE, NO_DATABASE_EXCLUDED)


if __name__ == '__main__':
    unittest.main()
