"""The versions of a named diagram in its window (step 20, WP-401): what `diagram_window.DiagramWindow` has for a diagram of a session or of a project
beside what it has for any: the drop-down of its versions, **Compare with**, and the banner of a newer one (`Versions`).

**Whose it is.** A session's (`SessionVersions`): one window for a diagram of a session, made by the view that draws the session's timeline
(`agent_view.AgentRows.open_diagram`), over its window; opened again, it is raised, at the version asked for. It closes with that
view, with the window it is over, and once the engine no longer has the session. A project's (`ProjectVersions`, WP-469): one window for a diagram of a project, over none, kept by the main
window (`project_windows`); it closes once the project has gone.

**What it shows.** Every version kept, each with what it is in words (`versions.version_words`, as the plan's window has them), one
that removed the diagram among them, which shows a line in place of a picture. With another version to compare with, the two are
side by side, that one first, and the pane shows by lines what changed in the source from it to the one shown.

**What moves.** Nothing the person chose: a version written meanwhile is offered in the banner. The zoom and the place are kept as
another version is chosen.

It reads the engine on a worker: the diagram's versions (`sessions/diagram` with the session, or `projectDiagrams/get`) once, and again as they change: a session's as the owner's runs
write a version of it (`moved`) and as the engine says the session changed, a project's as the engine says that diagrams of the project did; and the source of a version by its number, once. An
answer to a read that a later one replaced is not drawn."""
from gettext import gettext as _
import logging
import time
from typing import Any, Callable, Dict, List, Optional

from gi.repository import Adw, GLib, Gtk, Pango

from .. import line_diff, run_words
from .answering import newest
from .diagram_window import DiagramWindow
from .versions import Choice, newest_of, version_words

log = logging.getLogger(__name__)

# How long two sources are compared, in seconds; past it, all lines of the one are given as removed and of the other as added.
SECONDS = 2.0


def changed_lines(before: str, now: str, name_before: str, name: str) -> str:
    """What changed in a source, as a unified diff; '' for nothing."""
    old, new = (text.split('\n') if text else [] for text in (before, now))
    try:
        return '\n'.join(line_diff.unified(old, new, name_before, name, time.monotonic() + SECONDS))
    except line_diff.Late:
        return '\n'.join([f'--- {name_before}', f'+++ {name}', f'@@ -1,{len(old)} +1,{len(new)} @@',
                          *('-' + line for line in old), *('+' + line for line in new)])


