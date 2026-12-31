"""The rows and dialogs of the notes agents keep between sessions, which the Memory page of Preferences (`memory_page`) and the
Memory panel of an agent tab's side pane (`folder_notes`) share (step 18, WP-382): a group of notes under the folder
or the project they are for with Forget All (`NoteList`), a note's row, `NoteDialog`, which writes a note or corrects one, and the question
before one is forgotten (`ask_forget`). Each write names the words shown (`engine.notes`), so that a note changed meanwhile
is left as it is. A note's words and a project's name are plain text, never markup.

**A place** (`place_of`) is as a note's record has it: None for everywhere, a folder's path, or a project (`OfProject`, step 23,
WP-438), which is told from everywhere though it has no folder."""
from gettext import gettext as _, ngettext
from typing import Any, Callable, NamedTuple, Optional, Union

from gi.repository import Adw, Gio, GLib, Gtk, Pango

from ..run_words import note_origin_words, project_title
from .mcp_clients import PageRead, _boxed, _label
from .role_picker import cut_paths
from .timeline import plain, visible_line

# The most characters of a note (`notes_store.CHARACTERS`, written out: the window's process loads no store; a test holds
# the two together).
CHARACTERS = 500


class OfProject(NamedTuple):
    """The place of a project's notes, by the project's id."""
    id: str


Where = Union[None, str, OfProject]


def place_of(note: dict) -> Where:
    """The place of a note, from its record (`notes/list`)."""
    return OfProject(note['projectId']) if note['projectId'] is not None else note['folder']


def _sent(place: Where) -> dict:
    """A place that is not everywhere, as a call names it."""
    return {'projectId': place.id} if isinstance(place, OfProject) else {'folder': place}


def one_line(text: str) -> str:
    """A note's words as they are counted and kept (`tools.memory.words_of`): on one line."""
    return ' '.join(text.split())


def _ask(parent: Optional[Gtk.Widget], heading: str, body: str, label: str, chosen: Callable[[], Any]) -> Adw.AlertDialog:
    dialog = Adw.AlertDialog(heading=heading, body=body)
    dialog.add_response('cancel', _('Cancel'))
    dialog.add_response('forget', label)
    dialog.set_response_appearance('forget', Adw.ResponseAppearance.DESTRUCTIVE)
    dialog.set_default_response('cancel')
    dialog.set_close_response('cancel')
    dialog.connect('response', lambda _dialog, choice: chosen() if choice == 'forget' else None)
    dialog.present(parent)
    return dialog


def ask_forget(parent: Optional[Gtk.Widget], words: str, chosen: Callable[[], Any]) -> Adw.AlertDialog:
    """The question before a note is forgotten, its words in it; `chosen()` on Forget."""
    return _ask(parent, _('Forget this note?'),
                '\n\n'.join([visible_line(words), _('Sessions that already read it keep it in their record.')]),
                _('Forget'), chosen)


