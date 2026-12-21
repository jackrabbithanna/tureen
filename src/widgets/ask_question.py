"""The agent's questions in a window (step 12, WP-290): a `tureen:question` an agent's run put as its model called
`ask_user` (`agent.ask_user`). It is drawn on a card of its own (`AskQuestionCard`), in the Agents tab and the Activity
window (`approval_card.ApprovalRow`): the heading "Question"; each question's words, its options as a choice of one,
each option's line under its label and the recommended one marked "Recommended"; and under them a field for an answer in
words of the person's own. Words written win over an option picked: while the field holds words, the question's
options are not to be chosen, and a line under the field says the words are sent. **Send** is off until every
question has an option picked or words written; **Stop Run** stops the run. Answered, the card says each answer
(`run_words.answer_lines`). A reader of the screen is told each question, each option with its line, and which is
recommended. The answer is given through `answer(payload)` (`{answers: [{label} or {words}]}`), which the owner keeps
with the run's other answers until all are given."""
from gettext import gettext as _
from typing import Any, Callable, List, Optional

from gi.repository import Gtk, Pango

from .. import run_words
from ..engine import events as ev
from ..engine import reader as rd
from . import timeline as tl
from .timeline import plain

# The most characters of an answer in words of the person's own (`agent.ask_user.WORDS_CHARS`).
WORDS_CHARS = 2000


def ask_question(fields: dict) -> bool:
    """Whether a question is the agent's (`ask_user`)."""
    return fields.get('reason') == ev.QUESTION and run_words.asked_questions(fields.get('metadata')) is not None


def is_answer(payload: Any) -> bool:
    """Whether a card's payload is an answer to the agent's questions."""
    return isinstance(payload, dict) and isinstance(payload.get('answers'), list)


def answered_words(fields: dict) -> str:
    """How the agent's questions that no longer wait ended: each answer on a line of its own; else as any question's
    (`timeline.answered_words`)."""
    lines = run_words.answer_lines(run_words.asked_questions(fields.get('metadata')) or [], fields.get('payload')) \
        if fields.get('state') == ev.RESOLVED else []
    return plain('\n'.join(lines)) if lines else tl.answered_words(fields, [])


class _Asked:
    """One question on the card: its words, its options (a check button each, one group), and the field for words."""

    def __init__(self, asked: dict, changed: Callable[[], None]) -> None:
        self.box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, accessible_role=Gtk.AccessibleRole.GROUP)
        text = plain(asked.get('question') or '')
        self.box.update_property([Gtk.AccessibleProperty.LABEL], [text])
        self.box.append(tl._label(label=text, css_classes=['heading']))
        self.labels: List[str] = []
        self.buttons: List[Gtk.CheckButton] = []
        marked = asked.get('recommended')
        for index, option in enumerate(asked.get('options') or []):
            option = option if isinstance(option, dict) else {}
            label, line = plain(option.get('label') or ''), plain(option.get('description') or '')
            recommended = type(marked) is int and index == marked
            child = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            head = Gtk.Box(spacing=6)
            head.append(Gtk.Label(label=label, xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR))
            if recommended:
                head.append(tl._caption(_('Recommended'), 'accent'))
            child.append(head)
            if line:
                child.append(Gtk.Label(label=line, xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR,
                                       css_classes=['dim-label', 'caption']))
            button = Gtk.CheckButton(group=self.buttons[0] if self.buttons else None)
            button.set_child(child)
            said = _('{0}, recommended').format(label) if recommended else label
            button.update_property([Gtk.AccessibleProperty.LABEL, Gtk.AccessibleProperty.DESCRIPTION], [said, line])
            button.connect('toggled', lambda *_args: changed())
            self.box.append(button)
            self.buttons.append(button)
            self.labels.append(str(option.get('label') or ''))
        self.words = Gtk.Entry(placeholder_text=_('Or write your own answer'), hexpand=True,
                               max_length=WORDS_CHARS)
        self.words.update_property([Gtk.AccessibleProperty.LABEL], [_('Your own answer to: {0}').format(text)])
        self.words.connect('changed', lambda *_args: self._written(changed))
        self.sent = tl._label(label=_('Your words are sent in place of an option.'), css_classes=['dim-label', 'caption'])
        self.sent.set_visible(False)
        self.box.append(self.words)
        self.box.append(self.sent)

    def _written(self, changed: Callable[[], None]) -> None:
        words = bool(self.words.get_text().strip())
        for button in self.buttons:
            button.set_sensitive(not words)
        self.sent.set_visible(words)
        changed()

    def answer(self) -> Optional[dict]:
        """`{words}` where words are written, else `{label}` of the option picked; None for neither."""
        words = self.words.get_text().strip()
        if words:
            return {'words': words[:WORDS_CHARS]}
        picked = next((label for button, label in zip(self.buttons, self.labels) if button.get_active()), None)
        return {'label': picked} if picked is not None else None

    def set_ready(self, ready: bool) -> None:
        words = bool(self.words.get_text().strip())
        for button in self.buttons:
            button.set_sensitive(ready and not words)
        self.words.set_sensitive(ready)


