"""One reading of what a session's runs changed, for every view that shows it (step 22, WP-414): the changes' window
(`changes_window`) and the Changes panel of an agent's tab (`changes_panel`). `agent_view.AgentRows` has one of each session.

**`ChangesReading`** asks the engine's `changes/diff`, on a worker, for the views that are seen and for no other: a view joins
as it comes into view, which reads for it at once, and leaves as it goes. While a run works the views are read for together, as
the runs' file steps end (`moved`), once in `EVERY` at most for them all; what two of them show alike is asked for once and
given to both, and so is a file left out of a long answer, asked for by its path (`ask`). Something put back, here or
elsewhere, is read at once. A session the engine no longer has is told to each (`gone`).

**`ChangesView`** is what the views have in common: This Run or The Whole Session, the answer drawn, its files' lines or why
none are shown, and what commands, git or something else changed. **`FileWords`** is a file as both list it."""
from gettext import gettext as _
import logging
import time
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Tuple

from gi.repository import Adw, GLib, Gtk, Pango

from .. import change_words
from ..run_words import when
from . import timeline as tl
from .other_sessions import SessionLine
from .reverting import ended
from .run_changes import changed_calls

log = logging.getLogger(__name__)

# The least seconds between two reads while a run works.
EVERY = 1.0
# The most files listed that commands or git changed; those past them are counted.
MOST_OUTSIDE = 500
# The most runs a page of the session's runs holds.
RUNS_PAGE = 100


class Compared:
    """An answer of `changes/diff` to `scope` (`{runId}` or `{contextId}`), one to every view that asked for it; `alone` has the
    files of it asked for by their path since."""

    def __init__(self, answer: dict, scope: dict) -> None:
        self.answer, self.scope = answer, scope
        self.alone: Dict[str, dict] = {}
        self.asking: set = set()

    def entry(self, path: Optional[str]) -> Optional[dict]:
        found = next((each for each in self.answer.get('files') or () if each['path'] == path), None)
        return self.alone.get(found['path'], found) if found is not None else None


class Found(NamedTuple):
    """What a read gives a view beside the answer to its scope."""
    title: str  # the session's
    changed: set  # the runs with a change of a file tool not put back
    folder: Optional[str]  # the working folder of the view's run


