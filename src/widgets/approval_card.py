"""The approval card: a question of the executor's (an approval of a tool call, or a limit reached) put to a person,
in a large form and a small one that read the question the same way and say it in the same words.

- `ApprovalCard`, the large form, a widget of its own that needs only the question's fields (the reader's interrupt
  item), the call's name and arguments, and two callables: `answer(option_id)` and `stop()`. It shows what kind of
  question it is, the tool's title, the question, the facts the executor kept (the class of risk in words, the site,
  the model and its host, whether it is asked about every time), the arguments as they were written, read-only and
  pretty, when an answer is due, a button for each option offered (by its id and name, styled by its kind), and Stop
  Run for an approval. Once the question no longer waits: how it was answered, or that it was not, and no buttons.
- `ApprovalRow`, a timeline's row for `row_widgets[INTERRUPT]` (the Agents tab's):
  the executor's questions as the large card, any other (a pause) as the timeline's own row asks it.
- `CompactToolRow`, the small form, a timeline's row for `row_widgets[TOOL]` (the chat's): the call in one line, its
  approval's question and buttons on it.
- What both forms read: `executors(fields)`, `options_of(options)`, `option_button`, `fact_lines`, `expires_words`,
  `chosen` (a choice kept until the run's other questions have theirs) and the timeline's `answered_words`.

Every text from a model, a tool or another client is set as plain text, cleaned (`timeline.plain`): nothing in it is
markup, and nothing is opened.
"""
from gettext import gettext as _
import json
from dataclasses import dataclass
from typing import Callable, List, Optional

from gi.repository import GLib, Gtk

from ..engine import events as ev
from ..engine import reader as rd
from ..rule_words import risk_words
from . import timeline as tl
from .timeline import plain

# The mark the executor's questions carry under Tureen's key (`tools.executor.ASKER`).
EXECUTOR = 'executor'


def executors(fields: dict) -> bool:
    """Whether a question is the executor's: an approval of a call, or a limit of the run's."""
    return fields.get('reason') in (ev.APPROVAL, ev.LIMIT) and (fields.get('metadata') or {}).get(
        'asker') == EXECUTOR


@dataclass(frozen=True)
class Option:
    """One answer a question offers: its id, its name as the question gives it (cleaned), and its kind (ACP's)."""
    id: str
    name: str
    kind: str

    @property
    def refuses(self) -> bool:
        return self.kind.startswith('reject')


def options_of(given) -> List[Option]:
    """The options a question offers, in its order, as they are drawn."""
    return [Option(str(option.get('optionId') or ''), plain(option.get('name') or option.get('optionId')),
                   str(option.get('kind') or '')) for option in given or () if isinstance(option, dict)]


def option_button(option: Option, large: bool = False) -> Gtk.Button:
    """A button for an option: destructive for a refusal; on the large card, suggested for allowing once."""
    button = Gtk.Button(label=option.name)
    if option.refuses:
        button.add_css_class('destructive-action')
    elif large and option.kind == ev.ALLOW_ONCE:
        button.add_css_class('suggested-action')
    return button


def fact_lines(fields: dict, host: Optional[str] = None) -> List[str]:
    """What the executor kept of the call an approval asks about, a line each, in the terminal's words: its class of
    risk, the site it reaches, the model it asks and on which host (`host`, the host's name, else its id), and
    whether it is asked about every time. None for a limit."""
    if fields.get('reason') != ev.APPROVAL:
        return []
    ours = fields.get('metadata') or {}
    lines = []
    risk = fields.get('risk')
    if isinstance(risk, str) and risk:
        lines.append(_('Class: {0}').format(risk_words(risk) or plain(risk)))
    if ours.get('site'):
        lines.append(_('Address: {0}').format(plain(ours['site'])))
    if ours.get('model'):
        lines.append(_('Model: {0}').format(plain(ours['model'])))
    if ours.get('hostId'):
        lines.append(_('Host: {0}').format(plain(host or ours['hostId'])))
    if ours.get('alwaysAsk'):
        lines.append(_('Asked about every time: it can be allowed for this call only.'))
    return lines


