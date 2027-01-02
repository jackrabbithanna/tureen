"""The editor of a project plan's document (step 25, WP-471a), in the plan's window (`project_plan_window`): the text as Markdown, which the person writes by hand, and what stands over it.

**Two widgets,** which the window puts in their places: `page`, the text itself, in place of the document; and `head`, over the one and the other: **Edit | Preview,** **Link to a Plan…** (`plan_links`),
**Cancel** and **Save**, and under them what is to be said. The preview is the window's own way of drawing a version, of the text as it was when it was chosen.

**What is said,** each as long as it is so: that the text begins with a version that is not the newest, or that one was written since, and by whom; that another window wrote on the same text; how long
it is, once it is over `NEAR` of what a version may have; that it is not kept; why it was not saved; and in the preview which diagrams cannot be drawn, each a button that goes to it in the text.

**Save** writes the next version. Where the newest is another than the text was made from, **Save All the Same** stands in its place, which no shortcut presses, nor a press that began before that was
said (`writing_in_place.Presses`): both versions are kept. What is typed is kept with the plan meanwhile (`plan_keeping`), and a text that is as the version it was begun from is given up.

**The text** wraps, can be undone, and gives Tab away, as the way out of it. Its direction is that of each paragraph's own words. It is measured, and its headings read, on a worker, `LOOK_MS` after it was
typed; what follows the typing, the headings under Contents, is of the text as it was measured last."""
from functools import partial
from gettext import gettext as _, ngettext
import logging
import time
from typing import Any, Callable, List, Optional

from gi.repository import Adw, GLib, Gtk

from .. import plan_text
from ..agent.plan import cleaned
from ..engine.errors import ProjectPlanNotFoundError
from ..run_words import when
from .json_view import code_view
from .plan_comment_list import handed_on
from .plan_keeping import MOST_KEPT, Keeping, Text
from .plan_links import PlanLinkDialog
from .project_dialogs import refusal
from .project_parts import describe, holds_focus
from .timeline import plain, visible_line
from .writing_in_place import Presses, said, words_label

log = logging.getLogger(__name__)

# The most bytes of a version (`run_store.MOST_DOCUMENT_BYTES`, written out, since a window loads no store; a test holds them together).
MOST_BYTES = 256 * 1024
# From how many bytes on it is said how long the text is.
NEAR = MOST_BYTES * 3 // 4
# How long after it was typed the text is measured, in milliseconds.
LOOK_MS = 250
# The most characters of a fault that stand on its button.
FAULT_MOST = 160


def button(label: str, pressed: Optional[Callable[[], Any]] = None, *classes: str) -> Gtk.Button:
    made = Gtk.Button(child=Gtk.Label(label=label, wrap=True, justify=Gtk.Justification.CENTER), css_classes=list(classes), valign=Gtk.Align.CENTER)
    if pressed is not None:
        made.connect('clicked', lambda _button: pressed())
    return made


def since_words(version: int, author: str) -> str:
    """That a version was written since, and who wrote it."""
    return {
        # Translators: these three stand over the text a person is writing for a plan: another version of it was written meanwhile.
        'agent': _('Version {n} was written since, by an agent.'), 'person': _('Version {n} was written since, by you.')}.get(
            author, _('Version {n} was written since.')).format(n=version)


class Line(Gtk.Box):
    """Something that is said, read out as it comes, and what can be done about it."""

    def __init__(self, *buttons: Gtk.Widget) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6, visible=False)
        self.label = words_label(accessible_role=Gtk.AccessibleRole.STATUS)
        self.append(self.label)
        row = Adw.WrapBox(child_spacing=6, line_spacing=6)
        for each in buttons:
            row.append(each)
        self.append(row)

    def say(self, words: str, rest: Gtk.Widget) -> None:
        """Have these words, '' for the line to go; the keyboard's focus then goes to `rest`."""
        if not words:
            handed_on(self, rest)
        said(self.label, words)
        self.set_visible(bool(words))
        child = self.label.get_next_sibling().get_first_child()
        while child is not None:
            describe(child, words)
            child = child.get_next_sibling()


