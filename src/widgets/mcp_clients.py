"""Two rows of Preferences' MCP clients page that are not a descriptor's: which of Tureen's tools outside clients are
offered, and which models they may use. Each reads and writes through the engine's calls on a lane of its own, one
call after another in the order made, and reads again on the notice of a change made anywhere.

- **Tools** (`McpTools`): a switch for each tool `tools/list` gives (`Directory.tools`), on unless the setting
  `mcp_server.tools` names it; switching one writes the whole list of the names switched off (`settings/set`), names
  the list does not hold kept as they are.
- **Models** (`McpModels`): the `mcp` profile's allowed models (`allowedModels/list` and `allowedModels/set`, the
  window's alone), drawn as the session's panel draws its own (`session_guards`): a check for each host's every model,
  a row for each model added with a button that removes it, and a picker to add one. Nothing is allowed until one is
  added, which the row says; where an entry allowed is on a paid host, a line says that an outside client's own user
  may approve its use."""
from gettext import gettext as _
from typing import Optional

from gi.repository import Adw, GLib, Gtk

from ..drafts import Lane
from ..settings_registry import MCP_TOOLS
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


class _Read:
    """What both rows share: the engine, the window's directory, a lane for their calls, a notice for a refusal, and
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


class McpTools(_Read):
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
        self.switches.set_tool_list(self.directory.tools)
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


class McpModels(_Read):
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
        self.adding = RolePicker(self.directory, 'chat', _('the model to add'))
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
            if any(host.get('paid') for host in hosts):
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
