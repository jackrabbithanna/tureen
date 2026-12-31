"""Preferences' MCP servers page (step 6, WP-156): the outside MCP servers Tureen may use, how each is, and each one's
settings and tools. Everything is read and written through the engine's calls (`servers/...`) on a worker, and a
change made anywhere, a server's start, failure or ending among them, comes back as the servers' notice.

- **The list** (`McpServers`): a row for each server with how it is in words (off, not started, starting, connected,
  failed and why), what of its tools waits to be looked at, a switch, and its log (`servers/log`: the end of what the
  server wrote on its standard error, shown as text; no call gives a file's path). A row opens the server's editor,
  as "Add Server" opens an empty one.
- **The editor** (`ServerEditor`, a subpage of the dialog): its name, how it is reached (a command, its arguments,
  working folder and environment; or an address and headers), the trust level, whether it is required, its time
  limits, whether an agent's model may answer its questions (decision 8, off) and whether it is told the folders of
  an agent's run with a working folder while one of its calls waits (step 9, WP-232, off, for a server of either
  transport; saved with the form, it reaches the server at its next connection, since saving it ends the one open).
  A value marked secret is sent once and kept in the keyring: once saved it is never shown again, only said to be
  kept. **Test**, for a server started by a command, starts the server as the form has it without saving it, as the
  engine's job (`servers/test`), shown as a task that can be cancelled, as a model's download is, and lists the tools it
  found or says why it failed. Over the tools found, by Test and by Connect alike, a line says how many the server marks
  read-only, which are those a chat can use, unless it marks them all, and where those it says nothing of are reviewed
  (`marks_words`; WP-462).
  **Saving after a test accepts the tools it found** (`servers/accept` with the test's job, decision 3); a server
  saved untested has no tool accepted, and the list and the editor say so. Changing the command, arguments or
  address asks first, since its rules and accepted tools are then removed (S21).
- **Connect** (step 24, WP-459) is in Test's place for a server reached by an address, and goes through to the accepted
  tools without leaving the page: it checks the name, tries the server as Test does (`servers/test`), and lists its tools,
  which **Accept Tools** accepts, saving the server and closing the page. Where the test's job says that the server asks for
  a sign-in (`errorData`), the server is saved, `SignInDialog` opens, and once the sign-in is made the server is tried
  again. One row says where it stands: `ServerEditor.stage`, one of the names below, or None where nothing is under way.
  What ends the way early is said there too, the server staying saved, and Connect begins again. Saving a new server
  never connected to leaves the page open. The page left, a sign-in in the browser goes on.
- **Its tools** (a saved server's): a switch for each (`ToolSwitches`) and a trust level of its own; a new or changed
  tool is marked and off, a changed description shown beside the one accepted; turning one on accepts it, and
  "Accept All" accepts every one marked, each switch left as it is (one switched off stays off); a tool the registry
  left out says why. A server that offers no tools says so. Over the tools, as beside the server's own When to Ask, it is
  said that a level makes no tool available in chats (`level_words`).
- **Trust as Read-Only in Chats** (step 24, WP-463): a row under each tool its server says nothing of (`trust_rows`), off to
  begin with, apart from the tool's switch and its When to Ask. Turned on, it asks first (`_ask_trust`): the tool's own name
  and the server's, the description accepted, that Tureen cannot enforce it, and whether a call would then ask; the answer goes
  with the fingerprint of what the page showed (`servers/trustTool`), which the engine compares. Turned off, it asks nothing,
  also for a tool that is off. Each tool's row says why a chat can or cannot use it (`chat_words`).
- **Its sandbox** (a stdio server's, natively; step 7, WP-188): "Run in a Sandbox", off to begin with, which
  says what the sandbox hides and what it does not; turning it on asks nothing, turning it off asks first, since the
  server can then read and change every file the person can. While it is on, "Network" (step 9, WP-224, on to begin
  with) says whether the sandbox has the network; turned either way, it asks nothing. Where servers cannot run in a
  sandbox here (`servers/list`'s `sandbox`), it cannot be turned on, and says why. The further folders the sandbox
  shows, each read-only or writable, added with the folder dialog (`agent_folders.select_folder`) and removed; the folders Tureen
  suggests for the server's command, each added only when the person says so. A contained server that failed says
  how beside the switch, with its log and "Run Without Sandbox", which asks as turning the switch off does. Each is
  a change to the saved server (`servers/update`); the engine ends its connection, and the next use starts it again.
  *Changes are sent one at a time* (`_changes`): each is kept as what it does to a record, and is sent, against the record
  the one before was answered with, once that has been; the page shows the record with those still to come. One made
  before the page was left is still sent.
- **The sandbox is tried** (step 24, WP-460) once the last change to it is answered, while it is on: the server as saved,
  never as the form has it, by a job of its own (`servers/test`, apart from Test's: saving never accepts what it found). A
  row says that it starts, that it started, which proves no more than the start, or why not; where the sandbox does not show
  what the program needs, those folders (`errorData`) and "Add and Try Again", which alone adds them. A change made
  meanwhile, or the page left, cancels it, and its answer is dropped (`_tries`).
- **A server not saved yet has its sandbox in the form,** sent with Test and Save; nothing but Test tries it, and offers the
  folders it lacked. What a test found is not accepted for a server in another sandbox, and the page says to test again.
- **Its sign-in** (a saved HTTP server's that sets no `Authorization` itself; step 16, WP-358): a row that says how it is
  (the record's `signIn`), with "Sign In…", "Give Up" or "Sign Out". "Sign In…" (`SignInDialog`) has the engine find where
  to sign in (`servers/signIn`), says which site the browser will open, and opens it once the person says so
  (`open_address`); how it ended comes with the servers' notice. Nothing else here but Connect
  starts one. The address the browser opens is the dialog's alone, and goes with it. "Sign-in client" takes the id, and its secret, that a sign-in site gave the
  person for Tureen, saved with the form.
- **In the Flatpak** (CF4, `flatpak.in_flatpak`) stdio cannot be chosen and the page says why; a stdio server
  that is there all the same is listed as it is (off, or failed for that reason, since the engine starts none), and
  its switch can be turned off but not on.
- **Import and export** (WP-157, in the window only, SS6): "Import Servers" reads a file the person picks in the forms
  other programs write (`mcp_import`) and shows what it holds (`ImportDialog`): each server with the name offered,
  what the person should know of it, and each value that looks secret offered as secret, for the person to confirm;
  those that cannot be read are said, each by its name. Each arrives off, with no tool accepted (`servers/add` with
  `importedFrom`, the file's name); one the engine refuses is said, and the rest still arrive. "Export Servers" writes
  the list in Claude Desktop's form, each secret value left out with a placeholder that says so. The window reads and
  writes the file; the engine sees only text and objects.
"""
import shlex
from gettext import gettext as _, ngettext
from typing import Any, Callable, Optional

from gi.repository import Adw, Gio, GLib, Gtk, Pango

from .. import mcp_import
from ..mcp_import import NAME, NAME_LENGTH, RESERVED
from ..directory import REATTACHED
from ..flatpak import in_flatpak, stdio_refused
# The choices' words are the settings file's import's too (`import_words`).
from ..import_words import (SERVER_TRUST as TRUST, TRANSPORTS, access_words, server_trust_words as trust_words,
                            transport_words)
from ..notifications import plain
from ..sites import site_at
from ..tools.types import MARKED, REFUSED, TRUSTED, UNMARKED
from .agent_folders import ask, select_folder
from .timeline import visible_line
from .tool_switches import ToolSwitches, agents_only_words, trusted_words

STDIO, HTTP = TRANSPORTS
# What of a server's record is its sandbox, and what else of it a try of the sandbox starts it with.
SANDBOX = ('contained', 'containedFolders', 'containedNetwork')
STARTED_WITH = ('name', 'transport', 'command', 'arguments', 'workingFolder', 'environment', 'roots', 'resources',
                'startSeconds', 'callSeconds')
# How the try of the sandbox is; None where there is none to tell of.
STARTING, STARTED, NOT_STARTED = 'starting', 'started', 'notStarted'
# Where Connect stands: the server tried; saved, as it asks for a sign-in; the sign-in's dialog open; the browser open;
# signed in and tried again; its tools found.
TRYING, SAVING, ASKED, BROWSER, READING, FOUND = 'trying', 'saving', 'asked', 'browser', 'reading', 'found'


def flatpak_words() -> str:
    return stdio_refused()


def sandbox_words() -> str:
    return _('Your home folder and Tureen’s data are hidden from the server, and it can change only its working folder '
             'and the folders below that are not read-only.')


def with_folders(record: dict, folders: list) -> list:
    """The folders of a record's sandbox and those of `folders` it does not have."""
    kept = [dict(item) for item in record['containedFolders']]
    return kept + [dict(item) for item in folders if item['path'] not in [other['path'] for other in kept]]


def network_words(on: bool) -> str:
    """What a contained server's network switch says, on and off (WP-224)."""
    if on:
        return _('On: the server can reach the network, and services on this computer.')
    return _('Off: the server cannot reach the network, nor services on this computer.')


def roots_words() -> str:
    """What the switch for telling a server the agent's folders says (WP-232)."""
    return _('While a call of an agent’s run with a working folder waits, the server may ask for the folders that run '
             'works in, and is told their real paths. A server reached over HTTP is told them too, and may be on '
             'another computer. A change takes effect when the server is next connected.')


def resources_words() -> str:
    """What the switch for a server's resources and prompts says (WP-366)."""
    return _('Let agents open what this server offers to read, and offer its prompts where you write a message. What a '
             'resource or a prompt says is the server’s, not yours.')


def state_words(server: dict) -> str:
    """How a server is (`servers/list`'s `state`), in words."""
    state = server.get('state') or {}
    found = state.get('state')
    if found == 'off':
        return _('Off')
    if found == 'starting':
        return _('Starting…')
    if (server.get('signIn') or {}).get('state') in ('signedOut', 'again'):
        return _('Asks you to sign in')
    if found == 'connected':
        return _('Connected')
    if found == 'failed':
        return _('Failed: {0}').format(plain(state.get('message') or _('Error occurred.')))
    return _('Not started')


def sign_in_words(sign_in: dict) -> tuple:
    """(the title, the subtitle) of the row that says how the sign-in to a server is (the record's `signIn`)."""
    if sign_in['waiting']:
        return _('Signing in…'), _('Finish in your browser, or give it up.')
    state = sign_in['state']
    if state == 'signedIn':
        return _('Signed in'), _('At {site}.').format(site=plain(sign_in.get('site') or '—'))
    if state == 'signedOut':
        title, said = _('Signed out'), _('This server asks you to sign in.')
    elif state == 'again':
        title = _('Sign in again')
        said = {'moved': _('This server now signs in at another site.'),
                'rights': _('This server asks for more rights than you gave.')}.get(sign_in.get('why') or '',
                                                                                   _('Your sign-in has ended.'))
    else:
        title, said = _('Sign-in'), _('This server has not asked you to sign in.')
    failed = sign_in.get('failed')
    return title, plain(failed['words']) if failed else said


def open_address(window: Optional[Gtk.Window], address: str, done: Callable[[bool], None]) -> None:
    """Open an address in the person's browser, from the Flatpak through the desktop's portal; `done(whether it was)`. Why
    it was not is not said: the words may hold the address. The tests put a function of their own in its place."""
    def opened(launcher, result):
        try:
            launcher.launch_finish(result)
        except GLib.Error:
            done(False)
        else:
            done(True)
    Gtk.UriLauncher(uri=address).launch(window, None, opened)


def left_out_words(code: Optional[str]) -> Optional[str]:
    """Why the registry left a tool out (`tools.mcp.LEFT_OUT`), in words; None for a tool not left out."""
    if code == 'definition':
        return _('Left out: Tureen cannot read its definition.')
    if code == 'unfit':
        return _('Left out: its input schema is not one Tureen can use.')
    if code == 'taken':
        return _('Left out: its name is another tool’s.')
    return None


def tools_words(server: dict) -> Optional[str]:
    """What of a server's tools waits for the person, in words; None when nothing does."""
    counts = server.get('toolCounts') or {}
    if counts.get('marked'):
        return _('Tools to look at: {0}').format(counts['marked'])
    if not counts.get('accepted'):
        return no_tools_words(server)
    return None


def no_tools_words(server: dict) -> str:
    """A saved server with no tool kept: one reached (its protocol form kept) offers none; else none is accepted."""
    if server.get('protocolForm'):
        return _('The server offers no tools.')
    if server.get('transport') == HTTP:
        return _('No tool is accepted yet: connect to the server to accept its tools.')
    return _('No tool is accepted yet: test the server, then save it, to accept its tools.')


def marks_words(found: list) -> Optional[str]:
    """What the server said of the tools `found` that decides which a chat can use, and where those it said nothing of are
    reviewed; None where it marks each read-only."""
    marked = sum(1 for tool in found if tool['chat'] == MARKED)
    if marked == len(found):
        return None
    words = agents_only_words(len(found)) if not marked else ngettext(
        'The server marks {count} of {total} tool read-only for chats.',
        'The server marks {count} of {total} tools read-only for chats.', len(found)).format(count=marked, total=len(found))
    if any(tool['chat'] == UNMARKED for tool in found):
        words += ' ' + _('Once accepted, tools it says nothing of can be reviewed for chats under Tools, in this server’s '
                         'settings.')
    return words