class ChangesReading:
    """See the module. `call(work, then)` makes an engine call on a worker, `then(result, error)` on the main loop; `session()`
    is the id of the session shown, or None."""

    def __init__(self, engine: Any, call: Callable, session: Callable, timeline: Callable) -> None:
        self.engine, self.call, self.session, self.timeline = engine, call, session, timeline
        self.views: List['ChangesView'] = []  # those that are seen
        self.started: Dict[str, str] = {}  # when each run was started, in words
        self.folders: Dict[str, Optional[str]] = {}
        self.reads = 0  # how many were made, for tests
        self.closed = False
        self._under_way = 0
        self._read_at = 0.0
        self._later = 0  # the source of a read put off
        self._key: Any = None
        self._subscription: Optional[int] = None

    def still(self) -> bool:
        """Whether no read is under way or put off."""
        return not self._under_way and not self._later

    def join(self, view: 'ChangesView') -> None:
        """A view came to be seen: read for it."""
        if self.closed:
            return
        if not self.views:
            self._key = self._now()
        if view not in self.views:
            self.views.append(view)
        self.read(view)

    def leave(self, view: 'ChangesView') -> None:
        if view in self.views:
            self.views.remove(view)
        if not self.views:
            self._put_off_no_more()

    def moved(self) -> None:
        """The session's runs moved: read again where a file step ended or a run came or ended."""
        if self.closed or not self.views:
            return
        key = self._now()
        if key != self._key:
            self._key = key
            self._read_soon()
        for view in list(self.views):
            view.moved()

    def put_back(self) -> None:
        """Changes of the session were put back, by a view, another window or a terminal."""
        self.read()

    def again(self) -> None:
        """Attached again after a lost connection, which ended what was listened to."""
        self._subscription = None
        self.read()

    def close(self) -> None:
        self.closed = True
        self.views = []
        self._put_off_no_more()
        if self._subscription is not None:
            try:
                self.engine.unsubscribe(self._subscription)
            except Exception:
                log.debug('The changes’ reading could not stop following its session', exc_info=True)
            self._subscription = None

    def _put_off_no_more(self) -> None:
        if self._later:
            GLib.source_remove(self._later)
            self._later = 0

    def _listen(self) -> None:
        if self._subscription is not None:
            return
        try:
            self._subscription = self.engine.listen_sessions(
                lambda item: GLib.idle_add(self._noticed, item.get('contextIds') or []))
        except Exception:
            log.warning('The changes’ reading does not follow its session', exc_info=True)

    def _noticed(self, sessions: list) -> bool:
        """The engine says the session is not as it was: told to the views where it is no more."""
        session = self.session()
        if self.views and session in sessions:
            def done(found, error) -> None:
                if error is None and found is None:
                    for view in list(self.views):
                        view.gone()
            self.call(lambda: self.engine.get_session({'contextId': session}), done)
        return False

    def _now(self) -> tuple:
        """How far the runs are with their file steps, and how they stand."""
        timeline = self.timeline()
        session = timeline.session if timeline is not None else None
        return tuple((reader.task_id, changed_calls(reader), ended(reader))
                     for reader in (session.ordered() if session is not None else ()))

    def _read_soon(self) -> None:
        """Read now, or once `EVERY` has passed since the last read."""
        if self._later:
            return
        left = self._read_at + EVERY - time.monotonic()
        if left <= 0 and not self._under_way:
            self.read()
            return

        def due() -> bool:
            if self._under_way:
                return True
            self._later = 0
            self.read()
            return False
        self._later = GLib.timeout_add(max(50, int(left * 1000)), due)

    def read(self, view: Optional['ChangesView'] = None) -> None:
        """Read for one view, or for all that are seen."""
        session_id = self.session()
        if self.closed or view is not None and view not in self.views:
            return
        if view is None:
            self._put_off_no_more()
        asking = []
        for each in ([view] if view is not None else list(self.views)):
            scope = each.wanted() if session_id is not None else None
            each.asked += 1  # an answer to what was asked for it before is not drawn
            if scope is None:
                each.nothing_to_read()
            else:
                asking.append((each, each.asked, scope, each.run_id))
        if not asking:
            return
        self._listen()
        self.reads += 1
        self._under_way += 1
        self._read_at = time.monotonic()
        engine, known = self.engine, set(self.started)
        scopes = {tuple(scope.items()): scope for _view, _asked, scope, _run in asking}
        runs = {run_id for _view, _asked, _scope, run_id in asking if run_id is not None and run_id not in self.folders}

        def work():
            session = engine.get_session({'contextId': session_id})
            if session is None:
                return None
            changes = engine.list_changes({'contextId': session_id})['changes']
            answers = {key: Compared(engine.diff_changes(scope), scope) for key, scope in scopes.items()}
            changed = {change['runId'] for change in changes if not change['reverted']}
            started, token = {}, None
            while (changed | runs) - known - set(started):
                page = engine.list_tasks({'contextId': session_id, 'pageSize': RUNS_PAGE, 'historyLength': 0,
                                          **({'pageToken': token} if token else {})})
                started.update({task['id']: when(task.get('createdAt')) for task in page['tasks']})
                token = page.get('nextPageToken')
                if not token:
                    break
            folders = {run_id: ((run.get('request') or {}).get('folder')) for run_id in runs
                       if (run := engine.get_run({'taskId': run_id})) is not None}
            return session, changed, answers, started, folders

        def done(result, error) -> None:
            self._under_way -= 1
            if self.closed:
                return
            if result is not None:
                session, changed, answers, started, folders = result
                self.started.update(started)
                self.folders.update({run_id: folder if isinstance(folder, str) else None for run_id, folder in folders.items()})
            for each, asked, scope, run_id in asking:
                if each not in self.views or asked != each.asked:
                    continue
                if error is not None:
                    each.failed(self._failure(error))
                elif result is None:
                    each.gone()  # the session was removed
                else:
                    each.take(answers[tuple(scope.items())],
                              Found(session.get('title') or '', changed, self.folders.get(run_id or '')))
        self.call(work, done)

    def ask(self, compared: Compared, path: str) -> None:
        """A file left out of a long answer, asked for by its path, once for every view of that answer."""
        if path in compared.asking:
            return
        compared.asking.add(path)

        def done(result, error) -> None:
            compared.asking.discard(path)
            if error is None:
                compared.alone.update({entry['path']: entry for entry in result['files']})
            for view in list(self.views):
                if view.compared is compared:
                    if error is not None:
                        view.failed(self._failure(error))
                    elif path in compared.alone:
                        view.file_read(path)
        self.call(lambda: self.engine.diff_changes({**compared.scope, 'path': path}), done)

    @staticmethod
    def _failure(error: Any) -> str:
        return _('The changes could not be read: {0}').format(tl.plain(str(error)))


