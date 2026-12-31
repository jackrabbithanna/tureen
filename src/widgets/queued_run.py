"""What a tab says while its run is queued (step 23, WP-435): how many queued runs begin before it.

The engine is asked (`sessions/get`) as it says that a run moved, any session's (`WindowLink`), and once `LOOK_MS` after the tab
has a run that is not known to have begun, whose own notice may have come before the tab had it. A run that begins at once has
begun by then, and nothing is asked."""
from gettext import gettext as _, ngettext
import logging
from typing import Any, Callable, Optional

from gi.repository import GLib, Gtk, Pango

from ..engine import reader as rd
from ..engine.names import SESSION_QUEUED

log = logging.getLogger(__name__)
LOOK_MS = 250


def last_run(session: Any) -> Any:
    """The reader of the newest run of a session's reader; None without one."""
    children = session.root.children if session is not None else ()
    return session.runs.get(children[-1].fields.get('taskId')) if children else None


def queued_words(ahead: int) -> str:
    """That a run is queued, with how many begin before it."""
    if not ahead:
        return _('Queued: this run begins as soon as one at work ends.')
    return ngettext('Queued: {n} run begins before this one.', 'Queued: {n} runs begin before this one.', ahead).format(n=ahead)


class QueuedRun(Gtk.Label):
    """The line itself, for a tab that has none of its own that says what its run does; a tab that has one shows `now()` on it,
    and is told by `changed`; any other calls `look` as it changes. `newest()` gives the reader of the tab's
    newest run or None, `session()` its session's id."""

    def __init__(self, engine: Any, submit: Callable, newest: Callable[[], Any], session: Callable[[], Optional[str]],
                 changed: Optional[Callable[[], None]] = None, **properties: Any) -> None:
        super().__init__(xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, visible=False, **properties)
        self.engine, self.submit, self.newest, self.session, self.changed = engine, submit, newest, session, changed
        self.words, self._of = '', ''  # the sentence, and the run it is of
        self._reading = self._again = False
        self._looked = ''  # the run looked at of itself

    def _pending(self) -> str:
        """The tab's newest run by its id, where nothing says yet that it began; else empty."""
        reader = self.newest()
        return reader.task_id if reader is not None and reader.root.fields.get('state') == rd.NEW else ''

    def now(self) -> str:
        """The sentence for the tab's newest run, or empty where it is not queued or not known to be."""
        run = self._pending()
        if run and run != self._looked:
            self._looked = run
            GLib.timeout_add(LOOK_MS, self._look_once)
        return self.words if self.words and run == self._of else ''

    def _look_once(self) -> bool:
        self.moved()
        return GLib.SOURCE_REMOVE

    def look(self) -> None:
        """The tab changed: the line of its own is as it is now."""
        shown = self.now()
        self.set_text(shown)
        self.set_visible(bool(shown))

    def moved(self) -> None:
        """A run moved: asked how it stands, once at a time and once more after at most."""
        run, session_id = self._pending(), self.session()
        if not run or session_id is None:
            self._say('', '')
            return
        if self._reading:
            self._again = True
            return
        self._reading, self._again = True, False

        def read() -> None:
            try:
                found = self.engine.get_session({'contextId': session_id})
            except Exception as exc:
                log.info('How a queued run stands could not be read: %s', exc)
                found = None
            GLib.idle_add(done, found)

        def done(found: Optional[dict]) -> bool:
            self._reading = False
            queued = found is not None and found['state'] == SESSION_QUEUED
            self._say(run, queued_words(found.get('ahead', 0)) if queued and found is not None else '')
            if self._again:
                self.moved()
            return False
        try:
            self.submit(read)
        except RuntimeError:  # the workers were shut down as the application quit
            self._reading = False

    def _say(self, run: str, words: str) -> None:
        if words == self.words and run == self._of:
            return
        self.words, self._of = words, run
        (self.changed or self.look)()


__all__ = ['QueuedRun', 'last_run', 'queued_words']