def chat_words(tool: dict) -> Optional[str]:
    """Why a chat can use a saved server's tool, or never can; None for one that waits to be accepted or reviewed."""
    return {MARKED: _('Marked read-only by the server'), TRUSTED: trusted_words(),
            REFUSED: _('Not available in chats: the server says that it may change things, or says it in a way Tureen can’t '
                       'read.')}.get(tool['chat'])


def level_words() -> str:
    return _('This setting controls approval prompts. Choosing Allow Without Asking won’t make a tool available in chats.')


def _boxed(name: str) -> Gtk.ListBox:
    made = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=['boxed-list'])
    made.update_property([Gtk.AccessibleProperty.LABEL], [name])
    return made


def _label(*classes: str) -> Gtk.Label:
    return Gtk.Label(wrap=True, xalign=0, visible=False, css_classes=list(classes))


def _clear(listbox: Gtk.ListBox) -> None:
    child = listbox.get_first_child()
    while child is not None:
        following = child.get_next_sibling()
        listbox.remove(child)
        child = following


class FormError(ValueError):
    """What in the form cannot be sent, in words."""


class McpServers:
    """See the module: the list, a row of the dialog's group."""

    def __init__(self, context) -> None:
        self.context, self.engine, self.directory = context, context.engine, context.directory
        self.flatpak = in_flatpak()
        self.servers: Optional[list] = None  # as `servers/list` gave them; None until read
        self.sandbox: dict = {}  # whether servers can run in a sandbox here, as `servers/list` gave it
        self.rows: dict = {}  # id -> Adw.ActionRow
        self.switches: dict = {}  # id -> Gtk.Switch
        self.logs: dict = {}  # id -> its log button
        self.editor: Optional['ServerEditor'] = None
        self.log_view: Optional['LogView'] = None
        self.import_view: Optional['ImportDialog'] = None
        self._to_tools = False  # whether that is to show its tools
        self.wanted: Optional[str] = None  # the server whose editor opens once the list is read (`show_server`)
        self.closed = False
        self._reading = self._again = False
        self.list = _boxed(_('MCP Servers'))
        self.add_row = Adw.ActionRow(title=_('Add Server'), activatable=True, use_markup=False)
        self.add_row.add_prefix(Gtk.Image(icon_name='list-add-symbolic'))
        self.add_row.connect('activated', lambda _row: self.open_editor(None))
        self.import_row = Adw.ActionRow(title=_('Import Servers'), activatable=True, use_markup=False)
        self.import_row.add_prefix(Gtk.Image(icon_name='document-open-symbolic'))
        self.import_row.connect('activated', lambda _row: self.choose_import())
        self.export_row = Adw.ActionRow(title=_('Export Servers'), activatable=True, use_markup=False, sensitive=False)
        self.export_row.add_prefix(Gtk.Image(icon_name='document-save-symbolic'))
        self.export_row.connect('activated', lambda _row: self.export(self._save_file))
        self.outcome = _label('dim-label')
        self.outcome.set_selectable(True)
        self.flatpak_note = _label('dim-label')
        self.flatpak_note.set_text(flatpak_words())
        self.flatpak_note.set_visible(self.flatpak)
        self.notice = _label('error')
        self.row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        for widget in (self.flatpak_note, self.list, self.outcome, self.notice):
            self.row.append(widget)
        for row in (self.add_row, self.import_row, self.export_row):
            self.list.append(row)
        self._disconnect = [self.directory.connect('servers', lambda _ids: self.refresh())]
        self.refresh()

    @property
    def loaded(self) -> bool:
        return self.servers is not None

    def refresh(self) -> None:
        """Read the list again on a worker; one read at a time, another following one asked during it."""
        if self.closed:
            return
        if self._reading:
            self._again = True
            return
        self._reading, self._again = True, False
        self.directory.call(self.engine.list_servers, self._read)

    def _read(self, found, error) -> None:
        self._reading = False
        if self.closed:
            return
        fresh = not self._again
        if self._again:
            self.refresh()
        if found is None:
            self.wanted = None
            self._say(str(error) or _('Error occurred.'))
            return
        self.servers = found['servers']
        self.sandbox = found.get('sandbox') or {}
        self._show()
        if self.editor is not None:
            self.editor.server_listed(self.servers, fresh)
        wanted = self.wanted
        if wanted is not None and (self.server(wanted) is not None or not self._reading):
            self.wanted = None
            if self.server(wanted) is not None and self.editor is None:
                self.open_editor(wanted)
            if self._to_tools and self.editor is not None and (self.editor.server or {}).get('id') == wanted:
                self.editor.show_tools()

    def show_server(self, server_id: str, tools: bool = False) -> None:
        """Open a server's editor once the list is read anew, its tools in view with `tools`; the list alone where the server
        was removed. An editor that is open stays, with what the person typed there."""
        self.wanted, self._to_tools = server_id, tools
        self.refresh()

    def _say(self, words: Optional[str]) -> None:
        self.notice.set_text(plain(words or ''))
        self.notice.set_visible(bool(words))

    def stdio_barred(self, server: dict) -> bool:
        """Whether this server cannot be turned on here: a stdio one, in the Flatpak."""
        return self.flatpak and server['transport'] == STDIO

    def subtitle(self, server: dict) -> str:
        """How the server is, and what of its tools waits: a stdio one in the Flatpak that is off says why it stays
        so; one that is on all the same says how it is (failed, as the engine starts none there)."""
        barred = self.stdio_barred(server) and not server['isEnabled']
        lines = [_('Off: the Flatpak does not start servers over stdio.') if barred else state_words(server)]
        waiting = tools_words(server)
        if waiting:
            lines.append(waiting)
        return '\n'.join(lines)

    def _show(self) -> None:
        _clear(self.list)
        self.rows, self.switches, self.logs = {}, {}, {}
        for server in self.servers or ():
            row = Adw.ActionRow(title=plain(server['name']), subtitle=self.subtitle(server), use_markup=False,
                                activatable=True, subtitle_lines=4)
            row.connect('activated', lambda _row, server_id=server['id']: self.open_editor(server_id))
            log = Gtk.Button(icon_name='text-x-generic-symbolic', tooltip_text=_('Show Log'), valign=Gtk.Align.CENTER,
                             css_classes=['flat'])
            log.connect('clicked', lambda _button, server=server: self.show_log(server))
            switch = Gtk.Switch(active=server['isEnabled'], valign=Gtk.Align.CENTER,
                                sensitive=server['isEnabled'] or not self.stdio_barred(server))
            switch.update_property([Gtk.AccessibleProperty.LABEL],
                                   [_('Use {0}').format(plain(server['name']))])
            switch.connect('notify::active', lambda button, _spec, server=server: self._switched(server, button))
            row.add_suffix(log)
            row.add_suffix(switch)
            row.add_suffix(Gtk.Image(icon_name='go-next-symbolic'))
            self.rows[server['id']], self.switches[server['id']], self.logs[server['id']] = row, switch, log
            self.list.append(row)
        for row in (self.add_row, self.import_row, self.export_row):
            self.list.append(row)
        self.export_row.set_sensitive(bool(self.servers))

    def _switched(self, server: dict, button: Gtk.Switch) -> None:
        on = button.get_active()
        if on == server['isEnabled']:
            return
        if on and self.stdio_barred(server):
            button.set_active(False)
            return
        self._say('')
        self.directory.call(self.engine.update_server, self._written, {'id': server['id'], 'isEnabled': on})

    def _written(self, _found, error) -> None:
        if self.closed:
            return
        self._say(str(error) if error is not None else '')
        self.refresh()

    def server(self, server_id: Optional[str]) -> Optional[dict]:
        return next((server for server in self.servers or () if server['id'] == server_id), None)

    def open_editor(self, server_id: Optional[str]) -> Optional['ServerEditor']:
        """Open the editor of the server, or of a new one, as a subpage of the dialog."""
        dialog = self.row.get_ancestor(Adw.PreferencesDialog)
        if dialog is None or self.closed:
            return None
        editor = ServerEditor(self, self.server(server_id) if server_id else None)
        self.editor = editor
        dialog.push_subpage(editor.page)
        return editor

    def editor_closed(self, editor: 'ServerEditor') -> None:
        if self.editor is editor:
            self.editor = None

    def show_log(self, server: dict) -> 'LogView':
        view = LogView(self, server)
        self.log_view = view
        view.dialog.present(self.row)
        return view

    # Import and export: the file read and written here, on a worker; the engine sees text and objects alone.

    def _parent(self) -> Optional[Gtk.Window]:
        root = self.row.get_root()
        return root if isinstance(root, Gtk.Window) else None

    def choose_import(self) -> None:
        """Ask which file to import servers from; read it on a worker, at most one byte more than `mcp_import`
        takes, and offer what it holds."""
        dialog = Gtk.FileDialog(title=_('Import Servers'))

        def chosen(dialog, result):
            try:
                file = dialog.open_finish(result)
            except GLib.Error:
                return
            if file is None or self.closed:
                return
            self._say('')
            self.directory.call(_read_file, lambda data, error: self._file_read(data, error, file.get_basename()),
                                file)
        dialog.open(self._parent(), None, chosen)

    def _file_read(self, data: Optional[bytes], error, file_name: Optional[str]) -> None:
        if self.closed:
            return
        if data is None:
            self._say((error.message if isinstance(error, GLib.Error) else str(error)) or _('Error occurred.'))
            return
        self.offer_import(data, file_name)

    def offer_import(self, data: bytes, file_name: Optional[str]) -> Optional['ImportDialog']:
        """Show what a file holds, for the person to confirm (`ImportDialog`); a file that cannot be read is said."""
        if self.closed:
            return None
        self.outcome.set_visible(False)
        try:
            entries, unread = mcp_import.read(data, [server['name'] for server in self.servers or ()], self.flatpak)
        except mcp_import.ImportRefused as exc:
            self._say(str(exc))
            return None
        self._say('')
        view = ImportDialog(self, entries, unread, file_name)
        self.import_view = view
        view.dialog.present(self.row)
        return view

    def imported(self, outcomes: list, unread: list) -> None:
        """What an import did, in words: how many servers arrived, and each that did not, by its name."""
        if self.closed:
            return
        arrived = sum(1 for _entry, _name, error in outcomes if error is None)
        lines = [_('Servers imported: {0}').format(arrived)]
        lines += [_('{0} was not imported: {1}').format(plain(item.source), plain(item.words)) for item in unread]
        lines += [_('{0} was not imported: {1}').format(plain(name), plain(error))
                  for _entry, name, error in outcomes if error is not None]
        self.outcome.set_text('\n'.join(lines))
        self.outcome.set_visible(True)
        self.refresh()

    def export(self, save: Callable[[str], None]) -> None:
        """Read the list as it is and give it, in Claude Desktop's form and with no secret value, to `save`."""
        self._say('')
        self.outcome.set_visible(False)

        def read(found, error) -> None:
            if self.closed:
                return
            if found is None:
                self._say(str(error) or _('Error occurred.'))
                return
            save(mcp_import.export(found['servers']))
        self.directory.call(self.engine.list_servers, read)

    def _save_file(self, text: str) -> None:
        """Ask where to write an export, and write it on a worker."""
        dialog = Gtk.FileDialog(title=_('Export Servers'), initial_name='mcp-servers.json')
        data = text.encode('utf-8')

        def chosen(dialog, result):
            try:
                file = dialog.save_finish(result)
            except GLib.Error:
                return
            if file is None or self.closed:
                return
            self.directory.call(lambda: file.replace_contents(data, None, False,
                                                              Gio.FileCreateFlags.REPLACE_DESTINATION, None),
                                self._file_written)
        dialog.save(self._parent(), None, chosen)

    def _file_written(self, _found, error) -> None:
        if self.closed:
            return
        if error is not None:
            self._say((error.message if isinstance(error, GLib.Error) else str(error)) or _('Error occurred.'))
            return
        self.exported()

    def exported(self) -> None:
        self.outcome.set_text(_('Servers exported, their secret values left out.'))
        self.outcome.set_visible(True)

    def close(self) -> None:
        self.closed = True
        for disconnect in self._disconnect:
            disconnect()
        if self.editor is not None:
            self.editor.close()
        if self.log_view is not None:
            self.log_view.dialog.force_close()
        if self.import_view is not None:
            self.import_view.dialog.force_close()


def _read_file(file: Gio.File) -> bytes:
    """A file's bytes, at most one more than `mcp_import` takes, so that a larger one is said to be."""
    most = mcp_import.MOST_BYTES + 1
    stream, pieces, size = file.read(None), [], 0
    try:
        while size < most:
            piece = stream.read_bytes(most - size, None).get_data() or b''
            if not piece:
                break
            pieces.append(piece)
            size += len(piece)
    finally:
        stream.close(None)
    return b''.join(pieces)


