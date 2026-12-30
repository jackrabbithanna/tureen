"""The notes of an agent tab's Memory panel (step 18, WP-382; in the side pane, under the switch Memory, since step 22, WP-427):
those of the folders chosen under the tab's task, which a run of the tab is sent (`agent.notes`), to be read, corrected
and forgotten beside the run, with the rows and dialogs of Preferences' Memory page (`note_rows`) and the same calls.

**The groups,** in the order a run is sent them: the working folder's, the project's the tab is in, by its name (step 23, WP-438;
`show_project`, told by the tab's `project_button`), each further folder's, then Everywhere, which alone there is with no folder chosen
and no project. A folder's is that of the granted folder that holds it (`agent_folders.holder`), as a run finds it, so two folders under one
grant are one group; a chosen folder no grant holds has one only where there are notes of that very folder, which says that
none is sent. A note of any other folder or project is not here. Each group is headed by its path or name and how many notes it has, folds away,
Everywhere folded to begin with, and shows its newest `FIRST` until Show All; both are kept while the tab lives.

**Read** (`notes/list`, whole, and the setting `agent.memory`) as the section comes to be seen, and while it is, for each notice
of the notes, of the granted folders and of that setting, and as the folders chosen change: never while the pane is closed
or shows another panel, after which it is read as it is seen again; whether the tab's lower part is folded is nothing to it.
A read that fails, of the notes or of the granted folders, is said, with Try Again.

Lines say where memory is off, for the agent or for every agent, that the notes are not sent; and while a run is under way,
which has the notes it began with, that a change reaches the next one: the folders are locked then, the notes are not."""
from gettext import gettext as _, ngettext
from typing import Optional

from gi.repository import Adw, Gtk, Pango

from ..settings_registry import MEMORY
from .agent_folders import failed_words
from .mcp_clients import _label
from .note_rows import NoteList, OfProject, Where, place_of
from .notes_read import OPEN_MEMORY

# How many notes of a group are shown before Show All.
FIRST = 5


class _Heading(Gtk.Expander):
    """A group's heading, as high as its path needs on several lines: GTK's own asks for the height of one line whatever its
    width, and the notes would lie over the rest."""

    def do_get_request_mode(self) -> Gtk.SizeRequestMode:
        return Gtk.SizeRequestMode.HEIGHT_FOR_WIDTH


