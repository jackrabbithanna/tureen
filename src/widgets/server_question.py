"""An outside MCP server's question in a window (step 6, WP-159): a `tureen:elicitation` interrupt the executor put
when a server asked, during Tureen's call of one of its tools, to have a form filled in (`tools.questions`). It is
drawn on a card of its own (`ServerQuestionCard`), in the Agents tab and the Activity window (`approval_card.
ApprovalRow`) and in a chat (`chat_view.SearchQuestionRow`), and is never drawn as Tureen's own question: the card
is headed by the server's name, says Tureen's words (which server asks, during which tool), then the server's words
as outside text, cleaned (`timeline.plain`), under a heading saying whose they are.

The form is the server's schema, as the executor accepted it: a field for each property, by its kind (text, a
whole number or a number, a switch, one choice of a list, any of a list), its title and description said, required
ones marked, defaults filled in. A field that is not required is sent only when set: a choice has "None", and a
number or a switch has **Leave empty**, checked until the field is changed (or while it has no default). A required
choice with no default starts at "None" too, which does not fit until a choice is made. **Send** checks what was filled in against the schema and answers `{action: accept,
content}`; what does not fit is said, and nothing is sent. **Decline** and **Cancel** answer with the action alone.
The answer is given through `answer(payload)`, which the owner keeps with the run's other answers until all are
given (`answering.Answering`, the chat's `_choose`)."""
from gettext import gettext as _
import json
from typing import Any, Callable, List, Optional

import jsonschema
from gi.repository import Gtk

from ..engine import events as ev
from ..engine import reader as rd
from . import timeline as tl
from .timeline import plain

ASKER = 'server'  # `tools.questions.ASKER`
KEY = 'elicitation'  # `tools.questions.KEY`
ACCEPT, DECLINE, CANCEL = 'accept', 'decline', 'cancel'
# The widest and narrowest a number field goes where its schema gives no bound.
NUMBER_MOST = 1e12


def server_question(fields: dict) -> bool:
    """Whether a question is an outside server's, put by the executor."""
    ours = fields.get('metadata') or {}
    return (fields.get('reason') == ev.ELICITATION and ours.get('asker') == ASKER
            and isinstance(ours.get(KEY), dict))


def asked(fields: dict) -> dict:
    """What the question keeps of its server's: `serverId`, `server`, `tool`, `words`, `requestedSchema`."""
    found = (fields.get('metadata') or {}).get(KEY)
    return found if isinstance(found, dict) else {}


def is_answer(payload: Any) -> bool:
    """Whether a card's payload is an answer to a server's question."""
    return isinstance(payload, dict) and payload.get('action') in (ACCEPT, DECLINE, CANCEL)


def action_words(action: Any) -> str:
    if action == ACCEPT:
        return _('Sent')
    if action == CANCEL:
        return _('Cancelled')
    return _('Declined')


def server_chosen(choice: dict) -> dict:
    """What the card says of an answer chosen and not yet sent (`choice`, the payload)."""
    return {'choice': choice.get('action'),
            'chosen': _('Chosen: {0}. Sent once every question here is answered.').format(
                action_words(choice.get('action')))}


def answered_words(fields: dict) -> str:
    """How a server's question that no longer waits ended, in words."""
    payload = fields.get('payload')
    if fields.get('state') != ev.RESOLVED or not is_answer(payload):
        return _('Not answered')
    return _('Answered: {0}').format(action_words((payload or {}).get('action')))


def misfit(content: dict, schema: dict) -> Optional[str]:
    """Why a form filled in does not fit its schema, in the validator's words; None when it fits."""
    try:
        error = next(jsonschema.Draft202012Validator(schema).iter_errors(content), None)
    except jsonschema.SchemaError as failed:
        return failed.message
    return None if error is None else error.message


def _choices(field: dict) -> list:
    """A choice field's (value, title), in the server's order; [] for any other."""
    if field.get('type') == 'array':
        items = field.get('items') or {}
        if 'anyOf' in items:
            return [(each.get('const'), each.get('title') or each.get('const')) for each in items['anyOf']]
        return [(value, value) for value in items.get('enum') or ()]
    if 'oneOf' in field:
        return [(each.get('const'), each.get('title') or each.get('const')) for each in field['oneOf']]
    if 'enum' in field:
        return list(zip(field['enum'], field.get('enumNames') or field['enum']))
    return []


