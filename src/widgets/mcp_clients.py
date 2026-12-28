"""The rows of Preferences' MCP clients page that are not a descriptor's (its agents have a module of their own,
`mcp_agents`): which of Tureen's tools outside clients are offered, which models they may use, which collections they may
search and read, and MCP over HTTP. Each reads and writes through the engine's calls on a lane of its own, one
call after another in the order made, and reads again on the notice of a change made anywhere.

- **Tools** (`McpTools`): a switch for each tool `tools/list` gives (`Directory.tools`), on unless the setting
  `mcp_server.tools` names it; switching one writes the whole list of the names switched off (`settings/set`), names
  the list does not hold kept as they are.
- **Models** (`McpModels`): the `mcp` profile's allowed models (`allowedModels/list` and `allowedModels/set`, the
  window's alone), drawn as the session's panel draws its own (`session_guards`): a check for each host's every model,
  a row for each model added with a button that removes it, and a picker to add one. Nothing is allowed until one is
  added, which the row says; where an entry allowed is on a paid host, a line says that an outside client's own user
  may approve its use.
- **Collections** (`McpCollections`, step 17's WP-361): a switch for each collection of the library
  (`Directory.collections`, in its order), on where the setting `mcp_server.collections` holds its id. Switching one writes
  the whole list, from the setting and the library as they are read just before: the ids of the collections that exist
  and are on, so that one deleted since goes from it.
- **HTTP** (`McpHttp`, step 5's WP-140), past the rows of its switch and port: how the daemon's listener is
  (`daemon/http`, read as the page opens and as either setting changes, and told by the daemon as it changes), the
  token (hidden until shown, read from the daemon only when shown or copied, made anew after a question), and the
  lines a client's configuration needs: the address, `http://127.0.0.1:<port>/mcp` (the listener is IPv4 alone, and
  `localhost` may be `::1` first), and the header `Authorization: Bearer <token>`. Copying copies them whole."""
from gettext import gettext as _
from typing import Optional

from gi.repository import Adw, GLib, Gtk

from ..drafts import Lane
from ..settings_registry import DEFAULT_HTTP_PORT, MCP_COLLECTIONS, MCP_HTTP, MCP_HTTP_PORT, MCP_TOOLS
from .role_picker import RolePicker, entries_of
from .timeline import plain
from .tool_switches import ToolSwitches

PROFILE = 'mcp'


def _boxed(name: str) -> Gtk.ListBox:
    made = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=['boxed-list'])
    made.update_property([Gtk.AccessibleProperty.LABEL], [name])
    return made


def _label(*classes: str) -> Gtk.Label:
    return Gtk.Label(wrap=True, xalign=0, visible=False, css_classes=list(classes))


class PageRead:
    """What the rows share: the engine, the window's directory, a lane for their calls, a notice for a refusal, and
    one read at a time (another following when one is asked during it). A read asked before a write that was asked
    since is not shown: it may be older than what the row shows, and the read after the write follows."""
    setting: Optional[str] = None  # the setting the row reads, when it reads one

    def __init__(self, context) -> None:
        self.context, self.engine, self.directory = context, context.engine, context.directory
        self.lane = Lane('TureenSettings')
        self.closed = False
        self._reading = self._again = False
        self._writes = 0  # the writes asked
        self.notice = _label('error')
        self._disconnect: list = []

    def refresh(self) -> None:
        if self.closed:
            return
        if self._reading:
            self._again = True
            return
        self._reading, self._again = True, False
        read, writes = self._read, self._writes

        def work():
            found = error = None
            try:
                found = read()
            except Exception as exc:
                error = str(exc) or _('Error occurred.')
            GLib.idle_add(self._done, found, error, writes)
        self.lane.submit(work)

    def _done(self, found, error, writes) -> bool:
        self._reading = False
        if self.closed:
            return False
        if self._again:
            self.refresh()
        if writes != self._writes:
            return False
        if found is None:
            self._say(error)
        else:
            self._show(found)
        return False

    def _write(self, job) -> None:
        """Make `job()` after the calls asked before it; a refusal is said, and what is stored read again."""
        def work():
            error = None
            try:
                job()
            except Exception as exc:  # refused, the connection lost, or anything else: shown, never silent
                error = str(exc) or _('Error occurred.')
            GLib.idle_add(self._written, error)
        self._say('')
        self._writes += 1
        self.lane.submit(work)

    def _written(self, error) -> bool:
        if not self.closed:
            self._say(error or '')
            self.refresh()
        return False

    def _say(self, words: Optional[str]) -> None:
        self.notice.set_text(plain(words or ''))
        self.notice.set_visible(bool(words))

    def _read(self):
        raise NotImplementedError

    def _show(self, found) -> None:
        raise NotImplementedError

    def close(self) -> None:
        self.closed = True
        for disconnect in self._disconnect:
            disconnect()


