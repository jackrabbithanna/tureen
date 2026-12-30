"""The Changes panel of an agent tab's side pane (step 22, WP-414): what the session's newest run changed, or the whole
session, where the run is watched.

From the top: **This Run** or **The Whole Session**, with **Open Changes**, which opens the changes' window
(`changes_window`) at what is shown; what the changes come to; each file with its state and counts, and under one that is
opened its diff in place, in a scroller of its own, so that a long one is drawn only where it is seen; and what commands, git or
something else changed, by name. Nothing is put back here: that is the window's. Where the newest run changed nothing a line
names it and says so, and the whole session is offered where that has changes.

It reads by the session's one reading (`changes_reading`), which the window shares, and only while it is mapped: the pane open at
it, in the tab in view. A file opened stays open, and its diff where it was read, as the run goes on."""
from gettext import gettext as _
from typing import Any, Dict, List, Optional

from gi.repository import Adw, Gtk, Pango

from .. import change_words
from .answering import newest
from .changes_reading import ChangesView, Compared, FileWords, Found
from .json_view import DiffList
from .reverting import prompt_of, run_named

# The most a file's diff takes of the panel's height, in pixels, before it scrolls by itself.
DIFF_MOST = 420


def _label(*classes: str, **kwargs: Any) -> Gtk.Label:
    return Gtk.Label(xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, css_classes=list(classes), **kwargs)


class ChangedFile(Gtk.Expander):
    """A file of the panel, which opens to its diff, or to why none is shown."""

    def __init__(self, path: str) -> None:
        self.words = FileWords()
        super().__init__(label_widget=self.words)
        self.path = path
        self.nothing: Optional[Gtk.Label] = None  # made as it is first opened, as the diff is
        self.diff: Optional[DiffList] = None
        self.scrolled: Optional[Gtk.ScrolledWindow] = None

    def tell(self, entry: dict, path: str) -> None:
        self.update_property([Gtk.AccessibleProperty.LABEL], [self.words.tell(entry, path)])

    def show_lines(self, words: str, diff: str) -> None:
        if self.nothing is None or self.diff is None or self.scrolled is None:
            self.nothing, self.diff = _label('dim-label'), DiffList()
            self.scrolled = Gtk.ScrolledWindow(child=self.diff, hscrollbar_policy=Gtk.PolicyType.NEVER, css_classes=['editor-frame'],
                                               max_content_height=DIFF_MOST, propagate_natural_height=True)
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_bottom=6)
            box.append(self.nothing)
            box.append(self.scrolled)
            self.set_child(box)
        self.nothing.set_text(words)
        self.nothing.set_visible(bool(words))
        self.diff.show_diff(diff)
        self.scrolled.set_visible(bool(diff))


class ChangesPanel(ChangesView, Gtk.Box):
    """See the module. Made by an agent's tab with its `rows` (`agent_view.AgentRows`)."""
    __gtype_name__ = 'TureenChangesPanel'

    def __init__(self, rows: Any) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_start=12, margin_end=12)
        self.begin(rows, None)
        self.open_button = Gtk.Button(label=_('Open Changes'), sensitive=False)
        self.open_button.connect('clicked', lambda _button: self.rows.open_changes(self.run_id, self.whole))
        controls = Adw.WrapBox(child_spacing=12, line_spacing=6)
        controls.append(self.scopes)
        controls.append(self.open_button)
        self.failure = _label('error', selectable=True, visible=False)
        # What the changes come to, or that there are none.
        self.totals = _label(accessible_role=Gtk.AccessibleRole.STATUS)
        self.offer = Gtk.Button(label=_('Show the Whole Session'), halign=Gtk.Align.START, visible=False)
        self.offer.connect('clicked', self._offered)
        self.files = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, visible=False,
                             accessible_role=Gtk.AccessibleRole.GROUP)
        self.files.update_property([Gtk.AccessibleProperty.LABEL], [_('Files')])
        self.entries: Dict[str, ChangedFile] = {}
        for child in (controls, self.failure, self.totals, self.offer, self.files, self.outside):
            self.append(child)
        self.nothing_to_read()
        self.connect('map', lambda _panel: self.reading.join(self))
        self.connect('unmap', lambda _panel: self.reading.leave(self))

    # Reading.

    def wanted(self) -> Optional[dict]:
        """The newest run's changes, whichever that is by now, or the session's."""
        reader = newest(self.rows.timeline)
        self.run_id = reader.task_id if reader is not None else None
        self.open_button.set_sensitive(self.run_id is not None)
        return super().wanted()

    def nothing_to_read(self) -> None:
        self._empty(_('This session has no changes of files.'))

    def gone(self) -> None:
        self._empty(_('Conversation no longer exists.'))

    def failed(self, words: str) -> None:
        self.failure.set_text(words)
        self.failure.set_visible(bool(words))

    def _empty(self, words: str) -> None:
        self.compared = None
        self.failed('')
        self.totals.set_text(words)
        self.offer.set_visible(False)
        self.open_button.set_sensitive(False)
        self._list([])
        self.draw_outside()

    # What is shown.

    def take(self, compared: Compared, found: Found) -> None:
        self.compared, self.folder = compared, found.folder
        self.failed('')
        totals = change_words.totals_words(compared.answer)
        self.totals.set_text(totals or self._nothing_words())
        lines = self.rows.run_changes.answers.values()
        self.offer.set_visible(not totals and not self.whole
                               and (bool(found.changed) or any(change_words.others(each) for each in lines)))
        self._list(compared.answer['files'])
        self.draw_outside()

    def _nothing_words(self) -> str:
        """That nothing is changed; of a run, which run it is."""
        reader = newest(self.rows.timeline)
        if self.whole or self.run_id is None or reader is None or reader.task_id != self.run_id:
            return self.none_words()
        return run_named(self.run_id, prompt_of(reader), self.reading.started.get(self.run_id) or '') + '\n' + self.none_words()

    def _offered(self, _button: Gtk.Button) -> None:
        self.all.set_active(True)
        self.all.grab_focus()  # the button that had it goes

    def _list(self, files: List[dict]) -> None:
        """The files in the engine's order, each one's widget kept while it is among them."""
        paths = [entry['path'] for entry in files]
        for path in [path for path in self.entries if path not in paths]:
            self.files.remove(self.entries.pop(path))
        before: Optional[ChangedFile] = None
        for entry in files:
            row = self.entries.get(entry['path'])
            if row is None:
                row = self.entries[entry['path']] = ChangedFile(entry['path'])
                row.connect('notify::expanded', lambda row, _spec: self._draw_file(row))
                self.files.insert_child_after(row, before)
            elif row.get_prev_sibling() is not before:
                self.files.reorder_child_after(row, before)
            before = row
            row.tell(entry, self.shortened(entry['path']))
            self._draw_file(row)
        self.files.set_visible(bool(files))

    def _draw_file(self, row: ChangedFile) -> None:
        if row.get_expanded():
            row.show_lines(*self.lines_of(row.path))

    def file_read(self, path: str) -> None:
        if path in self.entries:
            self._draw_file(self.entries[path])


__all__ = ['ChangedFile', 'ChangesPanel']