class Versions:
    """See the module. What both have; a side gives how the diagram is read and followed. `call(work, then)` makes a call of the engine on a worker; `version` is the one to show, None for
    the newest."""

    def __init__(self, window: DiagramWindow, engine: Any, call: Callable, name: str, version: Optional[int]) -> None:
        self.window, self.engine, self.call, self.name = window, engine, call, name
        self.versions: List[dict] = []  # newest first, without their sources
        self.sources: Dict[int, Optional[str]] = {}  # '' for one that removed it, None for one no longer kept
        self.titles: Dict[int, str] = {}
        self.shown, self.against = version, None  # type: Optional[int], Optional[int]
        self.drawn: Optional[tuple] = None  # the two as drawn
        self.approved: Optional[int] = None
        self._told: Optional[int] = None  # the newest version the person knows of
        self._asked = self._drawing = 0
        self._reading: set = set()

    def begin(self) -> None:
        """Built, followed and read: a side's last line as it is made."""
        self._build()
        self.follow()
        self.moved()
        if not self._asked:
            self._read()

    # What a side gives.

    def read_diagram(self, version: Optional[int] = None) -> Optional[dict]:
        """The diagram on a worker, its newest version or the one numbered: the call's answer, with what was `approved`; None where what it is of has gone, which closes the window."""
        raise NotImplementedError

    def follow(self) -> None:
        """Be told of changes from here on, each by `_read`; `unfollow` ends it."""

    def unfollow(self) -> None:
        """The window has closed."""

    def moved(self) -> None:
        """What the side goes by beside the reads may have changed: also as the window is made."""

    def found(self, answer: dict) -> None:
        """The diagram was read."""

    def _build(self) -> None:
        self.choice = Choice(_('Version'), self.show_version)
        self.compared = Choice(_('Compare with'), self.compare_with)
        compared = Gtk.Box(spacing=6)
        compared.append(Gtk.Label(label=_('Compare with')))
        compared.append(self.compared)
        line = Adw.WrapBox(child_spacing=12, line_spacing=6, margin_start=12, margin_end=12, margin_bottom=6)
        line.append(self.choice)
        line.append(compared)
        self.banner = Adw.Banner(button_label=_('Show It'), revealed=False)
        self.banner.connect('button-clicked', lambda _banner: self.show_version(None))
        self.failure = Gtk.Label(xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, selectable=True, visible=False,
                                 margin_start=12, margin_end=12, margin_bottom=6, css_classes=['error'])
        for bar in (line, self.banner, self.failure):
            self.window.bars.add_top_bar(bar)

    # Reading.

    def _read(self) -> None:
        self._asked += 1
        asked = self._asked

        def done(found: Any, error: Any) -> None:
            if self.window.closed or asked != self._asked:
                return
            if error is not None:
                self._failed(error)
                return
            if found is None:
                self.removed()
                return
            self.versions = found['versions']
            self.approved = found.get('approved')
            self._keep(found['diagram'])
            newest_one = self.newest()
            if self._told is None:
                self._told = newest_one or 0
            if self.shown is None:
                self.shown = newest_one or (self.versions[0]['version'] if self.versions else 0)
            self._chosen()
            self.found(found)
        self.call(self.read_diagram, done)

    def removed(self) -> None:
        """What it is of is gone."""
        self.window.close()

    def _keep(self, row: Optional[dict]) -> None:
        if row is not None:
            self.sources[row['version']], self.titles[row['version']] = row.get('source') or '', row.get('title') or ''

    def _failed(self, error: Any) -> None:
        log.warning('A diagram in a window could not be read: %s', error)
        self._say(_('The diagram could not be read: {0}').format(error))

    def _say(self, words: str) -> None:
        self.failure.set_text(words)
        self.failure.set_visible(bool(words))

    def _need(self, version: int) -> bool:
        """Whether a version's source is read; read now where it is not."""
        if version in self.sources:
            return True
        if any(row['version'] == version and not row.get('size') for row in self.versions):
            self.sources[version] = ''
            return True
        if version not in self._reading:
            self._reading.add(version)

            def done(result: Any, error: Any) -> None:
                self._reading.discard(version)
                if self.window.closed:
                    return
                if error is not None:
                    self._failed(error)
                    return
                self.sources[version] = None
                self._keep((result or {}).get('diagram'))
                self._show()
            self.call(lambda: self.read_diagram(version), done)
        return False

    # The versions.

    def newest(self) -> Optional[int]:
        """The number of the newest version, of those no turn replaced."""
        return newest_of(self.versions)

    def _offer(self) -> None:
        """The two drop-downs, the versions chosen kept. One chosen that is no longer kept stays while its source is here."""
        rows = list(self.versions)
        kept = {row['version'] for row in rows}
        for number in (self.shown, self.against):
            source = self.sources.get(number) if number is not None and number not in kept else None
            if number is not None and source is not None:
                rows.append({'version': number, 'size': len(source)})
        rows.sort(key=lambda row: row['version'], reverse=True)
        newest_one = self.newest()
        # Translators: a version of a diagram with which the agent took the diagram away.
        self.words = {row['version']: version_words(row, newest_one, self.approved, _('removed')) for row in rows}
        listed = list(self.words.items())
        self.choice.offer(listed, self.shown)
        self.compared.offer([(None, _('None'))] + [each for each in listed if each[0] != self.shown], self.against)

    def _draw_banner(self) -> None:
        newest_one = self.newest()
        if newest_one is not None and self._told is not None and newest_one == self.shown:
            self._told = max(self._told, newest_one)
        new = newest_one is not None and self._told is not None and newest_one > self._told
        if new:
            self.banner.set_title(_('Version {n} has been written.').format(n=newest_one))
        self.banner.set_revealed(new)

    def show_version(self, version: Optional[int]) -> None:
        """Show a version, as the person chose it; None for the newest."""
        version = version if version is not None else self.newest()
        if self.window.closed or version is None:
            return
        self.shown = version
        if self.against == version:
            self.against = None
        self._chosen()

    def compare_with(self, version: Optional[int]) -> None:
        """Show another version beside the one shown; None: that one alone."""
        if not self.window.closed:
            self.against = version
            self._chosen()

    def _chosen(self) -> None:
        self._offer()
        self._draw_banner()
        self._show()

    # What is shown.

    def _name(self, version: int) -> str:
        return self.words.get(version) or _('Version {n}').format(n=version)

    def _instead(self, version: int) -> str:
        """The line in place of a version with no source."""
        return _('This version is no longer kept.') if self.sources[version] is None else _('The diagram was removed here.')

    def _show(self) -> None:
        """The versions chosen shown, once their sources are read; not again where they are."""
        self._drawing += 1  # a comparison under way is of versions chosen before
        shown, against = wanted = self.shown, self.against
        if shown is None or not all([self._need(version) for version in wanted if version is not None]):
            return
        if self.drawn == wanted:
            self._head()
            return
        now = self.sources[shown] or None
        if against is None:
            self._draw(wanted, now, '')
            return
        drawing, before = self._drawing, self.sources[against] or ''
        names = [_('Version {n}').format(n=version) for version in (against, shown)]

        def done(result: Any, error: Any) -> None:
            if self.window.closed or drawing != self._drawing:
                return
            if error is not None:
                self._failed(error)
                return
            self._draw(wanted, now, result)
        self.call(lambda: changed_lines(before, now or '', *names), done)

    def _draw(self, wanted: tuple, now: Optional[str], diff: str) -> None:
        shown, against = wanted
        before, self.drawn = self.drawn, wanted
        self._say('')
        if before is None or before[0] != shown:
            self.window.show_version(now, self.titles.get(shown) or self.name, '' if now else self._instead(shown))
        if against is None:
            self.window.alone()
        else:
            source = self.sources[against] or None
            self.window.compare(source, '' if source else self._instead(against), diff)
        self._head()

    def _head(self) -> None:
        """Which version each side is, said over it while two are compared."""
        for side, version in ((self.window.side, self.shown), (self.window.other, self.against)):
            if side is not None:
                words = self._name(version) if version is not None and self.window.other is not None else ''
                side.heading.set_text(words)
                side.heading.set_visible(bool(words))

    def close(self) -> None:
        """The window has closed."""
        self.unfollow()