class McpTools(PageRead):
    """See the module."""
    setting = MCP_TOOLS

    def __init__(self, context) -> None:
        super().__init__(context)
        self.off: Optional[list] = None  # the names switched off, as stored; None until read
        self.list = _boxed(_('Tools for MCP clients'))
        self.list.set_sensitive(False)
        self.switches = ToolSwitches(self.list, self._switched)
        self.row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.row.append(self.list)
        self.row.append(self.notice)
        self._disconnect = [self.directory.connect('tools', lambda: self._tools()),
                            self.directory.connect('settings', self._settings)]
        if self.directory.tools is None:
            self.directory.reload_tools()
        else:
            self._tools()
        self.refresh()

    @property
    def loaded(self) -> bool:
        return self.off is not None and self.directory.tools is not None

    def _read(self):
        return self.engine.get_settings({'keys': [MCP_TOOLS]})['values'][MCP_TOOLS]['value'] or []

    def _settings(self, keys) -> None:
        if MCP_TOOLS in (keys or ()):
            self.refresh()

    def _tools(self) -> None:
        if self.closed:
            return
        tools = self.directory.tools
        # Tureen's own tools: its MCP server never offers an outside server's (step 6).
        self.switches.set_tool_list(None if tools is None else [tool for tool in tools if 'outside' not in tool])
        self._draw()

    def _show(self, off) -> None:
        self.off = list(off)
        self._draw()

    def _draw(self) -> None:
        tools = self.directory.tools
        if self.off is None or tools is None:
            return
        self.switches.set_names([tool['name'] for tool in tools if tool['name'] not in self.off])
        self.list.set_sensitive(True)

    def _switched(self) -> None:
        on = set(self.switches.on())
        listed = [tool['name'] for tool in self.switches.tools or ()]
        off = [name for name in self.off or () if name not in listed]  # names the list does not hold, kept
        off += [name for name in listed if name not in on]
        self.off = off
        engine = self.engine
        self._write(lambda: engine.set_setting({'key': MCP_TOOLS, 'value': off}))