def expires_words(value) -> Optional[str]:
    """When a question stops waiting (its `expiresAt`), as a time of day here; None when it names none that reads.
    Said once: nothing counts down."""
    if not isinstance(value, str) or not value:
        return None
    try:
        when = GLib.DateTime.new_from_iso8601(value, None)
    except (TypeError, GLib.Error):
        return None
    if when is None:
        return None
    return _('Answer by {0}').format(when.to_local().format('%X'))


def chosen(choices: Optional[dict], interrupt_id, options) -> dict:
    """The option chosen for a question and not yet sent (`choices`, by interrupt id), and the words its card says
    it with: a dict for the card's labels (`choice`, `chosen`), empty when none is."""
    option = (choices or {}).get(interrupt_id)
    if option is None:
        return {}
    name = next((each.get('name') for each in options or () if each.get('optionId') == option), option)
    return {'choice': option, 'chosen': _('Chosen: {0}. Sent once every question here is answered.').format(name)}


class ApprovalCard(Gtk.Box):
    """The large form: see the module. `draw(fields, call, said)` with the question's fields, the call's
    (`{name, arguments}`, or None for a limit) and what the owner says of it: `title` (the tool's), `host` (the
    host's name), `ready` (its buttons may be pressed), `choice` and `chosen` (an option kept until the run's other
    questions have theirs, marked, the other buttons left to change it). A press makes every answer insensitive at
    once, until the owner draws the card again saying it is ready."""

    def __init__(self, answer: Callable[[str], None], stop: Optional[Callable[[], None]] = None) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6, css_classes=['card', 'timeline-card'],
                         accessible_role=Gtk.AccessibleRole.GROUP)
        self._answer, self._stop = answer, stop
        self.kind = tl._caption('', 'caption-heading')
        top = Gtk.Box(spacing=12)
        self.title = tl._caption('', 'heading')
        self.title.set_hexpand(True)
        self.state = tl._caption('', 'dim-label')
        self.state.set_hexpand(False)
        top.append(self.title)
        top.append(self.state)
        self.message = tl._label()
        self.facts = tl._label(css_classes=['dim-label'])
        self.arguments_heading = tl._caption(_('Arguments'), 'caption-heading')
        self.arguments = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.expires = tl._label(css_classes=['dim-label'])
        self.actions = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, column_spacing=6, row_spacing=6,
                                   max_children_per_line=7, homogeneous=False)
        self.chosen = tl._label(css_classes=['dim-label'])
        self.answered = tl._label(css_classes=['dim-label'])
        for widget in (self.kind, top, self.message, self.facts, self.arguments_heading, self.arguments, self.expires,
                       self.actions, self.chosen, self.answered):
            self.append(widget)
        self.buttons: List[Gtk.Button] = []  # the answers, then Stop Run when offered
        self.stop_button: Optional[Gtk.Button] = None
        self._ids: List[str] = []
        self._shown: Optional[tuple] = None
        self._arguments: Optional[str] = None

    def _pressed(self, option_id: str) -> None:
        for button in self.buttons:
            if button is not self.stop_button:
                button.set_sensitive(False)  # at once: one press answers; the owner says when they may be pressed again
        self._answer(option_id)

    def _show_arguments(self, whole: str) -> None:
        if whole == self._arguments:
            return
        self._arguments = whole
        tl._clear(self.arguments)
        if not whole:
            return
        shown = tl._text(whole)  # a long text's start, the whole behind "Show more", never editable
        (shown.preview if isinstance(shown, tl.LongText) else shown).add_css_class('monospace')
        self.arguments.append(shown)

    @staticmethod
    def _show(widget: Gtk.Label, text: Optional[str]) -> None:
        widget.set_text(text or '')
        widget.set_visible(bool(text))

    def draw(self, fields: dict, call: Optional[dict] = None, said: Optional[dict] = None) -> None:
        said = said or {}
        limit = fields.get('reason') == ev.LIMIT
        waiting = fields.get('state') == rd.OPEN and not fields.get('ended')
        heading = _('Limit reached') if limit else _('Approval needed')
        self.kind.set_text(heading)
        ours = fields.get('metadata') or {}
        title = '' if limit else plain(said.get('title') or ours.get('tool') or (call or {}).get('name'))
        self._show(self.title, title)
        self.update_property([Gtk.AccessibleProperty.LABEL], [title or heading])
        self.state.set_text(_('Waiting for approval') if waiting and not limit else '')
        self._show(self.message, plain(fields.get('message')))
        self._show(self.facts, '\n'.join(fact_lines(fields, said.get('host'))))
        whole = tl.arguments_text((call or {}).get('arguments') or '')[1] if waiting and call else ''
        self._show_arguments(whole)
        self.arguments_heading.set_visible(bool(whole))
        self.arguments.set_visible(bool(whole))
        self._show(self.expires, expires_words(fields.get('expiresAt')) if waiting else None)
        given = fields.get('options') or []
        key = (waiting, limit, json.dumps(given))
        if key != self._shown:
            self._shown = key
            self.actions.remove_all()
            self.buttons, self._ids, self.stop_button = [], [], None
            for option in options_of(given) if waiting else ():
                button = option_button(option, large=True)
                button.connect('clicked', lambda _button, option_id=option.id: self._pressed(option_id))
                self.actions.append(button)
                self.buttons.append(button)
                self._ids.append(option.id)
            if waiting and not limit and self._stop is not None:
                self.stop_button = Gtk.Button(label=_('Stop Run'))
                self.stop_button.connect('clicked', lambda *args: self._stop() if self._stop is not None else None)
                self.actions.append(self.stop_button)
                self.buttons.append(self.stop_button)
        ready = bool(said.get('ready'))
        choice = said.get('choice') if waiting else None
        for button, option_id in zip(self.buttons, self._ids):
            button.set_sensitive(ready)
            tl.mark(button, option_id == choice)
        self.actions.set_visible(bool(self.buttons))
        self._show(self.chosen, said.get('chosen') if waiting else None)
        self._show(self.answered, None if waiting else tl.answered_words(fields, given))


