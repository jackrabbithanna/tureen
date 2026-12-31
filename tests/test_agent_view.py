"""The Agents section and its tab (WP-103): an agent's run sent, followed, steered, paused and stopped from a real
window over a real engine, the host's chat scripted and the kit's tools registered, and what is drawn and what the
engine holds asserted. The loop itself is tested in test_agent_loop.py. Needs a display."""
from gettext import gettext as _
import base64
import json
import os
import sys
import tempfile
import threading
import unittest
import uuid
from dataclasses import replace
from unittest.mock import patch

from gi.repository import Adw, Gdk, Gio, GLib, Graphene, Gtk

import store_reads
import test_ui
from src.agent import presets
from src.agent.request import send_params
from src.drafts import read_draft
from src.engine import events as ev
from src.engine import records as rec
from src.engine import reader as rd
from src.rule_words import risk_words
from src.main import TureenApplication
from src.model_manager import ModelDetailsView
from src.providers import OllamaProvider, ProviderError
from src.runtime import Runtime
from src import flatpak
from src.tools import READ, ToolResult, paths
from src.widgets import timeline as tl
from src.settings_descriptors import reach_words
from src.widgets import agent_folders, agent_view
from src.widgets.agent_folders import AgentFolders, workspace_words
from src.widgets.agent_view import AgentTab, decide_result
from src.widgets.approval_card import ApprovalCard
from src.widgets.decision_view import DecisionTab
from src.widgets.chat_view import ChatTab
from src.widgets.image_view import ImageTab
from src.widgets.run_split import FORM_LEAST
from test_chat_view import (ALLOW, GIF, ToolCase, answer, calls, cut_reasoning, done, find, piece, reasoning_alone,
                            script,
                            silent, texts)
from provider_fixture import provider_patch
from test_ui import pump_until
from tool_kit import Keep, KitTool, Roled, kit_tools

WAIT = 15
# What a stuck loop's closing says (`agent.stuck.note`), and the turn limit's setting.
REPEATED = 'Stopped: the same tool call gave the same result four times running.'
TURNS = 'limits.max_turns'


def made(name, **arguments):
    """A call of `name`, as a host makes it."""
    return {'function': {'name': name, 'arguments': arguments}}


# The tools step 17 gave an agent that works in no folder: rows of the plain list, on by default (`AgentTab.file_tools`).
LATER = ('read_resource', 'create_collection', 'add_to_collection', 'notify', 'remember', 'recall', 'forget', 'create_skill')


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
    return [Decided(), Drawn(), Found(), Roled()]


def strings(dropdown):
    model = dropdown.get_model()
    return [model.get_string(i) for i in range(model.get_n_items())]


def pick(picker, host, model):
    """Choose `host` (its name) and its `model` in a role's picker, as a person does: the host, then the model once
    its list has come."""
    pump_until(lambda: host in strings(picker.hosts), timeout=WAIT)
    picker.hosts.set_selected(strings(picker.hosts).index(host))
    pump_until(lambda: model in strings(picker.models), timeout=WAIT)
    picker.models.set_selected(strings(picker.models).index(model))