class McpModels(PageRead):
    """See the module."""

    def __init__(self, context) -> None:
        super().__init__(context)
        self.allowed: Optional[list] = None  # the profile's entries, (host id or None, model or None); None until read
        self.whole: dict = {}  # host id -> its check
        self.removers: dict = {}  # entry -> its remove button
        self._drawing = False
        self.list = _boxed(_('Models for MCP clients'))
        self.empty = _label('dim-label')
        self.empty.set_text(_('Nothing is allowed yet: an outside client may use no model until one is added here.'))
        self.paid = _label('warning')
        self.paid.set_text(_('A paid model is allowed: the user of an outside client may approve its use, which may '
                             'cost money.'))
        self.adding = RolePicker(self.directory, 'chat', _('the model to add'), plans=False)
        self.adding.connect('changed', lambda *_args: self._addable())
        self.add_button = Gtk.Button(label=_('Add Model'), sensitive=False, valign=Gtk.Align.CENTER)
        self.add_button.connect('clicked', self._add)
        add = Gtk.Box(spacing=6, margin_top=6, margin_bottom=6, margin_start=12, margin_end=12)
        add.append(self.adding)
        add.append(self.add_button)
        self.add_row = Gtk.ListBoxRow(child=add, activatable=False)
        self.row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        for widget in (self.empty, self.list, self.paid, self.notice):
            self.row.append(widget)
        self._disconnect = [self.directory.connect('roles', self._roles),
                            self.directory.connect('hosts', lambda *_args: self._hosts())]
        self.refresh()

    @property
    def loaded(self) -> bool:
        return self.allowed is not None

    def _read(self):
        return entries_of(self.engine.list_allowed_models({'profile': PROFILE})['allowed'])

    def _roles(self, _roles=(), profiles=()) -> None:
        if PROFILE in (profiles or ()):
            self.refresh()

    def _hosts(self) -> None:
        # A host removed takes its entries with it, with no notice of the allowed models.
        self.refresh()
        self._draw()

    def _show(self, allowed) -> None:
        self.allowed = allowed
        self._draw()

    def _host_name(self, host_id) -> str:
        host = self.directory.host(host_id)
        return plain((host or {}).get('name') or host_id)

    def is_paid(self) -> bool:
        """Whether an entry allowed is on a paid host: any host, for an entry of every host."""
        for host_id, _model in self.allowed or ():
            hosts = self.directory.hosts if host_id is None else [self.directory.host(host_id) or {}]
            if any(host.get('paid') and host.get('provider') != 'chatgpt' for host in hosts):
                return True
        return False

    def _draw(self) -> None:
        if self.closed or self.allowed is None:
            return
        allowed = self.allowed
        self.list.remove_all()
        self.whole, self.removers = {}, {}
        self._drawing = True
        try:
            if (None, None) in allowed:
                self._removable((None, None), _('Every model of every host'), '')
            for host in self.directory.hosts:
                name = plain(host.get('name') or host['id'])
                if host.get('provider') == 'chatgpt':
                    if (host['id'], None) in allowed:
                        self._removable((host['id'], None), name, _('Every model'))
                    continue
                check = Gtk.CheckButton(active=(host['id'], None) in allowed, valign=Gtk.Align.CENTER)
                check.connect('toggled', lambda button, host_id=host['id']: self._whole(host_id, button.get_active()))
                check.update_property([Gtk.AccessibleProperty.LABEL], [_('Every model of {0}').format(name)])
                row = Adw.ActionRow(title=name, subtitle=_('Every model'), activatable_widget=check, use_markup=False)
                row.add_prefix(check)
                self.whole[host['id']] = check
                self.list.append(row)
            for host_id, model in allowed:
                if host_id is not None and model is not None:
                    self._removable((host_id, model), plain(model), self._host_name(host_id))
        finally:
            self._drawing = False
        self.list.append(self.add_row)
        self._addable()
        self.empty.set_visible(not allowed)
        self.paid.set_visible(self.is_paid())

    def _removable(self, entry: tuple, title: str, subtitle: str) -> None:
        remove = Gtk.Button(icon_name='list-remove-symbolic', tooltip_text=_('Remove'), valign=Gtk.Align.CENTER,
                            css_classes=['flat'])
        if entry[1] is not None:
            remove.update_property([Gtk.AccessibleProperty.LABEL], [_('Remove {0} on {1}').format(title, subtitle)])
        else:
            remove.update_property([Gtk.AccessibleProperty.LABEL], [_('Remove')])
        remove.connect('clicked', lambda _button: self._set([one for one in self.allowed or () if one != entry]))
        row = Adw.ActionRow(title=title, subtitle=subtitle, use_markup=False)
        row.add_suffix(remove)
        self.removers[entry] = remove
        self.list.append(row)

    def _set(self, entries: list) -> None:
        self.allowed = entries
        self._draw()
        engine, models = self.engine, [{'hostId': host_id, 'model': model} for host_id, model in entries]
        self._write(lambda: engine.set_allowed_models({'profile': PROFILE, 'models': models}))

    def _whole(self, host_id: str, on: bool) -> None:
        if self._drawing:
            return
        allowed = list(self.allowed or [])
        if on and (host_id, None) not in allowed:
            allowed.append((host_id, None))
        elif not on and (host_id, None) in allowed:
            allowed.remove((host_id, None))
        else:
            return
        self._set(allowed)

    def _addable(self) -> None:
        chosen = self.adding.selection()
        self.add_button.set_sensitive(self.allowed is not None and chosen is not None and chosen not in self.allowed)

    def _add(self, *_args) -> None:
        chosen = self.adding.selection()
        if chosen is None or self.allowed is None or chosen in self.allowed:
            return
        self.adding.select(None)
        self._set([*self.allowed, chosen])

    def close(self) -> None:
        super().close()
        self.adding.dispose_picker()