class SessionVersions(Versions):
    """A session's: `rows` is the owner (`agent_view.AgentRows`)."""

    def __init__(self, window: DiagramWindow, rows: Any, session_id: str, name: str, version: Optional[int]) -> None:
        super().__init__(window, rows.engine, rows.call, name, version)
        self.rows, self.session_id = rows, session_id
        self._key: Any = None
        self._subscription: Optional[int] = None
        self.begin()

    def read_diagram(self, version: Optional[int] = None) -> Optional[dict]:
        session = {'contextId': self.session_id}
        if version is not None:
            return self.engine.session_diagram({**session, 'name': self.name, 'version': version})
        if self.engine.get_session(session) is None:
            return None
        found, approval = self.engine.session_diagram({**session, 'name': self.name}), self.engine.session_plan(session).get('approval')
        return {**found, 'approved': ((approval or {}).get('diagrams') or {}).get(self.name)}

    def follow(self) -> None:
        try:
            self._subscription = self.engine.listen_sessions(
                lambda item: GLib.idle_add(self._noticed, item.get('contextIds') or []))
        except Exception:
            log.warning('The window of a diagram does not follow its session', exc_info=True)

    def _noticed(self, sessions: Any) -> bool:
        if not self.window.closed and self.session_id in sessions:
            self._read()
        return False

    def rejoin(self) -> None:
        """Attached again after a lost connection, which ended what was listened to."""
        if not self.window.closed:
            self.follow()
            self._read()

    def moved(self) -> None:
        """The owner's runs moved: read again where the newest run, how it stands or the versions it wrote of this diagram are
        not as they were."""
        reader = newest(self.rows.timeline)
        if self.window.closed or reader is None:
            return
        written = [item.fields.get('content') for item in run_words.walk(reader.root)
                   if item.fields.get('activityType') == run_words.NAMED_DIAGRAM]
        key = (reader.task_id, reader.root.fields.get('state'),
               max((content.get('version') or 0 for content in written
                    if isinstance(content, dict) and content.get('name') == self.name), default=0))
        if key != self._key:
            self._key = key
            self._read()

    def unfollow(self) -> None:
        if self._subscription is not None:
            try:
                self.engine.unsubscribe(self._subscription)
            except Exception:
                log.debug('The window of a diagram could not stop following its session', exc_info=True)
        if self.rows.diagram_windows.get(self.name) is self.window:
            del self.rows.diagram_windows[self.name]