class _Field:
    """One field of the form: its widget, and how its value is read (`value`: the value, or `_LEFT` when empty).
    `empty`: a number's or a switch's **Leave empty**, where the field is not required."""

    def __init__(self, name: str, field: dict, required: bool):
        self.name, self.field, self.required = name, field, required
        kind = field.get('type')
        self.choices = _choices(field)
        default = field.get('default')
        self.box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        title = plain(field.get('title') or name)
        label = tl._label(label=_('{0} (required)').format(title) if required else title)
        self.box.append(label)
        if field.get('description'):
            self.box.append(tl._label(label=plain(field['description']), css_classes=['dim-label']))
        self.widget: Gtk.Widget
        self.empty: Optional[Gtk.CheckButton] = None
        if kind == 'array':
            self.checks = [Gtk.CheckButton(label=plain(str(title)), active=isinstance(default, list)
                                           and value in default) for value, title in self.choices]
            self.widget = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            for check in self.checks:
                self.widget.append(check)
        elif self.choices:
            names = [plain(str(title)) for _value, title in self.choices]
            # "None" first where nothing need be chosen, and where nothing is chosen until the person chooses.
            values = [value for value, _title in self.choices]
            self.offset = 0 if required and default in values else 1
            self.widget = Gtk.DropDown.new_from_strings(([_('None')] if self.offset else []) + names)
            if default in values:
                self.widget.set_selected(values.index(default) + self.offset)
        elif kind == 'boolean':
            self.widget = Gtk.Switch(active=bool(default), halign=Gtk.Align.START)
            self._may_leave(required, default, 'notify::active')
        elif kind in ('integer', 'number'):
            low = field.get('minimum', -NUMBER_MOST)
            high = field.get('maximum', NUMBER_MOST)
            step = 1 if kind == 'integer' else 0.1
            self.widget = Gtk.SpinButton.new_with_range(low, high, step)
            self.widget.set_digits(0 if kind == 'integer' else 2)
            self.widget.set_value(default if isinstance(default, (int, float)) else max(low, min(0, high)))
            self._may_leave(required, default, 'value-changed')
        else:
            self.widget = Gtk.Entry(hexpand=True, text=default if isinstance(default, str) else '')
        self.widget.update_property([Gtk.AccessibleProperty.LABEL], [title])
        self.box.append(self.widget)
        if self.empty is not None:
            self.box.append(self.empty)

    def _may_leave(self, required: bool, default: Any, changed: str) -> None:
        """A field that is not required may be left empty: checked at first unless it has a default, and unchecked
        once the field is changed."""
        if required:
            return
        self.empty = Gtk.CheckButton(label=_('Leave empty'), active=default is None)
        self.widget.connect(changed, lambda *_args: self.empty.set_active(False) if self.empty is not None else None)

    def value(self) -> Any:
        if self.empty is not None and self.empty.get_active():
            return _LEFT
        kind = self.field.get('type')
        if kind == 'array':
            return [value for (value, _title), check in zip(self.choices, self.checks) if check.get_active()]
        if self.choices:
            picked = self.widget.get_selected() - self.offset
            return self.choices[picked][0] if 0 <= picked < len(self.choices) else _LEFT
        if kind == 'boolean':
            return self.widget.get_active()
        if kind == 'integer':
            return int(self.widget.get_value())
        if kind == 'number':
            return self.widget.get_value()
        text = self.widget.get_text()
        return text if text or self.required else _LEFT


_LEFT = object()


