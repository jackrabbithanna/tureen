"""The four texts an agent is given that a person may change (step 22, WP-431, `settings_registry.PLANNING_INSTRUCTIONS`
and those after it), each a section folded until it is opened (`WordsRow`): a session's own, in the Instructions panel of
an agent's tab (`SessionWords`, made and written by `session_guards`), and those for every agent, in Preferences
(`own_instructions.AgentWords`).

Folded, a section says when its text is sent, and whether there is one of its own here. Opened, it has the text in a field
of several lines and how many of the bytes it may have are used, as an error past them. While the field is empty a line
says whose text is used, with Start from the Default, which puts that text in the field to be changed. A text the
setting refuses (too long, a character that is not seen) stays in the field, with why under it.

`OwnWords` shows the person's own instructions for every agent under a session's four, to be read there, with a button that
opens Preferences where they are changed; `ProjectWords`, those the session took from its project, to be read."""
from gettext import gettext as _
from typing import Any, Callable, Optional

from gi.repository import Adw, Gtk, Pango

from ..settings_descriptors import SettingRefused, validate
from ..settings_registry import (DELEGATING_INSTRUCTIONS, LATER_TASK_INSTRUCTIONS, OWN_INSTRUCTIONS_BYTES,
                                 PLANNING_INSTRUCTIONS, SUMMARY_INSTRUCTIONS)
from .setting_rows import FocusLeft
from .timeline import plain, visible_line

# Each text's title and, in a few words, when it is sent, in the order the sections stand.
SECTIONS: dict = {
    PLANNING_INSTRUCTIONS: (lambda: _('Planning'), lambda: _('Sent while Plan first is on and no plan is approved')),
    DELEGATING_INSTRUCTIONS: (lambda: _('Delegating'), lambda: _('Sent to an agent that may start sub-agents')),
    LATER_TASK_INSTRUCTIONS: (lambda: _('A Later Task'), lambda: _('Sent with the plan document as a later run begins')),
    SUMMARY_INSTRUCTIONS: (lambda: _('Summarising'), lambda: _('Sent to the model that writes a compact’s summary')),
}
# The heights of a text's field and of the person's own instructions, about eight lines, in pixels.
WORDS_HEIGHT = 160
# The window's action that opens Preferences at Your Instructions (`window.show_own_instructions`).
OPEN_OWN_INSTRUCTIONS = 'win.own_instructions'


def text_field(name: str, height: int) -> tuple:
    """A field of several lines called `name`, and the frame `height` pixels high it scrolls in."""
    field = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR, accepts_tab=False, top_margin=6, bottom_margin=6,
                         left_margin=6, right_margin=6)
    field.update_property([Gtk.AccessibleProperty.LABEL], [name])
    return field, Gtk.ScrolledWindow(child=field, height_request=height, css_classes=['editor-frame'],
                                     hscrollbar_policy=Gtk.PolicyType.NEVER)


def field_text(field: Gtk.TextView) -> str:
    buffer = field.get_buffer()
    return buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), False).replace('\r\n', '\n')


def default_line(words: Gtk.Label, button: Gtk.Button) -> Adw.WrapBox:
    """The line under an empty field, whose text is used and Start from the Default: the button under the words where the
    page is narrow."""
    line = Adw.WrapBox(child_spacing=12, line_spacing=6)
    line.append(words)
    line.append(button)
    return line


def _own(text: Any) -> str:
    """A stored text as its field shows it: nothing for none, or for white space alone."""
    return text.replace('\r\n', '\n') if isinstance(text, str) and text.strip() else ''


class WordsRow:
    """One of the four (see the module). `row` is the section, `field` its text, `count`, `line` and `notice` what stands under
    it. `stored` is the text of its own here as last told, '' for none and None until told; `below`, the one used without
    it. `mark` says in the folded section that there is one of its own."""

    def __init__(self, descriptor, mark: str) -> None:
        title, sent = SECTIONS[descriptor.key]
        self.descriptor, self._sent_words, self._mark = descriptor, sent(), mark
        self.stored: Optional[str] = None
        self.below = ''
        self.field, frame = text_field(descriptor.label(), WORDS_HEIGHT)
        self.field.get_buffer().connect('changed', lambda *_args: self._changed())
        self.count = Gtk.Label(xalign=0, hexpand=True, wrap=True, css_classes=['dim-label', 'caption'])
        self.foot = Gtk.Box(spacing=12)
        self.foot.append(self.count)
        self.whose = Gtk.Label(wrap=True, xalign=0, css_classes=['dim-label'])
        self.from_default = Gtk.Button(label=_('Start from the Default'), valign=Gtk.Align.CENTER)
        self.from_default.connect('clicked', lambda *_args: self.start_from_default())
        self.line = default_line(self.whose, self.from_default)
        self.notice = Gtk.Label(wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, xalign=0, visible=False,
                                css_classes=['error'])
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_top=12, margin_bottom=12, margin_start=12,
                      margin_end=12)
        for widget in (frame, self.foot, self.line, self.notice):
            box.append(widget)
        self.row = Adw.ExpanderRow(title=title(), subtitle=self._sent_words, use_markup=False)
        self.row.add_row(Gtk.ListBoxRow(child=box, activatable=False, selectable=False, focusable=False))
        self.field.set_sensitive(False)
        self._changed()

    def text(self) -> str:
        return field_text(self.field)

    def value(self) -> str:
        """The text as it is kept: '' for white space alone."""
        return _own(self.text())

    def say(self, words: str) -> None:
        """Why the text was refused, or nothing."""
        self.notice.set_text(plain(words))
        self.notice.set_visible(bool(words))

    def show(self, own: Any, below: str, everyone: bool, keep: bool = False) -> None:
        """What is stored: `own`, the text of its own here, if any; `below`, the text used without one, that for every agent
        in Preferences with `everyone`, else Tureen's. `keep`, the field left as it is typed."""
        self.stored, self.below = _own(own), below
        if not keep and self.text() != self.stored:
            self.field.get_buffer().set_text(self.stored)
        self.whose.set_text(_('Left empty, the text set for every agent in Preferences is used.') if everyone else
                            _('Left empty, Tureen’s own text is used.'))
        self.row.set_subtitle(' · '.join([self._sent_words, *([self._mark] if self.stored else [])]))
        self.field.set_sensitive(True)
        self._changed()

    def _changed(self) -> None:
        text = self.text()
        used = len(text.encode('utf-8'))
        self.count.set_text(_('{0} of {1} bytes used').format(f'{used:,}', f'{OWN_INSTRUCTIONS_BYTES:,}'))
        self.count.set_css_classes(['error' if used > OWN_INSTRUCTIONS_BYTES else 'dim-label', 'caption'])
        self.line.set_visible(not text.strip())
        self.from_default.set_sensitive(self.stored is not None)

    def start_from_default(self) -> None:
        """The text in force put in the empty field, as an edit, the keyboard's focus with it."""
        buffer = self.field.get_buffer()
        buffer.set_text(self.below)
        buffer.place_cursor(buffer.get_start_iter())
        self.field.grab_focus()


