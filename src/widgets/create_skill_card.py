"""The card for a skill the agent wrote (step 13, WP-312): an approval of `create_skill` (`agent.create_skill`), drawn on a card
of its own in the Agents tab and the Activity window (`approval_card.ApprovalRow`), since the person reads a whole skill before
they say yes.

From the top, in a part that scrolls past `PART_MOST`: the skill's name and description; what installing it would do
(`skills.words.written_lines`): that it is new, or which one it replaces and the files that differ, and the one elsewhere it
would hide; what the check found, under the line that the check says of no skill that it is safe; the addresses it names, as text;
`SKILL.md` whole and open; and each file, whole, behind its path. Under that part: the boxes the question carries (`TickBoxes`),
none of them ever ticked for the person; **Install**, or **Install Anyway** in the destructive style where the check has a
warning; **No**; and **Stop Run**.

The texts are the call's own arguments, which the question does not repeat, and `skills.making.skill_text` makes `SKILL.md` of
them as the install does. Where they are not whole, nothing can be installed from here. All of it is a model's: no markup, no
link, and every hidden character shown as its code point."""
from gettext import gettext as _
from typing import Any, Callable, List, Optional

from gi.repository import Gtk, Pango

from .. import run_words
from ..engine import events as ev
from ..engine import reader as rd
from ..hidden_text import visible, visible_line
from ..skills.making import runs, skill_text
from ..skills.words import check_words, written_changes, written_lines
from . import timeline as tl
from .json_view import code_view
from .skill_import import fact, finding_rows
from .timeline import plain
from .tool_switches import boxed

# The height of the part that is read, and of one text in it, before each scrolls, in pixels.
PART_MOST, TEXT_MOST = 560, 360


def written_question(fields: dict) -> bool:
    """Whether a question is the approval of a skill the agent wrote."""
    return fields.get('reason') == ev.APPROVAL and run_words.written_skill(fields.get('metadata')) is not None


def _wrapped(text: str, *classes: str) -> Gtk.Label:
    return Gtk.Label(label=text, xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, css_classes=list(classes))


class TickBoxes(Gtk.Box):
    """The boxes an approval carries (`run_words.boxes_of`), a tick box each with its words under it: none is ticked until the
    person ticks it. Made again only for another question."""

    def __init__(self) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6, visible=False)
        self.checks: dict = {}
        self._shown: Any = None

    def draw(self, question: Any, boxes: List[dict], ready: bool) -> None:
        key = (question, [box['id'] for box in boxes])
        if key != self._shown:
            self._shown = key
            tl._clear(self)
            self.checks = {}
            for box in boxes:
                words = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
                title, detail = visible_line(str(box.get('label') or box['id'])), visible_line(str(box.get('detail') or ''))
                words.append(_wrapped(title))
                if detail:
                    words.append(_wrapped(detail, 'dim-label', 'caption'))
                check = Gtk.CheckButton(child=words)
                check.update_property([Gtk.AccessibleProperty.LABEL, Gtk.AccessibleProperty.DESCRIPTION], [title, detail])
                self.checks[box['id']] = check
                self.append(check)
        for check in self.checks.values():
            check.set_sensitive(ready)
        self.set_visible(bool(self.checks))

    def ticked(self) -> List[str]:
        return [box for box, check in self.checks.items() if check.get_active()]

    def payload(self, option_id: str) -> dict:
        """The answer that gives an option: with the ids of the boxes ticked, where the question has boxes."""
        return {'optionId': option_id, **({'ticked': self.ticked()} if self.checks else {})}