class ApprovalRow(tl.InterruptRow):
    """A question in a timeline whose owner answers it (`answer` and `stop`): the executor's (`executors`) as the
    large card, any other (a pause) as the timeline's own row asks it, its answers pressable once the owner says it
    is `ready`, a choice marked. The owner's `labels` give `ready`, `choice`, `chosen`, `note` (a line under the
    row), and for an approval `title`, `host` and `call` (`{name, arguments}`)."""

    def __init__(self, timeline: tl.Timeline) -> None:
        super().__init__(timeline)
        self.large = ApprovalCard(lambda option_id: self._send({'optionId': option_id}), self._stop)
        self.append(self.large)

    def draw(self, fields):
        said = self.said()
        large = executors(fields)
        self.card.set_visible(not large)
        self.large.set_visible(large)
        if large:
            self.large.draw(fields, said.get('call'), said)
            self.footnote(said.get('note'))
            return
        super().draw(fields)
        waiting = fields.get('state') == rd.OPEN and not fields.get('ended')
        options = fields.get('options') or []
        answers = self.buttons[:-1] if waiting else []  # the last is Stop, always to be pressed
        for index, button in enumerate(answers):
            button.set_sensitive(bool(said.get('ready')))
            option = options[index] if index < len(options) else None
            tl.mark(button, option is not None and option.get('optionId') == said.get('choice'))
        self.footnote('\n'.join(text for text in (said.get('chosen') if waiting else None, said.get('note')) if text))


