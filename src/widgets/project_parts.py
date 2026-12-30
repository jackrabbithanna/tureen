"""The parts a project's page is made of (`project_page`): `Part`, a title and rows, away while it has none; and the three of the page's
second half (step 23, WP-441). **Unfinished Plans** and **Spending** are drawn of what `projects/overview` gives (`plan_row`,
`spending_row`), with everything else the page reads. **Repository** (`RepositoryPart`) runs a program that may take long, so it has a
reading of its own.

**When the repository is read:** as the page comes into view, as another project's page or another main folder is shown, after the person
granted a folder on the page, and by Refresh; never by a timer nor at a notice. One look at a time: a Refresh meanwhile starts none.
It is given up as the page goes out of view, and the engine ends the program then.

**No row moves as it is read:** the part has one row of two lines from the first moment, what is said in them changed in place, and
the names of the files are in it, folded away until the person opens it. **There is no repository** where the page's worker sees no
`.git` at the top of the main folder, as where the call answers with nothing: the part is away then. Where there is one that
the git tool does not work on, the tool's words say why."""
from gettext import gettext as _, ngettext
from typing import Any, Callable, Dict, List, Optional

from gi.repository import Adw, Gtk, Pango

from ..run_words import spending_words
from . import other_sessions
from .history_sidebar import ICONS
from .timeline import visible, visible_line
from .tool_switches import boxed


def plain_label(*classes: str) -> Gtk.Label:
    return Gtk.Label(xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, css_classes=list(classes))


def describe(button: Gtk.Widget, words: str) -> None:
    """Buttons of the same word: which one it is, for a reader of the screen."""
    button.update_property([Gtk.AccessibleProperty.DESCRIPTION], [words])


def holds_focus(widget: Gtk.Widget) -> bool:
    """Whether the keyboard's focus of its window is in it."""
    root = widget.get_root()
    focus = root.get_focus() if isinstance(root, Gtk.Window) else None
    return focus is not None and (focus is widget or focus.is_ancestor(widget))


