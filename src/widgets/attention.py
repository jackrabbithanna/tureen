"""What waits for the person and what works, over the whole application (step 23, WP-435): a button in the window's header
beside the menu, in every section, and the list it opens. All of it is the engine's `sessions/attention`: the sessions of any
project or none, and a command's or an outside client's while its run waits for the window. A paused run is in no count and
no part, for a pause is the person's own.

**The button** has a symbol and a number for those that wait and for those that work, the queued among these, each only where
it is more than none, and the first symbol alone with neither. In a narrow window (`narrow`, set by the window's breakpoint)
it has the number that waits alone. It keeps room for a number of one digit each, so that the titles beside it do not move as
the counts come and go. A dot on its symbol says that a run failed and is not read yet; what it all means is in words, as the
tooltip and for a reader of the screen.

**The list** has a part each for those that wait, that failed and are not read, and that work, with the queued last. **Open**
shows the session as a notification's Open does (`app.open-session`), a command's or a client's in the Activity window.
Nothing is answered here.

**It follows** by reading again (`moved`), told once a burst of notices by the window's link: one read at a time, and one more
after it at most, whether the list is open or not. The button is as it was read; the list is drawn as it opens and while it is
open. A row that stays is kept, with the keyboard's focus. A read that failed is asked again once by itself (`RETRY_SECONDS`), and
as the list opens. While a quit is under way the button is held (`hold`, `release`)."""
from functools import partial
from gettext import gettext as _, ngettext
import logging
from typing import Any, Dict, List, Optional

from gi.repository import Adw, GLib, GObject, Gtk, Pango

from ..engine import names
from ..run_words import session_state_words
from . import other_sessions
from .session_state import ICONS
from .timeline import visible_line

log = logging.getLogger(__name__)

# How wide the list is, and how high before it scrolls, in pixels: with its frame and shadow it is within the 360 of the
# narrowest window.
LIST_WIDTH, LIST_HEIGHT = 296, 360
# How long after a read that failed it is asked again, in seconds.
RETRY_SECONDS = 5
# The parts of the list, each the states in it. The engine gives the sessions in this order.
WAITING, FAILED, WORKING = PARTS = ((names.SESSION_WAITING,), (names.SESSION_FAILED,),
                                    (names.SESSION_WORKING, names.SESSION_QUEUED))


def nothing_words() -> str:
    return _('Nothing waits and nothing is working.') + ' ' + _('Paused runs are not counted.')


def attention_words(waiting: int, working: int, failed: int) -> str:
    """The button in words. `working` has the queued among them, and the words say so."""
    if waiting and working:
        # Translators: {waiting} is "2 sessions wait for you" and {working} "3 are working or queued", each a message of its own.
        said = _('{waiting}, {working}.').format(
            waiting=ngettext('{n} session waits for you', '{n} sessions wait for you', waiting).format(n=waiting),
            working=ngettext('{n} is working or queued', '{n} are working or queued', working).format(n=working))
    elif waiting:
        said = ngettext('{n} session waits for you.', '{n} sessions wait for you.', waiting).format(n=waiting)
    elif working:
        said = ngettext('{n} session is working or queued.', '{n} sessions are working or queued.', working).format(n=working)
    else:
        said = nothing_words()
    if failed:
        return said + ' ' + ngettext('{n} run failed and is not read yet.', '{n} runs failed and are not read yet.',
                                     failed).format(n=failed)
    return said


def project_words(project: dict) -> str:
    """A project's name as a row says it, and that it is archived where it is."""
    name = visible_line(project['name'])
    return name if project['archivedAt'] is None else _('{project} (archived)').format(project=name)


class Count(Gtk.Box):
    """A symbol, the dot on it, and a number."""

    def __init__(self, state: str, number: int = 0) -> None:
        super().__init__(spacing=4)
        self.dot = Gtk.Box(css_classes=['attention-dot'], halign=Gtk.Align.END, valign=Gtk.Align.START, visible=False)
        symbol = Gtk.Overlay(child=Gtk.Image(icon_name=ICONS[state]), valign=Gtk.Align.CENTER)
        symbol.add_overlay(self.dot)
        self.number = Gtk.Label(css_classes=['numeric'])
        self.append(symbol)
        self.append(self.number)
        self.show_number(number)

    def show_number(self, number: int) -> None:
        self.number.set_text(str(number) if number else '')
        self.number.set_visible(number > 0)