class ChangesView:
    """What a view of the changes is, the window or the panel, beside the widget it is: `begin` is called as it is made, and
    `reading.join` and `reading.leave` as it comes to be seen and is seen no more."""
    rows: Any
    reading: ChangesReading
    run_id: Optional[str]  # the run chosen, and whether the whole session is shown in its place
    whole: bool

    def begin(self, rows: Any, run_id: Optional[str], whole: bool = False) -> None:
        self.rows, self.reading = rows, rows.changes_reading
        self.run_id, self.whole = run_id, whole
        self.compared: Optional[Compared] = None  # what is drawn
        self.folder: Optional[str] = None  # the working folder of the run shown
        self.asked = 0
        # Which changes: one run's, or the session's.
        self.one = Gtk.ToggleButton(label=_('This Run'), active=not whole, can_shrink=True)
        self.all = Gtk.ToggleButton(label=_('The Whole Session'), group=self.one, active=whole, can_shrink=True)
        self.one.connect('toggled', self._scoped)
        self.scopes = Gtk.Box(css_classes=['linked'], accessible_role=Gtk.AccessibleRole.GROUP)
        self.scopes.update_property([Gtk.AccessibleProperty.LABEL], [_('Changes of')])
        self.scopes.append(self.one)
        self.scopes.append(self.all)
        self.outside = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, visible=False)
        self._outside_said: List[tuple] = []  # what `draw_outside` drew last

    # What the reading asks and tells.

    def wanted(self) -> Optional[dict]:
        """What `changes/diff` is asked for this view; None for nothing."""
        if self.whole:
            return {'contextId': self.reading.session()}
        return {'runId': self.run_id} if self.run_id is not None else None

    def take(self, compared: Compared, found: Found) -> None:
        raise NotImplementedError

    def file_read(self, path: str) -> None:
        """A file left out of the answer drawn has come."""
        raise NotImplementedError

    def failed(self, words: str) -> None:
        raise NotImplementedError

    def gone(self) -> None:
        """The engine no longer has the session."""
        raise NotImplementedError

    def nothing_to_read(self) -> None:
        """The session has no run yet."""

    def moved(self) -> None:
        """The session's runs moved."""

    # What is drawn alike.

    @property
    def answer(self) -> Optional[dict]:
        return self.compared.answer if self.compared is not None else None

    @property
    def scope(self) -> Optional[dict]:
        return self.compared.scope if self.compared is not None else None

    def _scoped(self, _button: Gtk.ToggleButton) -> None:
        self.whole = not self.one.get_active()
        self.reading.read(self)

    def shortened(self, path: str) -> str:
        return tl.visible_line(change_words.shortened(path, self.folder))

    def none_words(self) -> str:
        return _('This session has no changes of files.') if self.whole else _('This run has no changes of files.')

    def lines_of(self, path: Optional[str]) -> Tuple[str, str]:
        """A file's diff, or why none is shown, as (the words, the diff); one left out of the answer is asked for."""
        entry = self.compared.entry(path) if self.compared is not None else None
        if entry is None or self.compared is None:
            return '', ''
        if entry.get('notCompared') == change_words.ASK and entry['path'] not in self.compared.alone:
            self.reading.ask(self.compared, entry['path'])
            return _('Reading…'), ''
        return change_words.not_shown_words(entry), entry.get('diff') or ''

    def draw_outside(self) -> None:
        """What commands, git or something else changed, by name alone, under each file that another session's file tool changed
        too that session, and once that of the others nobody is known (WP-440)."""
        answer = self.answer or {}
        found = answer.get('outside') or {}
        paths, more = found.get('paths') or [], found.get('more') or 0
        known = change_words.changed_by(answer)
        said: List[tuple] = []  # each line's words, its style, and the session it names in their place
        if paths:
            said.append((change_words.outside_heading(), 'caption-heading', None))
            for path in paths[:MOST_OUTSIDE]:
                said.append((self.shortened(path), None, None))
                if path in known:
                    said.append(('', None, known[path]))
            more += max(0, len(paths) - MOST_OUTSIDE)
        if more:
            said.append((change_words.more_words(more), 'dim-label', None))
        unknown = change_words.unknown_words(answer, MOST_OUTSIDE) if paths or more else ''
        said += [(words, 'dim-label', None) for words in (unknown, *change_words.outside_notes(answer, self.whole)) if words]
        if said == self._outside_said:
            return  # a run at work is read again and again: a line keeps its title, its Show and the focus
        self._outside_said = said
        child = self.outside.get_first_child()
        while child is not None:
            self.outside.remove(child)
            child = self.outside.get_first_child()
        for words, style, session_id in said:
            if session_id is not None:
                line = SessionLine(change_words.also_changed_words, self.rows.names, session_id, ('caption', 'dim-label'))
                line.set_margin_start(12)
                self.outside.append(line)
                continue
            self.outside.append(Gtk.Label(label=words, xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR,
                                          selectable=True, css_classes=[style] if style else []))
        self.outside.set_visible(bool(said))

    def outside_shown(self) -> list:
        """The lines under the files, for tests."""
        found, child = [], self.outside.get_first_child()
        while child is not None:
            found.append(child.get_text())
            child = child.get_next_sibling()
        return found