class Part(Gtk.Box):
    """One part of the page: a title, at its end a `button` where it has one, and a list of rows; away with no row. With `step`,
    that many rows are `wanted` at first, and as many more at each press of its Show more (`more`), which then calls `ask`.
    `rest` is what the keyboard's focus goes to when the last row that had it goes, a widget of the page that stays."""

    def __init__(self, title: str, button: Optional[Gtk.Widget] = None, step: int = 0,
                 ask: Optional[Callable[[], None]] = None, rest: Optional[Gtk.Widget] = None) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6, visible=False)
        self.rest = rest
        head = Gtk.Box(spacing=12)
        head.append(Gtk.Label(label=title, xalign=0, hexpand=True, css_classes=['heading'], wrap=True,
                              accessible_role=Gtk.AccessibleRole.HEADING))
        if button is not None:
            head.append(button)
        self.list = boxed(title)
        self.append(head)
        self.append(self.list)
        self.rows: Dict[str, Gtk.Widget] = {}  # by key, in order
        self._data: dict = {}
        self.step = self.wanted = step
        self.more = Gtk.Button(label=_('Show more'), halign=Gtk.Align.CENTER, css_classes=['flat'], visible=False)
        if ask is not None:
            describe(self.more, title)

            def pressed(*_args: Any) -> None:
                self.wanted += self.step
                ask()
            self.more.connect('clicked', pressed)
            self.append(self.more)

    def clear(self) -> None:
        """No row, and as many wanted as at first."""
        self.wanted = self.step
        self.show([], Gtk.Label)

    def show(self, rows: List[tuple], make: Callable[[Any], Gtk.Widget], more: bool = False) -> None:
        """Have the rows of `rows`, each (its key, what `make` makes it of), in order; one of the same data is kept. `more`:
        whether there are others.

        **The keyboard's focus is handed on before its row goes** (`_handed_on`), and the row that has it is not taken out to be moved:
        GTK 4.22 leaves a removed row's focus to be moved after the next frame, and may read that row once it is freed
        (`plan_comment_list.emptied`)."""
        wanted = dict(rows)
        gone = [key for key in self.rows if key not in wanted or self._data[key] != wanted[key]]
        held = self._handed_on(rows, gone, make)
        for key in gone:
            row = self.rows[key]
            if row is not held:
                self.list.remove(row)
                del self.rows[key]
        for index, (key, data) in enumerate(rows):
            row = self.rows.get(key)
            if row is None:
                row = self.rows[key] = make(data)
            there = self.list.get_row_at_index(index)
            if there is row:
                continue
            if row is held:  # those before it are for later places, and are put there
                while there is not None and there is not row:
                    self.list.remove(there)
                    there = self.list.get_row_at_index(index)
                continue
            if row.get_parent() is not None:
                self.list.remove(row)
            self.list.insert(row, index)
        self.rows = {key: self.rows[key] for key in wanted}
        self._data = wanted
        if self.more.has_focus() and not more and self.rows:
            self.rows[next(reversed(self.rows))].grab_focus()
        self.more.set_visible(more)
        self.set_visible(bool(rows))

    def _handed_on(self, rows: List[tuple], gone: List[str], make: Callable[[Any], Gtk.Widget]) -> Optional[Gtk.Widget]:
        """The row that has the keyboard's focus once those of `gone` are out: the one that has it, where it stays; else the row that
        takes its key or its place, made and put before it here; None, the focus with `rest` or nowhere, where none is left."""
        order = list(self.rows)
        at = next((key for key in order if holds_focus(self.rows[key])), None)
        if at is None:
            return None
        old = self.rows[at]
        if at not in gone:
            return old
        wanted = dict(rows)
        if not wanted:
            if self.rest is None or not (self.rest.get_mapped() and self.rest.grab_focus()):
                old.get_root().set_focus(None)
            return None
        key = at if at in wanted else rows[min(order.index(at), len(rows) - 1)][0]
        row = self.rows.get(key)
        if row is None or key in gone:
            made = make(wanted[key])
            self.list.insert(made, old.get_index())
            if row is not None and row is not old:
                self.list.remove(row)
            row, self.rows[key] = made, made
            if key in gone:
                gone.remove(key)
        if not row.grab_focus():
            row.get_root().set_focus(None)
        if key == at:
            self.list.remove(old)
        return row


def plan_row(open_plan: Callable[[str], None], data: tuple) -> Gtk.Widget:
    """A session whose plan has a step left, which opens it at its plan."""
    session_id, title, done, steps = data
    row = Adw.ActionRow(title=other_sessions.shown_title(title), use_markup=False, activatable=True, title_lines=1,
                        subtitle=ngettext('{done} of {n} step done', '{done} of {n} steps done', steps).format(done=done, n=steps))
    row.add_prefix(Gtk.Image(icon_name=ICONS['agent']))
    row.connect('activated', lambda *_args: open_plan(session_id))
    return row


def spending_row(data: tuple) -> Gtk.Widget:
    """What a project's runs cost, for a time: `data` is its title and the figures `projects/overview` gives for it, as pairs."""
    title, figures = data
    return Adw.ActionRow(title=title, subtitle=spending_words(dict(figures)), use_markup=False)


def spending_part(rest: Gtk.Widget) -> Part:
    """The part Spending, and under its rows what is counted."""
    part = Part(_('Spending'), rest=rest)
    about = plain_label('dim-label')
    about.set_text(_('Counted by the project each run began in, for the runs still kept: a session deleted or removed from the '
                     'activity takes its cost with it.'))
    part.append(about)
    return part


def spending_rows(spending: Optional[dict]) -> List[tuple]:
    if spending is None:
        return []
    return [(key, (title, tuple(sorted(spending[key].items())))) for key, title in (('days30', _('Last 30 days')), ('all', _('In all')))]