class AskQuestionCard(Gtk.Box):
    """The card: see the module. `draw(fields, said)` with the question's fields and what the owner says of it:
    `ready` (its buttons may be pressed), `offer` (False: no answer is offered here) and `chosen` (an answer kept
    until the run's other questions have theirs)."""

    def __init__(self, answer: Callable[[dict], None], stop: Optional[Callable[[], None]] = None) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=12, css_classes=['card', 'timeline-card'],
                         accessible_role=Gtk.AccessibleRole.GROUP)
        self._answer, self._stop = answer, stop
        top = Gtk.Box(spacing=12)
        heading = tl._caption(_('Question'), 'heading')
        heading.set_hexpand(True)
        self.state = tl._caption('', 'dim-label')
        top.append(heading)
        top.append(self.state)
        self.update_property([Gtk.AccessibleProperty.LABEL], [_('Question')])
        self.form = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        self.expires = tl._label(css_classes=['dim-label'])
        self.actions = Gtk.Box(spacing=6)
        self.send = Gtk.Button(label=_('Send'), css_classes=['suggested-action'], sensitive=False)
        self.send.connect('clicked', lambda *_args: self._pressed())
        self.stop = Gtk.Button(label=_('Stop Run'))
        self.stop.connect('clicked', lambda *_args: self._stop() if self._stop is not None else None)
        self.actions.append(self.send)
        self.actions.append(self.stop)
        self.chosen = tl._label(css_classes=['dim-label'])
        self.answered = tl._label()
        for widget in (top, self.form, self.expires, self.actions, self.chosen, self.answered):
            self.append(widget)
        self.asked: List[_Asked] = []
        self._shown: Optional[tuple] = None
        self._ready = False

    def answers(self) -> Optional[list]:
        """Each question's answer as the card holds it now; None until every question has one."""
        made = [each.answer() for each in self.asked]
        return made if made and all(answer is not None for answer in made) else None

    def _changed(self) -> None:
        self.send.set_sensitive(self._ready and self.answers() is not None)

    def _pressed(self) -> None:
        made = self.answers()
        if made is None:
            return
        self.send.set_sensitive(False)  # at once: one press answers; the owner says when it may be pressed again
        self._answer({'answers': made})

    def draw(self, fields: dict, said: Optional[dict] = None) -> None:
        said = said or {}
        listed = run_words.asked_questions(fields.get('metadata')) or []
        waiting = fields.get('state') == rd.OPEN and not fields.get('ended')
        offer = waiting and said.get('offer', True)
        key = (fields.get('interruptId'), offer)
        if key != self._shown:
            self._shown = key
            tl._clear(self.form)
            self.asked = [_Asked(asked, self._changed) for asked in listed] if offer else []
            for each in self.asked:
                self.form.append(each.box)
        self.form.set_visible(bool(self.asked))
        self.state.set_text(_('Waiting for an answer') if waiting else '')
        from .approval_card import expires_words
        self.expires.set_text((expires_words(fields.get('expiresAt')) or '') if waiting else '')
        self.expires.set_visible(bool(self.expires.get_text()))
        self._ready = bool(said.get('ready'))
        for each in self.asked:
            each.set_ready(self._ready)
        self.actions.set_visible(waiting)
        self.send.set_visible(offer)
        self._changed()
        self.stop.set_visible(waiting and self._stop is not None)
        chosen = said.get('chosen') if waiting else None
        self.chosen.set_text(chosen or '')
        self.chosen.set_visible(bool(chosen))
        self.answered.set_text('' if waiting else answered_words(fields))
        self.answered.set_visible(not waiting)


__all__ = ['AskQuestionCard', 'WORDS_CHARS', 'answered_words', 'ask_question', 'is_answer']