class NoteDialog(Adw.Dialog):
    """A note to write (`note` None) or to correct: its words, how many characters they have of those they may, and where it
    belongs, one of the `folders` granted, one of the `projects` (`{id, name, archived}`) or everywhere, a new one `here` to begin
    with; a note whose folder is granted no more, or whose project is archived, may stay there. A folder's path too
    long for its room is cut at its front, its last parts whole. Save makes the call by `call(work, then)` and closes once it is
    done; a refusal is said here, the words left as typed.

    A note moved elsewhere meanwhile is shown at the place it has by then, so that a second Save moves nothing the person did
    not choose since. `archived` names the project whose panel Add Note was pressed in, where it is archived: the dialog says that
    it takes no new note, so that the place chosen in its stead is not a silent one."""

    def __init__(self, engine, call: Callable, folders: list, projects: list, note: Optional[dict] = None,
                 here: Where = None, archived: Optional[str] = None) -> None:
        super().__init__(title=_('Edit Note') if note else _('Add Note'), content_width=600)
        self.engine, self.call, self.note = engine, call, note
        self.names = {OfProject(project['id']): project_title(project['name'], project['archived']) for project in projects}
        offered = [None, *folders, *(OfProject(project['id']) for project in projects if not project['archived'])]
        here = place_of(note) if note else here if here in offered else None
        self.places: list = [*offered, *([here] if here not in offered else [])]
        self.busy = self.gone = False
        cancel = Gtk.Button(label=_('Cancel'))
        cancel.connect('clicked', lambda *_args: self.close())
        self.save = Gtk.Button(label=_('Save'), css_classes=['suggested-action'])
        self.save.connect('clicked', lambda *_args: self._save())
        bar = Adw.HeaderBar(show_start_title_buttons=False, show_end_title_buttons=False)
        bar.pack_start(cancel)
        bar.pack_end(self.save)
        self.field = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR, accepts_tab=False, top_margin=6, bottom_margin=6,
                                  left_margin=6, right_margin=6)
        self.field.update_property([Gtk.AccessibleProperty.LABEL], [_('Note')])
        self.field.get_buffer().set_text(note['words'] if note else '')
        self.count = Gtk.Label(xalign=0)
        self.place = Adw.ComboRow(title=_('Belongs To'), use_markup=False, model=Gtk.StringList.new(
            [self._named(place) for place in self.places]))
        cut_paths(self.place)
        self.place.set_selected(self.places.index(here))
        belongs = _boxed(_('Belongs To'))
        belongs.append(self.place)
        self.closed_project = _label('dim-label')
        if archived is not None:
            self.closed_project.set_text(_('{project} is archived and takes no new note.').format(project=visible_line(archived)))
            self.closed_project.set_visible(True)
        self.error = _label('error')
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_top=12, margin_bottom=12, margin_start=12,
                      margin_end=12)
        for widget in (Gtk.ScrolledWindow(child=self.field, height_request=140, css_classes=['card'],
                                          hscrollbar_policy=Gtk.PolicyType.NEVER), self.count, belongs, self.closed_project,
                       self.error):
            box.append(widget)
        view = Adw.ToolbarView(content=box)
        view.add_top_bar(bar)
        self.set_child(view)
        self.set_focus(self.field)
        self.field.get_buffer().connect('changed', lambda *_args: self._changed())
        self.place.connect('notify::selected', lambda *_args: self._changed())
        self._changed()

    def words(self) -> str:
        buffer = self.field.get_buffer()
        return one_line(buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), False))

    def _named(self, place: Where) -> str:
        return _('Everywhere') if place is None else self.names.get(place, '') if isinstance(place, OfProject) else visible_line(place)

    def _shows_place(self, place: Where) -> None:
        """Belongs To set to this place, offered from now on where it was not, by the name it has now."""
        model, title = self.place.get_model(), self._named(place)
        if place not in self.places:
            self.places.append(place)
            model.append(title)
        at = self.places.index(place)
        if model.get_string(at) != title:
            model.splice(at, 1, [title])
        self.place.set_selected(at)

    def belongs(self) -> Where:
        return self.places[self.place.get_selected()]

    def _changed(self) -> None:
        words = self.words()
        self.count.set_text(_('{0} of {1} characters used').format(len(words), CHARACTERS))
        self.count.set_css_classes(['error' if len(words) > CHARACTERS else 'dim-label', 'caption'])
        other = self.note is None or (words, self.belongs()) != (self.note['words'], place_of(self.note))
        self.save.set_sensitive(not self.busy and not self.gone and other and 0 < len(words) <= CHARACTERS)

    def _say(self, words: str) -> None:
        self.error.set_text(plain(words))
        self.error.set_visible(bool(words))

    def _save(self) -> None:
        words, place, note = self.words(), self.belongs(), self.note
        if note is None:
            sent: dict = {'words': words, **(_sent(place) if place is not None else {})}
            work = lambda: self.engine.add_note(sent)  # noqa: E731
        else:
            sent = {'id': note['id'], 'before': note['words'], **({'words': words} if words != note['words'] else {}),
                    **(_sent(place) if place != place_of(note) else {})}

            def work() -> dict:
                found = self.engine.change_note(sent)
                now = found['note']
                if not found['changed'] and now is not None and now['projectId'] is not None:  # its name as it is by now
                    found = {**found, 'project': self.engine.get_project({'id': now['projectId']})}
                return found
        self.busy = True
        self._say('')
        self._changed()

        def done(found, error) -> None:
            self.busy = False
            if error is not None:
                self._say(str(error) or _('Error occurred.'))
            elif note is None or found['changed']:
                self.close()
            elif found['note'] is None or 'project' in found and found['project'] is None:  # deleted, or its project with it
                self.gone = True
                self._say(_('This note was forgotten meanwhile.'))
            else:  # changed meanwhile: shown as it is, and Save acts on that
                was, self.note = place_of(note), found['note']
                said = [_('This note was changed meanwhile, and nothing was saved. It now reads: {words}').format(
                    words=visible_line(self.note['words']))]
                now = place_of(self.note)
                if now != was:
                    if isinstance(now, OfProject):
                        self.names[now] = project_title(found['project']['name'], found['project']['archivedAt'] is not None)
                    self._shows_place(now)
                    said.append(_('It now belongs to {place}.').format(place=self._named(now)))
                self._say('\n'.join(said))
            self._changed()
        self.call(work, done)


