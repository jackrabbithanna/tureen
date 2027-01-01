"""A text written where it stands (step 25, WP-469): a field that wraps, with Save and Cancel (`Writing`), for a task of a plan, its result and a new one; and who wrote or changed something, as a line that
names the session (`by_line`).

**Nothing that was written is lost.** What a save is refused with is said at the field, which stays with its text. Where what it is saved over was changed meanwhile, that stands there too, with who did
it, and another button offers to save all the same (`over`).

**That button is pressed once the person can have read it.** The focus goes to the field, where Ctrl+Enter saves no more, and a press that was under way as the refusal came does not count, nor does the
second of a double click: it would save over a text nobody saw."""
from gettext import gettext as _
from typing import Callable, Collection, Optional

from gi.repository import Adw, Gdk, Gtk, Pango

from ..run_words import when
from .other_sessions import SessionLine, SessionNames
from .plan_comment_list import handed_on
from .project_parts import describe, holds_focus
from .timeline import plain


def words_label(*classes: str, **more) -> Gtk.Label:
    return Gtk.Label(xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, visible=False, css_classes=list(classes), **more)


def said(label: Gtk.Label, words: str) -> None:
    if words != label.get_text():
        label.set_text(words)
    label.set_visible(bool(words))


class NamedLine(SessionLine):
    """A line on a session whose title is asked for again as it is told to have another (`Place.renamed`), and not only as the line comes into view."""

    def __init__(self, words: Callable[[Optional[str]], str], names: SessionNames, session_id: Optional[str]) -> None:
        super().__init__(words, names, session_id, ('caption', 'dim-label'))
        self.names, self.session_id = names, session_id

    def ask(self) -> None:
        if self.session_id is not None and self.get_mapped():
            self.names.ask(self.session_id, self._named)


def by_line(by: dict, names: SessionNames, elsewhere: bool = False) -> NamedLine:
    """Who did something and when, of an agent with its session and Show: `by` as `projectPlans/get` gives it. `elsewhere`: what the person did was in another window."""
    time = when(by['at'])

    def words(title: Optional[str]) -> str:
        if by['by'] == 'person':
            # Translators: under what a person or an agent wrote or changed in a plan: who, and when.
            return (_('By you in another window, {time}.') if elsewhere else _('By you, {time}.')).format(time=time)
        if by['by'] == 'copied':
            return _('From a session’s plan.')
        return _('By an agent, {time}.').format(time=time) if title is None else _('By an agent in “{session}”, {time}.').format(session=title, time=time)
    return NamedLine(words, names, by.get('contextId') if by['by'] == 'agent' else None)


class Place(Gtk.Box):
    """Where a line stands that is made anew when what it says is another."""

    def __init__(self) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, visible=False)
        self.of: object = None

    def show(self, of: object, make: Callable[[], Gtk.Widget], rest: Gtk.Widget) -> None:
        """Have the line of `of`, None for none; the keyboard's focus goes from one that goes to `rest`."""
        if of == self.of:
            return
        self.of = of
        before = self.get_first_child()
        if before is not None:
            handed_on(self, rest)
            self.remove(before)
        if of is not None:
            self.append(make())
        self.set_visible(of is not None)

    def renamed(self, session_ids: Collection[str]) -> None:
        """These sessions may have another title."""
        line = self.get_first_child()
        if isinstance(line, NamedLine) and line.session_id in session_ids:
            line.ask()