class RepositoryPart(Part):
    """See the module. `ask(project_id, done)` asks for the look and returns what gives it up (`Directory.repository`)."""

    def __init__(self, ask: Callable[[str, Callable], Callable[[], None]]) -> None:
        self.refresh_button = Gtk.Button(label=_('Refresh'), valign=Gtk.Align.CENTER, css_classes=['flat'])
        super().__init__(_('Repository'), self.refresh_button)
        describe(self.refresh_button, _('Repository'))
        self.refresh_button.connect('clicked', lambda *_args: self.read())
        self._ask = ask
        self.of: Optional[tuple] = None  # the project and its main folder, while there is a repository in it
        self.due = False  # to be read as soon as it is known of what
        self._stop: Optional[Callable[[], None]] = None  # gives up the look under way
        self.row = Adw.ExpanderRow(use_markup=False)
        self.names = plain_label('monospace')
        self.others = plain_label('dim-label')
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_top=12, margin_bottom=12, margin_start=12, margin_end=12)
        box.append(self.names)
        box.append(self.others)
        self.under = Gtk.ListBoxRow(child=box, activatable=False)
        self.row.add_row(self.under)
        self.list.append(self.row)
        self._list_names([], 0)

    @property
    def reading(self) -> bool:
        return self._stop is not None

    def opened(self) -> None:
        """The page came into view, or a folder was granted: to be read, now where it is known of what."""
        self.due = True
        if self.of is not None:
            self.read()

    def leave(self) -> None:
        """The page is out of view, or is another project's: the look under way is given up."""
        if self._stop is not None:
            stop, self._stop = self._stop, None
            stop()

    def stands(self, of: Optional[tuple]) -> None:
        """Which project's folder has a repository, `(project, folder)` as the page last read them; None for none."""
        if of != self.of:
            self.leave()
            self.of = of
            self._list_names([], 0)
            if of is not None:
                self.due = True
                self.row.set_subtitle_lines(1)  # a long path is cut, or the row is lower once it was read
                self._say(_('Reading the repository…'), visible_line(of[1]))
        self.set_visible(of is not None)
        if self.due and of is not None:
            self.read()

    def read(self) -> None:
        """Have it looked at, unless a look is under way."""
        if self.of is None or self.reading or not self.get_mapped():
            return
        self.due = False
        self.row.set_title(_('Reading the repository…'))  # what was found last stays under it
        self._stop = self._ask(self.of[0], self._found)

    def _found(self, found: Optional[dict], error: Any) -> None:
        self._stop = None
        if error is not None or 'refused' in (found or {}):
            self._list_names([], 0)
            self.row.set_subtitle_lines(0)  # the tool's words are read whole
            self._say(_('The repository was not read'), visible(found['refused'] if found else str(error) or _('Error occurred.')))
        elif not found:  # it went since the page was read
            self.stands(None)
        else:
            self.row.set_subtitle_lines(1)
            self._say(_('On branch {name}').format(name=visible_line(found['branch'])) if found['branch'] is not None
                      else visible_line(found['head']),
                      ngettext('{n} file not committed', '{n} files not committed', found['files']).format(n=found['files'])
                      if found['files'] else _('Nothing to commit'))
            self._list_names(found['names'], found['files'] - len(found['names']))

    def _say(self, title: str, subtitle: str) -> None:
        self.row.set_title(title)
        self.row.set_subtitle(subtitle)

    def _list_names(self, names: List[str], others: int) -> None:
        """The names in the row, which stays opened or folded as the person left it while it has any."""
        if not names and holds_focus(self.under):
            self.row.grab_focus()
        opened = self.row.get_expanded()
        self.names.set_text('\n'.join(visible_line(name) for name in names))
        self.others.set_text(_('and {n} more').format(n=others))
        self.others.set_visible(others > 0)
        if bool(names) != self.row.get_enable_expansion():
            self.row.set_enable_expansion(bool(names))  # which opens it, or folds it
            self.row.set_expanded(opened)


__all__ = ['Part', 'RepositoryPart', 'describe', 'plain_label', 'plan_row', 'spending_part', 'spending_row', 'spending_rows']
