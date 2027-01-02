"""Another session named where its work meets this one's (step 23, WP-440): under a step whose file it changed and beside a
file it changed too (`SessionLine`), and under an agent's task while it has an unfinished run in the same folder
(`FolderWorkers`).

A session's title is read as the line is shown (`SessionNames`, the engine's `sessions/get`), and again each time it comes
back into view, so that it is the title of now: none is kept with a step or a change. It is shown as plain text, every
mark in it visible. A session deleted since is "another session", with no button. **Show** opens the session as a
notification's Open does (`app.open-session`), a command's in the Activity window."""
from functools import partial
from gettext import gettext as _, ngettext
import logging
from typing import Any, Callable, Dict, List, Optional

from gi.repository import Adw, Gio, GLib, Gtk, Pango

from ..history import display_chat_title
from ..tools.paths import within
from . import timeline as tl

log = logging.getLogger(__name__)


def open_session(session_id: str) -> None:
    app = Gio.Application.get_default()
    if app is not None:
        app.activate_action('open-session', GLib.Variant('s', session_id))


def shown_title(title: Optional[str]) -> str:
    """A session's title as a sentence holds it: on one line, every mark visible."""
    return tl.visible_line(display_chat_title(title or ''))


def _button(label: str, pressed: Callable[[], None]) -> Gtk.Button:
    button = Gtk.Button(label=label, valign=Gtk.Align.CENTER)
    button.connect('clicked', lambda *_args: pressed())
    return button


def _describe(button: Gtk.Widget, words: str) -> None:
    """Several buttons of a view say Show: which one it is, for a reader of the screen."""
    button.update_property([Gtk.AccessibleProperty.DESCRIPTION], [words])


class SessionNames:
    """The titles of other sessions as they are now, for the lines of a view: one read at a time of each session, for however
    many lines ask. `call(work, then)` makes an engine call on a worker, `then(result, error)` on the main loop."""

    def __init__(self, engine: Any, call: Callable) -> None:
        self.engine, self.call = engine, call
        self.reads = 0  # how many were made, for tests
        self._waiting: Dict[str, List[Callable[[Optional[str]], None]]] = {}

    def ask(self, session_id: str, then: Callable[[Optional[str]], None]) -> None:
        """`then(title)` once it is read, None where there is no such session; not called where it could not be read."""
        waiting = self._waiting.setdefault(session_id, [])
        waiting.append(then)
        if len(waiting) > 1:
            return
        self.reads += 1

        def done(session: Any, error: Any) -> None:
            asked = self._waiting.pop(session_id, [])
            if error is not None:
                log.info('The title of a session could not be read: %s', error)
                return
            for each in asked:
                each(shown_title(session.get('title')) if session is not None else None)
        self.call(lambda: self.engine.get_session({'contextId': session_id}), done)


class SessionLine(Adw.WrapBox):
    """A sentence that names a session, with Show. `words(title)` gives the sentence, of a title or, for None, of a session
    not known by name; `session_id` None is a sentence of no session. `more` is its label's."""

    def __init__(self, words: Callable[[Optional[str]], str], names: Optional[SessionNames] = None,
                 session_id: Optional[str] = None, css_classes: tuple = (), **more: Any) -> None:
        super().__init__(child_spacing=12, line_spacing=2)
        self.words = words
        self.label = Gtk.Label(label=words(None), xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, selectable=True,
                               css_classes=list(css_classes), **more)
        self.show_button = _button(_('Show'), lambda: open_session(session_id) if session_id is not None else None)
        self.show_button.set_visible(False)
        self.append(self.label)
        self.append(self.show_button)
        if names is not None and session_id is not None:
            self.connect('map', lambda *_args: names.ask(session_id, self._named))

    def _named(self, title: Optional[str]) -> None:
        self.label.set_text(self.words(title))
        self.show_button.set_visible(title is not None)
        _describe(self.show_button, self.label.get_text())

    def get_text(self) -> str:
        return self.label.get_text()