def tool_state(fields: dict, working: bool = False) -> str:
    """The word for how a call stands, as its compact card says it: from its state, how its result says it ended
    (`ending` and `code`), and whether its run is working now (`working`: a call with no result is running only
    then; else it waits, or was left open when its run ended)."""
    state, ended = fields.get('state'), fields.get('ended')
    if state == rd.CALL_ANSWERED:
        ending = fields.get('ending')
        code = ((fields.get('metadata') or {}).get(ev.TUREEN) or {}).get('code')
        if ending == ev.ENDED_ERROR:
            return _('Failed')
        if ending == ev.ENDED_CANCELLED:
            return _('Cancelled')
        if ending == ev.ENDED_INVALID:
            return _('Not run')
        if ending == ev.ENDED_REFUSED:
            if code == 'unanswered':
                return _('Not answered')
            return _('Not run') if code in ('rounds', 'ended', 'limit') else _('Refused')
        return _('Done')
    if ended:
        return tl._ended_word(ended)
    if state == rd.CALL_APPROVAL:
        return _('Waiting for approval')
    if state == rd.CALL_PENDING:
        return _('Awaiting manual tool results')
    return _('Running') if working else _('Waiting')


class CompactToolRow(tl.RowWidget):
    """A tool call in its small form, the small one of the approval card (`ApprovalCard`): one line with the tool's
    title, a spinner while it runs and the word for how it stands (`tool_state`); behind the line, opened as the
    person chooses and made only then, its arguments and its result. While it waits for approval: the question, the
    arguments in view (`arguments_text`: each value cut, the whole behind an arrow), and a button for each option
    offered (`options_of`, `option_button`), which answer through the timeline's `answer` signal and are all made
    insensitive at a press until the owner says they may be pressed again.

    What the owner's `labels` say of it: `title` (else the call's name), `working` (its run works now), `question`
    and `interruptId` (its approval), `options` (offered only while it can be answered here), `ready` (the buttons
    may be pressed), and, for a choice kept until the run's other questions have theirs, `choice` (the option
    marked, the others still there to change it) and `chosen` (words saying so); `note`, a line under the card.
    Every text is set as plain text, the model's and a server's cleaned (`plain`): nothing in them is markup, and
    nothing is opened."""
    KIND = tl.TOOL

    def __init__(self, timeline: tl.Timeline) -> None:
        super().__init__(timeline)
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, css_classes=['card', 'timeline-card'],
                       accessible_role=Gtk.AccessibleRole.GROUP)
        self.card = card
        self.line = Gtk.Box(spacing=8)
        self.spinner = Gtk.Spinner(visible=False)
        self.name = tl._caption('', 'heading')
        self.name.set_hexpand(True)
        self.state = tl._caption('', 'dim-label')
        self.state.set_hexpand(False)
        for widget in (self.spinner, self.name, self.state):
            self.line.append(widget)
        self.expander = Gtk.Expander(visible=False)
        self.expander.connect('notify::expanded', self._toggled)
        self.result = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.expander.set_child(self.result)
        self.question = tl._label(visible=False)
        # The arguments while it asks: their short form in view, the whole behind an arrow when it was cut.
        self.arguments = tl._label(css_classes=['monospace'], visible=False)
        self.whole = Gtk.Expander(label=_('Arguments'), visible=False)
        self.whole.set_child(tl._label(css_classes=['monospace']))
        self.actions = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, column_spacing=6, row_spacing=6,
                                   max_children_per_line=6, homogeneous=False, visible=False)
        self.chosen = tl._label(css_classes=['dim-label'], visible=False)
        for widget in (self.line, self.expander, self.question, self.arguments, self.whole, self.actions,
                       self.chosen):
            card.append(widget)
        self.append(card)
        self.buttons: List[Gtk.Button] = []
        self._ids: List[str] = []
        self._in_expander = False
        self._shown: Optional[tuple] = None
        self._result_key: Optional[tuple] = None

    def _place(self, expandable: bool) -> None:
        """The line alone, or the line as the expander's label when there is a result to open."""
        if expandable == self._in_expander:
            return
        self._in_expander = expandable
        if expandable:
            self.card.remove(self.line)
            self.expander.set_label_widget(self.line)
        else:
            self.expander.set_label_widget(None)
            self.card.prepend(self.line)
        self.expander.set_visible(expandable)

    def _toggled(self, expander, _spec):
        if self.row is None:
            return
        self.row.ui['expanded'] = expander.get_expanded()
        self._show_result(self.row.fields)

    def _show_result(self, fields):
        opened = self.expander.get_expanded() and fields.get('state') == rd.CALL_ANSWERED
        key = (self.row.id, fields.get('resultId'), opened)
        if key == self._result_key:
            return
        self._result_key = key
        tl._clear(self.result)
        if opened:  # made the first time it is opened: most never are
            _short, whole, _cut_off = tl.arguments_text(fields.get('arguments') or '')
            self.result.append(tl._caption(_('Arguments'), 'caption-heading'))
            self.result.append(tl._text(whole))
            self.result.append(tl._caption(_('Result'), 'caption-heading'))
            timeline = self.timeline
            render = (timeline.renderers.get(fields.get('name') or '') if timeline is not None else None) or tl.default_result
            self.result.append(render(fields))

    def _answer(self, option_id):
        for button in self.buttons:
            button.set_sensitive(False)  # at once: one press answers; the owner says when they may be pressed again
        timeline, row = self.timeline, self.row
        if timeline is not None and row is not None:
            timeline.emit('answer', row.task_id or '', self.said().get('interruptId') or '', {'optionId': option_id})

    def draw(self, fields):
        said = self.said()
        title = said.get('title') or fields.get('name') or ''
        self.name.set_text(title)
        self.card.update_property([Gtk.AccessibleProperty.LABEL], [title])
        working = bool(said.get('working'))
        word = tool_state(fields, working)
        self.state.set_text(word)
        running = working and fields.get('state') in (rd.CALL_OPEN, rd.CALL_ENDED) and not fields.get('ended')
        self.spinner.set_visible(running)
        self.spinner.set_spinning(running)
        answered = fields.get('state') == rd.CALL_ANSWERED
        self._place(answered)
        self.expander.set_expanded(answered and bool(self.row.ui.get('expanded')))
        self._show_result(fields)
        waiting = fields.get('state') == rd.CALL_APPROVAL and not fields.get('ended')
        question = plain(said.get('question')) if waiting else ''
        self.question.set_text(question)
        self.question.set_visible(bool(question))
        short, whole, cut_off = tl.arguments_text(fields.get('arguments') or '') if waiting else ('', '', False)
        self.arguments.set_text(short)
        self.arguments.set_visible(bool(short))
        self.whole.get_child().set_text(whole if cut_off else '')
        self.whole.set_visible(cut_off)
        options = said.get('options') if waiting else None
        key = (self.row.id, json.dumps(options))
        if key != self._shown:
            self._shown = key
            self.actions.remove_all()
            self.buttons, self._ids = [], []
            for option in options_of(options):
                button = option_button(option)
                button.connect('clicked', lambda _button, option_id=option.id: self._answer(option_id))
                self.actions.append(button)
                self.buttons.append(button)
                self._ids.append(option.id)
        ready = bool(said.get('ready'))
        choice = said.get('choice') if waiting else None
        for button, option_id in zip(self.buttons, self._ids):
            button.set_sensitive(ready)
            tl.mark(button, option_id == choice)
        self.actions.set_visible(bool(self.buttons))
        chosen = said.get('chosen') if waiting else None
        self.chosen.set_text(chosen or '')
        self.chosen.set_visible(bool(chosen))
        self.footnote(said.get('note'))