class FileWords(Gtk.Box):
    """A file of the changes: its path, and under it what became of it in words, its counts and its agents. `tell` gives it one,
    and returns all of it as a reader of the screen says it."""

    def __init__(self) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=2, margin_top=6, margin_bottom=6, hexpand=True)
        self.name = Gtk.Label(xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR)
        line = Adw.WrapBox(child_spacing=8, line_spacing=2)
        self.state = Gtk.Label(css_classes=['caption', 'dim-label'])
        self.counts = Gtk.Label(css_classes=['caption', 'numeric'])
        self.since = Gtk.Label(css_classes=['caption', 'warning'])
        for child in (self.state, self.counts, self.since):
            line.append(child)
        self.agents = Gtk.Label(xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, css_classes=['caption', 'dim-label'])
        for child in (self.name, line, self.agents):
            self.append(child)

    def tell(self, entry: dict, path: str) -> str:
        spoken = change_words.lines_words(entry.get('added') or 0, entry.get('removed') or 0)
        agents = entry['agents'] if len(entry['agents']) > 1 else []
        self.name.set_text(path)
        self.state.set_text(change_words.state_words(entry))
        for label, words in ((self.counts, change_words.counts(entry)), (self.since, change_words.since_words(entry)),
                             (self.agents, ', '.join(tl.visible_line(agent) for agent in agents))):
            label.set_text(words)
            label.set_visible(bool(words))
        self.counts.update_property([Gtk.AccessibleProperty.LABEL], [spoken or _('No lines changed')])
        return ', '.join(part for part in (path, self.state.get_text(), spoken, self.since.get_text(),
                                           self.agents.get_text()) if part)


__all__ = ['ChangesReading', 'ChangesView', 'Compared', 'FileWords', 'Found']
