"""The changes' window (step 17, WP-377): the files a run of a session changed, or the whole session, and what became of each
in one diff, beside the main window.

**Whose it is.** One for a session, made by the view that draws the session's timeline (`agent_view.AgentRows.open_changes`),
the Agents tab or the Activity window's page: opened from the line under a run that changed files, from Open Changes in the
Agents tab's panel (`changes_panel`), and while a run works from Show Changes on the Activity window's page; opened again, it
is raised at the run asked for. It is a window of the application, over none, and closes with
that view, and once the engine no longer has the session.

**What it shows** is the engine's `changes/diff`, whole: it compares nothing itself, and it is read by the session's one reading
(`changes_reading`), which the panel shares. Over it **This Run**, with the session's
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
from typing import Any, List, Optional

from gi.repository import Adw, GObject, Gtk, Pango

from .. import change_words
from ..history import display_chat_title
from . import timeline as tl
from .changes_reading import ChangesView, Compared, FileWords, Found
from .json_view import DiffList
from .plan_window import FOLDS, LEAST, Choice, _said, _words
from .reverting import prompt_of, run_named

# The keys of Previous Change and Next Change.
PREVIOUS_KEYS, NEXT_KEYS = '<Alt>Up', '<Alt>Down'


class FileRow(Gtk.ListBoxRow):
    """A file of the list (`FileWords`)."""

    def __init__(self, entry: dict, path: str) -> None:
        super().__init__()
        self.path = entry['path']
        words = FileWords()
        self.name, self.state, self.counts, self.since = words.name, words.state, words.counts, words.since
        self.set_child(words)
        self.update_property([Gtk.AccessibleProperty.LABEL], [words.tell(entry, path)])


class ChangesWindow(ChangesView, Adw.Window):
    """See the module. Made by `rows` (`agent_view.AgentRows`), for its session, at one of its runs or at them all (`whole`)."""
    __gtype_name__ = 'TureenChangesWindow'

    def __init__(self, rows: Any, run_id: str, whole: bool = False) -> None:
        root = rows.timeline.get_root()
        super().__init__(application=root.get_application() if isinstance(root, Gtk.Window) else None, title=pgettext('window', 'Changes'),
                         default_width=960, default_height=720, width_request=LEAST[0], height_request=LEAST[1])
        self.begin(rows, run_id, whole)
        self.closed = False
        self.runs: List[str] = []  # the session's runs that changed something, newest first
        self.path: Optional[str] = None  # the file chosen
        self.at: Optional[int] = None  # the stretch gone to, by its number
        self._listing = False  # the files are being listed: no choice of the person's
        self._trouble = ''
        self._build()
        self.connect('close-request', self._closing)
        self.reading.join(self)

    # The widgets.

    def _build(self) -> None:
        self.toast_overlay = Adw.ToastOverlay()
        view = Adw.ToolbarView()
        header = Adw.HeaderBar()
        self.toggle = Gtk.ToggleButton(icon_name='tureen-sidebar-symbolic', tooltip_text=_('Toggle Sidebar'))
        self.toggle.update_property([Gtk.AccessibleProperty.LABEL], [_('Toggle Sidebar')])
        header.pack_start(self.toggle)
        view.add_top_bar(header)
        self.choice: Any = Choice(_('Run'), self.show_run)
        self.choice.set_sensitive(not self.whole)
        tools = Adw.WrapBox(child_spacing=12, line_spacing=6, margin_start=12, margin_end=12, margin_bottom=6)
        tools.append(self.scopes)
        tools.append(self.choice)
        view.add_top_bar(tools)
        self.totals = Gtk.Label(xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, margin_start=12, margin_end=12,
                                margin_bottom=6, accessible_role=Gtk.AccessibleRole.STATUS)
        view.add_top_bar(self.totals)
        # The files, and what else changed.
        self.files = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE, css_classes=['navigation-sidebar'])
        self.files.update_property([Gtk.AccessibleProperty.LABEL], [_('Files')])
        self.files.connect('row-selected', self._chosen)
        self.outside.set_margin_start(12)
        self.outside.set_margin_end(12)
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

    # Reading (`changes_reading`).

    def moved(self) -> None:
        self._draw_buttons()

    def reverting_moved(self) -> None:
        """What may be put back, or how the last revert went, is not as it was."""
        if not self.closed:
            self._draw_buttons()

    def gone(self) -> None:
        self.close()

    def failed(self, words: str) -> None:
        self._trouble = words
        self._draw_buttons()

    def take(self, compared: Compared, found: Found) -> None:
        self._trouble = ''
        title = tl.plain(display_chat_title(found.title))
        # Translators: the title of the window with the files a session's runs changed; {title} is the session's.
        self.set_title(_('Changes · {title}').format(title=title) if title else pgettext('window', 'Changes'))
        self.folder = found.folder
        self._offer(found.changed)
        self._draw(compared)

    def _offer(self, changed: set) -> None:
        """The runs that changed something, those whose files commands or git changed among them, newest first; and the one
        chosen, whatever became of its changes."""
        session = self.rows.timeline.session
        readers = {reader.task_id: reader for reader in reversed(session.ordered())} if session is not None else {}
        lines = self.rows.run_changes.answers
        self.runs = [run_id for run_id in readers if run_id in changed or run_id == self.run_id
                     or change_words.others(lines.get(run_id) or {})]
        self.choice.offer([(run_id, run_named(run_id, prompt_of(readers[run_id]), self.reading.started.get(run_id) or ''))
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
            self.reading.read(self)

    def show_session(self) -> None:
        """The changes of all the session's runs, asked for as the window is raised."""
        self.all.set_active(True)

    def _scoped(self, button: Gtk.ToggleButton) -> None:
        self.choice.set_sensitive(self.one.get_active())
        super()._scoped(button)

    def entry(self) -> Optional[dict]:
        """The file chosen, as the answer drawn has it, or as it was asked for by its path."""
        return self.compared.entry(self.path) if self.compared is not None else None

    def _draw(self, compared: Compared) -> None:
        other = compared.scope != self.scope
        self.compared = compared
        files = compared.answer['files']
        paths = [entry['path'] for entry in files]
        if self.path not in paths or other:
            self.path = self.path if self.path in paths else paths[0] if paths else None
            self.at = None
        self.totals.set_text(change_words.totals_words(compared.answer) or self.none_words())
        self._listing = True
        try:
            focused = self.files.get_focus_child() is not None
            self.files.remove_all()
            for entry in files:
                row = FileRow(entry, self.shortened(entry['path']))
                self.files.append(row)
                if entry['path'] == self.path:
                    self.files.select_row(row)
                    if focused:
                        row.grab_focus()
        finally:
            self._listing = False
        self.files.set_visible(bool(files))
        self.draw_outside()
        self._draw_file()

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
        _said(self.name, self.shortened(entry['path']) if entry is not None else '')
        words, diff = self.lines_of(self.path)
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

    def file_read(self, path: str) -> None:
        if path == self.path:
            self._draw_file()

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
            self.reading.leave(self)
            if self.rows.changes_window is self:
                self.rows.changes_window = None
        return False


__all__ = ['ChangesWindow', 'FileRow']
