"""The notes agents keep between sessions, as the person sees them on the Memory page of Preferences (step 17, WP-375;
`engine.notes`): each under the granted folder it is for, by its path, under the project it is for, by its name (step 23, WP-438),
or under Everywhere, the newest first, with its words
whole, who wrote it and when.

Each may be corrected or moved (`NoteDialog`, which writes a new one too), forgotten once asked (`ask_forget`), and the session
it was written in opened while there is one. Forget All is for a folder, for a project, for everywhere, and at the page's end for
everything, asked first with the count. A change and a forgetting name the words shown, so that a note changed meanwhile is
left as it is: the dialog then says how it reads now, and Forget All leaves what came since. A folder whose grant was taken away
says so: its notes are kept and sent to no agent. The rows and the dialogs are `note_rows`', which an agent tab's Memory panel
has too (`folder_notes`).

The search is the engine's (`notes/list`'s `query`), as an agent's `recall` finds them; the counts are of every note there is.
The page is read again for each notice of the notes, of the granted folders and of the projects. A note's words are plain text, never markup."""
from gettext import gettext as _

from gi.repository import Gtk

from .mcp_clients import _label
from .note_rows import NoteList, OfProject, place_of


class MemoryNotes(NoteList):
    """See the module."""

    def __init__(self, context) -> None:
        super().__init__(context)
        self.query = ''  # what is searched for, taken on the main loop
        self.search = Gtk.SearchEntry(placeholder_text=_('Search Notes'), hexpand=True)
        self.search.update_property([Gtk.AccessibleProperty.LABEL], [_('Search Notes')])
        self.search.connect('search-changed', self._searched)
        self.add.connect('clicked', lambda *_args: self._edit(None))
        head = Gtk.Box(spacing=12)
        head.append(self.search)
        head.append(self.add)
        self.empty = _label('dim-label')
        self.forget_all = Gtk.Button(label=_('Forget All Notes…'), halign=Gtk.Align.CENTER, visible=False,
                                     css_classes=['destructive-action'])
        self.forget_all.connect('clicked', lambda *_args: self._ask_all({'all': True}, self.found['every']))
        self.row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        for widget in (head, self.notice, self.empty, self.list, self.forget_all):
            self.row.append(widget)
        self._disconnect = [self.directory.connect('notes', self.refresh),
                            self.directory.connect('folders', self.refresh),
                            self.directory.connect('projects', self.refresh)]
        self.refresh()

    def _searched(self, _entry: Gtk.SearchEntry) -> None:
        self.query = self.search.get_text().strip()
        self.refresh()

    def _read(self) -> dict:
        query, listing = self.query, self.engine.list_notes()
        shown = self.engine.list_notes({'query': query})['notes'] if query else listing['notes']
        return {'every': listing['notes'], 'folders': listing['folders'], 'projects': listing['projects'], 'shown': shown}

    def _show(self, found: dict) -> None:
        if found == self.found:
            return
        self.found = found
        self.add.set_sensitive(True)
        self._clear()
        for place, granted, project in [*((each['folder'], each['granted'], None) for each in found['folders']),
                                        *((OfProject(each['projectId']), True, each) for each in found['projects']),
                                        (None, True, None)]:
            notes = [note for note in found['shown'] if place_of(note) == place]
            if notes:
                self._group(place, granted, notes, project=project)
        self.empty.set_text(_('No note holds every word of your search.') if found['every'] else
                            _('No notes yet. An agent asks before it saves one.'))
        self.empty.set_visible(not self.groups)
        self.forget_all.set_visible(bool(found['every']))


__all__ = ['MemoryNotes']