class FolderWorkers(Adw.WrapBox):
    """The line in an agent's tab while other sessions have an unfinished run of an agent in its working folder, in one inside
    it or in one that holds it (queued, at work, waiting for an answer or paused: the words are true of each): the first by its title with Show, and Show All, a list of them all, where there are more. It stops nothing.

    `view` is the tab: the engine is asked (`folders/workers`) only while it is in view, or as it comes into view. `tell` gives
    the folder and the session as they are, which asks where either changed; `moved` says that a run moved. While a read is
    under way one more is asked after it at most, however often it moved."""

    def __init__(self, engine: Any, call: Callable, view: Gtk.Widget) -> None:
        super().__init__(child_spacing=12, line_spacing=4, visible=False)
        self.engine, self.call, self.view = engine, call, view
        self.label = Gtk.Label(xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR)
        self.show_button = _button(_('Show'), lambda: self._show(0))
        self.list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.popover = Gtk.Popover(child=Gtk.ScrolledWindow(child=self.list, hscrollbar_policy=Gtk.PolicyType.NEVER,
                                                            propagate_natural_height=True, max_content_height=240))
        self.all_button = Gtk.MenuButton(label=_('Show All'), valign=Gtk.Align.CENTER, popover=self.popover, visible=False)
        for child in (self.label, self.show_button, self.all_button):
            self.append(child)
        self.sessions: List[dict] = []  # as the engine gave them, those in the very folder first
        self.reads = 0  # how many were made, for tests
        self.folded = self.closed = False
        self._drawn: tuple = ([], '')  # what `_draw` was given last
        self._key: Optional[tuple] = None  # the folder and the session asked for; None for nothing to ask
        self._asked = 0
        self._stale = self._reading = False
        view.connect('map', lambda *_args: self._read_stale())

    def still(self) -> bool:
        return not self._reading

    def tell(self, folder: Optional[str], session_id: Optional[str]) -> None:
        """The tab's working folder, None for none or while its session is being made, and its session, which is left out."""
        key = (folder, session_id) if folder else None
        if key == self._key:
            return
        if key is None or self._key is None or key[0] != self._key[0]:
            self._draw([], '')  # what was said of another folder
        self._key = key
        self._asked += 1  # an answer for the folder before is not drawn
        self.moved()

    def moved(self) -> None:
        self._stale = self._key is not None
        if self.view.get_mapped():
            self._read_stale()

    def fold(self, folded: bool) -> None:
        """The lower part folded to its line, or opened: the line is away with the others under the task."""
        self.folded = folded
        self.set_visible(bool(self.sessions) and not folded)

    def close(self) -> None:
        self.closed = True
        self._draw([], '')

    def _read_stale(self) -> None:
        if not self._stale or self._reading or self._key is None or self.closed:
            return
        self._stale, self._reading = False, True
        self.reads += 1
        asked, (folder, session_id) = self._asked, self._key
        params = {'folder': folder, **({'contextId': session_id} if session_id else {})}

        def done(found: Any, error: Any) -> None:
            self._reading = False
            if self.closed:
                return
            if error is not None:
                log.info('The unfinished runs in the folder could not be read: %s', error)
            elif asked == self._asked:
                self._draw(found['sessions'], found['folder'])
            if self.view.get_mapped():
                self._read_stale()
        self.call(lambda: self.engine.folder_workers(params), done)

    def _show(self, index: int) -> None:
        self.popover.popdown()
        if index < len(self.sessions):
            open_session(self.sessions[index]['contextId'])

    @staticmethod
    def _words(session: dict, folder: str) -> str:
        """Where one session's unfinished run is, beside the tab's own `folder`; both real paths."""
        named = shown_title(session['title'])
        if session['folder'] == folder:
            return _('“{session}” has an unfinished run in this folder.').format(session=named)
        if within(session['folder'], folder):
            return _('“{session}” has an unfinished run in a folder inside this one.').format(session=named)
        return _('“{session}” has an unfinished run in a folder that holds this one.').format(session=named)

    def _draw(self, sessions: List[dict], folder: str) -> None:
        given = ([(each['contextId'], each['title'], each['folder']) for each in sessions], folder)
        if given == self._drawn:
            return  # an open list stays as it is while a run's state changes, which no word shows, or runs move elsewhere
        self._drawn = given
        self.sessions = sorted(sessions, key=lambda session: session['folder'] != folder)
        while (child := self.list.get_first_child()) is not None:
            self.list.remove(child)
        count = len(self.sessions)
        self.show_button.set_visible(count > 0)
        self.all_button.set_visible(count > 1)
        if count > 1:
            named, more = shown_title(self.sessions[0]['title']), count - 1
            words = (ngettext('{n} other session has an unfinished run in this folder: “{session}” and {more} more.',
                              '{n} other sessions have unfinished runs in this folder: “{session}” and {more} more.', count)
                     if self.sessions[-1]['folder'] == folder else
                     ngettext('{n} other session has an unfinished run in this folder, in one inside it or in one that holds it: '
                              '“{session}” and {more} more.',
                              '{n} other sessions have unfinished runs in this folder, in one inside it or in one that holds it: '
                              '“{session}” and {more} more.', count)).format(n=count, session=named, more=more)
            for index, session in enumerate(self.sessions):
                line = Gtk.Box(spacing=12)
                label = Gtk.Label(label=self._words(session, folder), xalign=0, hexpand=True, wrap=True,
                                  wrap_mode=Pango.WrapMode.WORD_CHAR, max_width_chars=36)
                button = _button(_('Show'), partial(self._show, index))
                _describe(button, label.get_text())
                line.append(label)
                line.append(button)
                self.list.append(line)
        else:
            words = self._words(self.sessions[0], folder) if self.sessions else ''
        self.label.set_text(words)
        _describe(self.show_button, words)
        self.set_visible(bool(self.sessions) and not self.folded)


__all__ = ['FolderWorkers', 'SessionLine', 'SessionNames', 'open_session', 'shown_title']
