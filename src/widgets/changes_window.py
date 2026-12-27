"""The changes' window (step 17, WP-377): the files a run of a session changed, or the whole session, and what became of each
in one diff, beside the main window.

**Whose it is.** One for a session, made by the view that draws the session's timeline (`agent_view.AgentRows.open_changes`),
the Agents tab or the Activity window's page: opened from the line under a run that changed files, and while a run works from
Show Changes; opened again, it is raised at the run asked for. It is a window of the application, over none, and closes with
that view, and once the engine no longer has the session.

**What it shows** is the engine's `changes/diff`, whole: it compares nothing itself. Over it **This Run**, with the session's
runs that changed something, or **The Whole Session**, and what the changes come to. On one side the files in the engine's
order, each with its path from the working folder, whether it was made or changed, its counts, the agents that changed it where
there are more than one, and whether it changed since; under them what commands, git or something else changed, by name alone.
On the other the diff of the file chosen (`json_view.DiffList`), or why none is shown; one left out of a long answer is asked
for by its path as it is chosen. Previous Change and Next Change go from one stretch of it to the next.

**What moves.** The changes are read, each time on a worker, as the window opens and another run is chosen, as a run's file steps
end (`moved`, once in `EVERY` at most), and as something was put back, here or elsewhere. The file chosen stays chosen, and its
diff where it was read; a file wholly put back leaves the list.

**Revert** for the file chosen and **Revert All** go through the view's one `Reverting`, which asks first and says what is not
put back; neither may be pressed while a run of the session works or waits."""
from gettext import gettext as _, pgettext
import logging
import time
from typing import Any, Dict, List, Optional

from gi.repository import Adw, GLib, GObject, Gtk, Pango

from .. import change_words
from ..history import display_chat_title
from ..run_words import when
from . import timeline as tl
from .json_view import DiffList
from .plan_window import FOLDS, LEAST, Choice, _said, _words
from .reverting import ended, prompt_of, run_named
from .run_changes import changed_calls

log = logging.getLogger(__name__)

# The least seconds between two reads while a run works.
EVERY = 1.0
# The most files listed that commands or git changed; those past them are counted.
MOST_OUTSIDE = 500
# The keys of Previous Change and Next Change.
PREVIOUS_KEYS, NEXT_KEYS = '<Alt>Up', '<Alt>Down'
# The most runs a page of the session's runs holds.
RUNS_PAGE = 100


class FileRow(Gtk.ListBoxRow):
    """A file of the list: its path, and under it what became of it in words, its counts and its agents."""

    def __init__(self, entry: dict, path: str) -> None:
        super().__init__()
        self.path = entry['path']
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, margin_top=6, margin_bottom=6)
        self.name = Gtk.Label(label=path, xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR)
        line = Adw.WrapBox(child_spacing=8, line_spacing=2)
        self.state = Gtk.Label(label=change_words.state_words(entry), css_classes=['caption', 'dim-label'])
        line.append(self.state)
        counted = change_words.counts(entry)
        self.counts = Gtk.Label(label=counted, visible=bool(counted), css_classes=['caption', 'numeric'])
        spoken = change_words.lines_words(entry.get('added') or 0, entry.get('removed') or 0)
        self.counts.update_property([Gtk.AccessibleProperty.LABEL], [spoken or _('No lines changed')])
        line.append(self.counts)
        since = change_words.since_words(entry)
        self.since = Gtk.Label(label=since, visible=bool(since), css_classes=['caption', 'warning'])
        line.append(self.since)
        agents = entry['agents'] if len(entry['agents']) > 1 else []
        self.agents = Gtk.Label(label=', '.join(tl.visible_line(agent) for agent in agents), visible=bool(agents), xalign=0,
                                wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, css_classes=['caption', 'dim-label'])
        for child in (self.name, line, self.agents):
            box.append(child)
        self.set_child(box)
        self.update_property([Gtk.AccessibleProperty.LABEL], [', '.join(
            part for part in (path, self.state.get_text(), spoken, since, self.agents.get_text()) if part)])