class McpCollections(PageRead):
    """See the module."""
    setting = MCP_COLLECTIONS

    def __init__(self, context) -> None:
        super().__init__(context)
        self.shared: Optional[list] = None  # the ids shared, as stored; None until read
        self.rows: dict = {}  # a collection's id -> its switch, in the library's order
        self._drawing = False
        self.list = _boxed(_('Collections shared with MCP clients'))
        self.empty = _label('dim-label')
        self.empty.set_text(_('The library has no collections yet.'))
        self.row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        for widget in (self.empty, self.list, self.notice):
            self.row.append(widget)
        self._disconnect = [self.directory.connect('knowledge', self._draw),
                            self.directory.connect('settings', self._settings)]
        self._draw()
        self.refresh()

    @property
    def loaded(self) -> bool:
        return self.shared is not None

    def _read(self):
        return self.engine.get_settings({'keys': [MCP_COLLECTIONS]})['values'][MCP_COLLECTIONS]['value'] or []

    def _settings(self, keys) -> None:
        if MCP_COLLECTIONS in (keys or ()):
            self.refresh()

    def _show(self, shared) -> None:
        self.shared = list(shared)
        self._draw()

    def _draw(self) -> None:
        """A row for each collection, made anew only where one came or went: a build tells of the library often, and a
        switch keeps the keyboard meanwhile."""
        if self.closed:
            return
        found = self.directory.collections
        self._drawing = True
        try:
            if list(self.rows) != [collection['id'] for collection in found]:
                self.list.remove_all()
                self.rows = {collection['id']: self._made(collection['id']) for collection in found}
            for collection in found:
                row = self.rows[collection['id']]
                row.set_title(plain(collection['name']))
                row.set_subtitle(_('{0}/{1} documents ready').format(collection['ready'], collection['documents']))
                row.set_active(collection['id'] in (self.shared or ()))
        finally:
            self._drawing = False
        self.list.set_sensitive(self.shared is not None)
        self.list.set_visible(bool(found))
        self.empty.set_visible(not found)

    def _made(self, collection_id: str) -> Adw.SwitchRow:
        row = Adw.SwitchRow(use_markup=False)
        row.connect('notify::active', lambda *_args: self._switched(collection_id, row.get_active()))
        self.list.append(row)
        return row

    def _switched(self, collection_id: str, on: bool) -> None:
        if self._drawing or self.shared is None:
            return
        self.shared = [each for each in self.shared if each != collection_id] + ([collection_id] if on else [])
        engine, read = self.engine, self._read

        def write():
            there = {collection['id'] for collection in engine.list_collections()['collections']}
            held = [each for each in read() if each in there and each != collection_id]
            engine.set_setting({'key': MCP_COLLECTIONS, 'value': [*held, collection_id] if on else held})
        self._write(write)


# How the token is shown while hidden.
HIDDEN = '•' * 16


def address(port) -> str:
    """Where a client reaches MCP over HTTP on `port`."""
    return f'http://127.0.0.1:{port}/mcp'


def configuration(port, token: str) -> str:
    """The lines a client's configuration needs."""
    return f'{address(port)}\nAuthorization: Bearer {token}'