class Writing(Gtk.Box):
    """See the module. `label` says what is written, `of` which task it is of; `save(text)` is asked by Save and Ctrl+Enter, `given_up()` told of Cancel and Escape. `busy` while it is being saved."""

    def __init__(self, label: str, of: str, names: SessionNames, save: Callable[[str], None], given_up: Callable[[], None]) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6, visible=False, accessible_role=Gtk.AccessibleRole.GROUP)
        self.update_property([Gtk.AccessibleProperty.LABEL], [label])
        self._save, self._given_up, self._names = save, given_up, names
        self.busy = self._preedit = False
        self.began = ''  # what the field was opened with
        self._over = False  # what is there now is another's text, and Save All the Same is offered
        self._answers = 0  # what came back of a save, or began anew: a press that began before the last does not count
        self._press: Optional[tuple] = None  # the press under way: after how many answers it began, and whether it is the second of a double click
        self._pressed = 0  # when the pointer pressed one of the two last, as its events say it
        self.view = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR, accepts_tab=False, top_margin=6, bottom_margin=6, left_margin=6, right_margin=6)
        self.view.update_property([Gtk.AccessibleProperty.LABEL], [label])
        describe(self.view, of)
        self.view.connect('preedit-changed', lambda _view, text: setattr(self, '_preedit', bool(text)))
        self.keys = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        self.keys.connect('key-pressed', self._key_pressed)
        self.view.add_controller(self.keys)
        self.refused = words_label('error', accessible_role=Gtk.AccessibleRole.STATUS)  # read out as it comes
        self.now = words_label(selectable=True)
        self.by = Place()
        self.cancel = Gtk.Button(label=_('Cancel'))
        self.cancel.connect('clicked', lambda _button: self.give_up())
        self.save, self.anyway = self._saving(_('Save'), False), self._saving(_('Save All the Same'), True)
        for button in (self.cancel, self.save, self.anyway):
            describe(button, of)
        buttons = Adw.WrapBox(child_spacing=6, line_spacing=6, align=1.0)
        for button in (self.cancel, self.save, self.anyway):
            buttons.append(button)
        for child in (Gtk.Frame(child=Gtk.ScrolledWindow(child=self.view, min_content_height=72, max_content_height=240, propagate_natural_height=True,
                                                         hscrollbar_policy=Gtk.PolicyType.NEVER)), self.refused, self.now, self.by, buttons):
            self.append(child)
        self._clear()

    def _key_pressed(self, _keys: Gtk.EventControllerKey, key: int, _code: int, state: Gdk.ModifierType) -> bool:
        if self._preedit:
            return False
        if key in (Gdk.KEY_Return, Gdk.KEY_KP_Enter) and state & Gdk.ModifierType.CONTROL_MASK:
            if not self._over:
                self.press()
            return True
        if key == Gdk.KEY_Escape:
            self.give_up()
            return True
        return False

    def text(self) -> str:
        buffer = self.view.get_buffer()
        return buffer.get_text(*buffer.get_bounds(), True)

    @property
    def unsaved(self) -> bool:
        """Whether it is open and holds something else than it began with."""
        return self.get_visible() and self.text() != self.began

    def _saving(self, label: str, over: bool) -> Gtk.Button:
        """One of the two buttons that save, of which one is there at a time."""
        button = Gtk.Button(child=Gtk.Label(label=label, wrap=True, justify=Gtk.Justification.CENTER), css_classes=['suggested-action'])
        pointer = Gtk.GestureClick(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        pointer.connect('pressed', lambda pointer, *_args: self._begins(pointer.get_current_event_time()))
        button.add_controller(pointer)
        button.connect('activate', lambda _button: self._begins(None))  # by a key, a moment before it is clicked
        button.connect('clicked', lambda _button: self._clicked(over))
        return button

    def _begins(self, at: Optional[int]) -> None:
        """One of the two is being pressed, by the pointer `at` a time in milliseconds, or by a key."""
        double = at is not None and 0 < at - self._pressed <= Gtk.Settings.get_default().get_property('gtk-double-click-time')
        self._pressed = self._pressed if at is None else at
        self._press = self._answers, double

    def _clicked(self, over: bool) -> None:
        press, self._press = self._press, None
        if over == self._over and press in (None, (self._answers, False)):
            self.press()

    def open(self, text: str = '') -> None:
        """Begin with a text; one that is being written is gone on with."""
        if not self.get_visible():
            self.view.get_buffer().set_text(text)
            self.began = text
            self._clear()
            self.set_visible(True)
        self.view.grab_focus()

    def empty(self) -> None:
        """What was written is saved, and the next may be written."""
        self._set_busy(False)
        self.view.get_buffer().set_text('')
        self.began = ''
        self._clear()

    def close(self) -> None:
        """What was written is saved, or given up. The focus is the caller's to hand on, before."""
        self.set_visible(False)
        self.empty()

    def _clear(self) -> None:
        for label in (self.refused, self.now):
            said(label, '')
        self.by.show(None, Gtk.Label, self.view)
        self._answers += 1
        self._offer(False)

    def _offer(self, over: bool) -> None:
        self._over = over
        for button, wanted in ((self.save, not over), (self.anyway, over)):
            if not wanted:
                handed_on(button, self.view)
            button.set_visible(wanted)

    def _set_busy(self, busy: bool) -> None:
        self.busy = busy
        self.view.set_editable(not busy)  # its focus stays, as it would not if the field were switched off

    def press(self) -> None:
        if not self.busy:
            self._set_busy(True)
            self._save(self.text())

    def give_up(self) -> None:
        if not self.busy:
            self._given_up()

    def say(self, words: str) -> None:
        """It was not saved, and why."""
        self._set_busy(False)
        self._clear()
        said(self.refused, plain(words))

    def over(self, words: str, now: str, by: dict) -> None:
        """It was not saved, since what it is saved over was changed: why, what is there `now`, and who did it. Save All the Same saves over that."""
        self.say(words)
        said(self.now, now)
        self.by.show(tuple(sorted(by.items())), lambda: by_line(by, self._names, True), self.view)
        self._offer(True)
        if holds_focus(self):
            self.view.grab_focus()


__all__ = ['NamedLine', 'Place', 'Writing', 'by_line', 'said', 'words_label']