class PlanEditor:
    """See the module. `host` is the window. `text` is what it begins with, made from the version `made_from`, None for a plan with none; `base` the text of that version, None where the text was kept from
    before, and then `at` when that was; `newest` the row of the newest version, None for none."""

    def __init__(self, host: Any, keeping: Keeping, text: str, made_from: Optional[int], base: Optional[str], newest: Optional[dict], at: Any = None) -> None:
        self.host, self.keeping = host, keeping
        self.made_from, self.base = made_from, base
        self.began = text
        self.newest = newest
        self._opened_at = self._newest()
        self.busy = self.closed = False
        self.at: Any = at or time.time()  # when it was written on last
        self.looked: Optional[tuple] = None  # the text that was measured last, and `plan_text.Measured` of it
        self._look_source = self._looking = 0
        self._faults: List[tuple] = []
        self.presses = Presses()
        self._other: Optional[dict] = None  # the other window's text that is said to be there
        self._build()
        buffer = self.view.get_buffer()
        buffer.begin_irreversible_action()
        buffer.set_text(text)
        buffer.end_irreversible_action()
        buffer.place_cursor(buffer.get_start_iter())
        self._changed = buffer.connect('changed', lambda _buffer: self._typed())
        keeping.read, keeping.told = self._kept_as, self.draw
        self._look()
        self.draw()

    # The widgets.

    def _build(self) -> None:
        self.view = code_view(True, language='markdown')
        self.view.set_direction(Gtk.TextDirection.NONE)  # the text's own
        if hasattr(self.view, 'set_show_line_numbers'):
            self.view.set_show_line_numbers(False)
        self.view.set_monospace(True)
        self.view.set_accepts_tab(False)
        # Translators: the field in which a person writes the document of a plan, for a reader of the screen.
        self.view.update_property([Gtk.AccessibleProperty.LABEL], [_('Text of the plan, in Markdown')])
        self.page = Gtk.ScrolledWindow(child=self.view, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        # Translators: the two halves of a switch over a plan's text: writing it, and seeing it drawn.
        self.edit, self.preview = Gtk.ToggleButton(label=_('Edit'), active=True, can_shrink=True), Gtk.ToggleButton(label=_('Preview'), can_shrink=True)
        self.preview.set_group(self.edit)
        switch = Gtk.Box(css_classes=['linked'], homogeneous=True, valign=Gtk.Align.CENTER)
        for each in (self.edit, self.preview):
            switch.append(each)
        self._switching = self.edit.connect('toggled', lambda _button: self.host.edit() if self.edit.get_active() else self.host.preview())
        # Translators: a button: puts a link to another plan of the project, or to one of its headings, into the text.
        self.link = button(_('Link to a Plan…'), self.ask_link)
        self.cancel = button(_('Cancel'), self.host.cancel_editing)
        self.save, self.anyway = (Gtk.Button(child=Gtk.Label(label=label, wrap=True, justify=Gtk.Justification.CENTER), css_classes=['suggested-action'], valign=Gtk.Align.CENTER)
                                  for label in (_('Save'), _('Save All the Same')))
        for each, over in ((self.save, False), (self.anyway, True)):
            self.presses.watch(each, partial(self._pressed, over))
        tools = Adw.WrapBox(child_spacing=12, line_spacing=6)
        for each in (switch, self.link, self.cancel, self.save, self.anyway):
            tools.append(each)
        self.compare = button(_('Compare'), lambda: self.host.compare_with_newest())
        self.since = Line(self.compare)
        # Translators: two buttons where a text was written on in two windows: this window goes on with the other window's, or with its own.
        self.use_other, self.keep_this = button(_('Use the Other Text')), button(_('Keep This Text'))
        self.presses.watch(self.use_other, self._use_other)
        self.presses.watch(self.keep_this, self._keep_this)
        self.elsewhere = Line(self.use_other, self.keep_this)
        self.length = words_label('dim-label')
        self.over, self.unkept, self.refused = (words_label('error', accessible_role=Gtk.AccessibleRole.STATUS) for _each in range(3))
        self.faults = Line()
        self.fault_rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.faults.append(Gtk.ScrolledWindow(child=self.fault_rows, hscrollbar_policy=Gtk.PolicyType.NEVER, propagate_natural_height=True, max_content_height=160))
        self.head = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_start=12, margin_end=12, margin_bottom=6)
        for each in (tools, self.since, self.elsewhere, self.length, self.over, self.unkept, self.refused, self.faults):
            self.head.append(each)

    def rest(self) -> Gtk.Widget:
        """What the keyboard's focus goes to where what has it goes: never a button."""
        return self.view if self.view.get_mapped() else self.host.rest()

    # What it holds.

    def text(self) -> str:
        buffer = self.view.get_buffer()
        return buffer.get_text(*buffer.get_bounds(), True)

    @property
    def unsaved(self) -> bool:
        """Whether it is another text than the version it was made from has; so is one from before."""
        return self.base is None or self.text() != self.base

    @property
    def touched(self) -> bool:
        """Whether it is another than it was opened with."""
        return self.text() != self.began

    @property
    def ahead(self) -> bool:
        """Whether a version is newer than the one the text was made from. Right after one was restored, the newest as it was read last may be older."""
        return self._newest() > (self.made_from or 0)

    def _newest(self) -> int:
        """Which version is the newest the person has read of, 0 for none."""
        return self.newest['version'] if self.newest is not None else 0

    @property
    def lost(self) -> bool:
        """Whether what was written would go with the editor: it is too long to be kept, or another window's text is kept in its place."""
        return self.unsaved and (self.keeping.other is not None or self.measured().size > MOST_KEPT)

    def _kept_as(self) -> Text:
        text = self.text()
        return Text(None if text == self.base else text, self.made_from)

    def measured(self) -> plan_text.Measured:
        """Of the text as it is now."""
        text = self.text()
        if self.looked is None or self.looked[0] != text:
            self.looked = text, plan_text.measured(text, cleaned(text))
        return self.looked[1]

    @property
    def headings(self) -> List[plan_text.Placed]:
        """Those of the text as it was measured last, which may be a moment ago; none before it was."""
        return self.looked[1].headings if self.looked is not None else []

    def _typed(self) -> None:
        self.at = time.time()
        self.keeping.typed()
        said(self.refused, '')  # it was said of the text before
        if not self._look_source:
            self._look_source = GLib.timeout_add(LOOK_MS, self._look)

    def _look(self) -> bool:
        self._look_source = 0
        self._looking += 1
        looking, text = self._looking, self.text()

        def done(found: Any, error: Any) -> None:
            if self.closed or looking != self._looking:
                return
            if error is not None:
                log.warning('The text of plan %s was not measured: %s', self.host.plan_id, error)
                return
            self.looked = text, found
            self.draw()
            self.host.text_looked()
        self.host.call(lambda: plan_text.measured(text, cleaned(text)), done)
        return GLib.SOURCE_REMOVE

    @property
    def still(self) -> bool:
        """Whether the text as it is was measured, and nothing of it is to be kept yet."""
        return not self._look_source and self.looked is not None and self.looked[0] == self.text() and self.keeping.rests and not self.busy

    # What is said of it.

    def newest_is(self, newest: Optional[dict]) -> None:
        """The newest version as it was read, or as a save was refused with; never an older one again."""
        if newest is None or self.newest is not None and newest['version'] <= self.newest['version']:
            return
        self.newest = newest
        self.presses.answered()  # one under way began before the person could read of this version
        self.draw()

    def draw(self) -> None:
        if self.closed:
            return
        rest, newest = self.rest(), self.newest
        words = ''
        if self.ahead and newest is not None:
            if newest['version'] > self._opened_at or self.made_from is None:
                words = since_words(newest['version'], newest['author'])
            else:
                words = _('This text begins with version {n}. The newest is version {newest}.').format(n=self.made_from, newest=newest['version'])
        for each, wanted in ((self.save, not self.ahead), (self.anyway, self.ahead)):
            if not wanted:
                handed_on(each, rest)
            each.set_visible(wanted)
        self.since.say(words, rest)
        other = self.keeping.other
        if other is not self._other:
            self._other = other
            self.presses.answered()  # the same: each of the two buttons is pressed once it can have been read what it does
        # Translators: over the text a person is writing for a plan, with the buttons Keep This Text and Use the Other Text; {time} is when the other window kept what was written there.
        self.elsewhere.say(_('This text was written on in another window, {time}. What you write here is not kept until you choose one of the two. If you keep this text, the other one is deleted. '
                             'If you use the other one, you can undo that.').format(time=when(other['at'])) if other else '', rest)
        size = self.looked[1].size if self.looked is not None else 0
        over = size > MOST_BYTES
        said(self.length, _('{size} bytes of at most {most}.').format(size=size, most=MOST_BYTES) if size > NEAR else '')
        said(self.over, _('This text is too long to be saved. Move some of its sections to a plan of their own, and link to that from this one.') if over else '')
        said(self.unkept, _('This text is not kept while it is longer than {most} bytes.').format(most=MOST_KEPT) if size > MOST_KEPT else '')
        for each in (self.save, self.anyway):
            if over:
                handed_on(each, rest)
            each.set_sensitive(not over)
            each.set_tooltip_text(self.over.get_text() or None)

    def switched(self, previewing: bool) -> None:
        """Which of the two is shown, as the window has it."""
        self.edit.handler_block(self._switching)
        (self.preview if previewing else self.edit).set_active(True)
        self.edit.handler_unblock(self._switching)
        self.link.set_sensitive(not previewing)
        if not previewing:
            self.say_faults([])

    def say_faults(self, faults: List[tuple]) -> None:
        """The diagrams that cannot be drawn, each (`plan_text.Diagram`, why)."""
        if faults == self._faults:
            return
        self._faults = faults
        handed_on(self.faults, self.rest())
        while (row := self.fault_rows.get_first_child()) is not None:
            self.fault_rows.remove(row)
        for diagram, why in faults:
            # Translators: a button over the preview of a plan that goes to a diagram in the text, and why it is not drawn.
            words = _('Diagram at line {n}: {fault}').format(n=diagram.line, fault=why)
            self.fault_rows.append(Gtk.Button(child=Gtk.Label(label=words, xalign=0, wrap=True), css_classes=['flat'], halign=Gtk.Align.START))
            self.fault_rows.get_last_child().connect('clicked', lambda _button, at=diagram.start: self._go_to_diagram(at))
        self.faults.say(ngettext('{n} diagram cannot be drawn:', '{n} diagrams cannot be drawn:', len(faults)).format(n=len(faults)) if faults else '', self.rest())

    def _go_to_diagram(self, at: int) -> None:
        self.host.edit()
        self.go_to(at)

    # Going to a place.

    def go_to(self, at: int) -> None:
        """The cursor to the place `at` of the text, its line at the top of the view, and the keyboard's focus there."""
        buffer = self.view.get_buffer()
        buffer.place_cursor(buffer.get_iter_at_offset(at))
        self.view.scroll_to_mark(buffer.get_insert(), 0.0, True, 0.0, 0.0)  # once the lines over it are laid out
        self.view.grab_focus()

    def place(self) -> int:
        """Where the person is in the text: at the cursor where that is in sight, or else at the first line that is."""
        buffer, shown = self.view.get_buffer(), self.view.get_visible_rect()
        cursor = buffer.get_iter_at_mark(buffer.get_insert())
        y = self.view.get_iter_location(cursor).y
        if shown.height <= 0 or shown.y <= y < shown.y + shown.height:
            return cursor.get_offset()
        return self.view.get_line_at_y(shown.y)[0].get_offset()

    # A link.

    def ask_link(self) -> None:
        """Link to a Plan…, and Ctrl+K: over the text alone."""
        if self.busy or self.host.question is not None or not self.view.get_mapped() or self.host.plan is None:
            return
        self.host.asks(PlanLinkDialog(self.host.engine, self.host.call, self.host.plan, [(each.level, each.words, each.name) for each in self.measured().headings], self._put_link))

    def _put_link(self, number: int, section: Optional[str], words: str) -> None:
        """The link in place of what is selected, whose words it has, or else `words`, a name."""
        buffer = self.view.get_buffer()
        bounds = buffer.get_selection_bounds()
        selected = buffer.get_text(*bounds, True) if bounds else ''
        buffer.begin_user_action()
        if bounds:
            buffer.delete(*bounds)
        buffer.insert_at_cursor(plan_text.link(selected if selected.strip() else plan_text.named(words), number, section))
        buffer.end_user_action()
        self.view.grab_focus()

    # Where another window wrote on it.

    def _use_other(self) -> None:
        other = self.keeping.take_other() if not self.busy else None
        if other is None:
            return
        buffer = self.view.get_buffer()
        buffer.begin_user_action()  # undone as one, which brings this window's back
        buffer.delete(*buffer.get_bounds())
        buffer.insert(buffer.get_start_iter(), other['text'])
        buffer.end_user_action()
        buffer.place_cursor(buffer.get_start_iter())
        self.made_from, self.base = other['from'], None
        self.draw()
        self.host.text_changed()

    def _keep_this(self) -> None:
        if not self.busy:
            self.keeping.take_over()
        self.draw()

    # Saving.

    def press_save(self) -> None:
        """Ctrl+S: Save, where that stands."""
        if not self.ahead and self.save.get_sensitive():
            self.write()

    def _pressed(self, over: bool) -> None:
        """One of the two buttons that save, of which one is there at a time."""
        if over == self.ahead:
            self.write()

    def _set_busy(self, busy: bool) -> None:
        self.busy = busy
        self.view.set_editable(not busy)  # its focus stays, as it would not if the field were switched off

    def give_up(self, then: Callable[[], Any]) -> None:
        """Discard: `then()` once it is no longer kept. One that another window kept since stays."""
        def given_up(error: Any) -> None:
            if self.closed:
                return
            self._set_busy(False)
            if error is None or refusal(error).get('reason') == 'textChanged':
                then()
            else:
                said(self.refused, plain(str(error) or _('Error occurred.')))
        if not self.busy:
            self._set_busy(True)
            said(self.refused, '')
            self.keeping.give_up(given_up)

    def keep_first(self, then: Callable[[], Any]) -> None:
        """`then()` once what was typed is kept, or why it is not is said here; nothing is typed until then."""
        waits = not self.busy  # else for what is being done already, which ends by itself

        def kept() -> None:
            if waits and not self.closed:
                self._set_busy(False)
                self.draw()
            then()
        if waits:
            self._set_busy(True)
        self.keeping.keep_first(kept)

    def write(self) -> None:
        """Save, or Save All the Same: from the newest version the person has read of."""
        if self.busy:
            return
        self._set_busy(True)
        said(self.refused, '')
        self.keeping.save(self.text(), max(self._newest(), self.made_from or 0) or None, self._saved)

    def _saved(self, answer: Any, error: Any) -> None:
        self.presses.answered()
        if self.closed:
            return
        self._set_busy(False)
        if error is None:
            self.host.text_saved(answer)
            return
        log.info('The text of plan %s was not saved: %s', self.host.plan_id, error)
        if isinstance(error, ProjectPlanNotFoundError):
            self.host.removed()
            return
        why = refusal(error)
        if why.get('reason') == 'newer':
            self.newest_is(why['newest'])
            self.host.changes_over()
        said(self.refused, plain(str(error) or _('Error occurred.')))
        if holds_focus(self.head):
            self.rest().grab_focus()

    def close(self, given_up: bool = False) -> None:
        """It is gone from the window, which has taken its two widgets out: what was typed is kept, unless the person gave it up."""
        if not self.closed:
            self.closed = True
            self.view.get_buffer().disconnect(self._changed)
            if self._look_source:
                GLib.source_remove(self._look_source)
                self._look_source = 0
            self.keeping.close(given_up)


