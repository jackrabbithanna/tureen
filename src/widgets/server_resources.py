"""From a Server (step 17, WP-367): the dialog in which a person chooses something an outside MCP server offers to read.

It asks the engine for the server's list, filtered as the words are typed (`servers/resources`), and, where what is chosen
is to be used here, for the one chosen (`servers/readResource`), a copy of which it shows as it can be attached. One such
question waits at a time: another, Cancel and closing give it up, in the engine too. Every word of a server is set as plain
text.

**What is done with what was chosen** is whoever opens it to say, before it is presented:
- `offer_attach(attach, refusal)`: a resource is read and previewed, and **Attach**, the default button, gives it as `Found`;
- `offer_insert(insert)`: nothing is read; **Insert** gives where it is (`attached_text.Served`);
- `add_action(label, pressed, refusal)`: one more button in the foot, before the default one, for what was read."""
from gettext import gettext as _, ngettext
from typing import Any, Callable, NamedTuple, Optional

from gi.repository import Adw, GLib, Gtk, Pango

from .. import attached_text, image_files, sent_files
from ..attached_text import Served
from ..engine.artifacts import read_whole
from ..engine.errors import ServerReadError
from ..mcp import addresses
from ..notifications import plain
from .search import searchable

# How much of a text its preview shows, in characters.
SHOWN_MOST = 2000


class Found(NamedTuple):
    """A resource as it was read: its kind (`text`, `image`, `pdf`), its bytes and media type, and where it came from. What a
    view needs to show it: an image's `texture`, a PDF's `pages`."""
    kind: str
    data: bytes
    media: str
    served: Served
    texture: Any = None
    pages: int = 0


class _Action(NamedTuple):
    button: Gtk.Button
    pressed: Callable[[Found], Any]
    refusal: Callable[[str], str]


def _label(words: str = '', *classes: str, **given: Any) -> Gtk.Label:
    return Gtk.Label(label=words, xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, css_classes=list(classes), **given)


