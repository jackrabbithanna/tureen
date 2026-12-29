"""The rows and dialogs of the notes agents keep between sessions, which the Memory page of Preferences (`memory_page`) and the
Memory panel of an agent tab's side pane (`folder_notes`) share (step 18, WP-382): a group of notes under the folder
they are for with Forget All (`NoteList`), a note's row, `NoteDialog`, which writes a note or corrects one, and the question
before one is forgotten (`ask_forget`). Each write names the words shown (`engine.notes`), so that a note changed meanwhile
is left as it is. A note's words are plain text, never markup."""
from gettext import gettext as _, ngettext
from typing import Any, Callable, Optional

from gi.repository import Adw, Gio, GLib, Gtk, Pango

from ..run_words import note_origin_words
from .mcp_clients import PageRead, _boxed, _label
from .role_picker import ticked_rows
from .timeline import plain, visible_line

# The most characters of a note (`notes_store.CHARACTERS`, written out: the window's process loads no store; a test holds
# the two together).
CHARACTERS = 500
# The most characters' width a row of the open list of folders takes: about the width of `NoteDialog`.
PATH_CHARS = 60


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
    belongs, one of the `folders` granted or everywhere, a new one `here` to begin with; a note whose folder is granted no more
    may stay there. A folder's path too long for its room is cut at its front, its last parts whole. Save makes
    the call by `call(work, then)` and closes once it is done; a refusal is said here, the words left as typed."""

    def __init__(self, engine, call: Callable, folders: list, note: Optional[dict] = None,
                 here: Optional[str] = None) -> None:
        super().__init__(title=_('Edit Note') if note else _('Add Note'), content_width=600)
        self.engine, self.call, self.note = engine, call, note
        here = note['folder'] if note else here if here in folders else None
        self.places: list = [None, *folders, *([here] if here is not None and here not in folders else [])]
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
            [_('Everywhere') if path is None else visible_line(path) for path in self.places]))
        closed = Gtk.SignalListItemFactory()
        closed.connect('setup', lambda _factory, item: item.set_child(
            Gtk.Label(ellipsize=Pango.EllipsizeMode.START, xalign=0)))
        closed.connect('bind', lambda _factory, item: item.get_child().set_text(item.get_item().get_string()))
        self.place.set_factory(closed)
        self.place.set_list_factory(ticked_rows(self.place, ellipsize=Pango.EllipsizeMode.START,
                                                max_width_chars=PATH_CHARS))
        self.place.set_selected(self.places.index(here))
        belongs = _boxed(_('Belongs To'))
        belongs.append(self.place)
        self.error = _label('error')
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_top=12, margin_bottom=12, margin_start=12,
                      margin_end=12)
        for widget in (Gtk.ScrolledWindow(child=self.field, height_request=140, css_classes=['card'],
                                          hscrollbar_policy=Gtk.PolicyType.NEVER), self.count, belongs, self.error):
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

    def folder(self) -> Optional[str]:
        return self.places[self.place.get_selected()]

    def _changed(self) -> None:
        words = self.words()
        self.count.set_text(_('{0} of {1} characters used').format(len(words), CHARACTERS))
        self.count.set_css_classes(['error' if len(words) > CHARACTERS else 'dim-label', 'caption'])
        other = self.note is None or (words, self.folder()) != (self.note['words'], self.note['folder'])
        self.save.set_sensitive(not self.busy and not self.gone and other and 0 < len(words) <= CHARACTERS)

    def _say(self, words: str) -> None:
        self.error.set_text(plain(words))
        self.error.set_visible(bool(words))

    def _save(self) -> None:
        words, folder, note = self.words(), self.folder(), self.note
        if note is None:
            sent: dict = {'words': words, **({'folder': folder} if folder is not None else {})}
            work = lambda: self.engine.add_note(sent)  # noqa: E731
        else:
            sent = {'id': note['id'], 'before': note['words'], **({'words': words} if words != note['words'] else {}),
                    **({'folder': folder} if folder != note['folder'] else {})}
            work = lambda: self.engine.change_note(sent)  # noqa: E731
        self.busy = True
        self._say('')
        self._changed()

        def done(found, error) -> None:
            self.busy = False
            if error is not None:
                self._say(str(error) or _('Error occurred.'))
            elif note is None or found['changed']:
                self.close()
            elif found['note'] is None:
                self.gone = True
                self._say(_('This note was forgotten meanwhile.'))
            else:  # changed meanwhile: shown as it is, and Save acts on that
                self.note = found['note']
                self._say(_('This note was changed meanwhile, and nothing was saved. It now reads: {words}').format(
                    words=visible_line(self.note['words'])))
            self._changed()
        self.call(work, done)


class NoteList(PageRead):
    """What a list of notes is made of. Its owner reads them (`_read`, `_show`, `found['every']` all there are) and draws the
    groups into `list`: `groups` are those drawn, by folder (None: everywhere), each with its `rows`, a row's parts by its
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

    def _heading(self, _folder: Optional[str], title: str, _count: int) -> Gtk.Widget:
        return Gtk.Label(label=title, xalign=0, hexpand=True, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR,
                         css_classes=['heading'], accessible_role=Gtk.AccessibleRole.HEADING)

    def _group(self, folder: Optional[str], granted: bool, notes: list, most: Optional[int] = None) -> dict:
        """Draw a folder's notes, the first `most` of them where it is given: the group's parts by name."""
        title = _('Everywhere') if folder is None else visible_line(folder)
        heading = self._heading(folder, title, len(notes))
        every = Gtk.Button(label=_('Forget All…'), valign=Gtk.Align.CENTER, css_classes=['flat'])
        every.update_property([Gtk.AccessibleProperty.DESCRIPTION], [title])
        every.connect('clicked', lambda *_args: self._ask_all(
            {'everywhere': True} if folder is None else {'folder': folder},
            [note for note in self.found['every'] if note['folder'] == folder]))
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
        self.groups[folder] = {'title': title, 'granted': granted, 'heading': heading, 'body': body, 'forget_all': every,
                               'rows': rows}
        return self.groups[folder]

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

    def _edit(self, note: Optional[dict], here: Optional[str] = None) -> None:
        """The dialog, once the folders granted now are read; a new note belongs to `here` to begin with."""
        def opened(found, error) -> None:
            if self.closed:
                return
            if error is not None:
                self._say(str(error) or _('Error occurred.'))
                return
            self.dialog = NoteDialog(self.engine, self._call, [folder['path'] for folder in found['folders']], note,
                                     here)
            self.dialog.present(self.row)
        self._call(lambda: self.engine.list_folders(), opened)

    def _ask_one(self, note: dict) -> None:
        self.dialog = ask_forget(self.row, note['words'], lambda: self._write(
            lambda: self.engine.forget_note({'id': note['id'], 'before': note['words']})))

    def _ask_all(self, place: dict, notes: list) -> None:
        """Forget All, of the notes there are as it is asked: one that came or changed since stays."""
        count = len(notes)
        if 'folder' in place:
            asked = ngettext('Forget the {count} note for {folder}?', 'Forget all {count} notes for {folder}?', count)
        elif 'everywhere' in place:
            asked = ngettext('Forget the {count} note for every folder?', 'Forget all {count} notes for every folder?', count)
        else:
            asked = ngettext('Forget the {count} note there is?', 'Forget all {count} notes there are?', count)
        shown = [{'id': note['id'], 'before': note['words']} for note in notes]
        self.dialog = _ask(self.row, asked.format(count=count, folder=visible_line(place.get('folder', ''))),
                           ngettext('Sessions that already read it keep it in their record.',
                                    'Sessions that already read them keep them in their record.', count),
                           _('Forget All'), lambda: self._write(
                               lambda: self.engine.forget_all_notes({**place, 'shown': shown})))


__all__ = ['CHARACTERS', 'NoteDialog', 'NoteList', 'ask_forget', 'one_line']
