"""The plan's question in a window (step 12, WP-285): a `tureen:question` an agent's run put as its answer ended
planning with Plan first on (`agent.plan_first`). It is drawn on a card of its own (`PlanQuestionCard`), in the Agents
tab and the Activity window (`approval_card.ApprovalRow`): the heading "Approve the plan?", with the version of the
plan document it asks about
(WP-331); where the model bound to the
role planner planned and another does the work, both named (`run_words.planned_by_words`, WP-289); the document, which the
owner reads by its number (`answering.Answering.document`), drawn as a reply is drawn and scrolled within the card's
bounds where it is long; the checklist as it stands under it, where there is one, drawn by the timeline's `PlanDrawing`;
**Open Plan** (WP-332), which opens the document at that version in the plan's window (`plan_window`); a field for words; and
the buttons **Approve**, **Send Back With Words** (which sends
the field's words) and **Stop**. Answered, the card says what was answered, with the words where there were any
(`timeline.answered_words`). A reader of the screen is told the heading, each step's status in words and each button.
Approve waits until the document is read; where it could not be, or the question names none, the beginning of the answer
the question carries is drawn in its place. An answer names the version the card showed.
The answer is given through `answer(payload)`, which the owner keeps with the run's other answers until all are
given."""
from gettext import gettext as _
from typing import Any, Callable, List, Optional

from gi.repository import Gtk

from .. import run_words
from ..engine import events as ev
from ..engine import reader as rd
from ..markdown_view import MarkdownView
from . import timeline as tl

KEY = 'planApproval'  # `agent.plan_first.KEY`
APPROVE, REVISE, STOP = 'plan_approve', 'plan_revise', 'plan_stop'  # `agent.plan_first`'s options
# The tallest the answer's text is drawn before it scrolls within the card, in pixels.
TEXT_HEIGHT = 320


def plan_question(fields: dict) -> bool:
    """Whether a question is an agent's run's plan's question."""
    return fields.get('reason') == ev.QUESTION and isinstance((fields.get('metadata') or {}).get(KEY), dict)


def asked(fields: dict) -> dict:
    """What the question keeps: `version`, the plan document's, `plan` (`{steps, explanation?}`), `answer`, `messageId`
    and `models` where the two models differ."""
    found = (fields.get('metadata') or {}).get(KEY)
    return found if isinstance(found, dict) else {}


def is_answer(payload: Any) -> bool:
    """Whether a card's payload is an answer to the plan's question."""
    return isinstance(payload, dict) and payload.get('optionId') in (APPROVE, REVISE, STOP)