class TasksLeft(Gtk.Box):
    """The tasks whose section the document no longer has since a version was written here, each with Open, as long as they have none again. `opened(number)` shows one; `rest()` takes the keyboard's focus."""

    def __init__(self, opened: Callable[[int], Any], rest: Callable[[], Gtk.Widget]) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6, visible=False)
        self._opened, self._rest = opened, rest
        self._left: tuple = (0, [])  # the version, and the tasks as the answer named them
        self.shown: List[tuple] = []
        self.label = words_label(accessible_role=Gtk.AccessibleRole.STATUS)
        self.rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.dismiss = button(_('Dismiss'), lambda: self.tell(0, []))
        self.dismiss.set_halign(Gtk.Align.START)
        for child in (self.label, Gtk.ScrolledWindow(child=self.rows, hscrollbar_policy=Gtk.PolicyType.NEVER, propagate_natural_height=True, max_content_height=160), self.dismiss):
            self.append(child)

    def tell(self, version: int, left: List[dict]) -> None:
        """What a version written here has left without a section."""
        self._left = version, left
        self._draw([(each['number'], each['text']) for each in left])

    def draw(self, plan: dict) -> None:
        """The plan as it was read: a task that has a section again, or is no longer in the list, is not said any more."""
        version, left = self._left
        if left and plan['newest'] is not None and plan['newest']['version'] >= version:
            without = {task['number']: task['text'] for task in plan['tasks'] if task['section'] is not None and task['section']['state'] != 'found'}
            self._draw([(each['number'], without[each['number']]) for each in left if each['number'] in without])

    def _draw(self, shown: List[tuple]) -> None:
        if shown == self.shown:
            return
        self.shown = shown
        handed_on(self, self._rest())
        while (row := self.rows.get_first_child()) is not None:
            self.rows.remove(row)
        for number, text in shown:
            words = f'{number}. {visible_line(text)}'
            label = words_label(hexpand=True)
            said(label, words)
            opens = button(_('Open'), partial(self._opened, number))
            describe(opens, words)
            line = Gtk.Box(spacing=12)
            line.append(label)
            line.append(opens)
            self.rows.append(line)
        # Translators: after a version of a plan was saved; the tasks are listed under it.
        said(self.label, ngettext('The document no longer has the section of {n} task:', 'The document no longer has the sections of {n} tasks:', len(shown)).format(n=len(shown)) if shown else '')
        self.set_visible(bool(shown))


__all__ = ['LOOK_MS', 'MOST_BYTES', 'MOST_KEPT', 'NEAR', 'PlanEditor', 'TasksLeft']