class SessionWords(WordsRow):
    """A session's own text of one of the four, written by `write` (None: taken away) as the field is left and as its
    owner closes it, as a settings row is (`setting_rows`, WP-425): left is the keyboard's focus gone elsewhere, or the
    field out of view with its section, its panel or its tab. A text the setting refuses is not written."""

    def __init__(self, descriptor, write: Callable[[Optional[str]], None]) -> None:
        super().__init__(descriptor, _('This session’s own'))
        self._write = write
        self._sent: Optional[str] = None  # asked to be written and not told since
        self.closed = False
        self._focus = FocusLeft(self.field, self.flush)
        self.field.connect('unmap', lambda *_args: self.flush())

    def _waiting(self) -> bool:
        """Whether the field holds an edit not written."""
        return not self.closed and self.stored is not None \
            and self.value() != (self.stored if self._sent is None else self._sent)

    def flush(self, quiet: bool = False) -> None:
        """Write an edit that waits; `quiet`, with no word of one refused."""
        if not self._waiting():
            if self._sent is None and not self.closed:
                self.say('')  # the text refused is gone from the field
            return
        value = self.value()
        try:
            validate(self.descriptor, value, 'session')
        except SettingRefused as exc:
            if not quiet:
                self.say(str(exc))
            return
        self._sent = value
        self.say('')
        self._write(value or None)

    def refused(self, refusal: Any) -> None:
        """The write was refused: said, the text kept in the field to be written again as it is left."""
        if not self.closed:
            self._sent = None
            self.say(str(refusal))

    def refresh(self, own: Any, below: str, everyone: bool) -> None:
        """What is stored, as told after a write, here or anywhere else (`show`). An edit that waits stays; one refused gives
        way to another text."""
        if self.closed:
            return
        keep = self._waiting() and (self._focus.inside or not self.notice.get_visible() or _own(own) == self.stored)
        self._sent = None
        if not keep:
            self.say('')
        self.show(own, below, everyone, keep)

    def close(self, discard: bool = False) -> None:
        """Done with: an edit that waits is written, or dropped with `discard`."""
        if not discard:
            self.flush(quiet=True)
        self.closed = True
        self._focus.stop()


class OwnWords(Gtk.Box):
    """Your Instructions, to be read (see the module): `words` the text, `open` the button to Preferences."""

    def __init__(self) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.append(Gtk.Label(label=_('Your Instructions'), xalign=0, wrap=True, css_classes=['heading'],
                              accessible_role=Gtk.AccessibleRole.HEADING))
        self.words = Gtk.Label(wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, xalign=0, yalign=0, selectable=True)
        self.append(Gtk.ScrolledWindow(child=self.words, hscrollbar_policy=Gtk.PolicyType.NEVER,
                                       propagate_natural_height=True, max_content_height=WORDS_HEIGHT))
        self.open = Gtk.Button(label=_('Open Preferences'), halign=Gtk.Align.START, action_name=OPEN_OWN_INSTRUCTIONS)
        self.append(self.open)

    def show_words(self, text: Any) -> None:
        self.words.set_text(_own(text) or _('None.'))


class ProjectWords(Gtk.Box):
    """The instructions the tab took from its project (`project_words`), to be read, with the project's name; away with none."""

    def __init__(self) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6, visible=False)
        self.append(Gtk.Label(label=_('Project Instructions'), xalign=0, wrap=True, css_classes=['heading'],
                              accessible_role=Gtk.AccessibleRole.HEADING))
        self.project = Gtk.Label(wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, xalign=0, css_classes=['dim-label'])
        self.append(self.project)
        self.words = Gtk.Label(wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, xalign=0, yalign=0, selectable=True)
        self.append(Gtk.ScrolledWindow(child=self.words, hscrollbar_policy=Gtk.PolicyType.NEVER,
                                       propagate_natural_height=True, max_content_height=WORDS_HEIGHT))

    def show_words(self, given: Any) -> None:
        """`{project, text}`, or None."""
        self.set_visible(given is not None)
        if given is not None:
            self.project.set_text(_('Taken from {project} as this session began').format(project=visible_line(given['project'])))
            self.words.set_text(_own(given['text']))


__all__ = ['OPEN_OWN_INSTRUCTIONS', 'OwnWords', 'ProjectWords', 'SECTIONS', 'SessionWords', 'WORDS_HEIGHT', 'WordsRow', 'default_line',
           'field_text', 'text_field']