class FolderNotes(NoteList):
    """See the module. `picker` is the tab's `FolderPicker`, whose choice is read and never changed here."""

    def __init__(self, context, picker, project: Optional[dict] = None) -> None:
        super().__init__(context)
        self.picker = picker
        self.project = self._named(project)  # the tab's: `id`, `name` and whether it is `archived`; None for none
        self.failed = False  # the last read failed
        self.agent_on, self.running = True, False  # as the tab says (`tell`)
        self.opened: dict = {}  # whether a group is open, by its place, once the person folded or opened it
        self.whole: set = set()  # the groups that show all their notes
        self._drawn: Optional[tuple] = None  # what the groups were drawn of
        self.add.connect('clicked', lambda *_args: self._edit(
            None, self._begins(), self.project['name'] if self.project is not None and self.project['archived'] else None))
        self.open_memory = Gtk.Button(label=_('Open Memory'), action_name=OPEN_MEMORY)
        buttons = Adw.WrapBox(child_spacing=6, line_spacing=6)
        buttons.append(self.add)
        buttons.append(self.open_memory)
        self.off, self.later = _label('dim-label'), _label('dim-label')
        self.later.set_text(_('A run is under way, with the notes it began with. A change here reaches the next run.'))
        self.try_again = Gtk.Button(label=_('Try Again'), halign=Gtk.Align.START, visible=False)
        self.try_again.connect('clicked', lambda *_args: self._try_again())
        self.list.set_spacing(12)
        self.row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        for widget in (buttons, self.off, self.later, self.notice, self.try_again, self.list):
            self.row.append(widget)
        self._disconnect = [self.directory.connect('notes', self.refresh),
                            self.directory.connect('folders', self.refresh),
                            self.directory.connect('settings', self._settings)]
        picker.connect('listed', lambda *_args: self._listed())
        picker.connect('changed', lambda *_args: self.chosen())
        self.row.connect('map', lambda *_args: self.refresh())

    # What the tab says.

    def tell(self, agent_on: bool, running: bool) -> None:
        """Whether the tab's agent has memory, and whether a run of it is under way."""
        self.agent_on, self.running = agent_on, running
        self._lines()

    @staticmethod
    def _named(project: Optional[dict]) -> Optional[dict]:
        return None if project is None else {'id': project['id'], 'name': project['name'], 'archived': project['archivedAt'] is not None}

    def show_project(self, project: Optional[dict]) -> None:
        """The tab is in this project now (its row, as `projects/list` gives it), or it is named or archived anew; None for none."""
        project, was = self._named(project), self.project
        if project != was:
            self.project = project
            self.draw()

    def chosen(self) -> None:
        """The folders chosen are others."""
        self.draw()
        self.refresh()

    # Reading.

    def refresh(self) -> None:
        if self.row.get_mapped():  # else it is read as it is seen
            super().refresh()

    def _settings(self, keys) -> None:
        if MEMORY in (keys or ()):
            self.refresh()

    def _try_again(self) -> None:
        self.picker.refresh()
        self.refresh()

    def _read(self) -> dict:
        return {'every': self.engine.list_notes()['notes'],
                'on': self.engine.get_settings({'keys': [MEMORY]})['values'][MEMORY]['value']}

    def _done(self, found, error, writes) -> bool:
        if self.failed and found is not None and not self.closed:
            self._say(failed_words() if self.picker.failed else '')
        self.failed = found is None
        self.try_again.set_visible(self.failed or self.picker.failed)
        return super()._done(found, error, writes)

    def _listed(self) -> None:
        """The granted folders were read, or could not be: said here too, since their page may be out of view."""
        if self.closed:
            return
        if not self.failed and self.picker.failed:
            self._say(failed_words())
        elif not self.failed and self.notice.get_text() == failed_words():
            self._say('')
        self.try_again.set_visible(self.failed or self.picker.failed)
        self.draw()

    def _show(self, found: dict) -> None:
        self.found = found
        self.draw()
        self._lines()

    # Drawing.

    def _lines(self) -> None:
        said = [] if self.found.get('on', True) else [
            _('Memory is off for every agent: these notes are sent to none. Turn it on with the switch at the top of the Memory '
              'page of Preferences.')]
        if not self.agent_on:
            said.append(_('Memory is off for this agent: these notes are not sent to it. Turn it on with the switch Memory '
                          'above.'))
        self.off.set_text('\n'.join(said))
        self.off.set_visible(bool(said))
        self.later.set_visible(self.running and not said)

    def _grant(self, path: Optional[str]) -> Optional[str]:
        """The path of the granted folder that holds `path`; None for none."""
        grant = self.picker.holder(path)
        return grant['path'] if grant is not None else None

    def _begins(self) -> Where:
        """Where a new note belongs to begin with: the working folder's grant, else the tab's project, which takes none while it is archived
        (the dialog says so): then everywhere."""
        grant = self._grant(self.picker.working)
        return grant if grant is not None or self.project is None or self.project['archived'] else OfProject(self.project['id'])

    def _places(self) -> list:
        """The groups there are, each (place, whether it is granted, the project for its own), in the order a run is sent them."""
        held = {place_of(note) for note in self.found['every']}
        places: dict = {}

        def folder(path: Optional[str]) -> None:
            grant = self._grant(path)
            if grant is not None:
                places.setdefault(grant, True)
            elif path in held and path is not None:
                places.setdefault(path, False)
        folder(self.picker.working)
        if self.project is not None:
            places[OfProject(self.project['id'])] = True
        for path in self.picker.further:
            folder(path)
        return [(place, granted, self.project if isinstance(place, OfProject) else None)
                for place, granted in [*places.items(), (None, True)]]

    def draw(self) -> None:
        """The groups drawn, once the notes and the granted folders are read, and again where they are others."""
        if self.closed or not self.loaded or not self.picker.loaded:
            return
        self.add.set_sensitive(True)
        places = [(place, granted, [note for note in self.found['every'] if place_of(note) == place], project)
                  for place, granted, project in self._places()]
        drawn = (places, set(self.whole))
        if drawn == self._drawn:
            return
        self._drawn = drawn
        self._clear()
        for place, granted, notes, project in places:
            self._group(place, granted, notes, None if place in self.whole else FIRST, project)

    def _heading(self, place: Where, title: str, count: int) -> Gtk.Widget:
        """The heading folds its group: the arrow, the path or the name and how many notes it has."""
        counted = ngettext('{count} note', '{count} notes', count).format(count=count)
        named = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        named.append(Gtk.Label(label=title, xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, css_classes=['heading']))
        named.append(Gtk.Label(label=counted, xalign=0, css_classes=['dim-label', 'caption']))
        made = _Heading(label_widget=named, expanded=self.opened.get(place, place is not None), hexpand=True,
                        valign=Gtk.Align.CENTER)
        made.update_property([Gtk.AccessibleProperty.LABEL], [f'{title}, {counted}'])
        return made

    def _group(self, place: Where, granted: bool, notes: list, most: Optional[int] = None, project: Optional[dict] = None) -> dict:
        group = super()._group(place, granted, notes, most, project)
        heading, body = group['heading'], group['body']

        def folded(*_args) -> None:
            self.opened[place] = heading.get_expanded()
            body.set_visible(heading.get_expanded())
        body.set_visible(heading.get_expanded())
        heading.connect('notify::expanded', folded)
        group['forget_all'].set_visible(bool(notes))
        if not notes:
            empty = _label('dim-label')
            empty.set_text(_('No notes yet. An agent asks before it saves one.'))
            empty.set_visible(True)
            body.append(empty)
        elif most is not None and len(notes) > most:
            group['show_all'] = Gtk.Button(label=_('Show All'), halign=Gtk.Align.CENTER, css_classes=['flat'])
            group['show_all'].update_property([Gtk.AccessibleProperty.DESCRIPTION], [group['title']])
            group['show_all'].connect('clicked', lambda *_args: self._show_whole(place, notes[most]['id']))
            body.append(group['show_all'])
        return group

    def _show_whole(self, place: Where, first: str) -> None:
        """Every note of the group, the keyboard at the first of those that were not shown."""
        self.whole.add(place)
        self.draw()
        parts = self.groups[place]['rows'].get(first)
        if parts is not None:
            parts['edit'].grab_focus()

    def close(self) -> None:
        super().close()
        if self.dialog is not None and self.dialog.get_mapped():
            self.dialog.force_close()


__all__ = ['FIRST', 'FolderNotes']