class ChangesWindow(Adw.Window):
    """See the module. Made by `rows` (`agent_view.AgentRows`), for its session, at one of its runs."""
    __gtype_name__ = 'TureenChangesWindow'

    def __init__(self, rows: Any, session_id: str, run_id: str) -> None:
        root = rows.timeline.get_root()
        super().__init__(application=root.get_application() if isinstance(root, Gtk.Window) else None, title=pgettext('window', 'Changes'),
                         default_width=960, default_height=720, width_request=LEAST[0], height_request=LEAST[1])
        self.rows, self.engine, self.session_id = rows, rows.engine, session_id
        self.closed = False
        self.run_id = run_id  # the run chosen, and whether the whole session is shown in its place
        self.whole = False
        self.answer: Optional[dict] = None  # `changes/diff`'s, as drawn, and what it was asked for
        self.scope: Optional[dict] = None
        self.runs: List[str] = []  # the session's runs that changed something, newest first
        self.started: Dict[str, str] = {}
        self.folder: Optional[str] = None  # the working folder of the run shown
        self.path: Optional[str] = None  # the file chosen
        self.at: Optional[int] = None  # the stretch gone to, by its number
        self.reads = 0  # for tests
        self._asked = 0
        self._read_at = 0.0
        self._later = 0  # the source of a read put off
        self._reading = False
        self._listing = False  # the files are being listed: no choice of the person's
        self._alone: Dict[str, dict] = {}  # the files asked for by their path, of the answer drawn
        self._key: Any = None
        self._trouble = ''
        self._subscription: Optional[int] = None
        self._build()
        self.connect('close-request', self._closing)
        self._listen()
        self._key = self._now()
        self._read()

    # The widgets.

    def _build(self) -> None:
        self.toast_overlay = Adw.ToastOverlay()
        view = Adw.ToolbarView()
        header = Adw.HeaderBar()
        self.toggle = Gtk.ToggleButton(icon_name='tureen-sidebar-symbolic', tooltip_text=_('Toggle Sidebar'))
        self.toggle.update_property([Gtk.AccessibleProperty.LABEL], [_('Toggle Sidebar')])
        header.pack_start(self.toggle)
        view.add_top_bar(header)
        # Which changes: one run's, or the session's.
        self.one = Gtk.ToggleButton(label=_('This Run'), active=True)
        self.all = Gtk.ToggleButton(label=_('The Whole Session'), group=self.one)
        self.one.connect('toggled', self._scoped)
        scopes = Gtk.Box(css_classes=['linked'], accessible_role=Gtk.AccessibleRole.GROUP)
        scopes.update_property([Gtk.AccessibleProperty.LABEL], [_('Changes of')])
        scopes.append(self.one)
        scopes.append(self.all)
        self.choice: Any = Choice(_('Run'), self.show_run)
        tools = Adw.WrapBox(child_spacing=12, line_spacing=6, margin_start=12, margin_end=12, margin_bottom=6)
        tools.append(scopes)
        tools.append(self.choice)
        view.add_top_bar(tools)
        self.totals = Gtk.Label(xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, margin_start=12, margin_end=12,
                                margin_bottom=6, accessible_role=Gtk.AccessibleRole.STATUS)
        view.add_top_bar(self.totals)
        # The files, and what else changed.
        self.files = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE, css_classes=['navigation-sidebar'])
        self.files.update_property([Gtk.AccessibleProperty.LABEL], [_('Files')])
        self.files.connect('row-selected', self._chosen)
        self.outside = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_start=12, margin_end=12, visible=False)
        side = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_top=6, margin_bottom=12)
        side.append(self.files)
        side.append(self.outside)
        # The file chosen.
        self.name = _words('heading')
        self.name.set_selectable(True)
        self.previous = Gtk.Button(label=_('Previous Change'), tooltip_text=_('Previous Change (Alt+Up)'))
        self.next = Gtk.Button(label=_('Next Change'), tooltip_text=_('Next Change (Alt+Down)'))
        self.previous.connect('clicked', lambda _button: self.go_previous())
        self.next.connect('clicked', lambda _button: self.go_next())
        # Read out by a reader of the screen as it changes, which the focus, left on the button, would not say.
        self.place = Gtk.Label(xalign=0, visible=False, css_classes=['dim-label'], accessible_role=Gtk.AccessibleRole.STATUS)
        self.moves = Adw.WrapBox(child_spacing=12, line_spacing=6, visible=False)
        for child in (self.previous, self.next, self.place):
            self.moves.append(child)
        self.nothing = _words('dim-label')
        self.diff = DiffList()
        self.scrolled = Gtk.ScrolledWindow(child=self.diff, vexpand=True, visible=False, css_classes=['editor-frame'],
                                           hscrollbar_policy=Gtk.PolicyType.NEVER)
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_start=12, margin_end=12, margin_top=6,
                          margin_bottom=6)
        for child in (self.name, self.nothing, self.moves, self.scrolled):
            content.append(child)
        self.split = Adw.OverlaySplitView(
            min_sidebar_width=240, max_sidebar_width=360, content=content,
            sidebar=Gtk.ScrolledWindow(child=side, hscrollbar_policy=Gtk.PolicyType.NEVER))
        self.split.bind_property('show-sidebar', self.toggle, 'active',
                                 GObject.BindingFlags.BIDIRECTIONAL | GObject.BindingFlags.SYNC_CREATE)
        view.set_content(self.split)
        # Putting back.
        bottom = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_start=12, margin_end=12, margin_top=6,
                         margin_bottom=6)
        self.outcome = _words()
        self.outcome.set_selectable(True)
        self.failure = _words('error')
        self.failure.set_selectable(True)
        self.says = _words('dim-label', 'caption')
        _said(self.says, change_words.revert_words())
        self.revert = Gtk.Button(label=_('Revert…'), sensitive=False)
        self.revert.connect('clicked', lambda _button: self._put_back(self.entry()))
        self.revert_all = Gtk.Button(label=_('Revert All…'), sensitive=False)
        self.revert_all.connect('clicked', lambda _button: self._put_back(None))
        buttons = Adw.WrapBox(child_spacing=6, line_spacing=6, align=1.0)
        buttons.append(self.revert)
        buttons.append(self.revert_all)
        for child in (self.failure, self.outcome, self.says, buttons):
            bottom.append(child)
        view.add_bottom_bar(bottom)
        self.toast_overlay.set_child(view)
        self.set_content(self.toast_overlay)
        narrow = Adw.Breakpoint.new(Adw.BreakpointCondition.parse(FOLDS))
        narrow.add_setter(self.split, 'collapsed', True)
        self.add_breakpoint(narrow)
        keys = Gtk.ShortcutController(scope=Gtk.ShortcutScope.MANAGED)
        for trigger, does in (('Escape', self._escape), ('<Control>w', self.close), (PREVIOUS_KEYS, self.go_previous),
                              (NEXT_KEYS, self.go_next)):
            keys.add_shortcut(Gtk.Shortcut(trigger=Gtk.ShortcutTrigger.parse_string(trigger),
                                           action=Gtk.CallbackAction.new(lambda *_args, does=does: does() or True)))
        self.add_controller(keys)

    def _escape(self) -> None:
        """Escape folds the files away where they lie over the diff, else closes the window."""
        if self.split.get_collapsed() and self.split.get_show_sidebar():
            self.split.set_show_sidebar(False)
        else:
            self.close()

    # Reading.

    def _listen(self) -> None:
        try:
            self._subscription = self.engine.listen_sessions(
                lambda item: GLib.idle_add(self._noticed, item.get('contextIds') or []))
        except Exception:
            log.warning('The changes’ window does not follow its session', exc_info=True)

    def _noticed(self, sessions: list) -> bool:
        """The engine says the session is not as it was: closed where it is no more."""
        if not self.closed and self.session_id in sessions:
            def done(found, error) -> None:
                if error is None and found is None and not self.closed:
                    self.close()
            self.rows.call(lambda: self.engine.get_session({'contextId': self.session_id}), done)
        return False

    def rejoin(self) -> None:
        """Attached again after a lost connection, which ended what was listened to."""
        if not self.closed:
            self._listen()
            self._read()

    def _now(self) -> tuple:
        """How far the runs are with their file steps, and how they stand."""
        session = self.rows.timeline.session
        return tuple((reader.task_id, changed_calls(reader), ended(reader))
                     for reader in (session.ordered() if session is not None else ()))

    def moved(self) -> None:
        """The owner's runs moved: read again where a file step ended or a run came or ended."""
        if self.closed:
            return
        key = self._now()
        if key != self._key:
            self._key = key
            self._read_soon()
        self._draw_buttons()

    def put_back(self) -> None:
        """Changes of the session were put back, by this window, another or a terminal."""
        if not self.closed:
            self._read()

    def reverting_moved(self) -> None:
        """What may be put back, or how the last revert went, is not as it was."""
        if not self.closed:
            self._draw_buttons()

    def _read_soon(self) -> None:
        """Read now, or once `EVERY` has passed since the last read."""
        if self._later:
            return
        left = self._read_at + EVERY - time.monotonic()
        if left <= 0 and not self._reading:
            self._read()
            return

        def due() -> bool:
            if self._reading:
                return True
            self._later = 0
            self._read()
            return False
        self._later = GLib.timeout_add(max(50, int(left * 1000)), due)

    def _wanted(self) -> dict:
        return {'contextId': self.session_id} if self.whole else {'runId': self.run_id}

    def _read(self) -> None:
        self._asked += 1
        self.reads += 1
        self._reading, self._read_at = True, time.monotonic()
        asked_now, engine, session_id, scope = self._asked, self.engine, self.session_id, self._wanted()
        run_id, known = self.run_id, set(self.started)

        def read():
            session = engine.get_session({'contextId': session_id})
            if session is None:
                return None
            changes = engine.list_changes({'contextId': session_id})['changes']
            answer = engine.diff_changes(scope)
            changed = {change['runId'] for change in changes if not change['reverted']}
            started, token = {}, None
            while changed - known - set(started):
                page = engine.list_tasks({'contextId': session_id, 'pageSize': RUNS_PAGE, 'historyLength': 0,
                                          **({'pageToken': token} if token else {})})
                started.update({task['id']: when(task.get('createdAt')) for task in page['tasks']})
                token = page.get('nextPageToken')
                if not token:
                    break
            run = engine.get_run({'taskId': run_id})
            return session, changed, answer, started, ((run or {}).get('request') or {}).get('folder')

        def done(result, error) -> None:
            if self.closed or asked_now != self._asked:
                return
            self._reading = False
            if error is not None:
                self._trouble = _('The changes could not be read: {0}').format(tl.plain(str(error)))
                self._draw_buttons()
                return
            if result is None:
                self.close()  # the session was removed
                return
            session, changed, answer, started, folder = result
            self._trouble = ''
            title = tl.plain(display_chat_title(session.get('title') or ''))
            # Translators: the title of the window with the files a session's runs changed; {title} is the session's.
            self.set_title(_('Changes · {title}').format(title=title) if title else pgettext('window', 'Changes'))
            self.started.update(started)
            self.folder = folder if isinstance(folder, str) else None
            self._offer(changed)
            self._draw(answer, scope)
        self.rows.call(read, done)

    def _offer(self, changed: set) -> None:
        """The runs that changed something, those whose files commands or git changed among them, newest first; and the one
        chosen, whatever became of its changes."""
        session = self.rows.timeline.session
        readers = {reader.task_id: reader for reader in reversed(session.ordered())} if session is not None else {}
        lines = self.rows.run_changes.answers
        self.runs = [run_id for run_id in readers if run_id in changed or run_id == self.run_id
                     or change_words.others(lines.get(run_id) or {})]
        self.choice.offer([(run_id, run_named(run_id, prompt_of(readers[run_id]), self.started.get(run_id) or ''))
                           for run_id in self.runs], self.run_id)

    # What is shown.

    def show_run(self, run_id: str) -> None:
        """One run's changes: the one chosen, or asked for as the window is raised."""
        if run_id == self.run_id and not self.whole and self.answer is not None:
            return
        self.run_id = run_id
        if self.whole:
            self.one.set_active(True)  # reads (`_scoped`)
        else:
            self._read()

    def _scoped(self, _button: Gtk.ToggleButton) -> None:
        self.whole = not self.one.get_active()
        self.choice.set_sensitive(not self.whole)
        self._read()

    def entry(self) -> Optional[dict]:
        """The file chosen, as the answer drawn has it, or as it was asked for by its path."""
        found = next((each for each in (self.answer or {}).get('files') or () if each['path'] == self.path), None)
        return self._alone.get(found['path'], found) if found is not None else None

    def _draw(self, answer: dict, scope: dict) -> None:
        other = scope != self.scope
        self.answer, self.scope, self._alone = answer, scope, {}
        files = answer['files']
        paths = [entry['path'] for entry in files]
        if self.path not in paths or other:
            self.path = self.path if self.path in paths else paths[0] if paths else None
            self.at = None
        self.totals.set_text(change_words.totals_words(answer) or (
            _('This session has no changes of files.') if self.whole else _('This run has no changes of files.')))
        self._listing = True
        try:
            focused = self.files.get_focus_child() is not None
            self.files.remove_all()
            for entry in files:
                row = FileRow(entry, tl.visible_line(change_words.shortened(entry['path'], self.folder)))
                self.files.append(row)
                if entry['path'] == self.path:
                    self.files.select_row(row)
                    if focused:
                        row.grab_focus()
        finally:
            self._listing = False
        self.files.set_visible(bool(files))
        self._draw_outside()
        self._draw_file()

    def _draw_outside(self) -> None:
        child = self.outside.get_first_child()
        while child is not None:
            self.outside.remove(child)
            child = self.outside.get_first_child()
        found = (self.answer or {}).get('outside') or {}
        paths, more = found.get('paths') or [], found.get('more') or 0
        said: List[tuple] = []
        if paths:
            said.append((change_words.outside_heading(), 'caption-heading'))
            said += [(tl.visible_line(change_words.shortened(path, self.folder)), None) for path in paths[:MOST_OUTSIDE]]
            more += max(0, len(paths) - MOST_OUTSIDE)
        if more:
            said.append((change_words.more_words(more), 'dim-label'))
        said += [(words, 'dim-label') for words in change_words.outside_notes(self.answer or {}, self.whole)]
        for words, style in said:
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

    def rows_shown(self) -> List[FileRow]:
        found: List[FileRow] = []
        row = self.files.get_row_at_index(0)
        while row is not None:
            found.append(row)
            row = self.files.get_row_at_index(len(found))
        return found

    def _chosen(self, _box: Gtk.ListBox, row: Optional[FileRow]) -> None:
        if self._listing or row is None or row.path == self.path:
            return
        self.path, self.at = row.path, None
        self.scrolled.get_vadjustment().set_value(0)
        self._draw_file()

    def _draw_file(self) -> None:
        """The file chosen: its diff, or why none is shown; one left out of the answer is asked for."""
        entry = self.entry()
        _said(self.name, tl.visible_line(change_words.shortened(entry['path'], self.folder)) if entry is not None else '')
        words, diff = '', ''
        if entry is not None:
            if entry.get('notCompared') == change_words.ASK and entry['path'] not in self._alone:
                words = _('Reading…')
                self._ask_alone(entry['path'])
            else:
                words, diff = change_words.not_shown_words(entry), entry.get('diff') or ''
        _said(self.nothing, words)
        self.diff.show_diff(diff)
        self.scrolled.set_visible(bool(diff))
        self.moves.set_visible(bool(self.diff.hunks))
        if self.at is not None:
            if self.diff.hunks:
                self.at = min(self.at, len(self.diff.hunks) - 1)
                if self.diff.marked != self.diff.hunks[self.at]:
                    self.at = None  # the lines changed under the mark, which went with them
            else:
                self.at = None
        self._draw_place()
        self._draw_buttons()

    def _ask_alone(self, path: str) -> None:
        answer, scope = self.answer, self.scope or {}

        def done(result, error) -> None:
            if self.closed or self.answer is not answer:
                return
            if error is not None:
                self._trouble = _('The changes could not be read: {0}').format(tl.plain(str(error)))
                self._draw_buttons()
                return
            for entry in result['files']:
                self._alone[entry['path']] = entry
            if path == self.path and path in self._alone:
                self._draw_file()
        self.rows.call(lambda: self.engine.diff_changes({**scope, 'path': path}), done)

    # From one stretch of the diff to the next.

    def go_previous(self) -> None:
        self._go((self.at or 0) - 1)

    def go_next(self) -> None:
        self._go(0 if self.at is None else self.at + 1)

    def _go(self, at: int) -> None:
        if 0 <= at < len(self.diff.hunks):
            self.at = at
            self.diff.mark(self.diff.hunks[at])
            self._draw_place()

    def _draw_place(self) -> None:
        # Translators: which of the changed places of a file is in view, as in "Change 2 of 5".
        _said(self.place, '' if self.at is None else _('Change {n} of {count}').format(n=self.at + 1,
                                                                                    count=len(self.diff.hunks)))
        self.previous.set_sensitive(bool(self.at))
        self.next.set_sensitive(self.at is None or self.at + 1 < len(self.diff.hunks))

    # Putting back.

    def _put_back(self, entry: Optional[dict]) -> None:
        if self.scope is not None:
            session = self.rows.timeline.session
            run_id = self.scope.get('runId')
            self.rows.reverting.revert_shown(self.scope, entry,
                                             session.runs.get(run_id) if session is not None and run_id else None, self)

    def _draw_buttons(self) -> None:
        reverting = self.rows.reverting
        why, entry = reverting.why_not(), self.entry()
        self.revert.set_sensitive(why is None and entry is not None)
        self.revert_all.set_sensitive(why is None and bool((self.answer or {}).get('files')))
        for button in (self.revert, self.revert_all):
            button.set_tooltip_text(why)
        ids = entry['changes']['ids'] if entry is not None else ()
        words = list(dict.fromkeys(reverting.outcomes[each] for each in ids if each in reverting.outcomes))
        _said(self.outcome, '\n'.join(words))
        _said(self.failure, self._trouble)

    def _closing(self, *_args: Any) -> bool:
        if not self.closed:
            self.closed = True
            if self._later:
                GLib.source_remove(self._later)
                self._later = 0
            if self._subscription is not None:
                try:
                    self.engine.unsubscribe(self._subscription)
                except Exception:
                    log.debug('The changes’ window could not stop following its session', exc_info=True)
            if self.rows.changes_window is self:
                self.rows.changes_window = None
        return False


__all__ = ['ChangesWindow', 'FileRow']