class ServerResourcesDialog(Adw.Dialog):
    """See the module. `servers`: those to choose from, each its `id` and `name`. `found` is what was read last, None while
    there is nothing to use; `chosen`, where nothing is read, what Insert would write."""

    def __init__(self, directory: Any, engine: Any, servers: list) -> None:
        super().__init__(title=_('From a Server'), content_width=640, content_height=640)
        self.directory, self.engine, self.servers = directory, engine, servers
        self.found: Optional[Found] = None
        self.chosen: Optional[Served] = None
        self.insert: Optional[Callable[[Served], None]] = None
        self.actions: list = []
        self.default: Optional[Gtk.Button] = None
        self.count = 0
        self._stop: Optional[Callable[[], None]] = None
        self._entries: list = []

        self.picker = Gtk.DropDown(model=Gtk.StringList.new([plain(server['name']) for server in servers]),
                                   visible=len(servers) > 1, tooltip_text=_('Server'))
        self.picker.update_property([Gtk.AccessibleProperty.LABEL], [_('Server')])
        searchable(self.picker)
        self.search = Gtk.SearchEntry(placeholder_text=_('Search what the server offers'), hexpand=True)
        self.search.update_property([Gtk.AccessibleProperty.LABEL], [_('Search what the server offers')])
        self.spinner = Adw.Spinner(visible=False, valign=Gtk.Align.CENTER)
        self.spinner.update_property([Gtk.AccessibleProperty.LABEL], [_('Waiting for the server')])
        top = Gtk.Box(spacing=6)
        for child in (self.picker, self.search, self.spinner):
            top.append(child)

        self.rows = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE, css_classes=['boxed-list'],
                                valign=Gtk.Align.START, visible=False)
        self.rows.update_property([Gtk.AccessibleProperty.LABEL], [_('What the server offers')])
        self.rows.connect('row-activated', self._activated)
        self.more = Gtk.Button(label=_('Load More'), halign=Gtk.Align.CENTER, visible=False)
        self.more.connect('clicked', lambda _button: self._list(len(self._entries)))
        self.cut = _label(_('and more, which were not read'), 'dim-label', visible=False)
        self.empty = _label('', 'dim-label', visible=False)
        listed = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_top=2, margin_bottom=2,
                         margin_start=2, margin_end=2)
        for child in (self.rows, self.more, self.cut, self.empty):
            listed.append(child)

        self.said = _label('', 'error', visible=False, selectable=True)
        self.heading = _label('', 'heading')
        self.text = _label('', selectable=True)
        self.picture = Gtk.Picture(content_fit=Gtk.ContentFit.SCALE_DOWN, can_shrink=True, height_request=200)
        self.note = _label('', 'dim-label')
        shown = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_top=6, margin_bottom=6, margin_start=6,
                        margin_end=6)
        for child in (self.heading, self.note, self.picture, self.text):
            shown.append(child)
        self.preview = Gtk.ScrolledWindow(child=shown, hscrollbar_policy=Gtk.PolicyType.NEVER, css_classes=['card'],
                                          min_content_height=230, visible=False)
        self.preview.update_property([Gtk.AccessibleProperty.LABEL], [_('Preview')])

        self.cancel = Gtk.Button(label=_('Cancel'))
        self.cancel.connect('clicked', lambda _button: self.close())
        self.foot = Gtk.Box(spacing=6, margin_top=6)
        self.foot.append(self.cancel)
        self.foot.append(Gtk.Box(hexpand=True))
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_top=6, margin_bottom=12, margin_start=12,
                      margin_end=12)
        for child in (top, Gtk.ScrolledWindow(child=listed, hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True),
                      self.said, self.preview, self.foot):
            box.append(child)
        toolbar = Adw.ToolbarView(content=box)
        toolbar.add_top_bar(Adw.HeaderBar())
        self.set_child(toolbar)
        self.set_focus(self.search)
        self.picker.connect('notify::selected', self._another)
        self.search.connect('search-changed', lambda *_args: self._list())
        self.connect('closed', lambda *_args: self._give_up())
        self._list()

    # What is done with what was chosen.

    def offer_attach(self, attach: Callable[[Found], str], refusal: Callable[[str], str] = lambda _kind: '') -> None:
        """**Attach**, the default button: `attach(found)` gives why it was not attached, or '' for the dialog to close;
        `refusal(kind)` says beforehand why a resource of that kind cannot be, or ''."""
        self._default(self.add_action(_('Attach'), attach, refusal))

    def offer_insert(self, insert: Callable[[Served], None]) -> None:
        """**Insert**, the default button, and no preview: what is chosen is only named, and no resource is read."""
        self.insert = insert
        button = Gtk.Button(label=_('Insert'), sensitive=False)
        button.connect('clicked', lambda _button: self._insert(self.chosen))
        self.insert_button = button
        self.foot.append(button)
        self._default(button)

    def add_action(self, label: str, pressed: Callable[[Found], Any],
                   refusal: Callable[[str], str] = lambda _kind: '') -> Gtk.Button:
        """A button in the foot for what was read, sensitive once its preview stands and `refusal(kind)` says nothing:
        `pressed(found)` gives why nothing came of it, in words that are shown, or '' (or None) for the dialog to close."""
        button = Gtk.Button(label=label, sensitive=False)

        def clicked(_button) -> None:
            if self.found is not None:
                words = pressed(self.found)
                if words:
                    self._say(words)
                else:
                    self.close()
        button.connect('clicked', clicked)
        self.actions.append(_Action(button, pressed, refusal))
        if self.default is None:
            self.foot.append(button)
        else:
            self.foot.insert_child_after(button, self.default.get_prev_sibling())
        return button

    def _default(self, button: Gtk.Button) -> None:
        self.default = button
        button.add_css_class('suggested-action')
        self.set_default_widget(button)

    # Asking, one question at a time.

    @property
    def server(self) -> dict:
        return self.servers[self.picker.get_selected()]

    def _give_up(self) -> None:
        stop, self._stop = self._stop, None
        if stop is not None:
            stop()
        self.spinner.set_visible(False)

    def _ask(self, call: Callable, params: dict, done: Callable) -> None:
        self._give_up()
        self._say('')
        self.spinner.set_visible(True)

        def answered(result, error) -> None:
            self._stop = None
            self.spinner.set_visible(False)
            if error is None:
                done(result)
            elif isinstance(error, ServerReadError) and (error.data or {}).get('code') == 'refused':
                self._say(_('The server {name} said: {words}').format(name=name, words=error))
            else:
                self._say(str(error) or _('Error occurred.'))
        name = self.server['name']
        self._stop = self.directory.ask_server(self.server['id'], call, dict(params, id=self.server['id']), answered)

    def _say(self, words: str) -> None:
        self.said.set_text(plain(words))
        self.said.set_visible(bool(words))

    # The list.

    def _another(self, *_args) -> None:
        """Another server was picked."""
        self._fill([])
        self._list()

    def _list(self, offset: int = 0) -> None:
        """Ask for the list, as the words typed filter it, from `offset` on; what was chosen of the one before goes."""
        if not offset:
            self._show(None)
        query = self.search.get_text().strip()
        self._ask(self.engine.list_server_resources, {'offset': offset, **({'query': query} if query else {})},
                  lambda found: self._listed(found, query))

    def _listed(self, found: dict, query: str) -> None:
        self._fill(found['resources'], added=bool(found['offset']))
        self.count = found['count']
        self.more.set_visible(len(self._entries) < found['count'])
        self.cut.set_visible(found['cut'])
        self.empty.set_text(_('Nothing it offers holds these words.') if query else _('This server offers nothing to read.'))
        self.empty.set_visible(not self._entries)

    def _fill(self, entries: list, added: bool = False) -> None:
        if not added:
            self.rows.remove_all()
            self._entries = []
            for widget in (self.more, self.cut, self.empty):
                widget.set_visible(False)
        for entry in entries:
            self._entries.append(entry)
            self.rows.append(self._template(entry) if entry['isTemplate'] else self._resource(entry))
        self.rows.set_visible(bool(self._entries))

    @staticmethod
    def _named(entry: dict) -> str:
        return plain(entry['name'] or entry['address'])

    def _resource(self, entry: dict) -> Gtk.ListBoxRow:
        lines = [plain(entry['address'])] + ([plain(entry['mediaType'])] if entry['mediaType'] else [])
        row = Adw.ActionRow(use_markup=False, title=self._named(entry), subtitle=' · '.join(lines), activatable=True,
                            subtitle_lines=2, title_lines=1, tooltip_text=plain(entry['description']) or None)
        return row

    def _template(self, entry: dict) -> Gtk.ListBoxRow:
        """A template: its name and its form, a field for each of its blanks, and the button that opens what they make."""
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_top=8, margin_bottom=8, margin_start=12,
                      margin_end=12)
        box.append(_label(self._named(entry)))
        box.append(_label(plain(entry['address']), 'dim-label', 'caption'))
        row = Gtk.ListBoxRow(child=box, activatable=False, selectable=False, focusable=False,
                             tooltip_text=plain(entry['description']) or None)
        if entry['blanks'] is None:
            box.append(_label(_('Tureen does not read this form of address, so it cannot be opened.'), 'dim-label'))
            return row
        fields: dict = {}
        button = Gtk.Button(label=_('Insert') if self.insert is not None else _('Open'), halign=Gtk.Align.END)

        def address() -> Optional[str]:
            return addresses.filled(entry['address'], {name: field.get_text().strip() for name, field in fields.items()})

        def opened(*_args) -> None:
            made = address()
            if made is None:
                return
            if self.insert is not None:
                self._insert(self._where(entry, made))
            else:
                self.rows.unselect_all()
                self._read(entry, made)
        for name in entry['blanks']:
            field = fields[name] = Gtk.Entry(hexpand=True)
            line = Gtk.Box(spacing=6)
            line.append(Gtk.Label(label=plain(name), xalign=0, mnemonic_widget=field))
            field.update_property([Gtk.AccessibleProperty.LABEL], [plain(name)])
            line.append(field)
            box.append(line)
            field.connect('changed', lambda *_args: button.set_sensitive(address() is not None))
            field.connect('activate', opened)
        button.set_sensitive(address() is not None)
        button.connect('clicked', opened)
        box.append(button)
        return row

    def _where(self, entry: dict, address: str) -> Served:
        return Served(plain(entry['name'] or address), plain(self.server['name']), address)

    def _activated(self, _rows, row: Gtk.ListBoxRow) -> None:
        entry = self._entries[row.get_index()]
        if self.insert is None:
            self._read(entry, entry['address'])
            return
        self.chosen = self._where(entry, entry['address'])
        self.insert_button.set_sensitive(True)
        self.insert_button.grab_focus()

    def _insert(self, served: Optional[Served]) -> None:
        if served is not None and self.insert is not None:
            self.close()
            self.insert(served)

    # The one chosen.

    def _read(self, entry: dict, address: str) -> None:
        """Read the resource at `address` and show it."""
        self._show(None)
        engine, served = self.engine, self._where(entry, address)

        def read(params: dict) -> tuple:
            made = engine.read_server_resource(params)
            if made['kind'] == 'none':
                return None, made['why'], made['left']
            data, media = read_whole(engine, made['artifactId'])
            kind, texture, pages = made['kind'], None, 0
            try:
                if kind == 'image':
                    texture = image_files.texture(data)
                elif kind == 'pdf':
                    pages = sent_files.pdf_pages(data, served.name)
            except GLib.Error as exc:
                return None, exc.message, made['left']
            except ValueError as exc:
                return None, str(exc), made['left']
            return Found(kind, data, media, served._replace(size=len(data)), texture, pages), '', made['left']
        self._ask(read, {'address': address}, lambda answer: self._show(answer[0], answer[1], answer[2], served.name))

    def _show(self, found: Optional[Found], why: str = '', left: int = 0, heading: str = '') -> None:
        """The preview of `found`, or `why` it cannot be used; with neither, nothing."""
        self.found, self.chosen = found, None
        if self.insert is not None:
            self.insert_button.set_sensitive(False)
        refused = []
        for action in self.actions:
            words = action.refusal(found.kind) if found is not None else ''
            action.button.set_sensitive(found is not None and not words)
            if words and words not in refused:
                refused.append(words)
        self.preview.set_visible(found is not None or bool(why))
        self.heading.set_text(plain(heading))
        kind = found.kind if found is not None else ''
        notes = [why, *refused]
        text = ''
        if found is not None and kind == 'text':
            text = attached_text.as_text(found.data[:4 * SHOWN_MOST + 4])[:SHOWN_MOST]
            notes.insert(0, attached_text.size_words(len(found.data)))
        elif found is not None and kind == 'pdf':
            notes.insert(0, ngettext('{0} page', '{0} pages', found.pages).format(found.pages))
        if left:
            notes.append(ngettext('{n} more part is not attached', '{n} more parts are not attached', left).format(n=left))
        self.note.set_text(plain('\n'.join(note for note in notes if note)))
        self.note.set_visible(bool(self.note.get_text()))
        self.text.set_text(plain(text))
        self.text.set_visible(bool(text))
        self.picture.set_paintable(found.texture if found is not None else None)
        self.picture.set_visible(kind == 'image')
        if self.default is not None and self.default.get_sensitive() and self.search.get_focus_child() is None:
            self.default.grab_focus()  # but not from under what is typed
