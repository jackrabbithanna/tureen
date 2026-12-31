"""The card of several calls of one outside tool that are answered together (WP-461, step 24): the calls of one reply, in the
Agents tab and the Activity window (`approval_card.ApprovalRow`, on the row of the group's first question; the others have
none, `answering.follows`). The tool and its server are said once; then a line for each call with what it is for
(`asked_together.call_words`), what was put into it for handles, its arguments behind an arrow and a No of its own, which
refuses that call alone and is pressed again to take it back. The list scrolls within the card past `LIST_HEIGHT`, so that
the answers under it stay near. The answers are the ones each question offers, Allow Once as "Allow These N", the calls not
refused, and No as "No to All".

`draw(fields, said)` with the first question's fields and what the owner says of it (`Answering.labels`): `group`, a dict for
each call (`interruptId`, `fields`, `call`, `refused`), and `title`, `ready`, `offer`, `choice` and `chosen` as
`approval_card.ApprovalCard` is told them. `answer(interrupt_id, payload)` is told of a press: a No, `{'refuse': bool}`; an
answer, `{'optionId', 'together': True}`. What is refused is the owner's to keep, as a row's widgets draw other rows too.

Every text of a server's or a model's is plain text, cleaned."""
from functools import partial
from gettext import gettext as _
from typing import Any, Callable, List, Optional

from gi.repository import Gtk

from ..asked_together import call_words, group_words, option_words
from ..engine import reader as rd
from . import timeline as tl
from .approval_card import (Option, expires_words, fact_lines, option_button, options_of, project_lines,
                            settings_button)
from .timeline import plain

# The most the list of calls is high before it scrolls: about six calls whose arguments are folded.
LIST_HEIGHT = 280


class CallLine(Gtk.Box):
    """One call of a group: see the module. `refuse(refused)` is told of its No."""

    def __init__(self, refuse: Callable[[bool], None], opens: Callable[[str, str], None]) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        top = Gtk.Box(spacing=8)
        self.words = tl._label(hexpand=True)
        self.no = Gtk.ToggleButton(label=_('No'), valign=Gtk.Align.START)
        self._toggled = self.no.connect('toggled', lambda button: refuse(button.get_active()))
        top.append(self.words)
        top.append(self.no)
        self.put_in = tl.PutIn(opens)
        self.arguments = Gtk.Expander(label=_('Arguments'))
        self.arguments.connect('notify::expanded', lambda *_args: self._show_arguments())
        self.answered = tl._label(css_classes=['dim-label'], visible=False)
        self._whole = ''
        for widget in (top, self.put_in, self.arguments, self.answered):
            self.append(widget)

    def _show_arguments(self) -> None:
        """The arguments whole, made when they are first opened."""
        if self.arguments.get_expanded() and self.arguments.get_child() is None:
            shown = tl._text(self._whole)
            (shown.preview if isinstance(shown, tl.LongText) else shown).add_css_class('monospace')
            self.arguments.set_child(shown)

    def draw(self, number: int, each: dict, ready: bool, offer: bool) -> None:
        fields = each['fields']
        facts = fields.get('metadata') or {}
        words = plain(call_words(facts))
        self.words.set_text(f'{number}. {words}')
        self.no.handler_block(self._toggled)  # drawn, not pressed
        self.no.set_active(bool(each.get('refused')))
        self.no.handler_unblock(self._toggled)
        self.no.set_sensitive(ready)
        self.no.set_visible(offer)
        self.no.update_property([Gtk.AccessibleProperty.LABEL], [f'{_("No")}: {words}'])
        self.put_in.draw(facts)
        whole = tl.arguments_text((each.get('call') or {}).get('arguments') or '')[1]
        if whole != self._whole:
            self._whole = whole
            self.arguments.set_child(None)
            self._show_arguments()
        self.arguments.set_visible(bool(whole))
        waiting = fields.get('state') == rd.OPEN and not fields.get('ended')
        self.answered.set_text('' if waiting else tl.answered_words(fields, fields.get('options') or []))
        self.answered.set_visible(not waiting)