class ImportDialog:
    """What a file holds, before it is imported (see the module): each server with a switch to leave it out, the
    name offered, what the person should know of it, and each value that looks secret offered as secret; then those
    that cannot be read, each with why."""

    def __init__(self, owner: McpServers, entries: list, unread: list, file_name: Optional[str]) -> None:
        self.owner, self.entries, self.unread, self.file_name = owner, entries, unread, file_name
        self.choices: list = []  # (entry, its switch, its name row, {(part, name): its secret switch})
        self.importing = False
        self.dialog = Adw.Dialog(title=_('Import Servers'), content_width=560, content_height=640)
        content = Adw.PreferencesPage()
        intro = Adw.PreferencesGroup(description=_('Each server arrives off, with no tool accepted: open it, then test '
                                                   'or connect to it, to accept its tools.'))
        content.add(intro)
        for entry in entries:
            group = Adw.PreferencesGroup(title=plain(entry.source))
            if entry.notes:
                group.set_description(plain('\n'.join(entry.notes)))
            include = Gtk.Switch(active=True, valign=Gtk.Align.CENTER)
            include.update_property([Gtk.AccessibleProperty.LABEL], [_('Import {0}').format(plain(entry.source))])
            group.set_header_suffix(include)
            name = Adw.EntryRow(title=_('Name'), text=entry.name)
            group.add(name)
            secrets = {}
            for part, key in entry.secrets:
                row = Adw.SwitchRow(title=plain(key), active=True, subtitle_lines=3,
                                    subtitle=_('Looks like a secret: kept in the keyring and never shown again. Off, '
                                               'it is kept as plain text.'))
                group.add(row)
                secrets[(part, key)] = row
            include.connect('notify::active', lambda button, _spec, rows=(name, *secrets.values()):
                            self._included(button.get_active(), rows))
            self.choices.append((entry, include, name, secrets))
            content.add(group)
        if unread:
            group = Adw.PreferencesGroup(title=_('Cannot Be Imported'))
            for item in unread:
                group.add(Adw.ActionRow(title=plain(item.source), subtitle=plain(item.words), use_markup=False,
                                        subtitle_lines=4))
            content.add(group)
        self.import_button = Gtk.Button(label=_('Import'), css_classes=['suggested-action'],
                                        sensitive=bool(entries))
        self.import_button.connect('clicked', lambda _button: self.confirm())
        cancel = Gtk.Button(label=_('Cancel'))
        cancel.connect('clicked', lambda _button: self.dialog.close())
        header = Adw.HeaderBar(show_start_title_buttons=False, show_end_title_buttons=False)
        header.pack_start(cancel)
        header.pack_end(self.import_button)
        toolbar = Adw.ToolbarView(content=content)
        toolbar.add_top_bar(header)
        self.dialog.set_child(toolbar)
        self.dialog.connect('closed', lambda *_args: self._closed())

    @staticmethod
    def _included(on: bool, rows: tuple) -> None:
        for row in rows:
            row.set_sensitive(on)

    def chosen(self) -> list:
        """(entry, name, the values to keep as secret) for each server left in."""
        return [(entry, name.get_text().strip() or entry.name,
                 {key for key, row in secrets.items() if row.get_active()})
                for entry, include, name, secrets in self.choices if include.get_active()]

    def confirm(self) -> None:
        """Add each server left in, on a worker; one refused is said, and the rest still arrive."""
        if self.importing:
            return
        chosen, engine, file_name = self.chosen(), self.owner.engine, self.file_name
        if not chosen:
            self.dialog.close()
            return
        self.importing = True
        self.import_button.set_sensitive(False)

        def add_all() -> list:
            outcomes: list = []
            for entry, name, secret in chosen:
                try:
                    engine.add_server(mcp_import.params(entry, name, secret, file_name))
                    outcomes.append((entry, name, None))
                except Exception as exc:
                    outcomes.append((entry, name, str(exc) or _('Error occurred.')))
            return outcomes
        self.owner.directory.call(add_all, self._added)

    def _added(self, outcomes, error) -> None:
        self.importing = False
        if error is not None:
            outcomes = [(entry, name, str(error) or _('Error occurred.')) for entry, name, _secret in self.chosen()]
        self.owner.imported(outcomes, self.unread)
        self.dialog.force_close()

    def _closed(self) -> None:
        if self.owner.import_view is self:
            self.owner.import_view = None


class LogView:
    """A server's log, read once as it opens (`servers/log`)."""

    def __init__(self, owner: McpServers, server: dict) -> None:
        self.owner = owner
        self.text: Optional[str] = None  # as read; None until then
        self.view = Gtk.TextView(editable=False, cursor_visible=False, monospace=True, wrap_mode=Gtk.WrapMode.WORD_CHAR,
                                 top_margin=6, bottom_margin=6, left_margin=6, right_margin=6)
        self.note = _label('dim-label')
        scrolled = Gtk.ScrolledWindow(child=self.view, vexpand=True, hexpand=True)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_top=6, margin_bottom=12,
                      margin_start=12, margin_end=12)
        box.append(self.note)
        box.append(scrolled)
        toolbar = Adw.ToolbarView(content=box)
        toolbar.add_top_bar(Adw.HeaderBar())
        self.dialog = Adw.Dialog(title=_('Log of {0}').format(plain(server['name'])), child=toolbar,
                                 content_width=640, content_height=480)
        self.dialog.connect('closed', lambda *_args: self._closed())
        owner.directory.call(owner.engine.server_log, self._read, {'id': server['id']})

    def _read(self, found, error) -> None:
        if found is None:
            self.text = ''
            self.note.set_text(str(error) or _('Error occurred.'))
        else:
            self.text = plain(found['text'])
            words = (_('The server has written nothing on its standard error yet.') if not self.text else
                     _('Only the end of the log is shown.') if found['cut'] else '')
            self.note.set_text(words)
        self.note.set_visible(bool(self.note.get_text()))
        self.view.get_buffer().set_text(self.text)

    def _closed(self) -> None:
        if self.owner.log_view is self:
            self.owner.log_view = None


class ValuesEditor:
    """A server's environment values or headers: a name, a value, and whether it is secret, for each. A secret kept
    is never shown: its value field is empty and says it is kept, and left empty keeps it."""

    def __init__(self, add_label: str, name: str) -> None:
        self.list = _boxed(name)
        self.entries: list = []  # (row, name entry, value entry, secret check, whether a value is kept)
        self.add_row = Adw.ActionRow(title=add_label, activatable=True, use_markup=False)
        self.add_row.add_prefix(Gtk.Image(icon_name='list-add-symbolic'))
        self.add_row.connect('activated', lambda _row: self.add('', '', False, False))
        self.list.append(self.add_row)

    def set(self, values: dict) -> None:
        for row, *_rest in self.entries:
            self.list.remove(row)
        self.entries = []
        for name, value in values.items():
            kept = value == {'secret': True}
            self.add(name, '' if kept else str(value), kept, kept)

    def add(self, name: str, value: str, secret: bool, kept: bool) -> None:
        name_entry = Gtk.Entry(text=name, placeholder_text=_('Name'), hexpand=True)
        value_entry = Gtk.Entry(text=value, visibility=not secret, hexpand=True,
                                placeholder_text=_('Kept in the keyring') if kept else _('Value'))
        value_entry.update_property([Gtk.AccessibleProperty.LABEL], [_('Value')])
        check = Gtk.CheckButton(label=_('Secret'), active=secret)
        check.connect('toggled', lambda button: value_entry.set_visibility(not button.get_active()))
        remove = Gtk.Button(icon_name='list-remove-symbolic', tooltip_text=_('Remove'), css_classes=['flat'],
                            valign=Gtk.Align.CENTER)
        box = Gtk.Box(spacing=6, margin_top=6, margin_bottom=6, margin_start=12, margin_end=12)
        for widget in (name_entry, value_entry, check, remove):
            box.append(widget)
        row = Gtk.ListBoxRow(child=box, activatable=False)
        entry = (row, name_entry, value_entry, check, kept)
        remove.connect('clicked', lambda _button: self._remove(entry))
        self.entries.append(entry)
        self.list.insert(row, len(self.entries) - 1)

    def _remove(self, entry) -> None:
        if entry in self.entries:
            self.entries.remove(entry)
            self.list.remove(entry[0])

    def values(self) -> dict:
        """The values as a call gives them: a secret typed as `{"secret": "<value>"}`, one left empty as kept."""
        made: dict = {}
        for _row, name_entry, value_entry, check, _kept in self.entries:
            name = name_entry.get_text().strip()
            if not name:
                continue
            value = value_entry.get_text()
            if check.get_active():
                made[name] = {'secret': value} if value else {'secret': True}
            else:
                made[name] = value
        return made