class Row(Gtk.Box):
    """A session in the list: its project over its title, that it is queued, and Open."""

    def __init__(self, opened: Any) -> None:
        super().__init__(spacing=12, margin_start=6)
        self.project = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END, css_classes=['caption', 'dim-label'])
        self.title = Gtk.Label(xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, lines=2, ellipsize=Pango.EllipsizeMode.END)
        words = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True, valign=Gtk.Align.CENTER)
        words.append(self.project)
        words.append(self.title)
        self.queued = Gtk.Label(label=session_state_words(names.SESSION_QUEUED), css_classes=['caption', 'dim-label'])
        self.open_button = Gtk.Button(label=_('Open'), valign=Gtk.Align.CENTER)
        self.open_button.connect('clicked', lambda *_args: opened())
        for child in (words, self.queued, self.open_button):
            self.append(child)

    def tell(self, session: dict, project: str) -> None:
        title = other_sessions.shown_title(session['title'])
        self.project.set_text(project)
        self.title.set_text(title)
        self.title.set_tooltip_text(title)
        self.queued.set_visible(session['state'] == names.SESSION_QUEUED)
        self.open_button.update_property([Gtk.AccessibleProperty.LABEL, Gtk.AccessibleProperty.DESCRIPTION],
                                         [_('Open “{title}”').format(title=title), project])