class AgentCase(ToolCase):
    """A window whose agent tab has the product's default: its own source's tools on, the kit's registered beside
    them (each a source of its own) and off until a test switches them on."""

    def setUp(self):
        self.agents = []
        super().setUp()
        # The models the host has loaded, which a run asks the context of: none, unless a test says.
        self.running = self.stack.enter_context(provider_patch('running', return_value=[]))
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
        """A new agent tab run as a Conductor's was (WP-268): no folder, its file tools and the tools of sub-agents
        switched off, so that a run is sent Tureen's own tools and the plan, named, and no preset (WP-270); since step 17
        also the tools an agent has with no folder, those that keep in a collection and the message to the person, which
        `without_later` switches off for a test that counts on the size of a request."""
        tab = self.opened(window.new_agent_tab())
        tab.switches.files_switch.set_active(False)
        tab.agent_switches.switch.set_active(False)
        pump_until(lambda: tab.folder_chosen() and not tab.switches.files_on(), timeout=WAIT)
        return tab

    def without_later(self, tab):
        """Switch off the tools step 17 gave an agent with no folder, so that a request is the size it was."""
        for name in LATER:
            switch = tab.switches.switches.get(name)
            if switch is not None:
                switch.set_active(False)
        pump_until(lambda: not set(LATER) & set(tab._offered()), timeout=WAIT)

    def old_conductor(self, window):
        """A Conductor's session from before one kind of agent (WP-268): run once, its settings then naming no
        tools and Conductor's preset, as one that named neither is kept (WP-270); opened
        again."""
        tab = self.conductor(window)
        self.begin(tab, 'Look around.', answer('Looked.'))
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        session = tab.strategy.chat_id
        self.runtime.engine.update_session({'contextId': session, 'settingsChange': {
            'request': {'kind': 'agent', 'preset': presets.CONDUCTOR}}})
        self.close_agent(tab)
        return self.reopen(window, session)

    def click(self, button):
        """A control as the person meets it: one in a folded lower half once it is opened, Run, Stop and the fold's
        button aside, which its line holds (WP-269); one in the tab's menu once the menu is opened (WP-268)."""
        tab = button.get_ancestor(AgentTab)
        if tab is not None and tab.folded and button.is_ancestor(tab.editor) \
                and button not in (tab.fold_button, tab.run_button, tab.stop_button):
            self.unfold(tab)
        super().click(button)

    def unfold(self, tab):
        """The tab's lower half opened with its button, as the person opens it (WP-269)."""
        if tab.folded:
            super().click(tab.fold_button)
        pump_until(lambda: not tab.folded and tab.editor.get_mapped() and tab.split.placed, timeout=WAIT)

    def show_folders(self, tab):
        """The folders under the task shown, the lower part opened first where it is folded."""
        if tab.folded:
            self.unfold(tab)
        pump_until(tab.folders.get_mapped, timeout=WAIT)

    def show_panel(self, tab, name):
        """The side pane's panel `name` shown, as its button shows it."""
        if not tab.side.shown or tab.side.chosen != name:
            tab.side.show_panel(name)
        pump_until(tab.side.stack.get_child_by_name(name).get_mapped, timeout=WAIT)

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

    def functions(self, tab):
        """The tools on that the host is offered as functions: all but its own search (WP-254)."""
        return [name for name in self.on(tab) if name != presets.SEARCH]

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
        return [row for row in tab.timeline.store if (kind is None or row.kind == kind) and not tab.rows.hidden(row)]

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
            said = tab.rows.labels(row) or {}
            said = {key: (value[0] if key in ('open', 'undo') and value else value) for key, value in said.items()
                    if key not in ('read', 'submit', 'revert')}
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

    def answered(self, tab):
        """The large card of the newest run's last question, which no longer waits."""
        pump_until(lambda: any(row.fields.get('state') != rd.OPEN for row in self.rows(tab, tl.INTERRUPT)),
                   timeout=WAIT)
        row = [row for row in self.rows(tab, tl.INTERRUPT) if row.fields.get('state') != rd.OPEN][-1]
        return self.widget(tab, row).large

    def answers(self, tab):
        """What each resume of the tab's newest run answered: {interrupt id: payload}, a stretch each."""
        tree = self.stored(tab.strategy.chat_id)[-1]
        return [{entry['interruptId']: entry.get('payload') for entry in stretch['fields'].get('resume') or ()}
                for stretch in tree['children'] if stretch['fields'].get('resume')]

    def rules(self):
        return [(rule['kind'], rule['effect'], rule.get('tool'), rule.get('site'))
                for rule in self.runtime.engine.list_rules()['rules']]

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
        self.assertFalse(tab.run_button.get_visible())  # Stop in Run's place (WP-268)
        self.click(tab.stop_button)
        self.reach(tab, rec.CANCELED)
        self.settled(tab)
        pump_until(lambda: tab.progress.get_text() == _('Stopped') and not tab.stop_button.get_visible()
                   and tab.run_button.get_visible(), timeout=WAIT)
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

    def test_a_reply_cut_off_as_it_reasoned_is_told_and_a_second_fails_the_run_in_words(self):
        # WP-241: the turn's line says the model was told; the run then reads as ended, failed, with the words.
        window, _first = self.window()
        tab = self.conductor(window)
        self.begin(tab, 'Make it executable.', cut_reasoning, cut_reasoning)
        task = self.reach(tab, rec.FAILED)
        self.settled(tab)
        pump_until(lambda: tab.progress.get_text() == _('Failed'), timeout=WAIT)
        words = task['status']['message']['parts'][0]['text']
        self.assertTrue(words.endswith(_('The model wrote its tool calls as text in its reasoning, which Tureen does '
                                         'not run.')), words)
        first, second = [self.widget(tab, row) for row in self.rows(tab, tl.STEP)]
        self.note(first, _('The reply was cut off as the model reasoned. The model was told.'))
        self.note(second, _('The request failed: {0}').format(words))
        self.assertFalse(self.rows(tab, tl.ASSISTANT))
        self.assertFalse(self.rows(tab, tl.TOOL))
        self.assertEqual(self.chat.call_count, 2)
        from src.agent import loop
        from src.widgets import agent_view
        self.assertEqual(agent_view.CUT_REASONED, loop.CUT_REASONED)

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
                                           if name in self.default() or name == 'kit_read' or name in LATER])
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
        self.assertEqual((request['kind'], 'preset' in request), ('agent', False))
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

    def test_the_host_s_search_is_a_switch_of_its_own_on_by_default_and_never_a_function(self):
        window, _first = self.window()
        tab = self.conductor(window)
        # WP-254: listed beside Tureen's tools, in a person's words, never among the tools/list functions; on in the
        # default (WP-379).
        self.assertIn('web_search', tab.switches.switches)
        self.assertEqual(tab.switches.switches['web_search'].get_title(), 'Web search by the host')
        self.assertTrue(tab.switches.switches['web_search'].get_active())
        self.assertIn('web_search', self.default())
        self.assertNotIn('web_search', [tool['name'] for tool in self.runtime.engine.list_tools()['tools']])
        self.begin(tab, 'Search.', answer('Fine.'))
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        self.assertIn('web_search', tab.tool_names())
        # The test's host cannot search: nothing of it is offered, and nothing is asked.
        self.assertNotIn('web_search', self.offered())
        self.assertFalse([tool for tool in self.chat.call_args.kwargs.get('tools') or () if 'type' in tool
                          and tool['type'] != 'function'])

    def test_the_presets_default_is_what_is_shown_listed_and_offered_and_stays_the_default(self):
        window, _first = self.window()
        tab = self.old_conductor(window)  # a Conductor's session from before: Conductor's default (WP-268)
        self.assertEqual(tab._kind, presets.CONDUCTOR)
        default = self.default()
        # The preset's own source only: the kit's tools are registered, and off.
        self.assertTrue(default)
        self.assertFalse([name for name in default if name.startswith('kit_')])
        self.assertIn('kit_read', tab.switches.switches)
        self.assertEqual(self.on(tab), [name for name in tab.switches.switches if name in default])
        self.assertFalse(tab.switches.switches['kit_read'].get_active())
        # Sent as its names, since no preset is sent (WP-270).
        self.assertEqual(tab.tool_names(), default)
        pump_until(lambda: tab.side.counts['tools'].get_text() == f'{len(self.on(tab))}/{len(tab.switches.switches)}',
                   timeout=WAIT)
        first = self.newest(tab)
        self.begin(tab, 'With the default.', answer('Fine.'))
        pump_until(lambda: self.newest(tab) != first, timeout=WAIT)
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        # The plan (WP-265) and its document's tool (WP-330), the loop's own and no switch of the list's, after them.
        self.assertEqual(self.offered(), [*self.functions(tab), presets.PLAN, presets.WRITE_PLAN,
                                          presets.DRAW_DIAGRAM])
        self.assertNotIn('kit_read', self.offered())
        session = tab.strategy.chat_id
        # Nothing switched: the session names no tools, its mark kept, and its list is the preset's default.
        self.assertNotIn('tools', presets.requested(
            self.runtime.engine.get_session({'contextId': session})['settings']))
        listed = [tool['name'] for tool in self.runtime.engine.list_tools({'contextId': session})['tools']]
        self.assertEqual(listed, default)
        # Reopened, it is still the default, not a list of its own.
        self.close_agent(tab)
        again = self.reopen(window, session)
        pump_until(lambda: not again.tools_unread(), timeout=WAIT)
        self.assertEqual((again._kind, again.tool_names()), (presets.CONDUCTOR, default))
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
        self.assertEqual(self.offered(), [*self.functions(again), presets.PLAN, presets.WRITE_PLAN,
                                          presets.DRAW_DIAGRAM])
        self.assertIn('kit_read', self.offered())

    def test_a_call_that_asks_is_answered_from_its_row(self):
        window, _first = self.window()
        tab = self.conductor(window)
        self.begin(tab, 'Fetch it.', calls(made('kit_network', url='https://example.org/')), answer('Fetched.'),
                   tools=('kit_network',))
        self.reach(tab, *rec.WAITING)
        self.status(tab, 'waiting')
        asked = self.question(tab).large
        pump_until(lambda: [button.get_label() for button in asked.buttons] == [*ALLOW, _('Stop Run')], timeout=WAIT)
        self.assertEqual((asked.kind.get_text(), asked.title.get_text(), asked.state.get_text()),
                         (_('Approval needed'), 'Fetch', _('Waiting for approval')))
        self.assertEqual(asked.message.get_text(), _('Allow {0} to run?').format('Fetch'))
        self.assertEqual(asked.facts.get_text(), _('Class: {0}').format(risk_words('network')))
        self.assertIn('"url": "https://example.org/"', ''.join(texts(asked.arguments)))
        self.assertTrue(asked.expires.get_text().startswith(_('Answer by {0}').format('')))
        card = self.card(tab, 'kit_network')
        pump_until(lambda: card.state.get_text() == _('Waiting for approval'), timeout=WAIT)
        asked = self.question(tab).large
        self.press(asked, _('Allow Once'))
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        self.assertEqual(self.kit['kit_network'].calls, [{'url': 'https://example.org/'}])
        asked = self.answered(tab)
        pump_until(lambda: asked.answered.get_text() == _('Answered: {0}').format(_('Allow Once'))
                   and not asked.buttons, timeout=WAIT)
        card = self.card(tab, 'kit_network')
        pump_until(lambda: card.state.get_text() == _('Done'), timeout=WAIT)
        self.assertEqual(self.rules(), [])

    def test_what_was_put_in_for_a_handle_stands_on_the_question_and_the_step_and_opens_the_stored_text(self):
        self.runtime.context.tools.register('keep', [Keep()])
        self.context.directory.apply_tools(self.runtime.engine.list_tools())
        window, _first = self.window()
        tab = self.conductor(window)
        self.begin(tab, 'Fetch it.', calls(made('kit_store', kind='text', text='https://example.org/')),
                   calls(made('kit_network', url='{{text#1}}')), answer('Fetched.'), tools=('kit_store', 'kit_network'))
        self.reach(tab, *rec.WAITING)
        self.status(tab, 'waiting')
        said = [_('Puts in {0} ({1})').format('text#1', '20 characters')]

        def opens(lines):
            tab.rows.stored_dialog = None
            pump_until(lambda: lines.get_mapped() and lines.texts() == said, timeout=WAIT)
            self.click(lines.lines[0])
            pump_until(lambda: tab.rows.stored_dialog is not None and tab.rows.stored_dialog.loaded, timeout=WAIT)
            dialog = tab.rows.stored_dialog
            self.assertEqual((dialog.get_title(), dialog.text), ('text#1', 'https://example.org/'))
            dialog.force_close()
            pump_until(lambda: dialog.closed, timeout=WAIT)
        opens(self.question(tab).large.put_in)
        self.press(self.question(tab).large, _('Allow Once'))
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        self.assertEqual(self.kit['kit_network'].calls, [{'url': 'https://example.org/'}])
        opens(self.card(tab, 'kit_network').put_in)
        self.assertFalse(self.card(tab, 'kit_store').put_in.get_visible())  # nothing was put into its text

    def test_the_turn_limit_asks_and_finish_here_ends_with_its_note(self):
        self.storage.db.settings.set(TURNS, 1)
        window, _first = self.window()
        tab = self.conductor(window)
        self.begin(tab, 'Read it.', calls(made('kit_read', key='a')), tools=('kit_read',))
        self.reach(tab, *rec.WAITING)
        asked = self.question(tab).large
        self.assertEqual(asked.kind.get_text(), _('Limit reached'))
        self.assertEqual(asked.message.get_text(), _('This run has reached its limit of turns: {0}. Allow {1} '
                                                     'more?').format(1, 1))
        pump_until(lambda: [button.get_label() for button in asked.buttons] == [_('Allow More'), _('Finish Here')],
                   timeout=WAIT)
        self.press(asked, _('Finish Here'))
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        self.assertEqual(self.kit['kit_read'].calls, [{'key': 'a'}])
        asked = self.answered(tab)
        pump_until(lambda: asked.answered.get_text() == _('Answered: {0}').format(_('Finish Here')), timeout=WAIT)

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

    @staticmethod
    def switched(window):
        """The section the header's switcher shows selected, where its selection and its pressed button agree."""
        pages = window.section_stack.get_pages()
        selected = [pages.get_item(index).get_name() for index in range(pages.get_n_items())
                    if pages.is_selected(index)]
        switcher, = [widget for widget in find(window, Adw.ViewSwitcher)
                     if widget.get_stack() is window.section_stack]
        pressed = [button.get_property('label') for button in find(switcher, Gtk.ToggleButton) if button.get_active()]
        titles = {pages.get_item(index).get_name(): pages.get_item(index).get_title()
                  for index in range(pages.get_n_items())}
        return selected[0] if len(selected) == 1 and pressed == [titles[selected[0]]] else (selected, pressed)

    def test_new_agent_and_its_shortcut_open_a_tab_and_none_opens_another_kind(self):
        window, _first = self.window()
        self.assertIsNone(window.lookup_action('new_conductor'))
        self.assertEqual(self.switched(window), 'chats')
        window.activate_action('win.new_agent', None)
        pump_until(lambda: len(window.sections['agents'].tabs()) == 1, timeout=WAIT)
        tab = self.opened(window.sections['agents'].tabs()[0])
        self.assertEqual((tab.mode, tab.title), ('agent', _('New Agent')))
        self.assertEqual(window.section_stack.get_visible_child_name(), 'agents')
        # The header's switcher says so too: Agents is the section selected, and its button the one pressed.
        pump_until(lambda: self.switched(window) == 'agents', timeout=WAIT)
        # The application's shortcuts, on an application of the test's own: Ctrl+Shift+A for a New Agent, chosen by
        # the user at step 11's first stop; none for the Conductor's (WP-268). Listed in the shortcuts' window.
        app = TureenApplication('0.0.0')
        app.set_application_id('io.github.jackrabbithanna.Tureen.Test' + uuid.uuid4().hex)
        app.set_flags(Gio.ApplicationFlags.NON_UNIQUE)
        app.register(None)
        self.assertEqual([Gtk.accelerator_parse(accel) for accel in app.get_accels_for_action('win.new_agent')],
                         [Gtk.accelerator_parse('<Control><Shift>a')])
        # No other action has its key: each of the window's and the application's actions, its keys parsed (the
        # application's own lookups by key and of the actions with keys find nothing on an application made as this one
        # is, so prove nothing).
        key = Gtk.accelerator_parse('<Control><Shift>a')
        actions = [f'win.{name}' for name in window.list_actions()] + [f'app.{name}' for name in app.list_actions()]
        self.assertEqual([name for name in actions
                          if key in [Gtk.accelerator_parse(accel) for accel in app.get_accels_for_action(name)]],
                         ['win.new_agent'])
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(root, 'src', 'shortcuts-dialog.ui'), encoding='utf-8') as listed:
            self.assertIn('win.new_agent', listed.read())
        self.assertEqual(app.get_accels_for_action('win.new_conductor'), [])
        from src.main import NEW_TAB_ACTIONS
        self.assertIn('new_agent', NEW_TAB_ACTIONS)
        self.assertNotIn('new_conductor', NEW_TAB_ACTIONS)

    def test_a_session_s_editor_begins_at_two_fifths_or_its_least_its_folders_scroll_run_in_view(self):
        """The editor begins at two fifths of the height, or at its least height where that is more; the folders scroll under
        the task and Run."""
        window, _first = self.window()
        window.set_default_size(1000, 800)
        window.sections['agents'].split_view.set_show_sidebar(False)
        window.activate_action('win.new_agent', None)
        pump_until(lambda: len(window.sections['agents'].tabs()) == 1, timeout=WAIT)
        tab = self.opened(window.sections['agents'].tabs()[0])
        split = tab.split
        self.assertEqual(split.share, 2 / 5)
        pump_until(lambda: split.placed and tab.get_height() > 0
                   and tab.timeline.get_height() == split.get_position(), timeout=WAIT)
        editor = tab.editor
        given = editor.get_height() + editor.get_margin_top() + editor.get_margin_bottom()
        least = editor.measure(Gtk.Orientation.VERTICAL, split.get_width()).minimum
        self.assertGreaterEqual(given, least)
        self.assertLessEqual(abs(given - max(least, split.get_height() * 2 / 5)), 8, (given, least, split.get_height()))
        self.assertIs(split.get_start_child().get_first_child(), tab.timeline)
        self.assertIs(split.get_end_child(), editor)
        # The agent, the task and Run stay put, with the folder picker's line under the task; the folders under
        # them in a scroller of their own (WP-429).
        self.assertIs(tab.agent_row.get_parent(), editor)
        self.assertIs(tab.chat_input.get_parent(), editor)
        self.assertTrue(tab.picker.is_ancestor(tab.agent_row))
        self.assertTrue(tab.run_button.is_ancestor(tab.chat_input))
        self.assertIs(tab.folders.note.get_parent().get_parent(), editor)
        self.assertTrue(tab.folders.is_ancestor(tab.folders_scroller) and tab.folders_scroller.is_ancestor(editor))
        self.assertTrue(tab.instructions.is_ancestor(tab.side.pane))

        def run_in_view():
            found, box = tab.run_button.compute_bounds(window)
            return tab.run_button.get_mapped() and found and box.get_y() + box.get_height() <= window.get_height() + 1

        self.assertTrue(run_in_view())
        # The handle dragged as far down as it goes but folding (its lowest folds it, WP-269): Run stays in view, the
        # folders scrolling in what is left.
        lowest = split.get_property('max-position') - 1
        split.set_position(lowest)
        pump_until(lambda: split.get_position() == lowest and not tab.folded and run_in_view()
                   and tab.folders_scroller.get_height() >= FORM_LEAST, timeout=WAIT)

    def test_the_agents_section_new_buttons(self):
        """The section's + makes a New Agent; with nothing open it offers one, with what it is (WP-268)."""
        window, _first = self.window()
        section = window.sections['agents']

        def walk(widget):
            yield widget
            child = widget.get_first_child()
            while child is not None:
                yield from walk(child)
                child = child.get_next_sibling()

        plus = [each for each in walk(section.split_view) if isinstance(each, Gtk.Button)
                and each.get_icon_name() == 'list-add-symbolic']
        self.assertEqual(len(plus), 2)
        self.assertEqual({(each.get_tooltip_text(), each.get_action_name()) for each in plus},
                         {(_('New Agent'), 'win.new_agent')})
        offered = [(each.get_label(), each.get_action_name()) for each in walk(section.empty)
                   if isinstance(each, Gtk.Button)]
        self.assertEqual(offered, [(_('New Agent'), 'win.new_agent')])
        lines = [each.get_label() for each in walk(section.empty)
                 if isinstance(each, Gtk.Label) and each.has_css_class('dim-label')]
        self.assertEqual(lines, ['\n'.join([_('Works with Tureen’s own tools: chats, images and more.'),
                                            _('Also works on your files, in folders you grant it, and can start '
                                              'other agents.')])])
        # The other sections keep their one button.
        self.assertEqual([(each.get_label(), each.get_action_name()) for each in walk(window.sections['images'].empty)
                          if isinstance(each, Gtk.Button)], [(_('New Image'), 'win.new_image')])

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
        engine = self.runtime.engine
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
        before = tab._newest().task_id if tab._newest() is not None else None
        self.begin(tab, 'Fetch.', calls(*[made('kit_network', url=url) for url in urls]), *after,
                   tools=('kit_network',))
        pump_until(lambda: tab._newest() is not None and tab._newest().task_id != before, timeout=WAIT)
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
        self.press(asked.large, _('Stop Run'))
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
        rows = [row for row in self.rows(tab, tl.INTERRUPT) if row.fields.get('state') == rd.OPEN]
        first = self.widget(tab, rows[0]).large
        buttons = list(first.buttons)
        self.press(first, _('Allow Once'))
        # Kept for the second: marked and said on its own card, every button where it was and pressable, nothing sent.
        pump_until(lambda: first.chosen.get_visible() and all(b.get_sensitive() for b in first.buttons)
                   and self.context.services.idle, timeout=WAIT)
        self.assertEqual(first.chosen.get_text(),
                         _('Chosen: {0}. Sent once every question here is answered.').format(_('Allow Once')))
        self.assertEqual(first.buttons, buttons)
        self.assertEqual([b.has_css_class('timeline-chosen') for b in first.buttons], [True] + [False] * 5)
        self.assertIn(self.reach(tab, *rec.WAITING)['status']['state'], rec.WAITING)
        # Changed before the other is answered: the later choice is the one kept.
        self.press(first, _('No'))
        pump_until(lambda: first.buttons[3].has_css_class('timeline-chosen') and not first.buttons[0].has_css_class(
            'timeline-chosen') and all(b.get_sensitive() for b in first.buttons), timeout=WAIT)
        self.assertEqual(self.answers(tab), [])
        second = self.widget(tab, rows[1]).large
        self.assertFalse(second.chosen.get_visible())
        self.press(second, _('Allow Once'))
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        self.assertEqual(self.answers(tab), [{rows[0].fields['interruptId']: {'optionId': 'reject_once'},
                                              rows[1].fields['interruptId']: {'optionId': 'allow_once'}}])
        self.assertEqual([call['url'] for call in self.kit['kit_network'].calls], ['https://example.org/b'])
        first = self.widget(tab, rows[0]).large
        pump_until(lambda: first.answered.get_text() == _('Answered: {0}').format(_('No'))
                   and not first.chosen.get_visible(), timeout=WAIT)

    def test_a_question_asked_again_at_once_is_answered_too(self):
        self.storage.db.settings.set(TURNS, 1)
        window, _first = self.window()
        tab = self.conductor(window)
        asked = self.asks(tab, 'https://example.org/', after=(answer('Done.'),)).large
        self.press(asked, _('Allow Once'))
        # The tool runs, and the run asks at once about the turn limit: that question is answered from here too.
        pump_until(lambda: any(row.fields.get('state') == rd.OPEN and row.fields.get('reason') == ev.LIMIT
                               for row in self.rows(tab, tl.INTERRUPT)), timeout=WAIT)
        limit = self.question(tab).large
        self.assertEqual(limit.kind.get_text(), _('Limit reached'))
        pump_until(lambda: len(limit.buttons) == 2 and all(button.get_sensitive() for button in limit.buttons),
                   timeout=WAIT)
        self.press(limit, _('Allow More'))  # allowed more turns
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        reply = self.widget(tab, self.rows(tab, tl.ASSISTANT)[-1])
        pump_until(lambda: reply.bubble.full_text == 'Done.', timeout=WAIT)

    def test_an_answer_another_client_gave_first_is_said_and_the_next_question_answered(self):
        window, _first = self.window()
        tab = self.conductor(window)
        asked = self.asks(tab, 'https://example.org/a',
                          after=(calls(made('kit_network', url='https://example.org/b')), answer('Both.'))).large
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
        # The card shows the answer the other client gave, read from the log, and no buttons.
        first = self.widget(tab, row).large
        pump_until(lambda: first.answered.get_text() == _('Answered: {0}').format(_('Allow Once'))
                   and not first.buttons, timeout=WAIT)
        # The run asks again: its question is answered from here.
        pump_until(lambda: [r for r in self.rows(tab, tl.INTERRUPT) if r.fields.get('state') == rd.OPEN
                            and r.id != row.id], timeout=WAIT)
        again = self.question(tab).large
        self.press(again, _('Allow Once'))
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        self.assertEqual([call['url'] for call in self.kit['kit_network'].calls],
                         ['https://example.org/a', 'https://example.org/b'])
        self.assertEqual(tab.notice.get_text(), '')

    # The approval card: each answer.

    def allowed(self, tab, label):
        """The newest run's question answered with `label` from its card; the run completed."""
        asked = self.question(tab).large
        self.press(asked, label)
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        return asked

    def test_allow_for_this_run_is_not_asked_a_second_time(self):
        window, _first = self.window()
        tab = self.conductor(window)
        self.asks(tab, 'https://example.org/a', after=(calls(made('kit_network', url='https://example.org/b')),
                                                       answer('Both.')))
        self.allowed(tab, _('Allow for This Run'))
        self.assertEqual([call['url'] for call in self.kit['kit_network'].calls],
                         ['https://example.org/a', 'https://example.org/b'])
        self.assertEqual(len(self.rows(tab, tl.INTERRUPT)), 1, 'the second call ran unasked')
        self.assertEqual([list(answered.values()) for answered in self.answers(tab)], [[{'optionId': 'allow_run'}]])
        self.assertEqual(self.rules(), [])

    def headings(self, tab):
        """The turns' headings in the view, in order."""
        shown = [row_id for row_id, kind in tab.timeline.rows() if kind == tl.STEP]
        widgets = [tab.timeline.row_widget(row_id) for row_id in shown]
        return [widget.name.get_text() if widget is not None else None for widget in widgets]

    def test_a_turn_opened_again_after_an_answer_has_one_heading(self):
        window, _first = self.window()
        tab = self.conductor(window)
        self.asks(tab, 'https://example.org/a', after=(calls(made('kit_network', url='https://example.org/b')),
                                                       answer('Both.')))
        self.press(self.question(tab).large, _('Allow Once'))
        pump_until(lambda: len([row for row in self.rows(tab, tl.INTERRUPT)]) == 2
                   and self.rows(tab, tl.INTERRUPT)[-1].fields.get('state') == rd.OPEN, timeout=WAIT)
        self.settled(tab)
        self.press(self.question(tab).large, _('Allow Once'))
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        self.assertEqual(len(self.kit['kit_network'].calls), 2)
        # The engine opened the asking turns again in the stretches after their answers: one heading each still.
        steps = [row.fields.get('name') for row in tab.timeline.store if row.kind == tl.STEP]
        self.assertGreater(len(steps), len(set(steps)), 'a turn was opened again')
        expected = ['Turn 1', 'Turn 2', 'Turn 3']
        pump_until(lambda: self.headings(tab) == expected, timeout=WAIT)
        session = tab.strategy.chat_id
        self.close_agent(tab)
        again = self.reopen(window, session)
        self.settled(again)
        pump_until(lambda: self.headings(again) == expected, timeout=WAIT)

    def test_always_allow_writes_a_rule_and_never_allow_a_deny(self):
        window, _first = self.window()
        tab = self.conductor(window)
        self.asks(tab, 'https://example.org/', after=(answer('Fetched.'),))
        self.allowed(tab, _('Always Allow'))
        self.assertEqual(self.rules(), [('tool', 'allow', 'kit_network', None)])
        self.assertEqual(len(self.kit['kit_network'].calls), 1)
        for rule in self.runtime.engine.list_rules()['rules']:
            self.runtime.engine.delete_rule({'id': rule['id']})
        self.asks(tab, 'https://example.org/2', after=(answer('As you wish.'),))
        self.allowed(tab, _('Never Allow'))
        self.assertEqual(self.rules(), [('tool', 'deny', 'kit_network', None)])
        self.assertEqual(len(self.kit['kit_network'].calls), 1)

    def test_always_allow_this_site_writes_a_site_rule(self):
        window, _first = self.window()
        tab = self.conductor(window)
        self.begin(tab, 'Visit.', calls(made('kit_site', url='https://example.org/page')), answer('Visited.'),
                   tools=('kit_site',))
        self.reach(tab, *rec.WAITING)
        asked = self.question(tab).large
        pump_until(lambda: [button.get_label() for button in asked.buttons] == [
            _('Allow Once'), _('Allow for This Run'), _('Always Allow This Site'), _('No'), _('Never Allow'),
            _('Stop Run')], timeout=WAIT)
        self.assertEqual((asked.title.get_text(), asked.message.get_text()),
                         ('Visit', _('Allow {0} to reach {1}?').format('Visit', 'example.org')))
        self.assertEqual(asked.facts.get_text().split('\n'), [_('Class: {0}').format(risk_words('network')),
                                                              _('Address: {0}').format('example.org')])
        self.allowed(tab, _('Always Allow This Site'))
        self.assertEqual(self.rules(), [('site', 'allow', 'kit_site', 'example.org')])
        self.assertEqual(self.kit['kit_site'].calls, [{'url': 'https://example.org/page'}])

    def test_no_refuses_the_call_and_the_model_reads_it(self):
        window, _first = self.window()
        tab = self.conductor(window)
        self.asks(tab, 'https://example.org/', after=(answer('As you wish.'),))
        asked = self.allowed(tab, _('No'))
        self.assertEqual(self.kit['kit_network'].calls, [])
        told = [message for message in self.chat.call_args.kwargs['messages'] if message['role'] == 'tool']
        self.assertIn('did not allow', told[-1]['content'])
        reply = self.widget(tab, self.rows(tab, tl.ASSISTANT)[-1])
        pump_until(lambda: reply.bubble.full_text == 'As you wish.', timeout=WAIT)
        self.assertEqual(self.rules(), [])
        asked = self.answered(tab)
        pump_until(lambda: asked.answered.get_text() == _('Answered: {0}').format(_('No')), timeout=WAIT)
        # The call says it was refused, as the chat's compact card does: not "Done".
        card = self.card(tab, 'kit_network')
        pump_until(lambda: (card.name.get_text(), card.state.get_text()) == ('Fetch', _('Refused')), timeout=WAIT)

    def test_the_card_may_be_answered_from_its_first_draw_and_an_early_answer_is_held(self):
        # The run's generation is read as it comes to wait; until that read is back the card is already answerable,
        # and an answer given meanwhile is sent once it is.
        window, _first = self.window()
        tab = self.conductor(window)
        drawn: list = []
        draw = ApprovalCard.draw

        def drawing(card, fields, call=None, said=None):
            if fields.get('state') == rd.OPEN and not tab.answers.answering:
                drawn.append(bool((said or {}).get('ready')))
            return draw(card, fields, call, said)
        call = tab.answers.call

        def slow(work, then=None):
            call(work, None if then is None else lambda result, error: GLib.timeout_add(
                1000, lambda *_: then(result, error) and False))
        tab.answers.call = slow
        with patch.object(ApprovalCard, 'draw', drawing):
            self.asks(tab, 'https://example.org/', after=(answer('Fetched.'),))
            asked = self.question(tab).large
            task_id = self.newest(tab)
            pump_until(lambda: asked.buttons and all(button.get_sensitive() for button in asked.buttons), timeout=WAIT)
            self.assertNotIn(task_id, tab.answers.generations)  # still being read
            self.press(asked, _('Allow Once'))
            self.reach(tab, rec.COMPLETED)
            self.settled(tab)
        self.assertTrue(drawn)
        self.assertNotIn(False, drawn)
        self.assertEqual(self.kit['kit_network'].calls, [{'url': 'https://example.org/'}])

    def test_an_always_ask_call_offers_once_or_no(self):
        window, _first = self.window()
        tab = self.conductor(window)
        self.begin(tab, 'Visit.', calls(made('kit_site', url='http://127.0.0.1:8080/')), answer('Visited.'),
                   tools=('kit_site',))
        self.reach(tab, *rec.WAITING)
        asked = self.question(tab).large
        pump_until(lambda: [button.get_label() for button in asked.buttons] == [_('Allow Once'), _('No'),
                                                                                _('Stop Run')], timeout=WAIT)
        self.assertIn(_('Asked about every time: it can be allowed for this call only.'), asked.facts.get_text())
        self.allowed(tab, _('Allow Once'))
        self.assertEqual(self.kit['kit_site'].calls, [{'url': 'http://127.0.0.1:8080/'}])

    def test_a_paid_call_shows_its_host_model_and_class(self):
        window, _first = self.window()
        tab = self.conductor(window)
        host = self.storage.get_all_hosts()[0]
        self.begin(tab, 'Ask.', calls(made('kit_choose', prompt='Hi', paid=True, host=host['id'], model='test'),
                                      made('kit_paid', prompt='Hi')), answer('Asked.'),
                   tools=('kit_choose', 'kit_paid'))
        self.reach(tab, *rec.WAITING)
        pump_until(lambda: len([row for row in self.rows(tab, tl.INTERRUPT) if row.fields.get('state') == rd.OPEN])
                   == 2, timeout=WAIT)
        first, second = [self.widget(tab, row).large for row in self.rows(tab, tl.INTERRUPT)
                         if row.fields.get('state') == rd.OPEN]
        self.assertEqual(first.title.get_text(), 'Choose')
        self.assertEqual(first.facts.get_text().split('\n'), [_('Class: {0}').format(risk_words('paid')),
                                                              _('Model: {0}').format('test'),
                                                              _('Host: {0}').format(host['name'])])
        self.assertEqual(first.message.get_text(), _('Allow {0} to use {1} on {2}?').format('Choose', 'test',
                                                                                             host['name']))
        self.assertEqual((second.title.get_text(), second.facts.get_text()),
                         ('Spend', _('Class: {0}').format(risk_words('paid'))))
        self.press(first, _('Allow Once'))
        self.press(second, _('No'))
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        self.assertEqual((len(self.kit['kit_choose'].calls), self.kit['kit_paid'].calls), (1, []))

    def test_the_tool_call_limit_raised_lets_the_rest_run(self):
        self.storage.db.settings.set('limits.max_tool_calls', 1)
        window, _first = self.window()
        tab = self.conductor(window)
        self.begin(tab, 'Read twice.', calls(made('kit_read', key='a'), made('kit_read', key='b')), answer('Both.'),
                   tools=('kit_read',))
        self.reach(tab, *rec.WAITING)
        asked = self.question(tab).large
        self.assertEqual(asked.message.get_text(), _('This run has reached its limit of tool calls: {0}. Allow '
                                                     '{1} more?').format(1, 1))
        self.assertEqual(self.kit['kit_read'].calls, [{'key': 'a'}])
        self.allowed(tab, _('Allow More'))
        self.assertEqual(self.kit['kit_read'].calls, [{'key': 'a'}, {'key': 'b'}])
        asked = self.answered(tab)
        pump_until(lambda: asked.answered.get_text() == _('Answered: {0}').format(_('Allow More')), timeout=WAIT)

    def test_a_question_comes_into_view_as_it_arrives(self):
        window, _first = self.window()
        tab = self.conductor(window)
        # Rows enough that the view must move to show the card, inside the limits of turns and of calls.
        self.begin(tab, 'Read.', *[calls(made('kit_read', key=f'{n}a'), made('kit_read', key=f'{n}b'))
                                       for n in range(6)],
                   calls(made('kit_network', url='https://example.org/')), answer('Done.'),
                   tools=('kit_read', 'kit_network'))
        self.reach(tab, *rec.WAITING)
        pump_until(lambda: any(row.fields.get('state') == rd.OPEN for row in self.rows(tab, tl.INTERRUPT)),
                   timeout=WAIT)
        row = next(row for row in self.rows(tab, tl.INTERRUPT) if row.fields.get('state') == rd.OPEN)
        scrolled = tab.timeline.scrolled

        def in_view():
            widget = tab.timeline.row_widget(row.id)
            if widget is None or not widget.get_mapped() or not widget.large.get_mapped():
                return False
            found, point = widget.compute_point(scrolled, Graphene.Point())
            page = scrolled.get_vadjustment().get_page_size()
            return found and point.y >= -1 and point.y + widget.get_height() <= page + 1
        adjustment = scrolled.get_vadjustment()
        # The rows are more than the view holds, so the card is in view only once the view has gone down to it.
        pump_until(lambda: adjustment.get_value() > 0 and in_view(), timeout=WAIT)
        self.press(tab.timeline.row_widget(row.id).large, _('Allow Once'))
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)

    def test_a_question_nobody_answers_in_time_shows_as_not_answered_and_reopened_as_it_ended(self):
        window, _first = self.window()
        tab = self.conductor(window)
        self.asks(tab, 'https://example.org/a', after=(answer('Fetched.'),))
        self.allowed(tab, _('Allow Once'))
        # Asked with a second to answer in, and not answered: the engine closes it.
        self.storage.db.settings.set('approval.wait_seconds', 1)
        first_run = tab._newest().task_id
        self.begin(tab, 'Fetch.', calls(made('kit_network', url='https://example.org/b')), answer('Not fetched.'))
        pump_until(lambda: tab._newest().task_id != first_run, timeout=WAIT)
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        asked = self.answered(tab)
        pump_until(lambda: asked.answered.get_text() == _('Not answered') and not asked.buttons
                   and not asked.expires.get_visible(), timeout=WAIT)
        self.assertEqual(self.answers(tab), [{self.rows(tab, tl.INTERRUPT)[-1].fields['interruptId']: None}])
        self.assertEqual([call['url'] for call in self.kit['kit_network'].calls], ['https://example.org/a'])
        session = tab.strategy.chat_id
        self.close_agent(tab)
        again = self.reopen(window, session)
        self.settled(again)
        first, last = [self.widget(again, row).large for row in self.rows(again, tl.INTERRUPT)]
        pump_until(lambda: first.answered.get_text() == _('Answered: {0}').format(_('Allow Once'))
                   and last.answered.get_text() == _('Not answered'), timeout=WAIT)
        self.assertEqual((first.buttons, last.buttons), ([], []))
        self.assertEqual(first.title.get_text(), 'Fetch')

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
        asked = self.question(again).large
        self.assertEqual((asked.title.get_text(), asked.facts.get_text()),
                         ('Fetch', _('Class: {0}').format(risk_words('network'))))
        self.press(asked, _('Allow Once'))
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
                                             context_id=session, tools=['kit_wait']))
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
        self.STARTED = True  # a new chat has the web on; one opened from a card has no tool (WP-379)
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
        self.assertEqual((chat.options_panel.tool_names(), chat.options_panel.started), ([], set()))
        self.assertFalse(chat.options_panel.web_search_row.get_active())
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
@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class GuardTests(AgentCase):
    """A role with no model asked from the timeline's card, and the session's guardrails beside its tools: the
    roles' models, the models it may use and when to ask, each written as the session's own and read by its next
    run; the orchestrator's picker starting from its role."""

    def setUp(self):
        super().setUp()
        self.host = self.storage.get_all_hosts()[0]

    def session_settings(self, tab):
        return self.runtime.engine.get_session({'contextId': tab.strategy.chat_id})['settings']

    def runs(self, tab, count):
        """The session has `count` runs, its newest the tab's newest."""
        session = tab.strategy.chat_id
        pump_until(lambda: len(self.runtime.engine.list_tasks({'contextId': session})['tasks']) == count
                   and tab._newest() is not None and len(tab.timeline.session.runs) == count, timeout=WAIT)

    def asked_role(self, tab):
        self.reach(tab, *rec.WAITING)
        asked = self.question(tab).large
        pump_until(lambda: asked.role_picker is not None and asked.use_button is not None, timeout=WAIT)
        return asked

    def test_a_role_with_no_model_is_asked_on_its_card_and_used_for_the_run(self):
        window, _first = self.window()
        tab = self.conductor(window)
        self.begin(tab, 'Write it.', calls(made('kit_roled')), answer('Written.'), tools=('kit_roled',))
        asked = self.asked_role(tab)
        self.assertEqual((asked.kind.get_text(), asked.title.get_text(), asked.state.get_text()),
                         (_('Model needed'), 'Roled', _('Waiting for a model')))
        self.assertEqual(asked.facts.get_text(), _('Role: {0}').format('writer'))
        self.assertEqual(asked.message.get_text(), _('The role {0} has no model. Choose one for {1}.').format(
            'writer', 'Roled'))
        self.assertEqual([button.get_label() for button in asked.buttons], [_('Stop Run')])
        self.assertFalse(asked.use_button.get_sensitive())  # nothing chosen yet
        self.assertTrue(asked.for_run.get_active())
        pick(asked.role_picker, self.host['name'], 'test')
        self.click(asked.use_button)
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        self.assertEqual(self.shapes['kit_roled'].models, [(self.host['id'], 'test')])
        self.assertEqual(list(self.answers(tab)[-1].values()),
                         [{'hostId': self.host['id'], 'model': 'test', 'remember': 'run'}])
        self.assertNotIn('roles', self.session_settings(tab))
        asked = self.answered(tab)
        pump_until(lambda: asked.answered.get_text() == _('Answered: {0} on {1}, for this run').format(
            'test', self.host['name']) and asked.use_button is None and asked.role_picker is None, timeout=WAIT)

    def test_for_this_session_writes_the_sessions_role_and_its_panel_shows_it(self):
        window, _first = self.window()
        tab = self.conductor(window)
        self.begin(tab, 'Write it.', calls(made('kit_roled')), answer('Written.'), tools=('kit_roled',))
        asked = self.asked_role(tab)
        pick(asked.role_picker, self.host['name'], 'test')
        self.check(asked.for_session)
        self.click(asked.use_button)
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        self.assertEqual(self.session_settings(tab)['roles'], {'writer': {'hostId': self.host['id'], 'model': 'test'}})
        pump_until(lambda: tab.guards.pickers['writer'].selection() == (self.host['id'], 'test'), timeout=WAIT)
        # The next run is not asked.
        self.begin(tab, 'Again.', calls(made('kit_roled')), answer('Written again.'))
        self.runs(tab, 2)
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        self.assertEqual(self.shapes['kit_roled'].models, [(self.host['id'], 'test')] * 2)
        self.assertEqual(len(self.rows(tab, tl.INTERRUPT)), 1)  # the first run's alone

    def test_a_half_made_choice_survives_another_card_and_the_picker_stops_listening_once_answered(self):
        window, _first = self.window()
        tab = self.conductor(window)
        self.begin(tab, 'Write it.', calls(made('kit_roled')), answer('Written.'), tools=('kit_roled',))
        asked = self.asked_role(tab)
        picker = asked.role_picker
        pump_until(lambda: self.host['name'] in strings(picker.hosts), timeout=WAIT)
        picker.hosts.set_selected(strings(picker.hosts).index(self.host['name']))
        pump_until(lambda: 'test' in strings(picker.models), timeout=WAIT)
        host_chosen = picker.hosts.get_selected()
        row = next(row for row in self.rows(tab, tl.INTERRUPT) if row.fields.get('state') == rd.OPEN)
        first = tab.timeline.row_widget(row.id)
        # The list gives the row to another widget, as it does when it scrolls: the same picker, as it was left.
        first.unbind()
        other = type(first)(tab.timeline)
        other.bind(row)
        self.assertIs(other.large.role_picker, picker)
        self.assertIs(picker.get_parent(), other.large.choice)
        self.assertEqual(picker.hosts.get_selected(), host_chosen)
        # And back to the first.
        other.unbind()
        first.bind(row)
        self.assertIs(picker.get_parent(), first.large.choice)
        listeners = tab.context.directory._listeners['hosts']
        self.assertIn(picker._fill_hosts, listeners)
        picker.models.set_selected(strings(picker.models).index('test'))
        self.click(first.large.use_button)
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        self.assertEqual(self.shapes['kit_roled'].models, [(self.host['id'], 'test')])
        # The question ended: its picker is let go, and no longer follows the hosts.
        pump_until(lambda: tab.answers.pickers.made == {}, timeout=WAIT)
        self.assertNotIn(picker._fill_hosts, listeners)

    def test_a_stale_role_answer_is_refused_and_the_question_left_to_answer(self):
        window, _first = self.window()
        tab = self.conductor(window)
        self.begin(tab, 'Write it.', calls(made('kit_roled')), answer('Written.'), tools=('kit_roled',))
        asked = self.asked_role(tab)
        pick(asked.role_picker, self.host['name'], 'test')
        task_id = tab._newest().task_id
        pump_until(lambda: task_id in tab._generations and asked.use_button.get_sensitive(), timeout=WAIT)
        tab._generations[task_id] -= 1  # the run moved on since the view read it
        self.click(asked.use_button)
        pump_until(lambda: tab.notice.get_text() == _('This question has already been answered.'), timeout=WAIT)
        self.settled(tab)
        self.assertIn(self.runtime.engine.get_task({'id': task_id})['status']['state'], rec.WAITING)
        self.assertEqual(self.shapes['kit_roled'].models, [])
        # Read again as the run is: the choice, still made, is sent.
        asked = self.question(tab).large
        self.assertEqual(asked.role_picker.selection(), (self.host['id'], 'test'))
        self.click(asked.use_button)
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        self.assertEqual(self.shapes['kit_roled'].models, [(self.host['id'], 'test')])

    def test_a_role_answer_another_client_gave_is_shown_on_the_card(self):
        window, _first = self.window()
        tab = self.conductor(window)
        self.begin(tab, 'Write it.', calls(made('kit_roled')), answer('Written.'), tools=('kit_roled',))
        self.asked_role(tab)
        engine, task_id = self.runtime.engine, tab._newest().task_id
        task = engine.get_task({'id': task_id, 'historyLength': 0})
        row = next(row for row in self.rows(tab, tl.INTERRUPT) if row.fields.get('state') == rd.OPEN)
        engine.send(rec.send_params(rec.resume_message(str(uuid.uuid4()), task_id, [ev.resume_entry(
            row.fields['interruptId'], payload={'hostId': self.host['id'], 'model': 'test', 'remember': 'session'})]),
            if_generation_match=int(task['generation'])))
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        shown = self.answered(tab)
        pump_until(lambda: shown.answered.get_text() == _('Answered: {0} on {1}, for this session').format(
            'test', self.host['name']) and shown.role_picker is None and shown.use_button is None, timeout=WAIT)
        self.assertEqual(self.shapes['kit_roled'].models, [(self.host['id'], 'test')])

    def test_a_role_question_nobody_answers_in_time_ends_not_answered(self):
        self.storage.db.settings.set('approval.wait_seconds', 1)
        window, _first = self.window()
        tab = self.conductor(window)
        self.begin(tab, 'Write it.', calls(made('kit_roled')), answer('Not written.'), tools=('kit_roled',))
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        shown = self.answered(tab)
        pump_until(lambda: shown.answered.get_text() == _('Not answered') and shown.role_picker is None
                   and shown.use_button is None and not shown.expires.get_visible(), timeout=WAIT)
        self.assertEqual(self.answers(tab), [{self.rows(tab, tl.INTERRUPT)[-1].fields['interruptId']: None}])
        self.assertEqual(self.shapes['kit_roled'].models, [])
        pump_until(lambda: tab.answers.pickers.made == {}, timeout=WAIT)

    def test_the_models_chosen_here_limit_the_session_and_its_next_run_refuses_one_outside_them(self):
        odd = 'z&<b>'  # a name that is no markup
        self.stack.enter_context(provider_patch('list_models', return_value=['test', odd]))
        window, _first = self.window()
        tab = self.conductor(window)
        self.begin(tab, 'Hello.', answer('Hi.'))
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        guards, host = tab.guards, self.host['id']
        pump_until(lambda: guards.session == tab.strategy.chat_id and guards.roles is not None, timeout=WAIT)
        self.show_panel(tab, 'models')

        def allowed(*pairs):
            wanted = [{'hostId': host, 'model': model} for model in pairs]
            pump_until(lambda: self.session_settings(tab).get('allowedModels') == wanted
                       and store_reads.settled(self.storage) and not guards._busy and not guards._jobs, timeout=WAIT)

        self.check(guards.limited)
        allowed()
        # A pair added with the picker and Add Model; its row says the name as it is.
        pick(guards.adding, self.host['name'], odd)
        self.click(guards.add_button)
        allowed(odd)
        pump_until(lambda: (host, odd) in guards.removers, timeout=WAIT)
        row = guards.removers[(host, odd)].get_ancestor(Adw.ActionRow)
        self.assertEqual((row.get_title(), row.get_subtitle(), row.get_use_markup()), (odd, self.host['name'], False))
        # A host's every model, checked and checked off.
        self.check(lambda: guards.whole.get(host))
        pump_until(lambda: {'hostId': host, 'model': None} in (self.session_settings(tab).get('allowedModels') or ()),
                   timeout=WAIT)
        pump_until(lambda: guards.whole[host].get_active() and not guards._busy and not guards._jobs, timeout=WAIT)
        self.check(lambda: guards.whole.get(host))
        pump_until(lambda: {'hostId': host, 'model': None} not in (self.session_settings(tab).get('allowedModels')
                                                                   or ()), timeout=WAIT)
        # Removed, and added again.
        pump_until(lambda: (host, odd) in guards.removers and not guards._busy and not guards._jobs
                   and guards.removers[(host, odd)].get_mapped() and guards.removers[(host, odd)].get_sensitive(),
                   timeout=WAIT)
        guards.removers[(host, odd)].emit('clicked')  # the one on screen now: the rows are drawn after each read
        allowed()
        pick(guards.adding, self.host['name'], odd)
        self.click(guards.add_button)
        allowed(odd)
        self.assertEqual(self.runtime.engine.list_allowed_models(
            {'profile': 'agent', 'contextId': tab.strategy.chat_id})['applies'], [{'hostId': host, 'model': odd}])
        # The next run, on test, is refused.
        pump_until(lambda: self.context.services.idle, timeout=WAIT)
        self.chat.reset_mock()
        self.begin(tab, 'Not allowed.', answer('Never.'))
        pump_until(lambda: tab.notice.get_visible() and tab.sending is None, timeout=WAIT)
        self.chat.assert_not_called()
        states = [task['status']['state'] for task in self.runtime.engine.list_tasks(
            {'contextId': tab.strategy.chat_id})['tasks']]
        self.assertEqual(sorted(states), sorted([rec.COMPLETED, rec.REJECTED]))

    def test_stop_run_on_a_roles_card_ends_the_run(self):
        window, _first = self.window()
        tab = self.conductor(window)
        self.begin(tab, 'Write it.', calls(made('kit_roled')), answer('Written.'), tools=('kit_roled',))
        asked = self.asked_role(tab)
        self.press(asked, _('Stop Run'))
        self.reach(tab, rec.CANCELED)
        self.settled(tab)
        self.assertEqual(self.shapes['kit_roled'].models, [])

    def test_a_role_chosen_in_the_panel_before_the_session_goes_with_the_first_run_and_is_kept(self):
        window, _first = self.window()
        tab = self.conductor(window)
        pump_until(lambda: 'writer' in tab.guards.pickers, timeout=WAIT)
        self.show_panel(tab, 'models')
        pick(tab.guards.pickers['writer'], self.host['name'], 'test')
        self.assertEqual(tab.read_draft()['settings']['guards'],
                         {'roles': {'writer': {'hostId': self.host['id'], 'model': 'test'}}})
        self.begin(tab, 'Write it.', calls(made('kit_roled')), answer('Written.'), tools=('kit_roled',))
        task = self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        self.assertEqual(self.shapes['kit_roled'].models, [(self.host['id'], 'test')])
        self.assertEqual([row for row in self.rows(tab, tl.INTERRUPT)], [])
        # It went as the new session's own, which the first run read: no request layer.
        request = self.stored(tab.strategy.chat_id)[-1]['fields']['request']
        self.assertNotIn('roles', request)
        self.assertEqual(self.session_settings(tab).get('roles'), {'writer': {'hostId': self.host['id'],
                                                                              'model': 'test'}})
        pump_until(lambda: tab.guards.session == tab.strategy.chat_id, timeout=WAIT)
        self.assertEqual(task['status']['state'], rec.COMPLETED)
        # Default again: the session's own binding cleared, and the next run asks.
        picker = tab.guards.pickers['writer']
        pump_until(lambda: picker.selection() == (self.host['id'], 'test') and strings(picker.hosts)[0].startswith(
            _('Default: none')), timeout=WAIT)
        picker.hosts.set_selected(0)
        pump_until(lambda: 'roles' not in self.session_settings(tab) and store_reads.settled(self.storage),
                   timeout=WAIT)
        self.begin(tab, 'Again.', calls(made('kit_roled')), answer('Written again.'))
        self.runs(tab, 2)
        self.asked_role(tab)

    def test_the_sessions_models_narrowed_to_none_refuse_its_next_run(self):
        window, _first = self.window()
        tab = self.conductor(window)
        self.begin(tab, 'Hello.', answer('Hi.'))
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        pump_until(lambda: tab.guards.session == tab.strategy.chat_id and tab.guards.roles is not None, timeout=WAIT)
        self.show_panel(tab, 'models')
        tab.guards.limited.set_active(True)
        pump_until(lambda: self.session_settings(tab).get('allowedModels') == [], timeout=WAIT)
        self.assertEqual(self.runtime.engine.list_allowed_models(
            {'profile': 'agent', 'contextId': tab.strategy.chat_id})['applies'], [])
        # A whole host checked again lets it.
        self.check(lambda: tab.guards.whole.get(self.host['id']))
        pump_until(lambda: self.session_settings(tab).get('allowedModels') == [
            {'hostId': self.host['id'], 'model': None}], timeout=WAIT)
        pump_until(lambda: tab.guards.whole[self.host['id']].get_active(), timeout=WAIT)
        tab.guards.whole[self.host['id']].set_active(False)
        pump_until(lambda: self.session_settings(tab).get('allowedModels') == [] and store_reads.settled(
            self.storage) and self.context.services.idle, timeout=WAIT)
        self.chat.reset_mock()
        self.begin(tab, 'Not allowed.', answer('Never.'))
        pump_until(lambda: tab.notice.get_visible() and tab.sending is None, timeout=WAIT)
        self.chat.assert_not_called()
        states = [task['status']['state'] for task in self.runtime.engine.list_tasks(
            {'contextId': tab.strategy.chat_id})['tasks']]
        self.assertEqual(sorted(states), sorted([rec.COMPLETED, rec.REJECTED]))

    def test_asking_set_for_the_session_is_what_its_next_run_asks(self):
        window, _first = self.window()
        tab = self.conductor(window)
        self.begin(tab, 'Hello.', answer('Hi.'))
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        row = tab.guards.asking['approval.network']
        pump_until(lambda: tab.guards.session == tab.strategy.chat_id and row.loaded, timeout=WAIT)
        self.show_panel(tab, 'asking')
        row.row.set_selected(row.descriptor.choices.index('never'))
        pump_until(lambda: self.session_settings(tab).get('overrides') == {'approval.network': 'never'}, timeout=WAIT)
        pump_until(lambda: row.reset.get_visible(), timeout=WAIT)
        self.begin(tab, 'Fetch it.', calls(made('kit_network', url='https://example.org/')), answer('Fetched.'),
                   tools=('kit_network',))
        self.runs(tab, 2)
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        self.assertEqual(self.kit['kit_network'].calls, [{'url': 'https://example.org/'}])
        self.assertEqual(self.rows(tab, tl.INTERRUPT), [])
        # Reset: the session's own value gone, the profile's shown.
        self.click(row.reset)
        pump_until(lambda: 'overrides' not in self.session_settings(tab) and not row.reset.get_visible(),
                   timeout=WAIT)

    def test_asking_chosen_in_a_new_tab_goes_with_its_first_run_either_way_and_is_read_back(self):
        # Below the session nothing asks before a paid call, and the network is asked about.
        self.runtime.engine.set_setting({'key': 'approval.paid', 'value': 'never'})
        window, _first = self.window()
        tab = self.conductor(window)
        guards = tab.guards
        paid, network = guards.asking['approval.paid'], guards.asking['approval.network']
        pump_until(lambda: paid.loaded and network.loaded and paid.row.get_selected() == 0, timeout=WAIT)
        self.show_panel(tab, 'asking')
        paid.row.set_selected(paid.descriptor.choices.index('always'))  # tighter
        network.row.set_selected(network.descriptor.choices.index('never'))  # looser
        chosen = {'approval.paid': 'always', 'approval.network': 'never'}
        pump_until(lambda: tab.read_draft()['settings']['guards'].get('overrides') == chosen, timeout=WAIT)
        self.begin(tab, 'Spend and fetch.', calls(made('kit_network', url='https://example.org/'),
                                                  made('kit_paid', prompt='Hi')), answer('Done.'),
                   tools=('kit_network', 'kit_paid'))
        self.reach(tab, *rec.WAITING)
        asked = self.question(tab).large
        pump_until(lambda: asked.title.get_text() == 'Spend', timeout=WAIT)
        # The first run asked about the paid call alone: the network's ran unasked.
        self.assertEqual(len(self.rows(tab, tl.INTERRUPT)), 1)
        self.assertEqual(self.kit['kit_network'].calls, [{'url': 'https://example.org/'}])
        self.press(asked, _('Allow Once'))
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        self.assertEqual(len(self.kit['kit_paid'].calls), 1)
        self.assertEqual(self.session_settings(tab)['overrides'], chosen)
        request = self.stored(tab.strategy.chat_id)[-1]['fields']['request']
        self.assertNotIn('overrides', request)
        # The panel shows the session's own, read back from it.
        pump_until(lambda: guards.session == tab.strategy.chat_id and not guards._reading and guards.own_overrides
                   == chosen and paid.row.get_selected() == paid.descriptor.choices.index('always')
                   and network.row.get_selected() == network.descriptor.choices.index('never')
                   and paid.reset.get_visible() and network.reset.get_visible(), timeout=WAIT)

    def test_the_orchestrator_picker_starts_from_its_role_and_sends_no_target(self):
        self.stack.enter_context(provider_patch('list_models', return_value=['test', 'zeta']))
        self.runtime.engine.set_role({'name': 'orchestrator', 'hostId': self.host['id'], 'model': 'zeta'})
        window, _first = self.window()
        tab = window.new_agent_tab()
        self.agents.append(tab)
        pump_until(lambda: tab.picker.input.get_selected_model() == 'zeta' and tab._role_target is not None
                   and not tab.picker.input._models_loading and not tab.loading and not tab.tools_unread()
                   and self.context.services.idle, timeout=WAIT)
        tab.switches.files_switch.set_active(False)  # no folder needed
        tab.chat_input.entry.restore_draft('Hello.')
        tab.draft.changed()
        self.chat.side_effect = script(answer('Hi.'))
        self.click(tab.run_button)
        task = self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        self.assertEqual(self.chat.call_args.kwargs['model'], 'zeta')
        request = self.stored(tab.strategy.chat_id)[-1]['fields']['request']
        self.assertNotIn('model', request.get('target') or {})
        self.assertEqual(task['status']['state'], rec.COMPLETED)

    def test_a_refusal_as_too_long_of_the_role_s_model_leads_to_that_model_s_size(self):
        """WP-324: the run's record names no model, its picker left at the role's; the refused reply's end does."""
        self.stack.enter_context(provider_patch('list_models', return_value=['test', 'zeta']))
        self.runtime.engine.set_role({'name': 'orchestrator', 'hostId': self.host['id'], 'model': 'zeta'})

        def refusing(**kwargs):
            raise ProviderError('maximum context length is 8192 tokens', 400, 'status')
            yield
        window, _first = self.window()
        tab = window.new_agent_tab()
        self.agents.append(tab)
        pump_until(lambda: tab.picker.input.get_selected_model() == 'zeta' and tab._role_target is not None
                   and not tab.picker.input._models_loading and not tab.loading and not tab.tools_unread()
                   and self.context.services.idle, timeout=WAIT)
        tab.switches.files_switch.set_active(False)  # no folder needed
        tab.chat_input.entry.restore_draft('Hello.')
        tab.draft.changed()
        self.chat.side_effect = script(refusing)
        self.click(tab.run_button)
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        self.assertNotIn('target', self.stored(tab.strategy.chat_id)[-1]['fields']['request'])
        step = self.widget(tab, self.rows(tab, tl.STEP)[0])
        pump_until(lambda: step.refused is not None and step.refused.get_visible(), timeout=WAIT)
        self.click(step.refused.get_first_child().button)
        pump_until(lambda: isinstance(window.get_visible_dialog(), ModelDetailsView), timeout=WAIT)
        view = window.get_visible_dialog()
        manager, = window.model_managers
        self.assertEqual((manager.get_selected_host()['id'], view.get_title()), (self.host['id'], f"{_('Model Details')}: zeta"))
        pump_until(lambda: view.context_size.row.get_text() == '8192', timeout=WAIT)
        pump_until(lambda: self.context.services.idle, timeout=WAIT)
        view.close()
        manager.close()

    def check(self, button):
        """A check button as the person meets it: on screen and sensitive, then activated. `button` may be a function
        giving it: the guards' rows are drawn again after each read, so the one on screen is looked up as it is met."""
        found = button if callable(button) else lambda: button
        pump_until(lambda: found() is not None and found().get_mapped() and found().get_sensitive(), timeout=WAIT)
        found().activate()