class ServerQuestionCard(Gtk.Box):
    """The card: see the module. `draw(fields, said)` with the question's fields and what the owner says of it:
    `ready` (its buttons may be pressed), `offer` (False: no answer is offered here), `choice` and `chosen` (an answer
    kept until the run's other questions have theirs), `title` (the tool's title, when Tureen knows it)."""

    def __init__(self, answer: Callable[[dict], None], stop: Optional[Callable[[], None]] = None) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6, css_classes=['card', 'timeline-card'],
                         accessible_role=Gtk.AccessibleRole.GROUP)
        self._answer, self._stop = answer, stop
        self.kind = tl._caption('', 'caption-heading')
        top = Gtk.Box(spacing=12)
        self.title = tl._caption('', 'heading')
        self.title.set_hexpand(True)
        self.state = tl._caption('', 'dim-label')
        top.append(self.title)
        top.append(self.state)
        self.message = tl._label()
        self.words_heading = tl._caption('', 'caption-heading')
        self.words = tl._label()
        self.form = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.wrong = tl._label(css_classes=['error'], visible=False)
        self.expires = tl._label(css_classes=['dim-label'])
        self.actions = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, column_spacing=6, row_spacing=6,
                                   max_children_per_line=4, homogeneous=False)
        self.chosen = tl._label(css_classes=['dim-label'])
        self.answered = tl._label(css_classes=['dim-label'])
        for widget in (self.kind, top, self.message, self.words_heading, self.words, self.form, self.wrong,
                       self.expires, self.actions, self.chosen, self.answered):
            self.append(widget)
        self.fields: List[_Field] = []
        self.buttons: List[Gtk.Button] = []
        self._actions: List[str] = []
        self._shown: Optional[tuple] = None
        self._schema: dict = {}

    def _pressed(self, action: str) -> None:
        payload: dict = {'action': action}
        if action == ACCEPT:
            content = {each.name: value for each in self.fields
                       for value in [each.value()] if value is not _LEFT}
            wrong = misfit(content, self._schema)
            if wrong is not None:
                self.wrong.set_text(_('This does not fit what the server asked for: {0}').format(plain(wrong)))
                self.wrong.set_visible(True)
                return
            payload['content'] = content
        self.wrong.set_visible(False)
        for button in self.buttons:
            if button.get_label() != _('Stop Run'):
                button.set_sensitive(False)  # at once: one press answers; the owner says when they may be pressed again
        self._answer(payload)

    def _build(self, schema: dict, offer: bool, waiting: bool) -> None:
        tl._clear(self.form)
        self.fields = []
        required = schema.get('required') or ()
        if offer:
            for name, field in (schema.get('properties') or {}).items():
                if isinstance(field, dict):
                    made = _Field(name, field, name in required)
                    self.fields.append(made)
                    self.form.append(made.box)
        self.form.set_visible(bool(self.fields))
        self.actions.remove_all()
        self.buttons, self._actions = [], []
        if offer:
            for action, label, classes in ((ACCEPT, _('Send'), ['suggested-action']), (DECLINE, _('Decline'), []),
                                           (CANCEL, _('Cancel'), [])):
                button = Gtk.Button(label=label, css_classes=classes)
                button.connect('clicked', lambda _button, action=action: self._pressed(action))
                self.actions.append(button)
                self.buttons.append(button)
                self._actions.append(action)
        if waiting and self._stop is not None:
            stop = Gtk.Button(label=_('Stop Run'))
            stop.connect('clicked', lambda *args: self._stop() if self._stop is not None else None)
            self.actions.append(stop)
            self.buttons.append(stop)

    def draw(self, fields: dict, said: Optional[dict] = None) -> None:
        said = said or {}
        found = asked(fields)
        server = plain(found.get('server') or found.get('serverId') or '')
        heading = _('Question from the MCP server {0}').format(server)
        self.kind.set_text(heading)
        title = plain(said.get('title') or found.get('tool') or '')
        self.title.set_text(title)
        self.title.set_visible(bool(title))
        self.update_property([Gtk.AccessibleProperty.LABEL], [heading])
        waiting = fields.get('state') == rd.OPEN and not fields.get('ended')
        self.state.set_text(_('Waiting for an answer') if waiting else '')
        message = plain(fields.get('message'))
        self.message.set_text(message)
        self.message.set_visible(bool(message))
        words = plain(found.get('words') or '')
        self.words_heading.set_text(_('The server’s words') if words else '')
        self.words_heading.set_visible(bool(words))
        self.words.set_text(words)
        self.words.set_visible(bool(words))
        schema = found.get('requestedSchema')
        self._schema = schema if isinstance(schema, dict) else {}
        offer = waiting and said.get('offer', True)
        key = (fields.get('interruptId'), waiting, offer, json.dumps(self._schema, sort_keys=True))
        if key != self._shown:
            self._shown = key
            self.wrong.set_visible(False)
            self._build(self._schema, offer, waiting)
        self.expires.set_text((tl_expires(fields.get('expiresAt')) or '') if waiting else '')
        self.expires.set_visible(bool(self.expires.get_text()))
        ready = bool(said.get('ready'))
        choice = said.get('choice') if waiting else None
        for button, action in zip(self.buttons, self._actions):
            button.set_sensitive(ready)
            tl.mark(button, action == choice)
        for each in self.fields:
            each.widget.set_sensitive(ready or not offer)
            if each.empty is not None:
                each.empty.set_sensitive(ready or not offer)
        self.actions.set_visible(bool(self.buttons))
        chosen = said.get('chosen') if waiting else None
        self.chosen.set_text(chosen or '')
        self.chosen.set_visible(bool(chosen))
        self.answered.set_text('' if waiting else answered_words(fields))
        self.answered.set_visible(not waiting)


def tl_expires(value) -> Optional[str]:
    from .approval_card import expires_words
    return expires_words(value)


__all__ = ['ServerQuestionCard', 'answered_words', 'asked', 'is_answer', 'server_chosen', 'server_question']