def keyring_words(keyring: str) -> Optional[str]:
    """Why there is no token when the keyring is locked or absent; None when it answered."""
    if keyring == 'locked':
        return _('Off: the keyring is locked, so the token cannot be read. Unlock it to use HTTP.')
    if keyring == 'absent':
        return _('Off: no keyring could be reached to keep the token. HTTP needs one.')
    return None


def state_words(state: dict) -> str:
    """How MCP over HTTP is (`daemon/http`), in words."""
    found, port = state.get('state'), state.get('port') or DEFAULT_HTTP_PORT
    if found == 'open':
        return _('Open at {0}').format(address(port))
    if found == 'unused':
        return _('Closed: it opens while Tureen is in use')
    if found == 'noToken':
        return _('Closed: there is no token yet')
    if found == 'keyringLocked':
        return keyring_words('locked') or ''
    if found == 'noKeyring':
        return keyring_words('absent') or ''
    if found == 'portInUse':
        return _('Off: port {0} is in use by another program. Choose another port.').format(port)
    if found == 'failed':
        return _('Off: the port could not be opened: {0}').format(state.get('message') or port)
    return _('Off')


class McpHttp(PageRead):
    """See the module. Its rows go in the group after the switch's and the port's (`group_rows`)."""
    setting = MCP_HTTP

    def __init__(self, context) -> None:
        super().__init__(context)
        self.state: Optional[dict] = None  # as `daemon/http` gave it; None until read
        self.token: Optional[str] = None  # as the daemon gave it, once shown or copied; never before
        self.fetched = False  # whether it was asked for
        self.keyring = 'available'
        self.status = Adw.ActionRow(title=_('Status'), use_markup=False, subtitle_selectable=True)
        self.token_row = Adw.ActionRow(title=_('Token'), use_markup=False, subtitle=HIDDEN, subtitle_selectable=True)
        self.reveal = Gtk.ToggleButton(icon_name='view-reveal-symbolic', tooltip_text=_('Show Token'),
                                       valign=Gtk.Align.CENTER, css_classes=['flat'])
        self.reveal.connect('toggled', self._revealed)
        self.copy = Gtk.Button(icon_name='edit-copy-symbolic', tooltip_text=_('Copy Token'), valign=Gtk.Align.CENTER,
                               css_classes=['flat'])
        self.copy.connect('clicked', lambda _button: self._copy(lambda token: token))
        self.token_row.add_suffix(self.reveal)
        self.token_row.add_suffix(self.copy)
        self.renew_row = Adw.ActionRow(title=_('Make a New Token'), use_markup=False,
                                       subtitle=_('The current token stops working at once: clients using it must be '
                                                  'given the new one.'))
        self.renew = Gtk.Button(label=_('Make a New One'), valign=Gtk.Align.CENTER)
        self.renew.connect('clicked', self._ask_renew)
        self.renew_row.add_suffix(self.renew)
        self.lines_row = Adw.ActionRow(title=_('Client Configuration'), use_markup=False, subtitle_selectable=True)
        self.lines_row.add_css_class('property')
        self.copy_lines = Gtk.Button(icon_name='edit-copy-symbolic', tooltip_text=_('Copy Configuration'),
                                     valign=Gtk.Align.CENTER, css_classes=['flat'])
        self.copy_lines.connect('clicked', lambda _button: self._copy(lambda token: configuration(self.port, token)))
        self.lines_row.add_suffix(self.copy_lines)
        self.group_rows = [self.status, self.token_row, self.renew_row, self.lines_row, self.notice]
        self.question: Optional[Adw.AlertDialog] = None
        self._disconnect = [self.directory.connect('http', self._told),
                            self.directory.connect('settings', self._settings)]
        self._draw()
        self.refresh()

    @property
    def loaded(self) -> bool:
        return self.state is not None

    @property
    def port(self) -> int:
        return (self.state or {}).get('port') or DEFAULT_HTTP_PORT

    @property
    def shown(self) -> bool:
        return self.reveal.get_active()

    def _read(self):
        return self.engine.http_state()

    def _settings(self, keys) -> None:
        if {MCP_HTTP, MCP_HTTP_PORT} & set(keys or ()):
            self.refresh()

    def _told(self, state) -> None:
        if not self.closed:
            self._show(state)

    def _show(self, state) -> None:
        self.state = dict(state)
        self._draw()
        if self.fetched and self.token is None:
            self._fetch(lambda: None)  # made, or the keyring answers again, since it was asked

    def _draw(self) -> None:
        if self.closed:
            return
        self.status.set_subtitle(state_words(self.state) if self.state is not None else '')
        none = self.fetched and self.token is None
        if none:
            words = keyring_words(self.keyring) or _('No token yet: one is made when HTTP is switched on.')
            self.token_row.set_subtitle(words)
        else:
            self.token_row.set_subtitle(self.token if self.shown and self.token else HIDDEN)
        self.reveal.set_tooltip_text(_('Hide Token') if self.shown else _('Show Token'))
        self.reveal.set_icon_name('view-conceal-symbolic' if self.shown else 'view-reveal-symbolic')
        self.copy.set_sensitive(not none)
        self.copy_lines.set_sensitive(not none)
        shown = self.token if self.shown and self.token else HIDDEN
        self.lines_row.set_subtitle(configuration(self.port, shown))

    def _fetch(self, then) -> None:
        """Ask the daemon for the token on the lane, then `then()` on the main loop with it known."""
        engine = self.engine

        def work():
            found = error = None
            try:
                found = engine.http_token()
            except Exception as exc:  # refused, the connection lost, or anything else: shown, never silent
                error = str(exc) or _('Error occurred.')
            GLib.idle_add(self._fetched, found, error, then)
        self.lane.submit(work)

    def _fetched(self, found, error, then) -> bool:
        if self.closed:
            return False
        self._say(error or '')
        if found is not None:
            self.token, self.keyring, self.fetched = found['token'], found['keyring'], True
        self._draw()
        if found is not None:
            then()
        return False

    def _revealed(self, *_args) -> None:
        if self.shown and not self.fetched:
            self._fetch(lambda: None)
        self._draw()

    def _copy(self, lines) -> None:
        def copied():
            if self.token:
                self.copy.get_clipboard().set(lines(self.token))
                dialog = self.copy.get_ancestor(Adw.PreferencesDialog)
                if dialog is not None:
                    dialog.add_toast(Adw.Toast(title=_('Copied')))
        if self.fetched:
            copied()
        else:
            self._fetch(copied)

    def _ask_renew(self, *_args) -> None:
        dialog = Adw.AlertDialog(heading=_('Make a New Token?'),
                                 body=_('Clients using the current token stop working until they are given the new '
                                        'one.'))
        dialog.add_response('cancel', _('Cancel'))
        dialog.add_response('renew', _('Make a New One'))
        dialog.set_response_appearance('renew', Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response('cancel')
        dialog.set_close_response('cancel')
        dialog.connect('response', lambda _dialog, response: self._answered(response))
        self.question = dialog
        dialog.present(self.renew)

    def _answered(self, response: str) -> None:
        self.question = None
        if response != 'renew' or self.closed:
            return
        engine = self.engine

        def work():
            found = error = None
            try:
                found = engine.new_http_token()
            except Exception as exc:
                error = str(exc) or _('Error occurred.')
            GLib.idle_add(self._renewed, found, error)
        self._say('')
        self.renew.set_sensitive(False)
        self.lane.submit(work)

    def _renewed(self, found, error) -> bool:
        if self.closed:
            return False
        self.renew.set_sensitive(True)
        self._say(error or '')
        if found is not None:
            self.token, self.keyring, self.fetched = found['token'], 'available', True
        self._draw()
        self.refresh()
        return False

    def close(self) -> None:
        super().close()
        self.token = None
        if self.question is not None:
            self.question.force_close()
