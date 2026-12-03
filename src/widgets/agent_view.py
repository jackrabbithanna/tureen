"""An agent session (preset Conductor): the task, the orchestrator's host and model, the tools switched on, and the
session's runs on the shared timeline, with a run's controls.

Everything shown of a run comes from its events: the timeline reads the session's log and follows a run that works.
A run is started with `engine.send` (the first makes the session), steered with a message, paused with
`engine.pause`, carried on or answered with a resume, and stopped with `engine.cancel_task`, each on a worker. The
orchestrator's replies are drawn as the chat's bubbles; each turn is a step, its calls one level in as cards whose
results the tools' renderers draw. A turn that said nothing (a reply of reasoning alone asked again, an empty one
nudged, a request that failed) draws no blank bubble: its step says, under its heading, what happened. A question of
the executor's (an approval, a limit) is the large approval card (`approval_card.ApprovalRow`), brought into view as it
arrives while the view follows the newest rows; a pause is the timeline's plain question row. A summary of earlier
work, made to fit the model's context, is a step of its own whose note says how much was summarised and opens to the
summary; what it summarised is still drawn above it.

The tools switched on are the session's settings (`request.tools`); a tab with no session keeps them in its draft.
Nothing switched, a run has its preset's default, which `tools/list` names for the preset and the switches show.
Closing the tab stops a run that works, keeping what it said; one that waits keeps waiting.
"""
from decimal import Decimal
from gettext import gettext as _
import json
import logging
import uuid
from types import SimpleNamespace
from gi.repository import GLib, GObject, Gio, Gtk, Pango
from ..agent import presets
from ..agent.request import pause_answer_params, send_params, steer_params
from ..decision import Answer, parse_questions
from ..decision_run import questions_from_decide
from ..drafts import DraftController, read_draft, read_image
from ..engine import events as ev
from ..engine import reader as rd
from ..engine import records as rec
from ..engine.connection import ConnectionClosed
from ..engine.errors import TaskGenerationMismatchError
from ..image_generation import OPTIONS as IMAGE_OPTIONS
from ..model_summary import amount
from ..providers import thinking_values
from ..records import WireOptions
from ..sending import check_target
from . import timeline as tl
from .approval_card import ApprovalRow, answer_payload, chosen, executors, role_chosen, role_question
from .chat_input import ChatInput
from .chat_view import ChatReplyRow, ChatUserRow, find_sent
from .decision_answers import CARDS, answer_card
from .model_target import TargetPicker
from .role_picker import Pickers, session_picker
from .session_guards import GuardPanel
from .tool_switches import ToolSwitches
from .tool_view import figures, text_result, tool_renderers

# How a reply's end says what the next turn is to do (`agent.loop.AGAIN`, `REASONED`, `EMPTY`, `CUT`), that a stuck
# loop's warning went with its request (`agent.stuck.WARNED`), and its request's size against the model's context
# (`agent.loop.CONTEXT`, `NEAR_FULL`): the loop's names, kept here so the view stays light.
AGAIN, REASONED, EMPTY, CUT, WARNED = 'again', 'reasoned', 'empty', 'cut', 'warned'
CONTEXT, NEAR_FULL = 'context', 'nearFull'
# The setting a run's spending is checked against (`settings_policy`).
COST_BUDGET = 'limits.cost_budget'
# A turn's step, and the step a summary of earlier work is made in (`agent.loop.TURN`, `agent.summary.STEP`).
TURN, SUMMARY_STEP = 'turn', 'summary'
# The profile an agent's run starts from, and the role whose model is the orchestrator's (`settings_store`).
AGENT_PROFILE = 'agent'
ORCHESTRATOR = 'orchestrator'

log = logging.getLogger(__name__)


def _ours(fields):
    return (fields.get('metadata') or {}).get(ev.TUREEN) or {}


def _walk(node):
    """Every item under `node`, in order, a step's own items after it."""
    for child in node.children:
        yield child
        yield from _walk(child)


def _same_steps(reader, step_id, fields):
    """The ids of the run's steps that are one with the step `step_id` (its `fields`), in order: those of its name and
    owner with no other step of that owner between, as a turn a later stretch opened again after a question. A turn
    opened again after a summary of earlier work, and each summary, have a heading of their own."""
    groups = []
    for item in _walk(reader.root):
        if item.kind != rd.STEP or item.fields.get('owner') != fields.get('owner'):
            continue
        if groups and groups[-1][0] == item.fields.get('name'):
            groups[-1][1].append(item.id)
        else:
            groups.append((item.fields.get('name'), [item.id]))
    return next((ids for _name, ids in groups if step_id in ids), [step_id])


def _arguments(fields):
    """A call's arguments as an object, or {} where they do not read as one."""
    try:
        value = json.loads(fields.get('arguments') or '{}')
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _quiet(fields):
    """Whether a reply is drawn as nothing: it ended having said nothing (reasoning alone, calls alone, an empty
    reply or a failed request), which its step's note or its calls' cards say instead."""
    return fields.get('role') == 'assistant' and not fields.get('text') and not fields.get('open')


def _cost(ours):
    cost = ours.get('cost')
    found = cost.get('amount') if isinstance(cost, dict) else None
    return found if isinstance(found, (int, float)) and not isinstance(found, bool) else None


def spending(reader):
    """What a run has spent as its log says: (the cost known, in US dollars, or None; whether some is not known).
    A reply's cost is on its end, a tool's on its result, a summary's of earlier work on its record; a reply a host
    answered, a call that asked a model, or a summary, with no cost is spending not known."""
    known, unknown = None, False
    for item in _walk(reader.root):
        ours = _ours(item.fields)
        if item.kind == rd.MESSAGE and item.fields.get('role') == 'assistant':
            asked = bool(ours.get('metrics'))
        elif item.kind == rd.TOOL_CALL:
            asked = isinstance(ours.get('host'), str)
        elif item.kind == rd.CUSTOM and item.fields.get('name') == ev.SUMMARY and isinstance(item.fields.get('value'),
                                                                                             dict):
            ours, asked = item.fields['value'], True
        else:
            continue
        cost = _cost(ours)
        if cost is not None:
            known = (known or 0) + cost
        elif asked:
            unknown = True
    return known, unknown


def spending_words(reader):
    """The status line of a run's spending and its budget, or '' when there is nothing to say."""
    known, unknown = spending(reader)
    budget = ((reader.root.fields.get('request') or {}).get('settings') or {}).get(COST_BUDGET)
    budget = budget.get('value') if isinstance(budget, dict) else None
    budget = budget if isinstance(budget, (int, float)) and not isinstance(budget, bool) else None
    if known is None and budget is None:
        return ''
    spent = amount(Decimal(str(known or 0)))
    # Translators: what an agent's run has spent so far, in US dollars, and its budget.
    lines = [_('Spent so far: ${0} of a ${1} budget').format(spent, amount(Decimal(str(budget))))
             if budget is not None else _('Spent so far: ${0}').format(spent)]
    if unknown:
        lines.append(_('Some of what the run used has no known cost: its host did not say, and it lists no prices.'))
    return '\n'.join(lines)


def thinks(details):
    """Whether a model's details say its thinking can be switched on and off: they offer Off and some setting that
    thinks. Not known (None), they do not."""
    if details is None:
        return False
    values = thinking_values(details)
    return any(value is False for value in values) and any(value not in (None, False) for value in values)