class ServerEditor:
    """See the module: one server's settings and tools, or a new server's, as a subpage of the dialog (`page`)."""

    def __init__(self, owner: McpServers, server: Optional[dict]) -> None:
        self.owner, self.engine, self.directory = owner, owner.engine, owner.directory
        self.server = server  # as listed; None until a new one is saved
        self.closed = False
        self._to_tools = False  # its tools are to be brought into view once they are read and the page has come in
        self._come_in = False
        self.tools: Optional[list] = None  # the saved server's, as `servers/get` gave them; None until read
        self.test_job: Optional[str] = None  # the test under way, or the last one
        self.tested: Optional[str] = None  # the job of the last test that found tools, for saving to accept them
        self.found: Optional[list] = None  # the tools it found
        self.test_state: Optional[str] = None  # working, cancelling, completed, failed or canceled
        self.question: Optional[Adw.AlertDialog] = None
        self.sign_dialog: Optional['SignInDialog'] = None
        self.stage: Optional[str] = None  # where Connect stands (see the module)
        self.busy = False  # whether Connect waits for another server's sign-in to end
        self._tried: dict = {}  # the server as Connect tries it, as `servers/add` takes it
        self._reads = self._follows = 0  # the reads of the server asked for; the first of them that a sign-in goes by
        self._joined = False  # whether that sign-in was begun before Connect was pressed, and none was seen under way since
        self._sign_failed: Optional[dict] = None  # the sign-in's last failure, as last shown
        self._reading = self._again = False
        self._following: Optional[Callable] = None
        self._waiting: Optional[Callable] = None
        self._on: set = set()  # the tools switched on, as last shown
        # The sandbox (see the module): a server's not saved, the changes not yet answered, and whether any was made since.
        self._form: dict = {'contained': False, 'containedFolders': [], 'containedNetwork': True}
        self._changes: list = []
        self._changed = False
        self._fresh = 0  # the first read of the server asked for after the last change was answered
        self._drawn: Optional[tuple] = None  # the folders as last listed
        self._tested_in: Optional[tuple] = None  # the sandbox of the last test (`_sandbox_now`)
        self.try_state: Optional[str] = None
        self.try_words = ''  # why it did not start
        self.missing: list = []  # the folders it lacked, to add
        self.try_job: Optional[str] = None  # the try under way
        self._tries = 0  # an answer to an earlier one is dropped
        self._try_waiting: Optional[Callable] = None
        self.saving = False
        content = Adw.PreferencesPage()
        self._build(content)
        self.save_button = Gtk.Button(label=_('Save'), css_classes=['suggested-action'])
        self.save_button.connect('clicked', lambda _button: self.save())
        header = Adw.HeaderBar()
        header.pack_end(self.save_button)
        toolbar = Adw.ToolbarView(content=content)
        toolbar.add_top_bar(header)
        self.page = Adw.NavigationPage(title=_('Add Server') if server is None else plain(server['name']),
                                       child=toolbar)
        self.page.connect('hidden', lambda *_args: self.close())
        self.page.connect('shown', lambda *_args: self._page_shown())
        self._fill()
        self.url.connect('changed', lambda _row: self._address_typed())
        self._transported()
        if server is not None:
            self.read_tools()
        self._disconnect = [self.directory.connect('servers', self._servers),
                            self.directory.connect('jobs', self._job_notice)]

    # The form.

    def _build(self, content: Adw.PreferencesPage) -> None:
        server = Adw.PreferencesGroup(title=_('Server'))
        self.name = Adw.EntryRow(title=_('Name'))
        self.transport = Adw.ComboRow(title=_('Started As'), model=Gtk.StringList.new(transport_words()))
        self.transport.connect('notify::selected', lambda *_args: self._transported())
        self.flatpak_note = _label('dim-label')
        self.flatpak_note.set_text(flatpak_words())
        self.command = Adw.EntryRow(title=_('Command'))
        self.arguments = Adw.EntryRow(title=_('Arguments, separated by spaces'))
        self.folder = Adw.EntryRow(title=_('Working Folder'))
        self.url = Adw.EntryRow(title=_('Address'))
        for widget in (self.name, self.transport, self.command, self.arguments, self.folder, self.url):
            server.add(widget)
        server.add(self.flatpak_note)
        content.add(server)
        self.environment = ValuesEditor(_('Add Environment Value'), _('Environment'))
        self.environment_group = Adw.PreferencesGroup(title=_('Environment'),
                                                      description=_('Only these values and a few of Tureen’s own, '
                                                                    'such as PATH and HOME, reach the server.'))
        self.environment_group.add(self.environment.list)
        content.add(self.environment_group)
        self._build_sandbox(content)
        self.headers = ValuesEditor(_('Add Header'), _('Headers'))
        self.headers_group = Adw.PreferencesGroup(title=_('Headers'))
        self.headers_group.add(self.headers.list)
        self.header_note = _label('dim-label')
        self.header_note.set_text(_('A server given an Authorization header is not signed in to.'))
        self.headers_group.add(self.header_note)
        content.add(self.headers_group)
        self._build_sign_in(content)
        use = Adw.PreferencesGroup(title=_('Use'))
        self.trust = Adw.ComboRow(title=_('When to Ask'), subtitle='\n'.join([
            _('For each call of this server’s tools, unless a tool has a level of its own.'), level_words()]),
            subtitle_lines=0, model=Gtk.StringList.new(trust_words()))
        self.required = Adw.SwitchRow(title=_('Required'), subtitle=_('A run that uses this server fails when it '
                                                                      'does not start.'))
        self.model_answers = Adw.SwitchRow(title=_('Let an Agent’s Model Answer Its Questions'),
                                           subtitle=_('In an agent run with nobody there, the run’s model may answer '
                                                      'what this server asks. Off, the question waits for you.'))
        self.roots = Adw.SwitchRow(title=_('Tell This Server the Agent’s Folders'), subtitle=roots_words(),
                                   subtitle_lines=0)
        self.resources = Adw.SwitchRow(title=_('Resources and Prompts'), subtitle=resources_words(), subtitle_lines=0)
        self.start_seconds = Adw.EntryRow(title=_('Time to Start (seconds; empty for the default)'))
        self.call_seconds = Adw.EntryRow(title=_('Time for a Call (seconds; empty for the default)'))
        for widget in (self.trust, self.required, self.model_answers, self.roots, self.resources,
                       self.start_seconds, self.call_seconds):
            use.add(widget)
        content.add(use)
        self._build_connect(content)
        # Test: the long task, as a model's download shows it.
        test = Adw.PreferencesGroup(title=_('Test'), description=_('Starts the server as the form has it, without '
                                                                   'saving it, lists its tools, and ends it.'))
        self.test_row = Adw.ActionRow(title=_('Test'), use_markup=False, subtitle_lines=6)
        self.spinner = Adw.Spinner(visible=False, valign=Gtk.Align.CENTER)
        self.test_button = Gtk.Button(label=_('Test'), valign=Gtk.Align.CENTER)
        self.test_button.connect('clicked', lambda _button: self.test())
        self.cancel_button = Gtk.Button(label=_('Cancel'), valign=Gtk.Align.CENTER, visible=False)
        self.cancel_button.connect('clicked', lambda _button: self.cancel_test())
        for widget in (self.spinner, self.test_button, self.cancel_button):
            self.test_row.add_suffix(widget)
        test.add(self.test_row)
        self.found_note = _label('dim-label')
        test.add(self.found_note)
        self.found_list = _boxed(_('Tools'))
        self.found_list.set_visible(False)
        test.add(self.found_list)
        self.test_add_row = self._add_missing_row()
        test.add(self.test_add_row)
        self.test_group = test
        content.add(test)
        # A saved server's tools.
        self.tools_group = Adw.PreferencesGroup(title=_('Tools'), visible=self.server is not None)
        self.accept_all = Gtk.Button(visible=False, valign=Gtk.Align.CENTER)
        self.accept_all.connect('clicked', lambda _button: self._accept(self._marked()))
        self.tools_group.set_header_suffix(self.accept_all)
        self.tools_note = _label('dim-label')
        self.level_note = _label('dim-label')
        self.level_note.set_text(level_words())
        self.tools_list = _boxed(_('Tools'))
        self.switches = ToolSwitches(self.tools_list, self._tool_switched)
        self.trust_rows: dict = {}  # a tool's name -> its row Trust as Read-Only in Chats
        self.tools_group.add(self.tools_note)
        self.tools_group.add(self.level_note)
        self.tools_group.add(self.tools_list)
        content.add(self.tools_group)
        self.remove_group = Adw.PreferencesGroup(visible=self.server is not None)
        remove = Adw.ActionRow(title=_('Remove Server'), use_markup=False,
                               subtitle=_('Its rules, its tools and its secret values are removed with it.'))
        self.remove_button = Gtk.Button(label=_('Remove'), valign=Gtk.Align.CENTER, css_classes=['destructive-action'])
        self.remove_button.connect('clicked', lambda _button: self._ask_remove())
        remove.add_suffix(self.remove_button)
        self.remove_group.add(remove)
        content.add(self.remove_group)
        self.notice = _label('error')
        notice = Adw.PreferencesGroup()
        notice.add(self.notice)
        content.add(notice)

    def _build_connect(self, content: Adw.PreferencesPage) -> None:
        self.connect_group = Adw.PreferencesGroup(title=_('Connect'), description=_(
            'Connects to the server as the form has it and lists its tools. A server that asks you to sign in is saved '
            'first.'))
        self.connect_row = Adw.ActionRow(use_markup=False, title_lines=0, subtitle_lines=0)
        self.connect_spinner = Adw.Spinner(valign=Gtk.Align.CENTER)
        self.connect_button = Gtk.Button(label=_('Connect'), valign=Gtk.Align.CENTER)
        self.connect_button.connect('clicked', lambda _button: self.connect_server())
        self.stop_button = Gtk.Button(label=_('Cancel'), valign=Gtk.Align.CENTER)
        self.stop_button.connect('clicked', lambda _button: self.stop_connecting())
        self.accept_button = Gtk.Button(label=_('Accept Tools'), valign=Gtk.Align.CENTER,
                                        css_classes=['suggested-action'])
        self.accept_button.connect('clicked', lambda _button: self.accept_found())
        for widget in (self.connect_spinner, self.connect_button, self.stop_button, self.accept_button):
            self.connect_row.add_suffix(widget)
        self.connect_group.add(self.connect_row)
        self.connect_note = _label('dim-label')
        self.connect_group.add(self.connect_note)
        self.connect_list = _boxed(_('Tools'))
        self.connect_group.add(self.connect_list)
        content.add(self.connect_group)

    def _build_sign_in(self, content: Adw.PreferencesPage) -> None:
        self.sign_group = Adw.PreferencesGroup()
        self.sign_row = Adw.ActionRow(use_markup=False, subtitle_lines=0, visible=False)
        self.sign_in_button = Gtk.Button(label=_('Sign In…'), valign=Gtk.Align.CENTER)
        self.sign_in_button.connect('clicked', lambda _button: self.sign_in())
        self.give_up_button = Gtk.Button(label=_('Give Up'), valign=Gtk.Align.CENTER)
        self.give_up_button.connect('clicked', lambda _button: self.give_up_sign_in())
        self.sign_out_button = Gtk.Button(label=_('Sign Out'), valign=Gtk.Align.CENTER)
        self.sign_out_button.connect('clicked', lambda _button: self.sign_out())
        for button in (self.sign_in_button, self.give_up_button, self.sign_out_button):
            self.sign_row.add_suffix(button)
        self.client_row = Adw.ExpanderRow(title=_('Sign-in client'))
        self.client_row.add_row(Adw.ActionRow(use_markup=False, title_lines=0, title=_(
            'Most servers need neither: Tureen introduces itself. Enter them only for a server whose sign-in site takes no '
            'program it does not know, with the id that site gave you for Tureen.')))
        self.client_id = Adw.EntryRow(title=_('Client ID'))
        self.client_secret = Adw.PasswordEntryRow(title=_('Client Secret'))
        self.client_row.add_row(self.client_id)
        self.client_row.add_row(self.client_secret)
        self.sign_note = _label('dim-label')
        self.sign_group.add(self.sign_row)
        self.sign_group.add(self.client_row)
        self.sign_group.add(self.sign_note)
        content.add(self.sign_group)

    def _fill_sign_in(self) -> None:
        """How the sign-in to the saved server is, as its record says (see the module)."""
        server = self.server or {}
        over_http = self.chosen_transport() == HTTP
        self.sign_group.set_visible(over_http)
        sign_in = server.get('signIn')
        self.header_note.set_visible(sign_in is None and server.get('transport') == HTTP and any(
            name.lower() == 'authorization' for name in server.get('headers') or {}))
        self.sign_row.set_visible(sign_in is not None)
        if sign_in is None:
            return
        title, said = sign_in_words(sign_in)
        self.sign_row.set_title(title)
        self.sign_row.set_subtitle(said)
        self.give_up_button.set_visible(sign_in['waiting'])
        self.sign_out_button.set_visible(not sign_in['waiting'] and sign_in['state'] == 'signedIn')
        self.sign_in_button.set_visible(not sign_in['waiting'] and sign_in['state'] != 'signedIn')
        self.sign_in_button.set_sensitive(not self.connecting)
        failed = sign_in.get('failed')
        if failed != self._sign_failed:
            self._sign_failed = failed
            if failed is not None and failed['code'] == 'noClient':
                self.client_row.set_expanded(True)

    def _fill_saved(self) -> None:
        self._fill_sandbox()
        self._fill_sign_in()

    # Signing in and out.

    def _sign_say(self, words: str) -> None:
        self.sign_note.set_text(words)
        self.sign_note.set_visible(bool(words))

    def sign_in(self) -> None:
        if self.server is None or self.closed or self.sign_dialog is not None:
            return
        self._say('')
        self._sign_say('')
        self.sign_dialog = SignInDialog(self, self.server)

    def sign_in_refused(self, error: Optional[Exception]) -> None:
        """A sign-in did not begin: why comes with the server's record, but for what is no failure of a sign-in to it."""
        if self.closed:
            return
        data = getattr(error, 'data', None)
        data = data if isinstance(data, dict) else {}
        code = data.get('code')
        if self.stage == ASKED:
            self._not_begun(code, str(error) or _('Error occurred.'), data.get('server'))
            self.read_tools()
            return
        if code in (None, 'busy', 'header', 'httpOnly'):
            self._say(str(error) or _('Error occurred.'))
        self.read_tools()

    def give_up_sign_in(self) -> None:
        """Give up the sign-in under way for this server; made for a page just left too."""
        if self.server is None:
            return

        def given_up(_found, error) -> None:
            if error is not None and not self.closed:
                self._say(str(error) or _('Error occurred.'))
        self.directory.call(self.engine.give_up_sign_in, given_up, {'id': self.server['id']})

    def sign_out(self) -> None:
        if self.server is None or self.closed:
            return
        self._say('')
        self._sign_say('')
        self.sign_out_button.set_sensitive(False)
        site = plain((self.server.get('signIn') or {}).get('site') or '—')

        def signed_out(found, error) -> None:
            if self.closed:
                return
            self.sign_out_button.set_sensitive(True)
            if found is None:
                self._say(str(error) or _('Error occurred.'))
                return
            self._sign_say((_('Signed out. {site} confirmed that it took the sign-in back.') if found['revoked'] else
                            _('Signed out here. {site} did not confirm that it took the sign-in back: it may still count '
                              'there until it ends.')).format(site=site))
        self.directory.call_apart(('mcp sign-in', self.server['id']), self.engine.sign_out_server, signed_out,
                                  {'id': self.server['id']})

    def _build_sandbox(self, content: Adw.PreferencesPage) -> None:
        self.sandbox_group = Adw.PreferencesGroup(visible=False)
        self.sandbox = Adw.SwitchRow(title=_('Run in a Sandbox'), subtitle_lines=0)
        self._sandbox_handler = self.sandbox.connect('notify::active', lambda *_args: self._sandbox_switched())
        self.network = Adw.SwitchRow(title=_('Network'), subtitle_lines=0, visible=False)
        self._network_handler = self.network.connect('notify::active', lambda *_args: self._network_switched())
        self.sandbox_failed = Adw.ActionRow(use_markup=False, subtitle_lines=0, visible=False, css_classes=['error'])
        log = Gtk.Button(icon_name='text-x-generic-symbolic', tooltip_text=_('Show Log'), valign=Gtk.Align.CENTER,
                         css_classes=['flat'])
        log.connect('clicked', lambda _button: self.server is not None and self.owner.show_log(self.server))
        self.unsandbox_button = Gtk.Button(label=_('Run Without Sandbox'), valign=Gtk.Align.CENTER)
        self.unsandbox_button.connect('clicked', lambda _button: self._ask_unsandbox())
        self.sandbox_failed.add_suffix(log)
        self.sandbox_failed.add_suffix(self.unsandbox_button)
        self.try_row = Adw.ActionRow(use_markup=False, title_lines=0, subtitle_lines=0, visible=False)
        self.try_spinner = Adw.Spinner(valign=Gtk.Align.CENTER)
        self.try_row.add_suffix(self.try_spinner)
        self.try_add_row = self._add_missing_row()
        self.sandbox_folders = _boxed(_('Folders in the Sandbox'))
        self.add_folder_row = Adw.ActionRow(title=_('Add Folder…'), activatable=True, use_markup=False)
        self.add_folder_row.add_prefix(Gtk.Image(icon_name='list-add-symbolic'))
        self.add_folder_row.connect('activated', lambda _row: select_folder(self.page, self.folder_chosen))
        self.folder_rows: dict = {}  # path -> (row, its access drop-down, its remove button)
        self.suggested_rows: dict = {}  # path -> (row, its Add button)
        self.sandbox_folders.append(self.add_folder_row)
        for widget in (self.sandbox, self.network, self.sandbox_failed, self.try_row, self.try_add_row):
            self.sandbox_group.add(widget)
        self.sandbox_group.add(self.sandbox_folders)
        content.add(self.sandbox_group)

    def _add_missing_row(self) -> Adw.ActionRow:
        row = Adw.ActionRow(title=_('Add and Try Again'), activatable=True, use_markup=False, title_lines=0,
                            subtitle_lines=0, visible=False)
        row.add_prefix(Gtk.Image(icon_name='list-add-symbolic'))
        row.connect('activated', lambda _row: self.add_missing())
        return row

    def _kept(self) -> bool:
        """Whether the sandbox is a saved server's, changed by the engine, and not the form's."""
        return self.server is not None and self.server['transport'] == STDIO

    def _wanted(self) -> dict:
        """The server's record, or what the form has of one, with the changes to its sandbox still to be answered."""
        record = dict(self.server or {}) if self._kept() else dict(self._form)
        for change in self._changes:
            record.update(change(record))
        return record

    def _sandbox_now(self) -> Optional[tuple]:
        """The sandbox the server runs in as the page has it, to be compared; None outside one."""
        wanted = self._wanted()
        if self.chosen_transport() != STDIO or not wanted['contained']:
            return None
        return bool(wanted['containedNetwork']), [(item['path'], item['write']) for item in wanted['containedFolders']]

    def _fill_sandbox(self) -> None:
        """The server's sandbox, as its record or the form has it (see the module)."""
        server = self._wanted()
        shown = not self.owner.flatpak and self.chosen_transport() == STDIO
        self.sandbox_group.set_visible(shown)
        self._draw_try()
        if not shown:
            return
        contained = bool(server.get('contained'))
        available = bool(self.owner.sandbox.get('available'))
        self.sandbox.handler_block(self._sandbox_handler)
        self.sandbox.set_active(contained)
        self.sandbox.handler_unblock(self._sandbox_handler)
        self.sandbox.set_sensitive(contained or available)
        why = self.owner.sandbox.get('why')
        self.sandbox.set_subtitle(plain(why) if why and not (contained and available) else sandbox_words())
        network = bool(server.get('containedNetwork', True))
        self.network.handler_block(self._network_handler)
        self.network.set_active(network)
        self.network.handler_unblock(self._network_handler)
        self.network.set_subtitle(network_words(network))
        self.network.set_visible(contained)
        state = server.get('state') or {}
        failed = contained and state.get('state') == 'failed'
        self.sandbox_failed.set_visible(failed)
        self.sandbox_failed.set_title(state_words(server) if failed else '')
        folders = [dict(item) for item in server['containedFolders']]
        paths = [item['path'] for item in folders]
        suggested = [dict(item) for item in server.get('suggestedFolders') or () if item['path'] not in paths]
        if self._drawn == (folders, suggested):
            return
        self._drawn = (folders, suggested)
        rows = [row for row, *_rest in (*self.folder_rows.values(), *self.suggested_rows.values())]
        if any(row.get_focus_child() is not None or row.has_focus() for row in rows):
            self.add_folder_row.grab_focus()  # its row goes
        for row in rows:
            self.sandbox_folders.remove(row)
        self.folder_rows, self.suggested_rows = {}, {}
        for item in folders:
            path = item['path']
            row = Adw.ActionRow(title=visible_line(path), use_markup=False)
            access = Gtk.DropDown.new_from_strings(access_words())
            access.set_valign(Gtk.Align.CENTER)
            access.set_selected(1 if item['write'] else 0)
            access.update_property([Gtk.AccessibleProperty.LABEL], [visible_line(path)])
            access.connect('notify::selected', lambda chosen, _spec, path=path: self._folder_access(
                path, chosen.get_selected() == 1))
            remove = Gtk.Button(icon_name='user-trash-symbolic', tooltip_text=_('Remove'), valign=Gtk.Align.CENTER,
                                css_classes=['flat'])
            remove.connect('clicked', lambda _button, path=path: self._sandbox_change(lambda record: {
                'containedFolders': [kept for kept in record['containedFolders'] if kept['path'] != path]}))
            row.add_suffix(access)
            row.add_suffix(remove)
            self.folder_rows[path] = (row, access, remove)
            self.sandbox_folders.insert(row, len(self.folder_rows) - 1)
        for item in suggested:
            path = item['path']
            row = Adw.ActionRow(title=visible_line(path), use_markup=False, subtitle_lines=0,
                                subtitle=_('Suggested for the server’s command.') + ' '
                                + access_words()[1 if item['write'] else 0])
            add = Gtk.Button(label=_('Add'), valign=Gtk.Align.CENTER)
            add.connect('clicked', lambda _button, item=item: self._add_folders([item]))
            row.add_suffix(add)
            self.suggested_rows[path] = (row, add)
            self.sandbox_folders.insert(row, len(self.folder_rows) + len(self.suggested_rows) - 1)

    def _draw_try(self) -> None:
        """How the try of the sandbox is, and the folders it lacked."""
        state = self.try_state
        self.try_row.set_visible(state is not None)
        self.try_spinner.set_visible(state == STARTING)
        self.try_row.set_title({STARTING: _('Starting it in the sandbox…'), STARTED: _('It started in the sandbox.'),
                                NOT_STARTED: _('It did not start in the sandbox.')}.get(state or '', ''))
        self.try_row.set_subtitle(_('A tool may still need a folder that is not shown.') if state == STARTED else
                                  plain(self.try_words) if state == NOT_STARTED else '')
        (self.try_row.add_css_class if state == NOT_STARTED else self.try_row.remove_css_class)('error')
        listed = '\n'.join(f"{visible_line(item['path'])}: {access_words()[1 if item['write'] else 0]}"
                           for item in self.missing)
        for row, shown, following in ((self.try_add_row, self._kept(), self.sandbox),
                                      (self.test_add_row, not self._kept(), self.test_button)):
            shown = shown and bool(self.missing)
            if not shown and row.has_focus():
                following.grab_focus()
            row.set_subtitle(listed)
            row.set_visible(shown)

    def folder_chosen(self, path: Optional[str]) -> None:
        """A folder chosen for the sandbox: added, read-only."""
        if path:
            self._add_folders([{'path': path, 'write': False}])

    def _add_folders(self, folders: list) -> None:
        self._sandbox_change(lambda record: {'containedFolders': with_folders(record, folders)})

    def add_missing(self) -> None:
        """Add and Try Again: the folders the server lacked, added; then it is tried, as saved or, not saved yet, by Test."""
        folders, self.missing = self.missing, []
        if not folders or self.closed:
            return
        self._add_folders(folders)
        if not self._kept():
            self.test()

    def _folder_access(self, path: str, write: bool) -> None:
        if any(item['path'] == path and item['write'] != write for item in self._wanted()['containedFolders']):
            self._sandbox_change(lambda record: {'containedFolders': [
                dict(item, write=write) if item['path'] == path else item for item in record['containedFolders']]})

    def _sandbox_switched(self) -> None:
        on = self.sandbox.get_active()
        if on == bool(self._wanted()['contained']):
            return
        if on or not self._kept():
            self._sandbox_change(lambda _record: {'contained': on})
        else:
            self._ask_unsandbox()

    def _network_switched(self) -> None:
        """The contained server's network turned on or off: saved, asking nothing (WP-224)."""
        on = self.network.get_active()
        if on != bool(self._wanted()['containedNetwork']):
            self._sandbox_change(lambda _record: {'containedNetwork': on})

    def _ask_unsandbox(self) -> None:
        """Run the server without its sandbox, once the person confirms what that means."""
        if self.server is None or self.closed:
            return
        self.question = ask(self.page, _('Run Without Sandbox?'),
                            _('Outside the sandbox the server can read and change every file you can, Tureen’s data '
                              'among them.'), 'unsandbox', _('Run Without Sandbox'),
                            lambda: self._sandbox_change(lambda _record: {'contained': False}), destructive=True,
                            closed=self._unasked, cancelled=self._fill_sandbox)

    def _unasked(self) -> None:
        self.question = None

    def _sandbox_change(self, change: Callable[[dict], dict]) -> None:
        """A change to the sandbox, as `change` gives it for a record: sent once those before it are answered (see the
        module), or put in the form."""
        if self.closed:
            return
        self._say('')
        if self._kept():
            self._stop_trying()
            self._changes.append(change)
            self.try_state = STARTING if self._wanted()['contained'] else None
            if len(self._changes) == 1:
                self._send_change()
        else:
            self._form.update(change(self._form))
            self.missing = []
            GLib.idle_add(self._form_changed)  # not here: the row that was pressed may go
        self._draw_try()
        if self.tested is not None and self._tested_in != self._sandbox_now():
            self._test_outdated()

    def _form_changed(self) -> bool:
        if not self.closed:
            self._fill_sandbox()
        return False

    def _send_change(self) -> None:
        assert self.server is not None
        self.directory.call(self.engine.update_server, self._sandbox_written,
                            {'id': self.server['id'], **self._changes[0](self.server)})

    def _sandbox_written(self, found, error) -> None:
        """A change answered: the next is sent; after the last the sandbox is tried."""
        self._changes.pop(0)
        if found is not None:
            self.server, self._changed = dict(found['server']), True
            self._fresh = self._reads + 1
        if self._changes:
            self._send_change()
        if self.closed:
            return
        if found is None:
            self._say(str(error) or _('Error occurred.'))
            self._drawn = None  # a row may show what was refused
        if not self._changes:
            changed, self._changed = self._changed, False
            if changed and self.server is not None and self.server['contained']:
                self._try_sandbox()
            else:
                self.try_state = None
        self._fill_sandbox()
        self.owner.refresh()

    # Trying the sandbox (see the module).

    def _try_sandbox(self) -> None:
        assert self.server is not None
        self._stop_trying()
        self.try_state = STARTING
        number, server = self._tries, self.server
        self.directory.call(self.engine.test_server, lambda found, error: self._try_begun(found, error, number),
                            {'id': server['id'], **{name: server[name] for name in (*STARTED_WITH, *SANDBOX)}})

    def _try_begun(self, found, error, number: int) -> None:
        if number != self._tries:
            if found is not None:
                self.directory.call(self.engine.cancel_job, lambda *_args: None, {'id': found['jobId']})
        elif found is None:
            self._try_ended(NOT_STARTED, str(error))
        else:
            self.try_job = found['jobId']
            self._try_waiting = self.directory.wait_job(self.try_job, lambda job, failed: self._try_done(
                job, failed, number))

    def _try_done(self, job, error, number: int) -> None:
        if number != self._tries:
            return
        self.try_job = self._try_waiting = None
        if job is None:
            self._try_ended(NOT_STARTED, str(error) if error is not None else '')
        elif job['state'] == 'failed':
            self._try_ended(NOT_STARTED, job.get('error') or '', (job.get('errorData') or {}).get('folders') or [])
        else:
            self._try_ended(STARTED if job['state'] == 'completed' else None)

    def _try_ended(self, state: Optional[str], words: str = '', missing: Any = ()) -> None:
        self.try_state, self.try_words, self.missing = state, words or _('Error occurred.'), list(missing)
        self._draw_try()

    def _stop_trying(self) -> None:
        """The try under way, if there is one, is cancelled, and what it or the last one said is taken back."""
        self._tries += 1
        waiting, job, self._try_waiting, self.try_job = self._try_waiting, self.try_job, None, None
        self.try_state, self.missing = None, []
        if waiting is not None:
            waiting()
        if job is not None:
            self.directory.call(self.engine.cancel_job, lambda *_args: None, {'id': job})

    def _fill(self) -> None:
        server = self.server
        barred = self.owner.flatpak
        if server is None:
            self.transport.set_selected(TRANSPORTS.index(HTTP if barred else STDIO))
            self.transport.set_sensitive(not barred)
            self.flatpak_note.set_visible(barred)
            return
        self.name.set_text(server['name'])
        self.transport.set_selected(TRANSPORTS.index(server['transport']))
        self.transport.set_sensitive(not barred)
        self.flatpak_note.set_visible(barred)
        self.command.set_text(server.get('command') or '')
        self.arguments.set_text(shlex.join(server.get('arguments') or []))
        self.folder.set_text(server.get('workingFolder') or '')
        self.url.set_text(server.get('url') or '')
        self.environment.set(server.get('environment') or {})
        self.headers.set(server.get('headers') or {})
        self.client_id.set_text(server.get('clientId') or '')
        if server.get('clientSecret'):
            self.client_secret.set_title(_('Client Secret (kept in the keyring)'))
        self.trust.set_selected(TRUST.index(server['trust']))
        self.required.set_active(server['isRequired'])
        self.model_answers.set_active(server['modelAnswers'])
        self.roots.set_active(bool(server.get('roots')))
        self.resources.set_active(bool(server.get('resources')))
        for row, seconds in ((self.start_seconds, server.get('startSeconds')),
                             (self.call_seconds, server.get('callSeconds'))):
            row.set_text('' if seconds is None else f'{seconds:g}')

    def chosen_transport(self) -> str:
        return TRANSPORTS[min(self.transport.get_selected(), len(TRANSPORTS) - 1)]

    def _transported(self) -> None:
        stdio = self.chosen_transport() == STDIO
        for widget in (self.command, self.arguments, self.folder, self.environment_group):
            widget.set_visible(stdio)
        for widget in (self.url, self.headers_group):
            widget.set_visible(not stdio)
        barred = stdio and self.owner.flatpak
        self.test_button.set_sensitive(not barred and self.test_state not in ('working', 'cancelling'))
        self.test_group.set_visible(stdio)
        self.connect_group.set_visible(not stdio)
        self._draw_connect()
        self._fill_saved()

    @staticmethod
    def _seconds(row: Adw.EntryRow) -> Optional[float]:
        text = row.get_text().strip()
        if not text:
            return None
        try:
            seconds = float(text)
        except ValueError:
            seconds = 0.0
        if not 0 < seconds < float('inf'):
            raise FormError(_('A time limit is a number of seconds above 0.'))
        return seconds

    def fields(self) -> dict:
        """The form as `servers/add` takes it, the other transport's fields empty; FormError, in words."""
        transport = self.chosen_transport()
        made: dict = {'transport': transport, 'trust': TRUST[min(self.trust.get_selected(), len(TRUST) - 1)],
                      'isRequired': self.required.get_active(), 'modelAnswers': self.model_answers.get_active(),
                      'roots': self.roots.get_active(), 'resources': self.resources.get_active(),
                      'startSeconds': self._seconds(self.start_seconds), 'callSeconds': self._seconds(self.call_seconds),
                      'command': None, 'arguments': [], 'workingFolder': None, 'environment': {}, 'url': None,
                      'headers': {}}
        name = self.name.get_text().strip()
        if name:
            made['name'] = name
        if transport == STDIO:
            try:
                arguments = shlex.split(self.arguments.get_text())
            except ValueError:
                raise FormError(_('The arguments could not be read: a quotation mark is not closed.')) from None
            made.update(command=self.command.get_text().strip() or None, arguments=arguments,
                        workingFolder=self.folder.get_text().strip() or None, environment=self.environment.values())
            if not self._kept():  # a saved server's is saved as it is changed
                made.update(self._form)
        else:
            made.update(url=self.url.get_text().strip() or None, headers=self.headers.values(),
                        clientId=self.client_id.get_text().strip() or None)
            secret = self.client_secret.get_text()
            if secret:  # left empty, the one kept stays, unless the id is another
                made['clientSecret'] = {'secret': secret}
        return made

    def program_changed(self, fields: dict) -> bool:
        """Whether saving makes the saved server another program (S21)."""
        server = self.server
        if server is None:
            return False
        return any(fields.get(name) != server.get(name) for name in ('transport', 'command', 'arguments', 'url'))

    def _say(self, words: Optional[str]) -> None:
        self.notice.set_text(plain(words or ''))
        self.notice.set_visible(bool(words))

    # Test.

    def test(self) -> None:
        """Test the server as the form has it, as the engine's job."""
        if self.test_state in ('working', 'cancelling') or self.closed:
            return
        try:
            params = self.fields()
        except FormError as exc:
            self._say(str(exc))
            return
        if self.server is not None:
            params['id'] = self.server['id']
        if params['transport'] == STDIO and self.owner.flatpak:
            return
        if self._kept() and params['transport'] == STDIO:
            wanted = self._wanted()
            params.update({name: wanted[name] for name in SANDBOX})
        self._tested_in = self._sandbox_now()
        self._say('')
        if self.stage is not None:  # what Connect found is another program's now
            self._stand(None)
        self._begin_test(params)
        self._test_shown(_('Starting the server…'))

    def _begin_test(self, params: dict) -> None:
        # A later test replaces the last: saving never accepts an earlier test's list, nor a failed test's.
        self.test_job, self.found, self.tested, self.test_state = None, None, None, 'working'
        if not self._kept():
            self.missing = []
            self._draw_try()
        self.directory.call(self.engine.test_server, self._test_started, params)

    def _test_started(self, found, error) -> None:
        if self.closed:
            if found is not None:
                self.directory.call(self.engine.cancel_job, lambda *_args: None, {'id': found['jobId']})
            return
        if found is None:
            self._test_ended('failed', str(error) or _('Error occurred.'))
            return
        self.test_job = found['jobId']
        self._waiting = self.directory.wait_job(self.test_job, self._test_done)
        if self.test_state == 'cancelling':  # cancelled before the job was known
            self.directory.call(self.engine.cancel_job, lambda *_args: None, {'id': self.test_job})

    def _job_notice(self, notice: dict) -> None:
        """The job's progress: what the test is doing, in words."""
        if notice.get(REATTACHED) or notice.get('id') != self.test_job or self.test_state != 'working' or self.stage:
            return
        status = notice.get('status')
        if status == 'listing':
            self._test_shown(_('Reading its tools…'))
        elif status == 'starting':
            self._test_shown(_('Starting the server…'))

    def _test_done(self, job, error) -> None:
        self._waiting = None
        if self.closed:
            return
        if job is None:
            self._test_ended('failed', str(error) if error is not None else _('Error occurred.'))
        elif job['state'] == 'completed' and isinstance(job.get('result'), dict):
            self.found = job['result']['tools']
            self.tested = job['id']
            self._test_ended('completed', None)
            if self.stage is None and self._tested_in != self._sandbox_now():
                self._test_outdated()
        elif job['state'] == 'canceled':
            self._test_ended('canceled', None)
        else:
            data = job.get('errorData') or {}
            if not self._kept() and self._tested_in == self._sandbox_now():
                self.missing = list(data.get('folders') or ())
                self._draw_try()
            self._test_ended('failed', job.get('error') or _('Error occurred.'), data.get('code'))

    def _test_outdated(self) -> None:
        """What the last test found was in another sandbox than the server's now: it is not to be accepted."""
        self.found = self.tested = None
        self._test_shown(_('The sandbox was changed after the test. Test again to accept the tools.'))

    def cancel_test(self) -> None:
        if self.test_state != 'working':
            return
        self.test_state = 'cancelling'
        if self.stage is None:
            self._test_shown(self.test_row.get_subtitle() or '')
        else:
            self._draw_connect()
        if self.test_job is not None:
            self.directory.call(self.engine.cancel_job, lambda *_args: None, {'id': self.test_job})

    def _test_shown(self, status: str) -> None:
        running = self.test_state in ('working', 'cancelling')
        self.test_row.set_subtitle(status)
        self.spinner.set_visible(running)
        self.test_button.set_visible(not running)
        self.cancel_button.set_visible(running)
        self.cancel_button.set_sensitive(self.test_state == 'working')
        self.found_note.set_visible(False)
        self.found_list.set_visible(False)

    def _test_ended(self, state: str, error: Optional[str], code: Optional[str] = None) -> None:
        self.test_state = state
        if self.stage is not None:
            self._tried_out(state, error or '', code)
            return
        if state == 'completed':
            found = self.found or []
            words = (_('Tools found: {0}. Saving the server accepts them.').format(len(found)) if found
                     else _('The server started and offers no tools.'))
        elif state == 'canceled':
            words = _('The test was cancelled, and the server ended.')
        else:
            words = _('The server could not be reached: {0}').format(plain(error))
        self._test_shown(words)
        self._transported()
        self._list_found(self.found_list, self.found_note)

    def _list_found(self, listbox: Gtk.ListBox, note: Gtk.Label) -> None:
        """The tools the last test found, listed, with what `note` says of them; none where it failed."""
        _clear(listbox)
        for tool in self.found or ():
            row = Adw.ActionRow(title=plain(tool['title'] or tool['name']), subtitle=plain(tool['description']),
                                use_markup=False, subtitle_lines=3)
            listbox.append(row)
        listbox.set_visible(bool(self.found))
        note.set_text(marks_words(self.found or []) or '')
        note.set_visible(bool(note.get_text()))

    # Connect (see the module).

    @property
    def connecting(self) -> bool:
        """Whether Connect is on its way: neither at rest nor at the tools found."""
        return self.stage not in (None, FOUND)

    def _connected(self) -> bool:
        """Whether the server at the form's address was connected to: by Connect, or, as its record says, before."""
        if self.tested is not None:
            return True
        server = self.server or {}
        counts = server.get('toolCounts') or {}
        return bool(server.get('transport') == HTTP and server.get('url') == (self.url.get_text().strip() or None)
                    and (server.get('protocolForm') or counts.get('accepted') or counts.get('marked')))

    def _stand(self, stage: Optional[str], words: str = '') -> None:
        """Connect is at `stage` now, `words` below what the row says of it."""
        self.stage = stage
        name = plain(str(self._tried.get('name') or ''))
        found = self.found or []
        self.connect_row.set_title({
            TRYING: _('Connecting…'), SAVING: _('{server} asks you to sign in').format(server=name),
            ASKED: _('{server} asks you to sign in').format(server=name), BROWSER: _('Finish in your browser'),
            READING: _('Signed in. Reading its tools…'),
            FOUND: (ngettext('{count} tool found', '{count} tools found', len(found)).format(count=len(found)) if found
                    else _('The server started and offers no tools.'))}.get(stage or '', _('Connect')))
        self.connect_row.set_subtitle(plain(words))
        if stage != FOUND:
            _clear(self.connect_list)
        self._draw_connect()
        self._fill_sign_in()

    def _draw_connect(self) -> None:
        """The row's buttons, and what else of the page goes by where Connect stands."""
        stage, http = self.stage, self.chosen_transport() == HTTP
        buttons = (self.connect_button, self.stop_button, self.accept_button)
        held = any(button.has_focus() for button in buttons)
        working = self.test_state in ('working', 'cancelling')
        self.connect_row.set_title(self.connect_row.get_title() or _('Connect'))
        self.connect_spinner.set_visible(self.connecting)
        offered = stage == FOUND and bool(self.found)
        self.connect_button.set_visible(not self.connecting and not offered)
        self.connect_button.set_sensitive(not working and not self.busy and not self.saving)
        self.stop_button.set_visible(stage in (TRYING, BROWSER, READING))
        self.stop_button.set_sensitive(self.test_state != 'cancelling')
        self.accept_button.set_visible(offered)
        self.accept_button.set_sensitive(not self.saving)
        self.connect_note.set_visible(offered and bool(self.connect_note.get_text()))
        self.connect_list.set_visible(offered)
        if held:
            shown = next((button for button in (self.accept_button, self.connect_button, self.stop_button)
                          if button.get_visible()), None)
            if shown is not None:
                shown.grab_focus()
        # What the server is reached by stays as it was tried until this way is over.
        for widget in (self.url, self.headers_group, self.client_row):
            widget.set_sensitive(not self.connecting)
        self.transport.set_sensitive(not self.connecting and not self.owner.flatpak)
        self.save_button.set_sensitive(not self.saving and stage not in (TRYING, SAVING, ASKED, READING))
        connected = not http or self._connected()
        for button, suggested in ((self.connect_button, not connected), (self.save_button, connected)):
            (button.add_css_class if suggested else button.remove_css_class)('suggested-action')

    def _address_typed(self) -> None:
        """Another address: what was found at the one before is not this one's."""
        if self.stage == FOUND and self.url.get_text().strip() != (self._tried.get('url') or ''):
            self.found = self.tested = None
            self._stand(None)
        else:
            self._draw_connect()

    def _name_fault(self, name: Optional[str]) -> Optional[str]:
        """Why the server cannot be saved under this name, in words, as far as the window knows; the engine decides."""
        if not name or len(name) > NAME_LENGTH or not NAME.fullmatch(name):
            return _('A server’s name may hold letters and digits, with single hyphens or underscores between '
                     'them, up to {count} characters.').format(count=NAME_LENGTH)
        if name.lower() == RESERVED:
            return _('The name tureen is Tureen’s own; choose another name for this server.')
        own = self.server['id'] if self.server is not None else None
        other = next((server['name'] for server in self.owner.servers or ()
                      if server['name'].lower() == name.lower() and server['id'] != own), None)
        return _('Another server is already named {name}.').format(name=plain(other)) if other is not None else None

    def connect_server(self) -> None:
        """Connect pressed: the name looked at, then the server tried as the form has it."""
        if self.closed or self.connecting or self.saving or self.busy or self.test_state in ('working', 'cancelling'):
            return
        self._say('')
        self._sign_say('')
        self.found = self.tested = None
        try:
            params = self.fields()
            fault = self._name_fault(params.get('name'))
        except FormError as exc:
            fault = str(exc)
        if fault is not None:
            self._stand(None, fault)
            return
        self._tried = params
        if ((self.server or {}).get('signIn') or {}).get('waiting') and not self.program_changed(params):
            self._follow(joined=True)  # begun before, from the row or before the page was left
            return
        self._try(TRYING)

    def _try(self, stage: str) -> None:
        self._begin_test(dict(self._tried, **({'id': self.server['id']} if self.server is not None else {})))
        self._stand(stage)

    def _tried_out(self, state: str, error: str, code: Optional[str]) -> None:
        """How trying the server ended (`_test_ended`)."""
        if state == 'completed':
            self._list_found(self.connect_list, self.connect_note)
            self._stand(FOUND)
        elif state == 'canceled':
            self._stand(None, _('Connecting was cancelled.'))
        elif code == 'signIn' and self.stage == TRYING:
            self._stand(SAVING)
            if self.program_changed(self._tried):
                self._ask_reset(self._tried, SAVING)
            else:
                self._save(self._tried, SAVING)
        elif code is not None:  # signed in, and asked again; or never to be signed in to
            self._stand(None, error)
        else:
            self._stand(None, _('The server could not be reached: {0}').format(error))

    def _saved_for_sign_in(self) -> None:
        """The server is saved, and asks for a sign-in: the dialog, which alone opens the browser."""
        assert self.server is not None
        self._stand(ASKED, _('Saved.'))
        self.read_tools()
        self.sign_dialog = SignInDialog(self, self.server, saved=True)

    def _not_begun(self, code: Optional[str], words: str, other: Optional[str]) -> None:
        """The sign-in could not begin: why, and what the person can do about it."""
        if code == 'busy':
            self.busy = True
            if other:
                words = _('A sign-in to {server} is under way: finish it in the browser, or give it up.').format(server=other)
            self.owner.refresh()  # the list says when it has ended (`server_listed`)
        elif code == 'noClient':
            self.client_row.set_expanded(True)
        self._stand(None, words)

    def sign_in_handed(self) -> None:
        """The sign-in's address was handed to the browser."""
        if not self.closed and self.stage == ASKED:
            self._follow()

    def sign_in_given_up(self) -> None:
        """The person gave the sign-in up in its dialog."""
        if not self.closed and self.stage in (ASKED, BROWSER):
            self._stand(None, _('The sign-in was given up.'))

    def _follow(self, joined: bool = False) -> None:
        """Wait for the sign-in under way to end, as a read of the server asked for from now on says it: one asked for
        before may tell of the time before it began. `joined`: it was begun before Connect was pressed, and may be over."""
        self._follows, self._joined = self._reads + 1, joined
        self._stand(BROWSER)
        self.read_tools()

    def _sign_in_moved(self) -> None:
        sign_in = (self.server or {}).get('signIn')
        if sign_in is not None and sign_in['waiting']:
            self._joined = False
        elif sign_in is not None and sign_in['state'] == 'signedIn' and not sign_in.get('failed'):
            self._try(READING)
        elif self._joined:  # it had ended before Connect was pressed: how is no answer to that press
            self._try(TRYING)
        else:
            self._stand(None, sign_in_words(sign_in)[1] if sign_in is not None else '')

    def stop_connecting(self) -> None:
        """Cancel, while the server is tried or the browser is open: the sign-in is then given up."""
        if self.stage == BROWSER:
            self.give_up_sign_in()
        else:
            self.cancel_test()

    def accept_found(self) -> None:
        """Accept Tools: the server saved as the form has it, and what was found accepted."""
        if self.stage != FOUND or self.saving or self.closed:
            return
        self._say('')
        try:
            params = self.fields()
            fault = self._name_fault(params.get('name'))
        except FormError as exc:
            fault = str(exc)
        if fault is not None:
            self.connect_row.set_subtitle(plain(fault))
        elif self.program_changed(params):
            self._ask_reset(params, FOUND)
        else:
            self._save(params, FOUND)

    # Saving.

    def save(self) -> None:
        if self.saving or self.closed or not self.save_button.get_sensitive():
            return
        try:
            params = self.fields()
        except FormError as exc:
            self._say(str(exc))
            return
        if 'name' not in params:
            self._say(_('A server’s name may hold letters and digits, with single hyphens or underscores between '
                        'them, up to {count} characters.').format(count=NAME_LENGTH))
            return
        if self.program_changed(params):
            self._ask_reset(params)
            return
        self._save(params)

    def _ask_reset(self, params: dict, stage: Optional[str] = None) -> None:
        """Ask before the server is made another program; `stage` as `_save` takes it."""
        body = _('The command, arguments or address changed, so this is another program: '
                 'the rules made for this server and the tools accepted of it are removed '
                 'when it is saved.')
        if (((self.server or {}).get('signIn') or {}).get('state')) == 'signedIn':
            body += ' ' + _('Your sign-in to it is forgotten too.')
        dialog = Adw.AlertDialog(heading=_('Remove Its Rules and Tools?'), body=body)
        dialog.add_response('cancel', _('Cancel'))
        dialog.add_response('save', _('Save'))
        dialog.set_response_appearance('save', Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response('cancel')
        dialog.set_close_response('cancel')
        dialog.connect('response', lambda _dialog, response: self._reset_answered(response, params, stage))
        self.question = dialog
        dialog.present(self.save_button)

    def _reset_answered(self, response: str, params: dict, stage: Optional[str]) -> None:
        self.question = None
        if self.closed:
            return
        if response == 'save':
            self._save(params, stage)
        elif stage == SAVING:
            self._stand(None, _('The server was not saved.'))

    def _save(self, params: dict, stage: Optional[str] = None) -> None:
        """Save the server and accept what the last test found. `stage` says for whom: Save (None), Accept Tools
        (`FOUND`), or Connect on its way to a sign-in (`SAVING`)."""
        engine, server, tested = self.engine, self.server, self.tested
        self.saving = True
        self._draw_connect()
        self._say('')

        def save() -> tuple:
            saved = (engine.add_server(params) if server is None
                     else engine.update_server(dict(params, id=server['id']))['server'])
            try:
                if tested is not None:
                    engine.accept_server_tools({'id': saved['id'], 'jobId': tested})
            except Exception as exc:
                return saved, exc
            return saved, None
        # A new server with an address that was never connected to: its page stays, to be connected from.
        stays = server is None and tested is None and params['transport'] == HTTP
        self.directory.call(save, lambda found, error: self._saved(found, error, params, stage, stays))

    def _saved(self, found, error, params: dict, stage: Optional[str], stays: bool) -> None:
        self.saving = False
        if self.closed:
            return
        if found is not None:
            saved, error = found
            self.server = saved
            self.page.set_title(plain(saved['name']))
            self._fill_sandbox()
        if error is not None:
            self._not_saved(str(error) or _('Error occurred.'), stage, found is not None)
            return
        if stage == SAVING or stays:
            self._forget_typed(params)
            if stage == SAVING:
                self._saved_for_sign_in()
            else:
                self._stand(None, _('Saved. Connect to sign in, if it asks, and to choose its tools.'))
                self.read_tools()
            return
        dialog = self.page.get_ancestor(Adw.PreferencesDialog)
        if dialog is not None:
            dialog.pop_subpage()

    def _not_saved(self, words: str, stage: Optional[str], kept: bool) -> None:
        """Why the server was not saved, or, where it was `kept`, why what was found was not accepted."""
        if stage is None:
            self._draw_connect()
            self._say(words)
        elif stage == FOUND and not kept:  # what was found stays, for a name put right
            self._stand(FOUND, words)
        else:
            self.found = self.tested = None
            self._stand(None, words)

    def _forget_typed(self, params: dict) -> None:
        """The server was saved and its page stays: the secret values typed are the keyring's now, and shown as kept."""
        assert self.server is not None
        typed = any(isinstance(value, dict) and value['secret'] is not True for value in params['headers'].values())
        if typed and self.headers.values() == params['headers']:
            root = self.page.get_root()
            focus = root.get_focus() if root is not None else None
            if focus is not None and focus.is_ancestor(self.headers.list):
                self.headers.add_row.grab_focus()  # its row goes
            self.headers.set(self.server.get('headers') or {})
        secret = params.get('clientSecret')
        if secret is not None and self.client_secret.get_text() == secret['secret']:
            self.client_secret.set_text('')
            self.client_secret.set_title(_('Client Secret (kept in the keyring)'))

    # Removing.

    def _ask_remove(self) -> None:
        if self.server is None:
            return
        dialog = Adw.AlertDialog(heading=_('Remove {0}?').format(plain(self.server['name'])),
                                 body=_('Its rules, its tools and its secret values are removed with it.'))
        dialog.add_response('cancel', _('Cancel'))
        dialog.add_response('remove', _('Remove'))
        dialog.set_response_appearance('remove', Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response('cancel')
        dialog.set_close_response('cancel')
        dialog.connect('response', lambda _dialog, response: self._remove_answered(response))
        self.question = dialog
        dialog.present(self.remove_button)

    def _remove_answered(self, response: str) -> None:
        self.question = None
        if response != 'remove' or self.closed or self.server is None:
            return
        self.directory.call(self.engine.remove_server, self._removed, {'id': self.server['id']})

    def _removed(self, found, error) -> None:
        """The server removed, or why not: the list read again and the editor left."""
        if self.closed:
            return
        if found is None:
            self._say(str(error) or _('Error occurred.'))
            return
        self.owner.refresh()
        dialog = self.page.get_ancestor(Adw.PreferencesDialog)
        if dialog is not None:
            dialog.pop_subpage()

    # A saved server's tools.

    def _take(self, record: dict, fresh: bool) -> None:
        """The server as a read gives it; its sandbox as before where the read may be older than the last change to it."""
        kept = {} if fresh or self.server is None else {name: self.server[name] for name in (*SANDBOX, 'suggestedFolders')}
        self.server = {**record, **kept}

    def server_listed(self, servers: list, fresh: bool = True) -> None:
        """The list was read again: this server as it is now saved, for its title and for what saving compares the
        form with (S21); the form keeps what the person typed. Another server's sign-in that Connect waits for may
        have ended. Not `fresh`: another read follows, asked for since this one was."""
        if self.closed:
            return
        if self.busy and not any((server.get('signIn') or {}).get('waiting') for server in servers):
            self.busy = False
            self._stand(None, _('The other sign-in has ended. You can connect now.'))
        if self.server is None:
            return
        found = next((server for server in servers if server['id'] == self.server['id']), None)
        if found is not None:
            self._take(found, fresh)
            self.page.set_title(plain(found['name']))
            self._fill_saved()
            self._draw_connect()

    def _servers(self, ids) -> None:
        # With no ids, Tureen's service was reached again: what a sign-in did meanwhile was not told.
        if self.server is not None and (self.server['id'] in (ids or ()) or not ids and self.stage == BROWSER):
            self.read_tools()

    def read_tools(self) -> None:
        """Read the server again on a worker; one read at a time, another following one asked during it, so that the last
        shown is the last there is."""
        if self.server is None or self.closed:
            return
        if self._reading:
            self._again = True
            return
        self._reading, self._again = True, False
        self._reads += 1
        number = self._reads
        self.directory.call(self.engine.get_server, lambda found, error: self._tools_read(found, error, number),
                            {'id': self.server['id']})

    def _tools_read(self, found, error, number: int) -> None:
        self._reading = False
        if self.closed:
            return
        if self._again:
            self.read_tools()
        if found is None:
            if error is not None:
                self._say(str(error))
            elif self.stage == BROWSER:
                self._stand(None, _('This server was removed.'))
            return
        self._take({key: value for key, value in found.items() if key != 'tools'}, number >= self._fresh)
        self.tools = found['tools']
        self._show_tools()
        if self._to_tools:
            self.show_tools()
        self._fill_saved()
        self._draw_connect()
        if self.stage == BROWSER and number >= self._follows:
            self._sign_in_moved()

    def show_tools(self) -> None:
        """Bring the server's tools into view, each with its When to Ask, now or once they are read and the page has come in
        (which gives the keyboard's focus to its first control): the focus goes to the first tool, which the page scrolls to."""
        self._to_tools = self.tools is None or not self._come_in
        if self._to_tools or not self.tools:
            return
        name = self.tools[0]['name']

        def there():
            row = self.switches.switches.get(name)
            if not self.closed and row is not None:
                row.grab_focus()
            return GLib.SOURCE_REMOVE
        GLib.idle_add(there)

    def _page_shown(self) -> None:
        self._come_in = True
        if self._to_tools:
            self.show_tools()

    @staticmethod
    def is_on(tool: dict) -> bool:
        return tool['mark'] is None and tool['isEnabled'] is not False

    def _marked(self) -> list:
        return [tool['name'] for tool in self.tools or () if tool['mark'] is not None]

    def _show_tools(self) -> None:
        tools = self.tools or []
        self.tools_group.set_visible(True)
        self.remove_group.set_visible(True)
        marked = self._marked()
        self.accept_all.set_label(_('Accept All ({0})').format(len(marked)))
        self.accept_all.set_visible(bool(marked))
        if not tools:
            self.tools_note.set_text(no_tools_words(self.server or {}))
        elif marked:
            self.tools_note.set_text(_('New and changed tools stay off until you turn them on, which accepts them.'))
        else:
            self.tools_note.set_text('')
        self.tools_note.set_visible(bool(self.tools_note.get_text()))
        self.level_note.set_visible(bool(tools))
        root = self.tools_list.get_root()
        focus = root.get_focus() if isinstance(root, Gtk.Window) else None
        held = next((name for name, row in self.trust_rows.items() if focus is not None and (
            focus is row or focus.is_ancestor(row))), None)
        self.switches.set_tool_list([{'name': tool['name'], 'title': plain(tool['title'] or tool['name']),
                                      'description': plain(tool['description'])} for tool in tools])
        self._on = {tool['name'] for tool in tools if self.is_on(tool)}
        self.switches.set_names(sorted(self._on))
        for index, tool in enumerate(tools):
            row = self.switches.switches[tool['name']]
            lines = []
            if tool['mark'] == 'new':
                lines.append(_('New: not yet accepted.'))
            elif tool['mark'] == 'changed':
                lines.append(_('Changed since it was accepted.'))
            left = left_out_words(tool['leftOut'])
            if left:
                lines.append(left)
            chat = chat_words(tool)
            if chat:
                lines.append(chat)
            if tool['description']:
                lines.append(plain(tool['description']))
            row.set_subtitle('\n'.join(lines))
            row.set_subtitle_lines(6)
            row.add_suffix(self._trust_picker(tool))
        self.trust_rows = {}
        position = 0
        for tool in tools:
            position += 1
            if 'description' in (tool.get('changes') or ()):
                self.tools_list.insert(self._compared(tool), position)
                position += 1
            if tool['chat'] in (UNMARKED, TRUSTED):
                self.trust_rows[tool['name']] = self._trust_row(tool)
                self.tools_list.insert(self.trust_rows[tool['name']], position)
                position += 1
        if held in self.trust_rows:
            self.trust_rows[held].grab_focus()

    def _trust_row(self, tool: dict) -> Adw.SwitchRow:
        """The switch by which the person trusts a tool for chats: not to be turned on for a tool that is off or left out, as
        the engine refuses it, and always to be turned off."""
        trusted = tool['chat'] == TRUSTED
        may = self.is_on(tool) and tool['leftOut'] is None and bool((self.server or {}).get('isEnabled'))
        row = Adw.SwitchRow(title=_('Trust as Read-Only in Chats'), use_markup=False, title_lines=2, subtitle_lines=0,
                            active=trusted, sensitive=trusted or may)
        if not trusted and not may:
            row.set_subtitle(_('Turn on the tool and its server first.'))
        row.update_property([Gtk.AccessibleProperty.LABEL], [_('Trust {0} as read-only in chats').format(
            visible_line(tool['name']))])
        row.connect('notify::active', lambda *_args: self._trust_switched(tool, row))
        return row

    def _trust_switched(self, tool: dict, row: Adw.SwitchRow) -> None:
        if self.closed or row.get_active() == (tool['chat'] == TRUSTED):
            return
        if row.get_active():
            self._ask_trust(tool, row)
        else:
            self._write_trust(tool, False)

    def _ask_trust(self, tool: dict, row: Adw.SwitchRow) -> None:
        """Trust a tool for chats, once the person confirms what that means."""
        server = self.server or {}
        name, level = visible_line(tool['name']), tool['trust'] or server['trust']
        said = [_('Only trust {server}’s {tool} if you know it won’t change anything. Tureen can’t enforce this. The tool can '
                  'send data over the network.').format(server=visible_line(server['name']), tool=name)]
        if tool['description']:
            said.append(_('The server’s description, as you accepted it:') + '\n' + plain(tool['description']))
        said.append((_('A call in a chat will normally ask you first. When to Ask is “{0}”.') if level == TRUST[0] else
                     _('A call in a chat will normally run without asking you. When to Ask is “{0}”.')).format(
                         trust_words()[TRUST.index(level)]))
        self.question = ask(self.page, _('Trust {0} as Read-Only in Chats?').format(name), '\n\n'.join(said), 'trust',
                            _('Trust for Chats'), lambda: self._write_trust(tool, True), closed=self._unasked,
                            cancelled=lambda: row.set_active(False))

    def _write_trust(self, tool: dict, trusted: bool) -> None:
        if self.server is None or self.closed:
            return
        self._say('')
        self.directory.call(self.engine.trust_server_tool, self._tool_written, {
            'id': self.server['id'], 'tool': tool['name'], 'fingerprint': tool['fingerprint'], 'trusted': trusted})

    def _trust_picker(self, tool: dict) -> Gtk.DropDown:
        picker = Gtk.DropDown.new_from_strings([_('The Server’s Level'), *trust_words()])
        picker.set_valign(Gtk.Align.CENTER)
        picker.set_selected(0 if tool['trust'] is None else 1 + TRUST.index(tool['trust']))
        picker.update_property([Gtk.AccessibleProperty.LABEL],
                               [_('When to ask for {0}').format(plain(tool['title'] or tool['name']))])
        picker.connect('notify::selected', lambda chosen, _spec: self._trusted(tool, chosen.get_selected()))
        return picker

    def _compared(self, tool: dict) -> Gtk.ListBoxRow:
        """A changed description beside the one accepted."""
        box = Gtk.Box(spacing=12, homogeneous=True, margin_top=6, margin_bottom=6, margin_start=12, margin_end=12)
        for heading, text in ((_('Accepted'), tool.get('acceptedDescription')), (_('Now'), tool['description'])):
            column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
            title = Gtk.Label(label=heading, xalign=0, css_classes=['heading'])
            said = Gtk.Label(label=plain(text or ''), xalign=0, wrap=True, selectable=True)
            column.append(title)
            column.append(said)
            box.append(column)
        return Gtk.ListBoxRow(child=box, activatable=False)

    def compared(self, name: str) -> Optional[tuple]:
        """(accepted, now) as the row beside a changed tool shows them; None where there is no such row."""
        row = self.switches.switches.get(name)
        if row is None:
            return None
        following = row.get_next_sibling()
        if not isinstance(following, Gtk.ListBoxRow) or isinstance(following, Adw.PreferencesRow):
            return None
        box = following.get_child()
        if not isinstance(box, Gtk.Box):
            return None
        columns = []
        column = box.get_first_child()
        while column is not None:
            columns.append(column.get_last_child().get_label())
            column = column.get_next_sibling()
        return tuple(columns)

    def _tool_switched(self) -> None:
        now = set(self.switches.on())
        tools = {tool['name']: tool for tool in self.tools or ()}
        for name in now - self._on:
            tool = tools.get(name)
            if tool is None:
                continue
            self._write_tool(tool, True, tool['trust'])  # turning a tool on accepts it (decision 3)
        for name in self._on - now:
            tool = tools.get(name)
            if tool is not None:
                self._write_tool(tool, False, tool['trust'])
        self._on = now

    def _trusted(self, tool: dict, index: int) -> None:
        trust = None if index == 0 else TRUST[index - 1]
        if trust != tool['trust']:
            self._write_tool(tool, tool['isEnabled'] is not False, trust)

    def _write_tool(self, tool: dict, on: bool, trust: Optional[str]) -> None:
        if self.server is None:
            return
        self._say('')
        params: dict[str, Any] = {'id': self.server['id'], 'tool': tool['name'], 'isEnabled': on, 'trust': trust}
        self.directory.call(self.engine.set_server_tool, self._tool_written, params)

    def _accept(self, names: list) -> None:
        if self.server is None or not names:
            return
        self._say('')
        self.directory.call(self.engine.accept_server_tools, self._tool_written,
                            {'id': self.server['id'], 'tools': names})

    def _tool_written(self, _found, error) -> None:
        if self.closed:
            return
        if error is not None:
            self._say(str(error))
        self.read_tools()

    def close(self) -> None:
        """The subpage left: a test and a try of the sandbox under way are cancelled."""
        if self.closed:
            return
        self._stop_trying()
        if self.test_state in ('working', 'cancelling') and self.test_job is not None:
            self.directory.call(self.engine.cancel_job, lambda *_args: None, {'id': self.test_job})
        self.closed = True
        for disconnect in self._disconnect:
            disconnect()
        if self._waiting is not None:
            self._waiting()
        if self.question is not None:
            self.question.force_close()
        if self.sign_dialog is not None:
            self.sign_dialog.close()
        self.owner.editor_closed(self)


class SignInDialog:
    """A sign-in begun by the person who pressed "Sign In…", or "Connect", which `saved` the server first (see the module):
    where to sign in is found, the site the browser will open is said, and "Open Browser" opens it. Until then, leaving it
    in any way gives the sign-in up. Where the browser does not open, a second dialog has the address to copy, and closing
    that one leaves the sign-in under way.
    `opens`, the address, is held here alone and let go as soon as it is of no more use: it is in no log, no words and no
    other widget."""

    def __init__(self, editor: ServerEditor, server: dict, saved: bool = False) -> None:
        self.editor, self.name, self.saved = editor, plain(server['name']), saved
        self.opens: Optional[str] = None
        self.over = False
        self.handed = False  # whether the address was handed to the desktop
        self.address: Optional[Gtk.Label] = None
        self.copy_button: Optional[Gtk.Button] = None
        self.dialog = Adw.AlertDialog(heading=_('Sign In to {0}').format(self.name), body=_('Finding where to sign in…'))
        self.dialog.add_response('cancel', _('Cancel'))
        self.dialog.set_close_response('cancel')
        self.dialog.connect('response', self._answered)
        self.dialog.present(editor.page)
        editor.directory.call_apart(('mcp sign-in', server['id']), editor.engine.sign_in_server, self._found,
                                    {'id': server['id']})

    def _end(self) -> None:
        self.over, self.opens = True, None
        if self.editor.sign_dialog is self:
            self.editor.sign_dialog = None

    def _give_up(self) -> None:
        self._end()
        self.editor.give_up_sign_in()
        self.editor.sign_in_given_up()

    def _found(self, found: Optional[dict], error: Optional[Exception]) -> None:
        if self.over:
            if found is not None:  # given up before the engine had begun it
                self.editor.give_up_sign_in()
            return
        if found is None:
            data = getattr(error, 'data', None)
            if not (isinstance(data, dict) and data.get('code')):  # no answer: it may be under way all the same
                self.editor.give_up_sign_in()
            self._end()
            self.dialog.force_close()
            self.editor.sign_in_refused(error)
            return
        self.opens = found['opens']
        browser = plain(site_at(found['opens']))
        lines = [_('Tureen will open {site} in your browser to sign in to {server}.').format(site=browser,
                                                                                            server=self.name)]
        if browser != plain(found['site']):
            lines.append(_('{browser} signs in for {site}.').format(browser=browser, site=plain(found['site'])))
        if self.saved:
            lines.append(_('The server was saved.'))
        self.dialog.set_body('\n'.join(lines))
        self.dialog.add_response('open', _('Open Browser'))
        self.dialog.set_response_appearance('open', Adw.ResponseAppearance.SUGGESTED)
        self.dialog.set_default_response('open')

    def _answered(self, _dialog, response: str) -> None:
        if self.over or self.handed:  # answered once
            return
        if response != 'open' or self.opens is None:
            self._give_up()
            return
        self.handed = True
        self.editor.sign_in_handed()
        root = self.editor.page.get_root()
        open_address(root if isinstance(root, Gtk.Window) else None, self.opens, self._opened)

    def _opened(self, opened: bool) -> None:
        if self.over:
            return
        if opened:
            self._end()
        else:
            self._offer_address()

    def _offer_address(self) -> None:
        """The browser did not open: the address, for the person to open."""
        self.address = Gtk.Label(label=self.opens, selectable=True, wrap=True, wrap_mode=Pango.WrapMode.CHAR, xalign=0)
        self.copy_button = Gtk.Button(label=_('Copy Address'), halign=Gtk.Align.CENTER)
        self.copy_button.connect('clicked', lambda button: button.get_clipboard().set(self.opens or ''))
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.append(self.address)
        box.append(self.copy_button)
        self.dialog = Adw.AlertDialog(heading=_('The Browser Did Not Open'), extra_child=box, body=_(
            'Open this address in your browser to go on. It is for you alone.'))
        self.dialog.add_response('cancel', _('Give Up'))
        self.dialog.add_response('close', _('Close'))
        self.dialog.set_close_response('close')
        self.dialog.connect('response', self._address_answered)
        self.dialog.present(self.editor.page)

    def _address_answered(self, _dialog, response: str) -> None:
        self._let_go()
        if self.over:
            return
        if response == 'cancel':
            self._give_up()
        else:
            self._end()

    def _let_go(self) -> None:
        if self.address is not None:
            self.address.set_label('')

    def close(self) -> None:
        """The page is left: a sign-in whose address nobody was given is given up, and another goes on."""
        if self.over:
            return
        if self.handed:
            self._let_go()
            self._end()
        else:
            self._give_up()
        self.dialog.force_close()