class ProjectVersions(Versions):
    """A project's: `windows` is where its window is kept (`project_windows.ProjectWindows`), `where` its `projectId`, or its `id`."""

    def __init__(self, window: DiagramWindow, windows: Any, where: dict, name: str, version: Optional[int]) -> None:
        super().__init__(window, windows.context.engine, windows.call, name, version)
        self.windows, self.where = windows, where
        self.id: Optional[str] = where.get('id')  # the diagram's, once it is known
        self.begin()

    def is_at(self, where: dict, name: str) -> bool:
        return where['id'] == self.id if 'id' in where else (where, name) == (self.where, self.name)

    def read_diagram(self, version: Optional[int] = None) -> Optional[dict]:
        found = self.engine.get_project_diagram({**(self.where if 'id' in self.where else {**self.where, 'name': self.name}), **({} if version is None else {'version': version})})
        return found if found['versions'] else None

    def found(self, answer: dict) -> None:
        if self.id is None:
            self.id = answer['id']
            self.windows.is_of(self.window, self.id)

    def removed(self) -> None:
        if not self.versions:  # it was gone as it was opened, from a line of a run that drew it
            self.windows.window.say(_('This diagram was deleted.'))
        super().removed()

    def follow(self) -> None:
        self._unfollow = self.windows.context.directory.connect('project-diagrams', self._noticed)

    def _noticed(self, notice: dict) -> None:
        if not self.window.closed and notice['projectId'] in (None, self.where.get('projectId', notice['projectId'])) and (notice['projectId'] is None or self.name in notice['names']):
            self._read()

    def unfollow(self) -> None:
        self._unfollow()
        self.windows.gone(self.window)


def named_window(rows: Any, session_id: str, name: str, version: Optional[int] = None) -> DiagramWindow:
    """The window of a session's named diagram, over the one its timeline is in."""
    parent = rows.timeline.get_root()
    return DiagramWindow(parent, None, name, parent.get_focus(),
                         lambda window: SessionVersions(window, rows, session_id, name, version))


def project_window(windows: Any, where: dict, name: str, version: Optional[int] = None) -> DiagramWindow:
    """The window of a project's diagram, over none (`ProjectVersions`)."""
    return DiagramWindow(None, None, name, None, lambda window: ProjectVersions(window, windows, where, name, version), windows.window.get_application())


__all__ = ['ProjectVersions', 'SessionVersions', 'Versions', 'changed_lines', 'named_window', 'project_window']