class GroupCard(Gtk.Box):
    """See the module."""

    def __init__(self, answer: Callable[[str, dict], None], stop: Callable[[], None],
                 opens: Callable[[str, str], None]) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6, css_classes=['card', 'timeline-card'],
                         accessible_role=Gtk.AccessibleRole.GROUP)
        self._answer, self._stop, self._opens = answer, stop, opens
        top = Gtk.Box(spacing=12)
        self.title = tl._caption('', 'heading')
        self.title.set_hexpand(True)
        self.state = tl._caption('', 'dim-label')
        self.state.set_hexpand(False)
        top.append(self.title)
        top.append(self.state)
        self.message = tl._label()
        self.facts = tl._label(css_classes=['dim-label'])
        self.calls = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.scroller = Gtk.ScrolledWindow(child=self.calls, hscrollbar_policy=Gtk.PolicyType.NEVER,
                                           max_content_height=LIST_HEIGHT, propagate_natural_height=True)
        self.lines: List[CallLine] = []
        self.expires = tl._label(css_classes=['dim-label'])
        self.settings = settings_button(lambda: self._server)
        self._server: Optional[str] = None
        self.project = tl._label(css_classes=['dim-label'])
        self.actions = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, column_spacing=6, row_spacing=6,
                                   max_children_per_line=7, homogeneous=False)
        self.chosen = tl._label(css_classes=['dim-label'])
        for widget in (tl._caption(_('Approval needed'), 'caption-heading'), top, self.message, self.facts, self.scroller,
                       self.expires, self.settings, self.project, self.actions, self.chosen):
            self.append(widget)
        self.buttons: List[Gtk.Button] = []  # the answers, then Stop Run
        self.stop_button: Optional[Gtk.Button] = None
        self._offered: List[Option] = []
        self._ids: List[str] = []
        self._shown: Any = None

    def _let_go(self) -> None:
        """The keyboard's focus, where it is in this card, handed to nothing before widgets of it go (see
        `plan_comment_list.emptied`)."""
        root = self.get_root()
        focus = root.get_focus() if isinstance(root, Gtk.Window) else None
        if focus is not None and focus.is_ancestor(self):
            root.set_focus(None)

    def _pressed(self, option_id: str) -> None:
        for button in self.buttons:
            if button is not self.stop_button:
                button.set_sensitive(False)  # at once: one press answers
        self._answer(self._ids[0], {'optionId': option_id, 'together': True})

    def _refused(self, interrupt_id: str, refused: bool) -> None:
        self._answer(interrupt_id, {'refuse': refused})

    def _show_calls(self, group: List[dict]) -> None:
        ids = [each['interruptId'] for each in group]
        if ids == self._ids:
            return
        self._let_go()
        self._ids, self.lines = ids, []
        tl._clear(self.calls)
        for interrupt_id in ids:
            line = CallLine(partial(self._refused, interrupt_id), self._opens)
            self.calls.append(line)
            self.lines.append(line)
        self.scroller.get_vadjustment().set_value(0)

    def _show_actions(self, given: List[Option], waiting: bool) -> None:
        if (given, waiting) == self._shown:
            return
        self._let_go()
        self._shown = (given, waiting)
        self.actions.remove_all()
        self.buttons, self.stop_button, self._offered = [], None, given
        for option in given:
            button = option_button(option, large=True)
            button.connect('clicked', lambda _button, option_id=option.id: self._pressed(option_id))
            self.actions.append(button)
            self.buttons.append(button)
        if waiting:
            self.stop_button = Gtk.Button(label=_('Stop Run'))
            self.stop_button.connect('clicked', lambda *_args: self._stop())
            self.actions.append(self.stop_button)
            self.buttons.append(self.stop_button)
        self.actions.set_visible(bool(self.buttons))

    def draw(self, fields: dict, said: dict) -> None:
        group = said['group']
        facts = fields.get('metadata') or {}
        waiting = fields.get('state') == rd.OPEN and not fields.get('ended')
        offer = waiting and said.get('offer', True)
        ready = bool(said.get('ready'))
        title = plain(said.get('title') or facts.get('serverTool'))
        self.title.set_text(title)
        self.update_property([Gtk.AccessibleProperty.LABEL], [title])
        self.state.set_text(_('Waiting for approval') if waiting else '')
        agent = facts.get('agent')
        self.message.set_text(plain(group_words(len(group), title, str(facts.get('server') or facts.get('serverId')),
                                                agent.get('name') if isinstance(agent, dict) else None)))
        _show(self.facts, '\n'.join(fact_lines(fields, said.get('host'))))
        self._show_calls(group)
        for number, (line, each) in enumerate(zip(self.lines, group), 1):
            line.draw(number, each, ready, offer)
        _show(self.expires, expires_words(fields.get('expiresAt')) if waiting else None)
        self._server = facts.get('serverId')
        self.settings.set_visible(waiting)
        self._show_actions(options_of(fields.get('options')) if offer else [], waiting)
        left = sum(not each['refused'] for each in group)
        for button, option in zip(self.buttons, self._offered):
            button.set_label(option_words(option.id, option.name, left))
            button.set_sensitive(ready and (left > 0 or option.refuses))
            tl.mark(button, option.id == said.get('choice'))
        _show(self.project, '\n'.join(project_lines(fields)) if offer else None)
        _show(self.chosen, said.get('chosen') if waiting else None)


def _show(label: Gtk.Label, text: Optional[str]) -> None:
    label.set_text(text or '')
    label.set_visible(bool(text))