class PlanQuestionCard(Gtk.Box):
    """The card: see the module. `draw(fields, said)` with the question's fields and what the owner says of it:
    `ready` (its buttons may be pressed), `offer` (False: no answer is offered here), `choice` and `chosen` (an answer
    kept until the run's other questions have theirs), `document` (the text of the version asked about) and `reading`
    (it is being read). `open_plan(version)` opens the plan's window at the version asked about."""

    def __init__(self, answer: Callable[[dict], None], open_plan: Optional[Callable[[int], Any]] = None) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8, css_classes=['card', 'timeline-card'],
                         accessible_role=Gtk.AccessibleRole.GROUP)
        self._answer = answer
        top = Gtk.Box(spacing=12)
        self.heading = tl._caption(_('Approve the plan?'), 'heading')
        self.heading.set_hexpand(True)
        self.state = tl._caption('', 'dim-label')
        top.append(self.heading)
        top.append(self.state)
        self.update_property([Gtk.AccessibleProperty.LABEL], [_('Approve the plan?')])
        self.models = tl._label(css_classes=['dim-label'])
        self.plan = tl.PlanDrawing(_('Plan'))
        self.view = MarkdownView()
        self.text = Gtk.ScrolledWindow(child=self.view, max_content_height=TEXT_HEIGHT, propagate_natural_height=True,
                                       hscrollbar_policy=Gtk.PolicyType.NEVER)
        # The document at full size, in the plan's window (WP-332).
        self.open = Gtk.Button(label=_('Open Plan'), halign=Gtk.Align.START)
        self.open.connect('clicked', lambda _button: open_plan(self.version)
                          if open_plan is not None and self.version is not None else None)
        self.words = Gtk.Entry(placeholder_text=_('What to change'), hexpand=True)
        self.words.update_property([Gtk.AccessibleProperty.LABEL], [_('What to change')])
        self.expires = tl._label(css_classes=['dim-label'])
        self.actions = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, column_spacing=6, row_spacing=6,
                                   max_children_per_line=3, homogeneous=False)
        self.buttons: List[Gtk.Button] = []
        self._ids: List[str] = []
        for option_id, label, classes in ((APPROVE, _('Approve'), ['suggested-action']),
                                          (REVISE, _('Send Back With Words'), []), (STOP, _('Stop'), [])):
            button = Gtk.Button(label=label, css_classes=classes)
            button.update_property([Gtk.AccessibleProperty.LABEL], [label])
            button.connect('clicked', lambda _button, option_id=option_id: self._pressed(option_id))
            self.actions.append(button)
            self.buttons.append(button)
            self._ids.append(option_id)
        self.chosen = tl._label(css_classes=['dim-label'])
        self.answered = tl._label(css_classes=['dim-label'])
        for widget in (top, self.models, self.text, self.open, self.plan, self.words, self.expires, self.actions,
                       self.chosen, self.answered):
            self.append(widget)
        self._shown: Optional[str] = None
        self.version: Optional[int] = None  # the one drawn

    def _pressed(self, option_id: str) -> None:
        payload: dict = {'optionId': option_id, **({'version': self.version} if self.version is not None else {})}
        if option_id == REVISE:
            words = self.words.get_text().strip()
            if words:
                payload['message'] = words
        for button in self.buttons:
            button.set_sensitive(False)  # at once: one press answers; the owner says when they may be pressed again
        self._answer(payload)

    def draw(self, fields: dict, said: Optional[dict] = None) -> None:
        said = said or {}
        found = asked(fields)
        version = found.get('version')
        self.version = version if type(version) is int else None
        self.open.set_visible(self.version is not None)
        # Translators: the heading of the card that asks for a plan's approval; {n} is the plan document's version.
        heading = (_('Approve the plan, version {n}?').format(n=self.version) if self.version is not None
                   else _('Approve the plan?'))
        self.heading.set_text(heading)
        self.update_property([Gtk.AccessibleProperty.LABEL], [heading])
        self.models.set_text(run_words.planned_by_words(found.get('models')))
        self.models.set_visible(bool(self.models.get_text()))
        plan = found.get('plan') if isinstance(found.get('plan'), dict) else {}
        self.plan.draw(plan)
        self.plan.set_visible(bool(run_words.plan_steps(plan)))
        reading = bool(said.get('reading'))
        given = '' if reading else said.get('document') or found.get('answer')
        text: str = given if isinstance(given, str) else ''
        if text != self._shown:
            self._shown = text
            self.view.update(text)
        self.text.set_visible(bool(text))
        waiting = fields.get('state') == rd.OPEN and not fields.get('ended')
        offer = waiting and said.get('offer', True)
        self.state.set_text(_('Waiting for an answer') if waiting else '')
        self.words.set_visible(offer)
        self.actions.set_visible(offer)
        ready = bool(said.get('ready'))
        choice = said.get('choice') if waiting else None
        choice = choice.get('optionId') if isinstance(choice, dict) else choice
        for button, option_id in zip(self.buttons, self._ids):
            button.set_sensitive(ready and not (reading and option_id == APPROVE))
            tl.mark(button, option_id == choice)
        self.words.set_sensitive(ready)
        from .approval_card import expires_words
        self.expires.set_text((expires_words(fields.get('expiresAt')) or '') if waiting else '')
        self.expires.set_visible(bool(self.expires.get_text()))
        chosen = said.get('chosen') if waiting else None
        self.chosen.set_text(chosen or '')
        self.chosen.set_visible(bool(chosen))
        self.answered.set_text('' if waiting else tl.answered_words(fields, fields.get('options') or []))
        self.answered.set_visible(not waiting)


__all__ = ['APPROVE', 'KEY', 'PlanQuestionCard', 'REVISE', 'STOP', 'TEXT_HEIGHT', 'asked', 'is_answer',
           'plan_question']
