"""The Undo of a compact made between a session's runs (step 15, WP-342), as a chat's tab and an agent's offer it.

It is offered on the session's latest compact (`run_words.undoable`), and only while the engine would take it: until a
message is sent or a run begins. A run of the tab's own is on its timeline; one another window or a command begins is not
followed into an open tab, so the engine's notice of it (`WindowLink`) takes the button away (`noticed`). Where that run is a
compact's undo, or another compact, the tab follows it, as it is what the session's next request is built from. Pressed, it
is `sessions/undoCompact` for the compact shown, and the run that undoes it is followed as any."""
from gettext import gettext as _
import logging
from typing import Any, Callable, Optional

from gi.repository import Gtk

from .. import run_words
from ..engine import records as rec
from . import feedback

log = logging.getLogger(__name__)


class CompactUndo:
    """See the module. `tab` is the chat's or the agent's, whose `_compact_asking` says that the engine is asked;
    `may()` says whether it may be asked now. `offer` is the run of the compact that can be undone, None for none, read by
    `read` as the tab's runs change; `undone` each compact undone, with the run that undid it."""

    def __init__(self, tab: Any, may: Callable[[], bool]) -> None:
        self.tab, self.may = tab, may
        self.offer: Optional[str] = None
        self.undone: dict = {}
        self._elsewhere: set = set()  # runs begun elsewhere, of which the timeline holds nothing
        self._drawn: Any = (None, False)

    def read(self) -> None:
        """Read from the timeline's runs what is undone and what can be."""
        session = self.tab.timeline.session
        roots = [reader.root for reader in session.ordered()] if session is not None else []
        self.undone = run_words.undone(roots)
        self._elsewhere -= set(session.runs if session is not None else ())
        self.offer = run_words.undoable(roots) if not self._elsewhere else None

    def redraw(self) -> None:
        """Draw the rows again where what is offered is not as they were drawn."""
        now = (self.offer, self.offer is not None and self.may())
        if now != self._drawn:
            self._drawn = now
            self.tab.timeline.relabel()

    def offered(self, task_id: str) -> Optional[tuple]:
        """What the row of the compact `task_id` offers: (whether it may be pressed now, what it does), or None."""
        return (self.may(), self.undo) if self.offer is not None and task_id == self.offer else None

    def noticed(self, task_id: str) -> None:
        """The engine said a run of the tab's session moved."""
        tab = self.tab
        session = tab.timeline.session
        if (session is None or tab._disposed or tab.closing or task_id in session.runs
                or self.offer is None and task_id not in self._elsewhere):
            return
        self._elsewhere.add(task_id)
        self.offer = None
        self.redraw()

        def read(row: Any, error: Any) -> None:
            if (error is None and row is not None and row['kind'] == rec.COMPACT and row['state'] == rec.COMPLETED
                    and self._elsewhere == {task_id} and tab.timeline.session is session
                    and not tab._disposed and not tab.closing):
                tab.timeline.follow(task_id)
        tab._call(lambda: tab.engine.get_run({'taskId': task_id}), read)

    def undo(self) -> None:
        """Undo pressed."""
        tab, compact = self.tab, self.offer
        if compact is None or tab._compact_asking or not self.may():
            return
        engine, session = tab.engine, tab.timeline.session
        tab._compact_asking = True
        tab._changed()

        def done(result: Any, error: Any) -> None:
            tab._compact_asking = False
            if tab._disposed or tab.closing:
                return
            if error is not None:
                log.warning('The compact %s was not undone: %s', compact, error)
                feedback.toast(tab, _('The compact was not undone: {0}').format(error))
            elif tab.timeline.session is session and result['taskId'] not in session.runs:
                tab.timeline.follow(result['taskId'])
            tab._changed()
        tab._call(lambda: engine.undo_compact({'contextId': session.session_id, 'taskId': compact}), done)


class UndoButton(Gtk.Button):
    """The button a row holds on a line of its own, no wider than its word (`said['undo']`, `CompactUndo.offered`); hidden
    where nothing is offered."""

    def __init__(self, row_widget: Any) -> None:
        super().__init__(label=_('Undo'), halign=Gtk.Align.START, css_classes=['flat'], visible=False)
        self.row_widget = row_widget
        self.connect('clicked', self._pressed)

    def offer(self, action: Optional[tuple]) -> None:
        self.set_visible(action is not None)
        self.set_sensitive(action is not None and bool(action[0]))

    def _pressed(self, _button: Gtk.Button) -> None:
        # What is offered now: the row's widget may have been bound to another row since it was drawn.
        action: Any = self.row_widget.said().get('undo') if self.row_widget.row is not None else None
        if action and action[0]:
            action[1]()