def decide_result(fields, host_name=lambda host_id: None):
    """A `decide` call's answers as the decision tab draws them, one card each, from the questions its arguments
    asked and the answers its structured result gives; the words the model read where either does not read. A box
    question is drawn without its image, which the call named by its handle."""
    answers = (_ours(fields).get('structured') or {}).get('answers') if isinstance(
        _ours(fields).get('structured'), dict) else None
    if not isinstance(answers, dict) or fields.get('ending') not in (None, ev.ENDED_OK):
        return text_result(fields, host_name)
    try:
        questions = parse_questions(questions_from_decide(_arguments(fields)['questions']))
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        for question in questions:
            given = answers.get(question.name)
            if not isinstance(given, dict) or given.get('type') not in CARDS:
                answer = Answer(question.name, 'missing')
            else:
                answer = Answer(question.name, given['type'], given.get('answer'), given.get('confidence'),
                                given.get('probabilities') or {}, given.get('legend') or {}, given.get('box'),
                                given.get('note') or '', given.get('extra') or {})
            box.append(answer_card(question, answer, {'images': []}, lambda image, done: None))
    except Exception:
        return text_result(fields, host_name)
    said = figures(fields, host_name)
    if said is not None:
        box.append(said)
    return box


class AgentStepRow(tl.StepRow):
    """A turn: its heading, and under it what the turn did when it said nothing."""

    def draw(self, fields):
        super().draw(fields)
        self.footnote(self.said().get('note'))


class AgentToolRow(tl.ToolRow):
    """A call: its tool's title and state, the role, host and model it used, its arguments collapsed, its result,
    and, for a call that asked a model, a button that opens what it asked in a tab of its own."""

    def __init__(self, timeline):
        super().__init__(timeline)
        self.line = tl._caption('', 'dim-label')
        self.card.insert_child_after(self.line, self.name.get_parent())
        self.open_button = Gtk.Button(halign=Gtk.Align.START, visible=False)
        self.open_button.connect('clicked', lambda *args: self._open())
        self.card.append(self.open_button)

    def _open(self):
        found = self.said().get('open') if self.row is not None else None
        if found is None:
            return
        try:
            found[1]()
        except Exception:  # what a model asked that the new tab cannot hold: nothing opened, and nothing raised
            log.exception('A step could not be opened as a session of its own')

    def draw(self, fields):
        super().draw(fields)
        said = self.said()
        title = tl.plain(said.get('title') or fields.get('name'))
        self.name.set_text(title)
        self.card.update_property([Gtk.AccessibleProperty.LABEL], [title])
        self.line.set_text(tl.plain(said.get('line')))
        self.line.set_visible(bool(said.get('line')))
        found = said.get('open')
        self.open_button.set_visible(found is not None)
        if found is not None:
            self.open_button.set_label(found[0])
        self.footnote(said.get('note'))