class Attention(Adw.Bin):
    """See the module. `context` is the window's."""
    __gtype_name__ = 'TureenAttention'

    narrow = GObject.Property(type=bool, default=False)

    def __init__(self, context: Any) -> None:
        super().__init__()
        self.context, self.directory = context, context.directory
        self.found: Optional[dict] = None  # what was read last
        self.words = ''
        self.reads = 0  # how many were made, for tests
        self.closed = self.held = self._reading = self._again = False
        self.failed = self._retried = False  # the last read failed; and it was the one asked again by itself
        self._retry = 0  # the timer of that one
        self._drawn: Optional[list] = None  # what the list shows, as `_draw` was given it

        self.waiting, self.working = Count(names.SESSION_WAITING), Count(names.SESSION_WORKING)
        face = Gtk.Box(spacing=8, halign=Gtk.Align.END, valign=Gtk.Align.CENTER)
        # The room the button keeps: the same symbols, each with a number of one digit, never seen.
        room = Gtk.Box(spacing=8, opacity=0)
        room.update_state([Gtk.AccessibleState.HIDDEN], [True])
        self._second = Count(names.SESSION_WORKING, 1)
        for box, counts in ((face, (self.waiting, self.working)), (room, (Count(names.SESSION_WAITING, 1), self._second))):
            for count in counts:
                box.append(count)
        both = Gtk.Overlay(child=room)
        both.add_overlay(face)
        both.set_measure_overlay(face, True)

        self.headings = [Gtk.Label(label=title, xalign=0, margin_top=6, css_classes=['heading'],
                                   accessible_role=Gtk.AccessibleRole.HEADING)
                         for title in (_('Waiting for You'), _('Failed, Not Read Yet'), _('Working'))]
        self.nothing = Gtk.Label(label=nothing_words(), xalign=0, wrap=True)
        self.more = Gtk.Label(xalign=0, wrap=True, css_classes=['dim-label'])
        # One box for headings and rows alike, so that a row that goes to another part keeps the focus.
        self.list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_end=6)
        for child in (*self.headings, self.more):
            self.list.append(child)
        self.rows: Dict[str, Row] = {}  # by the session's id, in the order shown
        self.scrolled = Gtk.ScrolledWindow(child=self.list, hscrollbar_policy=Gtk.PolicyType.NEVER,
                                           propagate_natural_height=True, max_content_height=LIST_HEIGHT)
        self.activity_button = Gtk.Button(label=_('Show Activity'))
        self.activity_button.connect('clicked', lambda *_args: self._show_activity())
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, width_request=LIST_WIDTH)
        content.append(self.nothing)
        content.append(self.scrolled)
        content.append(self.activity_button)
        self.popover = Gtk.Popover(child=Adw.Clamp(child=content, maximum_size=LIST_WIDTH, unit=Adw.LengthUnit.PX))
        self.button = Gtk.MenuButton(child=both, popover=self.popover, has_frame=False, css_classes=['attention'])
        # The button within, which has the keyboard's focus and which a reader of the screen reads.
        self.inner = self.button.get_first_child()
        self.inner.update_property([Gtk.AccessibleProperty.LABEL], [_('Runs')])
        self.button.set_create_popup_func(lambda *_args: self._opening())
        self.set_child(self.button)

        self.connect('notify::narrow', lambda *_args: self._face())
        self._disconnect = self.directory.connect('projects', self._draw)  # their names are the directory's
        self._face()

    def still(self) -> bool:
        return not self._reading

    def moved(self) -> None:
        """Sessions or runs moved: read again, or once more after the read under way."""
        self._retried = False
        self._forget_retry()
        self._read()

    def hold(self) -> None:
        """A quit is under way: nothing is opened, nor asked again by itself."""
        self.held = True
        self._forget_retry()
        self.popover.popdown()
        self.set_sensitive(False)

    def release(self) -> None:
        """The window stays after all: what moved meanwhile is read."""
        self.held = False
        self.set_sensitive(True)
        self.moved()

    def _forget_retry(self) -> None:
        if self._retry:
            GLib.source_remove(self._retry)
            self._retry = 0

    def _read_again(self) -> bool:
        self._retry, self._retried = 0, True
        self._read()
        return GLib.SOURCE_REMOVE

    def _read(self) -> None:
        if self.closed:
            return
        if self._reading:
            self._again = True
            return
        self._reading, self._again = True, False
        self.reads += 1

        def read() -> None:
            try:
                found = self.context.engine.sessions_attention()
            except Exception as exc:
                log.info('What waits and what works could not be read: %s', exc)
                found = None  # what was read before stands
            GLib.idle_add(done, found)

        def done(found: Optional[dict]) -> bool:
            self._reading = False
            if self.closed:
                return GLib.SOURCE_REMOVE
            if found is not None and found != self.found:
                self.found = found
                self._face()
                self._draw()
            self.failed = found is None
            if self._again:
                self._read()
            elif self.failed and not (self._retried or self.held or self._retry):
                self._retry = GLib.timeout_add_seconds(RETRY_SECONDS, self._read_again)
            return GLib.SOURCE_REMOVE
        try:
            self.context.services.control.submit(read)
        except RuntimeError:  # the workers were shut down as the application quit
            self._reading = False

    def close(self) -> None:
        self.closed = True
        self._forget_retry()
        self._disconnect()
        self.popover.popdown()

    # The button.

    def _face(self) -> None:
        self._second.set_visible(not self.narrow)
        waiting, failed, working = self._counts()
        self.waiting.show_number(waiting)
        self.working.show_number(working)
        self.working.set_visible(working > 0 and not self.narrow)
        self.waiting.set_visible(waiting > 0 or not self.working.get_visible())
        self.waiting.dot.set_visible(failed > 0)
        self.working.dot.set_visible(failed > 0 and not self.waiting.get_visible())
        if self.found is not None:
            self.words = attention_words(waiting, working, failed)
            self.button.set_tooltip_text(self.words)
            self.inner.update_property([Gtk.AccessibleProperty.DESCRIPTION], [self.words])

    def _counts(self) -> tuple:
        """How many wait, failed and are not read, and work, over all there are; none before the first read."""
        found = self.found or {}
        return found.get('waiting', 0), found.get('failed', 0), found.get('working', 0)

    # The list.

    def _opening(self) -> None:
        """The button was pressed: the list is drawn before it shows, so that its first Open takes the focus."""
        self._fill()
        if self.failed:
            self.moved()

    def _project(self, project_id: Optional[str]) -> str:
        if project_id is None:
            return _('No Project')
        project = self.directory.project(project_id)
        return project_words(project) if project is not None else ''  # made just now: its notice brings its name

    def _more_words(self) -> str:
        """How many the engine left out of its list."""
        left = sum(self._counts()) - len(self.found['sessions']) if self.found is not None else 0
        if left <= 0:
            return ''
        return ngettext('{n} more is not listed here.', '{n} more are not listed here.', left).format(n=left)

    def _draw(self) -> None:
        """The list as it is now where it is open; else it is drawn as it opens."""
        if self.popover.get_visible():
            self._fill()

    def _fill(self) -> None:
        sessions: List[dict] = self.found['sessions'] if self.found is not None else []
        words = self._more_words()
        given = [self.found is not None, words, *((session, self._project(session['projectId'])) for session in sessions)]
        if given == self._drawn:
            return
        self._drawn = given
        kept = {session['contextId'] for session in sessions}
        lost = False
        focus = self.get_root().get_focus() if isinstance(self.get_root(), Gtk.Window) else None
        for session_id in [each for each in self.rows if each not in kept]:
            row = self.rows.pop(session_id)
            lost = lost or focus is not None and focus.is_ancestor(row)
            self.list.remove(row)
        rows, self.rows = self.rows, {}
        after: Optional[Gtk.Widget] = None
        for heading, states in zip(self.headings, PARTS):
            part = [session for session in sessions if session['state'] in states]
            heading.set_visible(bool(part))
            self.list.reorder_child_after(heading, after)
            after = heading
            for session in part:
                session_id = session['contextId']
                if session_id not in rows:
                    rows[session_id] = Row(partial(self._open, session_id))
                    self.list.append(rows[session_id])
                row = rows[session_id]
                self.rows[session_id] = row
                row.tell(session, self._project(session['projectId']))
                self.list.reorder_child_after(row, after)
                after = row
        self.nothing.set_visible(self.found is not None and not sessions)
        self.scrolled.set_visible(bool(sessions))
        self.more.set_text(words)
        self.more.set_visible(bool(words))
        self.list.reorder_child_after(self.more, after)
        if lost:  # the row the keyboard was in has gone: on to the first there is
            buttons = [row.open_button for row in self.rows.values()]
            (*buttons, self.activity_button)[0].grab_focus()

    def _open(self, session_id: str) -> None:
        self.popover.popdown()
        other_sessions.open_session(session_id)

    def _show_activity(self) -> None:
        self.popover.popdown()
        self.activate_action('win.activity', None)


__all__ = ['Attention', 'Count', 'Row', 'attention_words', 'nothing_words', 'project_words']