class NoteList(PageRead):
    """What a list of notes is made of. Its owner reads them (`_read`, `_show`, `found['every']` all there are) and draws the
    groups into `list`: `groups` are those drawn, by their place (`Where`), each with its `rows`, a row's parts by its
    note's id. `row` is the whole, over which `dialog`, the question or the dialog shown last, is presented."""
    row: Gtk.Box

    def __init__(self, context) -> None:
        super().__init__(context)
        self.found: dict = {}  # as last read; empty until then
        self.groups: dict = {}
        self.dialog: Any = None
        self.add = Gtk.Button(label=_('Add Note'), sensitive=False)
        self.list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24)

    @property
    def loaded(self) -> bool:
        return bool(self.found)

    def _clear(self) -> None:
        while (child := self.list.get_first_child()) is not None:
            self.list.remove(child)
        self.groups = {}

    def _heading(self, _place: Where, title: str, _count: int) -> Gtk.Widget:
        return Gtk.Label(label=title, xalign=0, hexpand=True, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR,
                         css_classes=['heading'], accessible_role=Gtk.AccessibleRole.HEADING)

    def _group(self, place: Where, granted: bool, notes: list, most: Optional[int] = None, project: Optional[dict] = None) -> dict:
        """Draw the notes of a place, the first `most` of them where it is given: the group's parts by name. `project`, for one's
        notes, has its `name` and whether it is `archived`."""
        title = (project_title(project['name'], project['archived']) if project is not None else
                 _('Everywhere') if place is None else visible_line(place))
        heading = self._heading(place, title, len(notes))
        every = Gtk.Button(label=_('Forget All…'), valign=Gtk.Align.CENTER, css_classes=['flat'])
        every.update_property([Gtk.AccessibleProperty.DESCRIPTION], [title])
        every.connect('clicked', lambda *_args: self._ask_all(
            {'everywhere': True} if place is None else _sent(place),
            [note for note in self.found['every'] if place_of(note) == place], project))
        head = Gtk.Box(spacing=12)
        head.append(heading)
        head.append(every)
        box, body = (Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6) for _part in range(2))
        box.append(head)
        box.append(body)
        if not granted:
            unused = _label('dim-label')
            unused.set_text(_('This folder is no longer granted. Its notes are kept and are sent to no agent.'))
            unused.set_visible(True)
            body.append(unused)
        rows: dict = {}
        if notes:
            listed = _boxed(title)
            for note in notes[:most]:
                rows[note['id']] = parts = self._made(note)
                listed.append(parts['row'])
            body.append(listed)
        self.list.append(box)
        self.groups[place] = {'title': title, 'granted': granted, 'heading': heading, 'body': body, 'forget_all': every,
                               'rows': rows}
        return self.groups[place]

    def _made(self, note: dict) -> dict:
        """A note's row, its parts by name."""
        words = Gtk.Label(label=visible_line(note['words']), xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR,
                          selectable=True)
        origin = Gtk.Label(label=plain(note_origin_words(note)), xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR,
                           css_classes=['dim-label', 'caption'])
        actions = Adw.WrapBox(child_spacing=6, line_spacing=6)
        parts: dict = {'words': words, 'origin': origin}

        def button(name: str, label: str, pressed: Callable[[], Any]) -> None:
            made = Gtk.Button(label=label, css_classes=['flat'])
            made.update_property([Gtk.AccessibleProperty.DESCRIPTION], [visible_line(note['words'])])
            made.connect('clicked', lambda *_args: pressed())
            actions.append(made)
            parts[name] = made
        if note['sessionThere']:
            button('open', _('Open Session'), lambda: self._open_session(note['contextId']))
        elif note['contextId'] is not None:
            parts['deleted'] = Gtk.Label(label=_('Its session was deleted'), css_classes=['dim-label', 'caption'], margin_end=6)
            actions.append(parts['deleted'])
        button('edit', _('Edit…'), lambda: self._edit(note))
        button('forget', _('Forget…'), lambda: self._ask_one(note))
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_top=12, margin_bottom=6, margin_start=12,
                      margin_end=12)
        for widget in (words, origin, actions):
            box.append(widget)
        parts['row'] = Gtk.ListBoxRow(child=box, activatable=False, selectable=False, focusable=False)
        return parts

    # What the person does.

    def _open_session(self, session_id: str) -> None:
        """Show the session a note was written in, as a notification's Open does, out from under Preferences."""
        app = Gio.Application.get_default()
        if app is not None:
            dialog = self.row.get_ancestor(Adw.PreferencesDialog)
            if dialog is not None:
                dialog.close()
            app.activate_action('open-session', GLib.Variant('s', session_id))

    def _call(self, work: Callable[[], Any], then: Callable[[Any, Any], Any]) -> None:
        """An engine call after those asked before it; `then(result, error)` on the main loop."""
        def made() -> None:
            result = error = None
            try:
                result = work()
            except Exception as exc:
                error = exc
            GLib.idle_add(lambda: then(result, error) and False)
        self.lane.submit(made)

    def _edit(self, note: Optional[dict], here: Where = None, archived: Optional[str] = None) -> None:
        """The dialog, once the folders granted now are read; the projects are the window's own rows, and the note's own where that
        is archived. A new note belongs to `here` to begin with; `archived` is the dialog's."""
        def opened(found, error) -> None:
            if self.closed:
                return
            if error is not None:
                self._say(str(error) or _('Error occurred.'))
                return
            own = place_of(note) if note is not None else None
            projects = [{'id': row['id'], 'name': row['name'], 'archived': row['archivedAt'] is not None}
                        for row in self.directory.projects if row['archivedAt'] is None or own == OfProject(row['id'])]
            self.dialog = NoteDialog(self.engine, self._call, [folder['path'] for folder in found['folders']], projects, note,
                                     here, archived)
            self.dialog.present(self.row)
        self._call(lambda: self.engine.list_folders(), opened)

    def _ask_one(self, note: dict) -> None:
        self.dialog = ask_forget(self.row, note['words'], lambda: self._write(
            lambda: self.engine.forget_note({'id': note['id'], 'before': note['words']})))

    def _ask_all(self, place: dict, notes: list, project: Optional[dict] = None) -> None:
        """Forget All, of the notes there are as it is asked: one that came or changed since stays."""
        count = len(notes)
        if 'folder' in place:
            asked = ngettext('Forget the {count} note for {folder}?', 'Forget all {count} notes for {folder}?', count)
        elif 'projectId' in place:
            asked = ngettext('Forget the {count} note for the project {project}?',
                             'Forget all {count} notes for the project {project}?', count)
        elif 'everywhere' in place:
            asked = ngettext('Forget the {count} note for every folder?', 'Forget all {count} notes for every folder?', count)
        else:
            asked = ngettext('Forget the {count} note there is?', 'Forget all {count} notes there are?', count)
        shown = [{'id': note['id'], 'before': note['words']} for note in notes]
        self.dialog = _ask(self.row, asked.format(
            count=count, folder=visible_line(place.get('folder', '')), project=visible_line(project['name'] if project else '')),
                           ngettext('Sessions that already read it keep it in their record.',
                                    'Sessions that already read them keep them in their record.', count),
                           _('Forget All'), lambda: self._write(
                               lambda: self.engine.forget_all_notes({**place, 'shown': shown})))


__all__ = ['CHARACTERS', 'NoteDialog', 'NoteList', 'OfProject', 'Where', 'ask_forget', 'one_line', 'place_of']