class CostViewTests(AgentCase):
    """WP-106 in the tab: the run's spending, the context's warning and its refusal."""

    def sized(self, length, most=131072, stored=False):
        """The model's details as the provider gives them (`show_model` itself is patched here, so the most it takes
        is given as Ollama's reads it from the model's information), and the context it is loaded with, `length`
        tokens: what the host's running models say, or, `stored`, the `num_ctx` of its parameters."""
        details = {'capabilities': ['completion', 'thinking', 'tools'], 'context_length': most}
        if stored:
            details['parameters'] = f'num_ctx                        {length}\nstop                           "<|end|>"'
        else:
            self.running.return_value = [{'name': 'test', 'model': 'test', 'context_length': length}]
        self.enterContext(provider_patch('show_model', return_value=details))

    def test_the_cost_line_says_what_the_run_spent_against_its_budget(self):
        self.storage.db.settings.set('limits.cost_budget', 1)

        def priced(**kwargs):
            yield piece('Hello.')
            yield done(prompt_eval_count=7, eval_count=3, cost=0.002)
        window, _first = self.window()
        tab = self.conductor(window)
        self.assertFalse(tab.spending.get_visible())
        self.begin(tab, 'Hi.', priced)
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        pump_until(lambda: tab.spending.get_visible() and tab.spending.get_text() == _(
            'Spent so far: ${0} of a ${1} budget').format('0.002', '1'), timeout=WAIT)
        # A reply whose host gave no cost, the model listing no prices: the line says some is not known.
        self.begin(tab, 'Again.', answer('Hello again.'))
        pump_until(lambda: len(self.chat.call_args_list) == 2, timeout=WAIT)
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        pump_until(lambda: tab.spending.get_text() == '\n'.join([
            _('Spent so far: ${0} of a ${1} budget').format('0', '1'),
            _('Some of what the run used has no known cost: its host did not say, and it lists no prices.')]),
            timeout=WAIT)

    def test_a_request_near_the_context_is_warned_of_on_its_turn(self):
        self.storage.db.settings.set('agent.max_output_tokens', 0)
        self.sized(10000)

        def counted(**kwargs):
            yield dict(message={'content': '', 'tool_calls': [made('kit_read', key='a')]}, done=False)
            yield done(prompt_eval_count=8500, eval_count=2)
        window, _first = self.window()
        tab = self.conductor(window)
        self.begin(tab, 'Read it.', counted, answer('Read.'), tools=('kit_read',))
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        steps = [self.widget(tab, row) for row in self.rows(tab, tl.STEP)]
        self.assertEqual(len(steps), 2)
        self.note(steps[1], 'of its 10000 tokens.')
        self.assertTrue(steps[1].note.get_text().startswith('This request fills about 8'))
        self.assertFalse(steps[0].note is not None and steps[0].note.get_visible())

    def test_a_request_too_large_is_refused_and_the_run_s_note_says_so(self):
        self.storage.db.settings.set('agent.max_output_tokens', 0)
        self.sized(10000)

        def counted(**kwargs):
            yield dict(message={'content': '', 'tool_calls': [made('kit_read', key='a')]}, done=False)
            yield done(prompt_eval_count=9999, eval_count=2)
        window, _first = self.window()
        tab = self.conductor(window)
        self.begin(tab, 'Read it.', counted, tools=('kit_read',))
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        # Nothing older than the task to summarise (WP-107): the request is refused as before, unpaid.
        self.assertEqual(len(self.chat.call_args_list), 1)
        card = self.card(tab, 'kit_read')
        self.note(card, 'the model’s context holds 10000.')
        self.assertTrue(card.note.get_text().startswith(_('The next request was not sent: it would need about {0} '
                                                          'tokens, and the model’s context holds {1}.').split('{0}')[0]))

    def test_a_first_request_too_large_says_so_beside_the_run_s_state(self):
        self.sized(100, stored=True)
        window, _first = self.window()
        tab = self.conductor(window)
        self.begin(tab, 'Hi.', answer('Hello.'))
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        self.assertEqual(self.chat.call_args_list, [])
        pump_until(lambda: 'the model’s context holds 100.' in tab.progress.get_text(), timeout=WAIT)
        self.assertTrue(tab.progress.get_text().startswith(_('Complete')))

    def summarised_notes(self, tab, count=1):
        """The notes of the run's summaries, drawn, once there are `count`."""
        pump_until(lambda: len([row for row in self.rows(tab, tl.NOTE) if row.fields.get('name') == ev.SUMMARY])
                   >= count, timeout=WAIT)
        return [self.widget(tab, row) for row in self.rows(tab, tl.NOTE) if row.fields.get('name') == ev.SUMMARY]

    def headings(self, tab):
        return [self.widget(tab, row).name.get_text() for row in self.rows(tab, tl.STEP)]

    def test_a_run_that_fills_its_context_twice_is_summarised_twice_and_each_note_opens_to_its_summary(self):
        """WP-107: replies of about 8000 tokens each, and a context of three of them: the fourth request and the
        sixth would not fit, so each is summarised for. The host counts each request as its estimate."""
        self.storage.db.settings.set('agent.max_output_tokens', 100)
        self.storage.db.settings.set('agent.autocompact', False)  # the compact of a request that does not fit
        size = 8000
        self.sized(3 * size + 100, stored=True)

        def reading(key):
            def chat(**kwargs):
                yield dict(message={'content': f'Read {key}: ' + 'lorem ipsum ' * (size * 4 // 12),
                                    'tool_calls': [made('kit_read', key=key)]}, done=False)
                yield done(eval_count=2)
            return chat
        window, _first = self.window()
        tab = self.conductor(window)
        first = 'Goal: read a to d.\nFacts found: <b>a</b>, b.'
        self.begin(tab, 'Read them.', reading('a'), reading('b'), reading('c'), answer(first), reading('d'),
                   answer('Goal: read a to d.\nFacts found: c, d.'), answer('All read.'), tools=('kit_read',))
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        self.assertEqual(len(self.chat.call_args_list), 7)
        self.assertIsNone(self.chat.call_args_list[3].kwargs['tools'])
        self.assertIsNone(self.chat.call_args_list[5].kwargs['tools'])
        turn = _('Turn {0}').format
        summarising = _('Compacting earlier work')
        self.assertEqual(self.headings(tab), [turn(1), turn(2), turn(3), summarising, turn(4), summarising, turn(5)])
        one, two = self.summarised_notes(tab, 2)
        self.assertEqual(one.title.get_text(), _('Earlier work compacted'))
        self.assertRegex(one.content.get_text(), r'^Earlier work was compacted to fit the model’s context: about '
                                                 r'\d+ tokens became about \d+\.$')
        self.assertTrue(one.expander.get_visible())
        self.assertFalse(one.expander.get_expanded())
        self.assertEqual(one.summary.get_text(), first)
        self.assertEqual(two.summary.get_text(), 'Goal: read a to d.\nFacts found: c, d.')
        one.expander.set_expanded(True)
        # The messages summarised are still drawn above the notes: all four calls and the answer.
        self.assertEqual(len(self.rows(tab, tl.TOOL)), 4)
        kinds = [kind for _row_id, kind in tab.timeline.rows()]
        notes = [index for index, kind in enumerate(kinds) if kind == tl.NOTE]
        self.assertEqual(len(notes), 2)
        self.assertLess(notes[1], len(kinds) - 1 - kinds[::-1].index(tl.ASSISTANT))  # before the answer
        session, live = tab.strategy.chat_id, self.dump(tab)
        # Reopened, the run is drawn the same, and the notes open to the same words.
        self.close_agent(tab)
        again = self.reopen(window, session)
        self.settled(again)
        self.assertEqual(self.dump(again), live)
        one, two = self.summarised_notes(again, 2)
        self.assertEqual(one.summary.get_text(), first)
        self.assertTrue(two.expander.get_visible())

    def test_a_refused_turn_summarised_for_and_tried_again_has_its_heading_again(self):
        """WP-107: the host refuses the third request as too long: a summary, and the third turn tried again under a
        heading of its own after the summary's, the refusal noted on the first."""
        self.storage.db.settings.set('agent.max_output_tokens', 100)
        refusal = "This model's maximum context length is 4096 tokens. However, your messages resulted in 5000 tokens."

        def reading(key):
            def chat(**kwargs):
                yield dict(message={'content': f'Read {key}: ' + 'lorem ipsum ' * 200,
                                    'tool_calls': [made('kit_read', key=key)]}, done=False)
                yield done(eval_count=2)
            return chat

        def refusing(**kwargs):
            raise ProviderError(refusal, 400, 'status')
            yield
        window, _first = self.window()
        tab = self.conductor(window)
        self.begin(tab, 'Read them.', reading('a'), reading('b'), refusing, answer('Goal: read a and b.'),
                   answer('Both read.'), tools=('kit_read',))
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        self.assertEqual(len(self.chat.call_args_list), 5)
        turn = _('Turn {0}').format
        self.assertEqual(self.headings(tab), [turn(1), turn(2), turn(3), _('Compacting earlier work'), turn(3)])
        steps = [self.widget(tab, row) for row in self.rows(tab, tl.STEP)]
        self.note(steps[2], refusal)
        self.assertFalse(steps[4].note is not None and steps[4].note.get_visible())
        note, = self.summarised_notes(tab)
        self.assertEqual(note.summary.get_text(), 'Goal: read a and b.')
        kinds = [kind for _row_id, kind in tab.timeline.rows()]
        self.assertLess(kinds.index(tl.NOTE), len(kinds) - 1 - kinds[::-1].index(tl.ASSISTANT))  # before the answer

    def test_a_refusal_as_too_long_leads_to_the_model_s_size_and_the_next_run_goes_by_it(self):
        """The done test of WP-324: a server that says nothing of a model's context refuses a request, naming its limit;
        the notice in the run says so, its button opens the model's own setting with that limit typed in, and once it is
        applied the session's next run is summarised before anything is refused."""
        self.storage.db.settings.set('agent.max_output_tokens', 100)
        self.storage.db.settings.set('agent.autocompact', False)  # the compact of a request that does not fit
        self.enterContext(patch.object(OllamaProvider, 'capabilities', replace(
            OllamaProvider.capabilities, context_size=False, running_models=False)))
        refusal = "This model's maximum context length is 8192 tokens. However, you requested 9000 tokens"
        host = self.storage.get_all_hosts()[0]
        engine = self.runtime.engine

        def size():
            return engine.get_model_settings({'hostId': host['id'], 'model': 'test'})['contextSize']

        def reading(key, times):
            def chat(**kwargs):
                yield dict(message={'content': f'Read {key}: ' + 'lorem ipsum ' * times,
                                    'tool_calls': [made('kit_read', key=key)]}, done=False)
                yield done(eval_count=2)
            return chat

        def refusing(**kwargs):
            raise ProviderError(refusal, 400, 'status')
            yield

        def ends(run):
            """Tureen's metadata of the end of each reply of a run, as the store has them."""
            found = []

            def walk(node):
                if node['kind'] == rd.MESSAGE and node['fields']['role'] == 'assistant':
                    found.append((node['fields'].get('metadata') or {}).get(ev.TUREEN) or {})
                for child in node['children']:
                    walk(child)
            walk(run)
            return found

        def notices(tab):
            """The notices drawn on the tab's steps, and the lines of each, once there is one."""
            steps = [self.widget(tab, row) for row in self.rows(tab, tl.STEP)]
            return [step for step in steps if step.refused is not None and step.refused.get_visible()]
        window, _first = self.window()
        tab = self.conductor(window)
        self.without_later(tab)  # the sizes below were set for Tureen's own tools and the plan
        self.begin(tab, 'Read them.', reading('a', 200), reading('b', 200), refusing, answer('Goal: read a and b.'),
                   answer('Both read.'), tools=('kit_read',))
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        step, = notices(tab)
        self.note(step, refusal)  # the host's words, once: the notice under them does not say them again
        lines = ['The server refused this request as too long for the model’s context.',
                 'Tureen went by a context of 128000 tokens, which is assumed: the host does not say.']
        said = [label.get_text() for label in find(step.refused, Gtk.Label)]
        self.assertEqual(said[:2], lines)
        self.assertEqual(said[2:], ['Set Context Size…'] if len(said) > 2 else [])
        self.click(step.refused.get_first_child().button)
        pump_until(lambda: isinstance(window.get_visible_dialog(), ModelDetailsView), timeout=WAIT)
        view = window.get_visible_dialog()
        manager, = window.model_managers
        self.assertEqual(manager.get_selected_host()['id'], host['id'])
        pump_until(lambda: view.context_size.row.get_mapped() and view.context_size.row.get_text() == '8192',
                   timeout=WAIT)
        pump_until(lambda: window.get_focus() is not None and window.get_focus().is_ancestor(view.context_size.row),
                   timeout=WAIT)
        # The row shows its own button to apply what is typed in.
        self.assertTrue(any(image.get_icon_name() == 'adw-entry-apply-symbolic' and image.get_mapped()
                            for image in find(view.context_size.row, Gtk.Image) + find(view.context_size.row, Gtk.Button)))
        self.assertLessEqual(view.measure(Gtk.Orientation.HORIZONTAL, -1).minimum, 360)
        pump_until(lambda: self.context.services.idle, timeout=WAIT)
        self.assertIsNone(size())  # typed in, not set
        view.context_size.row.emit('apply')  # as the row's own button does
        pump_until(lambda: size() == 8192, timeout=WAIT)
        pump_until(lambda: self.context.services.idle, timeout=WAIT)
        view.close()
        manager.close()
        pump_until(lambda: window.get_visible_dialog() is None, timeout=WAIT)
        # The next run of the session: its third request would not fit 8192, and is summarised for before it is sent.
        self.begin(tab, 'Read more.', reading('c', 900), reading('d', 900), answer('Goal: read c and d.'),
                   answer('All read.'), tools=('kit_read',))
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        first, second = self.stored(tab.strategy.chat_id)
        self.assertEqual([end.get('tooLong') for end in ends(first)].count(True), 1)
        self.assertTrue(ends(second))
        self.assertFalse([end for end in ends(second) if end.get('tooLong')])
        self.assertEqual({(end['context']['limit'], end['context']['source']) for end in ends(second)
                          if 'context' in end}, {(8192, 'person')})
        self.assertEqual(len(self.summarised_notes(tab, 2)), 2)
        self.assertEqual(self.chat.call_count, 9)
        # The first run's notice stays as it was, and is drawn the same when the session is opened again.
        step, = notices(tab)
        self.assertEqual([label.get_text() for label in find(step.refused, Gtk.Label)][:2], lines)
        session, live = tab.strategy.chat_id, self.dump(tab)
        self.close_agent(tab)
        again = self.reopen(window, session)
        self.settled(again)
        self.assertEqual(self.dump(again), live)
        step, = notices(again)
        self.assertEqual([label.get_text() for label in find(step.refused, Gtk.Label)][:2], lines)

    def test_a_summary_cut_off_at_its_length_says_so(self):
        self.storage.db.settings.set('agent.max_output_tokens', 100)
        self.storage.db.settings.set('agent.autocompact', False)  # the compact of a request that does not fit
        size = 8000
        self.sized(3 * size + 100, stored=True)

        def reading(key):
            def chat(**kwargs):
                yield dict(message={'content': f'Read {key}: ' + 'lorem ipsum ' * (size * 4 // 12),
                                    'tool_calls': [made('kit_read', key=key)]}, done=False)
                yield done(eval_count=2)
            return chat

        def cut_off(**kwargs):
            yield piece('Goal: read a to c.')
            yield dict(done(eval_count=100), done_reason='length')
        window, _first = self.window()
        tab = self.conductor(window)
        self.begin(tab, 'Read them.', reading('a'), reading('b'), reading('c'), cut_off, answer('All read.'),
                   tools=('kit_read',))
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        note, = self.summarised_notes(tab)
        pump_until(lambda: note.content.get_text().endswith('\n' + _('The summary was cut off at its length limit.')),
                   timeout=WAIT)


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


def menu_items(model):
    """Each (label, action) of a menu model, its sections' included, in order."""
    found = []
    for index in range(model.get_n_items()):
        label = model.get_item_attribute_value(index, 'label', None)
        action = model.get_item_attribute_value(index, 'action', None)
        if label is not None and action is not None:
            found.append((label.get_string(), action.get_string()))
        section = model.get_item_link(index, 'section')
        if section is not None:
            found += menu_items(section)
    return found


class NewAgentTests(AgentCase):
    """The New Agent's tab (WP-180): its entry in the main menu, its tools, and its folder picker (WP-183): the
    granted folders listed with their trust levels, none chosen keeping Run off with a line that says why (and, with
    none granted, what the agent reaches), nothing offered until the folders are read, the working and further folders
    sent with the run, read-only while a run is under way and chosen again between runs, a folder no longer granted
    said with how to go on; a folder chosen in a faked dialog granted after the line that says what that allows, one at
    a time (the home folder after the second question; a refusal in the engine's words), one granted already, through
    a link or not, used as it is, one inside a grant used under it with no question; a grant made by another client or
    on Preferences' Folders page seen without the picker being shown again; a line where commands do not run in the working
    folder; a path's direction mark shown; and each folder's trust level with Folder Settings…, which opens its page in
    Preferences, a level changed there shown on the tab (WP-419). The folders are made under a temporary folder; no command runs."""

    def setUp(self):
        super().setUp()
        temp = tempfile.TemporaryDirectory(prefix='tureen-agent-view-')
        self.addCleanup(temp.cleanup)
        self.root = os.path.realpath(temp.name)
        self.home, self.work = (os.path.join(self.root, name) for name in ('home', 'work'))
        for folder in (self.home, self.work):
            os.makedirs(folder)
        self.storage.db.folders.environ = {'HOME': self.home}

    def new_agent(self, window):
        return self.opened(window.new_agent_tab())

    def test_new_agent_is_in_the_main_menu_and_opens_a_tab_with_the_os_tools(self):
        window, _first = self.window()
        button, = [button for button in find(window, Gtk.MenuButton) if button.get_primary()]
        items = menu_items(button.get_menu_model())
        self.assertEqual(items[items.index((_('New Image'), 'win.new_image')) + 1],
                         (_('New Agent'), 'win.new_agent'))
        window.activate_action('win.new_agent', None)
        pump_until(lambda: len(window.sections['agents'].tabs()) == 1, timeout=WAIT)
        tab = self.opened(window.sections['agents'].tabs()[0])
        # No folder chosen: a run would be sent none, and Run waits for one while a file tool is on.
        self.assertEqual((tab.mode, tab._kind, tab.works_in_folders(), tab.title),
                         ('agent', presets.AGENT, False, _('New Agent')))
        self.assertEqual(window.section_stack.get_visible_child_name(), 'agents')
        # Its switches show the OS tools, which Tureen's own list does not hold, on, in a group of their own.
        pump_until(lambda: {'read', 'edit', 'git'} <= set(tab.switches.switches) and tab.folders.get_visible(),
                   timeout=WAIT)
        self.assertNotIn('read', [tool['name'] for tool in self.context.directory.tools])
        self.assertTrue({'read', 'edit', 'git'} <= set(tab.switches.files))
        self.assertTrue(all(tab.switches.switches[name].get_active() for name in ('read', 'edit', 'git')))
        self.assertFalse(tab.folder_chosen())
        from src.main import NEW_TAB_ACTIONS
        self.assertIn('new_agent', NEW_TAB_ACTIONS)

    def picker(self, tab):
        pump_until(lambda: tab.folders.loaded and tab.folders.get_mapped() and self.context.services.idle,
                   timeout=WAIT)
        return tab.folders

    def choose(self, granting, path):
        """`granting` given a fake folder dialog that chooses `path` (no dialog is opened), then asked to choose; what
        `done` was told."""
        told = []
        done = granting.done
        granting.done = lambda folder, chosen: (told.append((folder['path'], chosen)), done(folder, chosen))
        granting.chooser = lambda widget, chosen: chosen(path)
        granting.choose()
        return told

    def listed(self):
        return [(folder['path'], folder['trust']) for folder in self.storage.db.folders.folders()]

    def test_with_no_folder_granted_run_is_off_and_says_why_and_what_the_agent_reaches(self):
        window, _first = self.window()
        tab = self.new_agent(window)
        tab.chat_input.entry.restore_draft('Tidy the notes.')
        tab.draft.changed()
        picker = self.picker(tab)
        # A file tool is on (the New Agent's default): what to do, grant one or switch them off (WP-268).
        words = _('No folder is granted to the agent yet. Grant one with Choose Folder… under the task, or '
                  'switch off Files and Commands under Tools in the side pane.')
        pump_until(lambda: picker.note.get_mapped() and picker.note.get_text() == words, timeout=WAIT)
        self.assertTrue(picker.reach.get_mapped())
        self.assertEqual(picker.reach.get_text(), reach_words())
        self.assertEqual(strings(picker.working_choice), [_('No folder chosen')])
        self.assertFalse(picker.working_choice.get_sensitive())
        self.assertTrue(picker.choose_button.get_visible() and picker.choose_button.get_sensitive())
        self.assertFalse(tab.run_button.get_sensitive())

    def test_nothing_is_offered_before_the_folders_are_read(self):
        gate, real = threading.Event(), self.runtime.engine.list_folders

        def held(params=None):
            gate.wait(WAIT)
            return real(params)
        window, _first = self.window()
        with patch.object(self.context.engine, 'list_folders', held):
            tab = window.new_agent_tab()
            pump_until(lambda: tab.folders.get_mapped() and tab.folders.active, timeout=WAIT)
            picker = tab.folders
            self.assertFalse(picker.loaded)
            for button in (picker.choose_button, picker.add_button):
                self.assertEqual((button.get_sensitive(), button.get_label()), (False, _('Loading…')))
            picker.granting.chooser = lambda widget, chosen: self.fail('The folder dialog was opened')
            picker.granting.choose()
            gate.set()
            pump_until(lambda: picker.loaded and picker.choose_button.get_sensitive()
                       and picker.choose_button.get_label() == _('Choose Folder…')
                       and picker.add_button.get_label() == _('Add Folder…'), timeout=WAIT)
        self.opened(tab)

    def test_a_new_agent_sent_with_nothing_chosen_has_the_tools_of_sub_agents_and_names_no_tools(self):
        self.storage.db.folders.add(self.work, trust='ask')
        window, _first = self.window()
        tab = self.new_agent(window)
        tab.chat_input.entry.restore_draft('Tidy the notes.')
        tab.draft.changed()
        picker = self.picker(tab)
        pump_until(lambda: len(strings(picker.working_choice)) == 2, timeout=WAIT)
        picker.working_choice.set_selected(1)
        pump_until(lambda: tab.run_button.get_sensitive(), timeout=WAIT)
        self.assertTrue(tab.agent_switches.on())
        self.assertIsNone(tab.tool_names())
        self.begin(tab, 'Tidy the notes.', answer('Tidied.'))
        self.settled(tab)
        session = tab.strategy.chat_id

        def request():
            return (self.runtime.engine.get_session({'contextId': session})['settings'] or {}).get('request') or {}
        self.assertNotIn('tools', request())
        tools = tab._newest().root.fields['request']['tools']
        self.assertEqual(tools[-6:], [*presets.AGENT_TOOLS, presets.CREATE_SKILL])
        self.assertIn('read', tools)
        # Thinking chosen: the session's settings still name no tools, and the group still shows on.
        tab.picker.input.load_choices(None, None, True)
        tab._write_request()
        pump_until(lambda: request().get('thinking') is True, timeout=WAIT)
        self.assertNotIn('tools', request())
        self.assertTrue(tab.agent_switches.on())
        self.begin(tab, 'Again.', answer('Again.'))
        pump_until(lambda: len(self.runtime.engine.list_tasks({'contextId': session})['tasks']) == 2
                   and len(tab.timeline.session.runs) == 2, timeout=WAIT)
        self.settled(tab)
        self.assertEqual(tab._newest().root.fields['request']['tools'][-6:],
                         [*presets.AGENT_TOOLS, presets.CREATE_SKILL])

    def test_granted_folders_are_chosen_with_their_trust_and_sent_with_the_run(self):
        other = os.path.join(self.root, 'other')
        os.makedirs(other)
        self.storage.db.folders.add(self.work, trust='ask')
        self.storage.db.folders.add(other, trust='read_only')
        window, _first = self.window()
        tab = self.new_agent(window)
        tab.chat_input.entry.restore_draft('Tidy the notes.')
        tab.draft.changed()
        picker = self.picker(tab)
        choose = _('A file tool is on, so the run needs a working folder. Choose one under the task, or switch '
                   'off Files and Commands under Tools in the side pane.')
        pump_until(lambda: strings(picker.working_choice) == [_('No folder chosen'), f'{other} (Read Only)',
                                                              f'{self.work} (Ask Before Writing)']
                   and picker.note.get_mapped() and picker.note.get_text() == choose, timeout=WAIT)
        self.assertFalse(picker.reach.get_visible())
        self.assertFalse(tab.run_button.get_sensitive())
        picker.working_choice.set_selected(2)
        pump_until(lambda: tab.run_button.get_sensitive() and not picker.note.get_visible(), timeout=WAIT)
        # No further folder is chosen; Add Folder… offers the granted ones but the working folder, with their level.
        self.assertEqual((picker.removers, list(picker.offers)), ({}, [other]))
        self.assertEqual(picker.further_list.get_row_at_index(0), None)
        self.assertEqual(picker.offers[other].get_child().get_label(), f'{other} (Read Only)')
        picker.offers[other].emit('clicked')
        pump_until(lambda: tab.read_draft()['settings'].get('allowedFolders') == [other], timeout=WAIT)
        # Chosen, it is listed with its level and a button that removes it, and no longer offered.
        row = picker.further_list.get_row_at_index(0)
        self.assertEqual((row.get_title(), row.get_subtitle()), (other, _('Read Only')))
        self.assertEqual((list(picker.removers), list(picker.offers)), ([other], []))
        self.assertTrue(picker.removers[other].is_ancestor(row))
        self.assertEqual(tab.read_draft()['settings']['folder'], self.work)
        # While the run works the folders are read-only.
        entered = threading.Event()
        self.chat.side_effect = silent(entered)
        self.click(tab.run_button)
        self.assertTrue(entered.wait(WAIT))
        self.status(tab, 'running')
        pump_until(lambda: picker.read_only and not picker.working_choice.get_sensitive()
                   and not picker.removers[other].get_visible()
                   and not (picker.choose_button.get_visible() or picker.add_button.get_visible()), timeout=WAIT)
        task = self.runtime.engine.get_task({'id': self.newest(tab)})
        record = self.storage.db.runs.get_run(task['id'])['request']
        self.assertEqual(('preset' in record, record['folder'], record['allowedFolders']), (False, self.work, [other]))
        self.assertTrue({'read', 'edit'} <= set(record['tools']))
        # The session's settings and the draft keep the folders and no preset (WP-270).
        session = self.runtime.engine.get_session({'contextId': task['contextId']})
        given = presets.requested(session['settings'])
        self.assertEqual((given.get('folder'), given.get('allowedFolders')), (self.work, [other]))
        self.assertNotIn('preset', session['settings']['request'])
        self.assertNotIn('preset', tab.read_draft()['settings'])
        self.click(tab.stop_button)
        self.reach(tab, rec.CANCELED)
        # Between runs they are chosen again, and the next run is sent the new choice.
        self.settled(tab)
        pump_until(lambda: not picker.read_only and picker.working_choice.get_sensitive()
                   and picker.choose_button.get_sensitive(), timeout=WAIT)
        self.assertEqual(picker.working, self.work)
        picker.working_choice.set_selected(1)
        pump_until(lambda: picker.working == other and tab._folder == other and tab.folder_chosen(), timeout=WAIT)
        first = task['id']
        self.begin(tab, 'Read the notes.', answer('Read.'))
        pump_until(lambda: self.newest(tab) != first, timeout=WAIT)
        task = self.reach(tab, *rec.TERMINAL)
        self.assertEqual(task['status']['state'], rec.COMPLETED, task['status'])
        record = self.storage.db.runs.get_run(task['id'])['request']
        self.assertEqual(record['folder'], other)

    def test_in_the_flatpak_the_workspace_is_offered_granted_as_chosen_its_files_listed_and_exported(self):
        """WP-185: in the Flatpak (`flatpak.FLATPAK_INFO` faked) the drop-down offers Workspace, granted at Ask Before
        Writing as it is chosen and made; its files are listed with what commands there have, and exported into a
        folder a faked dialog chose, a file there already replaced only after the question. Natively it is not there
        (the other tests' lists)."""
        info = os.path.join(self.root, 'flatpak-info')
        with open(info, 'w', encoding='utf-8') as file:
            file.write('[Application]\nname=io.github.jackrabbithanna.Tureen\n')
        faked = patch.object(flatpak, 'FLATPAK_INFO', info)
        faked.start()
        self.addCleanup(faked.stop)
        space = paths.workspace_of(self.storage.db.folders.data)
        target = os.path.join(self.root, 'chosen')
        os.makedirs(target)
        window, _first = self.window()
        tab = self.new_agent(window)
        picker = self.picker(tab)
        pump_until(lambda: strings(picker.working_choice) == [_('No folder chosen'), _('Workspace')], timeout=WAIT)
        self.assertFalse(picker.workspace_box.get_visible())
        picker.working_choice.set_selected(1)
        pump_until(lambda: picker.working == space and tab.folder_chosen()
                   and strings(picker.working_choice)[1] == _('Workspace ({trust})').format(
                       trust=_('Ask Before Writing')), timeout=WAIT)
        self.assertEqual(self.listed(), [(space, 'ask')])
        self.assertTrue(os.path.isdir(space))
        self.assertTrue(picker.workspace_box.get_visible())
        self.assertEqual(picker.tools_note.get_text(), workspace_words())
        with open(os.path.join(space, 'made.txt'), 'w', encoding='utf-8') as file:
            file.write('made')
        picker.read_files()
        pump_until(lambda: [row.get_title() for row in list(picker.files_list)
                            if isinstance(row, Adw.ActionRow)] == ['made.txt'], timeout=WAIT)
        asked = []
        picker.exporter = lambda widget, chosen: (asked.append(widget), chosen(target))
        picker.export()
        words = _('Files exported to {folder}: {count}.').format(folder=target, count=1)
        pump_until(lambda: picker.files_note.get_text() == words and picker.export_button.get_sensitive(),
                   timeout=WAIT)
        self.assertEqual(asked, [picker])
        with open(os.path.join(target, 'made.txt'), 'w', encoding='utf-8') as file:
            file.write('mine')
        picker.export()
        pump_until(lambda: picker.export_question is not None, timeout=WAIT)
        self.assertFalse(picker.export_button.get_sensitive())
        picker.export_question.emit('response', 'replace')
        pump_until(lambda: picker.files_note.get_text() == words and picker.export_button.get_sensitive(),
                   timeout=WAIT)
        with open(os.path.join(target, 'made.txt'), encoding='utf-8') as file:
            self.assertEqual(file.read(), 'made')

    def test_a_working_folder_no_longer_granted_says_how_to_go_on(self):
        made = self.runtime.engine.add_folder({'path': self.work})
        window, _first = self.window()
        tab = self.new_agent(window)
        tab.chat_input.entry.restore_draft('Tidy the notes.')
        tab.draft.changed()
        picker = self.picker(tab)
        pump_until(lambda: len(strings(picker.working_choice)) == 2, timeout=WAIT)
        picker.working_choice.set_selected(1)
        pump_until(lambda: tab.run_button.get_sensitive(), timeout=WAIT)
        self.runtime.engine.remove_folder({'id': made['id']})  # as another client would
        words = _('The working folder {path} is no longer granted. Choose another, or grant it again with Choose '
                  'Folder… or in Preferences, under Folders.').format(path=self.work)
        pump_until(lambda: picker.note.get_text() == words and not tab.run_button.get_sensitive()
                   and strings(picker.working_choice) == [_('No folder chosen'), f'{self.work} (not granted)'],
                   timeout=WAIT)
        self.assertTrue(picker.choose_button.get_sensitive())
        self.choose(picker.granting, self.work)
        picker.granting.question.emit('response', 'grant')
        pump_until(lambda: tab.run_button.get_sensitive() and not picker.note.get_visible(), timeout=WAIT)

    def test_a_folder_chosen_that_is_not_granted_is_granted_after_saying_what_that_allows(self):
        window, _first = self.window()
        tab = self.new_agent(window)
        tab.chat_input.entry.restore_draft('Tidy the notes.')
        tab.draft.changed()
        picker = self.picker(tab)
        self.choose(picker.granting, self.work)
        question = picker.granting.question
        self.assertEqual((question.get_heading(), question.get_body()),
                         (_('Grant This Folder?'), f'{self.work}\n\n{agent_folders.grant_words(False)}'))
        # One grant at a time.
        self.assertFalse(picker.choose_button.get_sensitive() or picker.add_button.get_sensitive())
        question.emit('response', 'cancel')
        pump_until(lambda: picker.granting.question is None and picker.choose_button.get_sensitive()
                   and self.context.services.idle, timeout=WAIT)
        self.assertEqual(self.listed(), [])
        self.assertIsNone(picker.working)
        self.choose(picker.granting, self.work)
        picker.granting.question.emit('response', 'grant')
        pump_until(lambda: picker.working == self.work and tab.run_button.get_sensitive()
                   and strings(picker.working_choice)[picker.working_choice.get_selected()]
                   == f'{self.work} (Ask Before Writing)', timeout=WAIT)
        self.assertEqual(self.listed(), [(self.work, 'ask')])
        # Granted already: used as it is, the folder told, nothing asked.
        told = self.choose(picker.adding, self.work)
        self.assertEqual((told, picker.adding.question), ([(self.work, self.work)], None))
        # A further folder: the home folder, granted only after the second question, in the engine's words.
        self.choose(picker.adding, self.home)
        picker.adding.question.emit('response', 'grant')
        pump_until(lambda: picker.adding.question is not None
                   and picker.adding.question.get_heading() == _('Grant Your Whole Home Folder?'), timeout=WAIT)
        self.assertIn('holds your whole home folder', picker.adding.question.get_body())
        picker.adding.question.emit('response', 'grant')
        pump_until(lambda: picker.further == [self.home] and self.home in picker.removers, timeout=WAIT)
        self.assertEqual(self.listed(), [(self.home, 'ask'), (self.work, 'ask')])
        # A folder the engine refuses is said in its words, and nothing changes.
        self.choose(picker.granting, '/')
        picker.granting.question.emit('response', 'grant')
        refused = 'The whole file system cannot be granted; choose a folder inside it.'
        pump_until(lambda: picker.notice.get_mapped() and picker.notice.get_text() == refused, timeout=WAIT)
        self.assertEqual((picker.working, len(self.listed())), (self.work, 2))

    def test_a_folder_inside_a_grant_or_through_a_link_is_used_under_its_grant_with_no_question(self):
        self.runtime.engine.add_folder({'path': self.work})
        inside = os.path.join(self.work, 'notes', 'inside')
        os.makedirs(inside)
        link = os.path.join(self.root, 'link')
        os.symlink(self.work, link)
        window, _first = self.window()
        tab = self.new_agent(window)
        tab.chat_input.entry.restore_draft('Tidy the notes.')
        tab.draft.changed()
        picker = self.picker(tab)
        with patch.object(self.context.engine, 'add_folder', side_effect=AssertionError('folders/add was called')):
            told = self.choose(picker.granting, inside)
            self.assertEqual((told, picker.granting.question), ([(self.work, inside)], None))
            pump_until(lambda: picker.working == inside and tab.run_button.get_sensitive()
                       and strings(picker.working_choice)[picker.working_choice.get_selected()]
                       == f'{inside} (in {self.work}, Ask Before Writing)', timeout=WAIT)
            told = self.choose(picker.adding, link)
            self.assertEqual((told, picker.adding.question), ([(self.work, self.work)], None))
            pump_until(lambda: picker.further == [self.work] and self.work in picker.removers, timeout=WAIT)
        self.assertEqual(self.listed(), [(self.work, 'ask')])
        self.chat.side_effect = script(answer('Tidied.'))
        self.click(tab.run_button)
        task = self.reach(tab, *rec.TERMINAL)
        self.assertEqual(task['status']['state'], rec.COMPLETED, task['status'])
        record = self.storage.db.runs.get_run(task['id'])['request']
        self.assertEqual((record['folder'], record['allowedFolders']), (inside, [self.work]))

    def test_a_working_folder_that_holds_tureen_s_own_has_a_line_that_commands_do_not_run_there(self):
        share = os.path.join(self.home, '.local', 'share')
        os.makedirs(os.path.join(share, 'tureen'))
        window, _first = self.window()
        tab = self.new_agent(window)
        picker = self.picker(tab)
        self.choose(picker.granting, share)
        picker.granting.question.emit('response', 'grant')
        words = agent_folders.holds_own_words(share)
        pump_until(lambda: picker.working == share and picker.warning.get_mapped()
                   and picker.warning.get_text() == words, timeout=WAIT)

    def test_a_grant_made_elsewhere_is_seen_without_the_picker_being_shown_again(self):
        window, _first = self.window()
        tab = self.new_agent(window)
        picker = self.picker(tab)
        self.assertEqual(strings(picker.working_choice), [_('No folder chosen')])
        maps = []
        picker.connect('map', lambda *_args: maps.append(True))
        # Another client's grant: the engine's call, not this window's.
        self.runtime.engine.add_folder({'path': self.work})
        pump_until(lambda: strings(picker.working_choice) == [_('No folder chosen'),
                                                              f'{self.work} (Ask Before Writing)'], timeout=WAIT)
        self.assertEqual(maps, [])
        # And one made on Preferences' Folders page.
        other = os.path.join(self.root, 'other')
        os.makedirs(other)
        window.lookup_action('preferences').activate(None)
        pump_until(lambda: window.preferences is not None and window.preferences.get_mapped(), timeout=WAIT)
        page = next(row for row in window.preferences.column_rows if isinstance(row, AgentFolders))
        pump_until(lambda: page.loaded, timeout=WAIT)
        self.choose(page.granting, other)
        page.granting.question.emit('response', 'grant')
        pump_until(lambda: strings(picker.working_choice) == [_('No folder chosen'), f'{other} (Ask Before Writing)',
                                                              f'{self.work} (Ask Before Writing)'], timeout=WAIT)
        window.preferences.force_close()
        pump_until(lambda: window.preferences is None, timeout=WAIT)

    def test_a_path_with_a_direction_mark_is_shown_with_the_mark(self):
        marked = os.path.join(self.root, 'a\u202ecba')
        os.makedirs(marked)
        self.storage.db.folders.add(marked, trust='trusted')
        window, _first = self.window()
        tab = self.new_agent(window)
        picker = self.picker(tab)
        shown = os.path.join(self.root, 'a⟨U+202E⟩cba')
        pump_until(lambda: strings(picker.working_choice) == [_('No folder chosen'),
                                                              f'{shown} (Write Without Asking)'], timeout=WAIT)
        picker.working_choice.set_selected(1)
        pump_until(lambda: tab.read_draft()['settings']['folder'] == marked, timeout=WAIT)

    def settings_shown(self, window, folder_id):
        """Preferences, once it shows the page of the folder with this id; its list of folders."""
        def shown():
            dialog = window.preferences
            if dialog is None or not dialog.get_mapped() or dialog.get_visible_page_name() != 'folders':
                return False
            editor = next(row for row in dialog.column_rows if isinstance(row, AgentFolders)).editor
            return editor is not None and editor.folder['id'] == folder_id and editor.page.get_mapped()
        pump_until(shown, timeout=WAIT)
        return next(row for row in window.preferences.column_rows if isinstance(row, AgentFolders))

    def test_a_folder_s_level_and_settings_stand_by_the_working_and_each_further_folder_that_is_granted(self):
        other, gone = (os.path.join(self.root, name) for name in ('other', 'gone'))
        inside = os.path.join(self.work, 'inside')
        for folder in (other, gone, inside):
            os.makedirs(folder)
        self.storage.db.folders.add(self.work, trust='ask')
        self.storage.db.folders.add(other, trust='read_only')
        window, _first = self.window()
        tab = self.new_agent(window)
        picker = self.picker(tab)
        ids = {folder['path']: folder['id'] for folder in picker.granted}
        self.assertEqual((picker.working, picker.working_line.get_visible()), (None, False))
        picker.working_choice.set_selected(picker._choices.index(self.work))
        pump_until(picker.working_settings.get_mapped, timeout=WAIT)

        def named(button):
            self.assertTrue(Gtk.test_accessible_has_property(button, Gtk.AccessibleProperty.LABEL))
            return button.get_label(), button.get_tooltip_text(), button.get_action_target_value().get_string()
        self.assertEqual(picker.working_level.get_text(), _('Ask Before Writing'))
        self.assertEqual(named(picker.working_settings), (_('Folder Settings…'), f'Folder Settings: {self.work}',
                                                          ids[self.work]))
        # A further folder has the same; one inside a grant that grant's; one not granted nothing.
        picker.set_values(self.work, [other, inside, gone])
        self.assertEqual([picker.further_list.get_row_at_index(at).get_subtitle() for at in range(3)],
                         [_('Read Only'), f'In {self.work}: Ask Before Writing', _('Not granted')])
        self.assertEqual({path: named(button)[1:] for path, button in picker.settings.items()},
                         {other: (f'Folder Settings: {other}', ids[other]),
                          inside: (f'Folder Settings: {self.work}', ids[self.work])})
        picker.set_values(inside, [])
        self.assertEqual(picker.working_level.get_text(), f'In {self.work}: Ask Before Writing')
        for working in (gone, None):
            picker.set_values(working, [])
            self.assertFalse(picker.working_line.get_visible())

    def test_folder_settings_opens_the_folder_s_page_in_preferences_and_the_tab_follows_its_level(self):
        other = os.path.join(self.root, 'other')
        os.makedirs(other)
        self.storage.db.folders.add(self.work, trust='trusted')
        self.storage.db.folders.add(other, trust='ask')
        window, _first = self.window()
        tab = self.new_agent(window)
        picker = self.picker(tab)
        ids = {folder['path']: folder['id'] for folder in picker.granted}
        picker.working_choice.set_selected(picker._choices.index(self.work))
        picker.add_further(other)
        pump_until(lambda: other in picker.settings and picker.settings[other].get_mapped(), timeout=WAIT)
        self.click(picker.working_settings)
        page = self.settings_shown(window, ids[self.work])
        # The level changed on that page is the tab's, which was neither closed nor chosen from again.
        page.editor.trust.set_selected(agent_folders.TRUST.index('read_only'))
        pump_until(lambda: picker.working_level.get_text() == _('Read Only'), timeout=WAIT)
        self.assertEqual(picker.working, self.work)
        # Asked for another folder with Preferences open, the same dialog shows that one's.
        dialog = window.preferences
        window.show_folder(ids[other])
        self.assertIs(self.settings_shown(window, ids[other]), page)
        self.assertIs(window.preferences, dialog)
        dialog.force_close()
        pump_until(lambda: window.preferences is None, timeout=WAIT)
        # A run at work keeps the folders as they are; their settings open all the same.
        entered = threading.Event()
        self.chat.side_effect = silent(entered)
        tab.chat_input.entry.restore_draft('Tidy the notes.')
        tab.draft.changed()
        self.click(tab.run_button)
        self.assertTrue(entered.wait(WAIT))
        pump_until(lambda: picker.read_only and not picker.removers[other].get_visible(), timeout=WAIT)
        # The rows are made anew at each reading of the folders, and a run that begins brings one: a button taken before
        # it is no longer on the page (CI, 2026-12-28). The one that is there is waited for and pressed in the same look,
        # for another reading between the wait and the press took the button away again (CI, 2026-12-31).
        self.unfold(tab)

        done = []  # pressed once: `pump_until` asks again while the loop has work

        def pressed():
            if done:
                return True
            button = picker.settings.get(other)
            if button is None or not (button.get_mapped() and button.get_sensitive()):
                return False
            button.emit('clicked')
            done.append(True)
            return True
        pump_until(pressed, timeout=WAIT)
        page = self.settings_shown(window, ids[other])
        self.runtime.engine.update_folder({'id': ids[other], 'trust': 'read_only'})
        pump_until(lambda: picker.further_list.get_row_at_index(0).get_subtitle() == _('Read Only'), timeout=WAIT)
        self.assertTrue(picker.read_only)
        window.preferences.force_close()
        pump_until(lambda: window.preferences is None, timeout=WAIT)
        self.click(tab.stop_button)
        self.reach(tab, rec.CANCELED)

    def test_the_settings_of_a_folder_no_longer_granted_show_the_list_of_folders_alone(self):
        self.storage.db.folders.add(self.work, trust='ask')
        window, _first = self.window()
        tab = self.new_agent(window)
        picker = self.picker(tab)
        folder, = picker.granted
        self.runtime.engine.remove_folder({'id': folder['id']})
        window.show_folder(folder['id'])
        page = next(row for row in window.preferences.column_rows if isinstance(row, AgentFolders))
        pump_until(lambda: page.loaded and page.wanted is None and page.row.get_mapped(), timeout=WAIT)
        self.assertEqual((window.preferences.get_visible_page_name(), page.folders, page.editor), ('folders', [], None))
        window.preferences.force_close()
        pump_until(lambda: window.preferences is None, timeout=WAIT)



@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class SubagentPanelTests(AgentCase):
    """The tools of sub-agents in the session's tool panel (WP-262): one group, on for a new New Agent and off for a
    new Conductor, a session made before keeping what it had; the saved prompt recipes its sub-agents may run; and
    the head of a run with sub-agents."""

    def ready(self, tab):
        pump_until(lambda: not tab.tools_unread() and tab.switches.switches, timeout=WAIT)
        return tab

    def request(self, tab):
        """What the session's settings keep for its next run."""
        session = self.runtime.engine.get_session({'contextId': tab.strategy.chat_id})
        return (session['settings'] or {}).get('request') or {}

    def test_the_group_is_on_for_a_new_agent_off_for_a_conductor_and_lists_the_five_by_their_titles(self):
        from src.widgets.tool_switches import agent_titles
        window, _first = self.window()
        conductor = self.ready(self.old_conductor(window))
        self.assertFalse(conductor.agent_switches.on())
        self.assertEqual(conductor.tool_names(), conductor._offered())  # Conductor's default, sent as its names
        self.assertFalse(set(presets.AGENT_TOOLS) & set(conductor._offered()))
        titles = conductor.agent_switches.titles
        self.assertEqual(titles, [agent_titles()[name] for name in presets.AGENT_TOOLS])
        self.assertIn(' · '.join(titles), conductor.agent_switches.switch.get_subtitle())
        # The titles the tools have, which no list gives the window.
        self.assertEqual(titles, [self.runtime.context.tools.get(name).title for name in presets.AGENT_TOOLS])
        agent = self.ready(self.opened(window.new_agent_tab()))
        self.assertTrue(agent.agent_switches.on())
        # Nothing chosen: the draft names no tools, and the one default has the five (`presets.default_tools`),
        # which a run is given and sent no names for (WP-270).
        self.assertIsNone(agent._tools)
        self.assertIsNone(agent.tool_names())
        self.assertTrue(set(presets.AGENT_TOOLS) <= set(agent._offered()))
        # Off is a choice, named in full with the others; on again is the default again, nothing named.
        agent.agent_switches.switch.set_active(False)
        # The plan kept on (WP-265), the question (WP-290), and the plans of a project (WP-466).
        self.assertEqual(agent.tool_names(), [*agent.switches.on(), presets.PLAN, presets.ASK, presets.PROJECT_PLANS])
        self.assertFalse(set(presets.AGENT_TOOLS) & set(agent.tool_names()))
        self.assertEqual(agent.read_draft()['settings']['tools'], [*agent.switches.on(), presets.PLAN, presets.ASK, presets.PROJECT_PLANS])
        agent.agent_switches.switch.set_active(True)
        self.assertIsNone(agent._tools)
        self.assertIsNone(agent.read_draft()['settings']['tools'])
        # On in a Conductor's session is a choice: the five after the others and the plan, on in its default.
        conductor.agent_switches.switch.set_active(True)
        self.assertEqual(conductor.tool_names(), [*conductor.switches.on(), presets.PLAN, *presets.AGENT_TOOLS])

    def test_the_plan_is_on_for_both_presets_switched_off_is_written_and_on_again_is_the_default(self):
        window, _first = self.window()
        agent = self.ready(self.opened(window.new_agent_tab()))
        self.assertTrue(agent.plan_page.on())
        self.assertEqual(agent.plan_page.switch.get_title(), _('Plan tool'))
        self.assertEqual(agent.plan_page.switch.get_subtitle(),
                         _('The agent can keep a list of steps and marks them as it works.'))
        # On the Plan panel, Plan first under it, over the question's (WP-426).
        self.assertTrue(agent.plan_page.switch.is_ancestor(agent.plan_panel))
        self.assertEqual([agent.plan_page.list.get_row_at_index(at) for at in (0, 1)],
                         [agent.plan_page.switch, agent.guards.plan_first.row])
        self.assertIs(agent.plan_page.list.get_next_sibling(), agent.ask_list)
        tab = self.ready(self.old_conductor(window))
        self.assertTrue(tab.plan_page.on())
        self.assertEqual(tab.tool_names(), tab._offered())  # Conductor's default, sent as its names (WP-270)
        self.assertIn(presets.PLAN, tab._offered())
        self.assertNotIn(presets.PLAN, tab.switches.switches)  # no switch of the list's own
        # Off is a choice, written: the others named without it, and a run is not offered it.
        tab.plan_page.switch.set_active(False)
        self.assertEqual(tab.tool_names(), tab.switches.on())
        self.assertEqual(tab.read_draft()['settings']['tools'], tab.switches.on())
        session = tab.strategy.chat_id
        first = self.newest(tab)
        self.begin(tab, 'Look around.', answer('Looked.'))
        pump_until(lambda: self.newest(tab) != first, timeout=WAIT)
        self.settled(tab)
        self.assertNotIn(presets.PLAN, self.offered())
        self.assertNotIn(presets.PLAN, tab._newest().root.fields['request']['tools'])
        pump_until(lambda: self.request(tab).get('tools') == tab.switches.on(), timeout=WAIT)
        # Kept off for the session that stored its tools without it.
        self.close_agent(tab)
        tab = self.ready(self.reopen(window, session))
        pump_until(lambda: not tab._tools_reading and tab._tools is not None, timeout=WAIT)
        self.assertFalse(tab.plan_page.on())
        # On again is Conductor's default again, which its tools named keep: no preset is written (WP-270), so the
        # session is read as the one kind's from then on, and the one default is not Conductor's.
        self.assertEqual(tab._kind, presets.AGENT)
        tab.plan_page.switch.set_active(True)
        self.assertEqual(tab.tool_names(), [*tab.switches.on(), presets.PLAN])
        pump_until(lambda: self.request(tab).get('tools') == [*tab.switches.on(), presets.PLAN], timeout=WAIT)
        self.assertNotIn('preset', self.request(tab))
        self.begin(tab, 'Again.', answer('Again.'))
        self.settled(tab)
        self.assertIn(presets.PLAN, self.offered())

    def test_switched_on_the_five_are_the_session_s_tools_and_switched_off_again_none_of_them_is_named(self):
        window, _first = self.window()
        tab = self.ready(self.old_conductor(window))
        session = tab.strategy.chat_id
        self.assertNotIn('tools', self.request(tab))  # Conductor's default: no sub-agents
        pump_until(lambda: not tab._tools_reading, timeout=WAIT)
        self.assertFalse(tab.agent_switches.on())
        self.assertEqual(tab.tool_names(), tab._offered())  # Conductor's default, sent as its names (WP-270)
        tab.agent_switches.switch.set_active(True)
        pump_until(lambda: set(presets.AGENT_TOOLS) <= set(self.request(tab).get('tools') or ()), timeout=WAIT)
        self.assertEqual(self.request(tab)['tools'][-5:], list(presets.AGENT_TOOLS))
        self.close_agent(tab)
        tab = self.ready(self.reopen(window, session))
        pump_until(lambda: tab.agent_switches.on(), timeout=WAIT)
        self.begin(tab, 'Again.', answer('Again.'))
        self.settled(tab)
        self.assertTrue(set(presets.AGENT_TOOLS) <= set(tab._newest().root.fields['request']['tools']))
        # Off again, with nothing else chosen: Conductor's default again, named, since the session is the one kind's
        # now and its default has the five (WP-270; a new session's part is empty again: WP-262's B.2,
        # `test_the_group_is_on_for_a_new_agent_off_for_a_conductor_and_lists_the_five_by_their_titles`).
        tab.agent_switches.switch.set_active(False)
        pump_until(lambda: self.request(tab).get('tools') == [*tab.switches.on(), presets.PLAN], timeout=WAIT)
        self.assertNotIn('agentRecipes', self.request(tab))
        self.assertEqual(tab.tool_names(), [*tab.switches.on(), presets.PLAN])
        self.begin(tab, 'Once more.', answer('Once more.'))
        pump_until(lambda: len(self.runtime.engine.list_tasks({'contextId': session})['tasks']) == 3
                   and len(tab.timeline.session.runs) == 3, timeout=WAIT)
        self.settled(tab)
        self.assertFalse(set(presets.AGENT_TOOLS) & set(tab._newest().root.fields['request']['tools']))

    def test_a_write_asked_while_the_tools_are_read_is_held_and_then_keeps_the_conductor_s_default(self):
        """WP-270: a session's request written before its tools are read would drop the tools it stores or the
        Conductor's mark; the write is held (`_write_request`) and made once they are read, with them."""
        window, _first = self.window()
        tab = self.conductor(window)
        self.begin(tab, 'Look around.', answer('Looked.'))
        self.reach(tab, rec.COMPLETED)
        self.settled(tab)
        session = tab.strategy.chat_id
        marked = {'kind': 'agent', 'preset': presets.CONDUCTOR}
        self.runtime.engine.update_session({'contextId': session, 'settingsChange': {'request': marked}})
        self.close_agent(tab)
        # The tab's read of the session's settings (`_read_saved`, on a worker), held until the gate opens; every
        # other read of the session as it was.
        gate, entered, real = threading.Event(), threading.Event(), self.context.engine.get_session
        self.addCleanup(gate.set)

        def held(params=None):
            if sys._getframe(1).f_code.co_qualname.endswith('_read_saved.<locals>.work') and not gate.is_set():
                entered.set()
                gate.wait(WAIT)
            return real(params)
        with patch.object(self.context.engine, 'get_session', held):
            window.open_session(session)
            pump_until(lambda: any(getattr(t.strategy, 'chat_id', None) == session and not t.closing
                                   for t in window.tabs()), timeout=WAIT)
            tab = next(t for t in window.tabs() if getattr(t.strategy, 'chat_id', None) == session and not t.closing)
            pump_until(lambda: entered.is_set() and tab._tools_reading, timeout=WAIT)
            self.assertTrue(tab.tools_unread())
            thinking = tab.picker.input.thinking_dropdown
            pump_until(lambda: tab.thinking_row.get_visible(), timeout=WAIT)
            self.assertEqual(thinking.get_selected_item().get_string(), _('Model default'))
            thinking.set_selected(strings(thinking).index(_('On')))
            # Held: no write started, the mark kept.
            self.assertEqual((tab._write_unread, tab._writing), (True, False))
            self.assertEqual(self.request(tab), marked)
            gate.set()
            self.ready(self.opened(tab))
        # Written once the tools are read: thinking on and Conductor's default, as its names, which keep its meaning.
        self.assertEqual(tab._kind, presets.CONDUCTOR)
        default = tab._offered()
        self.assertIn(presets.PLAN, default)
        self.assertFalse(set(presets.FILE_TOOLS + presets.AGENT_TOOLS) & set(default))
        written = {'kind': 'agent', 'tools': default, 'thinking': True}
        pump_until(lambda: self.request(tab) == written, timeout=WAIT)
        # And no later write drops them.
        pump_until(lambda: not tab._writing and not tab._write_unread and self.context.services.idle, timeout=WAIT)
        self.assertEqual(self.request(tab), written)

    def test_a_session_that_names_some_of_the_five_shows_the_group_off_and_keeps_them_as_stored(self):
        window, _first = self.window()
        tab = self.ready(self.conductor(window))
        self.begin(tab, 'Look around.', answer('Looked.'))
        self.settled(tab)
        session = tab.strategy.chat_id
        stored = [*tab.switches.on(), 'spawn_agent', 'wait_agent']
        self.runtime.engine.update_session({'contextId': session, 'settingsChange': {
            'request': {'kind': 'agent', 'tools': stored}}})
        self.close_agent(tab)
        tab = self.ready(self.reopen(window, session))
        pump_until(lambda: not tab._tools_reading and tab._tools == stored, timeout=WAIT)
        self.assertFalse(tab.agent_switches.on())
        self.assertEqual(tab.tool_names(), stored)  # as stored, sent so
        # A tool switched: the others as switched, the two kept after them.
        name = next(name for name in tab.switches.on())
        tab.switches.switches[name].set_active(False)
        pump_until(lambda: self.request(tab).get('tools') == [*(n for n in stored[:-2] if n != name),
                                                                'spawn_agent', 'wait_agent'], timeout=WAIT)
        # The group switched on names all five; off, none.
        tab.agent_switches.switch.set_active(True)
        pump_until(lambda: (self.request(tab).get('tools') or [])[-5:] == list(presets.AGENT_TOOLS), timeout=WAIT)
        tab.agent_switches.switch.set_active(False)
        pump_until(lambda: not set(presets.AGENT_TOOLS) & set(self.request(tab).get('tools') or ()), timeout=WAIT)

    def test_the_recipes_list_shows_while_the_group_is_on_says_why_one_cannot_run_and_writes_agent_recipes(self):
        engine = self.runtime.engine
        plain = engine.put_recipe({'document': {'format': 1, 'name': 'Summarise', 'description': 'Sums it up.',
                                                'prompt': 'Sum it up.'}})['recipe']
        folder = engine.put_recipe({'document': {'format': 1, 'name': 'Tidy', 'prompt': 'Tidy up.',
                                                 'preset': presets.AGENT}})['recipe']
        needs = engine.put_recipe({'document': {'format': 1, 'name': 'Write', 'prompt': 'Write it.',
                                                'tools': ['generate_text']}})['recipe']
        window, _first = self.window()
        tab = self.ready(self.old_conductor(window))  # a session whose sub-agents were never on
        switches = tab.agent_switches
        self.assertEqual(switches.recipe_switches, {})  # not read while the group is off
        switches.switch.set_active(True)
        pump_until(lambda: set(switches.recipe_switches) == {plain['id'], folder['id'], needs['id']}, timeout=WAIT)
        # No model bound to the role orchestrator, which a recipe's sub-agent runs on: none can run, and says so.
        self.assertFalse(switches.recipe_switches[plain['id']].get_sensitive())
        self.assertEqual(switches.recipe_switches[plain['id']].get_subtitle(),
                         _('No model is bound to its role orchestrator.'))
        engine.set_role({'name': 'orchestrator', 'hostId': self.storage.get_all_hosts()[0]['id'], 'model': 'test'})
        tab._recipes_changed()  # read again, as a change of the saved recipes or an opening of the tools reads it
        pump_until(lambda: switches.recipe_switches[plain['id']].get_sensitive(), timeout=WAIT)
        rows = switches.recipe_switches
        self.assertTrue(rows[plain['id']].get_sensitive() and rows[plain['id']].get_visible())
        self.assertEqual(rows[plain['id']].get_subtitle(), 'Sums it up.')
        self.assertFalse(rows[folder['id']].get_sensitive())
        self.assertEqual(rows[folder['id']].get_subtitle(), _('It works in a folder, and runs only where a working '
                                                              'folder is chosen.'))
        self.assertTrue(rows[needs['id']].get_sensitive())
        # A tool it needs switched off: it cannot run under the session, and says why.
        tab.switches.switches['generate_text'].set_active(False)
        pump_until(lambda: not switches.recipe_switches[needs['id']].get_sensitive(), timeout=WAIT)
        self.assertEqual(switches.recipe_switches[needs['id']].get_subtitle(),
                         _('It needs the tool {0}, which is not on.').format('generate_text'))
        switches.recipe_switches[plain['id']].set_active(True)
        self.assertEqual(tab.agent_recipes(), [plain['id']])
        self.begin(tab, 'Sum things up.', answer('Summed.'))
        self.settled(tab)
        self.assertEqual(self.request(tab).get('agentRecipes'), [plain['id']])
        self.assertEqual(tab._newest().root.fields['request'].get('agentRecipes'), [plain['id']])
        # Off, the recipes are hidden and the session's runs offer none.
        switches.switch.set_active(False)
        self.assertFalse(switches.recipe_switches[plain['id']].get_visible())
        pump_until(lambda: 'agentRecipes' not in self.request(tab), timeout=WAIT)

    def test_a_recipe_chosen_then_deleted_is_left_out_of_the_list_and_of_the_run(self):
        engine = self.runtime.engine
        kept = engine.put_recipe({'document': {'format': 1, 'name': 'Keep', 'prompt': 'Keep it.'}})['recipe']
        gone = engine.put_recipe({'document': {'format': 1, 'name': 'Gone', 'prompt': 'Go.'}})['recipe']
        engine.set_role({'name': 'orchestrator', 'hostId': self.storage.get_all_hosts()[0]['id'], 'model': 'test'})
        window, _first = self.window()
        tab = self.ready(self.conductor(window))
        switches = tab.agent_switches
        switches.switch.set_active(True)
        pump_until(lambda: set(switches.recipe_switches) == {kept['id'], gone['id']}, timeout=WAIT)
        switches.recipe_switches[kept['id']].set_active(True)
        switches.recipe_switches[gone['id']].set_active(True)
        # Deleted: the list is read again as the saved recipes change (`recipes`), and the send names only those
        # still saved, even before the list is drawn again.
        engine.delete_recipe({'id': gone['id']})
        self.begin(tab, 'Do things.', answer('Done.'))
        self.settled(tab)
        self.assertEqual(tab._newest().root.fields['request'].get('agentRecipes'), [kept['id']])
        pump_until(lambda: set(switches.recipe_switches) == {kept['id']}, timeout=WAIT)
        self.assertEqual(tab.agent_recipes(), [kept['id']])

    def test_a_failed_read_of_the_recipes_is_tried_again(self):
        engine = self.runtime.engine
        made = engine.put_recipe({'document': {'format': 1, 'name': 'Sum', 'prompt': 'Sum it.'}})['recipe']
        window, _first = self.window()
        tab = self.ready(self.old_conductor(window))  # a session whose sub-agents were never on: nothing read yet
        failing = [True]
        real = engine.list_recipes

        def once(params=None):
            if failing.pop() if failing else False:
                raise OSError('not now')
            return real(params) if params is not None else real()
        with patch.object(engine, 'list_recipes', once):
            tab.agent_switches.switch.set_active(True)
            pump_until(lambda: not failing and tab._recipes_key is None, timeout=WAIT)
            self.assertEqual(tab.agent_switches.recipe_switches, {})
            tab._recipes_for()  # as the tools are opened again, or anything changes
            pump_until(lambda: set(tab.agent_switches.recipe_switches) == {made['id']}, timeout=WAIT)

    def test_the_head_of_a_run_with_sub_agents_says_how_many_and_how_many_work(self):
        import subagent_log
        from src.engine.reader import RunReader
        window, _first = self.window()
        tab = self.ready(self.conductor(window))
        reader = RunReader('t')
        reader.feed_rows(subagent_log.rows('t', 's'))
        self.addCleanup(lambda: tab.__dict__.pop('_newest', None))
        tab._newest = lambda: reader
        tab._changed()
        self.assertEqual(tab.progress.get_text().split('\n')[-1], '3 sub-agents, 0 working')
        rows = subagent_log.rows('t', 's')
        working = RunReader('t')
        working.feed_rows(rows[:next(index for index, row in enumerate(rows) if row['type'] == ev.SUBAGENT_FINISHED)])
        tab.rows.agents = {}
        tab._newest = lambda: working
        tab._changed()
        self.assertEqual(tab.progress.get_text(), _('Working…') + '\n3 sub-agents, 3 working')
        plain = RunReader('t')
        plain.feed_rows(rows[:3])
        tab.rows.agents = {}
        tab._newest = lambda: plain
        tab._changed()
        self.assertNotIn('sub-agent', tab.progress.get_text())
        del tab._newest  # the tab's own again: it has no run
        tab.rows.agents = {}
        tab._changed()

STORY = 'A dolphin met an antelope.\nThey spoke of {{ rivers }} & the <sea>.'
DECIDED = {'answers': {'topic': {'type': 'choice', 'answer': 'friendship'}, 'fit': {'type': 'noul', 'answer': 0.5}}}


@unittest.skipUnless(Gdk.Display.get_default(), 'GTK tests require a display')
class PutInTests(AgentCase):
    """A call opened as a tab of its own holds what its handles stood for (WP-316)."""

    def setUp(self):
        super().setUp()
        self.drafts, self.toasts, self.gates = [], [], []
        self.runtime.context.tools.register('keep', [Keep()])
        self.context.directory.apply_tools(self.runtime.engine.list_tools())
        self.stack.enter_context(provider_patch('list_decision_models', return_value=[]))
        self.addCleanup(self.close_drafts)

    def close_drafts(self):
        for gate in self.gates:
            gate.set()
        for draft in self.drafts:
            draft.draft.close(discard=True)

    def session(self, *stores, then=()):
        """A window, and an agent's tab whose run stored `stores` (each the arguments of a `kit_store`) in order,
        then went on with the replies `then`; the toasts the window shows are kept in `toasts`."""
        window, _first = self.window()
        tab = self.conductor(window)
        self.stack.enter_context(patch.object(window.toast_overlay, 'add_toast', side_effect=self.toasts.append))
        self.begin(tab, 'Look into it.', *[calls(made('kit_store', **each)) for each in stores], *then,
                   answer('All done.'), tools=('kit_store',))
        self.assertEqual(self.reach(tab, rec.COMPLETED)['status']['state'], rec.COMPLETED)
        self.settled(tab)
        return window, tab

    def act(self, tab, name, **arguments):
        """What the button of a call of `name` does, its row's id `call`."""
        ours = {'host': self.storage.get_all_hosts()[0]['id'], 'model': 'test'}
        return tab._opener(name, arguments, ours, 'call')[1]

    def new_tab(self, window, before):
        pump_until(lambda: len(set(window.tabs()) - before) == 1, timeout=WAIT)
        opened, = set(window.tabs()) - before
        self.drafts.append(opened)
        return opened

    def opens(self, window, tab, name, **arguments):
        """The tab a call opens, once it is there."""
        before = set(window.tabs())
        self.act(tab, name, **arguments)()
        return self.new_tab(window, before)

    def written(self, chat, text):
        pump_until(lambda: chat.chat_input.entry.read_draft() == text, timeout=WAIT)

    def said(self):
        return [toast.get_title() for toast in self.toasts]

    def one(self, *names):
        return _('{0} could not be put in. The tab holds its name as the agent wrote it.').format(*names)

    def artifact_file(self, tab, handle):
        engine = self.runtime.engine
        return engine.artifact_store._path(engine.artifact_store.find(tab.strategy.chat_id, handle)['id'])

    def held_read(self, tab):
        """The reads of artifacts held until the gate given back is set, and an event set as one arrives."""
        gate, reached, read = threading.Event(), threading.Event(), self.runtime.engine.read_artifact
        self.gates.append(gate)

        def waits(params):
            reached.set()
            gate.wait(WAIT)
            return read(params)
        self.stack.enter_context(patch.object(self.runtime.engine, 'read_artifact', side_effect=waits))
        return gate, reached

    def test_a_decision_s_card_opens_with_the_text_in_its_state_and_its_questions(self):
        questions = {
            'kind': {'type': 'choice', 'criteria': 'What is {{text#1}}?',
                     'options': [{'name': 'fable', 'description': 'As {{ text#1 }}'}, {'name': 'news'}]},
            'length': {'type': 'score', 'criteria': 'How long?', 'levels': ['short', '{{text#1}}']}}
        # A result the kit gives as `decide` would, on a card named so.
        class Asked(Decided):
            name = 'kit_asked'
        self.runtime.context.tools.register('asked', [Asked()])
        self.context.directory.apply_tools(self.runtime.engine.list_tools())
        opener = AgentTab._opener

        def as_decide(tab, name, arguments, ours, row_id=None):
            return opener(tab, 'decide' if name == 'kit_asked' else name, arguments, ours, row_id)
        with patch.object(AgentTab, '_opener', as_decide):
            window, _first = self.window()
            tab = self.conductor(window)
            self.begin(tab, 'Judge it.', calls(made('kit_store', kind='text', text='A tale.')),
                       calls(made('kit_asked', state='{{text#1}}', questions=questions)), answer('Judged.'),
                       tools=('kit_store', 'kit_asked'))
            self.reach(tab, rec.COMPLETED)
            self.settled(tab)
            card = self.card(tab, 'kit_asked')
            pump_until(card.open_button.get_visible, timeout=WAIT)
            before = set(window.tabs())
            self.click(card.open_button)
            decision = self.new_tab(window, before)
        self.assertIsInstance(decision, DecisionTab)
        pump_until(lambda: decision.state_text() == 'A tale.', timeout=WAIT)
        self.assertEqual(decision.form.value(), {
            'kind': {'type': 'choice', 'instructions': 'What is A tale.?',
                     'criteria': {'fable': 'As A tale.', 'news': None}},
            'length': {'type': 'score', 'instructions': 'How long?', 'criteria': ['short', 'A tale.']}})
        # The call itself was given the same.
        given, = self.runtime.context.tools.tool_set(['kit_asked']).get('kit_asked').calls
        self.assertEqual(given['state'], 'A tale.')

    def test_each_kind_of_call_opens_with_what_its_handles_stood_for(self):
        window, tab = self.session(dict(kind='text', text=STORY), dict(kind='decision', structured=DECIDED),
                                   dict(kind='passages', structured={'hits': [{'title': 'Sea', 'text': 'Salt.'}]}))
        chat = self.opens(window, tab, 'generate_text',
                          prompt='On {{text#1}}: {{decision#1.answers.topic.answer}}, {{passages#1.hits[0].text}} {{=text#1}}')
        self.assertIsInstance(chat, ChatTab)
        # Word for word, and what is put in is not read again: its own braces stay.
        self.written(chat, f'On {STORY}: friendship, Salt. {{{{text#1}}}}')
        decision = self.opens(window, tab, 'decide', state='{{decision#1}}', questions={
            'q': {'type': 'noul', 'criteria': 'Is it {{decision#1.answers.topic.answer}}?'}})
        pump_until(lambda: decision.state_text() == json.dumps(DECIDED['answers'], separators=(',', ':')), timeout=WAIT)
        self.assertEqual(decision.form.value(), {'q': {'type': 'noul', 'instructions': 'Is it friendship?'}})
        image = self.opens(window, tab, 'generate_image', prompt='Draw {{text#1}}')
        self.assertIsInstance(image, ImageTab)
        pump_until(lambda: image.prompt() == f'Draw {STORY}', timeout=WAIT)
        self.assertEqual(self.said(), [])

    def test_what_cannot_be_put_in_stays_and_is_said_once(self):
        window, tab = self.session(dict(kind='text', text='Gone.'), dict(kind='text', text='Damaged.'),
                                   dict(kind='image', data=GIF, media_type='image/png'),
                                   dict(kind='text', text='Here.'),
                                   dict(kind='decision', structured=DECIDED))
        os.remove(self.artifact_file(tab, 'text#1'))
        damaged = self.artifact_file(tab, 'text#2')
        os.chmod(damaged, 0o600)
        with open(damaged, 'wb') as file:
            file.write(b'DAMAGED.')
        for token, handle in (('{{text#9}}', 'text#9'), ('{{text#1}}', 'text#1'), ('{{text#2}}', 'text#2'),
                              ('{{image#1}}', 'image#1'), ('{{ text#3.nowhere }}', 'text#3'),
                              ('{{decision#1.answers.none}}', 'decision#1')):
            with self.subTest(token=token):
                self.toasts.clear()
                chat = self.opens(window, tab, 'generate_text', prompt=f'{token}, {token} and {{{{text#3}}}}')
                self.written(chat, f'{token}, {token} and Here.')
                pump_until(lambda: self.toasts, timeout=WAIT)
                self.assertEqual(self.said(), [self.one(handle)])
                self.assertFalse(self.toasts[0].get_use_markup())
        self.toasts.clear()
        with patch.object(self.runtime.engine, 'read_artifact', side_effect=RuntimeError('No answer')):
            chat = self.opens(window, tab, 'generate_text', prompt='{{text#3}}')
        self.written(chat, '{{text#3}}')
        pump_until(lambda: self.said() == [self.one('text#3')], timeout=WAIT)
        self.toasts.clear()
        chat = self.opens(window, tab, 'generate_text', prompt='{{text#9}} {{ name }} {{image#1}} {{text#9.a}} {{x#y}}')
        self.written(chat, '{{text#9}} {{ name }} {{image#1}} {{text#9.a}} {{x#y}}')
        pump_until(lambda: self.toasts, timeout=WAIT)
        self.assertEqual(self.said(), [_('{0} could not be put in. The tab holds their names as the agent wrote '
                                         'them.').format('text#9, image#1')])

    def test_the_text_put_into_one_draft_has_a_bound(self):
        window, tab = self.session(dict(kind='text', text='x' * 11), dict(kind='text', text='é' * 4),
                                   dict(kind='text', text='ab'), dict(kind='text', text='cde'))
        read = agent_view.read_whole
        with patch.object(agent_view, 'PUT_IN_BYTES', 10), \
                patch.object(agent_view, 'read_whole', side_effect=read) as whole:
            # The first is over by itself; the second and third fill the bound; the fourth would pass it.
            chat = self.opens(window, tab, 'generate_text', prompt='{{text#1}} {{text#2}} {{text#3}} {{text#4}}')
            self.written(chat, '{{text#1}} éééé ab {{text#4}}')
            self.assertEqual(whole.call_count, 3)  # what its size says is over is not read
            pump_until(lambda: self.toasts, timeout=WAIT)
            self.assertIn('text#1, text#4', self.said()[0])
            # Each place a text goes counts.
            chat = self.opens(window, tab, 'generate_text', prompt='{{text#4}}' * 4)
            self.written(chat, '{{text#4}}' * 4)
            chat = self.opens(window, tab, 'generate_text', prompt='{{text#4}}' * 3)
            self.written(chat, 'cde' * 3)

    def test_a_call_with_no_handle_opens_at_once_and_reads_nothing(self):
        window, tab = self.session(dict(kind='text', text='Here.'))
        with patch.object(agent_view, 'read_whole') as whole, \
                patch.object(self.runtime.engine, 'read_artifact') as read:
            for prompt in ('Write a line.', 'Dear {{ name }}, {{x#y}} {text#1}'):
                chat = self.act(tab, 'generate_text', prompt=prompt)()
                self.drafts.append(chat)
                self.assertIsInstance(chat, ChatTab)
                self.written(chat, prompt)
            # A recipe's step was filled before it was written: what it holds is what it was given.
            for prompt in ('{{text#1}}', '{{=text#1}}'):
                _label, act = tab._opener('generate_text', {'prompt': prompt}, {'filled': True}, 'call')
                chat = act()
                self.drafts.append(chat)
                self.written(chat, prompt)
            # Braces kept as written name nothing to read: the tab holds them as the call sent them.
            chat = self.act(tab, 'generate_text', prompt='{{=text#1}}, {{==text#9.a}}')()
            self.drafts.append(chat)
            self.written(chat, '{{text#1}}, {{=text#9.a}}')
        whole.assert_not_called()
        read.assert_not_called()
        self.assertEqual(self.said(), [])

    def test_while_it_reads_the_button_is_off_and_a_second_press_opens_nothing(self):
        host = self.storage.get_all_hosts()[0]['name']
        window, tab = self.session(
            dict(kind='text', text='Here.'),
            then=(calls(made('generate_text', model={'host': host, 'name': 'test'}, prompt='Say {{text#1}}')),
                  answer('Said.')))
        card = self.card(tab, 'generate_text')
        pump_until(card.open_button.get_visible, timeout=WAIT)
        gate, reached = self.held_read(tab)
        before = set(window.tabs())
        self.click(card.open_button)
        pump_until(reached.is_set, timeout=WAIT)
        self.assertFalse(card.open_button.get_sensitive())
        card._open()
        self.assertEqual((set(window.tabs()), len(tab._openings)), (before, 1))
        gate.set()
        chat = self.new_tab(window, before)
        self.written(chat, 'Say Here.')
        pump_until(lambda: self.context.services.idle and card.open_button.get_sensitive(), timeout=WAIT)
        self.assertEqual((set(window.tabs()) - before, self.said(), tab._openings), ({chat}, [], {}))

    def test_a_read_that_is_late_opens_with_the_name_and_says_so(self):
        window, tab = self.session(dict(kind='text', text='Here.'))
        gate, reached = self.held_read(tab)
        with patch.object(agent_view, 'PUT_IN_SECONDS', 0.3):
            chat = self.opens(window, tab, 'generate_text', prompt='Say {{text#1}}')
        self.written(chat, 'Say {{text#1}}')
        pump_until(lambda: self.said() == [self.one('text#1')], timeout=WAIT)
        tabs = set(window.tabs())
        gate.set()  # what comes after it opens nothing more
        pump_until(lambda: self.context.services.idle, timeout=WAIT)
        settled = []
        GLib.idle_add(lambda: settled.append(True) and False)
        pump_until(lambda: settled, timeout=WAIT)
        self.assertEqual((set(window.tabs()), len(self.toasts)), (tabs, 1))

    def test_a_tab_closed_while_it_reads_opens_nothing(self):
        window, tab = self.session(dict(kind='text', text='Here.'))
        gate, reached = self.held_read(tab)
        self.act(tab, 'generate_text', prompt='Say {{text#1}}')()
        pump_until(reached.is_set, timeout=WAIT)
        opening, = tab._openings.values()
        with patch.object(tab, '_open_draft') as opened:
            self.close_agent(tab)
            self.assertEqual((opening.ended, opening.timer, tab._openings), (True, 0, {}))
            gate.set()
            pump_until(lambda: self.context.services.idle, timeout=WAIT)
            settled = []
            GLib.idle_add(lambda: settled.append(True) and False)
            pump_until(lambda: settled, timeout=WAIT)
        opened.assert_not_called()
        self.assertEqual(self.said(), [])

    def test_a_handle_of_a_run_not_read_yet_waits_for_it(self):
        window, tab = self.session(dict(kind='text', text='Here.'))
        session, before = tab.timeline.session, set(window.tabs())
        with patch.object(tab.timeline, 'complete', False), \
                patch.object(tab.timeline, 'session', type('Part', (), {'runs': {}})()):
            self.act(tab, 'generate_text', prompt='Say {{text#1}}')()
            opening, = tab._openings.values()
            self.assertFalse(opening.reading)
        self.assertIs(tab.timeline.session, session)
        tab.timeline.emit('loaded')
        self.written(self.new_tab(window, before), 'Say Here.')
        self.assertEqual(self.said(), [])

    def test_two_sub_agents_of_a_live_run_are_headed_by_their_model_and_the_thinking_chosen(self):
        from test_agent_subagents import spawn, wait
        parent = iter([calls(spawn('Look here.', name='scout', thinking='off'),
                             spawn('Look there.', name='sage', thinking='high')),
                       calls(wait('scout', seconds=30)), calls(wait('sage', seconds=30))])
        sent = []

        def chat(**kwargs):
            if 'spawn_agent' in [tool['function']['name'] for tool in kwargs.get('tools') or ()]:
                return next(parent, answer('All done.'))(**kwargs)
            sent.append(kwargs['thinking'])
            return answer('Found it.')(**kwargs)
        window, _first = self.window()
        tab = self.conductor(window)
        tab.agent_switches.switch.set_active(True)
        self.chat.side_effect = chat
        self.begin(tab, 'Look for it.', tools=('kit_store',))
        self.assertEqual(self.reach(tab, rec.COMPLETED)['status']['state'], rec.COMPLETED)
        self.settled(tab)
        self.assertCountEqual(sent, [False, 'high'])
        headings = {row.fields.get('name'): row for row in self.rows(tab, tl.SUBAGENT)}
        for name, words in (('scout', 'scout · test · Thinking: Off'), ('sage', 'sage · test · Thinking: High')):
            shown = self.widget(tab, headings[name])
            pump_until(lambda shown=shown, words=words: words in [label.get_text() for label in find(shown, Gtk.Label)],
                       timeout=WAIT)

    def test_a_sub_agent_s_call_names_the_session_s_artifacts_and_its_answer_is_one(self):
        from test_agent_subagents import spawn, wait
        host = {'host': self.storage.get_all_hosts()[0]['name'], 'name': 'test'}
        parent = iter([calls(made('kit_store', kind='text', text='The parent’s.')),
                       calls(spawn('Look around.', name='scout')), calls(wait(seconds=30))])
        child = iter([calls(made('kit_store', kind='text', text='The child’s.')),
                      calls(made('generate_text', model=host, prompt='Say {{text#1}}')), answer('Found it.')])

        def chat(**kwargs):
            offered = [tool['function']['name'] for tool in kwargs.get('tools') or ()]
            if 'spawn_agent' in offered:
                return next(parent, answer('All done.'))(**kwargs)
            return (next(child) if offered else answer('Said.'))(**kwargs)
        window, _first = self.window()
        tab = self.conductor(window)
        self.stack.enter_context(patch.object(window.toast_overlay, 'add_toast', side_effect=self.toasts.append))
        tab.agent_switches.switch.set_active(True)
        self.chat.side_effect = chat
        self.begin(tab, 'Look for it.', tools=('kit_store',))
        self.assertEqual(self.reach(tab, rec.COMPLETED)['status']['state'], rec.COMPLETED)
        self.settled(tab)
        card = self.card(tab, 'generate_text')
        self.assertTrue(card.row.fields.get('owner'))
        pump_until(card.open_button.get_visible, timeout=WAIT)
        before = set(window.tabs())
        self.click(card.open_button)
        self.written(self.new_tab(window, before), 'Say The parent’s.')
        # What the child stored, what its writer said, and its own answer, kept as its run ended.
        self.written(self.opens(window, tab, 'generate_text', prompt='{{text#2}} {{text#3}} {{text#4}}'),
                     'The child’s. Said. Found it.')
        self.assertEqual(self.said(), [])


if __name__ == '__main__':
    unittest.main()