class AgentTab(Gtk.Box):
    __gsignals__ = {'chat-updated': (GObject.SignalFlags.RUN_FIRST, None, (str, str)),
                    'request-changed': (GObject.SignalFlags.RUN_FIRST, None, ())}
    title = GObject.Property(type=str, default='')

    def __init__(self, context, engine, saved=None, draft=None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.context, self.engine, self.mode = context, engine, 'agent'
        self.preset = presets.CONDUCTOR
        self.strategy = SimpleNamespace(chat_id=saved['id'] if saved else None, deleted=False)
        self.title = saved['title'] if saved else _('New Conductor')
        self.closing = self._disposed = self._close_saving = False
        self._close_callback = None
        self._discard_on_close = False
        # A saved session is read before anything can be sent into it.
        self.loading = saved is not None
        self._shutting_down = False
        # The run being sent, from Run until the engine has it.
        self.sending = None
        self.error = ''
        # A pause asked, a stop asked, and an answer in flight.
        self._pausing = self._stopping = self._answering = False
        self._found = None
        # The generation each waiting run had when the view read it waiting: what an answer is sent with.
        self._generations = {}
        # The options chosen for a waiting run's questions, until every question of its stretch has one.
        self._choices = {}
        # The replies drawn as nothing (`_quiet`), by row id.
        self._quiet = set()
        self._shown_state = None
        # The tools switched on: a list of names, or None for the preset's default, which `tools/list` names for
        # the preset (`_default`, None until read). A session's choice is read from its settings; until both are
        # read the switches do not say what a run gets, and Run waits (`tools_unread`).
        self._tools = None
        self._default = None
        self._default_asked = 0
        self._tools_reading = self._default_reading = self._tools_failed = False
        # A send whose answer was lost with the connection, until the session says whether it was received.
        self._unanswered = None
        # The waiting runs whose generation is being read.
        self._generation_reading = set()
        self._writing = self._write_again = False
        # The host and model the draft knows of. A list that arrives selects a model, which is no edit.
        self._target = None
        self._draft_target = bool(draft and (draft.get('settings') or {}).get('target'))
        # The role orchestrator's binding the picker started from (`_read_orchestrator`), or None.
        self._role_target = None
        # Thinking switched on or off for the session's runs; None until switched, when a run has it off.
        self._thinking = None
        self._showing_thinking = False
        self.draft = DraftController(engine, self.mode, self.read_draft, id=draft['id'] if draft else None,
                                     chat_id=saved['id'] if saved else None)
        self.draft.restoring = True

        renderers = dict(tool_renderers(lambda artifact_id: read_image(self.engine, artifact_id), self._submit,
                                        self._host_name))
        renderers['decide'] = lambda fields: decide_result(fields, self._host_name)
        self.timeline = tl.Timeline(renderers=renderers, labels=self._labels, hide=self._hidden, vexpand=True,
                                    row_widgets={tl.USER: ChatUserRow, tl.ASSISTANT: ChatReplyRow,
                                                 tl.STEP: AgentStepRow, tl.TOOL: AgentToolRow,
                                                 tl.INTERRUPT: ApprovalRow})
        self.timeline.connect('run-changed', lambda *args: self._run_changed())
        self.timeline.connect('loaded', lambda *args: self._loaded())
        self.timeline.connect('answer', lambda _timeline, task_id, interrupt_id, payload:
                              self._answered(task_id, interrupt_id, payload))
        self.timeline.connect('stop', lambda *args: self.stop())
        # A role question's picker, kept while its question waits.
        self.role_pickers = Pickers(self._role_picker)
        self.timeline.pickers = self.role_pickers.get
        self.append(self.timeline)

        self.notice = Gtk.Label(wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, xalign=0, selectable=True,
                                margin_start=12, margin_end=12, visible=False, css_classes=['error'])
        self.progress = Gtk.Label(wrap=True, xalign=0, margin_start=12, margin_end=12, visible=False,
                                  css_classes=['dim-label'])
        # The newest run's spending, and its budget where one is set.
        self.spending = Gtk.Label(wrap=True, xalign=0, margin_start=12, margin_end=12, visible=False,
                                  css_classes=['dim-label'])
        # While a run works: a message for the orchestrator, given between turns, and its controls.
        self.steer_box = Gtk.Box(spacing=6, margin_start=12, margin_end=12, visible=False)
        self.steer_entry = Gtk.Entry(hexpand=True, placeholder_text=_('Tell the orchestrator something'))
        self.steer_entry.update_property([Gtk.AccessibleProperty.LABEL], [_('Tell the orchestrator something')])
        self.steer_entry.connect('activate', self.steer)
        self.steer_button = Gtk.Button(label=_('Send Message'))
        self.steer_button.connect('clicked', self.steer)
        self.steer_box.append(self.steer_entry)
        self.steer_box.append(self.steer_button)
        self.controls = Gtk.Box(spacing=6, margin_start=12, margin_end=12, visible=False)
        self.pause_button = Gtk.Button(label=_('Pause'))
        self.continue_button = Gtk.Button(label=_('Continue'), css_classes=['suggested-action'])
        self.pause_button.connect('clicked', self.pause)
        self.continue_button.connect('clicked', lambda *args: self.carry_on())
        self.controls.append(self.pause_button)
        self.controls.append(self.continue_button)
        for child in (self.notice, self.progress, self.spending, self.steer_box, self.controls):
            self.append(child)

        # The editor: the task, the orchestrator, the tools, and Run and Stop.
        self.editor = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_start=12, margin_end=12,
                              margin_bottom=12)
        self.chat_input = ChatInput()
        self.chat_input.discovery_enabled = False
        self.chat_input.connection_box.set_visible(False)
        self.chat_input.attach_button.get_parent().set_visible(False)
        self.chat_input.send_button.set_visible(False)
        self.chat_input.entry.set_placeholder_text(_('Describe the task for the orchestrator.'))
        self.chat_input.entry.update_property([Gtk.AccessibleProperty.LABEL], [_('Task')])
        self.chat_input.entry.connect('activate', self.start)
        inner = self.chat_input.entry.get_parent().get_parent()
        for side in ('start', 'end', 'top', 'bottom'):
            inner.set_property('margin-' + side, 0)
        self.editor.append(self.chat_input)
        target = ((draft or {}).get('settings') or {}).get('target')
        self.picker = TargetPicker(context, self._target_changed, target if isinstance(target, dict) else None)
        orchestrator = Gtk.Box(spacing=12)
        orchestrator.append(Gtk.Label(label=_('Orchestrator'), xalign=0, css_classes=['heading']))
        orchestrator.append(self.picker)
        self.editor.append(orchestrator)
        # Thinking, for a model that can think: off unless switched on.
        self.thinking_row = Gtk.Box(spacing=12, visible=False)
        self.thinking_row.append(Gtk.Label(label=_('Thinking'), xalign=0, hexpand=True))
        self.thinking_switch = Gtk.Switch(valign=Gtk.Align.CENTER)
        self.thinking_switch.update_property([Gtk.AccessibleProperty.LABEL], [_('Thinking')])
        self.thinking_switch.connect('notify::active', self._thinking_switched)
        self.thinking_row.append(self.thinking_switch)
        self.editor.append(self.thinking_row)
        self.tools_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=['boxed-list'])
        self.tools_list.update_property([Gtk.AccessibleProperty.LABEL], [_('Tools')])
        self.tools_expander = Gtk.Expander(label=_('Tools'), child=Gtk.ScrolledWindow(
            child=self.tools_list, hscrollbar_policy=Gtk.PolicyType.NEVER, max_content_height=260,
            propagate_natural_height=True))
        self.switches = ToolSwitches(self.tools_list, self._switched)
        self.editor.append(self.tools_expander)
        # The session's guardrails: the roles' models, the models it may use, and when to ask.
        self.guards = GuardPanel(engine, context.directory, self._call, profile=AGENT_PROFILE)
        self.guards.connect('changed', lambda *args: self.draft.changed())
        self.editor.append(self.guards)
        buttons = Gtk.Box(spacing=6)
        self.run_button = Gtk.Button(label=_('Run'), css_classes=['suggested-action'])
        self.run_button.connect('clicked', self.start)
        self.stop_button = Gtk.Button(label=_('Stop'), visible=False, css_classes=['destructive-action'])
        self.stop_button.connect('clicked', lambda *args: self.stop())
        self.discard_button = Gtk.Button(label=_('Discard Draft'), css_classes=['flat'])
        self.discard_button.connect('clicked', self.discard_draft)
        for button in (self.run_button, self.stop_button, self.discard_button):
            buttons.append(button)
        self.editor.append(buttons)
        self.append(self.editor)

        directory = context.directory
        self._tools_heard = directory.connect('tools', self._directory_tools)
        if directory.tools is None:
            directory.reload_tools()
        self._read_default()
        if draft:
            self._apply_draft(draft)
        self._show_tools()
        self.chat_input.entry.connect('changed', self._edited)
        self.draft.restoring = False
        if saved:
            self.timeline.open(engine, saved['id'])
            self._read_saved(saved['id'])
            self.guards.set_session(saved['id'])
        self._read_orchestrator()
        self._changed()

    # The draft.

    def read_draft(self):
        settings = dict(target=self.picker.value(), tools=None if self._tools is None else list(self._tools))
        if self._thinking is not None:
            settings['thinking'] = self._thinking
        if self.strategy.chat_id is None:
            settings['guards'] = self.guards.values()  # a session's are its settings'
        return dict(text=self.chat_input.entry.read_draft(), settings=settings)

    def _apply_draft(self, draft):
        self.chat_input.entry.restore_draft(draft.get('text', ''))
        settings = draft.get('settings') or {}
        target = settings.get('target')
        if isinstance(target, dict) and target.get('model'):
            self._draft_target = True
            self.picker.select(target)
        # A session's tools are its settings', which its runs get; a draft's are kept only before there is one.
        if self.strategy.chat_id is None and 'tools' in settings:
            self._tools = presets.names(settings.get('tools'))
        if self.strategy.chat_id is None and isinstance(settings.get('thinking'), bool):
            self._thinking = settings['thinking']
        if self.strategy.chat_id is None and 'guards' in settings:
            self.guards.restore(settings.get('guards'))
        self.draft.restored(draft)

    def restore_draft(self, draft):
        # An open editor keeps edits more recent than the saved draft.
        if self.draft.dirty or self.sending is not None:
            return
        restoring, self.draft.restoring = self.draft.restoring, True
        self._apply_draft(draft)
        self._show_tools()
        self.draft.restoring = restoring
        self._changed()

    def discard_draft(self, *args):
        if self.sending is not None:
            return
        self.draft.consumed()
        self.draft.delete()
        self.draft.restoring = True
        self.chat_input.entry.clear_draft()
        self.draft.restoring = False
        self.error = ''
        self.emit('chat-updated', '', '')
        self._changed()

    def _edited(self, *args):
        self.draft.changed()
        self.error = ''
        self._changed()

    def _read_orchestrator(self):
        """With no target named by the draft or the session's runs, the picker starts from the role orchestrator's
        binding as the session's runs would resolve it (`roles/list`'s `applies`); a run started while it still shows
        that sends no target, so the role decides (`_role_target`)."""
        session = self.strategy.chat_id
        params = {'profile': AGENT_PROFILE, **({'contextId': session} if session else {})}

        def read(result, error):
            if error is not None or result is None or self._disposed or self._draft_target or self.draft.dirty:
                return
            reader = self._newest()
            if reader is not None and ((reader.root.fields.get('request') or {}).get('target') or {}).get('model'):
                return  # the session's runs name their model
            found = next((role.get('applies') for role in result['roles'] if role['name'] == ORCHESTRATOR), None)
            if not found:
                return
            value = {'host_id': found['hostId'], 'model': found['model']}
            restoring, self.draft.restoring = self.draft.restoring, True
            self.picker.select(value)
            self.draft.restoring = restoring
            self._role_target = value
            self._changed()
        self._call(lambda: self.engine.list_roles(params), read)

    def _role_picker(self, kind, role):
        return session_picker(self.context.directory, self.engine, self._call, kind, role, self.strategy.chat_id,
                              AGENT_PROFILE)

    def _target_changed(self, *args):
        if not hasattr(self, 'run_button'):
            return
        value = self.picker.value()
        # While a list is on its way to the model it was asked for, what it selects first is not a choice.
        if value['model'] and value != self._target and not self.picker.input.pending_model_selection:
            chosen, self._target = self._target is not None, value
            if chosen:
                self.draft.changed()
        self._changed()

    def _read_saved(self, session):
        """Read, on a worker, the session's draft and the tools its settings switch on (None: none named, so its
        preset's default); each shown when it comes, the draft's text winning."""
        def work():
            found = tools = None
            try:
                found = read_draft(self.engine, session)
            except Exception:
                found = None
            try:
                made = self.engine.get_session({'contextId': session})
                given = presets.requested(made['settings'] if made else {})
                tools = SimpleNamespace(names=given.get('tools'), thinking=given.get('thinking'))
            except Exception:
                tools = None
            GLib.idle_add(read, found, tools)

        def read(found, tools):
            self._tools_reading = False
            if self._disposed:
                return False
            self._tools_failed = tools is None
            if tools is not None:
                self._tools = tools.names
                if isinstance(tools.thinking, bool):
                    self._thinking = tools.thinking
            if found and not self.draft.dirty:
                self.restore_draft(found)
            self._tools_listed()
            self._changed()
            return False
        self._tools_reading = True
        if not self._submit(work):
            self._tools_reading, self._tools_failed = False, True

    def _read_default(self):
        """Read, on a worker, the tools the preset has on by default (`tools/list` with the preset): what a run of
        a session that switched none gets. Read again when Tureen's tools change; the last asked wins."""
        self._default_asked += 1
        asked = self._default_asked
        self._default_reading = True

        def read(result, error):
            if asked != self._default_asked or self._disposed:
                return
            self._default_reading = False
            if error is None:
                self._default = [tool['name'] for tool in result['tools']]
            self._tools_failed = self._tools_failed or error is not None
            self._tools_listed()
            self._changed()
        self._call(lambda: self.engine.list_tools({'preset': self.preset}), read)

    def tools_unread(self):
        """Whether the switches do not yet say what a run would get: the session's choice, the preset's default
        or Tureen's tools are being read, or could not be."""
        return (self._tools_reading or self._default_reading or self._tools_failed
                or self.context.directory.tools is None or (self._tools is None and self._default is None))

    def _read_tools_again(self):
        """After a read that failed: everything the switches are drawn from read again."""
        self._tools_failed = False
        if self.context.directory.tools is None:
            self.context.directory.reload_tools()
        self._read_default()
        if self.strategy.chat_id:
            self._read_saved(self.strategy.chat_id)

    # The tools.

    def _tools_listed(self, *args):
        restoring, self.draft.restoring = self.draft.restoring, True
        try:
            self._show_tools()
        finally:
            self.draft.restoring = restoring

    def _directory_tools(self):
        """Tureen's tools changed (registered, or read again): the preset's default with them."""
        self._tools_listed()
        self._read_default()
        self._changed()

    def _show_tools(self):
        """A switch for each of Tureen's tools, as the directory lists them, on as `_tools` says, or as the
        preset's default does while it is None."""
        listed = self.context.directory.tools
        shown = self.switches.tools
        if (listed is None) != (shown is None) or [tool['name'] for tool in listed or ()] != [
                tool['name'] for tool in shown or ()]:
            self.switches.set_tool_list(listed)
        self.switches.set_names(self._tools if self._tools is not None else self._default or [])
        self.tools_expander.set_visible(bool(self.switches.switches))
        self._label_tools()

    def _label_tools(self):
        if self.tools_unread():
            self.tools_expander.set_label(_('Tools'))
        else:
            self.tools_expander.set_label(_('Tools: {on}/{total}').format(
                on=len(self.switches.on()), total=len(self.switches.switches)))

    def tool_names(self):
        """The names of the tools switched on, in the list's order, as a run is sent them; None for the preset's
        default."""
        if self._tools is None:
            return None
        return self.switches.on() if self.switches.tools is not None else list(self._tools)

    def _offered(self):
        """The names a run would be offered: those switched on, or the preset's default."""
        named = self.tool_names()
        return named if named is not None else [name for name in self._default or ()
                                                if name in self.switches.switches]

    def _switched(self):
        self._tools = self.switches.on()
        self._label_tools()
        self.draft.changed()
        if self.strategy.chat_id:
            self._write_request()
        self._changed()

    def _thinking_switched(self, *args):
        if self._showing_thinking:
            return
        self._thinking = self.thinking_switch.get_active()
        self.draft.changed()
        if self.strategy.chat_id:
            self._write_request()
        self._changed()

    def _request_part(self):
        """What the session's settings keep for its next run (`request`): the tools switched on and thinking, each
        once chosen; None when neither was."""
        tools = self.tool_names()
        if tools is None and self._thinking is None:
            return None
        part = {'kind': 'agent', 'preset': self.preset}
        if tools is not None:
            part['tools'] = list(tools)
        if self._thinking is not None:
            part['thinking'] = self._thinking
        return part

    def _write_request(self):
        """Keep the tools switched on and thinking in the session's settings (`request`), the other settings as they
        are; one write at a time, the last switched written last."""
        session = self.strategy.chat_id
        if session is None or self._request_part() is None:
            return
        if self._writing:
            self._write_again = True
            return
        self._writing, part = True, self._request_part()

        def written(_result, error):
            self._writing = False
            if self._disposed:
                return
            if error is not None:
                self.error = str(error)
                self._changed()
            if self._write_again:
                self._write_again = False
                self._write_request()
        # In the guardrails' queue: one write of the session's settings at a time, none lost between two.
        self.guards.change_parts({'request': part}, written)

    # Running.

    @property
    def request(self):
        """The run being sent or working, while it is; a closed tab's run, or one working as the application
        quits, is the engine's, no longer the tab's."""
        if self.sending is not None or self.closing or self._shutting_down:
            return self.sending
        reader = self._newest()
        if reader is not None and self._status(reader) == 'running':
            return SimpleNamespace(task_id=reader.task_id)
        return None

    def _ready(self):
        return (bool(self.chat_input.entry.read_draft().strip()) and bool(self.picker.input.get_selected_model())
                and self.picker.panel.get_selected_host() is not None and not self.picker.input.capabilities_loading)

    def start(self, *args):
        reader = self._newest()
        busy = reader is not None and self._status(reader) in ('running', 'waiting', 'paused')
        if (self.closing or self.loading or self.sending is not None or busy or self._unanswered is not None
                or self._tools_reading or self._default_reading or not self._ready()):
            return
        if self.tools_unread():
            # Not sent with switches that do not say what the run would get: what they are drawn from is read again.
            self.error = _("Tureen's tools could not be read. Try again.")
            self._read_tools_again()
            self._changed()
            return
        prompt = self.chat_input.entry.read_draft()
        value = self.picker.value()
        host = self.picker.panel.get_selected_host()
        tools = self.tool_names()
        try:
            # As the chat checks a turn before anything is stored: the address, a model chosen and not unloading;
            # and the model takes the tools it would be offered.
            check_target(self.context, host, value['model'])
            self.picker.capabilities().require(WireOptions(tools=self._offered()), host, value['model'])
        except ValueError as exc:
            self.error = str(exc) or _('Error occurred.')
            self._changed()
            return
        target = rec.target(value['host_id'], value['model'], host.get('name'))
        if self._role_target is not None and value == self._role_target:
            target = None  # the role orchestrator's, untouched: the role decides as the run starts
        # A new session is made with the draft's guardrails and its tools switched on as its settings: its first
        # run's session layer, as every later run's.
        carried = None
        if self.strategy.chat_id is None:
            carried = self.guards.values()
            if self._request_part() is not None:
                carried['request'] = self._request_part()
        # Thinking as switched, for a model that can think; else the run's default (off) or the session's.
        thinking = self.thinking_switch.get_active() if self.thinking_row.get_visible() else None
        self.draft.flush()
        session, draft_id, revision = self.strategy.chat_id, self.draft.id, self.draft.revision
        # A new session's id is chosen here, so that a send whose answer is lost can be looked for in it.
        context = session or str(uuid.uuid4())
        sending = self.sending = SimpleNamespace(cancel=Gio.Cancellable())
        self.error = ''
        self._changed()

        def work():
            # Whatever happens here is handed back, so the tab is never left sending.
            sent = SimpleNamespace(task=None, error='', title=None, params=None, unanswered=None)
            try:
                if session and self.engine.get_session({'contextId': session}) is None:
                    raise ValueError(_('Conversation no longer exists.'))
                if sending.cancel.is_cancelled():
                    return
                self.draft.settle()  # the draft's writes asked before are stored first
                if sending.cancel.is_cancelled():
                    return
                sent.params = send_params(prompt, target, thinking=thinking, context_id=context, tools=tools,
                                          preset=self.preset, draft=(draft_id, revision),
                                          session_settings=carried or None)
                sent.task = self.engine.send(sent.params)
                made = self.engine.get_session({'contextId': sent.task['contextId']})
                sent.title = made['title'] if made else None
            except Exception as exc:
                if sent.task is None and sent.params is not None and isinstance(exc, (ConnectionClosed, TimeoutError)):
                    sent.unanswered = sent.params  # sent, perhaps received: the answer is what was lost
                sent.error = str(exc) or _('Error occurred.')
            finally:
                GLib.idle_add(self._sent, sending, sent, draft_id, revision)
        if not self._submit(work):
            self.sending = None
            self._changed()

    def _sent(self, sending, sent, draft_id, revision):
        if self.sending is sending:
            self.sending = None
        task = sent.task
        if task is not None and (self.closing or self._shutting_down or sending.cancel.is_cancelled()) and \
                task['status']['state'] not in rec.TERMINAL:
            self._cancel(task['id'])  # closed, or stopped, while it was sent: stopped now the engine has it
        if self._disposed:
            return False
        if task is None:
            self._stopping = False
            if sent.unanswered is not None:
                self._unanswered = SimpleNamespace(params=sent.unanswered, prompt=self.chat_input.entry.read_draft(),
                                                   draft_id=draft_id, revision=revision)
                self.error = _('The connection was lost as this was sent. Once Tureen has reconnected, this tab '
                               'shows whether it was received.')
                if not self.engine.stopped:
                    self._find_unanswered()  # attached again already
            elif not sending.cancel.is_cancelled():
                self.error = sent.error
            self._changed()
            return False
        refused = task['status']['state'] == rec.REJECTED
        if not refused and self.draft.revision == revision:
            self.draft.consumed()  # the run consumed it; edits made since stay, and are saved
            restoring, self.draft.restoring = self.draft.restoring, True
            self.chat_input.entry.clear_draft()
            self.draft.restoring = restoring
        session = task['contextId']
        if self.strategy.chat_id is None:
            self.strategy.chat_id = session
            self.title = sent.title or self.title
            # From here on a draft is the session's, kept under its id.
            self.draft.id = self.draft.chat_id = session
            if draft_id != session:
                self.draft.delete(draft_id)
            if self.draft.revision != revision:
                self.draft.dirty = True
            if not self.closing:
                self.timeline.open(self.engine, session)
            # The draft's guardrails and tools went with the send, as the new session's settings: read back from it.
            self.guards.set_session(session)
        if refused:
            # Refused: the run consumed the draft, so what was written stays in the entry, saved again as the
            # session's draft; the run that said why is not drawn.
            said = task['status'].get('message') or {}
            self.error = ''.join(part.get('text', '') for part in said.get('parts', [])) or _('Error occurred.')
            self.draft.dirty = True
        else:
            self._stopping = sending.cancel.is_cancelled()
        if self.draft.dirty:
            self.draft.flush()
        if not self.closing:
            self.timeline.follow(task['id'])
        self.emit('chat-updated', session, self.title)
        self._changed()
        return False

    def _find_unanswered(self):
        """Whether the engine stored the send whose answer was lost (`chat_view.find_sent`). Stored, the tab goes
        on as if it had been answered; not, the entry keeps the task for Run."""
        lost = self._unanswered
        message = lost.params['message']
        engine = self.engine

        def work():
            try:
                task, title = find_sent(engine, message['contextId'], message['messageId'])
            except Exception:
                return  # read again once attached
            GLib.idle_add(lambda: self._unanswered_read(lost, task, title) and False)
        if not self._submit(work):
            self._unanswered = None

    def _unanswered_read(self, lost, task, title):
        if self._unanswered is not lost or self._disposed:
            return False
        self._unanswered = None
        self.error = ''
        if task is None:
            self.error = _('It was not received. Send it again.')
            self._changed()
            return False
        unchanged = self.chat_input.entry.read_draft() == lost.prompt
        return self._sent(SimpleNamespace(cancel=Gio.Cancellable()), SimpleNamespace(task=task, title=title),
                          lost.draft_id, self.draft.revision if unchanged else lost.revision)

    def _submit(self, work):
        """Run `work` on a worker; False, and nothing run, once the workers were shut down as the application
        quit."""
        try:
            self.context.services.control.submit(work)
            return True
        except RuntimeError:
            return False

    def _call(self, call, then=None):
        """An engine call on a worker; `then` on the main loop after it, with what it returned and what it raised
        (None if nothing). Whatever it raises is handed back, so no control is left waiting."""
        def work():
            result = error = None
            try:
                result = call()
            except Exception as exc:
                error = exc
            finally:
                if then is not None:
                    GLib.idle_add(lambda: then(result, error) and False)
        try:
            self.context.services.control.submit(work)
        except RuntimeError as exc:  # the workers were shut down as the application quit
            refused = exc
            if then is not None:
                GLib.idle_add(lambda: then(None, refused) and False)

    def _cancel(self, task_id):
        def stopped(_result, error):
            # Refused (it had ended first), the control is free again.
            if not self._disposed and error is not None and self._stopping:
                self._stopping = False
                self._changed()
        self._call(lambda: self.engine.cancel_task({'id': task_id}), stopped)

    def _done(self, error):
        if self._disposed:
            return
        self.error = str(error) if error is not None else ''
        self._changed()

    def pause(self, *args):
        reader = self._newest()
        if reader is None or self._status(reader) != 'running' or self._pausing:
            return
        task_id = reader.task_id
        self._pausing = True
        self._changed()

        def paused(_result, error):
            if self._disposed:
                return
            # Refused, the run had ended or waits already.
            if error is not None:
                self._pausing = False
            self._changed()
        self._call(lambda: self.engine.pause({'taskId': task_id}), paused)

    def carry_on(self):
        """Continue a paused run: its pause answered `resolved`, so it goes on from its log."""
        reader = self._newest()
        asked = self._paused(reader) if reader is not None else None
        if asked is not None:
            self._answered(reader.task_id, asked.fields['interruptId'], None)

    def stop(self):
        if self.sending is not None:
            # Pressed while it is sent: stopped once the engine has it (`_sent`).
            self.sending.cancel.cancel()
            self._stopping = True
            self._changed()
            return
        reader = self._newest()
        if reader is None or self._status(reader) not in ('running', 'waiting', 'paused') or self._stopping:
            return
        task_id = reader.task_id
        self._stopping = True
        self._changed()
        self._cancel(task_id)  # done, the run's events say it stopped

    def steer(self, *args):
        reader, text = self._newest(), self.steer_entry.get_text()
        if reader is None or self._status(reader) != 'running' or not text.strip():
            return
        task_id, session = reader.task_id, self.strategy.chat_id
        self.steer_entry.set_text('')

        def sent(_result, error):
            if self._disposed:
                return
            if error is not None and not self.steer_entry.get_text():
                self.steer_entry.set_text(text)  # refused: what was typed is there to send again
            self._done(error)
        self._call(lambda: self.engine.send(steer_params(task_id, session, text)), sent)

    # Answering what a run asks.

    def _open_questions(self, reader):
        """The questions a waiting run asks now, in order: those of its last stretch still open, which one answer
        must cover."""
        stretch = reader.root.children[-1] if reader.root.children else None
        return [item for item in (stretch.children if stretch is not None else ())
                if item.kind == rd.INTERRUPT and item.fields.get('state') == rd.OPEN and not item.fields.get('ended')]

    def _paused(self, reader):
        return next((item for item in self._open_questions(reader) if item.fields.get('reason') == ev.PAUSED), None)

    def _may_answer(self, task_id):
        """Whether a waiting run's questions may be answered from here now: it is the session's newest, waiting,
        its generation read, and no answer in flight."""
        reader = self._newest()
        return (reader is not None and reader.task_id == task_id and task_id in self._generations
                and self._status(reader) in ('waiting', 'paused') and not self._answering and not self.closing
                and not self._shutting_down)

    def _read_generation(self, task_id):
        """The generation a waiting run has as the view draws it, read each time it starts to wait; one that could
        not be read is read again on the run's next change, or as a button is pressed."""
        self._generations.pop(task_id, None)
        self._generation_reading.add(task_id)

        def found(task, error):
            self._generation_reading.discard(task_id)
            reader = self._newest()
            if (error is None and not self._disposed and reader is not None and reader.task_id == task_id
                    and self._status(reader) in ('waiting', 'paused')):
                self._generations[task_id] = int(task['generation'])
            if not self._disposed:
                self.timeline.relabel()
                self._changed()
        self._call(lambda: self.engine.get_task({'id': task_id, 'historyLength': 0}), found)

    def _unread_generation(self, reader):
        """Whether a waiting run's generation is to be read: not known, and not being read."""
        return (reader is not None and self._status(reader) in ('waiting', 'paused')
                and reader.task_id not in self._generations and reader.task_id not in self._generation_reading
                and not self._answering and not self.closing and not self._shutting_down)

    def _answered(self, task_id, interrupt_id, payload):
        """A question row's button: a pause carried on at once; an approval or a limit kept until every question
        of the stretch has its answer, then all sent as one."""
        session = self.timeline.session
        reader = session.runs.get(task_id) if session is not None else None
        if reader is None or not self._may_answer(task_id):
            if reader is not None and reader is self._newest() and self._unread_generation(reader):
                self._read_generation(task_id)  # it could not be read: read again, and pressed again once it is
            self.timeline.relabel()
            return
        asked = self._open_questions(reader)
        item = next((each for each in asked if each.fields.get('interruptId') == interrupt_id), None)
        if item is None:
            self.timeline.relabel()
            return
        if item.fields.get('reason') == ev.PAUSED:
            self._answer(task_id, lambda generation: pause_answer_params(task_id, interrupt_id, generation),
                         stale=_('This run has already been continued.'))
            return
        if role_question(item.fields):
            # A role's model: the payload as the card made it, the host and model chosen and how long.
            if not (isinstance(payload, dict) and payload.get('hostId') and payload.get('model')):
                return
            option = dict(payload)
        else:
            option = payload.get('optionId') if isinstance(payload, dict) else None
            if not isinstance(option, str):
                return
        choices = self._choices.setdefault(task_id, {})
        choices[interrupt_id] = option
        if any(each.fields.get('interruptId') not in choices for each in asked):
            self.timeline.relabel()
            return
        entries = [ev.resume_entry(each.fields['interruptId'], payload=answer_payload(choices[each.fields['interruptId']]))
                   for each in asked]
        self._choices.pop(task_id, None)
        self._answer(task_id, lambda generation: rec.send_params(
            rec.resume_message(str(uuid.uuid4()), task_id, entries), if_generation_match=int(generation)),
            stale=_('This question has already been answered.'))
        self.timeline.relabel()

    def _answer(self, task_id, make, stale=''):
        """Answer a waiting run with `make(generation)`'s params, sent with the generation it had when the view
        drew it, so an answer to a run that has moved on since is refused."""
        generation = self._generations.get(task_id)
        if self._answering or self.closing or generation is None:
            return
        self._answering = True
        self._changed()

        def answered(_task, error):
            self._answering = False
            if error is None:
                if self._generations.get(task_id) == generation:
                    self._generations.pop(task_id, None)  # spent; one read since is the run's new wait's
                if self.closing:
                    # Closed while it was answered: the run it set working is stopped, as a closed tab's is.
                    self._cancel(task_id)
            if self._disposed:
                return
            if isinstance(error, TaskGenerationMismatchError):
                self.error = stale or str(error)
                self._read_generation(task_id)
            else:
                self.error = str(error) if error is not None else ''
                if self._unread_generation(self._newest()):
                    self._read_generation(task_id)  # waiting again at once: its new question is answered as well
            self.timeline.relabel()
            self._changed()
        self._call(lambda: self.engine.send(make(generation)), answered)

    # What the timeline shows.

    def _newest(self):
        """The session's newest run's reader, or None."""
        session = self.timeline.session
        if session is None or not session.root.children:
            return None
        return session.runs.get(session.root.children[-1].fields.get('taskId'))

    def _status(self, reader):
        fields = reader.root.fields
        if fields.get('truncated'):
            return 'interrupted'
        state = fields.get('state')
        if state in (rd.NEW, rd.WORKING):
            return 'running'
        if state in (rd.WAITING, rd.PENDING):
            return 'paused' if self._paused(reader) is not None else 'waiting'
        return {rd.FINISHED_STATE: 'complete', rd.CANCELLED: 'stopped'}.get(state, 'failed')

    def _hidden(self, row):
        if row.kind == tl.STEP:
            # A turn the engine opened again in a later stretch (after a question was answered) is the same turn:
            # no second heading, its rows simply follow; after a summary it has its heading again.
            reader = self._reader_of(row)
            return reader is not None and _same_steps(reader, row.id, row.fields)[:1] != [row.id]
        return row.kind == tl.ASSISTANT and (row.id in self._quiet or _quiet(row.fields))

    def _run_changed(self):
        if self._disposed:
            return
        session = self.timeline.session
        self.role_pickers.keep({item.fields.get('interruptId') for reader in (session.runs.values() if session else ())
                                for item in _walk(reader.root) if item.kind == rd.INTERRUPT
                                and item.fields.get('state') == rd.OPEN and not item.fields.get('ended')})
        quiet = set()
        for reader in (session.runs.values() if session is not None else ()):
            quiet |= {item.id for item in _walk(reader.root) if item.kind == rd.MESSAGE and _quiet(item.fields)}
        if not quiet <= self._quiet:
            self._quiet |= quiet
            self.timeline.refilter()
        reader = self._newest()
        state = (reader.task_id, self._status(reader), len(reader.root.children)) if reader is not None else None
        if state != self._shown_state:
            before, self._shown_state = self._shown_state, state
            if self.strategy.chat_id is not None and before is not None:
                self.guards.load()  # a role's model chosen for the session is written by the run, as it is answered
            self._pausing = self._pausing and state is not None and state[1] == 'running'
            if state is None or state[1] not in ('running', 'waiting', 'paused'):
                self._stopping = False  # a stop asked holds until the run has ended
            if state is not None and state[1] in ('waiting', 'paused') and not self._answering and (
                    before is None or before != state):
                self._read_generation(reader.task_id)
            if state is not None and state[1] == 'waiting' and self.timeline.following:
                # A question has come: its card is the stretch's last row, brought into view as going to the end
                # does, which gives way to the person's own moves; a view they moved away from stays.
                self.timeline.go_to_end()
            if state is not None and state[1] not in ('waiting', 'paused'):
                self._choices.pop(reader.task_id, None)
            if state is not None and state[1] in ('complete', 'stopped', 'failed', 'interrupted') and (
                    before is not None and before[1] == 'running'):
                self.emit('chat-updated', self.strategy.chat_id or '', self.title)
        if self._unread_generation(reader):
            self._read_generation(reader.task_id)  # one that could not be read, or was spent by an answer
        self.timeline.relabel()
        self._changed()

    def _loaded(self):
        self.loading = False
        self._run_changed()
        reader = self._newest()
        record = (reader.root.fields.get('request') or {}) if reader is not None else {}
        target = record.get('target') or {}
        if target.get('model') and not self._draft_target and not self.draft.dirty:
            restoring, self.draft.restoring = self.draft.restoring, True
            self.picker.select({'host_id': target.get('hostId'), 'model': target.get('model')})
            self.draft.restoring = restoring
        if self._found:
            uid, self._found = self._found, None
            self.show_message(uid)
        self._changed()

    def _host_name(self, host_id):
        return (self.context.directory.host(host_id) or {}).get('name')

    def _reader_of(self, row):
        session = self.timeline.session
        return session.runs.get(row.task_id) if session is not None else None

    def _run_note(self, reader):
        """How a run ended, where its closing says (`note`: a limit, a stuck loop, a question not answered): (the
        id of the row it is shown under, its words), or None. It stands under the run's last reply, card or
        question shown; not when it only says again the title of the limit's question right above it."""
        said = [stretch.fields.get('figures') or {} for stretch in reader.root.children]
        said = [figures for figures in said if isinstance(figures.get('note'), str) and figures['note']]
        if not said:
            return None
        last = None
        for item in _walk(reader.root):
            if item.kind == rd.MESSAGE and item.fields.get('role') == 'assistant' and not _quiet(item.fields):
                last = item
            elif item.kind in (rd.TOOL_CALL, rd.INTERRUPT):
                last = item
        if last is None:
            return None
        if last.kind == rd.INTERRUPT and last.fields.get('reason') == ev.LIMIT:
            said = [figures for figures in said if not figures.get('limit')]  # its question's title says it
        notes = [figures['note'] for figures in said]
        return (last.id, '\n'.join(notes)) if notes else None

    def _unplaced_note(self, reader):
        """How a run ended, where its closing says and nothing was drawn to stand under; else None."""
        said = [(stretch.fields.get('figures') or {}).get('note') for stretch in reader.root.children]
        said = [note for note in said if isinstance(note, str) and note]
        drawn = any((item.kind == rd.MESSAGE and item.fields.get('role') == 'assistant' and not _quiet(item.fields))
                    or item.kind in (rd.TOOL_CALL, rd.INTERRUPT) for item in _walk(reader.root))
        return '\n'.join(said) if said and not drawn else None

    def _note_of(self, row):
        reader = self._reader_of(row)
        found = self._run_note(reader) if reader is not None else None
        return found[1] if found is not None and found[0] == row.id else None

    @staticmethod
    def _turn_note(step):
        """What a turn that said nothing did, read from its replies' ends: asked again after reasoning alone,
        nudged after an empty reply, a request that failed; and a stuck loop's warning sent with it."""
        lines = []
        for item in step.children:
            if item.kind != rd.MESSAGE or item.fields.get('role') != 'assistant':
                continue
            ours = _ours(item.fields)
            if ours.get('status') == 'failed':
                lines.append(_('The request failed: {0}').format(ours.get('error') or _('Error occurred.')))
            elif ours.get(AGAIN) == REASONED:
                lines.append(_('The reply held only reasoning, so the model was asked again.'))
            elif ours.get(AGAIN) == EMPTY:
                lines.append(_('The reply was empty, so the model was asked to answer or call a tool.'))
            elif ours.get(AGAIN) == CUT:
                lines.append(_('The reply was cut off at its length limit while it wrote a tool call, so no call of it '
                               'was run.'))
            if ours.get(WARNED):
                lines.append(_('The model was warned that it was repeating a call.'))
            size = ours.get(CONTEXT)
            if ours.get(NEAR_FULL) and isinstance(size, dict) and isinstance(size.get('limit'), int):
                used = (size.get('tokens') or 0) + (size.get('output') or 0)
                lines.append(_('This request fills about {percent} of the model’s context: about {used} of its '
                               '{limit} tokens.').format(percent=f"{-(-100 * used // size['limit'])}%", used=used,
                                                         limit=size['limit']))
        return '\n'.join(lines) or None

    def _tool_labels(self, row):
        fields = row.fields
        name = fields.get('name') or ''
        tool = self.context.directory.tool(name)
        arguments = _arguments(fields)
        ours = _ours(fields)
        parts = []
        if isinstance(arguments.get('role'), str) and arguments['role']:
            parts.append(_('Role: {0}').format(arguments['role']))
        model = arguments.get('model') if isinstance(arguments.get('model'), dict) else {}
        host = (self._host_name(ours['host']) or ours['host']) if isinstance(ours.get('host'), str) else model.get('host')
        used = ours.get('model') if isinstance(ours.get('model'), str) else model.get('name')
        parts += [str(each) for each in (host, used) if each]
        said = {'title': tool['title'] if tool else name, 'line': ' · '.join(parts), 'note': self._note_of(row)}
        # Only a call that ended well asked something that reads: one refused or failed is not opened.
        opened = self._opener(name, arguments, ours) if fields.get('ending') == ev.ENDED_OK else None
        if opened is not None:
            said['open'] = opened
        return said

    def _chosen(self, row):
        """What a question's card says of the answer chosen and not yet sent: an option, or a role's model."""
        choices = self._choices.get(row.task_id) or {}
        choice = choices.get(row.fields.get('interruptId'))
        if isinstance(choice, dict):
            return role_chosen(choice, {host['id']: host.get('name') for host in self.context.directory.hosts})
        return chosen(choices, row.fields.get('interruptId'), row.fields.get('options'))

    def _asked_labels(self, row, reader):
        """What the approval card shows of the call a question asks about: its tool's title, its host's name, and
        the call as the model wrote it (`{name, arguments}`)."""
        ours = row.fields.get('metadata') or {}
        name = ours.get('tool') if isinstance(ours.get('tool'), str) else None
        tool = self.context.directory.tool(name) if name else None
        host = ours.get('hostId') if isinstance(ours.get('hostId'), str) else None
        call_id = row.fields.get('toolCallId')
        item = reader.item(f'{row.task_id}/{rd.TOOL_CALL}:{call_id}') if call_id else None
        call = None if item is None else {'name': item.fields.get('name'),
                                           'arguments': item.fields.get('arguments')}
        hosts = {each['id']: each.get('name') or each['id'] for each in self.context.directory.hosts}
        return {'title': tool['title'] if tool else name, 'host': self._host_name(host) if host else None,
                'call': call, 'hosts': hosts}

    def _labels(self, row):
        if row.kind == tl.USER:
            return {'read': lambda artifact_id: read_image(self.engine, artifact_id), 'submit': self._submit}
        reader = self._reader_of(row)
        if reader is None:
            return None
        if row.kind == tl.STEP:
            name = row.fields.get('name') or ''
            head, _space, number = name.partition(' ')
            # The notes of the turn, its steps in every stretch, under its one heading.
            steps = [reader.item(found) for found in _same_steps(reader, row.id, row.fields)]
            notes = [note for note in (self._turn_note(step) for step in steps if step is not None) if note]
            said = {'note': '\n'.join(notes) or None}
            if head == TURN and number.isdigit():
                said['heading'] = _('Turn {0}').format(int(number))
            elif name == SUMMARY_STEP:
                said['heading'] = _('Summarising earlier work')
            return said
        if row.kind == tl.TOOL:
            return self._tool_labels(row)
        if row.kind == tl.INTERRUPT:
            said = {'ready': self._may_answer(row.task_id), 'note': self._note_of(row),
                    **self._chosen(row)}
            if executors(row.fields):
                said.update(self._asked_labels(row, reader))
            return said
        if row.kind != tl.ASSISTANT:
            return None
        target = (reader.root.fields.get('request') or {}).get('target') or {}
        host = target.get('hostName') or self._host_name(target.get('hostId'))
        return {'model': target.get('model'), 'host': host, 'format': None, 'show_stats': True,
                'error': reader.root.fields.get('error'), 'note': self._note_of(row)}

    # A step opened as a session of its own.

    def _opener(self, name, arguments, ours):
        """(the button's words, what it does) for a call whose request can be opened in a tab of its own: a
        `generate_text` as a chat, a `decide` as a decision, a `generate_image` as an image; None for any other."""
        prompt = arguments.get('prompt') if isinstance(arguments.get('prompt'), str) else None
        host_id = ours.get('host') if isinstance(ours.get('host'), str) else None
        model = ours.get('model') if isinstance(ours.get('model'), str) else None
        target = dict(host_id=host_id, model=model) if host_id and model else None
        if name == 'generate_text' and prompt:
            settings = dict(host_id=host_id, model=model) if target else {}
            return _('Open as Chat'), lambda: self._open_draft('chat', dict(text=prompt, settings=settings))
        if name == 'decide' and isinstance(arguments.get('state'), str) and isinstance(arguments.get('questions'), dict):
            try:
                questions = questions_from_decide(arguments['questions'])
            except (KeyError, TypeError, AttributeError):
                return None
            settings = dict(questions=questions, state_mode='text', **({'target': target} if target else {}))
            return _('Open as Decision'), lambda: self._open_draft('decision', dict(text=arguments['state'],
                                                                                    settings=settings))
        if name == 'generate_image' and prompt:
            given = arguments.get('options') if isinstance(arguments.get('options'), dict) else {}
            # Only settings of the image tab's, each a plain value: a bool is no count, nor any other setting.
            options = {key: value for key, value in given.items() if key in IMAGE_OPTIONS
                       and isinstance(value, (str, int, float)) and not isinstance(value, bool)}
            if isinstance(arguments.get('aspect_ratio'), str):
                options['aspect_ratio'] = arguments['aspect_ratio']
            count = arguments.get('count')
            if isinstance(count, int) and not isinstance(count, bool) and count > 0:
                options['n'] = count
            settings = dict(options=options, **({'target': target} if target else {}))
            return _('Open as Image'), lambda: self._open_draft('image', dict(text=prompt, settings=settings))
        return None

    def _open_draft(self, mode, values):
        """A new tab of `mode` holding a draft made of what a call asked: nothing is sent, and no run is written."""
        window = self.get_root()
        if window is None or not hasattr(window, '_add_tab'):
            return None
        draft = dict(values, images=[], id=str(uuid.uuid4()), mode=mode, revision=0)
        if mode == 'chat':
            from .chat_view import ChatTab
            tab = ChatTab(self.context, self.engine, draft=draft)
        elif mode == 'decision':
            from .decision_view import DecisionTab
            tab = DecisionTab(self.context, self.engine, draft=draft)
        else:
            from .image_view import ImageTab
            tab = ImageTab(self.context, self.engine, draft=draft)
        return window._add_tab(tab)

    # The controls.

    def _changed(self):
        if self._disposed:
            return
        reader = None if self.loading else self._newest()
        status = self._status(reader) if reader is not None else None
        sending = self.sending is not None
        running, waiting = status == 'running', status in ('waiting', 'paused')
        self.notice.set_text(self.error)
        self.notice.set_visible(bool(self.error))
        editing = not self.loading and not self.closing
        self.editor.set_sensitive(editing)
        reading = self._tools_reading or self._default_reading
        self.picker.set_sensitive(not sending and not self._tools_reading)
        self.tools_list.set_sensitive(not sending and not self.tools_unread())
        self._label_tools()
        self.run_button.set_sensitive(editing and not sending and not running and not waiting and not reading
                                      and self._unanswered is None and self._ready())
        self.stop_button.set_visible(sending or running or waiting)
        self.stop_button.set_sensitive(not self._stopping)
        self.discard_button.set_sensitive(not sending)
        self.steer_box.set_visible(running)
        self.steer_box.set_sensitive(not self._stopping)
        self.controls.set_visible(running or status == 'paused')
        self.pause_button.set_visible(running)
        self.pause_button.set_sensitive(not self._pausing and not self._stopping)
        self.continue_button.set_visible(status == 'paused')
        self.continue_button.set_sensitive(reader is not None and self._may_answer(reader.task_id))
        words = {'paused': _('Paused'), 'waiting': _('Waiting for an answer'), 'stopped': _('Stopped'),
                 'complete': _('Complete'), 'failed': _('Failed'), 'interrupted': _('Interrupted')}
        text = _('Starting…') if sending else words.get(status or '', '')
        if running:
            text = _('Working…')
            if self._pausing:
                text = _('Pausing after this turn…')
        if self._stopping and (running or waiting):
            text = _('Stopping…')
        elif reader is not None and not sending and not running:
            # A run that ended before anything was drawn to stand under (a first request too large to send).
            unplaced = self._unplaced_note(reader)
            text = f'{text}\n{unplaced}' if text and unplaced else text or unplaced or ''
        self.progress.set_text(text)
        self.progress.set_visible(bool(text))
        said = spending_words(reader) if reader is not None else ''
        self.spending.set_text(said)
        self.spending.set_visible(bool(said))
        self._show_thinking()
        self.emit('request-changed')
        self._finish_close()

    def _show_thinking(self):
        """The Thinking switch, shown for a model whose details say it can think, as switched (off until then)."""
        self.thinking_row.set_visible(thinks(self.picker.input.selected_details()))
        showing, self._showing_thinking = self._showing_thinking, True
        self.thinking_switch.set_active(bool(self._thinking))
        self._showing_thinking = showing
        self.thinking_switch.set_sensitive(self.sending is None)

    def show_message(self, uid):
        """Bring a search hit, by its message's id, into view, once the page holding it is in."""
        session = self.timeline.session
        for task_id in (session.runs if session is not None else {}):
            if self.timeline.show_row(f'{task_id}/message:{uid}'):
                return
        if not self.timeline.complete:
            self._found = uid

    # Hosts, shutdown, and closing.

    def on_host_changed(self):
        self.update_hosts()

    def update_hosts(self):
        self.picker.panel.update_hosts()

    def rejoin(self):
        """Attached again after a lost connection: the runs cut off as they were followed are followed again."""
        if self._disposed or self.closing:
            return
        if self._unanswered is not None:
            self._find_unanswered()
        else:
            self.timeline.rejoin()

    def working_runs(self):
        reader = self._newest()
        return [reader.task_id] if reader is not None and self._status(reader) == 'running' else []

    def waiting_runs(self):
        reader = self._newest()
        return [reader.task_id] if reader is not None and self._status(reader) in ('waiting', 'paused') else []

    def prepare_shutdown(self, keep_runs=False):
        """Stop work and close dialogs so the application can quit; a run working is the engine's, which carries
        it on (`keep_runs`) or stops it, as the other tabs'."""
        self._shutting_down = True
        self.draft.flush()
        self.picker.close()
        if self.sending is not None:
            self.sending.cancel.cancel()
        self._changed()

    def cancel_shutdown(self):
        """The application stays open after all (Keep Open): a run working is the tab's again."""
        if self._shutting_down:
            self._shutting_down = False
            self._changed()

    def close_session(self, on_done, delete=False):
        """Close the tab. A run working is stopped, keeping what it said; the engine is asked first, since one that
        has come to wait or ended since the tab last read it stays as it is. One closed before it is read, or while
        it is sent, is stopped as it is found."""
        session = self.strategy.chat_id
        if not delete:
            reader = self._newest()
            if reader is not None and self._status(reader) == 'running':
                task_id = reader.task_id

                def stop_if_working():
                    if self.engine.get_task({'id': task_id, 'historyLength': 0})['status']['state'] in (
                            rec.SUBMITTED, rec.WORKING):
                        self.engine.cancel_task({'id': task_id})
                self._call(stop_if_working)
            elif self.loading and session:
                def stop_working():
                    for task in self.engine.list_tasks({'contextId': session, 'status': rec.WORKING})['tasks']:
                        try:
                            self.engine.cancel_task({'id': task['id']})
                        except Exception:
                            pass  # it ended first
                self._call(stop_working)
        self.closing, self._discard_on_close = True, delete
        self._close_callback = on_done
        if self._tools_heard is not None:
            self._tools_heard()
            self._tools_heard = None
        self.guards.close()
        self.role_pickers.close()
        self.prepare_shutdown()
        self._changed()

    def _finish_close(self):
        if self.closing and self.sending is None and self._close_callback and not self._close_saving:
            self._close_saving = True
            self.timeline.close()
            self.draft.close(discard=self._discard_on_close)

            def complete():
                callback, self._close_callback = self._close_callback, None
                self._disposed = True
                callback()
            self.draft.after(complete)  # once the draft's writes asked so far are stored