class CreateSkillCard(Gtk.Box):
    """The card: see the module. `draw(fields, call, said)` as `approval_card.ApprovalCard`'s; `answer(payload)` is given
    `{optionId, ticked?}`."""

    def __init__(self, answer: Callable[[dict], None], stop: Optional[Callable[[], None]] = None) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6, css_classes=['card', 'timeline-card'],
                         accessible_role=Gtk.AccessibleRole.GROUP)
        self._answer, self._stop = answer, stop
        top = Gtk.Box(spacing=12)
        self.title = tl._caption(run_words.create_skill_title(), 'heading')
        self.title.set_hexpand(True)
        self.state = tl._caption('', 'dim-label')
        top.append(self.title)
        top.append(self.state)
        self.update_property([Gtk.AccessibleProperty.LABEL], [self.title.get_text()])
        self.message = tl._label()
        self.content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.part = Gtk.ScrolledWindow(child=self.content, hscrollbar_policy=Gtk.PolicyType.NEVER, visible=False,
                                       propagate_natural_height=True, max_content_height=PART_MOST)
        self.boxes = TickBoxes()
        self.expires = tl._label(css_classes=['dim-label'])
        self.actions = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, column_spacing=6, row_spacing=6,
                                   max_children_per_line=3, homogeneous=False)
        self.chosen = tl._label(css_classes=['dim-label'])
        self.answered = tl._label(css_classes=['dim-label'])
        for widget in (tl._caption(_('Approval needed'), 'caption-heading'), top, self.message, self.part, self.boxes,
                       self.expires, self.actions, self.chosen, self.answered):
            self.append(widget)
        self.buttons: dict = {}  # an option's id -> its button
        self.stop_button: Optional[Gtk.Button] = None
        self.texts: dict = {}  # a file's path, `SKILL.md` first -> its text's view, once it was opened
        self.files: List[Gtk.Expander] = []
        self._shown: Any = None
        self._whole = False

    # The skill.

    def _section(self, heading: str, *children: Gtk.Widget) -> None:
        section = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        section.append(_wrapped(heading, 'heading'))
        for child in children:
            section.append(child)
        self.content.append(section)

    @staticmethod
    def _list(name: str, rows: list) -> Gtk.ListBox:
        listed = boxed(name)
        for row in rows:
            listed.append(row)
        return listed

    def _text(self, name: str, text: str) -> Gtk.Widget:
        """A text whole, as it stands, read-only, in a fixed-width font."""
        view = code_view(language=None)
        view.set_direction(Gtk.TextDirection.LTR)
        view.set_monospace(True)
        view.update_property([Gtk.AccessibleProperty.LABEL], [visible_line(name)])
        view.get_buffer().set_text(visible(text))
        self.texts[name] = view
        return Gtk.ScrolledWindow(child=view, hscrollbar_policy=Gtk.PolicyType.NEVER, propagate_natural_height=True,
                                  max_content_height=TEXT_MOST, css_classes=['editor-frame'])

    def _file(self, file: dict) -> Gtk.Expander:
        """A file behind its path: its text is made as it is first opened."""
        path = file['path']
        said = visible_line(path)
        # Translators: {0} is the path of a file.
        title = _wrapped(_('{0}, may be run by its own path').format(said) if runs(file) else said)
        made = Gtk.Expander(label_widget=title)
        made.update_property([Gtk.AccessibleProperty.LABEL], [title.get_text()])

        def opened(*_args: Any) -> None:
            if made.get_expanded() and made.get_child() is None:
                made.set_child(self._text(path, file['text']))
        made.connect('notify::expanded', opened)
        self.files.append(made)
        return made

    def _show_skill(self, shown: dict, arguments: dict) -> None:
        name, description, body = (arguments.get(key) for key in ('name', 'description', 'body'))
        files = arguments.get('files') or []
        self._whole = all(isinstance(text, str) for text in (name, description, body)) and isinstance(files, list) and all(
            isinstance(file, dict) and isinstance(file.get('path'), str) and isinstance(file.get('text'), str) for file in files)
        if not self._whole:
            self.content.append(_wrapped(_('What the agent wrote cannot be shown here, so it cannot be installed from here.')))
            return
        self.content.append(_wrapped(visible_line(str(name)), 'title-4'))
        self.content.append(_wrapped(visible_line(str(description))))
        rows = [fact(title, *names) for title, names in written_changes(shown)]
        self._section(_('What Would Change'), *(_wrapped(visible_line(line)) for line in written_lines(shown)),
                      *([self._list(_('What Would Change'), rows)] if rows else []))
        self._section(_('What the Check Found'), _wrapped(check_words(), 'dim-label'),
                      self._list(_('What the Check Found'), finding_rows(shown['findings'], shown['moreFindings'])))
        addresses = [fact(each['file'], each['address']) for each in shown['addresses']]
        if shown['moreAddresses']:
            addresses.append(fact(_('and {0} more').format(shown['moreAddresses'])))
        if addresses:
            self._section(_('Addresses It Names'), self._list(_('Addresses It Names'), addresses))
        self._section('SKILL.md', self._text('SKILL.md', skill_text(str(name), str(description), str(body))))
        if files:
            self._section(_('Files'), *map(self._file, files))

    # The question.

    def _pressed(self, option_id: str) -> None:
        for button in self.buttons.values():
            button.set_sensitive(False)  # at once: one press answers; the owner says when they may be pressed again
        self._answer(self.boxes.payload(option_id))

    def _offer(self, options: list, warns: bool) -> None:
        self.actions.remove_all()
        self.buttons, self.stop_button = {}, None
        for option in options:
            allows = option.get('kind') == ev.ALLOW_ONCE
            words = (_('Install Anyway') if warns else _('Install')) if allows else plain(option.get('name'))
            button = Gtk.Button(label=words)
            if allows:
                button.add_css_class('destructive-action' if warns else 'suggested-action')
            button.connect('clicked', lambda _button, option_id=option['optionId']: self._pressed(option_id))
            self.buttons[option['optionId']] = button
            self.actions.append(button)
        if self._stop is not None:
            self.stop_button = Gtk.Button(label=_('Stop Run'))
            self.stop_button.connect('clicked', lambda *_args: self._stop() if self._stop is not None else None)
            self.actions.append(self.stop_button)

    def draw(self, fields: dict, call: Optional[dict] = None, said: Optional[dict] = None) -> None:
        from .approval_card import arguments_of, expires_words
        said = said or {}
        shown = run_words.written_skill(fields.get('metadata')) or {}
        waiting = fields.get('state') == rd.OPEN and not fields.get('ended')
        offer = waiting and said.get('offer', True)
        options = [option for option in fields.get('options') or () if isinstance(option, dict) and option.get('optionId')]
        key = (fields.get('interruptId'), waiting, offer, (call or {}).get('arguments'))
        if key != self._shown:
            self._shown = key
            tl._clear(self.content)
            self.texts, self.files, self._whole = {}, [], False
            self.actions.remove_all()
            self.buttons, self.stop_button = {}, None
            if waiting:
                self._show_skill(shown, arguments_of(call))
                self._offer(options if offer else [], any(each['level'] == 'warning' for each in shown['findings']))
        self.state.set_text(_('Waiting for approval') if waiting else '')
        self.message.set_text(visible_line(str(fields.get('message') or '')))
        self.part.set_visible(waiting)
        ready = bool(said.get('ready'))
        self.boxes.draw(fields.get('interruptId'),
                        run_words.boxes_of(fields.get('metadata')) if offer and self._whole else [], ready)
        kinds = {option['optionId']: option.get('kind') for option in options}
        for option_id, button in self.buttons.items():
            button.set_sensitive(ready and (self._whole or kinds.get(option_id) != ev.ALLOW_ONCE))
            tl.mark(button, option_id == said.get('choice'))
        self.actions.set_visible(waiting and bool(self.buttons or self.stop_button))
        self._line(self.expires, expires_words(fields.get('expiresAt')) if waiting else None)
        self._line(self.chosen, said.get('chosen') if waiting else None)
        self._line(self.answered, None if waiting else tl.answered_words(fields, options))

    @staticmethod
    def _line(label: Gtk.Label, text: Optional[str]) -> None:
        label.set_text(text or '')
        label.set_visible(bool(text))


__all__ = ['CreateSkillCard', 'TickBoxes', 'written_question']
